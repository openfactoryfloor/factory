"""The timer for lines that batch their releases (docs/BATCHING.md, "The timer").

    python -m factory.release timer [--line api]

It runs on a schedule, in a workflow of its own (`release-timer.yml`), never in the release workflow: its runs do
not use up the 99 runs the gate looks through, and the gate's reading of who started a run is untouched.

On each tick, for each line whose entry in the factory file has a `batch` block (or the one line named), it works
out what waits (waiting.report), and when a merge now would start a release (the batch is due, inside the release
hours, no release under way) and something waits, it asks for a batch: the same request, through the same code, as
`python -m factory.release batch`. The gate takes that start as a merge. Otherwise it sends nothing.

ONE START PER LINE PER TICK, AT MOST, AND NEVER ON A GUESS. It sends nothing when what waits cannot be worked out:
the opposite of the first step of a release, which starts the release when it cannot tell. The timer is a
convenience, and its silence is covered by the next merge; a start it should not have sent spends a release. It never
tries a request again: whatever GitHub answers is what it says.

TELLING A PERSON. Where what waits cannot move by itself, the timer opens the line's "waiting for a person" issue,
the same one the gate opens for a held release (release.tell's title and mark), so that a person hears of it and the
bin (hoppers.py) takes it up if nobody answers. It opens it only when none is open, never a second, and never
rewrites one: the gate's own reasons in it stand. The release that follows closes it (`release.py released`), as it
closes a hold's. It does so when:

    a release run has been going for longer than the line's `no_longer_than`
    GitHub refused the start (the timer may not start the workflow, say)
    what waits could not be worked out on TROUBLE_TICKS ticks running

The run fails (exit 1) whenever a line could not be looked at or its start was refused, so that it shows on GitHub.
"""
from __future__ import annotations

import datetime
import subprocess
import sys
import urllib.parse
import urllib.request

from . import batch, connector, decide, release, release_gate, waiting

TROUBLE_TICKS = 3                # ticks running on which what waits could not be worked out, before a person is told


def due(found: dict) -> bool:
    """Should the timer ask for a batch now? Only when a merge now would start a release for a reason the batch
    gives (never "not known", never "this line does not batch"), and `batch` itself would not refuse."""
    said = found.get("merge_now") or {}
    return not found.get("trouble") and said.get("release") is True and said.get("code") not in (batch.UNKNOWN, batch.OFF, None) \
        and waiting.refusal(found) is None


def stuck(found: dict, now: datetime.datetime) -> str | None:
    """Words saying that a release run has been going for longer than the line lets a change wait, or None."""
    since, longest = found.get("under_way_since"), (found.get("settings") or {}).get("no_longer_than")
    if not found.get("under_way") or not isinstance(since, str) or type(longest) is not int:
        return None
    try:
        began = datetime.datetime.fromisoformat(since.replace("Z", "+00:00"))
    except ValueError:
        return None
    hours = (now - began).total_seconds() / 3600
    if hours < longest:
        return None
    return f"run {found['under_way']} of the release workflow has been going for {hours:.1f} hours, longer than the {longest} a change may wait on this line"


def tell(gh, cfg: dict, line_id: str, why: str, todo: str) -> str:
    """Opens the line's waiting issue when none is open. Returns what was done, in words."""
    if release.find_issue(gh, release.hold_mark(line_id), release.hold_title(line_id)):
        return "the line's waiting issue is already open, so it is not written again"
    body = "\n".join([f"**What is stopped:** what waits on line `{line_id}`. The timer could not start its release: {release.one(why)}.",
                      "**If you do nothing:** it waits until the next merge on the line, a batch start, or a person's start, and may wait longer.",
                      f"**What to do:** {todo}", "", release.hold_mark(line_id), ""])
    number = release.open_issue(gh, cfg, release.hold_title(line_id), body, release.HOLD_LABEL)
    return f"a person is asked in issue #{number}"


def troubled_before(gh, env: dict) -> bool:
    """Did the timer's own TROUBLE_TICKS - 1 previous runs fail? When that cannot be read, yes: a person is told."""
    path = release.workflow_path(env.get("GITHUB_WORKFLOW_REF") or "", gh.repo)
    if not path:
        return True
    try:
        listed = gh.get(f"actions/workflows/{path.rsplit('/', 1)[1]}/runs?status=completed&per_page={TROUBLE_TICKS + 2}")
        runs = [r for r in (listed.get("workflow_runs") or []) if isinstance(r, dict) and str(r.get("id")) != (env.get("GITHUB_RUN_ID") or "")]
    except Exception:  # noqa: BLE001
        return True
    earlier = runs[:TROUBLE_TICKS - 1]
    return len(earlier) == TROUBLE_TICKS - 1 and all(r.get("conclusion") == "failure" for r in earlier)


def tick(gh, cfg: dict, env: dict, only: str | None = None, now: datetime.datetime | None = None, opener=urllib.request.urlopen) -> int:
    now = now or datetime.datetime.now(datetime.timezone.utc)
    try:
        lines = [ln for ln in release_gate.lines(cfg) if ln["batch"] is not None and (only is None or ln["id"] == only)]
    except release_gate.GateError as e:
        print(f"The factory file's lines cannot be used, so nothing is sent: {release.one(e)}", file=sys.stderr)
        return 1
    if not lines:
        print(f"Line {only} does not batch, or is not in the factory file: nothing to do." if only else "No line batches: nothing to do.")
        return 0
    failed, troubled = False, []
    for line in lines:
        name = line["id"]
        try:
            found = waiting.report(gh, cfg, name, now)
            trouble = found["trouble"]
        except waiting.Refused as e:
            found, trouble = None, str(e)
        if trouble:
            print(f"{name}: nothing sent, because {release.one(trouble)}", file=sys.stderr)
            troubled.append((name, trouble))
            continue
        late = stuck(found, now)
        if late:
            print(f"{name}: nothing sent, because {late}.")
            try:
                print(f"{name}: {tell(gh, cfg, name, late, 'look at that run of the release workflow and let it finish, or cancel it. The next tick then sends what is due.')}.")
            except Exception as e:  # noqa: BLE001
                print(f"{name}: a person could not be asked ({type(e).__name__}).", file=sys.stderr)
                failed = True
            continue
        if not due(found):
            why = waiting.refusal(found) or "; ".join(r["text"] for r in found["merge_now"]["reasons"])
            print(f"{name}: nothing sent: {release.one(why)}.")
            continue
        workflow = found["workflow"]
        try:
            decide.send(gh, f"actions/workflows/{urllib.parse.quote(workflow, safe='')}/dispatches",
                        {"ref": found["branch"], "inputs": {found["release_input"]: release.BATCH_TYPED}}, opener)
        except decide.NotKnown as e:
            print(f"{name}: {e}", file=sys.stderr)        # it may have started: the next tick sees it under way, or not
            failed = True
            continue
        except decide.Refused as e:
            print(f"{name}: not started. {e}", file=sys.stderr)
            failed = True
            try:
                print(f"{name}: {tell(gh, cfg, name, str(e), 'check that the timer may start the release workflow (`actions: write`) and that the workflow takes the typed word. Until then, start the release by hand or ask for a batch.')}.")
            except Exception as e2:  # noqa: BLE001
                print(f"{name}: a person could not be asked ({type(e2).__name__}).", file=sys.stderr)
            continue
        reasons = "; ".join(r["text"] for r in found["merge_now"]["reasons"])
        print(f"{name}: asked for a batch release of {found['waiting']} waiting change{'s' if found['waiting'] != 1 else ''} ({release.one(reasons)}). "
              f"Watch it at https://github.com/{gh.repo}/actions/workflows/{urllib.parse.quote(workflow, safe='')}")
    if troubled:
        failed = True
        if troubled_before(gh, env):
            for name, trouble in troubled:
                try:
                    print(f"{name}: {tell(gh, cfg, name, f'what waits could not be worked out on {TROUBLE_TICKS} ticks running ({trouble})', 'read the timer runs for why, and put it right. Until then, start the release by hand or ask for a batch.')}.")
                except Exception as e:  # noqa: BLE001
                    print(f"{name}: a person could not be asked ({type(e).__name__}).", file=sys.stderr)
    return 1 if failed else 0


def main(only: str | None, env: dict, run=subprocess.run, opener=urllib.request.urlopen, now=None) -> int:
    try:
        gh, cfg = connector.connect(env, run)
    except connector.Refused as e:
        print(f"Nothing sent: {e}", file=sys.stderr)
        return 1
    return tick(gh, cfg, env, only, now, opener)
