#!/usr/bin/env python3
"""Sets the independent-review commit status on a pull request's head commit.

    success   no review is needed (factory/risk.py), or the latest review record for the head commit says `pass`
    failure   a review is needed and there is no record for the head commit, or the latest one has open findings
    error     the gate could not decide (an API call failed, or the factory file cannot be used); nothing merges
              on an error, and a re-run clears it

A commit status belongs to the commit, not to one pull request, so every open pull request with the same head commit
is judged and the worst result is the one set: a pull request into a side branch that needs no review cannot turn
the status green for a pull request of the same commit into the main branch that does.

A review record is a pull request comment whose first line is

    <!-- independent-review sha=<40 hex head commit> verdict=pass|findings [by=agent|person] -->

A new commit changes the head SHA, so an earlier record stops counting; so does a record written before the head
commit existed. Records are never replaced: each review is a new comment, so a send-back keeps its own timestamp.

This is a process control, not proof. When author and reviewer share one login, that login can post the marker
without a review having happened.

SAFETY. Everything is read through the GitHub API as data. The pull request's code is never checked out or run, and
the rules come from the factory file on the DEFAULT BRANCH, so a pull request cannot change the rules that judge it.
The pull request's own factory file is read, as text, for one thing only: whether it adds or alters the
`dangerously_unattended` block, which then always needs a person's review (docs/UNATTENDED.md).

    GITHUB_TOKEN=... GITHUB_REPOSITORY=owner/repo python3 -m factory.review_gate --pr 123 [--context NAME] [--dry-run]
    ... python3 -m factory.review_gate --from-event [--context NAME]
    ... python3 -m factory.review_gate --sweep [--limit N] [--context NAME] [--dry-run]

`--from-event` is for a gate started by `workflow_run`, when a project's pull request workflow has finished
(factory/from_run.py says why there are two workflows). The pull request is not named: it is found through the API
from the commit and the repository GitHub says that run was for, and nothing the run itself made is read.

`--sweep` is for a gate started on a schedule or by hand: it judges the open pull requests and corrects any status
that is not what the gate would set (`sweep`).

`--context` names the status. Use another name (say `independent-review-shadow`) to run beside an existing gate.
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import hmac
import http.client
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import config, from_run, judge, risk

API = "https://api.github.com"
CONTEXT = "independent-review"
PASS = "pass"
FINDINGS = "findings"
MAX_FILES = 3000                 # GitHub lists at most this many files of a pull request
DESCRIPTION_LIMIT = 140          # GitHub's limit on a status description
LESSONS_ACCEPTED = "Lessons check found the factory's own lessons edit clean"     # the start of the status for the exact case (lesson_check.py)
# Only a record from someone who may write to the repository counts. The comment's `author_association` does not
# say so: MEMBER is anyone in the organisation, including a member who can only read this repository, and a member
# whose membership is private is shown to a workflow token as a mere CONTRIBUTOR. So `trust_writers` looks up the
# permission of every account that posts a marker and rewrites the association to what that lookup found. Only an
# OWNER is taken at its word. `latest_record` then counts the associations below.
TRUSTED_ASSOCIATIONS = ("OWNER", "COLLABORATOR")
UNTRUSTED = "NONE"
# A record from the automatic reviewer the factory file names (review station, `automatic.account`). `trust_writers`
# gives it this association. It counts like a writer's, except that its pass counts only for the levels the factory
# file lists under `automatic.passes`; its findings always count.
#
# The account alone proves nothing: `github-actions[bot]` is the login of every workflow in a repository, and a
# workflow that echoes text from a pull request would post a forged marker from it. So an automatic record counts
# only when its second line carries a proof: an HMAC, keyed with a secret only the repository holds
# (FACTORY_REVIEWER_KEY), over the repository, the pull request number, the commit and the verdict. A proof cannot
# be made without the key and cannot be moved to another pull request, commit or verdict.
AUTOMATIC = "AUTOMATIC"
PROOF = re.compile(r"^<!--\s*factory-reviewer-proof\s+v1\s+([0-9a-f]{64})\s*-->\s*$")
KEY_MIN = 32                     # characters; a shorter key is treated as no key
RECHECKS = 3                     # times the commit is judged again when the answer changes while the gate runs
WRITE_PERMISSIONS = ("admin", "maintain", "write")
LOG_MOST = 1_000_000              # of a job log, at most this many bytes from its end are kept (builder failed_output)
LOG_READ_MOST = 25_000_000        # a job log longer than this is not read at all (bytes)
LOG_SECONDS = 90                  # and one that takes longer than this to read is given up
ATTEMPTS = 3                     # per API call, for a network fault or a 5xx / rate-limit answer
RETRY_SECONDS = 2
RANK = {"success": 0, "failure": 1, "error": 2}

# `by=` is optional: who did the review, as the record itself says (docs/REVIEW_STANDARD.md). The gate does not
# count a record differently for it: it is said by whoever posted the record, and nothing proves it.
MARKER = re.compile(r"^<!--\s*independent-review\s+sha=([0-9a-fA-F]{40})\s+verdict=(pass|findings)(?:\s+by=(agent|person))?\s*-->\s*$")
MARKER_ATTEMPT = re.compile(r"^<!--\s*independent-review\b")


def parse_marker(body: str | None) -> tuple[str, str] | None:
    """(sha, verdict) when the comment's first line is a well-formed review marker, else None."""
    first = (body or "").lstrip().split("\n", 1)[0].strip()
    m = MARKER.match(first)
    return (m.group(1).lower(), m.group(2)) if m else None


def stated_reviewer(body: str | None) -> str | None:
    """Who the record says did the review: "agent", "person", or None when its marker does not say (or is not one)."""
    first = (body or "").lstrip().split("\n", 1)[0].strip()
    m = MARKER.match(first)
    return m.group(3) if m else None


def usable_key(key: str | None) -> bool:
    return isinstance(key, str) and len(key) >= KEY_MIN


def proof(key: str, repo: str, number: int, sha: str, verdict: str) -> str:
    message = f"v1\n{repo.lower()}\n{int(number)}\n{sha.lower()}\n{verdict}".encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def proof_line(key: str, repo: str, number: int, sha: str, verdict: str) -> str:
    return f"<!-- factory-reviewer-proof v1 {proof(key, repo, number, sha, verdict)} -->"


def is_proven(key: str | None, repo: str, number: int, body: str | None) -> bool:
    """True when the comment is a well-formed record whose second line is the proof for exactly this repository,
    pull request, commit and verdict. Without a usable key nothing is proven."""
    marker = parse_marker(body)
    if not marker or not usable_key(key) or not repo:
        return False
    lines = (body or "").lstrip().split("\n")
    found = PROOF.match(lines[1].strip()) if len(lines) > 1 else None
    return bool(found) and hmac.compare_digest(found.group(1), proof(key, repo, number, marker[0], marker[1]))


# WHAT A PASS WAS MADE FOR. A signed record is for a commit, and a commit's pull request can change under it: point
# the pull request at another base, and the same commit carries a different difference, one nobody read. So this
# version's reviewer adds a third line: a hash of the list of changed files it reviewed (`difference`), and a proof
# over that hash and everything the first proof covers. Where unattended mode is what lets an automatic pass stand
# alone, the pass counts only when that line is there, proven, and for the difference the pull request has now. A
# record without it (an older reviewer's) never stands alone. With the mode off the line is not read at all.
#
# What the hash covers is the difference itself: for each changed file its name, old name, status, the blob at the
# head, and its patch, which GitHub works out against the merge base. So pointing the pull request at another base
# changes the hash wherever it changes what the pull request does, and the base moving on (the merge base staying
# where it is) does not. GitHub leaves the patch out for a binary file and for a large one: then what changed cannot
# be told, the hash is None, and nothing stands alone. A pure rename (no lines changed) has no patch and needs none.
# Version 2 of the line: a line of version 1 (0.84.0's first form, which hashed the names alone) is not read.
DIFFERENCE = re.compile(r"^<!--\s*factory-reviewer-difference\s+v2\s+([0-9a-f]{64})\s+([0-9a-f]{64})\s*-->\s*$")


def difference(files: list[dict]) -> str | None:
    """A hash of what a pull request changes, as GitHub lists it; None when that cannot be told in full."""
    rows = []
    for f in files:
        if not isinstance(f, dict):
            return None
        patch = f.get("patch")
        if not isinstance(patch, str) and not (f.get("status") == "renamed" and f.get("changes") == 0):
            return None
        rows.append([str(f.get(k) or "") for k in ("filename", "previous_filename", "status", "sha")] + [patch or ""])
    return hashlib.sha256(json.dumps(sorted(rows), separators=(",", ":")).encode()).hexdigest()


def difference_proof(key: str, repo: str, number: int, sha: str, verdict: str, diff: str) -> str:
    message = f"d2\n{repo.lower()}\n{int(number)}\n{sha.lower()}\n{verdict}\n{diff}".encode()
    return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()


def difference_line(key: str, repo: str, number: int, sha: str, verdict: str, diff: str) -> str:
    return f"<!-- factory-reviewer-difference v2 {diff} {difference_proof(key, repo, number, sha, verdict, diff)} -->"


def signed_difference(key: str | None, repo: str, number: int, body: str | None) -> str | None:
    """The difference a proven record says it was made for (its third line), or None when it says none or the proof fails."""
    marker = parse_marker(body)
    if not marker or not usable_key(key) or not repo:
        return None
    lines = (body or "").lstrip().split("\n")
    found = DIFFERENCE.match(lines[2].strip()) if len(lines) > 2 else None
    if not found or not hmac.compare_digest(found.group(2), difference_proof(key, repo, number, marker[0], marker[1], found.group(1))):
        return None
    return found.group(1)


def stated_difference(body: str | None) -> str | None:
    """The difference a record's third line names, unproven: for the reviewer, which does not hold the key, to tell
    whether a review is wanted again. Never what the gate counts on."""
    lines = (body or "").lstrip().split("\n")
    found = DIFFERENCE.match(lines[2].strip()) if len(lines) > 2 else None
    return found.group(1) if found else None


def is_malformed_marker(body: str | None) -> bool:
    first = (body or "").lstrip().split("\n", 1)[0].strip()
    return bool(MARKER_ATTEMPT.match(first)) and not MARKER.match(first)


def latest_record(comments: list[dict], head_sha: str, head_committed_at: str | None = None,
                  automatic_passes: bool = False, difference_needed: bool = False) -> dict:
    """What the pull request's comments record about `head_sha`.

    Returns {"verdict": "pass" | "findings" | None, "stale": sha of the newest record for another commit or None,
    "malformed": n, "early": n, "held": n, "automatic": bool}. `held` counts passes from the automatic reviewer that
    were not counted because `automatic_passes` is false: they neither pass the commit nor clear earlier findings.
    `automatic` says whether the record that gives the verdict is the automatic reviewer's.

    With `difference_needed` (unattended mode is what lets an automatic pass stand), an automatic pass whose comment
    is not marked `for_this_difference` is passed over altogether, as if it were not there, and counted in `other`:
    it was made for another list of changed files, or says none.

    Two more rules for automatic records, because a signed record is public once posted and anything that can
    comment from the reviewer's account can post the same text again. An automatic verdict for a commit counts
    once: a later record carrying the same verdict is a repeat and is ignored. And an automatic pass never clears
    findings a person recorded for the same commit; only a person's pass does. The newest record for the head commit wins, so findings posted after a pass block
    again and a pass posted after findings clears them. A record whose comment was created before the head commit was
    made (`head_committed_at`, ISO 8601 UTC) cannot be a review of it and is not counted. Only records whose
    association is in TRUSTED_ASSOCIATIONS count; pass the comments through `trust_writers` first, which sets it from
    the account's real permission.
    """
    head = head_sha.lower()
    verdict, stale, malformed, early, held = None, None, 0, 0, 0
    unanswered, counted = False, set()        # unanswered: a person's findings that no person has since passed
    by_automatic = False                      # whether the record that gives the verdict is the automatic reviewer's
    other = 0                                 # automatic passes made for another difference (difference_needed)
    for c in sorted(comments, key=lambda c: (c.get("created_at") or "", c.get("id") or 0)):
        automatic = c.get("author_association") == AUTOMATIC
        if not automatic and c.get("author_association") not in TRUSTED_ASSOCIATIONS:
            continue
        if is_malformed_marker(c.get("body")):
            malformed += 1
            continue
        marker = parse_marker(c.get("body"))
        if not marker:
            continue
        if marker[0] != head:
            stale = marker[0]
        elif head_committed_at and (c.get("created_at") or "") < head_committed_at:
            early += 1
        elif automatic and marker[1] == PASS and difference_needed and not c.get("for_this_difference"):
            other += 1
        elif automatic and marker[1] in counted:
            continue
        elif automatic and marker[1] == PASS and not automatic_passes:
            counted.add(PASS)
            held += 1
        elif automatic and marker[1] == PASS and unanswered:
            counted.add(PASS)
        else:
            if automatic:
                counted.add(marker[1])
            else:
                unanswered = marker[1] == FINDINGS
            verdict, by_automatic = marker[1], automatic
    return {"verdict": verdict, "stale": stale, "malformed": malformed, "early": early, "held": held, "automatic": by_automatic,
            "other": other}


def decide(tier: dict, head_sha: str, comments: list[dict], head_committed_at: str | None = None, standard: str | None = None,
           automatic: dict | None = None, unattended: str | None = None) -> tuple[str, str]:
    """(state, description) of the commit status. `automatic` is the review station's automatic reviewer, if any.

    `unattended` is what unattended mode does for this pull request (docs/UNATTENDED.md; `unattended_rule` works it
    out): None when it plays no part; LIFTED when the mode is on and the automatic reviewer's pass counts at every
    level for it; PERSON_ALWAYS when the change touches the mode's own block, which no automatic pass ever clears."""
    short = head_sha[:7]
    level = tier["review"]
    if level == risk.NONE:
        return "success", "No code changed: no independent review needed"
    areas = ", ".join(tier["areas"]) if level == risk.HIGH else CODE_CHANGE
    allowed = bool(automatic) and level in automatic["passes"]
    alone = unattended == LIFTED and bool(automatic) and not allowed          # a pass that counts only because the mode is on
    if unattended == PERSON_ALWAYS:
        allowed = False
    record = latest_record(comments, head_sha, head_committed_at, allowed or alone, alone)
    if record["verdict"] == PASS and alone and record["automatic"]:
        return "success", _fit(f"{ALONE}: unattended mode is on; without it {short} would need a person's review", areas)
    if record["verdict"] == PASS:
        return "success", _fit(f"Review record for {short} says pass (a process control, not proof)", areas)
    if record["verdict"] == FINDINGS:
        return "failure", _fit(f"Review of {short} has open findings: fix or answer them, then review again", areas)
    if record["other"] and not record["verdict"]:
        return "failure", _fit(f"{OTHER_DIFFERENCE} {short} was made for another difference (has the base changed?): review again", areas)
    if record["held"] and unattended == PERSON_ALWAYS:
        return "failure", _fit(f"Automatic review passed {short}; a change to unattended mode always needs a person's review", areas)
    if record["held"]:
        return "failure", _fit(f"Automatic review passed {short}; this change also needs a person's review", areas)
    if record["early"]:
        return "failure", _fit(f"The review record is older than commit {short}: review again", areas)
    if record["stale"]:
        return "failure", _fit(f"Review is for {record['stale'][:7]}, head is {short}: review again", areas)
    if record["malformed"]:
        return "failure", _fit("Review marker is malformed" + (f": see {standard}" if standard else ""), areas)
    return "failure", _fit(f"No independent review recorded for {short}", areas)


CODE_CHANGE = "code change, not high risk"
# Unattended mode (config.UNATTENDED, docs/UNATTENDED.md): what it does for one pull request.
LIFTED = "lifted"                # the mode is on: the automatic reviewer's signed pass counts at every level
PERSON_ALWAYS = "person"         # the change adds or alters the mode's own block: a person's review, whatever `passes` says
ALONE = "Passed by the automatic review alone"            # how the gate's status starts for such a pass (events.py reads it)
OTHER_DIFFERENCE = "The automatic pass of"            # an automatic pass made for another difference (events.py reads it)
UNATTENDED_AREA = "unattended mode"
UNATTENDED_WHY = "turns people out of the loop; adding or changing it always needs a person's review"


def _fit(text: str, areas: str | None = None) -> str:
    """Keeps a description inside GitHub's limit; the areas are added when there is room."""
    if areas:
        with_areas = f"{text} ({areas})" if areas == CODE_CHANGE else f"{text} (high risk: {areas})"
        if len(with_areas) <= DESCRIPTION_LIMIT:
            return with_areas
    return text if len(text) <= DESCRIPTION_LIMIT else text[:DESCRIPTION_LIMIT - 1] + "…"


def _cell(text) -> str:
    """Text for one cell of the summary's table: one line, and a bar in it does not start a new cell."""
    return " ".join(str(text).split()).replace("|", chr(92) + "|")


def _name(path) -> str:
    """A file's name as a code span that it cannot leave. The name is the one thing here that the pull request's
    author chooses: a backtick in it would end the span, and a bar would start a new cell and push the area's
    reason out of its column."""
    return "`" + _cell(path).replace("`", "'") + "`"


def summary(tier: dict, state: str, description: str, head_sha: str, standard: str | None = None) -> str:
    lines = [f"## independent-review: {state}", "", description, "", f"Head commit `{head_sha}`.", ""]
    how = ["", f"The standard, and how to record a review: `{standard}`."] if standard else []
    level = tier["review"]
    if level == risk.HIGH:
        lines += ["| Area | File | Rule that matched | Why it matters |", "| --- | --- | --- | --- |"]
        lines += [f"| {_cell(r['area'])} | {_name(r['file'])} | {_cell(r['rule'])} | {_cell(r.get('why', ''))} |" for r in tier["reasons"]]
        lines += how
    elif level == risk.CODE:
        code = tier.get("code", [])
        lines += ["No high-risk rule matched, but the pull request changes files that are reviewed (code, or prose the factory file says is never skipped):", ""]
        lines += [f"- {_name(name)}" for name in code[:50]] + ([f"- and {len(code) - 50} more"] if len(code) > 50 else [])
        lines += how
    else:
        lines.append(f"No code among the {tier['files']} changed file(s): only paths the review station skips.")
    return "\n".join(lines) + "\n"


# ── GitHub API ─────────────────────────────────────────────────────────────────────────────────────────────────────
class HTTPError(urllib.error.HTTPError):
    """An HTTP error answer with nothing to clean up. urllib's own wraps its body in a temporary-file closer, and from
    Python 3.14 one that is never closed says so (a ResourceWarning) whenever the garbage collector reaches it: in a
    person's terminal, a workflow's log, or another test's captured output. This one is an `urllib.error.HTTPError`
    in every way callers use (its type, `code`, `reason`, `headers`, `read()`, how it prints), but holds its body in
    memory, and, like urllib's, refuses a read once it is closed. The GitHub clients hand this to their callers in
    place of urllib's (`quiet`), so no caller has anything to close."""

    def __init__(self, url, code, msg, hdrs, fp=None):        # noqa: D107  (urllib's arguments)
        body = b""
        if fp is not None:
            try:
                body = fp.read() or b""
            finally:
                try:
                    fp.close()
                except Exception:                              # noqa: BLE001
                    pass
        # urllib.error.HTTPError's own __init__ is not called: it is what makes the temporary-file closer.
        self.code, self.msg, self.hdrs, self.url, self.filename = code, msg, hdrs, url, url
        self._body, self._closed, self.fp, self.args = body, False, None, (msg,)

    def read(self, amt: int | None = None) -> bytes:
        if self._closed:
            raise ValueError("I/O operation on closed file.")
        if amt is None or amt < 0:
            out, self._body = self._body, b""
            return out
        out, self._body = self._body[:amt], self._body[amt:]
        return out

    def close(self) -> None:
        self._closed = True

    def __getattr__(self, name):                                # (urllib's wrapper hands this to the file it wraps)
        raise AttributeError(name)

    def info(self):
        return self.hdrs

    def getcode(self):
        return self.code

    def geturl(self):
        return self.url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def quiet(e: urllib.error.HTTPError) -> HTTPError:
    """The same answer as `e`, its body read whole and `e` closed: what a GitHub client hands on."""
    if isinstance(e, HTTPError):
        return e
    try:
        try:
            body = e.read() or b""
        except Exception:                                      # noqa: BLE001  (a body that cannot be read is no body)
            body = b""
        return HTTPError(e.url, e.code, e.msg, e.hdrs, io.BytesIO(body))
    finally:
        e.close()


def repo_url(repo: str, path: str) -> str:
    """Where a call about one repository is asked. An empty path asks about the repository itself, as exactly
    repos/OWNER/REPO: GitHub answers repos/OWNER/REPO/ (a trailing slash) with 404 Not Found (v0.126.1)."""
    return f"{API}/repos/{repo}" + (f"/{path}" if path else "")


class GitHub:
    def __init__(self, repo: str, token: str, reviewer_key: str = ""):
        self.repo, self.token, self.reviewer_key = repo, token, reviewer_key

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = "application/vnd.github+json") -> bytes:
        req = urllib.request.Request(
            repo_url(self.repo, path), method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.token}", "Accept": accept,
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "review-gate"})
        for attempt in range(1, ATTEMPTS + 1):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    left = (resp.headers or {}).get("x-ratelimit-remaining") if hasattr(resp, "headers") else None
                    self.remaining = int(left) if isinstance(left, str) and left.isdigit() else None     # (v0.120.4: this hour's allowance left)
                    return resp.read()
            except urllib.error.HTTPError as e:
                if attempt == ATTEMPTS or e.code not in (403, 429, 500, 502, 503, 504):
                    raise quiet(e) from None
                e.close()                                # asked again: this answer is done with
            except (urllib.error.URLError, TimeoutError):
                if attempt == ATTEMPTS:
                    raise
            time.sleep(RETRY_SECONDS * attempt)
        raise RuntimeError("unreachable")

    def get(self, path: str) -> dict | list:
        return json.loads(self._request("GET", path))

    def request_once(self, method: str, path: str, body: dict | None = None) -> bytes:
        """One request, never asked again: for a write whose answer, if lost, must not be repeated (intake.py)."""
        req = urllib.request.Request(repo_url(self.repo, path), method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "review-gate"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            raise quiet(e) from None

    def graphql(self, query: str, variables: dict) -> dict:
        """One read of GitHub's GraphQL API (for what REST does not say: a pull request's closing references)."""
        req = urllib.request.Request(f"{API}/graphql", method="POST", data=json.dumps({"query": query, "variables": variables}).encode(),
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                                              "Content-Type": "application/json", "User-Agent": "review-gate"})
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as e:
            raise quiet(e) from None

    def redirected(self, path: str, most: int, seconds: int = 90) -> bytes | None:
        """What GitHub hands out through a redirect to a short-lived address at another host (an artifact's zip):
        its bytes, at most `most`, or None when it cannot be had (refused, gone, larger, too slow, broken off). The
        address is asked WITHOUT this client's token, over https only, never followed further, and never handed on
        (v0.135.0)."""
        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None
        ask = urllib.request.Request(repo_url(self.repo, path), method="GET",
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "review-gate"})
        try:
            urllib.request.build_opener(Stay).open(ask, timeout=60).close()
            return None
        except urllib.error.HTTPError as e:
            where = (e.headers or {}).get("Location") if e.code in (301, 302, 303, 307, 308) else None
            e.close()
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
            return None
        if not isinstance(where, str) or not where.startswith("https://"):
            return None
        got_bytes, ends = bytearray(), time.monotonic() + seconds
        try:
            with urllib.request.build_opener(Stay).open(urllib.request.Request(where, headers={"User-Agent": "review-gate"}), timeout=60) as got:
                size = got.headers.get("Content-Length")
                if size is not None and (not size.isdigit() or int(size) > most):
                    return None
                while len(got_bytes) <= most:
                    if time.monotonic() > ends:
                        return None
                    piece = got.read(65536)
                    if not piece:
                        break
                    got_bytes += piece
        except urllib.error.HTTPError as e:
            e.close()
            return None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
            return None
        return bytes(got_bytes) if len(got_bytes) <= most else None

    def job_log(self, job: int, most: int) -> str | None:
        """A workflow job's log as text: its last `most` bytes (LOG_MOST at most), or None when it cannot be read
        (no `actions: read`, gone, broken off part-way, longer than LOG_READ_MOST, or anything else). GitHub answers with a redirect to a short-lived address
        at another host: that address is asked WITHOUT this client's token, over https only, and never followed
        further (v0.133.0; docs/BUILDER.md)."""
        class Stay(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *args, **kwargs):
                return None                              # the redirect is answered here, as an HTTPError with its Location
        ask = urllib.request.Request(repo_url(self.repo, f"actions/jobs/{int(job)}/logs"), method="GET",
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "review-gate"})
        try:
            urllib.request.build_opener(Stay).open(ask, timeout=60).close()
            return None                                  # an answer that is not a redirect is not a log
        except urllib.error.HTTPError as e:
            where = (e.headers or {}).get("Location") if e.code in (301, 302, 303, 307, 308) else None
            e.close()
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
            return None
        if not isinstance(where, str) or not where.startswith("https://"):
            return None
        kept, read = b"", 0
        try:
            with urllib.request.build_opener(Stay).open(urllib.request.Request(where, headers={"User-Agent": "review-gate"}), timeout=60) as got:
                size = got.headers.get("Content-Length")
                if size is not None and (not size.isdigit() or int(size) > LOG_READ_MOST):
                    return None
                # A long log is read through and only its END kept (where a failure is): at most `most` bytes, and
                # never more than LOG_READ_MOST read in all.
                ends = time.monotonic() + LOG_SECONDS
                while read < LOG_READ_MOST:
                    if time.monotonic() > ends:
                        return None                      # too slow: not left to the job's own time limit
                    piece = got.read(min(65536, LOG_READ_MOST - read))
                    if not piece:
                        break
                    read += len(piece)
                    kept = (kept + piece)[-min(most, LOG_MOST):]
                else:
                    if got.read(1):
                        return None                      # longer than it said, or than is read: not a log to trust
        except urllib.error.HTTPError as e:
            e.close()                                    # refused, or a further redirect: not followed
            return None
        except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException):
            return None                                  # (a transfer that ends early is http.client.IncompleteRead)
        text = kept.decode("utf-8", "replace")
        if read > len(kept) and "\n" in text:
            text = text.split("\n", 1)[1]               # the first line kept was cut: it is left out
        return text

    def pages(self, path: str, limit: int) -> list:
        out: list = []
        page = 1
        while len(out) < limit:
            batch = self.get(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            out += batch
            if len(batch) < 100:
                break
            page += 1
        return out

    def raw_file(self, path: str, ref: str) -> str:
        """A file's text at a commit, read as data. Raises if it cannot be read: the gate then reports an error."""
        quoted = urllib.parse.quote(path)
        return self._request("GET", f"contents/{quoted}?ref={ref}", accept="application/vnd.github.raw+json").decode("utf-8", "replace")

    def set_status(self, sha: str, state: str, description: str, target_url: str | None, context: str = CONTEXT) -> None:
        body = {"state": state, "description": description, "context": context}
        if target_url:
            body["target_url"] = target_url
        self._request("POST", f"statuses/{sha}", body)


def load_config(gh, default_branch: str) -> dict:
    """The factory file on the default branch. A pull request's own copy is never read."""
    try:
        text = gh.raw_file(config.FILE, default_branch)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise config.ConfigError(f"No {config.FILE} on the default branch") from e
        raise
    return config.parse(text)


def trust_writers(gh, comments: list[dict], automatic: dict | None = None, proven=None) -> list[dict]:
    """Marks a record from the factory file's automatic reviewer (`automatic`, or None) as AUTOMATIC when three
    things hold: the comment's login is that account, GitHub says the account is a bot, and `proven(comment)` is
    true (the record carries the reviewer's proof; see AUTOMATIC above). With no `proven` nothing is marked. A
    comment from that account that fails any of these is judged like any other account's, and so does not count.

    Sets the association of every comment that carries (or attempts) a review marker from what the account may
    actually do: COLLABORATOR when it can write to the repository, otherwise untrusted. The permission is asked for
    once per account. An OWNER is not looked up.

    An account GitHub does not know (404) cannot write, so its comment is untrusted. Any other failed lookup RAISES,
    and the gate then says `error`: dropping a record the gate could not check would let an earlier pass stand over
    later findings."""
    cache: dict[str, bool] = {}
    out = []
    for c in comments:
        marked = parse_marker(c.get("body")) or is_malformed_marker(c.get("body"))
        user = c.get("user") or {}
        if (marked and automatic and proven and user.get("login") == automatic["account"] and user.get("type") == "Bot"
                and proven(c)):
            c = {**c, "author_association": AUTOMATIC}
        elif c.get("author_association") != "OWNER" and marked:
            login = (user.get("login") or "").strip()
            if login and login not in cache:
                try:
                    answer = gh.get(f"collaborators/{urllib.parse.quote(login, safe='')}/permission")
                    cache[login] = (answer or {}).get("permission") in WRITE_PERMISSIONS
                except urllib.error.HTTPError as e:
                    if e.code != 404:
                        raise
                    cache[login] = False
            c = {**c, "author_association": "COLLABORATOR" if cache.get(login) else UNTRUSTED}
        out.append(c)
    return out


JUDGING = "Working out how much care this change needs"


MISSING = object()               # a factory file with no unattended block, or no factory file at all


def _canon(value) -> str:
    """A value read from YAML as text that keeps its type: `1`, `1.0`, `true` and `'1'` are four different things here,
    as they are to the factory file's readers, though Python calls the first three equal. Raises TypeError for a
    value of a kind not listed, which the caller counts as a change."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return f"{type(value).__name__}:{value!r}"
    if isinstance(value, (datetime.date, datetime.datetime)):
        return f"{type(value).__name__}:{value.isoformat()}"
    if isinstance(value, list):
        return "list[" + ",".join(_canon(v) for v in value) + "]"
    if isinstance(value, dict):
        return "map{" + ",".join(sorted(_canon(k) + "=" + _canon(v) for k, v in value.items())) + "}"
    raise TypeError(type(value).__name__)


def same_data(a, b) -> bool:
    """Do two values read from YAML say the same thing, type and all? Anything that cannot be told is not the same."""
    try:
        return _canon(a) == _canon(b)
    except (TypeError, RecursionError):
        return False


UNREAD, GONE, UNKNOWN = "unread", "gone", "unknown"   # the head's factory file: not asked for, not there, cannot be told


def head_rules(gh, pr: dict, files: list[dict], cfg: dict):
    """The pull request's own factory file, read as data (never run): a mapping, or GONE when the list of files says
    it is taken away or moved off, UNKNOWN when it cannot be told, UNREAD when it was not needed. It is read when the
    list names the factory file, and always while unattended mode is on (the list is then not taken on trust)."""
    named = {n for f in files for n in (f.get("filename"), f.get("previous_filename")) if n}
    listed = config.FILE in named
    if not listed and not cfg.get("unattended"):
        return UNREAD
    if listed and config.FILE not in {f.get("filename") for f in files if f.get("status") != "removed"}:
        return GONE
    try:
        text = gh.raw_file(config.FILE, pr["head"]["sha"])
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return UNKNOWN           # not given, and the list does not say it was taken away: cannot tell
        raise
    try:
        head = config.read_yaml(text)
    except config.ConfigError:
        return UNKNOWN
    return head if isinstance(head, dict) else UNKNOWN


def block_changed(head, cfg: dict, cut_short: bool) -> bool:
    """Does this pull request add, or alter, the `dangerously_unattended` block? (Taking it out is not "alter": that
    turns the mode off.) The block on the default branch, where the rules come from, is set beside the block in the
    pull request's own head commit (`head_rules`), both as data, so a change of layout alone is not a change. What
    cannot be told counts as a change: a list of files GitHub cut short, or a head file that cannot be read."""
    if cut_short or head == UNKNOWN:
        return True
    if head in (UNREAD, GONE) or config.UNATTENDED not in head:
        return False
    return config.UNATTENDED not in cfg["raw"] or not same_data(head[config.UNATTENDED], cfg["raw"][config.UNATTENDED])


def unattended_rule(gh, pr: dict, files: list[dict], cfg: dict, tier: dict) -> str | None:
    """What unattended mode does for this pull request (see `decide`): PERSON_ALWAYS when it adds or alters the
    mode's own block, or might (whether or not the mode is on now); LIFTED when the mode is on and the change is one
    the automatic reviewer's pass may stand for alone; otherwise None, and the gate judges as it always has.

    The mode never lifts:
      - for a list of files GitHub cut short, or a level of risk with a reason that cannot be placed (a judge that
        failed, a level with no reason, a reason naming no changed file);
      - for a change to the rules that judge: the factory file, the review standard, the lessons file (when one is
        named), the judge and its files. Those are the rules being judged by the rules they change. The exceptions:
        a factory file that, read as data, only takes the block out (and so turns the mode off), or says the same as
        before;
      - for a pull request from a fork, or whose author cannot write to the repository (Dependabot's included).
    A change the builder built, on its own branch in this repository, is the project's own (hoppers.built_for)."""
    cut_short = len(files) >= MAX_FILES
    automatic = (cfg.get("review") or {}).get("automatic")
    # A list cut short could hide a change to the block. It already needs a person, in the same words as before,
    # unless the automatic pass could stand at the high level it is given: with the mode on, or `passes` with high.
    blind = cut_short and (bool(cfg.get("unattended")) or bool(automatic and risk.HIGH in automatic["passes"]))
    head = UNKNOWN if blind else head_rules(gh, pr, files, cfg)
    if block_changed(head, cfg, blind):
        return PERSON_ALWAYS
    level = tier["review"]
    if not cfg.get("unattended") or not automatic or level in automatic["passes"] or cut_short:
        return None                  # off, or the automatic pass already counts at this level: the mode adds nothing
    named = {n for f in files for n in (f.get("filename"), f.get("previous_filename")) if n}
    if any(r.get("file") not in named for r in tier.get("reasons") or []) or (level == risk.HIGH and not tier.get("reasons")):
        return None                  # a reason that cannot be placed: as the release gate, it is not lifted
    if difference(files) is None:
        return None                  # what the change is cannot be told in full (a patch GitHub does not give)
    from . import hoppers, release_gate      # (here, not above: hoppers reaches this module through release.py)
    rules = [n for n in named if n in release_gate.rule_files(cfg, checked=False)]
    # The factory file may be in the list and still say, as data, what it said: a change of layout or comments only.
    same = isinstance(head, dict) and (same_data(head, cfg["raw"]) or same_data(head, {k: v for k, v in cfg["raw"].items() if k != config.UNATTENDED}))
    if rules and not (rules == [config.FILE] and same):
        return None                  # the rules changed: a person, as without the mode
    head_repo = ((pr.get("head") or {}).get("repo") or {}).get("full_name")
    if not head_repo or head_repo.lower() != gh.repo.lower():
        return None
    if hoppers.own(pr) and hoppers.built_for(pr, gh.repo) is not None:
        return LIFTED
    login = ((pr.get("user") or {}).get("login") or "").strip()
    if not login or login.endswith("[bot]"):
        return None
    try:
        answer = gh.get(f"collaborators/{urllib.parse.quote(login, safe='')}/permission")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
    return LIFTED if (answer or {}).get("permission") in WRITE_PERMISSIONS else None


def warning(cfg: dict) -> str | None:
    """The words every run prints while unattended mode is on; None while it is off."""
    mode = cfg.get("unattended") if isinstance(cfg, dict) else None
    if not mode:
        return None
    return (f"WARNING: UNATTENDED MODE IS ON (acknowledged by {mode['acknowledged_by']} on {mode['acknowledged_on']}). "
            "Changes are merged and released with no person checking them: the automatic reviewer's pass counts at every "
            f"level of risk. To stop it, remove `{config.UNATTENDED}` from {config.FILE} ({config.UNATTENDED_DOC}).")


def evaluate_one(gh: GitHub, pr: dict, cfg: dict, deadline: float | None = None, cache: dict | None = None, announce=None) -> dict:
    """The decision for one pull request (the API's pull request object)."""
    number, head_sha = pr["number"], pr["head"]["sha"]
    base = {"pr": number, "base": pr["base"]["ref"], "head_sha": head_sha}
    if cfg["review"] is None:
        tier = {"review": risk.NONE, "files": 0, "areas": [], "reasons": [], "code": []}
        return {**base, "tier": tier, "state": "success",
                "description": f"{config.FILE} has no independent-review station: nothing to check"}
    standard, automatic = cfg["review"].get("standard"), cfg["review"].get("automatic")
    files = gh.pages(f"pulls/{number}/files", MAX_FILES)
    # A judge's answer for one pull request at one head and base does not change between the looks of one run, and
    # asking again costs its whole running time. So it is asked once and remembered: the look that confirms a
    # status is then as quick as it is without a judge, and cannot be what the job runs out of time on.
    listed = hashlib.sha256(json.dumps([[f.get(k) for k in ("filename", "status", "sha", "previous_filename")] for f in files],
                                       default=str).encode()).hexdigest()
    # The factory file is part of the key: its floors (never_skip, the standard's path, the judge's files) are in
    # the answer, so a factory file that changes during a run must not be answered from memory.
    # Only the review station's part, which is what the answer depends on, and only when there is a memory (a judge
    # is named). `repr` and not JSON: the file is the repository's to write, and YAML allows keys JSON cannot sort.
    # The lessons file's path is a floor too (risk.py), so it is in the key when the factory file names one.
    lessons = config.lessons_file(cfg)
    rules = hashlib.sha256((repr(cfg.get("review")) + (f"\nlessons={lessons!r}" if lessons else "")).encode("utf-8", "replace")).hexdigest() \
        if cache is not None else None
    key = (number, head_sha, (pr.get("base") or {}).get("sha"), listed, rules)
    if cache is not None and key in cache:
        tier = copy.deepcopy(cache[key])
    else:
        if cache is not None and announce:
            announce()               # a judge is about to run, on whichever look this is: say so on the commit first
        tier = judge.classify(gh, pr, files, cfg, deadline=deadline)
        if cache is not None:
            cache[key] = copy.deepcopy(tier)
    if len(files) >= MAX_FILES:
        tier["review"] = risk.HIGH
        tier["reasons"].append({"area": "unreadable diff", "file": judge.WHOLE_CHANGE, "rule": f"{MAX_FILES} or more changed files",
                                "why": "GitHub does not list them all, so the change is treated as high risk"})
        tier["areas"] = sorted(set(tier["areas"]) | {"unreadable diff"})
    comments, committed_at, mode = [], None, None
    if tier["review"] != risk.NONE:
        mode = unattended_rule(gh, pr, files, cfg, tier)
        if mode == PERSON_ALWAYS:
            tier["review"] = risk.HIGH
            tier["reasons"].append({"area": UNATTENDED_AREA, "file": config.FILE, "rule": config.UNATTENDED, "why": UNATTENDED_WHY})
            tier["areas"] = sorted(set(tier["areas"]) | {UNATTENDED_AREA})
        key, repo = getattr(gh, "reviewer_key", ""), getattr(gh, "repo", "")
        proven = (lambda c: is_proven(key, repo, number, c.get("body"))) if automatic else None
        comments = trust_writers(gh, gh.pages(f"issues/{number}/comments", 10_000), automatic, proven)
        if mode == LIFTED:
            # Only here, where the mode is what may let an automatic pass stand: which difference each was made for.
            want = difference(files)
            comments = [{**c, "for_this_difference": signed_difference(key, repo, number, c.get("body")) == want}
                        if c.get("author_association") == AUTOMATIC else c for c in comments]
        committed_at = gh.get(f"commits/{head_sha}")["commit"]["committer"]["date"]
    state, description = decide(tier, head_sha, comments, committed_at, standard, automatic, mode)
    # THE EXACT CASE (lesson_check.py), only with `lessons.merge_when_clean` on: the factory's own lessons edit, built
    # by the builder, passing the fixed checks and carrying a proven clean lessons check for this commit and this
    # difference, counts as reviewed. Never over findings anybody the gate counts has recorded for this commit.
    if state == "failure" and config.lessons_merge_when_clean(cfg) and mode != PERSON_ALWAYS and len(files) < MAX_FILES \
            and latest_record(comments, head_sha, committed_at, automatic_passes=True)["verdict"] != FINDINGS:
        from . import lesson_check       # (here: loaded only when the switch is on)
        if lesson_check.accepted(gh, cfg, pr, files, comments, getattr(gh, "reviewer_key", "")):
            state, description = "success", _fit(f"{lesson_check.LESSONS_ACCEPTED}: {head_sha[:7]} may merge with no person "
                                                 "(lessons.merge_when_clean)")
    return {**base, "tier": tier, "state": state, "description": description, "standard": standard}


def evaluate(gh: GitHub, number: int, sha: str | None = None, announce=None, judging: dict | None = None, also=(),
             listing: list | None = None) -> dict:
    """The status for one commit: the worst decision among the open pull requests whose head commit it is.

    The commit is `sha`, or the current head of pull request `number` when `sha` is not given. Every open pull
    request GitHub lists on the commit is judged. The pull request asked about is added when it is open and on the
    commit but missing from the listing, which is always so for a pull request from a fork; so is each of `also`,
    further pull requests known to have been on the commit. And because GitHub's listing for a commit leaves out
    every fork's pull request, every open pull request of the repository is read as well (open_pulls, or `listing`
    when the caller has just read them) and each whose head is the commit is judged too, whatever fork or branch it
    comes from. Otherwise two pull requests on one commit could each be judged alone, and the last to be judged
    would decide the commit's status.

    Returns {"pr", "open", "head_sha", "state", "description", "results": [one per pull request judged]}. `state` is
    None when no open pull request is on the commit: there is nothing to judge and nothing should be written.
    Reading the pull request itself can raise. Any failure after that becomes the state `error`, so the commit
    never keeps an earlier success.

    When the factory file names a judge, `announce` (if given) is called before each run of the judge. Running a
    judge takes time and memory that depend on the pull request, so a run can die part-way; the caller uses this to
    say on the commit that it is being judged, and an earlier success is then not left standing."""
    pr = gh.get(f"pulls/{number}")
    head_sha = sha or pr["head"]["sha"]
    result = {"pr": number, "open": pr.get("state") == "open", "head_sha": head_sha, "results": [], "state": None, "description": ""}
    try:
        subjects = [p for p in gh.pages(f"commits/{head_sha}/pulls", 1000) if p.get("state") == "open" and p["head"]["sha"] == head_sha]
        if result["open"] and pr["head"]["sha"] == head_sha and number not in [p["number"] for p in subjects]:
            subjects.insert(0, pr)
        for other in also:
            if other not in [p["number"] for p in subjects]:
                more = gh.get(f"pulls/{int(other)}")
                if more.get("state") == "open" and more["head"]["sha"] == head_sha:
                    subjects.append(more)
        for more in on_commit(listing if listing is not None else open_pulls(gh), head_sha):
            if more["number"] not in [p["number"] for p in subjects]:
                subjects.append(more)
        if not subjects:
            return result
        cfg = load_config(gh, pr["base"]["repo"]["default_branch"])
        result["warning"] = warning(cfg)
        deadline = cache = None
        if (cfg.get("review") or {}).get("judge"):
            # `judging` is kept by the caller across its looks at this commit: one allowance of time for every
            # judge run of the whole job, and what each judge answered.
            state = judging if judging is not None else {}
            deadline = state.setdefault("deadline", time.monotonic() + judge.BUDGET_SECONDS)
            cache = state.setdefault("cache", {})
        result["results"] = [evaluate_one(gh, p, cfg, deadline, cache, announce) for p in subjects]
    except config.ConfigError as e:
        result.update(state="error", exception=e, description=_fit(f"Gate could not decide: {e}"))
        return result
    except Exception as e:  # noqa: BLE001
        result.update(state="error", exception=e,
                      description=_fit(f"Gate could not decide ({type(e).__name__}): re-run the review-gate job"))
        return result
    worst = max(result["results"], key=lambda r: RANK[r["state"]])
    description = worst["description"]
    if len(result["results"]) > 1 and worst["state"] != "success":
        description = _fit(f"#{worst['pr']} into {worst['base']}: {description}")
    result.update(state=worst["state"], description=description)
    return result


OPEN_CEILING = 1000               # open pull requests read; with more, the gate cannot be sure, and says `error`


class TooMany(RuntimeError):
    """More open pull requests than the gate will read: it cannot know every one on a commit."""


def open_pulls(gh) -> list[dict]:
    """Every open pull request of the repository, the most recently changed first: one request for each hundred.
    Raises TooMany when there are more than OPEN_CEILING, rather than judge a commit on part of the picture."""
    listed = gh.pages("pulls?state=open&sort=updated&direction=desc", OPEN_CEILING + 1)
    if len(listed) > OPEN_CEILING:
        raise TooMany(f"more than {OPEN_CEILING} open pull requests, so the gate cannot see every one on a commit")
    return [p for p in listed if isinstance(p, dict) and type(p.get("number")) is int and p.get("state") == "open"
            and isinstance((p.get("head") or {}).get("sha"), str) and from_run.SHA.fullmatch(p["head"]["sha"].lower())]


def on_commit(listed: list[dict], sha: str) -> list[dict]:
    """The pull requests in `listed` whose head is commit `sha`."""
    return [p for p in listed if p["head"]["sha"].lower() == sha.lower()]


SWEEP_LIMIT = 20                 # commits judged by one sweep
STATUS_PAGES = 10                # pages of a commit's statuses read, a hundred a page, looking for the gate's own


def current(gh, sha: str, context: str) -> tuple[str, str] | None:
    """(state, description) of the status called `context` on commit `sha` now, or None when there is none. GitHub
    gives the latest status of each name, a page at a time: with many other names on the commit the gate's own may
    be on a later page, and missing it would mean writing it again on every sweep."""
    for page in range(1, STATUS_PAGES + 1):
        combined = gh.get(f"commits/{sha}/status?per_page=100&page={page}") or {}
        statuses = combined.get("statuses") or []
        for s in statuses:
            if isinstance(s, dict) and s.get("context") == context:
                return s.get("state"), s.get("description") or ""
        if len(statuses) < 100:
            return None
    raise RuntimeError(f"more than {STATUS_PAGES * 100} statuses on {sha[:7]}")


def chosen(groups: dict[str, list[dict]], limit: int, slot: int) -> list[str]:
    """Which commits a sweep judges, at most `limit`. All of them when there are no more than that. Otherwise half
    are the commits whose pull requests changed most recently (a new push whose runs were skipped, a change of
    base), and the rest are taken in turn from every commit, in the order of their ids, starting at a place that
    moves on by that many with each sweep (`slot` counts sweeps, at the schedule's own spacing: sweep_period): so every commit is reached within
    len(groups) / (limit - limit // 2) sweeps, whatever order anybody arranges the changes in."""
    if len(groups) <= limit:
        return list(groups)
    recent = sorted(groups, key=lambda sha: max(str(p.get("updated_at") or "") for p in groups[sha]), reverse=True)
    picked = recent[:limit // 2]
    ring = sorted(groups)
    turn = limit - len(picked)
    start = (slot * turn) % len(ring)
    for sha in ring[start:] + ring[:start]:
        if len(picked) == limit:
            break
        if sha not in picked:
            picked.append(sha)
    return picked


SWEEP_SECONDS = 1800             # between sweeps, where the schedule that started a run cannot be read (as before 0.122.0)


def sweep_period(env=None, default: int = SWEEP_SECONDS) -> int:
    """v0.122.0: the seconds between scheduled sweeps, from the cron line that started this run (GitHub writes it in
    the event, as `schedule`), so that a sweep's turn moves on by one with each sweep whatever the schedule. Counted
    in half hours, a daily sweep moved its turn on by 48 a day, and with some numbers of open pull requests came back
    to the same few for ever. Not started by a schedule, or a line this does not read: `default`, as before. A line
    whose runs are not evenly spaced (some weekdays only, some hours only) is counted at its average spacing, so two of
    its sweeps may now and then share a turn; the next moves on again."""
    env = os.environ if env is None else env
    if env.get("GITHUB_EVENT_NAME") != "schedule" or not env.get("GITHUB_EVENT_PATH"):
        return default
    try:
        with open(env["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            line = (json.load(f) or {}).get("schedule")
    except (OSError, ValueError, AttributeError):
        return default
    runs = cron_runs_a_week(line) if isinstance(line, str) else 0
    return max(60, 7 * 86400 // runs) if runs else default


def cron_runs_a_week(line: str) -> int:
    """How many times a week a five-field cron line runs; 0 for a line not read here (a day of the month or a month
    other than `*`, names in place of numbers, anything else)."""
    fields = line.split()
    if len(fields) != 5 or fields[2] != "*" or fields[3] != "*":
        return 0
    return _cron_count(fields[0], 0, 59) * _cron_count(fields[1], 0, 23) * _cron_count(fields[4], 0, 7, wrap=7)


def _cron_count(field: str, low: int, high: int, wrap: int = 0) -> int:
    """How many values one cron field takes, or 0 when it is not of the plain forms (`*`, `N`, `A-B`, `*/S`, `N/S`,
    `A-B/S`, and lists of them). `wrap`: the day of the week, where 7 is Sunday, as 0 is."""
    values = set()
    for part in field.split(","):
        found = re.fullmatch(r"(\*|\d+)(?:-(\d+))?(?:/(\d+))?", part)
        if not found or (found.group(1) == "*" and found.group(2)):
            return 0
        if found.group(1) == "*":
            start, end = low, high
        else:
            start = int(found.group(1))
            end = int(found.group(2)) if found.group(2) else (high if found.group(3) else start)
        step = int(found.group(3) or 1)
        if step < 1 or start < low or end > high or start > end:
            return 0
        values.update(v % wrap if wrap else v for v in range(start, end + 1, step))
    return len(values)


def sweep(gh, args, now=None) -> int:
    """Judges the open pull requests as a push would, and corrects a status only where it is not what is there.

    It is for the two things a push does not put right: a status left standing when a pull request's base branch
    changes while its runs are skipped (a skip instruction such as `[skip ci]` in the head commit's message stops
    the pull request workflow, and so the gate), and a pull request that never got a status at all.

    Every open pull request is read first (open_pulls; with more than OPEN_CEILING the sweep judges nothing and
    fails), and they are grouped by head commit over the whole list. Only then are the commits to judge chosen
    (`chosen`: at most `args.limit`, reaching every one in turn), and each is judged with every open pull request
    on it, whichever fork or branch it comes from: the worst answer stands, as for any commit. Nothing is posted
    and nothing else is started: a status written with the workflow's own token starts no workflow. Closed pull
    requests are not read. A judge, where the factory file names one, is run for each pull request judged.

    Fails closed: a commit it cannot read keeps the status it has (the job then fails); one it reads but cannot
    judge gets `error`, through `settle`. Returns the job's exit code."""
    listed = open_pulls(gh)
    groups: dict[str, list[dict]] = {}
    for p in listed:
        groups.setdefault(p["head"]["sha"].lower(), []).append(p)
    picked = chosen(groups, args.limit, int((now or time.time)() // sweep_period()))     # (v0.122.0: one a sweep, at any spacing)
    if len(picked) < len(groups):
        print(f"{len(groups)} commits are the head of an open pull request: {len(picked)} are judged this time, the "
              "most recently changed and the next in turn of all of them.")
    code = 0
    for sha in picked:
        numbers = sorted(p["number"] for p in groups[sha])
        named = ", ".join(f"#{n}" for n in numbers)
        judging: dict = {}
        try:
            there = current(gh, sha, args.context)
            result = evaluate(gh, numbers[0], sha, None, judging, numbers[1:], listing=listed)
            if result["state"] is None:
                print(f"{named}: no longer open on {sha[:7]}.")
                continue
            if there == (result["state"], result["description"]):
                print(f"{named}: {sha[:7]} is already {result['state']}.")
                continue
            print(f"{named}: {sha[:7]} has {there[0] if there else 'no status'}, and should be {result['state']}.")
            if args.dry_run:
                continue
            # Written as any run writes: then looked at again, with every open pull request read afresh.
            code = max(code, settle(gh, numbers[0], sha, args, judging, numbers[1:]))
        except Exception as e:  # noqa: BLE001
            print(f"{named}: could not be judged ({type(e).__name__}): the status on {sha[:7]} is left as it is.")
            code = 1
    return code


def settle(gh, number: int, sha: str, args, judging: dict | None = None, also=()) -> int:
    """Judges commit `sha`, writes its status, then judges it again, until what was written is what is found.

    Runs for different pull requests are not serialised, and several pull requests can share a head commit. A run
    that judged the commit before a second pull request was opened on it, or before findings were recorded, could
    otherwise write its `success` after another run's `failure`. So every write is followed by another look:
    whichever run writes last also looks last, and corrects the status if the answer is no longer the one it wrote.

    The commit is fixed for the whole of this function. Pull requests may leave it (a new push, a merge, a close)
    while it runs; each look judges whichever open pull requests are on it at that moment. When none is left the
    commit is no pull request's head, nothing more is written, and what is there is left.

    Once this function has written, it never leaves a status it could not confirm: if it cannot look again, or the
    answer keeps changing, it writes `error`. One case leaves `pending`: with a judge named, when the look that
    confirms has announced a judge run and the commit then stops being any open pull request's head. Nothing is
    judged on a commit that is no pull request's head, so pending is left, which is the strict direction, until a
    pull request is on the commit again. Returns the job's exit code."""
    wrote, pending = False, False
    judging = judging if judging is not None else {}     # one allowance of time and one memory for the whole job

    def announce() -> None:
        nonlocal wrote, pending
        if not args.dry_run and not pending:
            gh.set_status(sha, "pending", JUDGING, None, args.context)
            wrote = pending = True

    try:
        for attempt in range(1, RECHECKS + 1):
            result = evaluate(gh, number, sha, announce, judging, also)
            if result["state"] is None:
                print(f"No open pull request is on {sha[:7]}: no status set.")
                return 0
            code = report(gh, result, args)
            if args.dry_run:
                return code
            wrote, pending = True, False
            if result["state"] == "error":
                return code
            # The look that confirms. If a pull request has appeared that the judge has not been asked about, the
            # commit is marked as being judged before it is: the answer just written does not stand meanwhile.
            check = evaluate(gh, number, sha, announce, judging, also)
            if not pending and (check["state"] is None or all(check[k] == result[k] for k in ("state", "description"))):
                return code
            print(f"The answer for {sha[:7]} changed while it was judged: judging again ({attempt}/{RECHECKS}).")
        why = "the answer kept changing while it ran"
    except Exception as e:  # noqa: BLE001
        if not wrote:
            raise                    # no status of this run's is on the commit: the job fails
        why = f"it could not judge again ({type(e).__name__})"
        print(f"Could not judge {sha[:7]} again: {e!r}")
    gh.set_status(sha, "error", _fit(f"Gate could not decide: {why}; re-run the review-gate job"), None, args.context)
    print(f"Set {args.context}=error on {sha}.")
    return 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Set the independent-review commit status on a pull request's head commit.")
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--pr", type=int)
    which.add_argument("--from-event", action="store_true",
                       help="find the pull request from the workflow_run event this job was started by")
    which.add_argument("--sweep", action="store_true",
                       help="judge the open pull requests and correct any status that is not what it should be")
    ap.add_argument("--limit", type=int, default=SWEEP_LIMIT, help="with --sweep: commits judged (default: %(default)s)")
    ap.add_argument("--context", default=CONTEXT, help="name of the status to set (default: %(default)s)")
    ap.add_argument("--dry-run", action="store_true", help="print the decision; set nothing")
    args = ap.parse_args(argv)
    gh = GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"], os.environ.get("FACTORY_REVIEWER_KEY", ""))
    if args.sweep:
        if args.limit < 1:
            ap.error("--limit must be 1 or more")
        return sweep(gh, args)
    also: list[int] = []
    if args.from_event:
        found = from_event(gh, os.environ)
        if not found:
            return 0
        args.pr, also = found[0], found[1:]
    # Settle the pull request's head commit. If the pull request has a new head commit by the time that is done,
    # settle that one as well. The commit it left was settled for whichever pull requests stayed on it.
    code, settled, judging = 0, [], {}
    for _ in range(RECHECKS):
        try:
            sha = gh.get(f"pulls/{args.pr}")["head"]["sha"]
        except Exception:  # noqa: BLE001
            if not settled:
                raise                # nothing was judged: the job fails
            print("Could not read the pull request again to see whether it has a new head commit.")
            return 1
        if sha in settled:
            break
        settled.append(sha)
        code = max(code, settle(gh, args.pr, sha, args, judging, also))
        if args.dry_run:
            break
    return code


def from_event(gh, env) -> list[int]:
    """The open pull requests a `workflow_run` event is about, lowest number first; [] when there are none, and then
    nothing is set. GitHub's event names a commit and the repository it came from; the pull requests are those of
    this repository whose head is now that commit from that repository (from_run.pulls). More than one is possible,
    a branch opened into two branches: they share the commit, so they are judged together and the worst answer is
    set, as for any pull requests on one commit. Their head is read again from the pull request itself before
    anything is judged, so a newer push is what is judged, never the commit the event named."""
    try:
        seen = from_run.what_ran(from_run.read_event(env))
    except from_run.NotUsable as e:
        print(f"Not started by a pull request's run ({e}): no status set.")
        return []
    if seen is None:
        print("The run that finished was not a pull request's, or GitHub does not say which commit it was for: no status set.")
        return []
    found = [p["number"] for p in from_run.pulls(gh, seen, "open")]
    if not found:
        print(f"No open pull request of this repository has {seen['sha'][:7]} as its head from that repository: no status set.")
    else:
        print("The run was for " + ", ".join(f"#{n}" for n in found) + f" (head {seen['sha'][:7]} when it ran).")
    return found


def noted(result: dict, environ=os.environ) -> None:
    """When the job sends events itself (FACTORY_EVENTS_SET names a file, docs/EVENTS.md), write down which pull
    requests this status was set for, so that the step that sends knows where its own events are. Never fails the gate."""
    try:
        path = environ.get("FACTORY_EVENTS_SET")
        if not path:
            return
        prs = list(dict.fromkeys([result.get("pr")] + [r.get("pr") for r in result.get("results") or [] if isinstance(r, dict)]))
        prs = [n for n in prs if type(n) is int]
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"prs": prs}) + "\n")
    except Exception:                    # noqa: BLE001 - the status is set; nothing about sending may fail the gate now
        pass


def report(gh, result: dict, args) -> int:
    """Prints the decision, writes the job summary and sets the status. Returns the job's exit code."""
    if result["state"] == "error":
        text = f"## independent-review: error\n\n{result['description']}\n\n`{result['exception']!r}`\n"
    else:
        several = len(result["results"]) > 1
        text = "\n".join((f"### Pull request #{r['pr']} into `{r['base']}`\n\n" if several else "")
                         + summary(r["tier"], r["state"], r["description"], r["head_sha"], r.get("standard")) for r in result["results"])
    if result.get("warning"):
        print(f"::warning::{result['warning']}")
        text = f"> **{result['warning']}**\n\n" + text
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    if args.dry_run:
        print("Dry run: no status set.")
    else:
        run_url = None
        if os.environ.get("GITHUB_RUN_ID"):
            run_url = f"{os.environ.get('GITHUB_SERVER_URL', 'https://github.com')}/{gh.repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        gh.set_status(result["head_sha"], result["state"], result["description"], run_url, args.context)
        print(f"Set {args.context}={result['state']} on {result['head_sha']}.")
        noted(result)
    # The status carries the verdict; the job itself fails only when it could not decide.
    return 1 if result["state"] == "error" else 0


if __name__ == "__main__":
    sys.exit(main())
