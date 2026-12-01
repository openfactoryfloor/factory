"""What a factory costs to run: the machine minutes its workflows used, and what its model calls spent.

    GITHUB_REPOSITORY=owner/repo GITHUB_TOKEN=... python3 -m factory.cost [--days 7] [--exact] [--json]

It only reads, and it keeps nothing. Two kinds of cost, from two places:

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

from . import config, review_gate
from .reviewer import SPEND_TITLE

PRICES = {"linux": 0.006, "windows": 0.010, "macos": 0.062}      # US dollars a minute, standard machines, GitHub's 2026 list
A_SEARCH = 1000                                                 # GitHub gives at most this many runs for one search by date
OURS = {"factory-reviewer.yml": "the automatic reviewer", "reviewer.yml": "the automatic reviewer", "review.yml": "the automatic reviewer", "factory-builder.yml": "the builder", "builder.yml": "the builder",
        "factory-hopper-review.yml": "the hopper review", "hopper-review.yml": "the hopper review", "factory-leftovers.yml": "leftovers", "hopper-leftovers.yml": "leftovers",
        "factory-gate.yml": "the review gate", "gate.yml": "the review gate", "review-gate.yml": "the review gate",
        "factory-reviewer-health.yml": "the reviewer's health check", "reviewer-health.yml": "the reviewer's health check", "review-health.yml": "the reviewer's health check"}
ASKS_A_MODEL = ("the automatic reviewer", "the builder", "the hopper review", "the reviewer's health check")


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


def names(cfg: dict | None) -> dict:
    """{workflow file name: what the factory calls it}: its own workflows, and each line's release and watch."""
    known = dict(OURS)
    for line in ((cfg or {}).get("raw") or {}).get("lines") or []:
        if isinstance(line, dict) and isinstance(line.get("id"), str):
            for key, word in (("workflow", "the release of"), ("watch", "the watch on")):
                if isinstance(line.get(key), str) and re.fullmatch(r"[A-Za-z0-9._-]{1,100}\.ya?ml", line[key]):
                    known.setdefault(line[key], f"{word} “{line['id']}”")
    return known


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


def gather(gh, cfg: dict | None, days: int, prices: dict, exact: bool, now: datetime.datetime | None = None) -> dict:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    since = (now - datetime.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    known, runs, cut, seen = names(cfg), [], False, set()
    # A day at a time: GitHub gives at most a thousand runs for one search by date, and stops there without saying.
    # A day that reaches the thousand is said to be cut short.
    start = now - datetime.timedelta(days=days)
    while start < now:
        end = min(start + datetime.timedelta(days=1), now)
        span = f"{start.strftime('%Y-%m-%dT%H:%M:%SZ')}..{end.strftime('%Y-%m-%dT%H:%M:%SZ')}"
        got_today = 0
        for page in range(1, A_SEARCH // 100 + 1):
            got = (gh.get(f"actions/runs?created={span}&per_page=100&page={page}") or {}).get("workflow_runs") or []
            got_today += len(got)
            for r in got:
                if isinstance(r, dict) and r.get("id") not in seen:      # a run made on the second two days meet at is given twice
                    seen.add(r.get("id"))
                    runs.append(r)
            if len(got) < 100:
                break
        cut = cut or got_today >= A_SEARCH
        start = end
    # Whether the repository is public is read off the runs themselves (each names its repository).
    public = next((r["repository"]["private"] is False for r in runs if isinstance(r.get("repository"), dict) and isinstance(r["repository"].get("private"), bool)), None)
    rows, changes, asked = {}, {}, 0
    for run in runs:
        file = str(run.get("path") or "").rsplit("/", 1)[-1] or "(unnamed)"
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
        pulls = [p.get("number") for p in run.get("pull_requests") or [] if isinstance(p, dict) and type(p.get("number")) is int]
        if len(pulls) == 1:
            mine = changes.setdefault(pulls[0], {"change": pulls[0], "runs": 0, "machine_usd": 0.0, "model_usd": 0.0})
            mine["runs"] += 1
            mine["machine_usd"] += sum(mins[k] * prices[k] for k in mins)
            mine["model_usd"] += sum(n["usd"] for n in spent)
    for row in rows.values():
        row["machine_usd"] = round(sum(row["minutes"][k] * prices[k] for k in prices), 4)
        row["model_usd"] = round(row["model_usd"], 4)
    ordered = sorted(rows.values(), key=lambda r: -(r["machine_usd"] + r["model_usd"]))
    top = sorted(changes.values(), key=lambda c: -(c["machine_usd"] + c["model_usd"]))[:5]
    for c in top:
        c["machine_usd"], c["model_usd"] = round(c["machine_usd"], 4), round(c["model_usd"], 4)
    return {"repository": gh.repo, "days": days, "as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "exact": exact, "public": public, "prices": prices, "cut_short": cut,
            "runs": len(runs), "workflows": ordered, "changes": top,
            "machine_usd": round(sum(r["machine_usd"] for r in ordered), 2), "model_usd": round(sum(r["model_usd"] for r in ordered), 2),
            "model_calls": sum(r["calls"] for r in ordered), "model_runs_read": asked}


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
               + (" (no call has left a note yet: notes begin with factory version 0.59.0)" if not report["model_calls"] and report["model_runs_read"] else "") + ".")
    out.append("  On a subscription no call is charged: this is what the same calls would cost on a key.")
    if report["cut_short"]:
        out.append(f"  NOT ALL OF IT: on at least one day there were more runs than GitHub will list ({A_SEARCH:,}), so the figures are short.")
    out += ["", f"  {'workflow':<34} {'runs':>5} {'minutes':>8} {'machines':>10} {'calls':>6} {'model':>9}"]
    for r in report["workflows"]:
        label = r["what"] or r["workflow"]
        out.append(f"  {label[:34]:<34} {r['runs']:>5} {sum(r['minutes'].values()):>8} {money(r['machine_usd']):>10} {r['calls'] or '':>6} {money(r['model_usd']) if r['calls'] else '':>9}")
    if report["changes"]:
        out += ["", "  The changes that cost most (runs GitHub ties to one change):"]
        for c in report["changes"]:
            out.append(f"    #{c['change']:<6} {c['runs']:>3} runs   machines {money(c['machine_usd'])}   model {money(c['model_usd'])}")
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
        report = gather(gh, cfg, args.days, {k: getattr(args, k) for k in PRICES}, args.exact)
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
