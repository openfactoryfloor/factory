"""What waits on a line that batches its releases, and asking for it to go now (docs/BATCHING.md).

    GITHUB_REPOSITORY=OWNER/REPO python3 -m factory.release waiting --line api [--json]
    GITHUB_REPOSITORY=OWNER/REPO python3 -m factory.release batch   --line api

`waiting` reads, and changes nothing. For the line it lists each merged change waiting since the last release that
feeds it, the totals against the line's `batch` settings, whether a release is due now and why, and whether the gate
would hold it as far as the rules about what changed can say; what can only be told when the gate runs is left to
the gate. The connector (connector.py) gives the same answer.

`batch` shows the same, then asks for what waits to be released now: it starts the line's release workflow on the
releasing branch with `batch` typed, with the caller's own access to GitHub, once. The gate takes that start exactly
as a merge (release.started_by). It refuses, and starts nothing, when the factory file cannot be read, when the line
names no workflow, when what waits cannot be worked out, when nothing waits, when a run of the release workflow is
still going, or when the first step of the release would only answer "wait" (outside the release hours, say).

The access is GITHUB_TOKEN or GH_TOKEN, or, when neither is set, whatever `gh auth token` gives, as the connector
takes it. It is never stored or printed.

INSIDE A WORKFLOW (GITHUB_ACTIONS is "true") the access may be the workflow's own token, and GitHub starts no other
workflow for a run that token starts: not a line's watch, where it runs in a workflow of its own. So there, when any
line the release workflow releases names a `watch` that its release does not start itself (watches(), started_by_release()),
`batch` starts nothing unless FACTORY_TIMER_TOKEN holds a token that is not the workflow's own, and starts the release
with that token (unwatched(), start_token()). The timer does the same.

Titles and names are other people's words: each title is on a line of its own after `title: `, and a name starts
`@`. Neither changes what is done here.
"""
from __future__ import annotations

import datetime
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

from . import batch, config, connector, events, release, release_gate, review_gate, risk, status

# The rules for an agent, at the end of every answer, so that every agent reads the same ones (docs/BATCHING.md).
RULES = [
    "One change, one pull request; merge it when it is accepted. Never keep changes on a private branch or in a growing pull request.",
    "The queue is shared: a batch release sends everyone's waiting work. Read the whole queue first, and say what is in it.",
    "Release when the person you work with says so, in any words; when a piece of work or a testing session ends, even if "
    "the batch is small; sooner when a waiting change mends something broken on live. Hold a little when another small change is about to follow.",
    "Never leave a session with your own changes merged and unreleased without saying so.",
    "Never type `release`: that is a person's word, and it lets a release past a hold. Ask for a batch with `batch`.",
    "The factory keeps to at_most, no_longer_than, alone and hours whatever you think, and the gate decides whether a release may go without a person.",
]
Refused = connector.Refused


def timer_mark(line_id: str) -> str:
    """The line the timer (timer.py) puts in a waiting issue it opened, just above the gate's own mark, so that its
    own can be told from a hold the gate opened. The gate, writing its reasons into the issue, removes it."""
    return f"<!-- factory-timer line={line_id} -->"


TIMER_TOKEN = "FACTORY_TIMER_TOKEN"     # a token that is not a workflow's own, to start the release with (docs/BATCHING.md)


def start_token(env: dict) -> str | None:
    """The token to start the release workflow with that GitHub takes as an ordinary start, so that the workflows
    that follow a release run (the watch among them) start too; or None, when there is none and the start would be
    made with the access the reading is done with, which may be a workflow's own token.

    Never guessed from the token's shape. Only FACTORY_TIMER_TOKEN says so: a variable nothing sets but the timer's
    `timer_token` secret or a person on purpose. Inside a workflow it is not believed when it is the very token the
    reading is done with (the workflow's own, given twice). Empty or missing is "cannot tell": None."""
    given = (env.get(TIMER_TOKEN) or "").strip()
    if not given:
        return None
    if env.get("GITHUB_ACTIONS") == "true" and given in {(env.get(n) or "").strip() for n in ("GITHUB_TOKEN", "GH_TOKEN")}:
        return None
    return given


def same_workflow(a, b) -> bool:
    """Whether two lines' `workflow` name the same file. Compared by the file's name alone, ignoring case and any folder
    written before it: a spelling the factory file would refuse, or two names GitHub would keep apart only by case,
    still counts as the same here. Here that can only make a start be refused, never let one through."""
    def name(w) -> str:
        return str(w or "").replace("\\", "/").rsplit("/", 1)[-1].strip().lower()
    return bool(name(a)) and name(a) == name(b)


def watches_of(cfg: dict, workflow: str) -> list[dict]:
    """Every line of the factory file released by `workflow` whose watch runs in a workflow of its own, as
    [{"line", "watch"}]. A start of the workflow is a start for each of them, not only for the line it was asked for:
    in that run each line's own first step and gate decide (a batch start makes every line that batches due; a line
    that does not batch releases on any start). A line that names no `workflow` is released by none, and has no watch
    (the factory file refuses a `watch` without a `workflow`)."""
    return [{"line": ln["id"], "watch": ln["watch"]} for ln in release_gate.lines(cfg) if ln.get("watch") and same_workflow(ln.get("workflow"), workflow)]


def watches(found: dict, cfg: dict) -> list[dict]:
    """The separate watches a start of the line's release workflow would leave behind: those the factory file at the
    releasing branch's tip names (what `report` read), and those the default branch's names (`cfg`). Either is enough."""
    seen = list(found.get("watches") or [])
    try:
        more = watches_of(cfg, found["workflow"])
    except release_gate.GateError:
        more = []
    return seen + [w for w in more if w not in seen]


class Remembered:
    """Reads files through `gh` once each: what a tick reads of the release and watch workflows is read once a tick."""

    def __init__(self, gh, files: dict | None = None):
        self.gh, self.files = gh, {} if files is None else files

    def raw_file(self, path: str, ref: str) -> str:
        key = (path, ref)
        if key not in self.files:
            try:
                self.files[key] = self.gh.raw_file(path, ref)
            except Exception as e:  # noqa: BLE001  remembered too, so that a failed read is not asked again this tick
                self.files[key] = e
        said = self.files[key]
        if isinstance(said, Exception):
            raise said
        return said


def started_by_release(gh, found: dict, w: dict, files: dict | None = None) -> bool:
    """Does line `w["line"]`'s release start its watch itself (docs/WATCH.md, from 0.91.0), so that a release started
    with a workflow's own token is watched all the same? watch.release_starts_watch, at the releasing branch's tip, for
    the release workflow the start would be made on. Without `gh`, or whatever cannot be read: no."""
    if gh is None:
        return False
    from . import watch
    return watch.release_starts_watch(Remembered(gh, files), {"id": w["line"], "workflow": found.get("workflow"), "watch": w["watch"]}, found.get("branch") or "")


def unwatched(found: dict, watched: list[dict], env: dict, inside: bool = True, gh=None, files: dict | None = None) -> str | None:
    """Why a start now would be a release nobody watches, or None: a start of the release workflow made with a
    workflow's own token, while any line that workflow releases has its watch in a workflow of its own that its
    release does not start itself. GitHub starts no workflow for a run that a workflow's own token started,
    `workflow_dispatch` alone excepted; a release on the wiring from 0.91.0 starts its own watch by that one exception.
    `inside` is whether the access may be a workflow's own: always for the timer; for `batch`, only inside a workflow.

    Every watched line must be shown to start its own watch (`started_by_release`, with `gh`) before a start with the
    workflow's own token is let through; one that is not, or cannot be told, refuses as before. The files are read only
    here, when the refusal would otherwise apply, and once each for `files` (a tick's)."""
    if not watched or not inside or start_token(env):
        return None
    watched = [w for w in watched if not started_by_release(gh, found, w, files)]
    if not watched:
        return None
    which = "; ".join(f"line {w['line']}{' (this line)' if w['line'] == found.get('line') else ''}, whose watch runs in a workflow of its own ({w['watch']}) "
                      "that its release does not start itself" for w in watched)
    return (f"a release started with a workflow's own token would not be watched: GitHub starts no other workflow for a run that token "
            f"starts, and a start of {found.get('workflow')} is a start for every line it releases, among them {which}")


MOVE = ("or move each line named to the wiring in which the release starts its own watch, after which the workflow's own token is enough "
        "(docs/WATCH.md, \"A workflow of its own\")")
WAYS_FORWARD = ("give the timer a token that may start workflows (the `timer_token` secret, or FACTORY_TIMER_TOKEN to a command: "
                "docs/BATCHING.md, \"A token for the timer\"); or start the release with `batch` from an agent or a person under their own access, which is watched; " + MOVE)
BATCH_WAYS_FORWARD = ("run `batch` from your own machine, under your own access, which is watched; or give this workflow a token that is not its "
                      "own, in FACTORY_TIMER_TOKEN (docs/BATCHING.md, \"A token for the timer\"); " + MOVE)


def _when(at: datetime.datetime | None) -> str | None:
    return at.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if at else None


def _title(commit: dict) -> tuple[int | None, str]:
    """(the pull request's number, when the message names one; the change's title). A merge commit's own first line
    is GitHub's ("Merge pull request #12 from ..."): the title is the first line after it."""
    message = str(((commit.get("commit") or {}).get("message")) or "")
    lines = [ln for ln in message.splitlines() if ln.strip()]
    first = lines[0] if lines else ""
    found = events.MERGE_LINE.match(first)
    number = int(found.group(1) or found.group(2)) if found else None
    title = lines[1] if found and found.group(1) and len(lines) > 1 else first
    return number, status.one_line(title, status.TITLE_LIMIT)


def report(gh, cfg: dict, line_id: str, now: datetime.datetime | None = None) -> dict:
    """What waits on the line, from the factory file at the tip of the releasing branch. Raises Refused when the
    question cannot be answered at all; what cannot be worked out about the queue is in `trouble`."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    raw = cfg.get("raw") or {}
    branch = raw["branch"] if isinstance(raw.get("branch"), str) and raw["branch"] else "main"
    try:
        tip = gh.get(f"branches/{urllib.parse.quote(branch, safe='')}")
        head = (tip.get("commit") or {}).get("sha") if isinstance(tip, dict) else None
        if not isinstance(head, str) or not release_gate.SHA.fullmatch(head):
            raise ValueError
        cfg = config.parse(gh.raw_file(config.FILE, head))
        line = next((ln for ln in release_gate.lines(cfg) if ln["id"] == line_id), None)
    except (config.ConfigError, ValueError) as e:
        raise Refused(f"The factory file on {branch} cannot be used: {status.one_line(e, 200) or 'the branch could not be read'}.") from e
    except urllib.error.HTTPError as e:
        raise Refused(f"GitHub would not give the factory file on {branch} (HTTP {e.code}).") from e
    if line is None:
        raise Refused(f"The factory file has no line called {line_id}.")
    if not line.get("workflow"):
        raise Refused(f"Line {line_id} names no `workflow` in the factory file, so its releases cannot be found or started.")
    path = ".github/workflows/" + line["workflow"]
    judged = bool((cfg.get("review") or {}).get("judge"))
    out = {"repository": gh.repo, "line": line_id, "branch": branch, "head": head, "as_of": _when(now), "workflow": line["workflow"],
           "watches": watches_of(cfg, line["workflow"]), "release_input": line["release_input"], "settings": line["batch"], "last_release": None, "changes": [], "waiting": None,
           "oldest_waited_hours": None, "hours": None, "under_way": None, "under_way_since": None, "merge_now": None, "batch_now": None, "gate": None,
           "tried": None, "waiting_issue": None, "timer_issue": None, "went_wrong": None, "trouble": None, "note": status.THEIRS, "rules": RULES}
    facts = {"trouble": None, "waiting": None, "oldest": None, "level": None, "runs_since": None, "under_way": None}
    try:
        found = release.last_release_and_since(gh, line_id, branch, path, None)
        if not found:
            raise ValueError("there is no record of the last release on this line; a person releases once by hand")
        last, facts["runs_since"] = found
        out["last_release"] = last
        compared = gh.get(f"compare/{last}...{head}")
        ancestor, files, cut = release.read_comparison(compared)
        if ancestor is not True:
            raise ValueError("the last release is not in the history of the branch")
        if files is None or cut or not all(release_gate.names(f) for f in files):
            raise ValueError("what changed since the last release could not be worked out in full")
        every = list(dict.fromkeys(n for f in files for n in release_gate.names(f)))
        fed = [n for n in every if risk.first_match(n, line["feeds"])]
        waiting = release.merged_changes(gh, line, last, head, compared) if fed else []
        for change in waiting:
            names = list(dict.fromkeys(n for f in change["files"] for n in release_gate.names(f)))
            number, title = _title(change["commit"])
            author = (change["commit"].get("author") or {}).get("login") if isinstance(change["commit"].get("author"), dict) else None
            out["changes"].append({"commit": change["sha"], "number": number, "title": title, "by": status.name(author),
                                   "level": None if judged else batch.placed_level(risk.classify(change["files"], cfg), names, [n for n in names if n in fed]),
                                   "merged_at": _when(change["at"]), "waited_hours": round(max((now - change["at"]).total_seconds() / 3600, 0.0), 1)})
        facts["waiting"], facts["oldest"] = len(waiting), waiting[0]["at"] if waiting else None
        # With a judge, the level of risk is the judge's to say, and the judge is repository code: it is not run on
        # the caller's machine. The answers below are then given as if nothing waiting went alone, and say so.
        facts["level"] = risk.NONE if judged else batch.placed_level(risk.classify(files, cfg), every, fed)
        out["waiting"] = len(waiting)
        out["oldest_waited_hours"] = out["changes"][0]["waited_hours"] if waiting else None
        going = release.run_under_way(gh, line_id, branch, path, None)
        out["under_way"] = going["run_number"] if going else None
        out["under_way_since"] = going.get("run_started_at") or going.get("created_at") if going else None
        # Only issues the workflow's own account opened are read here, and only those it wrote as the gate writes
        # them: nobody else's issue can quiet the timer or `batch`, or fill the list until they stop.
        issues = release.own_issues(gh)
        out["went_wrong"] = release.own_wrong_kinds(issues, line_id)
        held = release.own_hold(issues, line_id)
        if held:
            mine = timer_mark(line_id) in (held.get("body") or "")
            out["timer_issue" if mine else "waiting_issue"] = held.get("number")
        out["gate"] = gate_view(gh, cfg, line, files, path)
        out["tried"] = release.tried_at_head(gh, line_id, branch, path, head)
    except Refused:
        raise
    except Exception as e:  # noqa: BLE001  what cannot be worked out is said, never guessed
        said = f"HTTP {e.code}" if isinstance(e, urllib.error.HTTPError) else status.one_line(e, 200) if isinstance(e, ValueError) else type(e).__name__
        out["trouble"] = f"what waits on this line could not be worked out: {said}"
        facts["trouble"] = out["trouble"]
    facts["under_way"] = out["under_way"]
    out["level_from_judge"] = judged
    out["merge_now"] = batch.answer(line["batch"], {**facts, "event": release_gate.MERGE}, now)
    out["batch_now"] = batch.answer(line["batch"], {**facts, "event": batch.ASKED}, now)
    hours = (line["batch"] or {}).get("hours")
    if hours:
        try:
            opens = batch.next_open(hours, now)
            out["hours"] = {"inside": opens is None, "next_open": _when(opens)}
        except Exception:  # noqa: BLE001
            out["hours"] = {"inside": None, "next_open": None}
    return out


def gate_view(gh, cfg: dict, line: dict, files: list, path: str) -> dict:
    """Whether the gate would hold what waits, as far as the rules about what changed, and the open went-wrong
    issues, can say without running it: {"says": "holds" or "decides", "why": [...]}. "decides" is not "releases":
    the repository's switch, its judge and the rest are read only when the gate runs.

    The open went-wrong issues are read as the gate reads them (release.open_actions: every author), and only when
    the line's gate has `open_action` rules: so that what is said here is what the gate will do, an outsider's
    issue of a kind the gate lists included."""
    gate = line["gate"]
    if gate is None:
        return {"says": "holds", "why": ["this line has no gate, so every release on it waits for a person"]}
    if (cfg.get("review") or {}).get("judge"):
        return {"says": "decides", "why": ["the repository's judge places the risk, and only the gate runs it"]}
    mode = bool(cfg.get("unattended"))
    kept, judged = release_gate.split_holds(line, cfg, files, None, path)
    why = [r["text"] for r in kept + ([] if mode else judged)]
    if gate["unattended"] is not True and not mode:
        why.insert(0, "every release on this line waits for a person")
    if gate["open_actions"]:
        try:
            opened = release.open_actions(gh, line["id"])
        except Exception:  # noqa: BLE001  not read: the gate reads them when it runs
            return {"says": "holds" if why else "decides", "why": why or ["whether an earlier problem is open is read when the gate runs"]}
        if opened is None:
            why.append("there are so many open issues that the gate cannot be sure no earlier problem is open")
        else:
            why += [f"an earlier problem is still open: {k}" for k in gate["open_actions"] if k in opened]
    if why:
        return {"says": "holds", "why": why}
    return {"says": "decides", "why": ["no rule about what changed holds it; the switch and the rest are read when the gate runs"]}


def _answer_words(said: dict) -> list[str]:
    return [f"    - {status.one_line(r['text'], 300)} ({r['code']})" for r in said["reasons"]]


def render(r: dict) -> str:
    s = r["settings"]
    lines = [f"Waiting on line {r['line']} of {r['repository']} ({r['branch']} at {r['head'][:7]}), as of {r['as_of'][:16].replace('T', ' ')} UTC.", ""]
    if r["trouble"]:
        lines += [f"It could not be worked out: {r['trouble']}.", "A batch start now would go on to the gate, which holds what it cannot tell and asks a person.", ""]
    else:
        lines.append(f"{r['waiting']} change{'s' if r['waiting'] != 1 else ''} wait{'s' if r['waiting'] == 1 else ''} since the last release ({r['last_release'][:7]}):")
        for c in r["changes"]:
            what = f"#{c['number']}" if c["number"] else c["commit"][:7]
            level = "risk: the judge decides" if c["level"] is None else f"risk: {c['level']}"
            lines.append(f"  {what}, merged {c['waited_hours']:.1f} hours ago{' by ' + c['by'] if c['by'] else ''}, {level}.")
            lines += status.their_lines(status.TITLE, c["title"], indent="      ")
        if not r["changes"]:
            lines.append("  (nothing)")
        lines.append("")
        if s:
            hours = r.get("hours")
            lines += [f"Of the line's batch: {r['waiting']} of {s['at_most']} changes; the oldest has waited "
                      f"{(r['oldest_waited_hours'] or 0):.1f} of {s['no_longer_than']} hours; a change at {s['alone']} risk goes alone; "
                      + ("release hours: any time." if not hours else "inside the release hours now." if hours["inside"]
                         else f"outside the release hours; they next open {hours['next_open'][:16].replace('T', ' ')} UTC." if hours["next_open"]
                         else "whether this is inside the release hours could not be told.")]
            if r.get("level_from_judge"):
                lines.append("Whether something waiting goes alone is the repository's judge's to say; the first step of the release asks it.")
        else:
            lines.append("This line does not batch: every merge already starts a release.")
        if r["under_way"]:
            lines.append(f"Run {r['under_way']} of the release workflow is still going: ask again when it has finished.")
        g = r["gate"] or {}
        lines += ["", "The gate, as far as can be told without running it: " + ("it would hold this for a person, because:" if g.get("says") == "holds" else "the gate decides.")]
        lines += [f"    - {status.one_line(w, 300)}" for w in g.get("why") or []]
    lines += ["", "A merge now would " + ("start a release:" if r["merge_now"]["release"] else "wait:")] + _answer_words(r["merge_now"])
    lines += ["A batch start now would " + ("start a release:" if r["batch_now"]["release"] else "wait:")] + _answer_words(r["batch_now"])
    lines += ["", "The rules for an agent (docs/BATCHING.md):"] + [f"  {i}. {rule}" for i, rule in enumerate(RULES, 1)]
    return "\n".join(status.fit(lines + ["", status.THEIRS])) + "\n"


def summary(r: dict) -> dict:
    """How the line's batch stands, in short, for the floor and the status report: what `report` worked out, never
    worked out again. {"at_most", "no_longer_than", "waiting", "oldest_hours", "changes": [{number, commit, title, by,
    waited_hours}], "trouble": what could not be worked out or None, "why": a code, "words": one short line saying why it is not moving (or that it is about to),
    "next_open"}. `why` is one of: waiting (for its batch), outside_hours, under_way, held (a person is asked),
    failed (tried and failed: a person is asked), would_hold (due, and the gate would hold it), due, nothing,
    unknown. The titles and names are other people's words, as in `report`."""
    s = r.get("settings") or {}
    out = {"at_most": s.get("at_most"), "no_longer_than": s.get("no_longer_than"), "waiting": r.get("waiting"), "oldest_hours": r.get("oldest_waited_hours"),
           "changes": [{k: c.get(k) for k in ("number", "commit", "title", "by", "waited_hours")} for c in r.get("changes") or []],
           "next_open": (r.get("hours") or {}).get("next_open"), "trouble": r.get("trouble")}
    tried, merge = r.get("tried"), (r.get("merge_now") or {}).get("code")
    if r.get("trouble"):
        why, words = "unknown", "what waits could not be worked out"
    elif not r.get("waiting"):
        why, words = "nothing", "nothing waits"
    elif r.get("under_way"):
        why, words = "under_way", f"a release is under way (run {r['under_way']})"
    elif r.get("went_wrong") or r.get("waiting_issue") or (tried and tried.get("held")):
        why, words = "held", "held: a person is asked" + (f" (issue #{r['waiting_issue']})" if r.get("waiting_issue") else "")
    elif tried:
        why, words = "failed", "tried and failed: a person is asked"
    elif merge == batch.OUTSIDE_HOURS:
        when = out["next_open"]
        why, words = "outside_hours", "outside release hours" + (f" until {when[:16].replace('T', ' ')} UTC" if when else "")
    elif (r.get("merge_now") or {}).get("release") and (r.get("gate") or {}).get("says") == "holds":
        why, words = "would_hold", "due, but the gate would hold it: a person is asked"
    elif (r.get("merge_now") or {}).get("release"):
        why, words = "due", "due: the next start asks the gate"
    else:
        why, words = "waiting", "waiting for its batch"
    return {**out, "why": why, "words": words}


def blocked(r: dict) -> str | None:
    """Why what waits must not be sent again by anything but a person, or None. Each is enough on its own: an issue
    for a release that went wrong is open; the gate's waiting issue is open; the work at this head was already tried
    and did not release; the gate would hold it. A person's start goes past all of them."""
    if r.get("went_wrong"):
        return (f"an issue for a release that went wrong is open on this line ({', '.join(r['went_wrong'])}): a person must put it right and "
                "close it first")
    if r.get("waiting_issue"):
        return (f"a release on this line is waiting for a person in issue #{r['waiting_issue']}; a person releases it by hand "
                f"(typing `release`) if it should go")
    tried = r.get("tried")
    if tried:
        how = "the gate held it" if tried["held"] else "it was cancelled" if tried["conclusion"] == "cancelled" else "it did not finish"
        return (f"the batch at this head was already tried, in run {tried['run']}, and {how}. It is tried again only after a new merge; "
                "a person can start the release by hand")
    if (r.get("gate") or {}).get("says") == "holds":
        return ("the gate would hold it for a person, because: " + "; ".join(r["gate"]["why"])
                + ". Tell the person you work with; they release it by hand if it should go")
    return None


def refusal(r: dict) -> str | None:
    """Why `batch` must not start anything now, or None."""
    if r["trouble"]:
        return "what waits could not be worked out, so nobody can say what a batch would send. A person should look"
    if not r["waiting"]:
        return "nothing waits on this line"
    if r["under_way"]:
        return f"run {r['under_way']} of the release workflow is still going; ask again when it has finished"
    held = blocked(r)
    if held:
        return held
    if not r["batch_now"]["release"]:
        return "the first step of the release would only answer wait: " + "; ".join(x["text"] for x in r["batch_now"]["reasons"])
    return None


def main(command: str, line_id: str, as_json: bool, env: dict, run=subprocess.run, opener=urllib.request.urlopen, now=None) -> int:
    from . import decide
    try:
        gh, cfg = connector.connect(env, run)
        found = report(gh, cfg, line_id, now)
    except Refused as e:
        print(str(e), file=sys.stderr)
        return 1
    if command == "waiting":
        print(json.dumps(found, indent=2, default=str) if as_json else render(found), end="" if not as_json else "\n")
        return 0
    print(render(found))
    why = refusal(found)
    inside = env.get("GITHUB_ACTIONS") == "true"         # the access may then be the workflow's own token
    unseen = None if why else unwatched(found, watches(found, cfg), env, inside, gh)
    if why or unseen:
        print(f"Not started: {why}." if why else f"Not started: {unseen}. To start it, {BATCH_WAYS_FORWARD}.", file=sys.stderr)
        return 1
    workflow = found["workflow"]
    token = start_token(env) if inside else None
    try:
        decide.send(review_gate.GitHub(gh.repo, token) if token else gh, f"actions/workflows/{urllib.parse.quote(workflow, safe='')}/dispatches",
                    {"ref": found["branch"], "inputs": {found["release_input"]: release.BATCH_TYPED}}, opener)
    except decide.NotKnown as e:
        print(str(e), file=sys.stderr)           # it may have been started: say only what is known
        return 1
    except decide.Refused as e:
        print(f"Not started: {e}", file=sys.stderr)
        return 1
    print(f"Asked for a batch release of line {line_id}: the workflow {workflow} was started on {found['branch']} with `{release.BATCH_TYPED}` typed, "
          f"carrying the {found['waiting']} change{'s' if found['waiting'] != 1 else ''} above and anything merged meanwhile. The gate judges it as a merge.\n"
          f"Watch it at https://github.com/{gh.repo}/actions/workflows/{urllib.parse.quote(workflow, safe='')}")
    return 0
