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
and name the script. The commands' own output goes to the run's log and nowhere else. Nothing they print is copied into the issue, which
anyone who can read the repository's issues can read.

IT DOES NOT FIX THE BRANCH. After an undo the branch still holds the change that went wrong, and the next release
would send it out again. The issue says so, and holds the line until a person closes it.
"""
from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import time

from . import release, release_gate

KIND = "watch-failed"
WELL, NOT_WELL, UNKNOWN = "well", "not well", "could not tell"
FINE, WENT_WRONG, LOST = "fine", "went wrong", "lost"
BAD_CODE = 10                   # the check's "not well". Not 1, which a crash gives
SOON = 60                       # seconds before looking again after a look that was not "well"


def run(command: str, timeout: int) -> str:
    """Runs one of the project's commands. Its output goes straight to the log; only how it ended is read."""
    try:
        code = subprocess.run(shlex.split(command), timeout=timeout, stdin=subprocess.DEVNULL).returncode      # no shell: a program and its arguments
    except subprocess.TimeoutExpired:
        print(f"(the command did not finish in {timeout} seconds)", flush=True)
        return UNKNOWN
    except (OSError, ValueError) as e:
        print(f"(the command could not be started: {type(e).__name__})", flush=True)
        return UNKNOWN
    return WELL if code == 0 else NOT_WELL if code == BAD_CODE else UNKNOWN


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


def title(line_id: str) -> str:
    return f"[ACTION NEEDED] Release of {line_id}: the watch afterwards failed"


def happened(head: str, run_url: str, outcome: str, undo: str | None, after: str | None) -> tuple[list[str], str]:
    """What happened this time, and what a person should do about it: all of it the factory's own words."""
    if outcome == WENT_WRONG:
        saw = f"After `{head[:7]}` was released, the project's own check of the live system said it was not well, more than once."
        undone = {None: "**Nothing was undone:** this project has given the watch no undo command. The release is still live.",
                  WELL: "**The release was undone:** the project's undo command ran and finished.",
                  }.get(undo, "**The undo did not finish.** The project's undo command was run and failed or ran out of time. What is live now is not known.")
        now = "" if undo is None else {WELL: " Checked again afterwards, the live system was well.", NOT_WELL: " Checked again afterwards, the live system was STILL NOT WELL.",
                                       }.get(after, " Whether the live system is well now could not be told.")
        do = ("look at the run, and at the live system. The branch still holds the change that went wrong, so the next release would send it out again: "
              "revert it or fix it on the branch first. Then close this issue.")
    else:
        saw = f"After `{head[:7]}` was released, the project's own check of the live system could not give an answer, several times in a row."
        undone, now = "**Nothing was undone,** since nothing is known to be wrong. But the release was not watched.", ""
        do = "look at the run to see why the check could not answer, check the live system yourself, then close this issue."
    return [f"**What happened:** {saw} ({run_url})", undone + now], do


def text(line_id: str, head: str, run_url: str, outcome: str, undo: str | None, after: str | None) -> str:
    """The issue's body."""
    what, do = happened(head, run_url, outcome, undo, after)
    return "\n".join([f"**What is stopped:** every unattended release of line `{line_id}`, while this issue is open.", *what,
                      "**If you do nothing:** nothing more is released on this line without a person starting it.",
                      f"**What to do:** {do}", "", release.wrong_mark(line_id, KIND), ""])


def again(head: str, run_url: str, outcome: str, undo: str | None, after: str | None) -> str:
    """The comment on an issue that is already open: what happened THIS time, which may not be what the issue says."""
    what, do = happened(head, run_url, outcome, undo, after)
    return "\n".join(["**It happened again.** This time:", "", *what, f"**What to do:** {do}"])


def tell(env: dict, line_id: str, body_for, again_for, gh=None) -> int | None:
    """Opens the issue, or adds to the one already open. Returns its number, or None if it could not be written."""
    try:
        gh, cfg, line, _ = release.setup(env, line_id, gh=gh)
        head = env.get("GITHUB_SHA") or ""
        run_url = f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{gh.repo}/actions/runs/{env.get('GITHUB_RUN_ID') or ''}"
        if KIND not in (line["gate"] or {}).get("open_actions", []):
            print(f"WARNING: line {line_id}'s gate has no `open_action: {KIND}` among its hold_when rules, so the issue this opens "
                  "will tell people but will NOT hold the line.", file=sys.stderr)
        found = release.find_issue(gh, release.wrong_mark(line_id, KIND), title(line_id))
        if found:
            release.post(gh, f"issues/{found['number']}/comments", {"body": again_for(head, run_url)})
            return found["number"]
        return release.open_issue(gh, cfg, title(line_id), body_for(head, run_url), release.WRONG_LABEL)
    except Exception as e:  # noqa: BLE001  the watch's answer stands whether or not the issue could be written
        print(f"The issue could not be written ({type(e).__name__}: {release.one(e)}).", file=sys.stderr)
        return None


def main(argv: list[str] | None = None, env: dict | None = None, look=run, clock=time.monotonic, sleep=time.sleep, gh=None) -> int:
    parser = argparse.ArgumentParser(description="Watch the live system after a release; undo the release if it goes wrong.")
    parser.add_argument("--line", required=True)
    parser.add_argument("--check", required=True, help="the project's command: exit 0 well, 10 not well, anything else could not tell")
    parser.add_argument("--undo", default="", help="the project's command that puts back what was there before")
    parser.add_argument("--minutes", type=float, default=30)
    parser.add_argument("--every", type=float, default=5, help="minutes between looks")
    parser.add_argument("--confirm", type=int, default=2, help="looks in a row that must say `not well`")
    parser.add_argument("--lost", type=int, default=3, help="looks in a row that could not tell, before the watch gives up")
    parser.add_argument("--check-seconds", type=int, default=120, help="how long one look may take")
    parser.add_argument("--undo-seconds", type=int, default=900, help="how long the undo may take")
    args = parser.parse_args(argv)
    env = dict(os.environ) if env is None else env
    if not release_gate.LINE_ID.fullmatch(args.line):
        print("--line must be a line's id.", file=sys.stderr)
        return 2
    if not (0 < args.minutes <= 360 and 0 < args.every <= 60 and 1 <= args.confirm <= 10 and 1 <= args.lost <= 10
            and 1 <= args.check_seconds <= 3600 and 1 <= args.undo_seconds <= 3600 and args.check.strip()):
        print("The watch's settings are out of range (--minutes up to 360, --every up to 60, --confirm and --lost 1 to 10).", file=sys.stderr)
        return 2
    outcome, looks = watch(lambda: look(args.check, args.check_seconds), args.minutes, args.every, args.confirm, args.lost, clock, sleep)
    if outcome == FINE:
        said = f"## Watch after release, line {args.line}: WELL\n\nThe watch ended with the live system well, after {looks} looks over {args.minutes:g} minutes.\n"
        undo = after = None
    else:
        undo = after = None
        if outcome == WENT_WRONG and args.undo.strip():
            print("The release has gone wrong. Running the undo.", flush=True)
            undo = look(args.undo, args.undo_seconds)
            print(f"undo: {'done' if undo == WELL else 'DID NOT FINISH'}", flush=True)
            after = look(args.check, args.check_seconds)
            print(f"after the undo: {after}", flush=True)
        number = tell(env, args.line, lambda head, run_url: text(args.line, head, run_url, outcome, undo, after),
                      lambda head, run_url: again(head, run_url, outcome, undo, after), gh)
        words = "WENT WRONG" if outcome == WENT_WRONG else "COULD NOT WATCH"
        what = ("nothing was undone (no undo command)" if outcome == WENT_WRONG and undo is None else
                f"the undo {'finished' if undo == WELL else 'DID NOT FINISH'}; afterwards the live system was: {after}" if outcome == WENT_WRONG else
                "the check could not answer; nothing was undone")
        said = (f"## Watch after release, line {args.line}: {words}\n\nAfter {looks} looks: {what}.\n\n"
                + (f"A person is told in issue #{number}.\n" if number else "**The issue that tells a person could not be written.**\n"))
    print(said)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(said)
    return 0 if outcome == FINE else 1


if __name__ == "__main__":
    sys.exit(main())
