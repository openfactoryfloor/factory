"""What a factory costs to run: the machine minutes its workflows used, and what its model calls spent.

    GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=... python3 -m factory.cost [--days 7] [--exact] [--json] [--no-lines-or-hoppers]

It only reads, and it keeps nothing. (The app shows the same report, and keeps a short dated summary of each one it
makes: `summary` below, docs/APP.md.) Two kinds of cost, from two places:

MACHINE MINUTES. Every workflow run in the last `--days`, from GitHub's own list. By default a run counts for the
time from its start to its end, rounded up to a minute: one question to GitHub for a hundred runs, and close for a
run whose jobs follow one another, but short for one whose jobs run side by side, and long for one that waited (for
a machine, or for a person's approval), whose wait is counted. `--exact` asks GitHub for each
run's jobs and adds each job's minutes, rounded up as GitHub bills them, by the kind of machine: one more question
for every run. Minutes are priced with `--linux`, `--windows` and `--macos` (US dollars a minute; the defaults are
GitHub's list prices for its standard machines in 2026). GITHUB DOES NOT CHARGE A PUBLIC REPOSITORY for standard
machines, and a private one has minutes included in its plan: the figure is what the minutes are worth at list
price, not a bill.

MODEL CALLS. Each call the factory makes to a model (the automatic reviewer, the builder, the hopper review, the
reviewer's health check) leaves a note on its run, since version 0.59.0: the tokens used and the model program's own
estimate of the cost at list prices. This reads those notes back. A project on a subscription pays no per-call price:
for it the figure says what the same calls would have cost on a key. Runs from before 0.59.0 carry no note, and are
counted as having none.

COST AGAINST OUTCOME. Each run is put to the change it was for, and each change to how it ended: merged, in the bin,
closed without merging, or still open. GitHub itself ties a run to a change only while the change is open, so a run
is tied here by its branch: a run a pull request started is the change's whose branch it ran on, while that change was
open. A builder's run is the change's that was opened from a `factory/item-` branch while it ran. A run started by a
comment is the change's whose title it carries, when exactly one change open at the time has that title. A run started
by a schedule, a push to the main branch or a release is on no one change, and is counted as that.

BY RELEASE LINE AND BY HOPPER, when the factory file has them. A change is on a line when a file it changes is one the
line's `feeds` name: one more question to GitHub for each change that had a run (its first hundred files). A change
the builder built came from the hopper whose label its request carries: one more question for each request built
for. `--no-lines-or-hoppers` leaves both tables out, and asks none of those questions.

Workflows are named as the factory knows them where it does (its own, and each release line's workflow and watch
from the factory file); the rest are the project's own, and are listed by their file's name.
"""
from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import re
import sys
import urllib.error

from . import config, hoppers, release_gate, review_gate, risk
from .reviewer import SPEND_TITLE

PRICES = {"linux": 0.006, "windows": 0.010, "macos": 0.062}      # US dollars a minute, standard machines, GitHub's 2026 list
A_SEARCH = 1000                                                 # GitHub gives at most this many runs for one search by date
OURS = {"factory-reviewer.yml": "the automatic reviewer", "reviewer.yml": "the automatic reviewer", "review.yml": "the automatic reviewer", "factory-builder.yml": "the builder", "builder.yml": "the builder",
        "factory-hopper-review.yml": "the hopper review", "hopper-review.yml": "the hopper review", "factory-leftovers.yml": "leftovers", "hopper-leftovers.yml": "leftovers",
        "factory-gate.yml": "the review gate", "gate.yml": "the review gate", "review-gate.yml": "the review gate",
        "factory-reviewer-health.yml": "the reviewer's health check", "reviewer-health.yml": "the reviewer's health check", "review-health.yml": "the reviewer's health check"}
ENDED = ("merged", "in the bin", "closed without merging", "still open")      # how a change ended, in the order reported
CHANGE_PAGES = 10                                               # at most this many hundreds of changes are read
# A push is a change's too when it is to the change's own branch (a project whose tests run on every push).
ON_A_CHANGE = ("pull_request", "pull_request_target", "pull_request_review", "pull_request_review_comment", "push")
# Names a project might give a workflow of its own: one of these is the factory's only if the file says so.
ORDINARY = ("reviewer.yml", "review.yml", "builder.yml", "gate.yml", "review-gate.yml", "hopper-review.yml", "hopper-leftovers.yml", "reviewer-health.yml", "review-health.yml")
AFTER_CLOSING = datetime.timedelta(minutes=5)                   # a run started by the closing itself comes a little after it
ASKS_A_MODEL = ("the automatic reviewer", "the builder", "the hopper review", "the reviewer's health check")
BY_A_COMMENT = ("issue_comment",)                               # a run started by a comment: GitHub titles it with the title of what was commented on
LINES_ASKED = 500                                               # at most this many changes are asked which files they change, the dearest first
# What tells a workflow file as the factory's: it runs one of the factory's programs; or it calls a workflow of a
# repository called factory; or it calls a workflow and hands it `factory_ref` (as every one of the factory's asks).
RUNS_IT = re.compile(r"-m\s+factory\.[a-z_]+")
CALLS_IT = re.compile(r"^\s*(?:-\s+)?uses:\s*[\"']?[A-Za-z0-9_.-]+/factory/\.github/workflows/[A-Za-z0-9._-]+\.ya?ml@", re.M)
CALLS_ONE = re.compile(r"^\s*(?:-\s+)?uses:\s*[\"']?(?:\./|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/)\.github/workflows/[A-Za-z0-9._-]+\.ya?ml", re.M)
HANDS_REF = re.compile(r"^\s*factory_ref:", re.M)


def when(text) -> datetime.datetime | None:
    try:
        return datetime.datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None


def minutes(start, end) -> int:
    """Whole minutes from start to end, rounded up as GitHub bills; 0 when either is missing or they are out of order."""
    a, b = when(start), when(end)
    return math.ceil((b - a).total_seconds() / 60) if a and b and b > a else 0


def machine(labels) -> str:
    said = " ".join(str(x).lower() for x in labels) if isinstance(labels, list) else ""
    return "windows" if "windows" in said else "macos" if "macos" in said else "linux"


def is_ours(gh, file: str) -> bool | None:
    """Does a workflow with an ordinary name run the factory? Its own text says: it calls one of the factory's
    workflows, or runs one of its programs. Comments are not the workflow's text: a line that only mentions the
    factory tells nothing. One question. A file that is not there is the project's own; None when GitHub would not
    let it be read (refused, or failing), so that the report can say the name went unchecked."""
    try:
        text = gh.raw_file(f".github/workflows/{file}", "HEAD")
    except urllib.error.HTTPError as e:
        return False if e.code == 404 else None
    except (OSError, ValueError):
        return None
    if not isinstance(text, str):
        return False
    said = "\n".join(re.split(r"(?:^|\s)#", line, maxsplit=1)[0] for line in text.splitlines())
    return bool(RUNS_IT.search(said) or CALLS_IT.search(said) or (CALLS_ONE.search(said) and HANDS_REF.search(said)))


CALLED = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?[A-Za-z0-9_.-]+/factory/\.github/workflows/([A-Za-z0-9._-]+\.ya?ml)@", re.M)
# The factory's own reusable workflows, by their file names in its repository: what a project's caller of one is.
REUSABLE = {"review-gate.yml": "the review gate", "reviewer.yml": "the automatic reviewer", "builder.yml": "the builder", "hopper-review.yml": "the hopper review",
            "hopper-leftovers.yml": "leftovers", "reviewer-health.yml": "the reviewer's health check"}


def what_it_calls(gh, file: str) -> str | None:
    """What a project's workflow is, when its file is named `factory…` under a name the factory does not know and its
    own text calls exactly one kind of the factory's workflows (a project may name its caller anything). One
    question, asked only of files so named. None when it cannot be read, calls none, or calls more than one kind."""
    try:
        text = gh.raw_file(f".github/workflows/{file}", "HEAD")
    except (urllib.error.HTTPError, OSError, ValueError):
        return None
    if not isinstance(text, str):
        return None
    said = "\n".join(re.split(r"(?:^|\s)#", line, maxsplit=1)[0] for line in text.splitlines())
    kinds = {REUSABLE[name] for name in CALLED.findall(said) if name in REUSABLE}
    return kinds.pop() if len(kinds) == 1 else None


def names(cfg: dict | None) -> dict:
    """{workflow file name: what the factory calls it}: its own workflows, and each line's release and watch."""
    known = dict(OURS)
    for line in ((cfg or {}).get("raw") or {}).get("lines") or []:
        if isinstance(line, dict) and isinstance(line.get("id"), str):
            for key, word in (("workflow", "the release of"), ("watch", "the watch on")):
                if isinstance(line.get(key), str) and re.fullmatch(r"[A-Za-z0-9._-]{1,100}\.ya?ml", line[key]):
                    known.setdefault(line[key], f"{word} “{line['id']}”")
    return known


def touched(gh, since: str) -> tuple[list[dict], bool]:
    """(every change touched since `since`, whether there may be more than were read). One question a hundred."""
    found = []
    for page in range(1, CHANGE_PAGES + 1):
        got = gh.get(f"pulls?state=all&sort=updated&direction=desc&per_page=100&page={page}") or []
        found += [pr for pr in got if isinstance(pr, dict) and type(pr.get("number")) is int and str(pr.get("updated_at") or "") >= since]
        if len(got) < 100 or str((got[-1] or {}).get("updated_at") or "") < since:
            return found, False
    return found, True


def ended(pr: dict, bin_label: str | None) -> str:
    """How a change ended, as it stands now: one of ENDED."""
    if pr.get("merged_at"):
        return "merged"
    labels = {str(lb.get("name") or "").lower() for lb in pr.get("labels") or [] if isinstance(lb, dict)}
    if bin_label and bin_label.lower() in labels:
        return "in the bin"
    return "closed without merging" if pr.get("state") == "closed" else "still open"


BUILD_ITEM = re.compile(r"build item ([1-9][0-9]{0,8})")      # the builder starter's run-name for a run started for one item
FOLLOWS = datetime.timedelta(seconds=30)         # a run started "after another workflow" begins within this long of that one's end (GitHub starts it within seconds)


def follow(tied: list[list]) -> None:
    """Ties, in place, the runs started after another workflow had run (`workflow_run`: the starters' reviewer and
    gate) that no other way tied: [[run, change or None], ...]. GitHub's list does not say which run started such a
    run, so it is the change of the runs that ended in the FOLLOWS before it began: only where they are all one
    change, and every one of them is tied to it. Two changes, none, or a run in the window tied to no change (it may
    be the one that started it) leave it on no change: a guess is not a tie. Asked again until nothing more is
    tied, for a run started after one that was itself started so (the gate after the reviewer)."""
    for _ in range(3):
        ends = [(when(r.get("updated_at")), n) for r, n in tied if r.get("status") == "completed"]
        moved = False
        for pair in tied:
            run = pair[0]
            if pair[1] is not None or run.get("event") != "workflow_run":
                continue
            began = when(run.get("created_at"))
            fits = {n for end, n in ends if began and end and began - FOLLOWS <= end <= began}
            if len(fits) == 1 and None not in fits:
                pair[1], moved = fits.pop(), True
        if not moved:
            return


def ties(runs: list[dict], pulls: list[dict], builder_files) -> dict:
    """{run id: the change it was for}, for every run that can be tied: each by change_of, then those started after
    another workflow by follow. `builder_files(run)` says whether a run is the builder's."""
    tied = [[r, change_of(r, pulls, builder_files(r))] for r in runs]
    follow(tied)
    return {r.get("id"): n for r, n in tied if n is not None}


def each_merged(spent: dict, merged: list[int], untied_minutes: int) -> dict | None:
    """Machine minutes and model calls per merged change, counted not priced, as the status report and the cost
    report both give them: over the merged changes given that have at least one run tied to them (a change with
    none is left out and counted, never averaged in as nothing). `spent`: {change: [minutes, calls]}. None when no
    merged change had a run tied to it."""
    with_runs = [n for n in merged if n in spent]
    if not with_runs:
        return None
    return {"changes": len(with_runs), "left_out": len(merged) - len(with_runs),
            "minutes": round(sum(spent[n][0] for n in with_runs) / len(with_runs), 1),
            "calls": round(sum(spent[n][1] for n in with_runs) / len(with_runs), 1), "untied_minutes": untied_minutes}


def change_of(run: dict, pulls: list[dict], builder: bool) -> int | None:
    """The one change a run was for, or None. GitHub's own word first (it gives one only while the change is open);
    then the branch a pull request's run was on, while that change was open; then, for a builder's run, the change
    opened from a `factory/item-` branch while it ran; then, for a run a comment started, the change whose title the
    run carries (GitHub titles such a run with the title of what was commented on, as it was then), open at the
    time. Two that fit are none: a guess is not a tie."""
    own = [p.get("number") for p in run.get("pull_requests") or [] if isinstance(p, dict) and type(p.get("number")) is int]
    if len(own) == 1:
        return own[0]
    began, finished = when(run.get("run_started_at") or run.get("created_at")), when(run.get("updated_at"))
    if not began or own:
        return None
    fits = []
    if run.get("event") in ON_A_CHANGE and isinstance(run.get("head_branch"), str):
        source = (run.get("head_repository") or {}).get("full_name") if isinstance(run.get("head_repository"), dict) else None
        for pr in pulls:
            head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
            theirs = (head.get("repo") or {}).get("full_name") if isinstance(head.get("repo"), dict) else None
            opened, closed = when(pr.get("created_at")), when(pr.get("closed_at"))
            if head.get("ref") == run["head_branch"] and (not source or not theirs or source == theirs) \
                    and opened and opened - AFTER_CLOSING <= began and (not closed or began <= closed + AFTER_CLOSING):
                fits.append(pr["number"])
    elif run.get("event") in BY_A_COMMENT:
        said = run.get("display_title")
        for pr in pulls:
            opened, closed = when(pr.get("created_at")), when(pr.get("closed_at"))
            if isinstance(said, str) and said.strip() and pr.get("title") == said and opened and opened <= began and (not closed or began <= closed + AFTER_CLOSING):
                fits.append(pr["number"])
    elif builder and finished and run.get("status") == "completed" and BUILD_ITEM.fullmatch(str(run.get("display_title") or "")):
        # A builder's run started for one item (the starter names it `build item N`): the change built for that
        # item, open while it ran. This is how a run that revised or rebuilt a change is tied (0.132.0).
        item = BUILD_ITEM.fullmatch(str(run["display_title"])).group(1)
        for pr in pulls:
            head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
            opened, closed = when(pr.get("created_at")), when(pr.get("closed_at"))
            if head.get("ref") == f"factory/item-{item}" and opened and opened <= finished + AFTER_CLOSING and (not closed or began <= closed + AFTER_CLOSING):
                fits.append(pr["number"])
    elif builder and finished and run.get("status") == "completed":
        for pr in pulls:
            head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
            opened = when(pr.get("created_at"))
            if str(head.get("ref") or "").startswith("factory/item-") and opened and began <= opened <= finished + AFTER_CLOSING:
                fits.append(pr["number"])
    return fits[0] if len(fits) == 1 else None


def notes(gh, run_id) -> tuple[list[dict], list]:
    """(the model-spend notes on a run, its jobs). A note is what reviewer.spend wrote: numbers, and perhaps a model."""
    jobs = (gh.get(f"actions/runs/{run_id}/jobs?per_page=100&filter=all") or {}).get("jobs") or []
    found = []
    for job in jobs:
        if not isinstance(job, dict) or type(job.get("id")) is not int:
            continue
        try:
            listed = gh.get(f"check-runs/{job['id']}/annotations?per_page=100") or []
        except urllib.error.HTTPError as e:
            if e.code != 404:        # a job GitHub no longer has notes for counts as having none; anything else stops the report
                raise
            listed = []
        for said in listed:
            if isinstance(said, dict) and said.get("title") == SPEND_TITLE:
                try:
                    note = json.loads(said.get("message") or "")
                except ValueError:
                    continue
                if isinstance(note, dict):
                    count = lambda v: v if type(v) is int and 0 <= v < 10**10 else 0      # noqa: E731
                    usd = note.get("usd") if type(note.get("usd")) in (int, float) and 0 <= note["usd"] < 10_000 else 0.0
                    one = {"in": count(note.get("in")), "out": count(note.get("out")), "cache_read": count(note.get("cache_read")), "cache_write": count(note.get("cache_write")), "usd": float(usd)}
                    if any(one.values()):                # a note with nothing usable in it is not a call
                        found.append(one)
    return found, jobs


def total(these: list[dict], **named) -> dict:
    return {**named, "changes": len(these), "runs": sum(c["runs"] for c in these), "machine_usd": round(sum(c["machine_usd"] for c in these), 4), "model_usd": round(sum(c["model_usd"] for c in these), 4)}


def by_line(gh, cfg: dict | None, changes: dict) -> dict | None:
    """What the changes cost, by the release line each is on; None when the factory file has no lines (or none that
    can be used). A change is on a line when a file it changes is one the line's `feeds` name, at either end of a
    rename. GitHub's list of changes does not say which files each changes, so each change that had a run is asked
    about: one question each, for its first hundred files, the dearest LINES_ASKED changes and no more. A change
    on two lines is counted under each."""
    try:
        lines = release_gate.lines(cfg or {})
    except release_gate.GateError:
        return None
    if not lines:
        return None
    on, none, long = {line["id"]: [] for line in lines}, [], 0
    dearest = sorted(changes.values(), key=lambda c: -(c["machine_usd"] + c["model_usd"]))
    for c in dearest[:LINES_ASKED]:
        try:
            files = gh.get(f"pulls/{c['change']}/files?per_page=100") or []
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            files = []
        long += len(files) >= 100
        named = [n for f in files if isinstance(f, dict) for n in (f.get("filename"), f.get("previous_filename")) if isinstance(n, str) and n]
        mine = [line["id"] for line in lines if any(risk.first_match(n, line["feeds"]) for n in named)]
        for ident in mine:
            on[ident].append(c)
        if not mine:
            none.append(c)
    return {"lines": [total(on[line["id"]], line=line["id"]) for line in lines], "on_no_line": total(none), "not_asked": total(dearest[LINES_ASKED:]),
            "asked": len(dearest[:LINES_ASKED]), "more_files": long}


def by_hopper(gh, cfg: dict | None, changes: dict, pulls: list[dict]) -> dict | None:
    """What the changes the builder built cost, by the hopper each came from; None when the factory file has no
    hoppers (or none that can be used). A built change comes from a `factory/item-<n>` branch of this repository,
    and request <n>'s hopper is the first whose label it carries now: one question for each request built for,
    however many changes were built for it."""
    try:
        wanted = (hoppers.settings(cfg or {}) or {}).get("hoppers") or []
    except hoppers.HopperError:
        return None
    if not wanted:
        return None
    of, none, asked, known = {h["id"]: [] for h in wanted}, [], 0, {}
    for pr in pulls:
        item = hoppers.built_for(pr, gh.repo)
        if item is None or pr.get("number") not in changes:
            continue
        asked += 1
        if item not in known:                            # a request built for twice is asked about once
            try:
                request = gh.get(f"issues/{item}")
            except urllib.error.HTTPError as e:
                if e.code not in (404, 410):
                    raise
                request = None                           # the request is gone: the change is still counted, under no hopper
            labels = {str(lb.get("name") or "").lower() for lb in (request or {}).get("labels") or [] if isinstance(lb, dict)} if isinstance(request, dict) and "pull_request" not in request else set()
            known[item] = next((h["id"] for h in wanted if h["label"].lower() in labels), None)
        mine = known[item]
        (of[mine] if mine else none).append(changes[pr["number"]])
    return {"hoppers": [total(of[h["id"]], hopper=h["id"]) for h in wanted], "no_hopper": total(none), "asked": asked}


def gather(gh, cfg: dict | None, days: int, prices: dict, exact: bool, now: datetime.datetime | None = None, lines_and_hoppers: bool = True) -> dict:
    """The report, as plain data. `lines_and_hoppers` False leaves the by-line and by-hopper tables out (both None,
    as when the factory file has neither) and asks none of the questions they cost."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    since = (now - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    known, runs, cut, seen = names(cfg), [], False, set()
    # A day at a time: GitHub gives at most a thousand runs for one search by date, and stops there without saying.
    # A day that reaches the thousand is said to be cut short.
    start = now - datetime.timedelta(days=days)
    while start < now:
        end = min(start + datetime.timedelta(days=1), now)
        span = f"{start.strftime('%Y-%m-%dT%H:%M:%SZ')}..{end.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        got_today, in_all = 0, None
        for page in range(1, A_SEARCH // 100 + 1):
            said = gh.get(f"actions/runs?created={span}&per_page=100&page={page}") or {}
            got = said.get("workflow_runs") or []
            in_all = said.get("total_count") if type(said.get("total_count")) is int else in_all
            got_today += len(got)
            for r in got:
                if isinstance(r, dict) and r.get("id") not in seen:      # a run made on the second two days meet at is given twice
                    seen.add(r.get("id"))
                    runs.append(r)
            if len(got) < 100:
                break
        # GitHub says how many there were in all: a day of exactly a thousand is whole. Without that word, a full list may be short.
        cut = cut or (in_all > A_SEARCH if in_all is not None else got_today >= A_SEARCH)
        start = end
    # Whether the repository is public is read off the runs themselves (each names its repository).
    public = next((r["repository"]["private"] is False for r in runs if isinstance(r.get("repository"), dict) and isinstance(r["repository"].get("private"), bool)), None)
    pulls, changes_cut = touched(gh, since)
    the_bin = ((cfg or {}).get("raw") or {}).get("bin")
    bin_label = the_bin.get("label") if isinstance(the_bin, dict) and isinstance(the_bin.get("label"), str) else None
    how = {pr["number"]: ended(pr, bin_label) for pr in pulls}
    rows, changes, asked, checked, unchecked = {}, {}, 0, set(), []
    untied = {"runs": 0, "machine_usd": 0.0, "model_usd": 0.0}
    counted: dict[int, list[int]] = {}                   # {change: [machine minutes, model calls]}
    done: list[tuple] = []                               # (run, the builder's, its minutes, its calls' notes), tied below
    for run in runs:
        file = str(run.get("path") or "").rsplit("/", 1)[-1] or "(unnamed)"
        if file not in known and file.startswith("factory") and file not in checked:
            checked.add(file)
            called = what_it_calls(gh, file)
            if called:
                known[file] = called
        if file in ORDINARY and file in known and file not in checked:
            checked.add(file)
            ours = is_ours(gh, file)
            if not ours:
                del known[file]                          # the project's own, or not known to be the factory's
            if ours is None:
                unchecked.append(file)
        what = known.get(file)
        row = rows.setdefault(file, {"workflow": file, "what": what, "runs": 0, "minutes": {"linux": 0, "windows": 0, "macos": 0}, "calls": 0, "tokens": 0, "model_usd": 0.0})
        row["runs"] += 1
        spent, jobs, mins = [], None, {"linux": 0, "windows": 0, "macos": 0}
        if what in ASKS_A_MODEL and run.get("status") == "completed":
            spent, jobs = notes(gh, run.get("id"))
            asked += 1
        if exact and jobs is None:
            jobs = (gh.get(f"actions/runs/{run.get('id')}/jobs?per_page=100&filter=all") or {}).get("jobs") or []
        if exact:
            for job in jobs or []:
                if isinstance(job, dict):
                    mins[machine(job.get("labels"))] += minutes(job.get("started_at"), job.get("completed_at"))
        else:
            mins["linux"] = minutes(run.get("run_started_at") or run.get("created_at"), run.get("updated_at")) if run.get("status") == "completed" else 0
        for kind in mins:
            row["minutes"][kind] += mins[kind]
        row["calls"] += len(spent)
        row["tokens"] += sum(n["in"] + n["out"] + n["cache_read"] + n["cache_write"] for n in spent)
        row["model_usd"] += sum(n["usd"] for n in spent)
        done.append((run, what == "the builder", mins, spent))
    tied = [[run, change_of(run, pulls, builder)] for run, builder, _, _ in done]
    follow(tied)                                         # the runs started after another workflow, by the runs before them
    untied_minutes = 0
    for (run, _, mins, spent), (_, number) in zip(done, tied):
        # A change GitHub ties a run to is open, or it would not: one not among those read was not touched in the period.
        mine = untied if number is None else changes.setdefault(number, {"change": number, "ended": how.get(number, "still open"), "runs": 0, "machine_usd": 0.0, "model_usd": 0.0})
        mine["runs"] += 1
        if number is not None:                           # counted, not priced: for the minutes and calls per merged change
            held = counted.setdefault(number, [0, 0])
            held[0], held[1] = held[0] + sum(mins.values()), held[1] + len(spent)
        else:
            untied_minutes += sum(mins.values())
        mine["machine_usd"] += sum(mins[k] * prices[k] for k in mins)
        mine["model_usd"] += sum(n["usd"] for n in spent)
    for row in rows.values():
        row["machine_usd"] = round(sum(row["minutes"][k] * prices[k] for k in prices), 4)
        row["model_usd"] = round(row["model_usd"], 4)
    ordered = sorted(rows.values(), key=lambda r: -(r["machine_usd"] + r["model_usd"]))
    top = sorted(changes.values(), key=lambda c: -(c["machine_usd"] + c["model_usd"]))[:5]
    outcomes = []
    for word in ENDED:
        these = [c for c in changes.values() if c["ended"] == word]
        if these:
            outcomes.append({"ended": word, "changes": len(these), "runs": sum(c["runs"] for c in these),
                             "machine_usd": round(sum(c["machine_usd"] for c in these), 4), "model_usd": round(sum(c["model_usd"] for c in these), 4)})
    # Per merged change, as the status report gives it: the merged changes opened in the period (one opened before it
    # had runs before it, which are not read).
    merged = [pr["number"] for pr in pulls if pr.get("merged_at") and str(pr.get("created_at") or "") >= since]
    merged_each = each_merged(counted, merged, untied_minutes)
    lines, from_hoppers = (by_line(gh, cfg, changes), by_hopper(gh, cfg, changes, pulls)) if changes and lines_and_hoppers else (None, None)
    for c in [*top, untied]:
        c["machine_usd"], c["model_usd"] = round(c["machine_usd"], 4), round(c["model_usd"], 4)
    return {"repository": gh.repo, "days": days, "as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "exact": exact, "public": public, "prices": prices, "cut_short": cut,
            "runs": len(runs), "workflows": ordered, "changes": top, "outcomes": outcomes, "merged_each": merged_each, "on_no_change": untied, "changes_cut_short": changes_cut,
            "by_line": lines, "by_hopper": from_hoppers, "names_not_checked": sorted(unchecked),
            "machine_usd": round(sum(r["machine_usd"] for r in ordered), 2), "model_usd": round(sum(r["model_usd"] for r in ordered), 2),
            "model_calls": sum(r["calls"] for r in ordered), "model_runs_read": asked}


def summary(report: dict) -> dict:
    """A small dated summary of a report, for a history of them (history.py keeps one a day): the day, the totals
    and the rows by how each change ended. Numbers and the report's own fixed words: no change, no workflow's
    name, nothing anybody else wrote."""
    part = lambda row: {k: row[k] for k in ("runs", "machine_usd", "model_usd")}      # noqa: E731
    return {"day": report["as_of"][:10], "as_of": report["as_of"], "days": report["days"], "runs": report["runs"], "machine_usd": report["machine_usd"], "model_usd": report["model_usd"],
            "model_calls": report["model_calls"], "outcomes": [{"ended": o["ended"], "changes": o["changes"], **part(o)} for o in report["outcomes"]], "on_no_change": part(report["on_no_change"])}


def well_summed(kept) -> dict | None:
    """A kept summary with only what `summary` writes in it, or None when it is not one: what was kept is not
    trusted to be well made. Every number is a number in a sensible range, and every word one of the report's own."""
    count = lambda v: type(v) is int and 0 <= v < 10**9      # noqa: E731
    usd = lambda v: type(v) in (int, float) and 0 <= v < 10**9      # noqa: E731  (NaN and infinity are neither)
    part = lambda row: isinstance(row, dict) and count(row.get("runs")) and usd(row.get("machine_usd")) and usd(row.get("model_usd"))      # noqa: E731
    if not isinstance(kept, dict) or when(kept.get("as_of")) is None or kept.get("day") != kept["as_of"][:10] or not part(kept) or not part(kept.get("on_no_change")):
        return None
    if type(kept.get("days")) is not int or not 1 <= kept["days"] <= 90 or not count(kept.get("model_calls")) or not isinstance(kept.get("outcomes"), list):
        return None
    rows = [o for o in kept["outcomes"] if part(o) and o.get("ended") in ENDED and count(o.get("changes")) and o["changes"]]
    if len(rows) != len(kept["outcomes"]) or len({o["ended"] for o in rows}) != len(rows):
        return None
    money = lambda row: {"runs": row["runs"], "machine_usd": float(row["machine_usd"]), "model_usd": float(row["model_usd"])}      # noqa: E731
    return {"day": kept["day"], "as_of": kept["as_of"], "days": kept["days"], **money(kept), "model_calls": kept["model_calls"],
            "outcomes": [{"ended": o["ended"], "changes": o["changes"], **money(o)} for o in rows], "on_no_change": money(kept["on_no_change"])}


def render(report: dict) -> str:
    money = lambda v: f"${v:,.2f}"      # noqa: E731
    out = [f"What the factory at {report['repository']} cost to run, last {report['days']} days ({report['as_of']})", ""]
    out.append(f"Machine minutes: {money(report['machine_usd'])} at list price, over {report['runs']} workflow runs"
               + ("" if report["exact"] else " (each run's time from start to end; --exact adds up its jobs)") + ".")
    if report["public"]:
        out.append("  This is a public repository: GitHub does not charge it for standard machines. The figure is what the minutes are worth, not a bill.")
    elif report["public"] is False:
        out.append("  A private repository's plan includes minutes: this is what they are worth at list price, not a bill.")
    else:
        out.append("  This is what the minutes are worth at list price, not a bill.")
    if not report["exact"]:
        out.append("  A run that waited (for a machine, or for a person's approval) counts its wait here: --exact counts only the time its jobs ran.")
    out.append(f"Model calls: {money(report['model_usd'])} at list price, over {report['model_calls']} calls"
               + (" (no call has left a note yet: notes begin with Open Factory Floor version 0.59.0)" if not report["model_calls"] and report["model_runs_read"] else "") + ".")
    out.append("  On a subscription no call is charged: this is what the same calls would cost on a key.")
    if report["cut_short"]:
        out.append(f"  NOT ALL OF IT: on at least one day there were more runs than GitHub will list ({A_SEARCH:,}), so the figures are short.")
    out += ["", f"  {'workflow':<34} {'runs':>5} {'minutes':>8} {'machines':>10} {'calls':>6} {'model':>9}"]
    for r in report["workflows"]:
        label = r["what"] or r["workflow"]
        out.append(f"  {label[:34]:<34} {r['runs']:>5} {sum(r['minutes'].values()):>8} {money(r['machine_usd']):>10} {r['calls'] or '':>6} {money(r['model_usd']) if r['calls'] else '':>9}")
    if report.get("names_not_checked"):
        out.append(f"  NOT CHECKED: GitHub would not let {', '.join(report['names_not_checked'])} be read, so whether {'it is' if len(report['names_not_checked']) == 1 else 'they are'} the factory's is not known.")
        out.append("  Listed as the project's own, and no model calls were read for " + ("it." if len(report["names_not_checked"]) == 1 else "them."))
    if report["runs"]:
        out += ["", "  What it went on, by how each change ended (as each stands now):"]
        for o in report["outcomes"]:
            each = (o["machine_usd"] + o["model_usd"]) / o["changes"]
            out.append(f"    {o['ended']:<24} {o['changes']:>4} change{'s' if o['changes'] != 1 else ' '} {o['runs']:>5} runs   machines {money(o['machine_usd']):>8}   model {money(o['model_usd']):>8}   {money(each)} each")
        each = report.get("merged_each")
        if each:
            out.append(f"    Each merged change opened in these days took at least {each['minutes']:g} machine minutes and {each['calls']:g} model calls, on average")
            out.append(f"    (counted, not priced; over {each['changes']} change{'s' if each['changes'] != 1 else ''}"
                       + (f", {each['left_out']} with no run tied to it left out" if each["left_out"] else "")
                       + f"). {each['untied_minutes']:,} machine minutes were tied to no change: some of them may be these changes'.")
        rest = report["on_no_change"]
        if rest["runs"]:
            out.append(f"    {'on no one change':<24} {'':>12} {rest['runs']:>5} runs   machines {money(rest['machine_usd']):>8}   model {money(rest['model_usd']):>8}")
        out.append("  A run is put to a change by the branch it ran on; a run a comment started, by the change's title. Runs started by a")
        out.append("  schedule, a release or a push to the main branch are on no one change; so is a builder's run that opened no change and")
        out.append("  named no item, a comment's run whose title is no one open change's, and a run started after another workflow when the")
        out.append("  runs that ended just before it were not all one change's.")
        if report["changes_cut_short"]:
            out.append(f"  NOT EVERY CHANGE WAS READ (more than {CHANGE_PAGES * 100:,} were touched in the period): some runs counted as on no change are a change's.")
    row = lambda name, t: f"    {name[:24]:<24} {t['changes']:>4} change{'s' if t['changes'] != 1 else ' '} {t['runs']:>5} runs   machines {money(t['machine_usd']):>8}   model {money(t['model_usd']):>8}"      # noqa: E731
    lines = report.get("by_line")
    if lines:
        out += ["", f"  By release line (the changes whose files feed each; one question to GitHub for each of {lines['asked']} changes):"]
        out += [row(t["line"], t) for t in lines["lines"]]
        out += [row(name, lines[key]) for key, name in (("on_no_line", "on no line"), ("not_asked", "not asked about")) if lines[key]["changes"]]
        if sum(t["changes"] for t in lines["lines"]) + lines["on_no_line"]["changes"] > lines["asked"]:
            out.append("  A change on two lines is counted under each, so these add up to more than was spent.")
        if lines["more_files"]:
            out.append(f"  {lines['more_files']} change{'s' if lines['more_files'] != 1 else ''} had a hundred files or more: only the first hundred were read, so a line may be missing one.")
    built = report.get("by_hopper")
    if built and built["asked"]:
        out += ["", "  What the builder built, by the hopper each request came from:"]
        out += [row(t["hopper"], t) for t in built["hoppers"] if t["changes"]]
        out += [row("no hopper now", built["no_hopper"])] if built["no_hopper"]["changes"] else []
    if report["changes"]:
        out += ["", "  The changes that cost most:"]
        for c in report["changes"]:
            out.append(f"    #{c['change']:<6} {c['runs']:>3} runs   machines {money(c['machine_usd'])}   model {money(c['model_usd'])}   {c['ended']}")
    return "\n".join(out) + "\n"


def price(text: str) -> float:
    value = float(text)
    if not 0 <= value < 100:
        raise argparse.ArgumentTypeError("a price is dollars a minute, from 0 up")
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="What the factory cost to run: machine minutes and model calls. It only reads.")
    parser.add_argument("--days", type=int, default=7, help="how far back to look (default 7, at most 90)")
    parser.add_argument("--exact", action="store_true", help="add up each run's jobs (one more question to GitHub for every run)")
    parser.add_argument("--json", action="store_true", help="write the report as JSON")
    parser.add_argument("--no-lines-or-hoppers", action="store_true", help="leave out the tables by release line and by hopper (each asks GitHub once more for every change, "
                        "or every request built for)")
    for kind, default in PRICES.items():
        parser.add_argument(f"--{kind}", type=price, default=default, help=f"US dollars a minute on a {kind} machine (default {default})")
    args = parser.parse_args(argv)
    token, repo = os.environ.get("GITHUB_TOKEN") or "", os.environ.get("GITHUB_REPOSITORY") or ""
    if not re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_-][A-Za-z0-9_.-]*", repo) or not re.fullmatch(r"[!-~]+", token):
        print("Set GITHUB_REPOSITORY (OWNER/REPO) and GITHUB_TOKEN (a token that can read it).", file=sys.stderr)
        return 2
    if not 1 <= args.days <= 90:
        print("--days is from 1 to 90.", file=sys.stderr)
        return 2
    gh = review_gate.GitHub(repo, token)
    try:
        try:
            cfg = config.parse(gh.raw_file(config.FILE, "HEAD"))
        except (config.ConfigError, urllib.error.HTTPError):
            cfg = None                                   # no factory file, or one that cannot be used: the factory's own workflows are still named
        report = gather(gh, cfg, args.days, {k: getattr(args, k) for k in PRICES}, args.exact, lines_and_hoppers=not args.no_lines_or_hoppers)
    except urllib.error.HTTPError as e:
        print(f"GitHub refused a question (HTTP {e.code}): the token may not be able to read this repository's Actions, or has reached its limit.", file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(f"GitHub could not be read ({type(e).__name__}).", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(report, indent=2) + "\n" if args.json else render(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
