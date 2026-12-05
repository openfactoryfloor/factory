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

ONE ATTEMPT FOR EACH STATE OF THE BRANCH. A held or failed release is not a release point, so the batch stays due.
The timer therefore sends nothing when the work at the branch's head was already tried and did not release
(release.tried_at_head), when an issue for a release that went wrong is open on the line, when the gate's waiting
issue for the line is open (each only as the workflow's own account wrote it: release.own_issues), or when the gate would hold what waits (waiting.blocked): each is enough on its own. A
new merge moves the head, and is tried once afresh; a person's start goes past all of them.

TELLING A PERSON. Where what waits cannot move by itself, the timer opens the line's "waiting for a person" issue,
the same one the gate opens for a held release (release.tell's title and mark), so that a person hears of it and the
bin (hoppers.py) takes it up if nobody answers. It opens it only when none is open, never a second, and never
rewrites one: the gate's own reasons in it stand. The release that follows closes it (`release.py released`), as it
closes a hold's. It does so when:

    a release run has been going for longer than the line's `no_longer_than`
    GitHub refused the start (the timer may not start the workflow, say)
    what waits could not be worked out on TROUBLE_TICKS ticks running
    the work at the head was tried and did not release, and neither a hold nor a went-wrong issue says so
        (staging failed, or the run was cancelled)
    the batch is due, and the gate would hold it

The issue it opens carries a mark of its own (waiting.timer_mark). It closes that issue itself once it has nothing
left to say about the line, so that a stale one does not stand for news that is over; and an issue of its own never
silences it, as the gate's does. One the gate has written into (a hold) loses the mark, and is the gate's.

A RELEASE NOBODY WATCHES IS NEVER STARTED. GitHub starts no workflow for a run that a workflow's own token started
(`workflow_dispatch` alone excepted), so a release the timer starts with its workflow's own token is not followed by
a watch that runs in a workflow of its own (`watch` in the factory file), on this line or on any other line the same
release workflow releases: a start of the workflow is a start for each of them. The timer starts releases with a token
of its own when it is given one (FACTORY_TIMER_TOKEN, from the reusable workflow's `timer_token` secret:
waiting.start_token), and then only with that one. Without it, when any line the workflow releases has a separate
watch that its release does not start itself (waiting.watches, waiting.started_by_release), it sends nothing and tells
a person once, in the issue of the line that was due, naming the line whose watch is the reason (waiting.unwatched,
waiting.WAYS_FORWARD). A line whose release starts its own watch (from 0.91.0: watch.release_starts_watch, read at the
releasing branch's tip only on a tick when the refusal would otherwise apply, each file once a tick) is watched with
the workflow's own token too. Where no line of the workflow has a separate watch, or every one is started by its
release, it starts with the workflow's own token. When the token is refused
(it has expired, say), the timer tells a person; it never starts the release with the workflow's own token instead.

The run fails (exit 1) whenever a line could not be looked at or its start was refused, so that it shows on GitHub.
"""
from __future__ import annotations

import datetime
import subprocess
import sys
import urllib.parse
import urllib.request

from . import batch, connector, decide, release, release_gate, review_gate, waiting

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
    if release.own_hold(release.own_issues(gh), line_id):         # among the workflow's own issues: nobody else's can hide it
        return "the line's waiting issue is already open, so it is not written again"
    body = "\n".join([f"**What is stopped:** what waits on line `{line_id}`. The timer could not start its release: {release.one(why)}.",
                      "**If you do nothing:** it waits until the next merge on the line, a batch start, or a person's start, and may wait longer.",
                      f"**What to do:** {todo}", "", waiting.timer_mark(line_id), release.hold_mark(line_id), ""])
    number = release.open_issue(gh, cfg, release.hold_title(line_id), body, release.HOLD_LABEL)
    return f"a person is asked in issue #{number}"


def clear(gh, line_id: str, number: int) -> str:
    """Closes the timer's own waiting issue once it has nothing left to say about the line, so that a stale one does
    not stand for news that is over. Never one the gate wrote: the issue is read again just before, and closed only if
    it is still open, still the timer's own as the gate's are recognised (account, title, last line), and still
    carries the timer's mark (the gate, holding, writes its reasons over it and the mark goes)."""
    issue = gh.get(f"issues/{number}")
    if not (isinstance(issue, dict) and issue.get("state") == "open" and release.own(issue, release.hold_title(line_id), lambda last: last == release.hold_mark(line_id))
            and waiting.timer_mark(line_id) in (issue.get("body") or "")):
        return f"issue #{number} is no longer the timer's own, so it is left as it is"
    release.post(gh, f"issues/{number}/comments", {"body": "Cleared by the timer: what it asked about is over. It opens a new issue if anything else stops the line."})
    release.post(gh, f"issues/{number}", {"state": "closed", "state_reason": "completed"}, "PATCH")
    return f"its own issue #{number} is closed: what it said is over"


def would_be_due(found: dict) -> bool:
    """Would a merge now start a release, for a reason the batch gives, with something waiting and nothing under way?"""
    said = found.get("merge_now") or {}
    return said.get("release") is True and said.get("code") not in (batch.UNKNOWN, batch.OFF, None) and bool(found.get("waiting")) and not found.get("under_way")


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
    files: dict = {}             # the release and watch workflows, read once this tick (waiting.unwatched)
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
        news = sent = None
        late = stuck(found, now)
        tried = found.get("tried")
        if late:
            print(f"{name}: nothing sent, because {late}.")
            news = (late, "look at that run of the release workflow and let it finish, or cancel it. The next tick then sends what is due.")
        elif found.get("went_wrong") or found.get("waiting_issue"):
            # A person is already told, in an issue the workflow's own account wrote: the went-wrong issue, or the
            # gate's waiting issue (its hold). Quiet until a new merge, a person's start, or the issue is answered.
            print(f"{name}: nothing sent: {release.one(waiting.blocked(found))}.")
        elif tried:
            # Tried at this head and not released, and no issue of the workflow's says so: held where the gate asked
            # nobody (a start that was not a merge) or whose issue a person closed without releasing; staging failed;
            # cancelled. Nothing else tells a person, so the timer does, once.
            print(f"{name}: nothing sent: {release.one(waiting.blocked(found))}.")
            news = (waiting.blocked(found), "look at that run of the release workflow. A new merge is tried afresh; a person can start the release by hand.")
        elif would_be_due(found) and (found.get("gate") or {}).get("says") == "holds":
            why = "the batch is due, and the gate would hold it for a person, because: " + "; ".join(found["gate"]["why"])
            print(f"{name}: nothing sent: {release.one(why)}.")
            news = (why, "read the reasons; if what waits should go, start the release by hand (type `release`).")
        elif not due(found):
            why = waiting.refusal(found) or "; ".join(r["text"] for r in found["merge_now"]["reasons"])
            print(f"{name}: nothing sent: {release.one(why)}.")
        elif unseen := waiting.unwatched(found, waiting.watches(found, cfg), env, True, gh, files):     # any line the workflow releases; files read only here
            # The reason, kept short, is the issue's first line; the lines and watches it names follow in full. They are
            # line ids and workflow file names, which the factory file allows to carry no mark, mention or link.
            why = "the batch is due, and a release the timer started with the workflow's own token would not be watched"
            print(f"{name}: nothing sent: {unseen}.")
            news = (why, f"why: {unseen}. To go on, {waiting.WAYS_FORWARD}.")
        else:
            sent = True
        if news:
            try:
                print(f"{name}: {tell(gh, cfg, name, *news)}.")
            except Exception as e:  # noqa: BLE001
                print(f"{name}: a person could not be asked ({type(e).__name__}).", file=sys.stderr)
                failed = True
            continue
        if not sent:
            if found.get("timer_issue") and not found.get("under_way"):      # not while a release is going: it may yet stop
                try:
                    print(f"{name}: {clear(gh, name, found['timer_issue'])}.")
                except Exception as e:  # noqa: BLE001
                    print(f"{name}: its own issue could not be closed ({type(e).__name__}).", file=sys.stderr)
            continue
        workflow = found["workflow"]
        token = waiting.start_token(env)          # only ever this one or, when there is none, the workflow's own
        try:
            decide.send(review_gate.GitHub(gh.repo, token) if token else gh, f"actions/workflows/{urllib.parse.quote(workflow, safe='')}/dispatches",
                        {"ref": found["branch"], "inputs": {found["release_input"]: release.BATCH_TYPED}}, opener)
        except decide.NotKnown as e:
            print(f"{name}: {e}", file=sys.stderr)        # it may have started: the next tick sees it under way, or tried
            failed = True
            continue
        except decide.Refused as e:
            print(f"{name}: not started. {e}", file=sys.stderr)
            failed = True
            try:
                todo = ("check that the timer's own token (the `timer_token` secret) has not expired and may start workflows in this repository (Actions: read and write), "
                        "and that the release workflow takes the typed word. The timer never falls back to the workflow's own token. Until then, start the release by hand or ask for a batch."
                        if token else "check that the timer may start the release workflow (`actions: write`) and that the workflow takes the typed word. "
                        "Until then, start the release by hand or ask for a batch.")
                print(f"{name}: {tell(gh, cfg, name, str(e), todo)}.")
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
