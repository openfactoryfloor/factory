"""The release gate at work: gather the facts, ask the rules, and tell a person when a release is held.

    python -m factory.release start    --line api        (on a line that batches: should a release start now?)
    python -m factory.release decide   --line api        (EVENT and TYPED are read from the environment)
    python -m factory.release waiting  --line api [--json]   (what waits on the line; reads only)
    python -m factory.release batch    --line api        (an agent asks for what waits to be released now)
    python -m factory.release timer   [--line api]       (on a schedule: asks for a batch where one is due; timer.py)
    python -m factory.release released --line api
    python -m factory.release failed   --line api --kind release-failed
    python -m factory.release beside   --line api --run 123 --job "Promote to production"

`decide` runs in the repository's own release workflow, after staging and before production. It gathers the facts
of the moment from GitHub, hands them to the rules (release_gate.py), prints the answer with its reasons, writes
`go=true` or `go=false` for the workflow to act on, and, when the answer is hold, opens or brings up to date the one
issue that tells a person what is held, why, and the one thing to do. It releases nothing itself.

`released` runs after production has succeeded and closes the issue for a hold. It writes no record: the run
itself, once it has finished and succeeded, is the record (see WHAT IS TRUSTED). `failed` runs when production did not finish: it opens the issue
that holds every later release on the line until a person has looked.

WHAT IS TRUSTED

- **The last release is read from GitHub's own account of the release workflow's runs**, not from any record this
  program or anyone else writes. A run counts as a release when GitHub says all of: it is a run of this same
  workflow file, in this repository, on a ref named as the releasing branch is, started by a push or by hand; it
  finished and succeeded as a whole; and in it the job that this factory's reusable workflow runs only after the
  gate has said go (GO_JOB, below) succeeded beside the gate's own. Nobody can write a run as they could write a
  note, and what counts does not depend on anything in the factory file, so a merged change to the settings
  cannot change which runs count. Three things it does depend on, each met as far as it can be: a tag can be
  named like the branch (so a change to any workflow file always holds, apart from those the factory file says take no part in a
  release: the run an unattended release rests on then ran the release's workflow files as they are on the reviewed branch); a run can be deleted (so a gap in the workflow's
  run numbers makes the last release "not known"); and a workflow names its own jobs (which nothing here can
  check: see docs/RELEASE.md, "What the gate is, and is not").
- The factory file and the judge are read from the commit being released. That commit is on the releasing branch,
  so they have been through review; and a change to either always holds (release_gate.py).
- A person's start is `workflow_dispatch` on the releasing branch with the word `release` typed, by an account
  that is not a bot. A BATCH START is the same with the word `batch` typed, by any account: it asks only that what
  waits be released now (docs/BATCHING.md), and the gate takes it EXACTLY as a merge (`started_by` gives `merge`
  for it): every hold applies, a hold asks a person in the waiting issue, and it is never a person's start. A workflow's own token, or an app, starting the workflow is not a person. (An agent using a
  person's own token cannot be told from that person: that is for the repository to rule on, not this program.)
- The issues are anyone's to open. An open issue carrying a went-wrong mark for the line holds it, whoever wrote
  it; that errs on the side of holding. But the gate treats as ITS OWN only an issue the workflow's own account
  wrote, under the gate's own title, with the mark as its last line: it brings up to date, closes, or counts as
  "already open" no other.

`start` runs first in the release workflow, before staging, on a line whose factory file entry has a `batch` block
(docs/BATCHING.md). It answers only whether a release should start now (batch.py), writing `staging` and `release`
for the workflow to act on. It never decides whether a release may go without a person: what it starts goes to the
gate like any other. What it cannot work out starts the release, for the gate to judge. A run that it ended at
"wait" is never taken for a release (`was_release`): the gate's jobs did not run in it, and its own step that runs
only on "wait" (WAIT_STEP) rules the attempt out besides.

`beside` is for a repository that already has a release process of its own and wants to see what this gate would
have said before relying on it. It is given one finished run of that process and the name of the job that does
the releasing. It works out the last release before that run from the same job in earlier runs, asks the rules as
if the run's commit had just been merged, and prints the two answers side by side. It decides nothing, writes no
`go`, and opens no issue (docs/RELEASE.md, "Beside a release process you already have").

EVERY FAILURE HERE IS A HOLD. If a fact cannot be gathered it is handed over as not known, and the rules hold. If
this program fails outright, it writes `go=false` first when it can, and exits with an error either way: the
workflow must release only on `go == 'true'`.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse

from . import batch, config, judge, release_gate, risk

TYPED = "release"                # what a person types to start a release by hand
BATCH_TYPED = "batch"            # what an agent (or anyone) types to ask that what waits on a line goes now
COMPARE_FILES = 300              # GitHub's comparison lists at most this many files
MAX_ISSUES = 1000
BESIDE_RUNS = 100                # how many earlier runs `beside` looks back through for the last release
MAX_RUNS = 99                    # of the workflow's most recent successful runs, looked through for the last release
GO_JOB = "factory-release-gate-go"       # the job the reusable workflow runs only when the gate has said go
GATE_JOB = "factory-release-gate"        # the job in the reusable workflow that decides
NOTHING_STEP = "factory-nothing-to-release"     # the go job's step that runs only when nothing on the line needed releasing
START_JOB = "factory-release-start"      # the job of the reusable workflow that asks whether a release should start now
WAIT_STEP = "factory-release-waits"      # its step that runs only when the answer is to wait
OFF = ("off", "false", "0", "no", "disabled", "stop")
ON = ("", "on", "true", "1", "yes", "enabled")
RUN_ID = re.compile(r"[0-9]{1,20}")
STAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")
WATCH_GRACE = 120                # seconds after a release run finishes in which its watch's run may not be listed yet
WATCH_POLL = 30                  # seconds between asking whether the watch has finished
WATCH_WAIT = 75                  # minutes the gate waits for the previous release's watch, unless told otherwise
LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")          # a login that can be assigned an issue
PERSON = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,38}")                           # an account's login that is not a bot's (those end in [bot])
HOLD_LABEL = "release-held"
WRONG_LABEL = "release-went-wrong"
OWN_ACCOUNT = "github-actions[bot]"      # who the workflow's token writes as; only its issues are the gate's own


def hold_mark(line_id: str) -> str:
    return f"<!-- factory-release-hold line={line_id} -->"


def wrong_mark(line_id: str, kind: str) -> str:
    return f"<!-- factory-release-went-wrong line={line_id} kind={kind} -->"


WRONG = re.compile(r"<!-- factory-release-went-wrong line=([A-Za-z0-9_-]{1,40}) kind=([a-z0-9-]{1,40}) -->")


# --- the facts ---

def started_by(event: str, typed: str, ref: str, branch: str, actor: str = "") -> str:
    """`person`, `merge`, or the event's own name (which the rules do not know, and hold). A batch start is `merge`:
    to the gate it is a merge in every way, so nothing that lets a person's start past a hold can apply to it."""
    kind = start_kind(event, typed, ref, branch, actor)
    return release_gate.MERGE if kind == batch.ASKED else kind


def start_kind(event: str, typed: str, ref: str, branch: str, actor: str = "") -> str:
    """As `started_by`, but a batch start is told apart from a merge (`batch.ASKED`). Only the first step of a
    release (`start`) uses it: it is the one place where a batch start differs from a merge (it is due because asked)."""
    on_branch = ref == f"refs/heads/{branch}"
    if event == "workflow_dispatch" and typed == BATCH_TYPED and on_branch:
        return batch.ASKED
    human = bool(PERSON.fullmatch(actor or ""))      # a bot's login ends in [bot]; an empty or odd one is nobody's
    if event == "workflow_dispatch" and typed == TYPED and on_branch and human:
        return release_gate.PERSON
    if event == "workflow_dispatch" and typed == TYPED and on_branch:
        return f"a start by hand, but not by a person ({actor[:40] or 'no account named'})"
    if event == "push" and on_branch:
        return release_gate.MERGE
    return f"{event or 'nothing'} (not a merge to {branch}, nor a person's typed start on it)"


def switched_off(value: str | None) -> bool | None:
    """Whether the repository's switch says off. None when it says something this does not know (which holds)."""
    said = (value or "").strip().lower()
    return True if said in OFF else False if said in ON else None


def workflow_path(workflow_ref: str, repo: str) -> str | None:
    """`.github/workflows/deploy.yml` from GitHub's `owner/repo/.github/workflows/deploy.yml@refs/heads/main`."""
    found = re.fullmatch(re.escape(repo) + r"/(\.github/workflows/[A-Za-z0-9._-]{1,100}\.ya?ml)@.+", workflow_ref or "")
    return found.group(1) if found else None


def go_job(line_id: str) -> str:
    """The name of the job that the reusable workflow runs only when the gate has said go, for this line."""
    return f"{GO_JOB} ({line_id})"


def went(jobs: list, line_id: str) -> bool:
    """Do these jobs (of one attempt of a run) show the gate saying go for this line? The go job must be there
    exactly once and successful, beside the gate job of the same caller, also successful; and no gate job may be
    without its go job. A job inside a called workflow is named `<the caller's job> / <its own name>`.

    This is a reading of names, and a workflow file can give its jobs any names, from its own text or from data it
    reads. It is not proof against whoever writes the workflow; see docs/RELEASE.md on what the gate is and is not."""
    names = [(j.get("name"), j.get("conclusion")) for j in jobs if isinstance(j, dict) and isinstance(j.get("name"), str)]
    wanted, gate = " / " + go_job(line_id), " / " + GATE_JOB
    named = [(n, c) for n, c in names if n.endswith(wanted)]
    if len(named) != 1 or named[0][1] != "success":
        return False
    caller = named[0][0][:-len(wanted)]
    gates = [(n, c) for n, c in names if n.endswith(gate)]
    return (caller + gate, "success") in gates and all(any(m.startswith(n[:-len(gate)] + " / " + GO_JOB + " (") and c2 == "success" for m, c2 in names)
                                                         for n, c in gates)


def start_job(line_id: str) -> str:
    """The name of the reusable workflow's job that answers whether a release should start now, for this line."""
    return f"{START_JOB} ({line_id})"


def waited(jobs, line_id: str) -> bool:
    """Did these jobs (of one attempt of a run) end at "wait" for this line? The start job's WAIT_STEP ran and
    succeeded. Such an attempt is never a release: whatever else is in it, the start said not to release."""
    return any(isinstance(j, dict) and str(j.get("name") or "").endswith(" / " + start_job(line_id))
               and any(isinstance(s, dict) and s.get("name") == WAIT_STEP and s.get("conclusion") == "success" for s in j.get("steps") or [])
               for j in (jobs if isinstance(jobs, list) else []))


def nothing(jobs, line_id: str) -> bool:
    """Did the gate say, in these jobs, that nothing on the line needed releasing? (The go job runs then too.)"""
    return any(isinstance(j, dict) and str(j.get("name") or "").endswith(" / " + go_job(line_id)) and j.get("conclusion") == "success"
               and any(isinstance(s, dict) and s.get("name") == NOTHING_STEP and s.get("conclusion") == "success" for s in j.get("steps") or [])
               for j in (jobs if isinstance(jobs, list) else []))


JOBS_PAGE = 100                     # the jobs read of a run: one page, GitHub's largest
TELL_JOB = "factory-events-start"   # the job of .github/workflows/events-start.yml, which only starts the events workflow


def telling(job) -> bool:
    """Is this the job that only starts the events workflow (`<the caller's job> / factory-events-start`)? It runs
    after a release has ended, decides nothing and releases nothing, so how it ended says nothing about the release."""
    return isinstance(job, dict) and str(job.get("name") or "").endswith(" / " + TELL_JOB)


def may_have_told(run) -> bool:
    """Could this finished run have ended otherwise than in success only because of the job that starts the events
    workflow? That job runs only in runs the workflow's own token started (the timer's release, the release's own
    watch), so other runs are judged by GitHub's conclusion alone, and their jobs need not be read."""
    return isinstance(run, dict) and run.get("event") == "workflow_dispatch" and run.get("conclusion") in ("failure", "cancelled", "timed_out") \
        and (run.get("triggering_actor") or {}).get("login") == OWN_ACCOUNT


def newest_attempt(run, jobs) -> list:
    """The jobs of the run's newest attempt, from those of every attempt (all of them, when that cannot be told)."""
    jobs = [j for j in jobs if isinstance(j, dict)] if isinstance(jobs, list) else []
    attempt = run.get("run_attempt") if isinstance(run, dict) else None
    return [j for j in jobs if j.get("run_attempt") == attempt] if type(attempt) is int and any(j.get("run_attempt") == attempt for j in jobs) else jobs


def concluded(run, jobs):
    """How the run ended, passing over the job that only starts the events workflow (`telling`): GitHub's
    conclusion, except when that job ended otherwise than in success and every other job of the newest attempt
    succeeded or was skipped (then "success"), or one of them failed (then "failure"). A time limit, a cancel or a
    lost machine in that job then changes nothing the gate, the record or the watch read.

    `jobs` must be GitHub's list exactly as read, one page of JOBS_PAGE. GitHub's own conclusion is overridden only
    when every job of the run is provably in it: a full page may have left jobs out (a failed production among
    them), and then GitHub's word stands, which errs towards not counting a release."""
    said = run.get("conclusion") if isinstance(run, dict) else None
    if not isinstance(jobs, list) or len(jobs) >= JOBS_PAGE:
        return said
    newest = newest_attempt(run, jobs)
    if not any(telling(j) and j.get("conclusion") not in ("success", "skipped") for j in newest):
        return said
    rest = [j.get("conclusion") for j in newest if not telling(j)]
    if not rest:
        return said
    if all(c in ("success", "skipped") for c in rest):
        return "success"
    return "failure" if "failure" in rest else said


def was_release(run, jobs, repo: str, branch: str, path: str, line_id: str) -> bool:
    """Is this run, by GitHub's own account of it, a release on this line? (See WHAT IS TRUSTED.) A run in which the
    gate held does not pass: the go job was skipped. Nor does one whose production failed: the run did not succeed.
    `jobs` are those of every attempt of the run: a later attempt in which the gate held (a re-run by a machine, say)
    does not undo a release that an earlier attempt made and finished."""
    if not isinstance(run, dict) or not isinstance(jobs, list):
        return False
    if ((run.get("repository") or {}).get("full_name") != repo or run.get("path") != path or run.get("head_branch") != branch
            or run.get("event") not in ("push", "workflow_dispatch") or run.get("status") != "completed" or concluded(run, jobs) != "success"
            or not isinstance(run.get("head_sha"), str) or not release_gate.SHA.fullmatch(run["head_sha"])):
        return False
    attempts: dict = {}
    for j in jobs:
        if isinstance(j, dict) and not telling(j):      # the job that only starts the events workflow: see `concluded`
            attempts.setdefault(j.get("run_attempt"), []).append(j)
    # The attempt in which the gate said go must itself have finished cleanly: every job of it succeeded or was
    # skipped. Otherwise a release whose production failed, run again with the gate now holding (the went-wrong
    # issue is open by then), would show a successful run and an earlier go, and be taken for a release.
    #
    # The newest attempt is the one the run's own success speaks for: a job that failed in it without failing the run
    # was allowed to (`continue-on-error`: a closing step such as tidying an issue), and does not unmake the release.
    # An earlier attempt has nothing to speak for it, and must be clean.
    #
    # Only `failure` is allowed so. A job that hit its time limit, or was cancelled, or whose machine never started
    # (`timed_out`, `cancelled`, `startup_failure` and the rest) still unmakes the release, a closing job's too.
    # GitHub's account of a job gives its name and how it ended, and nothing that says which job releases or whether
    # it was marked as allowed to fail; so a closing job that timed out cannot be told from a production job that
    # was cancelled half way (by a person, or by a newer run in its `concurrency` group). To count the first would
    # be to count the second, and what that release carried would never be judged again. Not counting it costs a
    # longer stretch for the next gate to judge, which errs towards holding.
    newest = run.get("run_attempt") if type(run.get("run_attempt")) is int else None
    clean = lambda of_one: all(j.get("conclusion") in ("success", "skipped") for j in of_one)      # noqa: E731
    allowed = lambda n, of_one: n is not None and n == newest and all(j.get("conclusion") in ("success", "skipped", "failure") for j in of_one)      # noqa: E731
    # An attempt that a batched line's start ended at "wait" is not a release, even if a go job shows in it (a
    # workflow that runs the gate whatever the start said): counting it would err towards releasing; not counting it
    # costs a longer stretch for the next gate to judge.
    return any(went(of_one, line_id) and not waited(of_one, line_id) and (clean(of_one) or allowed(n, of_one)) for n, of_one in attempts.items())


def last_release(gh, line_id: str, branch: str, path: str | None, this_run: str) -> str | None:
    """See `last_release_and_since`: the commit alone."""
    found = last_release_and_since(gh, line_id, branch, path, this_run)
    return found[0] if found else None


def last_release_and_since(gh, line_id: str, branch: str, path: str | None, this_run: str | None) -> tuple[str, int] | None:
    """The commit of the most recently started other run of this workflow that was a release on this line, or None
    when there is none among the workflow's MAX_RUNS most recent runs (of any kind, on any branch) (a person then releases once by hand, which makes
    one). A failure to read raises, and so does a run missing from GitHub's list: the caller holds.

    A RUN CAN BE DELETED by anyone who can write to the repository. Deleting the last release's run would make the
    one before it look like the last, and changes released in between, then undone, would look like no change. Runs
    of a workflow are numbered without gaps, so a missing number between this run and the release it rests on means
    a run has been deleted, and the last release is then not known.

    With the commit, how many runs in GitHub's list are numbered after that release's run (this one among them): how
    close it is to falling out of the MAX_RUNS looked through (batch.WINDOW).

    `this_run` None is a question asked from outside any run (`waiting`, `batch`): no run of its own need be in the
    list, and every run in view is looked at. Inside a run it is that run's id, and an empty or odd one gives None."""
    if not path or (this_run is not None and not RUN_ID.fullmatch(this_run)):
        return None                  # which workflow this is, or which run, is not known: nothing can be compared
    name = path.rsplit("/", 1)[1]
    listed = gh.get(f"actions/workflows/{name}/runs?per_page={MAX_RUNS + 1}")
    runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
    if not isinstance(runs, list) or not all(isinstance(r, dict) and type(r.get("id")) is int and type(r.get("run_number")) is int for r in runs):
        raise ValueError("GitHub's list of runs could not be read")
    mine = [r for r in runs if str(r["id"]) == this_run]
    if this_run is not None and len(mine) != 1:
        raise ValueError("this run is not in GitHub's list of the workflow's runs")
    if not runs:
        return None
    # Every other run in view, LATER ones too: when two merges come close together the earlier run's gate may be the
    # second to decide, and must see that the later one has released (the rules then hold: that release is not in
    # this commit's history). Without that an older commit would be released over a newer one.
    others = sorted((r for r in runs if str(r["id"]) != this_run), key=lambda r: r["run_number"], reverse=True)
    releases, expected = [], max(r["run_number"] for r in runs)
    for run in sorted(runs, key=lambda r: r["run_number"], reverse=True):
        if run["run_number"] != expected:
            if releases:
                break                # the newest release is in view; an older gap is retention or tidying
            raise ValueError(f"run {expected} of the release workflow is missing from GitHub's list (deleted?), so the last release cannot be told")
        expected -= 1
        if run not in others:
            continue
        if (run.get("conclusion") == "success" or may_have_told(run)) and run.get("head_branch") == branch:
            jobs = (gh.get(f"actions/runs/{run['id']}/jobs?per_page=100&filter=all") or {}).get("jobs")
            if was_release(run, jobs, gh.repo, branch, path, line_id):
                releases.append(run)
    if not releases:
        return None
    # The most recently STARTED: re-running an old release really does release that old commit again.
    newest = max(releases, key=lambda r: (str(r.get("run_started_at") or r.get("created_at") or ""), r["run_number"]))
    return newest["head_sha"], len([r for r in runs if r["run_number"] > newest["run_number"]])


def changes(gh, last: str, head: str) -> tuple[bool | None, list | None, bool]:
    """(is `last` in the history of `head`, the files changed between them, whether that list is cut short)."""
    return read_comparison(gh.get(f"compare/{last}...{head}"))


def read_comparison(found) -> tuple[bool | None, list | None, bool]:
    """`changes`, from GitHub's comparison already fetched."""
    found = found if isinstance(found, dict) else {}
    status, files = found.get("status"), found.get("files")
    ancestor = True if status in ("ahead", "identical") else False if status in ("behind", "diverged") else None
    if not isinstance(files, list):
        return ancestor, None, True
    return ancestor, files, len(files) >= COMPARE_FILES


LESSONS_COMMITS = 100            # commits that changed the lessons file read for one release


def lessons_accepted(gh, cfg: dict, last: str, head: str, branch: str) -> bool:
    """With `lessons.merge_when_clean` on: did every change to the lessons file since the last release come from a
    pull request merged into `branch` that the review gate let through as the exact case (lesson_check.py)? Each
    commit since `last` that touched the file must belong to such a pull request, merged into this branch, built by
    the builder, whose head commit's newest status from the gate (written by the workflow's own account, known by
    id and type) starts with review_gate.LESSONS_ACCEPTED. Anything that cannot be told is False, and the release
    holds as it always has."""
    from . import hoppers                # (here: hoppers reads this module)
    path = config.lessons_file(cfg)
    found = gh.get(f"compare/{last}...{head}")
    in_range = {str(c.get("sha") or "").lower() for c in (found or {}).get("commits") or [] if isinstance(c, dict)}
    if not in_range or (found or {}).get("total_commits") != len(in_range):
        return False                     # the list of commits is cut short: cannot tell
    listed = gh.get(f"commits?sha={head}&path={urllib.parse.quote(path)}&per_page={LESSONS_COMMITS}") or []
    if not isinstance(listed, list) or len(listed) >= LESSONS_COMMITS:
        return False                     # a full page may hide a commit in range that was not accepted: cannot tell
    touching = [str(c.get("sha") or "").lower() for c in listed if isinstance(c, dict)]
    touching = [sha for sha in touching if sha in in_range]
    if not touching:
        return False
    for sha in touching:
        pulls = [p for p in gh.get(f"commits/{sha}/pulls") or [] if isinstance(p, dict)]
        if not any(p.get("merged_at") and (p.get("base") or {}).get("ref") == branch and hoppers.built_for(p, gh.repo) is not None
                   and gate_accepted(gh, (p.get("head") or {}).get("sha") or "") for p in pulls):
            return False
    return True


def gate_accepted(gh, sha: str) -> bool:
    """Is the review gate's newest status on commit `sha` the exact case's, written by the workflow's own account?"""
    from . import hoppers, review_gate   # (here: both read this module)
    if not release_gate.SHA.fullmatch(sha or ""):
        return False
    newest = next((s for s in gh.pages(f"commits/{sha}/statuses", 300) if isinstance(s, dict) and s.get("context") == review_gate.CONTEXT), None)
    creator = (newest or {}).get("creator") or {}
    return bool(newest) and newest.get("state") == "success" and str(newest.get("description") or "").startswith(review_gate.LESSONS_ACCEPTED + ":") \
        and creator.get("login") == OWN_ACCOUNT and creator.get("type") == "Bot" and creator.get("id") == hoppers.OWN_ACCOUNT_ID


def open_actions(gh, line_id: str) -> list[str] | None:
    """The kinds of went-wrong issue now open for this line. None when there are too many open issues to be sure."""
    issues = gh.pages("issues?state=open", MAX_ISSUES)
    if len(issues) >= MAX_ISSUES:
        return None
    kinds = []
    for issue in issues:
        if isinstance(issue, dict) and "pull_request" not in issue:
            kinds += [kind for line, kind in WRONG.findall(issue.get("body") or "") if line == line_id]
    return list(dict.fromkeys(kinds))


def level(gh, cfg: dict, last: str, head: str, files: list, branch: str):
    """The repository's judge's answer for everything since the last release, when the factory file names a judge."""
    if not (cfg.get("review") or {}).get("judge"):
        return None
    # `default_branch` is where judge.classify fetches the judge's files from. Here that must be the commit being
    # released: the branch's tip may already carry a later, different judge.
    span = {"number": 0, "head": {"sha": head}, "base": {"sha": last, "ref": branch, "repo": {"default_branch": head}}}
    return judge.classify(gh, span, files, cfg)


def gather(gh, cfg: dict, line: dict, env: dict, beside: dict | None = None) -> tuple[dict, object]:
    """The facts for `release_gate.decide`, and the judge's level (or None). What cannot be found out is left as
    not known; it is never guessed.

    `beside` (the `beside` command only) gives the commit, the workflow file and how to find the last release, in
    place of this run's own; the start is then taken as a merge."""
    branch = (cfg.get("raw") or {}).get("branch") if isinstance((cfg.get("raw") or {}).get("branch"), str) else "main"
    head = beside["head"] if beside else env.get("GITHUB_SHA") or ""
    path = beside["path"] if beside else workflow_path(env.get("GITHUB_WORKFLOW_REF") or "", gh.repo)
    event = release_gate.MERGE if beside else started_by(env.get("EVENT") or "", env.get("TYPED") or "", env.get("GITHUB_REF") or "", branch,
                                                         env.get("GITHUB_TRIGGERING_ACTOR") or env.get("GITHUB_ACTOR") or "")
    facts = {"event": event,
             "switched_off": switched_off(env.get("FACTORY_UNATTENDED_RELEASES")), "last": None, "last_is_ancestor": None,
             "files": None, "truncated": True, "open_actions": None, "workflow": path}
    notes, tier = [], None
    if facts["event"] == release_gate.PERSON:
        return {**facts, "notes": notes}, None           # not judged: nothing more is needed
    if facts["event"] != release_gate.MERGE:
        notes.append(f"started by: {facts['event']}")
    if not path:
        notes.append("which workflow this is could not be told from GITHUB_WORKFLOW_REF, so the last release is not known")
    find_last = beside["last"] if beside else lambda: last_release(gh, line["id"], branch, path, env.get("GITHUB_RUN_ID") or "")
    for name, find in (("open_actions", lambda: open_actions(gh, line["id"])),
                       ("last", find_last)):
        try:
            facts[name] = find()
        except Exception as e:  # noqa: BLE001  not being able to find out is "not known"
            said = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else one(e) if isinstance(e, ValueError) else type(e).__name__
            notes.append(f"{'the last release' if name == 'last' else 'the open issues'} could not be worked out: {said}")
    if facts["last"] and release_gate.SHA.fullmatch(head):
        try:
            facts["last_is_ancestor"], facts["files"], facts["truncated"] = changes(gh, facts["last"], head)
            if facts["files"] is not None and not facts["truncated"]:
                tier = level(gh, cfg, facts["last"], head, facts["files"], branch)
                lessons = config.lessons_file(cfg)
                if config.lessons_merge_when_clean(cfg) and any(lessons in release_gate.names(f) for f in facts["files"]):
                    facts["lessons_accepted"] = lessons_accepted(gh, cfg, facts["last"], head, branch)
        except Exception as e:  # noqa: BLE001
            notes.append(f"the changes since the last release could not be read ({getattr(e, 'code', type(e).__name__)})")
            facts["files"], facts["truncated"], tier = None, True, None
    return {**facts, "notes": notes}, tier


# --- should a release start now? (a line that batches: docs/BATCHING.md) ---

MAX_COMMITS = 250                # GitHub's comparison lists at most this many commits

DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-][0-9]{2}:[0-9]{2})")


def when_made(commit) -> datetime.datetime:
    """When a commit on the branch was made, as its committer gives it. For a pull request merged on GitHub, that is
    GitHub, at the moment of the merge. Raises if it cannot be read."""
    said = ((commit.get("commit") or {}).get("committer") or {}).get("date") if isinstance(commit, dict) else None
    if not isinstance(said, str) or not DATE.fullmatch(said):
        raise ValueError("when a change was merged could not be read")
    return datetime.datetime.fromisoformat(said.replace("Z", "+00:00"))


def merged_since(gh, line: dict, last: str, head: str, compared: dict, enough: int) -> tuple[int, datetime.datetime | None]:
    """(how many changes merged since `last` feed this line, when the oldest of them was merged). See
    `merged_changes`; counting stops at `enough`, when the batch is due anyway."""
    found = merged_changes(gh, line, last, head, compared, enough)
    return len(found), found[0]["at"] if found else None


def merged_changes(gh, line: dict, last: str, head: str, compared: dict, enough: int | None = None) -> list[dict]:
    """The changes merged since `last` that feed this line, the oldest first: [{"sha", "at", "files", "commit"}],
    `commit` being GitHub's account of it as the comparison gave it. A change is one
    commit on the branch's own line of history (each one's first parent, from `head` back to `last`): a pull request
    merged by any of GitHub's three ways, or a push. Whether it feeds the line is read from GitHub's comparison of it
    with its first parent, so each change costs one request; with `enough`, the reading stops once that many are
    found. Raises when the history cannot be followed in full, or a change's files cannot be read in full."""
    commits = compared.get("commits")
    if not isinstance(commits, list) or compared.get("total_commits") != len(commits) or len(commits) >= MAX_COMMITS:
        raise ValueError("the commits since the last release could not be listed in full")
    by_sha = {c.get("sha"): c for c in commits if isinstance(c, dict) and isinstance(c.get("sha"), str)}
    chain, at = [], head
    while at != last:
        commit = by_sha.get(at)
        parents = commit.get("parents") if commit else None
        if not commit or not isinstance(parents, list) or not parents or not isinstance(parents[0], dict) or len(chain) > len(commits):
            raise ValueError("the branch's history could not be followed back to the last release")
        chain.append((commit, parents[0].get("sha")))
        at = parents[0].get("sha")
    found = []
    for commit, parent in reversed(chain):          # the oldest first
        if not isinstance(parent, str) or not release_gate.SHA.fullmatch(parent):
            raise ValueError("the branch's history could not be followed back to the last release")
        ancestor, files, cut = changes(gh, parent, commit["sha"])
        if ancestor is not True or files is None or cut or not all(release_gate.names(f) for f in files):
            raise ValueError(f"what the change {commit['sha'][:7]} changed could not be worked out in full")
        if any(risk.first_match(n, line["feeds"]) for f in files for n in release_gate.names(f)):
            found.append({"sha": commit["sha"], "at": when_made(commit), "files": files, "commit": commit})
            if enough is not None and len(found) >= enough:
                break
    return found


UNFINISHED = ("queued", "in_progress", "waiting", "requested", "pending")


def release_under_way(gh, line_id: str, branch: str, path: str, this_run: str | None) -> int | None:
    """See `run_under_way`: its number alone."""
    found = run_under_way(gh, line_id, branch, path, this_run)
    return found["run_number"] if found else None


def run_under_way(gh, line_id: str, branch: str, path: str, this_run: str | None) -> dict | None:
    """GitHub's account of a run of this release workflow, on the releasing branch, started by a merge or by hand, that has
    not finished and is going on to release this line; None when there is none. Inside a run (`this_run`), only runs
    numbered before it are looked at, so that two runs can never each wait for the other: the earlier goes on. Such a
    run is going on to release when its first step answered "release" (its start job succeeded and the wait step did
    not run); one whose answer is not yet known is not counted, so that what cannot be told goes on to the gate.
    From outside any run (`this_run` None) every unfinished run that has not waited counts. Raises if the runs or
    their jobs cannot be read."""
    name = path.rsplit("/", 1)[1]
    listed = gh.get(f"actions/workflows/{name}/runs?per_page=30")
    runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
    if not isinstance(runs, list) or not all(isinstance(r, dict) and type(r.get("id")) is int and type(r.get("run_number")) is int for r in runs):
        raise ValueError("GitHub's list of runs could not be read")
    if this_run is not None:
        mine = [r for r in runs if str(r["id"]) == this_run]
        if len(mine) != 1:
            raise ValueError("this run is not in GitHub's list of the workflow's runs")
        runs = [r for r in runs if r["run_number"] < mine[0]["run_number"]]
    for run in sorted(runs, key=lambda r: r["run_number"]):
        if run.get("status") not in UNFINISHED or run.get("head_branch") != branch or run.get("event") not in ("push", "workflow_dispatch"):
            continue
        jobs = (gh.get(f"actions/runs/{run['id']}/jobs?per_page=100") or {}).get("jobs")
        if not isinstance(jobs, list):
            raise ValueError("a run's jobs could not be read")
        if waited(jobs, line_id):
            continue
        answered = any(isinstance(j, dict) and str(j.get("name") or "").endswith(" / " + start_job(line_id)) and j.get("conclusion") == "success" for j in jobs)
        if answered or this_run is None:
            return run
    return None


def tried_at_head(gh, line_id: str, branch: str, path: str, head: str) -> dict | None:
    """Was the work at `head` already tried, and not released? The newest finished run of this release workflow at
    `head`, on the releasing branch, started by a merge or by hand, whose newest attempt did not end at "wait" (its
    first step answered release, or it has no first step), when that run was not a release (`was_release`):
    {"run": its number, "held": True when the gate ran in it and held, "conclusion": GitHub's}. None when there is no
    such run, or the newest is a release. Runs that waited are passed over. A run cancelled, or failed before the gate
    (staging, say), counts as tried. Raises when the runs or their jobs cannot be read.

    The timer (timer.py) and `batch` send nothing more for work already tried: a held or failed release is not a
    release point, so without this the same batch would stay due and be sent again and again."""
    name = path.rsplit("/", 1)[1]
    listed = gh.get(f"actions/workflows/{name}/runs?per_page=30")
    runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
    if not isinstance(runs, list) or not all(isinstance(r, dict) and type(r.get("id")) is int and type(r.get("run_number")) is int for r in runs):
        raise ValueError("GitHub's list of runs could not be read")
    for run in sorted(runs, key=lambda r: r["run_number"], reverse=True):
        if run.get("status") != "completed" or run.get("head_sha") != head or run.get("head_branch") != branch \
                or run.get("event") not in ("push", "workflow_dispatch"):
            continue
        jobs = (gh.get(f"actions/runs/{run['id']}/jobs?per_page=100&filter=all") or {}).get("jobs")
        if not isinstance(jobs, list) or not all(isinstance(j, dict) for j in jobs):
            raise ValueError("a run's jobs could not be read")
        newest = newest_attempt(run, jobs)
        if waited(newest, line_id):
            continue
        if was_release(run, jobs, gh.repo, branch, path, line_id):
            return None
        names = {j.get("name"): j.get("conclusion") for j in newest}
        held = any(str(n).endswith(" / " + GATE_JOB) and c == "success" for n, c in names.items()) \
            and not any(str(n).endswith(" / " + go_job(line_id)) and c == "success" for n, c in names.items())
        return {"run": run["run_number"], "held": held, "conclusion": concluded(run, jobs)}
    return None


def start_facts(gh, cfg: dict, line: dict, env: dict) -> dict:
    """The facts for `batch.answer`. Whatever cannot be worked out is said in `trouble`, and never guessed."""
    branch = (cfg.get("raw") or {}).get("branch") if isinstance((cfg.get("raw") or {}).get("branch"), str) else "main"
    head = env.get("GITHUB_SHA") or ""
    event = start_kind(env.get("EVENT") or "", env.get("TYPED") or "", env.get("GITHUB_REF") or "", branch,
                       env.get("GITHUB_TRIGGERING_ACTOR") or env.get("GITHUB_ACTOR") or "")
    facts = {"event": event, "trouble": None, "waiting": None, "oldest": None, "level": None, "runs_since": None, "under_way": None}
    if event not in (release_gate.MERGE, batch.ASKED) or line.get("batch") is None:
        return facts                 # nothing more is needed for the answer
    try:
        path = workflow_path(env.get("GITHUB_WORKFLOW_REF") or "", gh.repo)
        if not path:
            raise ValueError("which workflow this is could not be told from GITHUB_WORKFLOW_REF, so the last release is not known")
        if not release_gate.SHA.fullmatch(head):
            raise ValueError("the commit being released is not known")
        found = last_release_and_since(gh, line["id"], branch, path, env.get("GITHUB_RUN_ID") or "")
        if not found:
            raise ValueError("there is no record of the last release on this line")
        last, facts["runs_since"] = found
        compared = gh.get(f"compare/{last}...{head}")
        ancestor, files, cut = read_comparison(compared)
        if ancestor is not True:
            raise ValueError("the last release is not in the history being released")
        if files is None or cut or not all(release_gate.names(f) for f in files):
            raise ValueError("what changed since the last release could not be worked out in full")
        every = list(dict.fromkeys(n for f in files for n in release_gate.names(f)))
        fed = [n for n in every if risk.first_match(n, line["feeds"])]
        tier = level(gh, cfg, last, head, files, branch) if (cfg.get("review") or {}).get("judge") else risk.classify(files, cfg)
        facts["level"] = batch.placed_level(tier, every, fed)
        if facts["level"] is None:
            raise ValueError("the level of risk of what waits could not be worked out")
        facts["waiting"], facts["oldest"] = merged_since(gh, line, last, head, compared, line["batch"]["at_most"]) if fed else (0, None)
    except Exception as e:  # noqa: BLE001  not being able to find out is said, and starts the release
        said = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else one(e) if isinstance(e, ValueError) else type(e).__name__
        facts["trouble"] = f"what waits on this line could not be worked out: {said}"
        return facts
    try:
        facts["under_way"] = release_under_way(gh, line["id"], branch, path, env.get("GITHUB_RUN_ID") or "")
    except Exception:  # noqa: BLE001  not known: not counted, so the release goes on to the gate, which judges it
        facts["under_way"] = None
    return facts


# --- a watch that runs in a workflow of its own ---

def watch_going(gh, line: dict, this_run: str, now: datetime.datetime) -> bool:
    """Is a watch after a release of this line queued or running, or about to start? Asked of GitHub: any run of
    the watch's workflow that has not finished; a run of the release workflow that finished so recently that the
    watch it starts may not be listed yet; or another run of the release workflow, not yet finished, in which the
    gate has already said go for this line (that release is going out now, and its watch comes after it). A run
    whose gate has not answered is not waited for, so two runs cannot wait for each other. A failure to read
    raises, and the caller holds."""
    edge = (now - datetime.timedelta(seconds=WATCH_GRACE)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for name, unfinished in ((line["watch"], True), (line["workflow"], False)):
        listed = gh.get(f"actions/workflows/{name}/runs?per_page=30")
        runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
        if not isinstance(runs, list) or not all(isinstance(r, dict) for r in runs):
            raise ValueError("GitHub's list of runs could not be read")
        if unfinished and any(r.get("status") != "completed" for r in runs):
            return True
        done = [r for r in runs if not unfinished and str(r.get("id")) != this_run and r.get("status") == "completed"]
        if not all(isinstance(r.get("updated_at"), str) and STAMP.match(r["updated_at"]) for r in done):
            raise ValueError("when a run finished could not be read")
        if any(r["updated_at"][:19] + "Z" > edge for r in done):
            return True
        for r in [] if unfinished else [r for r in runs if str(r.get("id")) != this_run and r.get("status") != "completed"]:
            jobs = (gh.get(f"actions/runs/{r.get('id')}/jobs?per_page=100") or {}).get("jobs")
            if not isinstance(jobs, list):
                raise ValueError("a run's jobs could not be read")
            if went(jobs, line["id"]) and not nothing(jobs, line["id"]):
                return True
    return False


def wait_for_watch(gh, line: dict, this_run: str, minutes: float, now=lambda: datetime.datetime.now(datetime.timezone.utc), sleep=time.sleep) -> str | None:
    """Waits until no watch after an earlier release of this line is going. Returns None when none is, or why this
    release must hold. Two releases inside one watch could leave live the very code the first watch meant to take
    away, and neither watch could tell whose failures it was counting."""
    end, told = now() + datetime.timedelta(minutes=minutes), False
    while True:
        try:
            if not watch_going(gh, line, this_run, now()):
                return None
        except Exception as e:  # noqa: BLE001  not being able to find out is a hold
            return f"whether the watch after the previous release has finished could not be found out ({getattr(e, 'code', type(e).__name__)})"
        if now() >= end:
            return f"the watch after the previous release had not finished after {minutes:g} minutes"
        if not told:
            print("Waiting for the watch after the previous release to finish.", flush=True)
            told = True
        sleep(WATCH_POLL)


def wait_minutes(env: dict) -> float:
    try:
        said = float(env.get("WATCH_WAIT_MINUTES") or WATCH_WAIT)
    except ValueError:
        return WATCH_WAIT
    return said if 1 <= said <= 180 else WATCH_WAIT


# --- telling a person ---

def people(cfg: dict) -> list[str]:
    named = ((cfg.get("raw") or {}).get("people") or {}).get("action_needed") if isinstance((cfg.get("raw") or {}).get("people"), dict) else None
    return [p for p in named if isinstance(p, str) and LOGIN.fullmatch(p)][:10] if isinstance(named, list) else []


def one(text) -> str:
    """Somebody's words (a reason, a file's name) as one line that cannot carry one of the gate's marks: a mark is an
    HTML comment, so the opening of one is broken wherever it appears."""
    return judge.one_line(text, 300).replace("<!--", "<! --").replace("@", "@\u200b").replace("#", "#\u200b")     # no marks, mentions or issue links


def hold_text(line: dict, head: str, answer: dict, workflow: str, branch: str) -> str:
    """The issue's body: what is stopped, what happens if nothing is done, the one thing to do, then why."""
    lines = [f"**What is stopped:** the release of line `{line['id']}`. Commit `{head[:7]}` passed everything before the gate and was not released.",
             "**If you do nothing:** it stays unreleased, and so does everything merged after it.",
             f"**What to do:** read the reasons below. If it should go out, start the release by hand: run the workflow `{workflow}` on `{branch}` and type `{TYPED}`. "
             "That releases whatever is at the head of the branch at that moment, and it does not close an issue about an earlier release that went wrong.",
             "", "### Why it was held", ""]
    for r in answer["reasons"]:
        lines.append(f"- {one(r['text'])}" + (f" ({r['files_in_all']} file{'s' if r['files_in_all'] != 1 else ''})" if r.get("files_in_all") else ""))
        lines += [f"  - `{one(f).replace('`', chr(39))}`" for f in r.get("files") or []]
    return "\n".join(lines) + f"\n\n{hold_mark(line['id'])}\n"


def hold_title(line_id: str) -> str:
    return f"[ACTION NEEDED] Release of {line_id} is waiting for a person"


def wrong_title(line_id: str) -> str:
    return f"[ACTION NEEDED] Release of {line_id} did not finish"


def find_issue(gh, mark: str, title: str) -> dict | None:
    """The gate's own open issue: written by the workflow's account, under exactly the title the gate gives it, with
    the mark as its body's last line. Other workflows write as the same account, and one of them might end an issue
    with words a visitor chose; it would not also give it this title."""
    for issue in gh.pages("issues?state=open", MAX_ISSUES):
        user = issue.get("user") if isinstance(issue, dict) else None
        if isinstance(user, dict) and user.get("login") == OWN_ACCOUNT and user.get("type") == "Bot" and "pull_request" not in issue \
                and issue.get("title") == title and (issue.get("body") or "").replace("\r", "").rstrip().split("\n")[-1] == mark:
            return issue
    return None


def own_issues(gh) -> list:
    """The open issues the workflow's own account (OWN_ACCOUNT) opened, from GitHub's list filtered by who opened
    them, so that nobody else's issues can fill it. Raises when there are MAX_ISSUES or more: then which are open is
    not known. For the timer and `batch` (waiting.py), never for the gate, whose reading is `open_actions`."""
    issues = gh.pages(f"issues?state=open&creator={urllib.parse.quote(OWN_ACCOUNT, safe='')}", MAX_ISSUES)
    if not isinstance(issues, list) or len(issues) >= MAX_ISSUES:
        raise ValueError("the workflow's own account has too many open issues to be sure which are about this line")
    return issues


def own(issue, title: str, last_line) -> bool:
    """An issue the gate wrote: by the workflow's account, not a pull request, under exactly `title`, with a last line
    that `last_line` accepts. As `find_issue` reads the gate's own issues."""
    user = issue.get("user") if isinstance(issue, dict) else None
    return isinstance(user, dict) and user.get("login") == OWN_ACCOUNT and user.get("type") == "Bot" and "pull_request" not in issue \
        and issue.get("title") == title and bool(last_line((issue.get("body") or "").replace("\r", "").rstrip().split("\n")[-1]))


def own_hold(issues: list, line_id: str) -> dict | None:
    """The gate's own open waiting issue for the line, among `issues`: `find_issue`, without reading again."""
    return next((i for i in issues if own(i, hold_title(line_id), lambda last: last == hold_mark(line_id))), None)


def own_wrong_kinds(issues: list, line_id: str) -> list[str]:
    """The kinds of went-wrong issue for the line that `failed` opened: by the workflow's account, under the title it
    gives, with the mark as the last line. Nobody else's issue counts here, whatever it says."""
    kinds = []
    for issue in issues:
        if own(issue, wrong_title(line_id), lambda last: (WRONG.fullmatch(last) or [None, None])[1] == line_id):
            kinds.append(WRONG.fullmatch((issue.get("body") or "").replace("\r", "").rstrip().split("\n")[-1]).group(2))
    return list(dict.fromkeys(kinds))


def post(gh, path: str, body: dict, method: str = "POST"):
    return json.loads(gh._request(method, path, body) or b"null")


def open_issue(gh, cfg: dict, title: str, body: str, label: str) -> int:
    """Opens an issue assigned to the people the factory file names. A label or an assignee GitHub will not take
    must not cost the issue itself, so it is tried again without them."""
    who = people(cfg)
    if not who:
        print(f"WARNING: {config.FILE} names nobody under people.action_needed, so the issue is assigned to nobody.", file=sys.stderr)
    try:
        return post(gh, "issues", {"title": title, "body": body, "labels": [label], "assignees": who})["number"]
    except urllib.error.HTTPError as e:
        if e.code not in (403, 422):
            raise
    print("WARNING: GitHub would not take the label or the people to assign; the issue is opened without them, so nobody is notified by it.", file=sys.stderr)
    return post(gh, "issues", {"title": title, "body": body})["number"]


def tell(gh, cfg: dict, line: dict, head: str, answer: dict, workflow: str, branch: str) -> int:
    """Opens the hold's issue, or brings the open one up to date with a comment. Returns its number."""
    text = hold_text(line, head, answer, workflow, branch)
    found = find_issue(gh, hold_mark(line["id"]), hold_title(line["id"]))
    if found:
        post(gh, f"issues/{found['number']}", {"body": text}, "PATCH")
        post(gh, f"issues/{found['number']}/comments", {"body": f"Still waiting: `{head[:7]}` was held too. The reasons above are for everything since the last release."})
        return found["number"]
    return open_issue(gh, cfg, hold_title(line["id"]), text, HOLD_LABEL)


# --- the commands ---

def setup(env: dict, line_id: str, head: str | None = None, gh=None):
    from . import review_gate
    gh = gh or review_gate.GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    cfg = config.parse(gh.raw_file(config.FILE, head or env["GITHUB_SHA"]))
    found = [ln for ln in release_gate.lines(cfg) if ln["id"] == line_id]
    if not found:
        raise release_gate.GateError(f"{config.FILE} has no line called {line_id}")
    branch = (cfg.get("raw") or {}).get("branch") if isinstance((cfg.get("raw") or {}).get("branch"), str) else "main"
    return gh, cfg, found[0], branch


UNATTENDED_STEP = "factory-released-unattended"     # the go job's step that runs only when unattended mode let a release go
BATCH_STEP = "factory-started-as-batch"           # the go job's step that runs only when the release was asked for as a batch


def write_output(env: dict, go: bool, outcome: str, unattended: bool = False) -> None:
    """`unattended` is true only beside `go`: a release that, without unattended mode, would have waited for a person.
    The reusable workflow then runs UNATTENDED_STEP, which is how the record (events.py) knows."""
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"go={'true' if go else 'false'}\noutcome={outcome}\n" + ("unattended=true\n" if go and unattended else ""))


def summary(line_id: str, head: str, answer: dict, notes: list[str]) -> str:
    words = {release_gate.RELEASE: "RELEASE", release_gate.HOLD: "HOLD", release_gate.NOTHING: "NOTHING TO RELEASE"}[answer["outcome"]]
    out = [f"## Release gate, line {line_id}: {words}", "", f"Commit `{head[:7]}`.", ""]
    out += [f"- {one(r['text'])}" + (f": {', '.join('`' + one(f).replace('`', chr(39)) + '`' for f in r['files'][:10])}" if r.get("files") else "") for r in answer["reasons"]]
    out += [f"- note: {one(n)}" for n in notes]
    return "\n".join(out) + "\n"


def write_start(env: dict, staging: bool, release: bool, code: str) -> None:
    if env.get("GITHUB_OUTPUT"):
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
            fh.write(f"staging={'true' if staging else 'false'}\nrelease={'true' if release else 'false'}\nreason={code}\n")


def start(env: dict, line_id: str, now=lambda: datetime.datetime.now(datetime.timezone.utc)) -> int:
    """Should a release start now? Writes `staging` and `release` (batch.py). "Release now" is written before anything
    that can fail, and "wait" only at the very end: a start that fails part-way leaves the release to the gate."""
    write_start(env, True, True, batch.UNKNOWN)
    try:
        gh, cfg, line, branch = setup(env, line_id)
        facts = start_facts(gh, cfg, line, env)
        said = batch.answer(line.get("batch"), facts, now())
    except Exception as e:  # noqa: BLE001  the release starts, and the gate (which reads the same file) holds what it cannot read
        said = batch.unknown(f"the batch could not be looked at ({type(e).__name__}: {one(e)})")
    words = "START THE RELEASE" if said["release"] else "WAIT" + (" (staging now)" if said["staging"] else "")
    text = "\n".join([f"## Batch, line {line_id}: {words}", "", f"Commit `{(env.get('GITHUB_SHA') or '')[:7]}`.", ""]
                     + [f"- {one(r['text'])} ({r['code']})" for r in said["reasons"]]) + "\n"
    print(text)
    # A notice beside the run, as the watch leaves one, so that a later reader of the record can say why nothing went out.
    print(f"::notice title=factory-release-start::line={line_id} release={'true' if said['release'] else 'false'} reason={said['code']}")
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    write_start(env, said["staging"], said["release"], said["code"])
    return 0


def decide(env: dict, line_id: str) -> int:
    """Returns the exit code. `go` is written false before anything that can fail, and true only at the very end."""
    write_output(env, False, "not decided")
    gh, cfg, line, branch = setup(env, line_id)
    from . import review_gate
    warned = review_gate.warning(cfg)
    if warned:
        print(f"::warning::{warned}")
    facts, tier = gather(gh, cfg, line, env)
    notes = facts.pop("notes")
    answer = release_gate.decide(line, cfg, facts, tier)
    if answer["release"] is True and facts["event"] == release_gate.MERGE and line.get("watch"):
        # The watch runs in a workflow of its own, so the previous release may still be inside it. Wait for it; and
        # then ask everything again, because the watch may just have ended badly and opened the issue that holds.
        blocked = wait_for_watch(gh, line, env.get("GITHUB_RUN_ID") or "", wait_minutes(env))
        if blocked:
            answer = release_gate.held("watch.unfinished", blocked)
        else:
            facts, tier = gather(gh, cfg, line, env)
            notes = facts.pop("notes")
            answer = release_gate.decide(line, cfg, facts, tier)
    text = summary(line_id, env.get("GITHUB_SHA") or "", answer, notes)
    if warned:
        text = f"> **{warned}**\n\n" + text
    print(text)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(text)
    if answer["outcome"] == release_gate.HOLD and facts["event"] != release_gate.MERGE:
        print("Held, and nobody is asked: this was not a merge, so the waiting issue (if any) is left as it is.")
    elif answer["outcome"] == release_gate.HOLD:
        try:
            workflow = workflow_path(env.get("GITHUB_WORKFLOW_REF") or "", gh.repo) or "the release workflow"
            number = tell(gh, cfg, line, env.get("GITHUB_SHA") or "", answer, workflow, branch)
            print(f"A person is asked in issue #{number}.")
        except Exception as e:  # noqa: BLE001  the hold stands whether or not the issue could be written
            print(f"The hold stands, but its issue could not be written ({getattr(e, 'code', type(e).__name__)}).", file=sys.stderr)
            write_output(env, False, answer["outcome"])
            return 1
    go = answer["release"] is True and answer["outcome"] == release_gate.RELEASE
    write_output(env, go, answer["outcome"], go and answer.get("unattended") is True)
    return 0


def released(env: dict, line_id: str) -> int:
    """After production has succeeded: closes the hold's issue, if one is open. It records nothing: the run itself,
    once it has finished and succeeded, is the record."""
    gh, cfg, line, branch = setup(env, line_id)
    head = env["GITHUB_SHA"]
    run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{gh.repo}/actions/runs/{env.get('GITHUB_RUN_ID') or ''}"
    found = find_issue(gh, hold_mark(line_id), hold_title(line_id))
    if not found:
        print("No waiting issue is open for this line.")
        return 0
    post(gh, f"issues/{found['number']}/comments", {"body": f"Released: `{head[:7]}` went out on line `{line_id}` ({run_url})."})
    post(gh, f"issues/{found['number']}", {"state": "closed", "state_reason": "completed"}, "PATCH")
    print(f"Closed issue #{found['number']}.")
    return 0


WATCH_NOT_STARTED = "watch-failed"      # the kind `failed` is given when the release could not start its watch: the watch's own (watch.KIND)


def failed(env: dict, line_id: str, kind: str) -> int:
    if not release_gate.KIND.fullmatch(kind):
        raise ValueError("a kind is lower-case letters, digits and -")
    gh, cfg, line, branch = setup(env, line_id)
    head, mark = env["GITHUB_SHA"], wrong_mark(line_id, kind)
    run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{gh.repo}/actions/runs/{env.get('GITHUB_RUN_ID') or ''}"
    if not any(kind in (line["gate"] or {}).get("open_actions", []) for _ in [0]):
        print(f"WARNING: line {line_id}'s gate has no `open_action: {kind}` among its hold_when rules, so the issue this opens "
              "will tell people but will NOT hold the line.", file=sys.stderr)
    found = find_issue(gh, mark, wrong_title(line_id))
    if found:
        post(gh, f"issues/{found['number']}/comments", {"body": f"It happened again: the release of `{head[:7]}` " + ("went out unwatched: its watch could not be started" if kind == WATCH_NOT_STARTED else "did not finish either") + f" ({run_url})."})
        print(f"Issue #{found['number']} is already open for this; added a comment.")
        return 0
    todo = (f"the release of `{head[:7]}` went out, but its watch could not be started ({run_url}), so nothing is watching it and nothing will undo it. "
            "Look at the live system yourself, and at why the watch could not be started (its workflow must take `workflow_dispatch`: docs/WATCH.md), then close this issue."
            if kind == WATCH_NOT_STARTED else
            f"find out what state the release of `{head[:7]}` left things in ({run_url}), put it right, then close this issue.")
    body = "\n".join([f"**What is stopped:** every unattended release of line `{line_id}`, while this issue is open.",
                      "**If you do nothing:** nothing more is released on this line without a person starting it.",
                      f"**What to do:** {todo}", "", mark, ""])
    number = open_issue(gh, cfg, wrong_title(line_id), body, WRONG_LABEL)
    print(f"Opened issue #{number}.")
    return 0


# --- beside a release process the repository already has ---

def job_named(jobs, name: str) -> str | None:
    """The conclusion of the one job with exactly this name; None when there is none, or more than one."""
    found = [j.get("conclusion") for j in jobs if isinstance(j, dict) and j.get("name") == name] if isinstance(jobs, list) else []
    return found[0] if len(found) == 1 else None


def jobs_of(gh, run_id) -> list:
    return (gh.get(f"actions/runs/{run_id}/jobs?per_page=100") or {}).get("jobs") or []


def release_before(gh, run: dict, job: str, branch: str) -> str | None:
    """The commit of the newest earlier run of the same workflow, on the branch, in which the releasing job
    succeeded. None when there is none among the BESIDE_RUNS runs before this one. This is a simpler reading than
    `last_release`: it is for comparing, and nothing is released on the strength of it."""
    name = run["path"].rsplit("/", 1)[1]
    listed = gh.get(f"actions/workflows/{name}/runs?branch={urllib.parse.quote(branch, safe='')}&per_page=100")
    runs = listed.get("workflow_runs") if isinstance(listed, dict) else None
    if not isinstance(runs, list):
        raise ValueError("GitHub's list of runs could not be read")
    earlier = [r for r in runs if isinstance(r, dict) and type(r.get("run_number")) is int and type(r.get("id")) is int
               and r["run_number"] < run["run_number"] and r.get("head_branch") == branch and r.get("status") == "completed"
               and r.get("event") in ("push", "workflow_dispatch") and isinstance(r.get("head_sha"), str) and release_gate.SHA.fullmatch(r["head_sha"])]
    for r in sorted(earlier, key=lambda r: r["run_number"], reverse=True)[:BESIDE_RUNS]:
        if job_named(jobs_of(gh, r["id"]), job) == "success":
            return r["head_sha"]
    if len(earlier) >= BESIDE_RUNS or len(runs) >= 100:
        raise ValueError(f"no release was found in the {min(len(earlier), BESIDE_RUNS)} runs before this one; there may be one further back")
    return None


def beside(env: dict, line_id: str, run_id: str, job: str, gh=None) -> int:
    """Prints what the gate would have said for one finished run of the repository's own release workflow, next to
    what that run did. Decides nothing, opens nothing. Exit 0 whatever the two answers are."""
    from . import review_gate
    if not RUN_ID.fullmatch(run_id or "") or not job or len(job) > 200:
        print("--run must be a run's number id, and --job the name of the job that releases.", file=sys.stderr)
        return 2
    gh = gh or review_gate.GitHub(env["GITHUB_REPOSITORY"], env["GITHUB_TOKEN"])
    run = gh.get(f"actions/runs/{run_id}")
    head, path = run.get("head_sha"), run.get("path")
    if ((run.get("repository") or {}).get("full_name") != gh.repo or not isinstance(head, str) or not release_gate.SHA.fullmatch(head)
            or not isinstance(path, str) or not re.fullmatch(r"\.github/workflows/[A-Za-z0-9._-]{1,100}\.ya?ml", path) or type(run.get("run_number")) is not int):
        raise ValueError("that run could not be read as a run of a workflow in this repository")
    gh, cfg, line, branch = setup(env, line_id, head, gh)
    title = f"## Release gate beside your own, line {line_id}: "
    about = f"Commit `{head[:7]}`, run {run_id} of `{path}`."

    def say(text: str, same: str, factory: str = "-", yours: str = "-") -> int:
        print(text)
        print(f"BESIDE line={line_id} run={run_id} head={head} factory={factory} yours={yours} same={same}")
        if env.get("GITHUB_STEP_SUMMARY"):
            with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
                fh.write(text)
        if env.get("GITHUB_OUTPUT"):
            with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as fh:
                fh.write(f"same={same}\nfactory={factory}\nyours={yours}\n")
        return 0

    did = job_named(jobs_of(gh, run_id), job)
    why_not = ("the run has not finished" if run.get("status") != "completed" else
               f"it was not a merge to {branch} (a person's start is that person's decision)" if run.get("event") != "push" or run.get("head_branch") != branch else
               "the run did not succeed, so its own gate may not have been reached" if run.get("conclusion") != "success" else
               f"the run has no one job called exactly `{one(job)}` that succeeded or was skipped" if did not in ("success", "skipped") else None)
    if why_not:
        return say(f"{title}NOT COMPARED\n\n{about}\n\n- {why_not}\n", "none")
    yours = "released" if did == "success" else "held"
    facts, tier = gather(gh, cfg, line, env, {"head": head, "path": path, "last": lambda: release_before(gh, run, job, branch)})
    notes = facts.pop("notes")
    answer = release_gate.decide(line, cfg, facts, tier)
    # "Nothing on this line to release" beside a run that did not release is agreement: neither would send anything out.
    same = (answer["outcome"], yours) in ((release_gate.RELEASE, "released"), (release_gate.HOLD, "held"), (release_gate.NOTHING, "held"))
    words = {release_gate.RELEASE: "RELEASE", release_gate.HOLD: "HOLD", release_gate.NOTHING: "NOTHING TO RELEASE"}[answer["outcome"]]
    out = [title + ("THE SAME" if same else "DIFFERENT"), "", about, "",
           f"- your workflow: **{'released it' if yours == 'released' else 'did not release it'}** (the job `{one(job).replace('`', chr(39))}` {'succeeded' if yours == 'released' else 'was skipped'})",
           f"- this gate would have said: **{words}**" + (f", counting from `{facts['last'][:7]}` as the last release" if facts.get("last") else ""), "",
           "### This gate's reasons", ""]
    out += [f"- {one(r['text'])}" + (f": {', '.join('`' + one(f).replace('`', chr(39)) + '`' for f in r['files'][:10])}" if r.get("files") else "") for r in answer["reasons"]]
    out += [f"- note: {one(n)}" for n in notes]
    return say("\n".join(out) + "\n", "true" if same else "false", answer["outcome"], yours)


def main(argv: list[str] | None = None, env: dict | None = None) -> int:
    parser = argparse.ArgumentParser(description="The release gate: decide, and record what happened.")
    parser.add_argument("command", choices=("start", "decide", "released", "failed", "beside", "waiting", "batch", "timer"))
    parser.add_argument("--json", action="store_true", help="waiting: write the answer as JSON")
    parser.add_argument("--line", default=None, help="the line's id (timer: optional, every line that batches when left out)")
    parser.add_argument("--kind", default="release-failed")
    parser.add_argument("--run", default="", help="beside: the id of the finished run of your own release workflow")
    parser.add_argument("--job", default="", help="beside: the exact name of the job that releases")
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env
    if not (args.command == "timer" and args.line in (None, "")) and not release_gate.LINE_ID.fullmatch(args.line or ""):
        print("--line must be a line's id.", file=sys.stderr)
        return 2
    try:
        if args.command == "timer":
            from . import timer
            return timer.main(args.line or None, env)
        if args.command in ("waiting", "batch"):
            from . import waiting
            return waiting.main(args.command, args.line, args.json, env)
        if args.command == "start":
            return start(env, args.line)
        if args.command == "decide":
            return decide(env, args.line)
        if args.command == "beside":
            return beside(env, args.line, args.run, args.job)
        if args.command == "released":
            return released(env, args.line)
        return failed(env, args.line, args.kind)
    except Exception as e:  # noqa: BLE001
        # Whatever went wrong, the workflow must not read this as "release".
        if args.command == "decide":
            try:
                write_output(env, False, "failed")
            except OSError:
                pass
        if args.command == "start":
            # The release starts, and the gate judges it: a batch is never left waiting by a fault.
            try:
                write_start(env, True, True, batch.UNKNOWN)
            except OSError:
                pass
        print(f"The release gate could not finish ({type(e).__name__}: {one(e)}).", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
