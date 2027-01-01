"""The record of every step: a building's events (spec/event-format.md), written out from what GitHub already holds.

    python3 -m factory.events export --limit 30 > events.jsonl     # the pull requests changed most recently
    python3 -m factory.events export --pr 12                        # one pull request
    python3 -m factory.events check < events.jsonl                  # is every line a well-formed event?
    python3 -m factory.events send                                  # send them to the factory file's sinks (sinks.py)

Nothing is stored anywhere new. A pull request, its commits and the statuses the review gate set are already a
dated, append-only history; `export` reads it and writes one event for each step. That means the record can be made
again at any time, covers the time before it was first asked for, and needs no secret beyond a token that can read
the repository.

It covers the change itself (opened, new commits, merged, closed), the review station, and the checks station:
for each commit, whether the checks the factory file requires passed or failed, as GitHub has them when the record
is written out (not every run there has been: see "Test results" in docs/EVENTS.md).

Every event's `id` is worked out from GitHub's own id for the thing it is made from (a status, a pull request),
which never changes. What an event says happened (its type, time, change, station, outcome and reason) is fixed with
it, and nothing that can be edited afterwards, such as a title, is carried. So exporting twice gives the same events
with the same ids, and a reader that keeps one event for each id can be fed overlapping exports (the spec's "repeats
are harmless").

Nothing from the last minute is written: a second that is still going on has not shown everything that happens in
it. The next export has it.

Two things are read as they are at the time of the export, and so can differ between two exports of one event: who
(`actor`), since an account can be renamed and a record's marker can be edited, and the link (`evidence`), since a review record can be deleted, after
which the gate is named in its place, and a repository can be renamed. And a later export can lack events an
earlier one had; docs/EVENTS.md lists the ways known (a force-push, an earlier close, commits shared with another
pull request, a deleted review record, a pull request leaving the list that is read).

The review station's name is part of the ids. Rename it in the factory file and the same history comes out as new
events with new ids, beside the ones an earlier export gave.

What it cannot see, because GitHub does not keep it or the gate never said it:
  - when a commit was pushed. `change.updated` carries the commit's own date, which the author's machine set;
  - commits that a force-push removed from a pull request, and whatever was decided about them;
  - a review of a commit that was no longer the head when the gate next ran: the gate set no status for it;
  - which commit was a pull request's head at a given time: so the gate's statuses are read only on the commit
    that is its head now and on commits a review record posted on it (by anyone) names. An earlier head nobody
    reviewed leaves no review events;
  - who an account is. A person's login may be driven by an agent. A review record can say so itself (`by=agent`
    in its marker), and then the review is the agent's, posted from that account: the record's own word, unproven.
What the review station decided is read from the statuses the gate set. A status is not signed: anyone who can write to
the repository can set one under the gate's name, and it will be read as the gate's.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse

from . import config, kept, release, release_gate, review_gate, watch

SPEC = "factory.event/0.1"
TYPES = ("change.opened", "change.updated", "change.closed", "station.entered", "station.finished", "change.merged",
         "change.sorted", "shipment.held", "shipment.started", "shipment.landed", "shipment.rolled_back",
         "action.needed", "action.cleared")
OUTCOMES = ("pass", "sent_back", "failed", "held", "skipped", "error")
ACTOR_KINDS = ("agent", "person", "system")
ACCOUNT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}(?:\[bot\])?")     # a GitHub account's name, as status.py shows one
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?Z\Z")


def is_time(text) -> bool:
    """A real UTC moment written as the spec asks."""
    if not isinstance(text, str) or not TIME.match(text):
        return False
    try:
        datetime.datetime.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return True
MAX_COMMITS = 250                # GitHub lists at most this many commits of a pull request
MAX_STATUSES = 1000              # statuses read for one commit, newest first, under every name
MAX_COMMENTS = 10_000            # comments read for one pull request
AT_ONCE = 6                      # pull requests read side by side
SETTLE_SECONDS = 60              # nothing newer than this is written: see export

# What the review gate's status says, by the words review_gate.decide gives it. (kind, reason code, plain sentence)
SKIPPED, PASSED, SENT_BACK, PERSON, WAITING, ERROR, UNKNOWN = "skipped", "pass", "sent_back", "person", "waiting", "error", "unknown"
JUDGING = "judging"              # the gate's own "being judged" status: a moment on the way to an answer, not an event
DECISIONS = (
    ("No code changed", SKIPPED, "review.not_needed", "No reviewed file changed, so no review was needed"),
    ("Review record for ", PASSED, "review.pass", "A review of this commit recorded a pass"),
    (review_gate.ALONE + ":", PASSED, "review.pass_unattended",
     "Passed by the automatic review alone: unattended mode is on, and without it this change would have needed a person's review"),
    ("Review of ", SENT_BACK, "review.findings", "A review of this commit recorded blocking findings"),
    (review_gate.LESSONS_ACCEPTED + ":", PASSED, "review.lessons_accepted",
     "The factory's own lessons edit passed the program's checks and the lessons check: it may merge with no person (lessons.merge_when_clean)"),
    ("Automatic review passed ", PERSON, "review.person_needed", "The automatic review passed; this change also needs a person's review"),
    ("The review record is older than commit ", WAITING, "review.waiting", "Waiting for a review of this commit"),
    (review_gate.OTHER_DIFFERENCE + " ", WAITING, "review.waiting", "Waiting for a review of this commit"),
    ("Review is for ", WAITING, "review.waiting", "Waiting for a review of this commit"),
    ("Review marker is malformed", WAITING, "review.waiting", "Waiting for a review of this commit"),
    ("No independent review recorded for ", WAITING, "review.waiting", "Waiting for a review of this commit"),
)


UNATTENDED_RELEASE = "Released without a person: unattended mode is on, and without it the gate would have held this for one"
BATCH_RELEASE = "Asked for as a batch: what was waiting on the line went together, and the gate judged it as a merge"

SHARED = re.compile(r"#(\d+) into [^:]*: ")


def shared_with(description: str | None) -> tuple[int | None, str]:
    """(pull request number or None, the rest). When several open pull requests have the same head commit the gate
    sets one status for the commit, for the one that is worst off, and names it at the front (review_gate.evaluate)."""
    m = SHARED.match(description or "")
    return (int(m.group(1)), (description or "")[m.end():]) if m else (None, description or "")


def decision(state: str, description: str | None) -> tuple[str, str, str]:
    """(kind, reason code, sentence) for one status the gate set, with any pull request named at its front taken off."""
    description = shared_with(description)[1]
    if state == "pending" and description == review_gate.JUDGING:
        return JUDGING, "review.judging", "The gate is working out how much care the change needs"
    if state == "error" and (description or "").startswith("Gate could not decide"):
        return ERROR, "review.error", "The review gate could not decide"
    for start, kind, code, text in DECISIONS:
        if (description or "").startswith(start) and state == ("success" if kind in (SKIPPED, PASSED) else "failure"):
            return kind, code, text
    return UNKNOWN, "review.status_unrecognised", "A status was set under the gate's name in words the gate does not use"


def event_id(*parts) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:32]


def actor_of(user: dict | None, automatic: dict | None = None) -> dict | None:
    """Who did it, as far as an account says. The automatic reviewer's account is an agent; another bot is `system`."""
    login = (user or {}).get("login")
    if not login:
        return None
    if automatic and login == automatic.get("account") and (user or {}).get("type") == "Bot":
        return {"kind": "agent", "id": login}
    return {"kind": "system" if (user or {}).get("type") == "Bot" else "person", "id": login}


def reviewer_of(comment: dict | None, automatic: dict | None = None) -> dict | None:
    """Who did a review, as its record says. A record posted from a person's account whose marker says `by=agent`
    was done by an agent working through that account: {"kind": "agent", "via": the account}. That is the record's
    own statement, made by whoever posted it; nothing proves it. The automatic reviewer is known by its account and
    signature, never by what a marker says, and a marker cannot make a person of a bot."""
    actor = actor_of((comment or {}).get("user"), automatic)
    if actor and actor["kind"] == "person" and review_gate.stated_reviewer((comment or {}).get("body")) == "agent":
        return {"kind": "agent", "via": actor["id"]}
    return actor


def agent_words(actor: dict, named) -> str:
    """An agent that reviewed, in words. `named` turns an account into the name the caller shows (or None)."""
    if "via" not in actor:
        return "the automatic reviewer"
    return f"an independent agent, posted from {named(actor.get('via')) or 'a person'}'s account"


class Writer:
    """Makes the events of one building, each with the fields every event carries.

    An event's id comes from `source`: GitHub's own id for the thing the event is made from (a status, a pull
    request's number), with a word for which event of that thing it is. Those ids never change and are never
    reused, so two statuses in one second are two events, and the same history gives the same id in every export.
    The pull request's number is part of it too: a status on a head commit that two open pull requests share is
    read for each of them."""

    def __init__(self, factory: str, building: str, recorded: str):
        self.base = {"spec": SPEC, "factory": factory, "building": building, "line": None}
        self.recorded, self.events = recorded, []
        self.made_by: dict = {}      # {event id: the page the status it was made from names}: never part of an event
        self.authors: dict = {}      # {pull request: who wrote its commits (commit_authors)}: never part of an event
        self.pushed: dict = {}       # {commit: whether the builder's record job marked it as pushed (pushed_mark)}: read with the gate's statuses
        self.by = None

    def add(self, type_: str, time: str | None, number: int, commit: str | None, source: tuple, **more) -> None:
        if not time:
            return
        change = {"number": number, **({"commit": commit} if commit else {})}
        event = {**self.base, "id": event_id(self.base["building"], number, *source),
                 "time": time, "recorded": self.recorded, "change": change, "type": type_}
        event.update({k: v for k, v in more.items() if v is not None})
        self.events.append(event)
        if self.by:
            self.made_by[event["id"]] = self.by


    def add_line(self, type_: str, time: str | None, line: str, source: tuple, **more) -> None:
        """An event on a line: a release held, started, landed or undone. It is about a shipment, not one change."""
        if not time:
            return
        event = {**self.base, "line": line, "id": event_id(self.base["building"], "line", line, *source),
                 "time": time, "recorded": self.recorded, "type": type_}
        event.update({k: v for k, v in more.items() if v is not None})
        self.events.append(event)


# ── the release line ───────────────────────────────────────────────────────────────────────────────────────────────
MAX_RELEASE_RUNS = 50
MERGE_LINE = re.compile(r"Merge pull request #([0-9]{1,9}) |.*\(#([0-9]{1,9})\)\Z")
WATCH_SAID = re.compile(r"line=([A-Za-z0-9_-]{1,40}) outcome=([a-z-]{1,20})(?: run=([0-9]{1,20}))?\Z")
WATCH_ENDS = {"undone": ("watch.undone", "The watch found the live system unwell, and the release was undone"),
              "undo-failed": ("watch.undo_failed", "The watch found the live system unwell, and the undo did not finish"),
              "not-undone": ("watch.not_undone", "The watch found the live system unwell; there is no undo, so the release is still live"),
              "superseded": ("watch.superseded", "The watch found the live system unwell, but the line had been released again, so nothing was undone"),
              "lost": ("watch.lost", "The watch could not look at the live system, so the release was not watched")}


def carried(gh, last: str | None, head: str) -> list[int]:
    """The pull requests a release carries: those whose merges lie between the last release and this commit, read
    from the commits' first lines (GitHub's own merge and squash messages). With no last release, this commit's.
    A best reading: a commit pushed without a pull request carries no number, and at most 250 commits are read."""
    # Two commits compared by their ids, and one commit, never change: on the floor's reading they are not asked
    # again once held (kept.final). Anything not named by a whole id is asked as ever.
    whole = lambda sha: isinstance(sha, str) and bool(release_gate.SHA.fullmatch(sha))      # noqa: E731
    try:
        if last:
            commits = (kept.final(gh, f"compare/{last}...{head}") if whole(last) and whole(head) else gh.get(f"compare/{last}...{head}")).get("commits")
        else:
            commits = [kept.final(gh, f"commits/{head}") if whole(head) else gh.get(f"commits/{head}")]
    except urllib.error.HTTPError:
        return []
    found = []
    for c in commits if isinstance(commits, list) else []:
        first = str(((c or {}).get("commit") or {}).get("message") or "").split("\n", 1)[0].strip()
        m = MERGE_LINE.match(first)
        if m:
            found.append(int(m.group(1) or m.group(2)))
    return sorted(set(found))


def watch_ended(gh, jobs: list, line_id: str, of_run: bool = False):
    """What the watch concluded in a run that failed, from the notice it left on its job. None when no job has one.
    With `of_run`, the answer is (what it concluded, the id of the release run it says it watched)."""
    # v0.124.0: a job GitHub stopped (cancelled, out of time) is read too, and an undo said to be starting with no word
    # of how the watch ended is an undo that did not finish: never "nothing was undone"
    undoing = None
    for job in jobs:
        if job.get("conclusion") not in ("failure", "cancelled", "timed_out") or type(job.get("id")) is not int:
            continue
        try:
            # A finished job's notes are what it left: they do not change (kept.final, on the floor's reading).
            notes = kept.final(gh, f"check-runs/{job['id']}/annotations?per_page=50")
        except urllib.error.HTTPError:
            continue
        for note in notes if isinstance(notes, list) else []:
            title = (note or {}).get("title")
            m = WATCH_SAID.match(str((note or {}).get("message") or "").strip()) if title in (watch.NOTICE, watch.UNDOING) else None
            if not m or m.group(1) != line_id:
                continue
            if title == watch.NOTICE:
                return (m.group(2), m.group(3)) if of_run else m.group(2)
            undoing = undoing or ("undo-failed", m.group(3))
    if undoing:
        return undoing if of_run else undoing[0]
    return None


def watches_apart(gh, line: dict, branch: str, limit: int) -> dict:
    """For a line whose watch runs in a workflow of its own: {release run id: (what the watch concluded, when, the
    watch run's page)} for the watches that ended badly, from the notices on that workflow's failed runs. Only
    runs that run a copy of the file a pull request had to bring in are read: those the release workflow started
    on the releasing branch (`workflow_dispatch`, since 0.91.0), and those GitHub started because the release
    workflow finished (`workflow_run`, before), which run the default branch's copy whatever branch the release was
    on. A started watch writes the release run's id into its notice only after proving that run is the release."""
    # A watch that ended badly fails its run; but the job that then starts the events workflow (release.telling) may
    # itself be cancelled or run out of time, and the run is then not listed as failed. Runs that so ended are read too.
    found: dict = {}
    listed = []
    for how in ("failure", "cancelled", "timed_out"):
        got = gh.get(f"actions/workflows/{line['watch']}/runs?status={how}&per_page={limit}")
        listed += [r for r in (got.get("workflow_runs") if isinstance(got, dict) else None) or []
                   if isinstance(r, dict) and r.get("conclusion") == how and (how == "failure" or release.may_have_told(r))]
    for run in listed:
        if run.get("conclusion") not in ("failure", "cancelled", "timed_out") or type(run.get("id")) is not int \
                or not (run.get("event") == "workflow_run" or (run.get("event") == "workflow_dispatch" and run.get("head_branch") == branch)):
            continue
        jobs = [j for j in (run_jobs(gh, run) or {}).get("jobs") or [] if isinstance(j, dict)]
        said = watch_ended(gh, jobs, line["id"], True)
        if said and said[1]:
            link = run.get("html_url") if str(run.get("html_url") or "").startswith("https://") else None
            found.setdefault(said[1], (said[0], run.get("updated_at"), link))
    return found


def run_jobs(gh, run: dict):
    """A finished run's jobs. A run's jobs are those of its newest attempt; an attempt that has finished never changes
    (running it again is a new attempt, and the run is then listed as not finished). So on the floor's reading the
    jobs held are not asked for again while the run is listed as finished in the attempt they are of (kept.final)."""
    path = f"actions/runs/{run['id']}/jobs?per_page=100"
    attempt = run.get("run_attempt")
    if run.get("status") != "completed" or type(attempt) is not int:
        return gh.get(path)
    of_it = lambda said: isinstance(said, dict) and isinstance(said.get("jobs"), list) and all(      # noqa: E731
        isinstance(j, dict) and j.get("run_attempt") == attempt and j.get("status") == "completed" for j in said["jobs"])
    return kept.final(gh, path, of_it)


JOB_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")


def failed_at(jobs: list) -> str | None:
    """The one job of a run that failed, by its own name (what follows the last " / "), when there is exactly one
    and its name is plain. The name is the workflow file's, written by someone who may change the repository's
    automation. None when no job failed, several did, or the name is not plain: then nothing is guessed."""
    # The job that only starts the events workflow (release.telling) ran after the rest had ended: it is not counted.
    names = [str(j.get("name") or "").rsplit(" / ", 1)[-1].strip() for j in jobs if isinstance(j, dict) and j.get("conclusion") == "failure" and not release.telling(j)]
    # The factory's own jobs (its gate, its watch) are not stations of the project's: what they said is read elsewhere.
    return names[0] if len(names) == 1 and JOB_NAME.fullmatch(names[0]) and names[0] not in (release.GATE_JOB, "watch") else None


def release_events(out: Writer, gh, line: dict, branch: str, limit: int, requests_of=None, going: dict | None = None) -> None:
    """One line's releases, from GitHub's account of the runs of its release workflow: for each run in which the
    factory's gate decided, whether it held, and if it let the release go, how the run ended. Read as the gate
    itself reads them (release.py), by the names of the reusable workflow's jobs."""
    listed = gh.get(f"actions/workflows/{line['workflow']}/runs?branch={urllib.parse.quote(branch, safe='')}&per_page={limit}")
    runs = [r for r in (listed.get("workflow_runs") if isinstance(listed, dict) else None) or []
            if isinstance(r, dict) and r.get("status") == "completed" and r.get("head_branch") == branch and r.get("event") in ("push", "workflow_dispatch")
            and type(r.get("id")) is int and type(r.get("run_number")) is int and isinstance(r.get("head_sha"), str) and release_gate.SHA.fullmatch(r["head_sha"])]
    if going is not None:
        # Only one started by hand: a merge's run may yet stop at the gate, and which it will do is not known from the list.
        by_hand = [r for r in (listed.get("workflow_runs") if isinstance(listed, dict) else None) or [] if isinstance(r, dict) and r.get("status") in release.UNFINISHED
                   and r.get("head_branch") == branch and r.get("event") == "workflow_dispatch" and type(r.get("run_number")) is int]
        if by_hand:
            going[line["id"]] = max(by_hand, key=lambda r: r["run_number"])
    last, apart = None, watches_apart(gh, line, branch, limit) if line.get("watch") else {}

    def watch_news(run, shipment, where, ended, when, link, broke=None):
        """How a release ended when it did not end well: undone, or one of the ways it was not."""
        ended = ended if ended in WATCH_ENDS else None      # words a later watch might use are not guessed at
        code, text = WATCH_ENDS.get(ended, ("release.failed", "The release did not finish"))
        if ended == "undone":
            out.add_line("shipment.rolled_back", when, line["id"], (run["id"], "rolled_back"), shipment=shipment, evidence=link,
                         data=where, reason={"code": code, "text": text})
        else:
            out.add_line("station.finished", when, line["id"], (run["id"], "finished"), shipment=shipment, evidence=link, data=where,
                         station="watch" if ended else broke or "release", outcome="error" if ended == "lost" else "failed", reason={"code": code, "text": text})

    # Each run's jobs are one request; read a few side by side, as the changes are, and not one after another.
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(AT_ONCE, len(runs) or 1)) as pool:
        jobs_of = dict(zip([r["id"] for r in runs], pool.map(lambda r: run_jobs(gh, r), runs)))
    def parts(run):
        """A run's jobs, its gate's answer if it gave one, its go job if the gate said go, and whether there was nothing to release."""
        jobs = [j for j in (jobs_of[run["id"]] or {}).get("jobs") or [] if isinstance(j, dict) and isinstance(j.get("name"), str)]
        gate = [j for j in jobs if j["name"].endswith(" / " + release.GATE_JOB) and j.get("conclusion") == "success"]
        go = [j for j in jobs if j["name"].endswith(" / " + release.go_job(line["id"])) and j.get("conclusion") == "success"]
        nothing = bool(go) and any(isinstance(s, dict) and s.get("name") == release.NOTHING_STEP and s.get("conclusion") == "success" for s in go[0].get("steps") or [])
        return jobs, gate, go, nothing

    def as_batch(go) -> bool:
        """Was this release asked for as a batch (`batch` typed)? (release.BATCH_STEP ran.)"""
        return bool(go) and any(isinstance(s, dict) and s.get("name") == release.BATCH_STEP and s.get("conclusion") == "success" for s in go[0].get("steps") or [])

    def alone(go) -> bool:
        """Did the gate let this release go only because unattended mode was on? (release.UNATTENDED_STEP ran.)"""
        return bool(go) and any(isinstance(s, dict) and s.get("name") == release.UNATTENDED_STEP and s.get("conclusion") == "success" for s in go[0].get("steps") or [])

    # What each run carried is a comparison with the release before it, one request each. Which comparisons are
    # wanted follows from the runs' jobs alone, so they are worked out first and asked side by side (and each once:
    # a held run and the by-hand run after it are the same comparison).
    wanted, since = [], None
    for run in sorted(runs, key=lambda r: r["run_number"]):
        jobs, gate, go, nothing = parts(run)
        if not gate:
            if release.concluded(run, (jobs_of[run["id"]] or {}).get("jobs")) == "failure" and failed_at(jobs):
                wanted.append((since, run["head_sha"]))
            continue
        if nothing:
            since = run["head_sha"]
            continue
        wanted.append((since, run["head_sha"]))
        if go and release.concluded(run, (jobs_of[run["id"]] or {}).get("jobs")) == "success":
            since = run["head_sha"]
    wanted = list(dict.fromkeys(wanted))
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(AT_ONCE, len(wanted) or 1)) as pool:
        known = dict(zip(wanted, pool.map(lambda pair: carried(gh, *pair), wanted)))
    # What a run carries is also everything the runs before it on this line carried and did not release (held, or
    # failed before or after the gate): from `last`, the comparison already holds them, but with no release before
    # (a new line) it holds only the run's own commit, and the work of an earlier held run would never be credited.
    # Emptied where `last` moves: a release that landed, or a run with nothing to release. No request is added.
    unreleased: list[int] = []
    carries = lambda a, b: sorted(set(unreleased) | set(known[(a, b)] if (a, b) in known else carried(gh, a, b)))      # noqa: E731

    for run in sorted(runs, key=lambda r: r["run_number"]):
        jobs, gate, go, nothing = parts(run)
        if not gate:
            # The gate never answered in this run: nothing was decided. But a run that FAILED before the gate was
            # stopped by a station of the project's own (its trial run, say), and that is worth knowing: the work
            # it carried was sent back to wait. Nothing was released, and the gate still counts from where it did.
            broke = failed_at(jobs)
            if release.concluded(run, (jobs_of[run["id"]] or {}).get("jobs")) == "failure" and broke:
                link = run.get("html_url") if str(run.get("html_url") or "").startswith("https://") else None
                unreleased = carries(last, run["head_sha"])
                out.add_line("station.finished", run.get("updated_at"), line["id"], (run["id"], "before-gate"), carries=unreleased, evidence=link,
                             data={"commit": run["head_sha"], "run": run["run_number"]}, station=broke, outcome="failed",
                             reason={"code": "release.before-gate", "text": "The release run failed before the gate"})
            continue
        link = run.get("html_url") if str(run.get("html_url") or "").startswith("https://") else None
        if nothing:
            last, unreleased = run["head_sha"], []   # nothing on the line needed releasing: no release, but the gate counts from here
            continue
        where = {"commit": run["head_sha"], "run": run["run_number"]}
        unreleased = carries(last, run["head_sha"])          # until this run is known to have released them
        common = {"carries": unreleased, "evidence": link, "data": where}
        shipment = f"{line['id']}-{run['run_number']}"
        if not go:
            out.add_line("shipment.held", gate[0].get("completed_at"), line["id"], (run["id"], "held"), **common,
                         reason={"code": "gate.hold", "text": "The release gate held this for a person"})
            continue
        # A start by hand is a person's, unless it was a batch start (release.BATCH_STEP ran): the gate took that as a
        # merge, and so does the record. A batch start can be made by any account, so who made it is not named here.
        asked = run.get("event") == "workflow_dispatch" and as_batch(go)
        by_hand = run.get("event") == "workflow_dispatch" and not asked
        who = (run.get("triggering_actor") or run.get("actor") or {}).get("login") if by_hand else None
        why = {"code": "gate.unattended", "text": UNATTENDED_RELEASE} if not by_hand and alone(go) else \
            {"code": "release.batch", "text": BATCH_RELEASE} if asked else None
        out.add_line("shipment.started", go[0].get("completed_at"), line["id"], (run["id"], "started"), shipment=shipment,
                     **{**common, "data": {**where, "started": "batch"} if asked else where},
                     actor={"kind": "person", **({"id": who} if who else {})} if by_hand else {"kind": "system"},
                     **({"reason": why} if why else {}))
        watched = apart.get(str(run["id"]))            # a watch in a workflow of its own, which ended badly
        if release.concluded(run, (jobs_of[run["id"]] or {}).get("jobs")) == "success":       # the job that only starts this workflow is passed over
            asked = sorted({n for change in unreleased for n in requests_of(change)}) if requests_of else []
            out.add_line("shipment.landed", run.get("updated_at"), line["id"], (run["id"], "landed"), shipment=shipment, evidence=link,
                         data={**where, "factory": {"requests": asked}} if asked else where)
            last, unreleased = run["head_sha"], []
            if watched:
                watch_news(run, shipment, where, *watched)
            continue
        if watched:
            watch_news(run, shipment, where, *watched)
        else:
            watch_news(run, shipment, where, watch_ended(gh, jobs, line["id"]), run.get("updated_at"), link, failed_at(jobs))


def export_releases(gh, cfg: dict, limit: int = 20, recorded: str | None = None, settle: int = SETTLE_SECONDS, requests: bool = False, going: dict | None = None) -> list[dict]:
    """The release events of every line whose entry in the factory file names its `workflow`, from each one's
    `limit` most recent runs, in order of time. Lines that name none, and a `lines` section the release gate
    cannot read, give nothing. `going`, where given, is filled in from the same lists: {line: its newest run started
    by hand that has not finished}."""
    now = datetime.datetime.strptime(recorded, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) if recorded \
        else datetime.datetime.now(datetime.timezone.utc)
    recorded = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    settled_until = (now - datetime.timedelta(seconds=max(1, settle))).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = cfg["raw"]
    building = raw["building"] if isinstance(raw.get("building"), str) and raw["building"] else gh.repo
    factory = raw["factory"] if isinstance(raw.get("factory"), str) and raw["factory"] else gh.repo.split("/")[0]
    branch = raw["branch"] if isinstance(raw.get("branch"), str) and raw["branch"] else "main"
    try:
        lines = [ln for ln in release_gate.lines(cfg) if ln.get("workflow")]
    except release_gate.GateError:
        return []
    out = Writer(factory, building, recorded)
    known: dict = {}
    requests_of = (lambda n: known.setdefault(n, closed_requests(gh, n))) if requests else None      # noqa: E731
    for line in lines:
        release_events(out, gh, line, branch, max(1, min(limit, MAX_RELEASE_RUNS)), requests_of, going)
    unique: dict = {}
    for e in out.events:
        if is_time(e["time"]) and e["time"][:19] + "Z" <= settled_until:
            unique.setdefault(e["id"], e)
    return sorted(unique.values(), key=lambda e: e["time"])


# ── the checks station: test results ───────────────────────────────────────────────────────────────────────────────
CHECK_COMMITS = 30               # of a pull request's commits, the newest this many have their checks read
CHECKS_GOOD = ("success", "neutral", "skipped")
CHECKS_BAD = ("failure", "timed_out", "action_required", "startup_failure", "stale")
CHECK_NAME = re.compile(r"[^\x00-\x1f\x7f]{1,100}")


def checks_stations(cfg: dict) -> list[tuple[str, list[str]]]:
    """[(the station's name, the checks it requires)] for each `uses: checks` station in the factory file."""
    found = []
    for station in (cfg.get("raw") or {}).get("intake") or []:
        if isinstance(station, dict) and station.get("uses") == "checks" and isinstance(station.get("station"), str) and isinstance(station.get("require"), list):
            names = [n for n in station["require"] if isinstance(n, str) and CHECK_NAME.fullmatch(n)]
            if names:
                found.append((station["station"], list(dict.fromkeys(names))[:50]))
    return found


def is_checks(event: dict) -> bool:
    """Is this a checks station's event (test results), not the review station's?"""
    return isinstance(((event.get("data") or {}).get("factory") or {}).get("checks"), dict)


def check_results(gh, sha: str, names: list[str]) -> dict:
    """{name: (good or bad or None, when the last of it finished, GitHub's ids for it, a page)} for a commit, as
    GitHub has it NOW. A name can be reported more than once: by two workflows (each run is a check suite of its
    own), and by a commit status as well. As the automatic reviewer reads them (reviewer.check_states): the newest
    run in each suite stands for that suite, and EVERY one of them, and any status of the name, must have passed.
    None means some part has not finished, or was cancelled, or there is none: not a result."""
    runs, page = [], 1
    while page <= 10:
        listed = gh.get(f"commits/{sha}/check-runs?filter=latest&per_page=100&page={page}")
        batch = (listed.get("check_runs") if isinstance(listed, dict) else None) or []
        runs += [r for r in batch if isinstance(r, dict) and isinstance(r.get("name"), str) and type(r.get("id")) is int]
        if len(batch) < 100:
            break
        page += 1
    # (0.145.0) The newest status of each name, from the commit's list of statuses (newest first), the very list the
    # review station's events are read from, and not from GitHub's "combined status": that answer carries the
    # repository's own fields (when it was last pushed to, how many issues it has), so it is new, and paid for, after
    # every push to any branch, where the list is answered "not modified" until a status is set on this commit.
    newest_first, seen = [], set()
    for st in gh.pages(f"commits/{sha}/statuses", MAX_STATUSES):
        if isinstance(st, dict) and isinstance(st.get("context"), str) and type(st.get("id")) is int and st["context"] not in seen:
            seen.add(st["context"])
            newest_first.append(st)
    statuses = newest_first
    found: dict = {}
    for name in names:
        newest: dict = {}
        for run in sorted((r for r in runs if r["name"] == name), key=lambda r: (str(r.get("started_at") or ""), r["id"])):
            newest[(run.get("check_suite") or {}).get("id")] = run
        parts = []                   # (good or bad or None, when, id, page)
        for run in newest.values():
            done = run.get("status") == "completed"
            verdict = True if done and run.get("conclusion") in CHECKS_GOOD else False if done and run.get("conclusion") in CHECKS_BAD else None
            parts.append((verdict, run.get("completed_at"), f"check-run {run['id']}", run.get("html_url")))
        for st in statuses:
            if st["context"] == name:
                verdict = True if st.get("state") == "success" else False if st.get("state") in ("failure", "error") else None
                parts.append((verdict, st.get("updated_at") or st.get("created_at"), f"status {st['id']}", st.get("target_url")))
        if not parts or any(p[0] is None or not is_time(p[1]) for p in parts):
            found[name] = None
            continue
        bad = [p for p in parts if not p[0]]
        link = next((p[3] for p in (bad or parts) if isinstance(p[3], str) and p[3].startswith("https://")), None)
        found[name] = (not bad, max(p[1][:19] + "Z" for p in parts), " ".join(sorted(p[2] for p in parts)), link)
    return found


def checks_events(out: Writer, gh, number: int, sha: str, stations: list, start: str | None, end: str | None) -> None:
    """One event for a checks station on one commit, once every check it requires has a result: passed, or failed
    with the names of those that failed. It says how the checks stand at the time of the export. A check that is
    run again gets a new id from GitHub, so a later export gives a new event in place of this one: a failure that
    was re-run to a pass on the same commit is then no longer in the record (docs/EVENTS.md)."""
    try:
        results = check_results(gh, sha, sorted({n for _, names in stations for n in names}))
    except urllib.error.HTTPError as e:
        if e.code not in (403, 404, 422):
            raise
        return                       # the token may not read checks (`checks: read`), or the commit is gone: no test results, the rest stands
    for station, names in stations:
        got = [results.get(n) for n in names]
        if any(g is None for g in got):
            continue                 # something is still running, was cancelled, or never ran: no result to record yet
        when = max(g[1] for g in got)
        if (start and when < start) or (end and when > end):
            continue                 # a result from outside the change's own life (a re-run after the merge, say)
        failed = [n for n, g in zip(names, got) if not g[0]]
        link = next((g[3] for g in got if (not g[0]) == bool(failed) and g[3]), None)
        out.add("station.finished", when, number, sha, ("checks", station, sha, *sorted(g[2] for g in got)), station=station,
                outcome="failed" if failed else PASSED, evidence=link,
                reason={"code": "checks.failed", "text": "Required checks failed: " + ", ".join(failed)} if failed else {"code": "checks.pass", "text": "Every required check passed"},
                data={"factory": {"checks": {"failed": failed, "passed": [n for n in names if n not in failed]}}})


CLOSING = """query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { pullRequest(number: $number) {
  merged mergeCommit { oid }
  closingIssuesReferences(first: 10) { nodes { number closed repository { nameWithOwner }
    timelineItems(itemTypes: [CLOSED_EVENT], last: 5) { nodes { ... on ClosedEvent { closer { __typename ... on PullRequest { number } ... on Commit { oid } } } } } } } } } }"""
MAX_REQUESTS = 10                # requests named for one change


def closed_requests(gh, number: int) -> list[int]:
    """The requests (issues of this repository) that GitHub records as closed by merged pull request `number`: in
    its closing references (`closingIssuesReferences`: a `Fixes #31` in its description, or an issue linked to it
    by hand), and closed, by GitHub's own account of the close, by this pull request or its merge commit. Not read
    from any text: an issue named in a description that this merge did not close, an issue in another repository,
    and a pull request are all left out. [] when GitHub cannot be asked, or this client cannot ask it (no GraphQL)."""
    ask = getattr(gh, "graphql", None)
    owner, _, name = str(getattr(gh, "repo", "")).partition("/")
    if ask is None or not owner or not name or type(number) is not int:
        return []
    try:
        found = ask(CLOSING, {"owner": owner, "name": name, "number": number})
        pr = (((found or {}).get("data") or {}).get("repository") or {}).get("pullRequest") or {}
    except (urllib.error.URLError, OSError, ValueError, AttributeError, TypeError):
        return []
    merge = ((pr.get("mergeCommit") or {}).get("oid") or "") if isinstance(pr, dict) else ""
    if not isinstance(pr, dict) or pr.get("merged") is not True:
        return []
    out = []
    for issue in ((pr.get("closingIssuesReferences") or {}).get("nodes") or [])[:MAX_REQUESTS]:
        if not isinstance(issue, dict) or type(issue.get("number")) is not int:
            continue
        if str((issue.get("repository") or {}).get("nameWithOwner") or "").lower() != gh.repo.lower():
            continue
        if issue.get("closed") is not True:
            continue                     # reopened since: not done, whatever closed it once
        closers = [((n or {}).get("closer") or {}) for n in ((issue.get("timelineItems") or {}).get("nodes") or []) if isinstance(n, dict)]
        if any((c.get("__typename") == "PullRequest" and c.get("number") == number) or (c.get("__typename") == "Commit" and merge and c.get("oid") == merge)
               for c in closers if isinstance(c, dict)):
            out.append(issue["number"])
    return sorted(set(out))


def lifetime(pr: dict) -> tuple[str, str | None]:
    """(opened, ended): `ended` is when it merged or was last closed, or None while it is open."""
    return pr.get("created_at") or "", pr.get("merged_at") or (pr.get("closed_at") if pr.get("state") == "closed" else None)


def review_events(out: Writer, gh, number: int, sha: str, station: str, context: str, records: list[dict], automatic,
                  opened: str | None = None, ended: str | None = None) -> None:
    """The review station's events for one commit, from the statuses the gate set on it, in the order GitHub gave
    them ids. The gate sets a status each time it runs, so a run of statuses that say the same thing is one event.

    A status belongs to a commit, not to a pull request, and a commit can be on more than one pull request. Only
    statuses set while this pull request was open (from `opened` to `ended`, when it has ended) are read; which
    commits are read at all is decided by the caller (see pull_request_events)."""
    listed = gh.pages(f"commits/{sha}/statuses", MAX_STATUSES)
    out.pushed[sha] = pushed_mark(listed)          # (v0.138.0) the builder's mark, from the very list read for the gate's
    statuses = [s for s in listed
                if s.get("context") == context and s.get("created_at") and s.get("id") is not None
                and (not opened or s["created_at"] >= opened) and (not ended or s["created_at"] <= ended)]
    last, waiting_for_person = None, False
    for s in sorted(statuses, key=lambda s: (s["created_at"], s["id"])):
        about = shared_with(s.get("description"))[0]
        if about is not None and about != number and s.get("state") != "success":
            # The commit is the head of several open pull requests, and this status speaks for another of them.
            # It says nothing about this one, which may be in a better state.
            continue
        kind, code, text = decision(s.get("state") or "", s.get("description"))
        # Words that are not the gate's are only "the same thing" when the state is the same too: a failure and then
        # a success in unknown words are two events, and the second is the one that lets the pull request merge.
        if kind == JUDGING:
            continue                 # passed over without a trace: what the gate says next is what happened
        said = (kind, s.get("state") if kind == UNKNOWN else None)
        if said == last:
            continue
        last, when, link = said, s["created_at"], s.get("target_url") if isinstance(s.get("target_url"), str) else None
        gate, src = {"kind": "system", "id": "review gate"}, ("status", s["id"], station)
        out.by = link                # what this status says made it: noted beside each event made from it, below
        if waiting_for_person and kind != PERSON:
            out.add("action.cleared", when, number, sha, (*src, "cleared"), station=station, actor=gate, evidence=link)
            waiting_for_person = False
        if kind == WAITING:
            out.add("station.entered", when, number, sha, (*src, "entered"), station=station, actor=gate, evidence=link)
        elif kind == PERSON:
            waiting_for_person = True
            out.add("action.needed", when, number, sha, (*src, "needed"), station=station, actor=gate, evidence=link,
                    reason={"code": code, "text": text}, assignees=[])
        elif kind in (PASSED, SENT_BACK):
            # The record the gate counted is not named in a status. The newest record for this commit with that
            # verdict, posted before the status, is taken to be it. This is read as it is now: see the module's notes.
            verdict = review_gate.PASS if kind == PASSED else review_gate.FINDINGS
            match = [c for c in records if c["marker"] == (sha.lower(), verdict) and (c.get("created_at") or "") <= when]
            comment = max(match, key=lambda c: (c.get("created_at") or "", c.get("id") or 0), default=None)
            out.add("station.finished", when, number, sha, (*src, "finished"), station=station, outcome=kind,
                    actor=reviewer_of(comment, automatic) or gate,
                    evidence=(comment or {}).get("html_url") or link,
                    reason={"code": code, "text": text} if kind == SENT_BACK or code == "review.pass_unattended" else None)
        elif kind == SKIPPED:
            out.add("station.finished", when, number, sha, (*src, "finished"), station=station, outcome="skipped", actor=gate,
                    evidence=link, reason={"code": code, "text": text})
        elif kind == ERROR:
            out.add("station.finished", when, number, sha, (*src, "finished"), station=station, outcome="error", actor=gate,
                    evidence=link, reason={"code": code, "text": text})
        else:
            # Not the gate's words: recorded as what the status claims, and marked, because it decides merging.
            passed = s.get("state") == "success"
            out.add("station.finished" if passed else "station.entered", when, number, sha, (*src, "finished" if passed else "entered"),
                    station=station, outcome="pass" if passed else None, actor=actor_of(s.get("creator")) or gate,
                    evidence=link, reason={"code": code, "text": text}, data={"factory": {"unrecognised_status": True}})
    out.by = None


def commit_authors(commits: list) -> dict:
    """Who wrote a pull request's commits, as GitHub names each commit's author: {"builder": how many were written
    as the workflow's own account (the builder writes as it), "others": how many by anybody else or by nobody GitHub
    knows, "whole": whether the list is all of them}. A commit's author is whatever the person who pushed it set,
    so this is a figure for the report, never a check that decides anything."""
    builder = sum(1 for c in commits if isinstance(c, dict) and ((c.get("author") or {}).get("login"), (c.get("author") or {}).get("type")) == (release.OWN_ACCOUNT, "Bot"))
    return {"builder": builder, "others": len(commits) - builder, "whole": len(commits) < MAX_COMMITS}


# The builder's word on a commit it pushed (builder.PUSHED_CONTEXT, from v0.129.0), set with the workflow's own token.
PUSHED_CONTEXT = "factory-builder/pushed"
OWN_ACCOUNT_ID = 41898282          # GitHub's numeric id of release.OWN_ACCOUNT (hoppers.OWN_ACCOUNT_ID)


def pushed_mark(statuses: list) -> bool:
    """As builder.pushed_by_builder decides it, from a commit's statuses as GitHub lists them (newest first): the
    newest PUSHED_CONTEXT status a success, set by the workflow's own account (by login, type and id). Only the
    workflow's token can set it so; a branch made by hand that copies the builder's marks has none."""
    newest = next((s for s in statuses if isinstance(s, dict) and s.get("context") == PUSHED_CONTEXT), None)
    creator = (newest or {}).get("creator") or {}
    return bool(newest) and newest.get("state") == "success" and creator.get("login") == release.OWN_ACCOUNT and creator.get("type") == "Bot" \
        and creator.get("id") == OWN_ACCOUNT_ID


def pull_request_events(out: Writer, gh, pr: dict, cfg: dict, context: str, requests: bool = False) -> None:
    number, opened = pr["number"], pr.get("created_at")
    review = cfg.get("review") or {}
    automatic, review_station = review.get("automatic"), str(review["station"]) if review.get("station") else None
    commits = gh.pages(f"pulls/{number}/commits", MAX_COMMITS)
    out.authors[number] = commit_authors(commits)
    dated = [(c["sha"], ((c.get("commit") or {}).get("committer") or {}).get("date")) for c in commits if c.get("sha")]
    link = pr.get("html_url") if isinstance(pr.get("html_url"), str) else None
    # Nothing that can be edited later (the title, the base branch) and nothing GitHub does not keep (which commit
    # was the head at that moment) goes on this event.
    out.add("change.opened", opened, number, None, ("pull request", number, "opened"), actor=actor_of(pr.get("user")), evidence=link)
    for sha, date in dated:
        if date and opened and date > opened:
            out.add("change.updated", date, number, sha, ("pull request", number, "commit", sha),
                    data={"factory": {"time_is": "the commit's own date, not when it was pushed"}})
    records = []
    if review_station:
        for c in gh.pages(f"issues/{number}/comments", MAX_COMMENTS):
            marker = review_gate.parse_marker(c.get("body"))
            if marker:
                # Whoever posted it. Whether an account "belongs" is not asked: GitHub answers that differently
                # for different readers and at different times, and the record must not depend on who exports it.
                records.append({**c, "marker": marker})
    head = (pr.get("head") or {}).get("sha")
    stations = checks_stations(cfg)
    if stations:
        # A commit's test results are about the code in it, whichever pull request it was pushed for.
        began, ended_at = lifetime(pr)
        for sha in list(dict.fromkeys([sha for sha, _ in dated] + ([head] if head else [])))[-CHECK_COMMITS:]:
            checks_events(out, gh, number, sha, stations, began, ended_at)
    if review_station:
        # The gate sets a status on a commit because it is the head of an open pull request, and GitHub does not keep
        # which commit was whose head when. A commit on this pull request's list may only ever have been the head of
        # another one (one branch built on another). So the statuses of a commit are read only when the commit is
        # known to have been this pull request's head: it is the head now, or a review record posted on this pull
        # request names it. A comment belongs to one pull request, so that link is certain; a reviewer does not
        # review, on this pull request, a commit that was never its head. (Anyone can post such a comment, though:
        # see "A review posted on the wrong pull request" in docs/EVENTS.md.)
        listed = [sha for sha, _ in dated] + ([head] if head else [])
        reviewed = {c["marker"][0] for c in records}
        ended = lifetime(pr)[1]
        for sha in dict.fromkeys(listed):
            if sha == head or sha.lower() in reviewed:
                review_events(out, gh, number, sha, review_station, context, records, automatic, opened, ended)
        if head and head in out.pushed and number in out.authors:
            out.authors[number]["pushed"] = out.pushed[head]     # whether its present version is the builder's own push
    if pr.get("merged_at"):
        asked = closed_requests(gh, number) if requests else []
        out.add("change.merged", pr["merged_at"], number, head, ("pull request", number, "merged"), actor=actor_of(pr.get("merged_by")),
                evidence=link, data={"factory": {"merge_commit": pr.get("merge_commit_sha"), **({"requests": asked} if asked else {})}})
    elif pr.get("state") == "closed":
        out.add("change.closed", pr.get("closed_at"), number, head, ("pull request", number, "closed", pr.get("closed_at")), evidence=link)


def head_review_events(gh, cfg: dict, pr: dict, statuses: list[dict], comments: list[dict], context: str = review_gate.CONTEXT,
                       recorded: str | None = None, settle: int = SETTLE_SECONDS, made_by: dict | None = None, tests: bool = False,
                       unsettled: list | None = None) -> list[dict]:
    """The review station's events on a pull request's present head commit, worked out exactly as `export` works
    them out, from the head commit's statuses and the pull request's comments as the caller read them (all of them:
    a list cut short gives other events). For a caller that must read little (sinks.own): no commit list, no
    checks, one commit. `tests` (0.160.9): the checks stations' on that commit as well, asked of GitHub here.
    `unsettled`: as `export`."""
    now = datetime.datetime.strptime(recorded, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) if recorded \
        else datetime.datetime.now(datetime.timezone.utc)
    recorded = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    settled_until = (now - datetime.timedelta(seconds=max(1, settle))).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = cfg["raw"]
    building = raw["building"] if isinstance(raw.get("building"), str) and raw["building"] else gh.repo
    factory = raw["factory"] if isinstance(raw.get("factory"), str) and raw["factory"] else gh.repo.split("/")[0]
    review = cfg.get("review") or {}
    station = str(review["station"]) if review.get("station") else None
    head = (pr.get("head") or {}).get("sha")
    if not station or not head or type(pr.get("number")) is not int:
        return []
    records = [{**c, "marker": review_gate.parse_marker(c.get("body"))} for c in comments if isinstance(c, dict)]
    records = [c for c in records if c["marker"]]

    class Given:                     # the statuses the caller read, where review_events asks for them
        @staticmethod
        def pages(path, limit):
            return [s for s in statuses if isinstance(s, dict)]
    out = Writer(factory, building, recorded)
    review_events(out, Given, pr["number"], head, station, context, records, review.get("automatic"), pr.get("created_at"), lifetime(pr)[1])
    if tests and checks_stations(cfg):
        checks_events(out, gh, pr["number"], head, checks_stations(cfg), *lifetime(pr))
    if made_by is not None:
        made_by.update(out.made_by)
    if unsettled is not None:
        unsettled.extend(e for e in out.events if e["time"][:19] + "Z" > settled_until)
    return settled(out.events, settled_until)


def export(gh, cfg: dict, numbers: list[int] | None = None, limit: int = 30, since: str | None = None,
           context: str = review_gate.CONTEXT, recorded: str | None = None, settle: int = SETTLE_SECONDS, made_by: dict | None = None,
           requests: bool = False, authors: dict | None = None, given: dict | None = None, unsettled: list | None = None) -> list[dict]:
    """The events of the named pull requests, or of the `limit` changed most recently (not before `since`), in order
    of time. Only pull requests into the factory file's `branch` are read, when it names one and none is named here.

    Nothing from the last `settle` seconds is written: a second that is still going on has not shown everything
    that happens in it, and GitHub's lists can run a little behind. The next export has it.

    `made_by`, when given, is filled with {event id: the page the gate's status it was made from names (its run)}
    for the review station's events: so the sender can tell which run made an event (sinks.py). `authors`, when
    given, is filled with {pull request: commit_authors}, from the commit list each is read with anyway.

    `given` (0.145.0): {number: the pull request as GitHub listed it in this same reading}, for a named change that
    need not be asked about once more (the floor's reading of open changes: status.gather). `unsettled`, when
    given, is filled with the events left out for being in the last `settle` seconds, so that a caller that keeps
    the events can cut them again later (status.read_changes)."""
    now = datetime.datetime.strptime(recorded, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) if recorded \
        else datetime.datetime.now(datetime.timezone.utc)
    recorded = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    settled_until = (now - datetime.timedelta(seconds=max(1, settle))).strftime("%Y-%m-%dT%H:%M:%SZ")
    raw = cfg["raw"]
    building = raw["building"] if isinstance(raw.get("building"), str) and raw["building"] else gh.repo
    factory = raw["factory"] if isinstance(raw.get("factory"), str) and raw["factory"] else gh.repo.split("/")[0]
    branch = raw["branch"] if isinstance(raw.get("branch"), str) and raw["branch"] else None
    out = Writer(factory, building, recorded)
    if numbers:
        prs = [(given or {}).get(n) or gh.get(f"pulls/{n}") for n in dict.fromkeys(numbers)]
    else:
        prs, page = [], 1
        while len(prs) < limit:
            batch = gh.get(f"pulls?state=all&sort=updated&direction=desc&per_page=100&page={page}")
            fresh = [p for p in batch if not since or (p.get("updated_at") or "") >= since]
            prs += [p for p in fresh if not branch or (p.get("base") or {}).get("ref") == branch]
            if len(batch) < 100 or len(fresh) < len(batch):
                break
            page += 1
        # The list leaves out who merged; one more read each gives it.
        prs = [gh.get(f"pulls/{p['number']}") if p.get("merged_at") else p for p in prs[:limit]]
    # Each pull request takes several requests, one after another, so a few are read side by side. Each has a writer
    # of its own, and they are joined in order of number, so the record comes out as if they had been read in turn.
    def one(pr: dict) -> list[dict]:
        mine = Writer(factory, building, recorded)
        pull_request_events(mine, gh, pr, cfg, context, requests)
        if made_by is not None:
            made_by.update(mine.made_by)
        if authors is not None:
            authors.update(mine.authors)
        return mine.events
    ordered = sorted(prs, key=lambda p: p["number"])
    if len(ordered) > 1:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(AT_ONCE, len(ordered))) as pool:
            for found in pool.map(one, ordered):
                out.events += found
    else:
        for pr in ordered:
            out.events += one(pr)
    if unsettled is not None:
        unsettled.extend(e for e in out.events if e["time"][:19] + "Z" > settled_until)
    return settled(out.events, settled_until)


def settled(found: list[dict], until: str) -> list[dict]:
    """The events up to `until`, each once, in order of time. Events of one second stay in the order they were worked
    out in, which for one station on one commit is the order GitHub recorded them: sorting them by kind could put a
    pass after the wait that followed it. (Python's sort keeps equal keys in their first order.)"""
    unique: dict = {}
    for e in found:
        if e["time"][:19] + "Z" <= until:
            unique.setdefault(e["id"], e)
    return sorted(unique.values(), key=lambda e: e["time"])


def pr_key(pr: dict) -> str:
    """What of a pull request its events are worked out from (pull_request_events), as one string: when any of it
    differs, its events are worked out again. (Its title, labels and the repository's own fields are not in it.)"""
    pick = lambda d, *keys: [(d or {}).get(k) for k in keys] if isinstance(d, dict) else None      # noqa: E731
    return json.dumps([pick(pr, "number", "state", "created_at", "merged_at", "closed_at", "html_url", "merge_commit_sha"),
                       pick(pr.get("user"), "login", "type", "id"), pick(pr.get("merged_by"), "login", "type", "id"),
                       pick(pr.get("head"), "sha"), pick(pr.get("base"), "ref")], sort_keys=True, default=str)


# ── checking an event ──────────────────────────────────────────────────────────────────────────────────────────────
def problems(event) -> list[str]:
    """What is wrong with one event against the spec's required fields and closed lists. Empty when nothing is."""
    if not isinstance(event, dict):
        return ["an event must be a JSON object"]
    found = []
    spec = event.get("spec")
    if not isinstance(spec, str) or not re.fullmatch(r"factory\.event/[0-9]+\.[0-9]+", spec):
        found.append("`spec` must be factory.event/ and a version")
    for name in ("id", "factory", "building"):
        if not isinstance(event.get(name), str) or not event[name].strip():
            found.append(f"`{name}` is required and must be text")
    for name in ("time", "recorded"):
        if event.get(name) is not None or name == "time":
            if not is_time(event.get(name)):
                found.append(f"`{name}` must be a UTC time such as 2026-01-15T12:16:00Z")
    type_ = event.get("type")
    if type_ not in TYPES:
        return found + ["`type` is not one the spec lists"]
    change, on_a_line = event.get("change"), isinstance(event.get("line"), str) and bool(event.get("line"))
    if change is not None or type_.startswith("change.") or (type_.startswith("station.") and not on_a_line):
        number = change.get("number") if isinstance(change, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or number < 1:
            found.append("`change.number` is required for a change event, and for a station event that is not on a line")
        elif "commit" in change and (not isinstance(change["commit"], str) or not change["commit"]):
            found.append("`change.commit` must be text")
    if type_ == "change.sorted" and not (isinstance(event.get("lines"), list) and all(isinstance(i, str) for i in event["lines"])):
        found.append("`lines` is required on change.sorted and must be a list of line ids")
    if type_.startswith("station.") and (not isinstance(event.get("station"), str) or not event["station"]):
        found.append("`station` is required for a station event")
    if type_.startswith("shipment."):
        if type_ != "shipment.held" and not event.get("shipment"):
            found.append("`shipment` is required for a shipment event")
        if not on_a_line:
            found.append("`line` is required for a shipment event")
        if type_ in ("shipment.held", "shipment.started") and not isinstance(event.get("carries"), list):
            found.append("`carries` is required on shipment.held and shipment.started")
    if type_ == "action.needed" and not (isinstance(event.get("assignees"), list) and all(isinstance(a, str) for a in event["assignees"])):
        found.append("`assignees` is required on action.needed (it may be empty)")
    if type_ == "station.finished":
        if event.get("outcome") not in OUTCOMES:
            found.append("`outcome` on station.finished must be one the spec lists")
    elif event.get("outcome") is not None:
        found.append("`outcome` belongs only on station.finished")
    needs_reason = type_ in ("shipment.held", "shipment.rolled_back", "action.needed") or event.get("outcome") in ("sent_back", "held")
    reason = event.get("reason")
    if needs_reason and (not isinstance(reason, dict) or not isinstance(reason.get("code"), str) or not reason["code"]):
        found.append("`reason.code` is required on a hold, a send-back, a rollback and an action needed")
    elif reason is not None and not isinstance(reason, dict):
        found.append("`reason` must be an object")
    for name in ("evidence", "line"):
        if event.get(name) is not None and not isinstance(event[name], str):
            found.append(f"`{name}` must be text")
    actor = event.get("actor")
    if actor is not None and (not isinstance(actor, dict) or actor.get("kind") not in ACTOR_KINDS):
        found.append("`actor.kind` must be agent, person or system")
    elif actor is not None and "via" in actor and not (isinstance(actor["via"], str) and ACCOUNT.fullmatch(actor["via"])):
        # The account an agent worked through is shown to people as a name: it is one, or it is not there.
        found.append("`actor.via` must be an account's name, or be left out")
    if event.get("data") is not None and not isinstance(event["data"], dict):
        found.append("`data` must be an object")
    return found


def check_lines(lines) -> tuple[int, list[str]]:
    """(events read, problems) for a JSON Lines stream. A repeated id with different content is a problem."""
    count, said, seen = 0, [], {}
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        count += 1
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):           # ValueError: not JSON, or a number too long to read
            said.append(f"line {n}: not JSON")
            continue
        said += [f"line {n}: {p}" for p in problems(event)]
        if isinstance(event, dict) and isinstance(event.get("id"), str):
            same = {k: v for k, v in event.items() if k != "recorded"}
            if seen.setdefault(event["id"], same) != same:
                said.append(f"line {n}: the id was used earlier for a different event")
    return count, said


def send_own(set_file: str) -> int:
    """`send --own`: always 0, whatever happens, so that sending can never fail the job it is a step of; and with
    no FACTORY_EVENTS secret given, nothing is read and nothing is said."""
    from . import sinks
    if not os.environ.get(sinks.BUNDLE):
        return 0
    began = time.monotonic()
    try:
        # Every read once, none after IN_JOB_READING seconds: a refused or failing read is not asked again here.
        gh = sinks.Once(os.environ.get("GITHUB_REPOSITORY") or "", os.environ.get("GITHUB_TOKEN") or "", began + sinks.IN_JOB_READING)
        cfg = config.parse(gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json").decode("utf-8", "replace"))
        with sinks.stop_on_signals():
            _, said = sinks.own(gh, cfg, os.environ, set_file, began=began, say=lambda line: print(line, flush=True))
    except (Exception, sinks.Stopped, KeyboardInterrupt):      # noqa: BLE001 - never the job's failure
        said = ["The events of this job could not be sent from here; the next sweep sends them."]
    for line in said:
        print(line)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="The record of every step, as events (spec/event-format.md).")
    steps = parser.add_subparsers(dest="step", required=True)
    one = steps.add_parser("export", help="write a repository's events, one JSON object per line")
    one.add_argument("--pr", type=int, action="append", help="a pull request number; may be given more than once")
    one.add_argument("--limit", type=int, default=30, help="how many pull requests, most recently changed first (default 30)")
    one.add_argument("--since", default=None, help="leave out pull requests not changed since this UTC time (2026-01-15T00:00:00Z)")
    one.add_argument("--context", default=review_gate.CONTEXT, help="the name of the gate's status (default independent-review)")
    one.add_argument("--releases", action="store_true", help="write the release events of the lines that name their workflow, and no change events")
    one.add_argument("--requests", action="store_true", help="name in each merge and each release the requests GitHub records as closed by it "
                                                             "(data.factory.requests; one more request to GitHub for each merged change)")
    steps.add_parser("check", help="read events on standard input and say what is wrong with them")
    steps.add_parser("start-sweep", help="in a release or watch job started by a workflow's own token: start the events workflow, so that what "
                                         "this run did is told now (events-start.yml). Never fails")
    out = steps.add_parser("send", help="send the events to each sink the factory file names under `events:` (docs/EVENTS.md)")
    out.add_argument("--pr", type=int, action="append", help="a pull request number, and no releases; may be given more than once")
    out.add_argument("--limit", type=int, default=30, help="how many pull requests, most recently changed first, and release runs of each line (default 30)")
    out.add_argument("--since", default=None, help="leave out pull requests not changed since this UTC time (2026-01-15T00:00:00Z)")
    out.add_argument("--context", default=review_gate.CONTEXT, help="the name of the gate's status (default independent-review)")
    out.add_argument("--keep", default=None, help="where the memory of what was sent is kept: a whole path to a directory, or s3://BUCKET/PREFIX "
                                                   "(default: this machine's cache directory)")
    out.add_argument("--after-run", default=None, metavar="RUN_ID", help="with --releases: first wait (ten minutes at most) for this run of this "
                                                                     "repository to finish (the run that started this one: events-start.yml)")
    out.add_argument("--releases", action="store_true", help="send the release events only, waiting first until the newest of them has settled "
                                                             "(for a run started when a release run finished); nothing to send ends at once")
    out.add_argument("--own", default=None, metavar="FILE", help="in a job that set the gate's status: send only the events this run made, "
                                                                 "for the pull requests FILE names (written by the gate), and never fail")
    args = parser.parse_args(argv)
    if args.step == "send" and args.own:
        return send_own(args.own)
    if args.step == "start-sweep":
        from . import sinks
        try:
            gh = sinks.Once(os.environ.get("GITHUB_REPOSITORY") or "", os.environ.get("GITHUB_TOKEN") or "", time.monotonic() + 60)
            said = sinks.start_sweep(gh, os.environ)
        except Exception:                                # noqa: BLE001 - never the release's or the watch's failure
            said = "The events workflow could not be started; the scheduled sweep tells what this run did."
        print(said)
        return 0
    if args.step == "check":
        try:
            count, said = check_lines(sys.stdin)
        except UnicodeDecodeError:
            print("The input is not UTF-8 text.")
            return 1
        for line in said:
            print(line)
        print(f"{count} event(s), {len(said)} problem(s).")
        return 1 if said else 0
    if args.since and not is_time(args.since):
        print("--since must be a UTC time such as 2026-01-15T00:00:00Z", file=sys.stderr)
        return 2
    if not os.environ.get("GITHUB_REPOSITORY") or not os.environ.get("GITHUB_TOKEN"):
        print("Set GITHUB_REPOSITORY (OWNER/REPO) and GITHUB_TOKEN (a token that can read it).", file=sys.stderr)
        return 2
    gh = review_gate.GitHub(os.environ["GITHUB_REPOSITORY"], os.environ["GITHUB_TOKEN"])
    try:
        cfg = config.parse(gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json").decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        print(f"No {config.FILE} on the default branch, or the repository cannot be read with this token." if e.code == 404
              else f"GitHub refused the request (HTTP {e.code}). Check the token.", file=sys.stderr)
        return 2
    except config.ConfigError as e:
        print(str(e), file=sys.stderr)
        return 2
    if args.step == "send":
        from . import keep, kept, sinks
        try:
            place = keep.under(keep.keeper(args.keep, os.environ) if args.keep else keep.Files(kept.cache_dir()), gh.repo)
        except keep.KeepError as e:
            print(str(e), file=sys.stderr)
            return 2
        with sinks.stop_on_signals():
            code, said = sinks.run(gh, cfg, place, os.environ, None if args.releases else args.pr, args.limit, args.since, args.context,
                                   releases_only=args.releases, wait=time.sleep if args.releases else None,
                                   after_run=args.after_run if args.releases else None)
        for line in said:
            print(line, file=sys.stdout if code == 0 else sys.stderr)
        return code
    try:
        found = export_releases(gh, cfg, max(1, args.limit), requests=args.requests) if args.releases \
            else export(gh, cfg, args.pr, max(1, args.limit), args.since, args.context, requests=args.requests)
    except urllib.error.HTTPError as e:
        print(("GitHub has no workflow of the name a line gives, or the token cannot read its runs." if args.releases else
               "GitHub has no such pull request, or the token cannot read it.") if e.code == 404
              else f"GitHub refused a request (HTTP {e.code}); nothing was written.", file=sys.stderr)
        return 2
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        print("GitHub could not be reached, or its answer could not be read; nothing was written.", file=sys.stderr)
        return 2
    for event in found:
        sys.stdout.write(json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
