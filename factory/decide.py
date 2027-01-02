"""Deciding from the app: the three things a person may do there, done on GitHub as that person.

    merge        merge a change that has passed and is waiting for a person: the same as pressing GitHub's own
                 merge button, and only the version this app read (GitHub refuses if it has moved since, or if
                 the project's own rules are not met). By the kind of merge the factory file asks for (`merge:`),
                 and never by another; where it asks for none, a merge commit if the project allows one
    send back    send a change back with the person's reason for what needs altering: a review record with open
                 findings, in the person's own name and words, which the review gate reads like any other
                 (docs/REVIEW_STANDARD.md). It goes round the rework loop to whoever built it.
    bin          reject a change outright: the bin's label, and the person's reason as a comment. It lands in
                 the bin, where a person decides what happens next (docs/HOPPERS.md).
    review now   start the project's AI reviewer on a change still waiting for its review: the same as running
                 factory-reviewer.yml by hand with the change's number, and never with its `force`
    release      start a line's release by hand, when its gate is holding one for a person: the same as running
                 the line's release workflow on the releasing branch and typing "release" (docs/RELEASE.md),
                 into the input the line names (`release_input`; `release` when it names none)
    go-ahead     give a waiting request the project's go-ahead label, so that the builder may start on it
                 (docs/HOPPERS.md)

THE APP HAS NO POWERS OF ITS OWN. Each is one request to GitHub with the person's own access, so GitHub decides
whether it is allowed and GitHub's record names the person. The factory already reads those records: its release
gate takes a release a person started as that person's decision, and the builder takes the label as a person
vouching for the request. Nothing here is a new rule to trust.

ONE REQUEST, ONCE. A person pressed a button once: the request is sent once and never tried again by itself
(review_gate.GitHub retries, which is right for reading and wrong for starting a release twice). What GitHub
answers is what the person is told.

Each is refused here first when it makes no sense: no release is held on that line, the request is not waiting,
the factory file names no workflow or no go-ahead label. Those refusals are a courtesy to the person, read from
the last reading; GitHub is the lock.
"""
from __future__ import annotations

import http.client
import json
import datetime
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from . import hoppers, release, release_gate, review_gate

INPUT = release_gate.RELEASE_INPUT      # the release workflow's input a person types into (the starter's name for it), unless the line names its own


class Refused(Exception):
    """This will not be done, or GitHub would not do it. The message is safe to show."""


class NotKnown(Refused):
    """It was sent, and whether GitHub did it is not known. The message is safe to show."""


def send(gh, path: str, body: dict | None, opener=urllib.request.urlopen, method: str = "POST") -> bytes:
    """One request to GitHub that changes something, with the person's access. Once: whatever happens, it is not sent again. Returns what GitHub answered."""
    req = urllib.request.Request(review_gate.repo_url(gh.repo, path), method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {gh.token}", "Accept": "application/vnd.github+json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory", "Content-Type": "application/json"})
    try:
        with opener(req, timeout=60) as resp:
            return resp.read()
    except urllib.error.HTTPError as e:
        e.close()                                        # its code is all that is read: nothing is left open
        if e.code >= 500:
            raise NotKnown(f"GitHub failed while answering (HTTP {e.code}), so it is not known whether this was done. Look on GitHub before trying again.") from e
        why = {405: "GitHub will not merge it as it stands. The likeliest reasons, in order: it clashes with what has been merged since it was made; the project's rules for merging are not met; or the project allows only another kind of merge",
               409: "it has changed since this page read it: read the project again and look at it once more",
               401: "the access is not accepted", 403: "your account may not do this on this project", 404: "it was not found, or your account may not do this here",
               422: "GitHub would not accept it as asked" + (" (the release workflow may not take a typed word)" if path.endswith("/dispatches") and REVIEWER_START not in path
                                                               else " (the label may not exist)" if path.endswith("/labels") else "")}.get(e.code, f"HTTP {e.code}")
        raise Refused(f"GitHub refused: {why}. Nothing was changed.") from e
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
        raise NotKnown("GitHub could not be reached, so it is not known whether this was done. Look on GitHub before trying again.") from e


def release_held(gh, cfg: dict, report: dict, line_id: str, opener=urllib.request.urlopen, shown=None) -> dict:
    """Start the release of what `line_id`'s gate is holding. Returns what was asked for. `shown`: the held release as
    the page showed it to the person ({"when", "carries"}); nothing is started unless GitHub holds that very one now."""
    try:
        line = next((ln for ln in release_gate.lines(cfg) if ln["id"] == line_id), None)
    except release_gate.GateError as e:
        raise Refused(f"The factory file's lines cannot be used: {e}") from e
    if line is None or not line.get("workflow"):
        raise Refused("That line is not one this factory releases by a workflow it names.")
    now = next((ln.get("now") for ln in report.get("lines") or [] if ln.get("line") == line_id), None)
    if now and now.get("what") == "releasing":
        raise Refused("That line is being released now.")
    if not now or now.get("what") not in ("held", "failed"):          # (0.160.26) one that failed may be started again
        raise Refused("Nothing is held on that line now. Read the project again: it may have been released already.")
    now = _release_now(gh, cfg, line_id, shown)         # (0.145.0) and GitHub says so now, of the very release shown: what is kept is for showing
    raw = cfg.get("raw") or {}
    branch = raw["branch"] if isinstance(raw.get("branch"), str) and raw["branch"] else "main"
    send(gh, f"actions/workflows/{urllib.parse.quote(line['workflow'], safe='')}/dispatches", {"ref": branch, "inputs": {line.get("release_input") or INPUT: release.TYPED}}, opener)
    return {"did": "release", "line": line_id, "carries": [n for n in now.get("carries") or [] if type(n) is int], "workflow": line["workflow"], "branch": branch}


def go_ahead(gh, cfg: dict, report: dict, number: int, opener=urllib.request.urlopen, shown=None) -> dict:
    """Give request `number` the go-ahead label. Returns what was asked for. `shown`: GitHub's own time for the request
    (`updated_at`) as the page showed it; it is given only while GitHub's time for it now is exactly that."""
    try:
        wanted = hoppers.settings(cfg)
    except hoppers.HopperError as e:
        raise Refused(f"The factory file's hoppers cannot be used: {e}") from e
    label = ((wanted or {}).get("builder") or {}).get("go")
    if not label:
        raise Refused("This factory names no go-ahead label (`builder.go`), so there is nothing to give.")
    found = report.get("hoppers") if isinstance(report.get("hoppers"), dict) else {}
    item = next((i for h in found.get("hoppers") or [] for i in h.get("waiting") or [] if i.get("number") == number), None)
    if item is None:
        raise Refused("That request is not waiting in a hopper now. Read the project again.")
    if item.get("building"):
        raise Refused("That request is already being built.")
    if item.get("start"):
        raise Refused("That request may already start: it needs no go-ahead.")
    _waiting_now(gh, cfg, report, number, shown)         # (0.145.0) and it is so on GitHub now, as shown: what is kept is for showing
    send(gh, f"issues/{number}/labels", {"labels": [label]}, opener)
    return {"did": "go-ahead", "request": number, "label": label}


MERGE_KINDS = (("allow_merge_commit", "merge"), ("allow_squash_merge", "squash"), ("allow_rebase_merge", "rebase"))


ASKED_KINDS = {"commit": ("allow_merge_commit", "merge", "a merge commit"), "squash": ("allow_squash_merge", "squash", "a squash merge"),
               "rebase": ("allow_rebase_merge", "rebase", "a rebase merge")}      # the factory file's word: GitHub's setting, GitHub's word, ours


def merge_kind(repository, asked: str | None = None) -> str:
    """How a change is merged here, in GitHub's word for it. With nothing asked for in the factory file: a merge
    commit where the project allows one, otherwise the kind it does allow (GitHub's own account of the repository
    says which), and a merge commit when GitHub does not say.

    `asked` is the factory file's `merge:` (commit, squash or rebase). Then it is that kind or nothing: refused
    when GitHub says the project does not allow it, and never swapped for another. Where GitHub does not say
    either way, it is sent as asked, and GitHub refuses it if it is not allowed."""
    said = repository if isinstance(repository, dict) else {}
    if asked is None:
        return next((kind for key, kind in MERGE_KINDS if said.get(key) is True), "merge")
    if asked not in ASKED_KINDS:
        raise Refused("The factory file's `merge` is not a kind of merge this app knows, so nothing was sent.")
    key, kind, words = ASKED_KINDS[asked]
    if said.get(key) is False:
        raise Refused(f"The factory file asks for {words} (`merge: {asked}`), and this project does not allow that kind on GitHub. Nothing was sent. "
                      "Allow it in the repository's settings, or change the factory file.")
    return kind


def merge(gh, cfg: dict, report: dict, number: int, opener=urllib.request.urlopen, kind: str = "merge") -> dict:
    """Merge change `number`, as the person, at the version the last reading saw. Returns what was asked for."""
    change = next((c for c in report.get("open") or [] if c.get("number") == number), None)
    if change is None:
        raise Refused("That change is not open now. Read the project again: it may have been merged already.")
    if change.get("draft"):
        raise Refused("That change is a draft: it is not ready to merge.")
    if change.get("stands") != "ready":
        raise Refused("That change has not passed everything it must: it is not waiting to be merged.")
    if change.get("clashes"):
        raise Refused("That change clashes with what has been merged since it was made, so GitHub cannot merge it as it stands. "
                      "Send it back to be brought up to date, or reject it. If it has been brought up to date since, read the project again.")
    tested = any(isinstance(st, dict) and st.get("uses") == "checks" for st in (cfg.get("raw") or {}).get("intake") or [])
    if tested and change.get("tests") != "passed":
        raise Refused("That change's tests have not reported as passed for this version.")
    try:
        binned = ((hoppers.settings(cfg) or {}).get("bin") or {}).get("label")
    except hoppers.HopperError:
        binned = None
    if binned and binned.lower() in (change.get("labels") or []):
        raise Refused("That change is in the bin: a person rejected it. Take it out of the bin on GitHub before merging it.")
    head = change.get("head")
    if not (isinstance(head, str) and release_gate.SHA.fullmatch(head)):
        raise Refused("Which version of that change was read is not known: read the project again.")
    # `sha` makes GitHub merge exactly the version this was checked against, or refuse.
    send(gh, f"pulls/{number}/merge", {"sha": head, "merge_method": kind}, opener, method="PUT")
    return {"did": "merge", "change": number, "head": head, "kind": kind}


REASON = (3, 600)                # a reason is the person's own words: at least a word, at most a short paragraph


def reason_lines(reason) -> list[str]:
    """The person's reason, as lines fit for a record: each on one line, none of them able to look like a marker
    or end the list. Refused when there is none."""
    if not isinstance(reason, str) or not REASON[0] <= len(reason.strip()) <= REASON[1]:
        raise Refused(f"Say why, in your own words ({REASON[0]} to {REASON[1]} characters): it is what the builder or the author will read.")
    lines = [line for line in (" ".join(line.replace("<!--", "< !--").split()) for line in reason.strip().splitlines()) if line]
    return lines if len(lines) <= 8 else [*lines[:7], " ".join(lines[7:])]      # nothing they wrote is dropped


def open_change(report: dict, number: int) -> dict:
    change = next((c for c in report.get("open") or [] if c.get("number") == number), None)
    if change is None:
        raise Refused("That change is not open now. Read the project again.")
    head = change.get("head")
    if not (isinstance(head, str) and release_gate.SHA.fullmatch(head)):
        raise Refused("Which version of that change was read is not known: read the project again.")
    return change


def at_the_merge_point(change: dict) -> dict:
    """Sending back and rejecting are for a change that has come as far as a person's decision: passed and waiting
    to be merged, or waiting for a person's review. Anything earlier is still on its way, or already sent back."""
    if change.get("draft"):
        raise Refused("That change is a draft: its author has not offered it yet.")
    if change.get("stands") == "sent_back":
        raise Refused("That change is already sent back and waiting for a new version.")
    if change.get("stands") not in ("ready", "person"):
        raise Refused("That change has not come as far as a person's decision yet: it is still on its way through the tests and the review.")
    return change


# ── the note of the pictures that were on the page (docs/BUILDER.md, "Pictures of the change") ─────────────────────
MARKS = re.compile(r"[0-9a-f]{64}")
MARK_FILE = re.compile(r"(before|after)-[1-6]\.png")


def picture_lines(seen: dict | None) -> list[str]:
    """What a decision's comment says of the pictures that were on the page: each one's name and fingerprint, and the
    run that keeps them. `seen`: {"run", "marks": [[file, SHA-256], ...]} as the floor itself took them, or None when
    there were none of the version decided on. NOTHING HERE COMES FROM THE CHANGE: a name, a number and a fingerprint
    are each held to their form, and every other word is written here. It is no mark of the factory's and reads as none
    (tests/test_picture_notes.py), and it says what was on the page, never what the person made of it."""
    if seen is None:
        return ["No pictures for this version were on the page."]
    if type(seen.get("run")) is not int or not seen["marks"] or not all(isinstance(f, str) and isinstance(m, str) and MARK_FILE.fullmatch(f) and MARKS.fullmatch(m) for f, m in seen["marks"]):
        raise ValueError("not a note of pictures")
    return [f"Pictures of this version on the page, from run {seen['run']}, which keeps them 14 days:",
            *[f"- `{name}` SHA-256 `{mark}`" for name, mark in seen["marks"][:12]],
            "", "Made by the change's own app: they show what it looks like, not that it is right."]


def note_pictures(gh, number: int, head: str, seen: dict | None, who: str | None, opener=urllib.request.urlopen) -> None:
    """After a merge is done: one comment, as the person who merged, of the pictures that were on their page. Their name
    is held to a login's form, as everything else in the note is held to its own."""
    named = "@" + who if isinstance(who, str) and hoppers.LOGIN.fullmatch(who) else "a person"
    send(gh, f"issues/{number}/comments", {"body": "\n".join([f"Merged by {named} in the Open Factory Floor app, at {head}.", "", *picture_lines(seen)])}, opener)


def send_back(gh, cfg: dict, report: dict, number: int, reason, who: str | None, opener=urllib.request.urlopen, pictures: list[str] | None = None) -> dict:
    """Send change `number` back with the person's reason. One comment: a review record with open findings for
    the version the reading saw, saying plainly that a person sent it back from the app, with their words as its
    "In short". The review gate and the builder read it as they read any review that found something. `pictures`: the
    lines of `picture_lines`, at the end of that same comment."""
    if not cfg.get("review"):
        raise Refused("This factory has no review station, so there is nothing that reads a send-back.")
    change, lines = at_the_merge_point(open_change(report, number)), reason_lines(reason)
    if change.get("review_skipped"):         # as the review station last said of this version (status.gather)
        raise Refused("By this factory's rules that change needs no review (it touches only what the review is skipped for), so a send-back would not hold it: "
                      "it would stay ready to merge. Reject it to the bin instead, or say what you want on GitHub.")
    own = bool(who) and who == change.get("author")
    body = "\n".join([f"<!-- independent-review sha={change['head']} verdict=findings -->", "",
                      f"Sent back by {'@' + who if who else 'a person'}, who looked at this change in the Open Factory Floor app and decided it needs altering before it is merged."
                      + (" They are also its author." if own else ""),
                      "This is that person's decision, recorded so that the factory holds the change. It is not an independent review of the code: nothing here says what was read or tested.",
                      "", "**In short**", *[f"- {line}" for line in lines], *(["", *pictures] if pictures else [])])
    send(gh, f"issues/{number}/comments", {"body": body}, opener)
    return {"did": "send-back", "change": number, "head": change["head"]}


def to_the_bin(gh, cfg: dict, report: dict, number: int, reason, who: str | None, opener=urllib.request.urlopen) -> dict:
    """Reject change `number` outright: the bin's label, then the person's reason as a comment. Two requests, each
    once: the label is the act, and if the reason then cannot be posted the person is told so."""
    try:
        wanted = hoppers.settings(cfg)
    except hoppers.HopperError as e:
        raise Refused(f"The factory file's hoppers cannot be used: {e}") from e
    label = ((wanted or {}).get("bin") or {}).get("label")
    if not label:
        raise Refused("This factory names no label for its bin (`bin.label`), so a change cannot be sent there by hand.")
    change, lines = at_the_merge_point(open_change(report, number)), reason_lines(reason)
    if label.lower() in (change.get("labels") or []):
        raise Refused("That change is already in the bin.")
    send(gh, f"issues/{number}/labels", {"labels": [label]}, opener)
    try:
        send(gh, f"issues/{number}/comments", {"body": "\n".join([f"Sent to the bin by {'@' + who if who else 'a person'} from the Open Factory Floor app: rejected as it stands.", "", *[f"- {line}" for line in lines]])}, opener)
    except Refused as e:
        return {"did": "bin", "change": number, "label": label, "reason_posted": False, "note": f"It is in the bin, but your reason could not be posted ({e}) Add it on GitHub."}
    return {"did": "bin", "change": number, "label": label, "reason_posted": True}


def out_of_the_bin(gh, cfg: dict, report: dict, number: int, opener=urllib.request.urlopen) -> dict:
    """Take a request or a change that a person put in the bin back out: remove the bin's label. It goes back to
    its hopper, or back onto the line. Only for what is there by the label; what the factory put in the bin
    itself (a release that went wrong, a change sent back too often) leaves when its cause is dealt with."""
    try:
        label = ((hoppers.settings(cfg) or {}).get("bin") or {}).get("label")
    except hoppers.HopperError as e:
        raise Refused(f"The factory file's hoppers cannot be used: {e}") from e
    found = report.get("hoppers") if isinstance(report.get("hoppers"), dict) else {}
    item = next((i for i in (found.get("bin") or {}).get("items") or [] if i.get("number") == number), None)
    if item is None:
        raise Refused("That is not in the bin now. Read the project again.")
    if not label or item.get("kind") != "by_hand":
        raise Refused("That is in the bin by the factory's own reckoning, not by a person's label: it leaves when what put it there is dealt with.")
    send(gh, f"issues/{number}/labels/{urllib.parse.quote(label, safe='')}", None, opener, method="DELETE")
    return {"did": "out-of-the-bin", "number": number, "label": label, "change": bool(item.get("change"))}


# ── what is decided on: GitHub at the press (0.145.0) ──────────────────────────────────────────────────────────────
# THE RULE. What the floor keeps (its last reading, everybody's newest reading behind a door) is for SHOWING a
# signed-in person their page, and for nothing else. Nothing is decided on it alone. Every deciding route reads
# GitHub at the moment of the press, with the person's own access, and GitHub's answer is what decides:
#   merge          sent with the head shown (`sha`): GitHub refuses a head that has moved, or the project's own rules
#                  not met (a review status that no longer passes, where the rules require it), and that refusal is
#                  what the person is told;
#   send back      a record for the head shown, and no other: the gate reads it for that version alone;
#   bin, out of it the label given or taken away on GitHub; taking it away is refused by GitHub when it is not there;
#   release        a workflow can always be started, so GitHub is no lock: the line is read afresh (_release_now) and
#                  nothing is started unless GitHub's account of its runs says the release shown is still held;
#   go-ahead       a label can always be given, so the request is read afresh (_waiting_now) and refused unless it
#                  is open, still in its hopper, without the label, and unchanged since the reading shown;
#   the Request page's Accept, Send it back, cancel and send read GitHub afresh already (intake.Page).
# The connector, the status report and the event sinks read GitHub as they always did; none reads what the floor
# keeps. (docs/APP.md, "What is decided on")
CHANGED = "it has changed since this page read it: read the project again and look at it once more"


def _issue_now(gh, number) -> dict:
    try:
        issue = gh.get(f"issues/{int(number)}")
    except urllib.error.HTTPError as e:
        if e.code in (404, 410):
            raise Refused("That is not on GitHub now. Read the project again.") from None
        raise Refused(f"GitHub could not be asked about it just now (HTTP {e.code}), so nothing was sent. Try again in a moment.") from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException, ValueError):
        raise Refused("GitHub could not be asked about it just now, so nothing was sent. Try again in a moment.") from None
    if not isinstance(issue, dict):
        raise Refused("GitHub's answer about it could not be read, so nothing was sent.")
    return issue


def _labels(thing: dict) -> list[str]:
    return [str(lb.get("name") or "").lower() for lb in thing.get("labels") or [] if isinstance(lb, dict)]


JUST_NOW = "Something has just happened to that change on GitHub, so nothing was sent. Try again in a moment."
FINDINGS_HOLD = 600              # seconds that findings from somebody the gate does not count hold a merge up: anybody may write a comment of that shape


def _now() -> float:
    """The time of day. (A floor's own clock may count from when it was started.)"""
    return time.time()


def _written(comment: dict) -> str:
    return max(comment.get("created_at") or "", comment.get("updated_at") or "")


def _young(comment: dict, now: float) -> bool:
    """Was this written, or edited, less than FINDINGS_HOLD ago? Dated later than now, or not to be read as a time: yes."""
    written = _written(comment)
    try:
        return now - datetime.datetime.fromisoformat(written.replace("Z", "+00:00")).timestamp() < FINDINGS_HOLD
    except (ValueError, TypeError):
        return True


class _Answered:
    """`gh`, for review_gate.trust_writers: an answer that does not say what somebody may do is no answer, and is never read as "may not"."""

    def __init__(self, gh):
        self.gh = gh

    def get(self, path: str) -> dict:
        answer = self.gh.get(path)
        if not (isinstance(answer, dict) and isinstance(answer.get("permission"), str)):
            raise ValueError("GitHub's answer does not say what that account may do")
        return answer


def _hold(gh, cfg: dict, findings: list[dict], now: float) -> bool:
    """Do these findings, which the gate's last word may not have taken in, hold a merge up? For ten minutes, whoever wrote them. After
    that, only if the gate would count one of them, by its own rule (review_gate.trust_writers): the owner's, a writer's (a person's
    "Send back" is theirs), the automatic reviewer's (by its account: a floor has no key to check its proof with). Those hold until the
    gate has spoken, however long its run takes. GitHub is asked only then, once for each account. When it cannot be, this raises, and nothing is sent."""
    if any(_young(c, now) for c in findings):
        return True
    counted = review_gate.trust_writers(_Answered(gh), findings, (cfg.get("review") or {}).get("automatic"), lambda c: True)
    return any(c.get("author_association") in (*review_gate.TRUSTED_ASSOCIATIONS, review_gate.AUTOMATIC) for c in counted)


def newest_now(gh, cfg: dict, pr: dict, recorded: str | None = None) -> list[dict]:
    """What GitHub's records say now of the newest version of `pr`, as just read, and of no other: its review and its tests
    (events.head_review_events). For a merge: one page each of its comments and that commit's statuses, and its tests.
    Refused, to be pressed again, while they do not go together: something came of it within this second; the review gate is
    working it out; or its records are no longer what the gate read when it said the version passed. (A record taken away, edited or
    added makes the gate run again, which takes it seconds to a minute. Findings it has not taken in hold the merge up: `_hold`.)"""
    from . import events
    now = _now()
    number, head, late = pr["number"], ((pr.get("head") or {}).get("sha") or "").lower(), []
    comments, statuses = gh.pages(f"issues/{number}/comments", events.MAX_COMMENTS), gh.pages(f"commits/{head}/statuses", events.MAX_STATUSES)
    own = events.head_review_events(gh, cfg, pr, statuses, comments, recorded=recorded, settle=1, tests=True, unsettled=late)
    said = max((s for s in statuses if s.get("context") == review_gate.CONTEXT), key=lambda s: (s.get("created_at") or "", s.get("id") or 0), default={})
    code, about = events.decision(said.get("state") or "", said.get("description"))[1], events.shared_with(said.get("description"))[0]
    records = [(c, marker[1]) for c, marker in ((c, review_gate.parse_marker(c.get("body"))) for c in comments) if marker and marker[0] == head]
    gone = code in ("review.pass", "review.pass_unattended") and about in (None, number) and not any(verdict == review_gate.PASS for _, verdict in records)
    # (In the gate's very second too: it cannot be told which was first.)
    since = [c for c, verdict in records if verdict == review_gate.FINDINGS and _written(c) >= (said.get("created_at") or "")] if said.get("state") == "success" else []
    if late or code == "review.judging" or gone or _hold(gh, cfg, since, now):
        raise Refused(JUST_NOW)
    return own


def change_now(gh, cfg: dict, report: dict, number) -> dict:
    """An open change as GitHub says it is NOW, for `merge` to judge: the pull request, and what is recorded of its newest
    version (`newest_now`). Refused unless that is the version the page showed (`report`)."""
    from . import status
    shown = next((c for c in report.get("open") or [] if c.get("number") == number), None) if type(number) is int else None
    if shown is None:
        raise Refused("That change is not open now. Read the project again: it may have been merged already.")
    try:
        pr = gh.get(f"pulls/{number}")
        head, branch = ((pr.get("head") or {}).get("sha") or "").lower(), (cfg.get("raw") or {}).get("branch")
        if pr.get("state") != "open" or branch and (pr.get("base") or {}).get("ref") != branch:
            raise Refused("That change is not open on GitHub now. Read the project again.")
        if head != shown.get("head"):
            raise Refused(f"That change {CHANGED}.")
        return {**status.as_open(pr, newest_now(gh, cfg, pr), gh.repo), "head": head, "clashes": pr.get("mergeable") is False}
    except Refused:
        raise
    except Exception as e:  # noqa: BLE001  nothing has been sent: said in words
        raise Refused("GitHub could not be asked how that change stands just now, so nothing was sent. Try again in a moment.") from e


REVIEWER_START = "factory-reviewer.yml"      # the starter's file, and the only one this starts: no setting and no request names another


def review_now(gh, cfg: dict, report: dict, number: int, opener=urllib.request.urlopen, shown=None) -> dict:
    """Start the AI reviewer on change `number`, at the version the page showed (`shown`), while GitHub says now that it
    still waits for its review and no review is running. A review spends the project's AI key, so each doubt refuses. The
    reviewer then looks again for itself (reviewer.plan): a version with a record is not reviewed twice."""
    if not (cfg.get("review") or {}).get("automatic"):
        raise Refused("No AI reviews changes on this project, so there is nothing to start.")
    if not (isinstance(shown, str) and release_gate.SHA.fullmatch(shown)):
        raise Refused(f"Which version of that change you were shown is not known: {CHANGED}.")
    change = change_now(gh, cfg, report, number)
    if change["head"] != shown:
        raise Refused(f"That change {CHANGED}.")
    if change.get("draft"):
        raise Refused("That change is a draft: its author has not offered it yet.")
    try:
        binned = ((hoppers.settings(cfg) or {}).get("bin") or {}).get("label")
    except hoppers.HopperError:
        binned = None
    if change.get("stands") not in ("waiting", "quiet") or binned and binned.lower() in (change.get("labels") or []):
        raise Refused("That change is not waiting for its review now. Read the project again.")
    if change.get("tests") == "failed":
        raise Refused("That change's tests failed, so your AI would not review it.")
    try:
        # (The reviewer passes over an outsider's change unless forced, and this never forces. The builder's are the project's own.)
        author = str((gh.get(f"pulls/{number}").get("user") or {}).get("login") or "")
        ours = change.get("item") or (gh.get(f"collaborators/{urllib.parse.quote(author, safe='')}/permission") or {}).get("permission") in review_gate.WRITE_PERMISSIONS
        # GitHub does not say which change a reviewer's run is for, so any that has not finished refuses.
        runs = gh.get(f"actions/workflows/{REVIEWER_START}/runs?per_page=30")["workflow_runs"]
        going = any(run.get("status") != "completed" for run in runs)
        branch = gh.get("")["default_branch"]
        if not (isinstance(branch, str) and branch):
            raise ValueError("no default branch")
    except Exception as e:  # noqa: BLE001  nothing has been sent: said in words
        raise Refused("GitHub could not be asked about that change's review just now, so nothing was started. Try again in a moment.") from e
    if not ours:
        raise Refused("Its author cannot write to this project, so your AI does not review it by itself. Review it on GitHub.")
    if going:
        raise Refused("Your AI is reviewing now. Try again when it has finished.")
    send(gh, f"actions/workflows/{REVIEWER_START}/dispatches", {"ref": branch, "inputs": {"pr": str(number)}}, opener)
    return {"did": "review", "change": number, "head": shown}


def _waiting_now(gh, cfg: dict, report: dict, number, shown) -> dict:
    """A go-ahead is given to the request as it is NOW: open, still in the hopper it was shown in, without the label
    already, and exactly as the page showed it: GitHub's own time for it now (`updated_at`) is the time shown with it
    (`shown`, as the page sent it), so not edited, relabelled or commented on since. Nothing known of what was shown is
    never taken as "unchanged"."""
    if type(number) is not int:
        raise Refused("Which request?")
    if not (isinstance(shown, str) and events_time(shown)):
        raise Refused(f"Which version of that request you were shown is not known: {CHANGED}.")
    found = report.get("hoppers") if isinstance(report.get("hoppers"), dict) else {}
    hopper = next((h for h in found.get("hoppers") or [] for i in h.get("waiting") or [] if i.get("number") == number), None)
    if hopper is None:
        raise Refused("That request is not waiting in a hopper now. Read the project again.")
    try:
        wanted = hoppers.settings(cfg) or {}
    except hoppers.HopperError as e:
        raise Refused(f"The factory file's hoppers cannot be used: {e}") from e
    label = next((str(h.get("label") or "").lower() for h in wanted.get("hoppers") or [] if h.get("id") == hopper.get("id")), None)
    go = str(((wanted.get("builder") or {}).get("go")) or "").lower()
    issue = _issue_now(gh, number)
    labels = _labels(issue)
    if issue.get("state") != "open" or "pull_request" in issue:
        raise Refused("That request is not open on GitHub now. Read the project again.")
    if not label or label not in labels:
        raise Refused("That request is no longer in that hopper on GitHub. Read the project again.")
    if go and go in labels:
        raise Refused("That request has the go-ahead already.")
    if issue.get("updated_at") != shown:
        raise Refused(f"That request {CHANGED}.")
    return issue


def _release_now(gh, cfg: dict, line_id, shown) -> dict:
    """A release is started only while GitHub's own account of the line's runs says the gate is holding one for a
    person NOW, and it is the one the page showed the person (`shown`, as the page sent it: when the gate held it,
    and what it carries): not one that has gone out since, nor a later one. Nothing known of what was shown is never
    taken as "the same". Returns GitHub's account of what is held."""
    import datetime
    from . import kept, status
    if not isinstance(line_id, str):
        raise Refused("Which line?")
    if not (isinstance(shown, dict) and isinstance(shown.get("when"), str) and events_time(shown["when"]) and isinstance(shown.get("carries"), list)
            and all(type(n) is int for n in shown["carries"])):
        raise Refused(f"Which release you were shown is not known: {CHANGED}.")
    when = datetime.datetime.now(datetime.timezone.utc)
    stamp = when.strftime("%Y-%m-%dT%H:%M:%SZ")
    since = (when - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        # One reading of the line, here and now: a finished run's jobs, once held, are not asked again (they cannot
        # change); the list of runs is asked again, conditionally.
        lines = status.release_lines(kept.Reading(gh), cfg, since, stamp, when, batch=False)
    except Exception:  # noqa: BLE001  nothing has been sent: said in words
        lines = None
    if lines is None:
        raise Refused("GitHub could not be asked how that line stands just now, so nothing was sent. Try again in a moment.")
    now = next((ln.get("now") for ln in lines if ln.get("line") == line_id), None)
    if now and now.get("what") == "releasing":
        raise Refused("That line is being released now.")
    if not now or now.get("what") not in ("held", "failed"):
        raise Refused("Nothing is held on that line on GitHub now. Read the project again: it may have been released already.")
    if (now.get("when"), sorted(now.get("carries") or [])) != (shown["when"], sorted(shown["carries"])):
        raise Refused(f"What is held on that line: {CHANGED}.")
    return now


def events_time(text: str) -> bool:
    """Is this one of GitHub's times, as the floor's readings give them (2026-01-16T12:00:00Z)?"""
    import re
    return bool(re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", text))

