"""The watch after a release: keep asking whether the live system is well, and undo the release if it is not.

    python -m factory.watch --line api --check "scripts/live_check.sh" --undo "scripts/undo_release.sh" --minutes 30

A release that passed every test can still be wrong in ways only the live system shows. This runs in the
repository's own release workflow, after production, for a while (docs/WATCH.md). The factory does not know where a
project is hosted, so the project supplies two commands of its own and the factory supplies everything round them:

  --check   asks the live system whether it is well. Exit 0: well. Exit 10: NOT well. Anything else, or taking too
            long: could not tell. (Not 1: that is how a script that crashes ends, and a check that crashed has not
            seen the live system.)
  --undo    puts back what was there before the release. Exit 0: done. Optional: without it a release that goes
            wrong is reported and left as it is.

  --counts  for a system that fails a little all the time, where "well" means "no worse than before". The project's
            command prints how many runs and failures each part has had since the release, and over a time before
            it; THE FACTORY judges whether failures have risen (see JUDGING COUNTS). Exit 0 with the numbers; any
            other exit: could not tell.

Give `--check`, `--counts`, or both. With both, a look is well only if both are.

JUDGING COUNTS

`--counts` prints one JSON object: `{"since": {"api": {"errors": 7, "calls": 90}}, "before": {"api": {"errors": 40, "calls": 10000}}}`.
A part has gone wrong when either:

- **every run since the release failed**: at least 2 runs, all failed, and before the release fewer than half did; or
- **failures have risen**: at least `--min-errors` failures (5 unless said; a part may give its own as `"min_errors"`),
  at a rate above `--rate-floor` (2%), and at least `--rate-multiple` (3) times the rate before.

A part with no history counts as never having failed. Every part must carry both `errors` and `calls`, every time,
with noughts when nothing has happened yet: numbers that are missing, misnamed, or show more failures than runs are
"could not tell", and so is an answer with no parts in it. These are the rules Salience's own watch has run on since
November 2026; the numbers can be changed, the shape cannot.

WHAT IT DOES

- Looks every `--every` minutes for `--minutes`. After a look that was not "well" it looks again a minute later.
- **Not well, `--confirm` looks (2 unless said) with no "well" between them: the release has gone wrong.** One bad look is never
  enough: a check can fail for a moment by itself. The undo is run, once. Then the check is run once more, to say
  what state things were left in.
- **Could not tell, `--lost` looks in a row (3 unless said): the watch has failed.** Nothing is undone, since
  nothing is known to be wrong; but nobody is watching, and a person is told.
- Either way it opens the issue that tells a person and holds every later unattended release on the line (when the
  line's gate has `open_action: watch-failed`), and exits 1, so the run fails. A run that failed is not counted as a
  release by the gate, which is right: an undone release is not the last release.
- Well to the end: exits 0 and says so.

Each command is a program and its arguments, run without a shell: for pipes or several steps, put them in a script
and name the script. The check's and the undo's output goes to the run's log and nowhere else. From the counts, the issue carries the
names of the parts that rose and their numbers, and nothing more: anyone who can read the repository's issues can
read it.

IN A WORKFLOW OF ITS OWN (`--release-run`), the release workflow starts the watch itself when production has
succeeded (`workflow_dispatch`, from the factory's release-watch-start workflow), so that every release is watched
however it was started: GitHub starts no `workflow_run` workflow for a run that a workflow's own token started. Since
anyone who can write may start it too, with any run id, such a watch first proves what it was given (`prove`), and of
two watches on one release the later stands down (`watched_already`). A watch started by `workflow_run` (the wiring
before 0.91.0) works as before.

WAITING BEHIND A WAIT TIMER (v0.124.0, `--legs`; starter/factory-release-watch-wait-timer.yml; docs/WATCH.md,
"Waiting without holding a machine"). A watch in a workflow of its own may wait between its looks behind a GitHub
environment with a wait timer, which holds no machine, in place of sleeping on one. The workflow is then a first
job and a chain of `--legs` jobs, one after another, one look each:

  the first job   proves the release and looks at once, exactly as above; doubts are followed up in the same job.
                  Still watching: it hands on what it proved and when the watch began (`go=yes` and `state`), and
                  ends green with no notice.
  each leg        (`--leg K`) is started by GitHub once the environment's timer has run, and looks at the time the
                  watch would have (K looks of `--every` after it began; the last at `--minutes`). If GitHub started
                  it sooner (no timer, or a shorter one: an environment that does not exist is made by GitHub with
                  none), it says so loudly and sleeps on its machine until then, so the watch is never shorter than
                  it says. A doubt is followed up a minute later in the same leg, as above. The last leg, well,
                  ends the watch well.
  the last job    (`--legs-ended`) runs only when the legs did not all succeed: when a leg ended the watch (it went
                  wrong, or could not tell) it has already told a person and left its notice, and nothing more is
                  done; otherwise (a leg that crashed, ran out of time, was cancelled, or was never started) the
                  watch did not finish, and that is told as a watch that failed.

Whatever ends the watch ends it exactly as above: the same issue, the same notice, the same undo, run once.

IT DOES NOT FIX THE BRANCH. After an undo the branch still holds the change that went wrong, and the next release
would send it out again. The issue says so, and holds the line until a person closes it.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import urllib.parse

from . import config, release, release_gate

KIND = "watch-failed"
NOTICE = "factory-watch"         # the title of the notice the watch leaves on its job; events.py reads it back
WELL, NOT_WELL, UNKNOWN = "well", "not well", "could not tell"
FINE, WENT_WRONG, LOST = "fine", "went wrong", "lost"
BAD_CODE = 10                   # the check's "not well". Not 1, which a crash gives
SOON = 60                       # seconds before looking again after a look that was not "well"
SKIPPED = "skipped"             # the undo was not run: a later release has gone out since
EXTRA: dict = {}                # handed to the project's commands beside the job's own environment (see main)
LATER_RUNS = 20                 # how many later runs of the release workflow are looked through before an undo


def command_run(command: str, timeout: int, keep: bool = False) -> tuple[int, bytes]:
    """Runs a program and its arguments (no shell) and returns how it ended and, with `keep`, what it printed.
    The program gets a process group of its own, and on a timeout the whole group is ended: a script whose child
    hangs (a cloud command waiting on the network, say) would otherwise keep the watch waiting past its time."""
    proc = subprocess.Popen(shlex.split(command), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE if keep else None, env={**os.environ, **EXTRA}, start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        raise
    return proc.returncode, out or b""


def run(command: str, timeout: int) -> str:
    """Runs one of the project's commands. Its output goes straight to the log; only how it ended is read."""
    try:
        code, _ = command_run(command, timeout)      # no shell: a program and its arguments
    except subprocess.TimeoutExpired:
        print(f"(the command did not finish in {timeout} seconds)", flush=True)
        return UNKNOWN
    except (OSError, ValueError) as e:
        print(f"(the command could not be started: {type(e).__name__})", flush=True)
        return UNKNOWN
    return WELL if code == 0 else NOT_WELL if code == BAD_CODE else UNKNOWN


NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._:/-]{0,79}")
MAX_PARTS = 200


def number(value) -> float | None:
    return float(value) if type(value) in (int, float) and 0 <= value < 1e15 else None


def judge(counts, min_errors: int, floor: float, multiple: float) -> list[str] | None:
    """Why these counts say the release has gone wrong: a line for each part that has. [] when none has. None when
    the counts are not of the shape asked for (which is "could not tell", never "well")."""
    since, before = (counts.get("since"), counts.get("before")) if isinstance(counts, dict) else (None, None)
    if not isinstance(since, dict) or not isinstance(before, dict) or not since or len(since) > MAX_PARTS:
        return None
    out = []
    for name, now in since.items():
        # A part with no history is one that never failed before. But a part that is there must carry both numbers,
        # under these names: a misspelt or missing one read as nought would make every release look well.
        was = before.get(name, {"errors": 0, "calls": 0})
        if not isinstance(name, str) or not NAME.fullmatch(name) or not isinstance(now, dict) or not isinstance(was, dict):
            return None
        errors, calls = number(now.get("errors")), number(now.get("calls"))
        old_errors, old_calls = number(was.get("errors")), number(was.get("calls"))
        least = now.get("min_errors", min_errors)
        if None in (errors, calls, old_errors, old_calls) or type(least) is not int or not 1 <= least <= 1_000_000:
            return None
        if errors > calls or old_errors > old_calls:
            return None              # more failures than runs: the two numbers are not counting the same thing
        rate, base = (errors / calls if calls else 0.0), (old_errors / old_calls if old_calls else 0.0)
        if calls >= 2 and errors >= calls and base < 0.5:
            out.append(f"`{name}`: every run since the release failed ({errors:g} of {calls:g}); before the release {base:.1%} failed")
        elif errors >= least and rate > floor and rate >= multiple * base:
            out.append(f"`{name}`: {errors:g} failures in {calls:g} runs since the release ({rate:.1%}); before the release {base:.1%} failed")
    return out


def read_counts(command: str, timeout: int):
    """Runs the project's counts command and returns what it printed, as data; None when it could not be had."""
    try:
        code, printed = command_run(command, timeout, True)
    except subprocess.TimeoutExpired:
        print(f"(the counts command did not finish in {timeout} seconds)", flush=True)
        return None
    except (OSError, ValueError) as e:
        print(f"(the counts command could not be started: {type(e).__name__})", flush=True)
        return None
    if code != 0:
        print(f"(the counts command ended with {code})", flush=True)
        return None
    if len(printed) > 1_000_000:
        print("(the counts command printed more than a million bytes)", flush=True)
        return None
    try:
        return json.loads(printed.decode("utf-8"))
    except (ValueError, RecursionError):
        print("(what the counts command printed is not JSON)", flush=True)
        return None


def watch(look, minutes: float, every: float, confirm: int, lost: int, clock=time.monotonic, sleep=time.sleep) -> tuple[str, int]:
    """Looks until the time is up or the looks say something is wrong. Returns (FINE | WENT_WRONG | LOST, looks made).
    The time being up never ends it in the middle of a doubt: a look that was not "well" is always followed up."""
    end, bad, blind, looks = clock() + minutes * 60, 0, 0, 0
    while True:
        seen = look()
        looks += 1
        print(f"look {looks}: {seen}", flush=True)
        if seen == WELL:
            bad = blind = 0
        elif seen == NOT_WELL:
            bad, blind = bad + 1, 0
        else:
            blind += 1
        if bad >= confirm:
            return WENT_WRONG, looks
        if blind >= lost:
            return LOST, looks
        if seen == WELL and clock() >= end:
            return FINE, looks
        sleep(SOON if seen != WELL else max(1, min(every * 60, end - clock())))


# --- when the watch runs in a workflow of its own, started when the release workflow finishes ---

def release_runs(gh, line: dict) -> list:
    listed = gh.get(f"actions/workflows/{line['workflow']}/runs?per_page=100")
    runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
    if not isinstance(runs, list):
        raise ValueError("GitHub's list of runs could not be read")
    return [r for r in runs if isinstance(r, dict) and type(r.get("id")) is int and type(r.get("run_number")) is int]


def let_go(gh, run: dict, line: dict, job: str, finished: bool) -> str | None:
    """When this run released on the line, by GitHub's account of its jobs; None if it did not. With `job` (the name
    of the project's job that does the releasing) that job must have succeeded, whatever became of the run after;
    without, the run must have been a release as the gate itself reads one (release.was_release). With `finished`
    false, a release still under way counts too."""
    if job:
        found = [j for j in release.jobs_of(gh, run["id"]) if isinstance(j, dict) and j.get("name") == job]
        if len(found) != 1:
            if finished and run.get("conclusion") in ("success", "failure"):      # such a run lists every job, skipped ones too: the name given is not a job's
                raise ValueError(f"the release workflow has no one job called {job[:80]}")
            return None
        if found[0].get("conclusion") == "success" or (not finished and found[0].get("status") in ("in_progress", "queued")):
            return str(found[0].get("completed_at") or run.get("updated_at") or "")
        return None
    jobs = (gh.get(f"actions/runs/{run['id']}/jobs?per_page=100&filter=all") or {}).get("jobs") or []
    if release.nothing(jobs, line["id"]):
        return None
    if finished:
        path = ".github/workflows/" + line["workflow"]
        return str(run.get("updated_at") or "") if release.was_release(run, jobs, gh.repo, run.get("head_branch"), path, line["id"]) else None
    return str(run.get("updated_at") or "") if any(release.went(of_one, line["id"]) for of_one in by_attempt(jobs)) else None


def by_attempt(jobs: list) -> list[list]:
    attempts: dict = {}
    for j in jobs:
        if isinstance(j, dict):
            attempts.setdefault(j.get("run_attempt"), []).append(j)
    return list(attempts.values())


def the_release(gh, line: dict, branch: str, run_id: str, job: str, run: dict | None = None) -> dict | None:
    """The release that run `run_id` made on this line: its commit, its number, when it went out, its page. None
    when that run released nothing on the line (a hold, a failed test, another branch), which is most runs' story.
    A failure to read raises. `run` is GitHub's account of the run when it has just been read."""
    run = run if run is not None else gh.get(f"actions/runs/{run_id}")
    if (not isinstance(run, dict) or type(run.get("id")) is not int or type(run.get("run_number")) is not int
            or run.get("path") != ".github/workflows/" + line["workflow"] or run.get("head_branch") != branch
            or run.get("event") not in ("push", "workflow_dispatch") or run.get("status") != "completed"
            or not isinstance(run.get("head_sha"), str) or not release_gate.SHA.fullmatch(run["head_sha"])):
        return None
    at = let_go(gh, run, line, job, True)
    if at is None:
        return None
    url = run.get("html_url") if str(run.get("html_url") or "").startswith("https://") else ""
    return {"id": run["id"], "number": run["run_number"], "head": run["head_sha"], "at": at, "url": url}


def released_since(gh, line: dict, branch: str, number: int, job: str) -> bool:
    """Has the line been released again, or is it being, by a later run than number `number`? Asked just before an
    undo: putting back what was there before THIS release would take a later one away with it. A failure to read
    raises; the caller then undoes, since a release known to be wrong is the surer harm."""
    later = [r for r in release_runs(gh, line) if r["run_number"] > number and r.get("head_branch") == branch and r.get("event") in ("push", "workflow_dispatch")]
    return any(let_go(gh, r, line, job, False) is not None for r in sorted(later, key=lambda r: r["run_number"])[-LATER_RUNS:])


# --- when the release workflow starts the watch itself (`workflow_dispatch`, docs/WATCH.md) ---
#
# Anyone who can write to the repository, and any workflow's own token, can start a workflow that takes
# `workflow_dispatch`, with any run id typed in. So a watch started that way believes nothing it was given until it
# has proved it from GitHub's own account: the run is a finished release of this line (as the gate reads one), on the
# releasing branch, the line's newest, and recent; and no other watch is already on it. Anything else ends the watch
# before it looks at, undoes, or writes anything.

PLAIN_RUN = re.compile(r"[1-9][0-9]{0,19}")      # a run's id as GitHub gives it: digits, no leading nought
RUN_NAME = "watch after release run "            # the watch workflow's `run-name:`, then the release run's id
NAMED = re.compile(re.escape(RUN_NAME) + r"([1-9][0-9]{0,19})")
FINISH_WAIT = 600                # seconds a started watch waits for the release run that started it to finish
FINISH_POLL = 15                 # seconds between asking
RECENT = 60                      # minutes: a release that finished longer ago than this is not watched when asked for now
STARTER = re.compile(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}/\.github/workflows/release-watch-start\.yml@\S{1,100}")


def stamp(value) -> str | None:
    return value[:19] if isinstance(value, str) and release.STAMP.match(value) else None


def finished(gh, run_id: str, clock, sleep) -> dict | None:
    """GitHub's account of run `run_id` once it has finished; None if it has not finished after FINISH_WAIT seconds.
    The release workflow starts the watch from its last job, so the run is still going when the watch begins."""
    end = clock() + FINISH_WAIT
    while True:
        run = gh.get(f"actions/runs/{run_id}")
        if not isinstance(run, dict):
            raise ValueError("the release run could not be read")
        if run.get("status") == "completed":
            return run
        if clock() >= end:
            return None
        sleep(FINISH_POLL)


def released_after(gh, line: dict, branch: str, run: dict, job: str) -> bool:
    """Has the line a finished release started later than `run`? Later as the gate reads "last": started later
    (a re-run of an old release is a release again), then numbered later. Every later run in GitHub's list is read,
    newest first, until a release is found: a newer release may have any number of runs after it that released
    nothing. When `run` itself is not in the list (more runs since it than one page holds), whether it is the newest
    cannot be told, and this raises, as does a failure to read: the watch then does nothing, red."""
    runs = release_runs(gh, line)
    if not any(r["id"] == run["id"] for r in runs):
        raise ValueError("there have been too many runs of the release workflow since this release to tell whether it is the newest")
    key = lambda r: (str(r.get("run_started_at") or r.get("created_at") or ""), r["run_number"])      # noqa: E731
    later = [r for r in runs if r["id"] != run["id"] and key(r) > key(run) and r.get("status") == "completed"
             and r.get("head_branch") == branch and r.get("event") in ("push", "workflow_dispatch")]
    # Without a releasing job named, only a run that succeeded can be a release (release.was_release): the others
    # cost no reading.
    later = [r for r in later if job or r.get("conclusion") == "success" or release.may_have_told(r)]
    return any(let_go(gh, r, line, job, True) is not None for r in sorted(later, key=key, reverse=True))


def watch_concluded(gh, run: dict):
    """How a finished watch run ended, passing over the job that only starts the events workflow (release.concluded):
    that job runs after the watch has ended, and its being cancelled or running out of time does not mean the watch
    watched nothing to the end. Its jobs are read only when that job may have changed GitHub's conclusion."""
    if not release.may_have_told(run):
        return run.get("conclusion")
    return release.concluded(run, (gh.get(f"actions/runs/{run['id']}/jobs?per_page=100") or {}).get("jobs") or [])


def watched_already(gh, line: dict, branch: str, run: dict, own: str, required: bool) -> dict | None:
    """Another run of this watch workflow that is watching, or has watched, the release made by `run`; None when
    there is none. `own` is this watch's run id.

    Each watch run carries the release run's id in its name (RUN_NAME, from the workflow's `run-name:`). Only runs
    of the line's own watch workflow that GitHub started from the releasing branch (`workflow_dispatch`) or from the
    default branch (`workflow_run`) are believed: both run the file a pull request had to bring in. Such a run whose
    name carries a run id IS a watch of that run, whoever started it, since its code proves the rest before watching.
    It counts when it was made after this attempt of the release began (an older attempt's watch does not), is
    numbered before this one (so of two, exactly one stands down), and either has not finished or finished, well or
    not, after the release did (one that ended before then never watched it; one cancelled watched nothing to the
    end). With `required`, this run's own name must carry the release run's id: otherwise raises."""
    listed = gh.get(f"actions/workflows/{line['watch']}/runs?per_page=100")
    runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
    if not isinstance(runs, list) or not all(isinstance(r, dict) and type(r.get("id")) is int and type(r.get("run_number")) is int for r in runs):
        raise ValueError("GitHub's list of the watch's runs could not be read")
    mine = [r for r in runs if str(r["id"]) == own]
    if len(mine) != 1:
        raise ValueError("this watch's own run is not in GitHub's list of the watch workflow's runs")
    if required and mine[0].get("display_title") != RUN_NAME + str(run["id"]):
        raise ValueError(f"this watch's run is not named `{RUN_NAME}<the release run>`, so another watch of the same release could not be told: "
                         "give the watch workflow the starter's `run-name:` line")
    began, ended = stamp(run.get("run_started_at") or run.get("created_at")), stamp(run.get("updated_at"))
    if not began or not ended:
        raise ValueError("when the release run began and ended could not be read")
    for other in sorted(runs, key=lambda r: r["run_number"]):
        said = NAMED.fullmatch(str(other.get("display_title") or ""))
        if other is mine[0] or not said or said.group(1) != str(run["id"]) or other["run_number"] >= mine[0]["run_number"]:
            continue
        if not (other.get("event") == "workflow_run" or (other.get("event") == "workflow_dispatch" and other.get("head_branch") == branch)):
            continue
        made = stamp(other.get("created_at"))
        if not made or made < began:
            continue
        if other.get("status") == "completed" and (watch_concluded(gh, other) not in ("success", "failure") or (stamp(other.get("updated_at")) or "") < ended):
            continue
        return other
    return None


START_IF = "!cancelled() && needs.production.result == 'success'"     # the start-watch job's condition: see starts_if


def starts_if(value) -> bool:
    """Is this the start-watch job's condition, and no other? With GitHub's default condition the job is skipped
    whenever any job before production was skipped (a second gate, an optional step), production's success
    notwithstanding, and a skipped job leaves the run green: a release then goes out with no watch and no word. This
    condition runs it whenever production succeeded, and not in a run that was cancelled. Spaces and the `${{ }}`
    around it do not matter; anything else does."""
    if not isinstance(value, str):
        return False
    said = " ".join(value.split())
    if said.startswith("${{") and said.endswith("}}"):
        said = " ".join(said[3:-2].split())
    return said == START_IF


def dispatchable(watcher) -> bool:
    """Does this watch workflow (its file, read as YAML) take `workflow_dispatch` with a `release_run` input?"""
    on = watcher.get("on", watcher.get(True)) if isinstance(watcher, dict) else None       # YAML 1.1 reads the key `on` as true
    dispatch = on.get("workflow_dispatch") if isinstance(on, dict) else None
    inputs = dispatch.get("inputs") if isinstance(dispatch, dict) else None
    return isinstance(inputs, dict) and "release_run" in inputs


def release_starts_watch(gh, line: dict, branch: str) -> bool:
    """Does this line's release start its own watch? True only when, at the head of the releasing branch, the line's
    watch workflow (`watch` in the factory file) can be started by `workflow_dispatch` with a `release_run` input and
    is named by run (`run-name:` with `inputs.release_run`), AND the line's release workflow has a job that calls the
    factory's release-watch-start workflow for this line and this watch, needs `production`, and has exactly the
    condition `starts_if` accepts (no `if:` at all is the form GitHub skips: see there). Then a release is watched
    however it was started, by a merge, a person, or a workflow's own token (the batching timer's).

    Anything that cannot be read, or reads otherwise, is False: a caller deciding whether a release would go
    unwatched must take "not known" as "unwatched"."""
    try:
        if not line.get("workflow") or not line.get("watch"):
            return False
        ref = urllib.parse.quote(branch, safe="")
        watcher = config.read_yaml(gh.raw_file(".github/workflows/" + line["watch"], ref))
        releaser = config.read_yaml(gh.raw_file(".github/workflows/" + line["workflow"], ref))
        if not isinstance(watcher, dict) or not isinstance(releaser, dict):
            return False
        if not dispatchable(watcher) or "inputs.release_run" not in str(watcher.get("run-name") or ""):
            return False
        jobs = releaser.get("jobs")
        return isinstance(jobs, dict) and any(
            isinstance(job, dict) and STARTER.fullmatch(str(job.get("uses") or "")) and starts_if(job.get("if"))
            and (job.get("needs") == "production" or (isinstance(job.get("needs"), list) and "production" in job["needs"]))
            and isinstance(job.get("with"), dict) and job["with"].get("watch") == line["watch"] and job["with"].get("line") == line["id"]
            for job in jobs.values())
    except Exception:  # noqa: BLE001  not known is not "watched"
        return False


def title(line_id: str) -> str:
    return f"[ACTION NEEDED] Release of {line_id}: the watch afterwards failed"


NOT_CHECKED = "not checked"


def happened(head: str, run_url: str, outcome: str, undo: str | None, after: str | None, risen: tuple = (),
             unfinished: bool = False) -> tuple[list[str], str]:
    """What happened this time, and what a person should do about it: all of it the factory's own words. `unfinished`:
    a watch waiting behind a wait timer whose looks did not all run (v0.124.0)."""
    if unfinished:
        saw = (f"After `{head[:7]}` was released, the watch's looks did not all run to the end: one crashed, ran out of time, was cancelled, "
               "or was never started (an environment that asks for a person's approval, refused).")
        return ([f"**What happened:** {saw} ({run_url})", "**Nothing was undone,** since nothing is known to be wrong. But the release was not watched for all its minutes."],
                "look at the run to see which look did not run and why, check the live system yourself, then close this issue.")
    if outcome == WENT_WRONG:
        saw = (f"After `{head[:7]}` was released, failures on the live system rose, at more than one look." if risen else
               f"After `{head[:7]}` was released, the project's own check of the live system said it was not well, more than once.")
        undone = {None: "**Nothing was undone:** this project has given the watch no undo command. The release is still live.",
                  SKIPPED: "**Nothing was undone:** the line was released again while this release was being watched, and putting back what was there "
                           "before would have taken the later release away too. What is live now is the later release, which may still hold what went wrong.",
                  WELL: "**The release was undone:** the project's undo command ran and finished.",
                  }.get(undo, "**The undo did not finish.** The project's undo command was run and failed or ran out of time. What is live now is not known.")
        now = "" if undo in (None, SKIPPED) else {WELL: " Checked again afterwards, the live system was well.", NOT_WELL: " Checked again afterwards, the live system was STILL NOT WELL.",
                                       NOT_CHECKED: " The counts are of everything since the release, so they cannot say whether it is well now: look yourself.",
                                       }.get(after, " Whether the live system is well now could not be told.")
        do = ("look at the run, and at the live system. The branch still holds the change that went wrong, so the next release would send it out again: "
              "revert it or fix it on the branch first. Then close this issue.")
    else:
        saw = f"After `{head[:7]}` was released, the project's own commands for looking at the live system could not give an answer, several times in a row."
        undone, now = "**Nothing was undone,** since nothing is known to be wrong. But the release was not watched.", ""
        do = "look at the run to see why they could not answer, check the live system yourself, then close this issue."
    return [f"**What happened:** {saw} ({run_url})", *[f"- {release.one(r)}" for r in risen][:20], undone + now], do


def text(line_id: str, head: str, run_url: str, outcome: str, undo: str | None, after: str | None, risen: tuple = (), holds: bool = True,
         unfinished: bool = False) -> str:
    """The issue's body. `holds`: whether the line's gate has the rule that makes this issue hold later releases."""
    what, do = happened(head, run_url, outcome, undo, after, risen, unfinished)
    stopped = (f"**What is stopped:** every unattended release of line `{line_id}`, while this issue is open." if holds else
               f"**What is stopped:** NOTHING. Line `{line_id}`'s gate has no `open_action: {KIND}` rule in the factory file, so later merges are still released unattended. Add the rule.")
    nothing = ("**If you do nothing:** nothing more is released on this line without a person starting it." if holds else
               "**If you do nothing:** later merges go on being released, on top of whatever state this release left.")
    return "\n".join([stopped, *what, nothing,
                      f"**What to do:** {do}", "", release.wrong_mark(line_id, KIND), ""])


def again(head: str, run_url: str, outcome: str, undo: str | None, after: str | None, risen: tuple = (), unfinished: bool = False) -> str:
    """The comment on an issue that is already open: what happened THIS time, which may not be what the issue says."""
    what, do = happened(head, run_url, outcome, undo, after, risen, unfinished)
    return "\n".join(["**It happened again.** This time:", "", *what, f"**What to do:** {do}"])


def tell(env: dict, line_id: str, body_for, again_for, gh=None, of: dict | None = None) -> int | None:
    """Opens the issue, or adds to the one already open. Returns its number, or None if it could not be written.
    `of` is the release being watched, when the watch runs in a workflow of its own: this run's commit is then not it."""
    try:
        gh, cfg, line, _ = release.setup(env, line_id, gh=gh)
        head = of["head"] if of else env.get("GITHUB_SHA") or ""
        run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{gh.repo}/actions/runs/{env.get('GITHUB_RUN_ID') or ''}"
        if of and of.get("url"):
            run_url += f", watching the release made by {of['url']}"
        holds = KIND in (line["gate"] or {}).get("open_actions", [])
        if not holds:
            print(f"WARNING: line {line_id}'s gate has no `open_action: {KIND}` among its hold_when rules, so the issue this opens "
                  "will tell people but will NOT hold the line.", file=sys.stderr)
        found = release.find_issue(gh, release.wrong_mark(line_id, KIND), title(line_id))
        if found:
            release.post(gh, f"issues/{found['number']}/comments", {"body": again_for(head, run_url)})
            return found["number"]
        return release.open_issue(gh, cfg, title(line_id), body_for(head, run_url, holds), release.WRONG_LABEL)
    except Exception as e:  # noqa: BLE001  the watch's answer stands whether or not the issue could be written
        print(f"The issue could not be written ({type(e).__name__}: {release.one(e)}).", file=sys.stderr)
        return None


def prove(gh, env: dict, line: dict, branch: str, run_id: str, job: str, clock, sleep, now) -> tuple[dict | None, int, str]:
    """For a watch the release workflow started (`workflow_dispatch`): (the release to watch, 0, "") once every
    check has passed, or (None, exit code, why) when it must not watch. 0, green, when there is plainly nothing for
    it to do (no release of this line, a later one, another watch already on it): a watch that anyone may start must
    not turn the release red by being started for nothing. 1, red, when a release may be going unwatched (it had not
    finished, it is too old to watch now, or what was needed could not be read); 2 for a set-up this cannot work in.
    Nothing is undone and no issue is written on any of these: the red run is how a person sees it."""
    own = release.workflow_path(env.get("GITHUB_WORKFLOW_REF") or "", gh.repo)
    if not line.get("watch") or own != ".github/workflows/" + line["watch"]:
        return None, 2, (f"line {line['id']} does not name this workflow as its `watch` in the factory file, so the gate would not wait for it. "
                         "Name it there (docs/WATCH.md).")
    if env.get("GITHUB_REF") != f"refs/heads/{branch}":
        return None, 0, f"this watch was started on {release.one(env.get('GITHUB_REF') or 'no branch')}, not on the releasing branch {branch}: nothing is watched."
    run = finished(gh, run_id, clock, sleep)
    if run is None:
        return None, 1, f"run {run_id} had not finished after {FINISH_WAIT // 60} minutes, so whether it released could not be told. NOTHING IS BEING WATCHED."
    if (run.get("repository") or {}).get("full_name") != gh.repo:
        return None, 0, f"run {run_id} is not a run of this repository: nothing to watch."
    of = the_release(gh, line, branch, run_id, job, run)
    if of is None:
        return None, 0, f"run {run_id} released nothing on line {line['id']}: nothing to watch."
    if released_after(gh, line, branch, run, job):
        return None, 0, f"run {run_id} is not line {line['id']}'s newest release; the newer one has a watch of its own. Nothing is watched here."
    ended = stamp(run.get("updated_at"))
    if not ended:
        return None, 1, "when the release run finished could not be read. NOTHING IS BEING WATCHED."
    age = now() - datetime.datetime.strptime(ended, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc)
    if age > datetime.timedelta(minutes=RECENT):
        return None, 1, (f"run {run_id} finished {int(age.total_seconds() // 60)} minutes ago, longer than the {RECENT} minutes in which a watch may start: "
                         "a watch started now would count failures from a stretch it never saw, and could undo a release long settled. NOTHING IS BEING WATCHED.")
    other = watched_already(gh, line, branch, run, env.get("GITHUB_RUN_ID") or "", True)
    if other:
        return None, 0, f"run {other['run_number']} of this watch is already watching run {run_id}. This one stands down."
    return of, 0, ""


# --- waiting behind a wait timer (`--legs`, v0.124.0) ---

TOP_UP = "factory-watch-wait"     # the title of the warning a leg leaves when GitHub started it before its time
LEG_EARLY = 30                    # seconds a leg may start before its time without being topped up
FIELDS = ("id", "number", "head", "at", "url")


def handed_on(text_in) -> dict | None:
    """What the first job proved and handed on (`state`), or None when it is not exactly that shape."""
    try:
        state = json.loads(text_in) if isinstance(text_in, str) else None
    except (ValueError, RecursionError):
        return None
    of = state.get("of") if isinstance(state, dict) else None
    began = state.get("began") if isinstance(state, dict) else None
    if not isinstance(of, dict) or set(of) != set(FIELDS) or type(of["id"]) is not int or type(of["number"]) is not int \
            or not isinstance(of["head"], str) or not release_gate.SHA.fullmatch(of["head"]) or not isinstance(of["at"], str) \
            or not isinstance(of["url"], str) or type(began) not in (int, float) or not 1e9 < began < 1e11:
        return None
    return {"of": of, "began": float(began)}


def leg_time(began: float, leg: int, legs: int, every: float, minutes: float) -> float:
    """When leg `leg` of `legs` should look: `leg` looks of `every` minutes after the watch began, the last at
    `minutes`, so that a watch that ends well has watched for all of its minutes."""
    return began + (minutes * 60 if leg == legs else min(leg * every, minutes) * 60)


def wait_for_leg(due: float, every: float, wall=time.time, sleep=time.sleep) -> None:
    """A leg started before its time (no wait timer, or a shorter one) says so and waits here, on its machine; one
    started much later than its time says that too. Either way it then looks."""
    early = due - wall()
    if early > LEG_EARLY:
        print(f"::warning title={TOP_UP}::This look was started {early / 60:.1f} minutes before its time: the environment it waits "
              "behind has no wait timer, or a shorter one than --every. It waits here on its machine instead, so the watch is as long as it "
              "says, but this machine time is billed. Give the environment a wait timer of --every minutes (docs/WATCH.md).", flush=True)
        sleep(early)
    elif -early > every * 60 + 120:
        print(f"::warning title={TOP_UP}::This look was started {-early / 60:.1f} minutes after its time: the environment's wait timer is "
              "longer than --every, or the environment asks for a person's approval. The looks are further apart than the watch says.", flush=True)


def legs_ended_by_a_look(gh, run_id: str, line_id: str) -> bool | None:
    """Did a job of this run end the watch itself (a failed job carrying the watch's notice for this line)? None when
    it cannot be read, which the caller takes as no."""
    try:
        jobs = (gh.get(f"actions/runs/{run_id}/jobs?per_page=100&filter=latest") or {}).get("jobs")
        if not isinstance(jobs, list):
            return None
        for job in jobs:
            if not isinstance(job, dict) or job.get("conclusion") != "failure" or type(job.get("id")) is not int:
                continue
            notes = gh.get(f"check-runs/{job['id']}/annotations?per_page=50")
            for note in notes if isinstance(notes, list) else []:
                said = str((note or {}).get("message") or "").strip()
                if (note or {}).get("title") == NOTICE and said.startswith(f"line={line_id} outcome="):
                    return True
        return False
    except Exception:  # noqa: BLE001
        return None


def main(argv: list[str] | None = None, env: dict | None = None, look=run, clock=time.monotonic, sleep=time.sleep, gh=None, count=read_counts,
         now=lambda: datetime.datetime.now(datetime.timezone.utc)) -> int:
    parser = argparse.ArgumentParser(description="Watch the live system after a release; undo the release if it goes wrong.")
    parser.add_argument("--line", required=True)
    parser.add_argument("--check", default="", help="the project's command: exit 0 well, 10 not well, anything else could not tell")
    parser.add_argument("--counts", default="", help="the project's command that prints runs and failures since the release and before it, as JSON")
    parser.add_argument("--min-errors", type=int, default=5, help="counts: fewer failures than this since the release is never a rise")
    parser.add_argument("--rate-floor", type=float, default=0.02, help="counts: a failure rate at or under this is never a rise")
    parser.add_argument("--rate-multiple", type=float, default=3.0, help="counts: how many times the rate before counts as a rise")
    parser.add_argument("--undo", default="", help="the project's command that puts back what was there before")
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--every", type=float, default=5, help="minutes between looks")
    parser.add_argument("--confirm", type=int, default=2, help="looks in a row that must say `not well`")
    parser.add_argument("--lost", type=int, default=3, help="looks in a row that could not tell, before the watch gives up")
    parser.add_argument("--check-seconds", type=int, default=120, help="how long one look may take")
    parser.add_argument("--undo-seconds", type=int, default=900, help="how long the undo may take")
    parser.add_argument("--release-run", default=None, help="when the watch runs in a workflow of its own: the id of the release run to watch (given empty, nothing is watched)")
    parser.add_argument("--release-job", default="", help="with --release-run: the name of your job that does the releasing; the run is watched if that job succeeded")
    # v0.124.0: waiting behind a wait timer (see the module's notes)
    parser.add_argument("--legs", type=int, default=0, help="the number of jobs that each wait behind the environment's timer and look once")
    parser.add_argument("--leg", type=int, default=0, help="this job is leg N of --legs")
    parser.add_argument("--state", default="", help="with --leg or --legs-ended: what the first job handed on")
    parser.add_argument("--legs-ended", action="store_true", help="the job after the legs, run when they did not all succeed")
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env
    if not release_gate.LINE_ID.fullmatch(args.line):
        print("--line must be a line's id.", file=sys.stderr)
        return 2
    if not (0 < args.minutes <= 360 and 0 < args.every <= 60 and 1 <= args.confirm <= 10 and 1 <= args.lost <= 10
            and 1 <= args.check_seconds <= 3600 and 1 <= args.undo_seconds <= 3600 and (args.check.strip() or args.counts.strip())
            and 1 <= args.min_errors <= 1_000_000 and 0 <= args.rate_floor < 1 and 1 <= args.rate_multiple <= 1000):
        print("The watch needs --check or --counts, and its settings in range (--minutes up to 360, --every up to 60, --confirm and --lost 1 to 10, "
              "--rate-floor under 1, --rate-multiple 1 or more).", file=sys.stderr)
        return 2
    if args.legs or args.leg or args.legs_ended:
        wanted = -(-args.minutes // args.every)          # a look every --every minutes, the last at --minutes
        if args.release_run is None or not 1 <= args.legs <= 72 or args.legs != wanted or not 0 <= args.leg <= args.legs \
                or (args.leg and args.legs_ended) or (bool(args.leg) and not args.state):
            print(f"Waiting behind a wait timer needs --release-run, --legs equal to --minutes divided by --every rounded up ({wanted:g} here), "
                  "and, for a leg, what the first job handed on (--state). NOTHING IS BEING WATCHED.", file=sys.stderr)
            return 2
    if args.leg or args.legs_ended:
        return later_job(args, env, look, clock, sleep, gh, count, now)
    of = line = branch = None
    if args.release_run is None:
        # A mistyped --line would otherwise be found only when the watch fails and its issue cannot be written.
        try:
            release.setup(env, args.line, gh=gh)
        except release_gate.GateError as e:
            print(f"The factory file does not bear this watch out: {release.one(e)}", file=sys.stderr)
            return 2
        except Exception as e:  # noqa: BLE001  not being able to read it now is no reason not to watch
            print(f"(the factory file could not be read before the watch: {type(e).__name__}; watching all the same)", flush=True)
    if args.release_job and args.release_run is None:
        print("--release-job goes with --release-run.", file=sys.stderr)
        return 2
    if args.release_run is not None:
        # Started by the release workflow's own job, or by anyone else who may start a workflow by hand: everything
        # is proved first (prove). Started by GitHub when the release workflow finished (the wiring before 0.91.0):
        # as before, and it stands down if a watch the release started is already on the same release.
        dispatched = env.get("GITHUB_EVENT_NAME") != "workflow_run"
        if not (PLAIN_RUN if dispatched else release.RUN_ID).fullmatch(args.release_run) or len(args.release_job) > 200:
            print("--release-run must be a run's id: digits only, as GitHub gives it.", file=sys.stderr)
            return 2
        try:
            try:
                gh, _, line, branch = release.setup(env, args.line, gh=gh)
            except release_gate.GateError as e:
                print(f"The factory file does not bear this watch out: {release.one(e)}", file=sys.stderr)
                return 2
            if not line.get("workflow"):
                print(f"Line {args.line} must name its release `workflow` in the factory file for --release-run to be read.", file=sys.stderr)
                return 2
            if dispatched:
                of, code, why = prove(gh, env, line, branch, args.release_run, args.release_job, clock, sleep, now)
                if of is None:
                    print(why, file=sys.stderr if code else sys.stdout)
                    return code
            else:
                released_by = gh.get(f"actions/runs/{args.release_run}")
                of = the_release(gh, line, branch, args.release_run, args.release_job, released_by)
        except Exception as e:  # noqa: BLE001  nothing is known about the release, so nothing is watched: the run fails, which is how a person sees it
            print(f"The release to watch could not be read ({type(e).__name__}: {release.one(e)}). NOTHING IS BEING WATCHED.", file=sys.stderr)
            return 1
        if of is None:
            print(f"Run {args.release_run} released nothing on line {args.line}: nothing to watch.")
            return 0
        if not dispatched and line.get("watch"):
            try:
                other = watched_already(gh, line, branch, released_by, env.get("GITHUB_RUN_ID") or "", False)
            except Exception as e:  # noqa: BLE001  as before this check existed: watch
                print(f"(whether another watch is on this release could not be found out: {type(e).__name__}; watching)", flush=True)
                other = None
            if other:
                print(f"Run {other['run_number']} of this watch, started by the release itself, is already watching run {args.release_run}. This one stands down.")
                return 0
        print(f"Watching the release of {of['head'][:7]} (run {of['number']} of {line['workflow']}), which went out at {of['at']}.", flush=True)
        EXTRA.update({"FACTORY_RELEASE_RUN": str(of["id"]), "FACTORY_RELEASE_HEAD": of["head"], "FACTORY_RELEASED_AT": of["at"]})
    return conclude(args, env, look, clock, sleep, gh, count, of, line, branch, now().timestamp(), first=True)


def later_job(args, env, look, clock, sleep, gh, count, now) -> int:
    """A leg (`--leg K`), or the job after the legs (`--legs-ended`), of a watch that waits behind a wait timer. What
    the first job proved is taken as it handed it on, in this same run; nothing is proved again."""
    state = handed_on(args.state)
    of = state["of"] if state else None
    try:
        gh, _, line, branch = release.setup(env, args.line, gh=gh)
    except Exception as e:  # noqa: BLE001  without the line nothing can be undone or told: the run fails, and says so
        print(f"The factory file could not be read for this look ({type(e).__name__}: {release.one(e)}). NOTHING MORE IS BEING WATCHED.", file=sys.stderr)
        return 1                                     # (a leg: the job after the legs tells a person)
    if args.legs_ended:
        if of is not None and legs_ended_by_a_look(gh, env.get("GITHUB_RUN_ID") or "", args.line):
            print("A look ended the watch, and has told what it found. Nothing more to do.")
            return 0
        return unfinished(args, env, gh, of)
    if state is None:
        print("What the first job handed on cannot be read. NOTHING MORE IS BEING WATCHED.", file=sys.stderr)
        return 1                                     # (the job after the legs then tells a person)
    EXTRA.update({"FACTORY_RELEASE_RUN": str(of["id"]), "FACTORY_RELEASE_HEAD": of["head"], "FACTORY_RELEASED_AT": of["at"]})
    wait_for_leg(leg_time(state["began"], args.leg, args.legs, args.every, args.minutes), args.every, lambda: now().timestamp(), sleep)
    print(f"Look {args.leg} of {args.legs} after the first, watching the release of {of['head'][:7]} (run {of['number']}).", flush=True)
    return conclude(args, env, look, clock, sleep, gh, count, of, line, branch, state["began"], leg=args.leg)


def unfinished(args, env, gh, of) -> int:
    """The watch's looks did not all run: told as a watch that failed (the same issue, which holds the line, and the
    same notice, `lost`), never as well. Nothing is undone: nothing is known to be wrong."""
    number = tell(env, args.line, lambda head, run_url, holds=True: text(args.line, head, run_url, LOST, None, None, (), holds, unfinished=True),
                  lambda head, run_url: again(head, run_url, LOST, None, None, (), unfinished=True), gh, of)
    said = (f"## Watch after release, line {args.line}: COULD NOT WATCH\n\nThe watch's looks did not all run to the end (one crashed, ran out "
            "of time, was cancelled, or was never started), so the release was not watched for all its minutes. Nothing was undone.\n\n"
            + (f"A person is told in issue #{number}.\n" if number else "**The issue that tells a person could not be written.**\n"))
    print(said)
    print(f"::notice title={NOTICE}::line={args.line} outcome=lost" + (f" run={of['id']}" if of else ""), flush=True)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(said)
    return 1


def conclude(args, env, look, clock, sleep, gh, count, of, line, branch, began, first=False, leg=0) -> int:
    """Looks, and ends the watch as the module's notes say. With --legs: the first job and each leg look one round
    (a doubt followed up until it is settled); only a round that settles the watch, or the last leg's, ends it."""
    risen: list[str] = []

    def one_look() -> str:
        """Counts first, when there are any: they are the finer instrument. Then the check."""
        risen.clear()
        if args.counts.strip():
            found = judge(count(args.counts, args.check_seconds), args.min_errors, args.rate_floor, args.rate_multiple)
            if found is None:
                return UNKNOWN
            if found:
                risen.extend(found)
                for line in found:
                    print(f"RISEN: {line}", flush=True)
                return NOT_WELL
        return look(args.check, args.check_seconds) if args.check.strip() else WELL

    rounds = args.legs and leg < args.legs        # the first job, or a leg before the last: one round only
    outcome, looks = watch(one_look, 0 if args.legs else args.minutes, args.every, args.confirm, args.lost, clock, sleep)
    why = tuple(risen)
    if outcome == FINE and rounds:
        if first:
            state = json.dumps({"of": {k: of[k] for k in FIELDS}, "began": began}, sort_keys=True)
            if not env.get("GITHUB_OUTPUT"):
                print("There is no step output to hand the watch on in.", file=sys.stderr)
                return unfinished(args, env, gh, of)
            with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                fh.write(f"go=yes\nstate={state}\n")
        print(f"Look {leg} of {args.legs} after the first: well. The watch goes on behind the environment's wait timer." if leg else
              f"The first look: well. The watch goes on in {args.legs} more looks, each behind the environment's wait timer.", flush=True)
        return 0
    if outcome == FINE:
        said = (f"## Watch after release, line {args.line}: WELL\n\nThe watch ended with the live system well, after {looks} looks over {args.minutes:g} minutes.\n"
                if not args.legs else f"## Watch after release, line {args.line}: WELL\n\nThe watch ended with the live system well, after its {args.legs + 1} "
                f"looks over {args.minutes:g} minutes, each waiting behind the environment's wait timer.\n")
        undo = after = None
    else:
        undo = after = None
        if outcome == WENT_WRONG and args.undo.strip():
            again_since = False
            if of:
                try:
                    again_since = released_since(gh, line, branch, of["number"], args.release_job)
                except Exception as e:  # noqa: BLE001  a release known to be wrong is the surer harm: undo
                    print(f"Whether the line has been released again since could not be found out ({type(e).__name__}); undoing.", flush=True)
            if again_since:
                print("The release has gone wrong, but the line has been released again since. The undo is NOT run.", flush=True)
                undo = SKIPPED
            else:
                print("The release has gone wrong. Running the undo.", flush=True)
                undo = look(args.undo, args.undo_seconds)
                print(f"undo: {'done' if undo == WELL else 'DID NOT FINISH'}", flush=True)
                after = look(args.check, args.check_seconds) if args.check.strip() else NOT_CHECKED
                print(f"after the undo: {after}", flush=True)
        number = tell(env, args.line, lambda head, run_url, holds=True: text(args.line, head, run_url, outcome, undo, after, why, holds),
                      lambda head, run_url: again(head, run_url, outcome, undo, after, why), gh, of)
        words = "WENT WRONG" if outcome == WENT_WRONG else "COULD NOT WATCH"
        what = ("nothing was undone (no undo command)" if outcome == WENT_WRONG and undo is None else
                "nothing was undone: the line has been released again since" if undo == SKIPPED else
                f"the undo {'finished' if undo == WELL else 'DID NOT FINISH'}; afterwards the live system was: {after}" if outcome == WENT_WRONG else
                "the live system could not be looked at; nothing was undone")
        said = (f"## Watch after release, line {args.line}: {words}\n\nAfter {looks} looks: {what}.\n\n"
                + (f"A person is told in issue #{number}.\n" if number else "**The issue that tells a person could not be written.**\n"))
    print(said)
    # One line GitHub keeps beside the job, which the record reads back (events.py): what the watch concluded.
    ended = ("well" if outcome == FINE else "lost" if outcome == LOST else
             "not-undone" if undo is None else "superseded" if undo == SKIPPED else "undone" if undo == WELL else "undo-failed")
    print(f"::notice title={NOTICE}::line={args.line} outcome={ended}" + (f" run={of['id']}" if of else ""), flush=True)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(said)
    return 0 if outcome == FINE else 1


if __name__ == "__main__":
    sys.exit(main())
