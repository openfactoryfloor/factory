"""The release gate's rules: may what has been merged since the last release go out without a person?

This module is the decision alone. It reads nothing and writes nothing: it is handed the gate's settings from the
factory file and the facts of the moment, and answers release, hold or nothing-to-release, with every reason. What
gathers the facts (the last release, what changed since, which actions are open) and what tells a person about a
hold are separate: release.py.

A gate judges everything since the last release on its line, not only the newest merge, because a release sends
all of it.

EVERY UNKNOWN IS A HOLD. No record of the last release, a last release that is not in this history, a list of
changes that could not be worked out or is cut short, a changed file whose name is not a plain path, a level of risk
that names no file or a file that is not among the changes, a list of open actions that could not be read, a fact of
the wrong kind, an error inside the gate itself: each holds. Nothing here can turn "not known" into "release".

THE RULES THAT JUDGE ARE NEVER RELEASED UNATTENDED. A change to the factory file, to the review standard it names,
to the lessons file it names, or to the repository's judge and its files always holds, whatever `hold_when` says: a
merge that loosens the rules must not be judged by the rules it loosened.

A PERSON'S OWN START IS NOT JUDGED. When a person starts a release by hand, that is the approval: the answer is
release, whatever the rules would say. The caller must be sure the start really was a person's (on GitHub, a
`workflow_dispatch` with the word typed); this module takes its word for the event.

The settings, in the factory file (spec/factory-file.md, "The gate"):

    lines:
      - id: api
        feeds: [api/**, migrations/**]
        stations:
          - gate:
              unattended: true
              hold_when:
                - risk: high
                - changed: [migrations/**]
                - changed_release_path: true
                - open_action: release-failed
              release_path: [.github/workflows/deploy.yml, scripts/release/**]
              wait_while: previous_watch_running
"""
from __future__ import annotations

import re

from . import config, judge, risk

RELEASE, HOLD, NOTHING = "release", "hold", "nothing"
WORKFLOW = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.ya?ml")      # a workflow's file name, with no folder
PERSON, MERGE = "person", "merge"
SHA = re.compile(r"[0-9a-f]{40}")
KIND = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
LINE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
INPUT = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,99}")      # the name of a workflow's input
RELEASE_INPUT = "release"        # the release workflow's input a person types into, unless the line names another
WAITS = ("previous_watch_running",)
WORKFLOW_FILES = [".github/workflows/**", ".github/actions/**"]
APART = re.compile(r"\.github/workflows/[A-Za-z0-9][A-Za-z0-9._-]{0,99}\.ya?ml"
                   r"|\.github/actions/[A-Za-z0-9][A-Za-z0-9._-]{0,99}/(?:\*\*|[A-Za-z0-9][A-Za-z0-9._-]{0,99}(?:/[A-Za-z0-9][A-Za-z0-9._-]{0,99}){0,5})")
# Square brackets that could only be meant as a set of characters, as a shell or a .gitignore reads them: a negation,
# a bracket inside brackets, or anything with a range such as 0-9 in it. Here brackets match as themselves, so such a
# pattern would match nothing its writer meant. A plain name in brackets (`[id]`, `[...slug]`) is a real folder's
# name and is fine; a real name with a hyphen between letters or digits (`[user-id]`) is refused too, since it cannot
# be told from a range, and is written with `?` in a bracket's place.
CLASS = re.compile(r"\[(?:[!^][^\]/]*\]|\[\]|\[:|\][^\]/]*\]|[^\]/]*[A-Za-z0-9]-[A-Za-z0-9][^\]/]*\])")
STATUSES = ("added", "removed", "modified", "renamed", "copied", "changed", "unchanged")     # GitHub's, for a changed file
MAX_FILES_NAMED = 40             # files named in one reason; the count is always given in full


UNATTENDED_RELEASE = "unattended.released"     # a release that would have waited for a person, let go by unattended mode
LIFTED = "unattended.lifted"                   # one hold that unattended mode lifted, with its files


class GateError(config.ConfigError):
    """The factory file's `lines` cannot be used. A gate that cannot read its settings must hold, not guess."""


def plain_path(value) -> bool:
    """A path as GitHub gives it: relative, forward slashes, no empty, `.` or `..` part, no control characters, no
    outer spaces, not git's quoted form. Anything else is not a name the rules can be trusted to match."""
    # `judge.one_line` is what a judge's reasons are cut to. A name it would alter (too long, a character that does
    # not print, a run of spaces) could not be matched to the reason given for it, so it is not plain. Nor is a name
    # that a reason could carry without meaning that file: the words that stand for the whole change, or a name that
    # reads as one that was cut (full length, ending in the mark the cut leaves).
    limit = judge.LIMITS["file"]
    return type(value) is str and bool(value) and value == value.strip() and "\\" not in value and not value.startswith('"') \
        and not any(part in ("", ".", "..") for part in value.split("/")) and value == judge.one_line(value, limit) \
        and value != judge.WHOLE_CHANGE and not (len(value) == limit and value.endswith("…"))


def _patterns(value, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise GateError(f"{where} must be a list of path patterns")
    for p in value:
        # A pattern is a plain path with * and ? in it. One that could never match a path (a leading or trailing
        # slash, `./`, `..`, a backslash, outer spaces) would silently hold nothing, so it is refused.
        if not plain_path(p):
            raise GateError(f"{where} has a pattern that could never match a path: {str(p)[:60]!r} (write it like migrations/** or scripts/release.py)")
        if p.startswith("!") or "{" in p or "}" in p or CLASS.search(p):
            raise GateError(f"{where} has a pattern that looks like a list, a set of characters or an exclusion, which patterns here do not have: {p[:200]!r} "
                            "(only *, ** and ? are special; write one pattern for each path, and where the path really has a brace, a leading ! or such "
                            "brackets, put ? in place of that character: app/?user-id?/**)")
        risk.compile_glob(p)
    return list(value)


def _gate(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise GateError(f"{where} must be a mapping with `unattended`")
    unknown = sorted((k for k in value if k not in ("unattended", "hold_when", "release_path", "wait_while", "not_in_release")), key=str)
    if unknown:
        raise GateError(f"{where} has a key it does not know: {unknown[0]}")
    if not isinstance(value.get("unattended"), bool):
        raise GateError(f"{where}.unattended must be true or false")
    gate = {"unattended": value["unattended"], "risk": False, "changed": [], "changed_kept": [], "release_path_holds": False, "open_actions": [],
            "release_path": _patterns(value.get("release_path"), f"{where}.release_path"), "wait_while": None,
            "not_in_release": _patterns(value.get("not_in_release"), f"{where}.not_in_release")}
    for named in gate["not_in_release"]:
        # Each is one workflow's file by its exact name, or one local action: its file, or its folder and all in it.
        # No pattern that could take in more than was meant: `*.yml` reads as narrow and names every workflow, the
        # ones the release calls among them. So a workflow or action added later holds until it is named too.
        if not APART.fullmatch(named):
            raise GateError(f"{where}.not_in_release names workflows and local actions that take no part in a release, one at a time: a "
                            f"workflow by its exact file name (.github/workflows/tests.yml), a local action by its file or as its "
                            f"folder and `/**` (.github/actions/lint/**). Not: {named[:60]}")
    rules = value.get("hold_when") if value.get("hold_when") is not None else []
    if not isinstance(rules, list):
        raise GateError(f"{where}.hold_when must be a list of rules")
    for rule in rules:
        if not isinstance(rule, dict) or len(rule) != 1:
            raise GateError(f"{where}.hold_when: each rule is one key and its value, such as `risk: high`")
        (key, what), = rule.items()
        if key == "risk" and what == "high":
            gate["risk"] = True
        elif key == "changed":
            found = _patterns(what, f"{where}.hold_when.changed")
            if not found:
                raise GateError(f"{where}.hold_when.changed has no paths")
            gate["changed"] += found
        elif key == "changed_unless_removed":
            # As `changed`, for paths where taking a file away is the tidy-up after a release and adding or
            # altering one is the thing a person should see: a file that was only deleted does not hold.
            found = _patterns(what, f"{where}.hold_when.changed_unless_removed")
            if not found:
                raise GateError(f"{where}.hold_when.changed_unless_removed has no paths")
            gate["changed_kept"] += found
        elif key == "changed_release_path" and what is True:
            gate["release_path_holds"] = True
        elif key == "open_action" and isinstance(what, str) and KIND.fullmatch(what):
            gate["open_actions"].append(what)
        else:
            raise GateError(f"{where}.hold_when has a rule it does not know: {str(key)[:40]}: {str(what)[:40]}")
    if gate["release_path"] and not gate["release_path_holds"]:
        raise GateError(f"{where}.release_path is set but `changed_release_path: true` is not among hold_when, so it would do nothing")
    if gate["release_path_holds"] and not gate["release_path"]:
        raise GateError(f"{where}: `changed_release_path: true` needs `release_path`, the paths of the release's own machinery; without it the rule would hold nothing")
    wait = value.get("wait_while")
    if wait is not None:
        if wait not in WAITS:
            raise GateError(f"{where}.wait_while must be one of: {', '.join(WAITS)}")
        gate["wait_while"] = wait
    return gate


def lines(cfg: dict) -> list[dict]:
    """The factory file's lines: [{"id", "feeds", "gate": {...} or None, "workflow", "watch", "release_input", "batch"}]. Raises GateError if `lines` is there but
    cannot be used. A line with no gate station has `gate: None`, and `decide` holds everything on it. `batch` is the
    line's batch settings (config.batch, docs/BATCHING.md), or None when it releases on every merge.

    A key or a station that looks like a slip (`Gate`, `gates`, `gate` beside `stations`) is refused, not passed
    over: a gate that is not read would hold nothing."""
    raw = (cfg.get("raw") or {}).get("lines")
    if raw is None:
        return []
    for name in rule_files(cfg, checked=False):
        if not plain_path(name):
            raise GateError(f"the review station names a file the release gate could not match to a changed file: {str(name)[:80]!r} (write it as a plain path, such as docs/REVIEW_STANDARD.md)")
    if not isinstance(raw, list):
        raise GateError("lines must be a list")
    out, seen = [], set()
    for line in raw:
        if not isinstance(line, dict) or not isinstance(line.get("id"), str) or not LINE_ID.fullmatch(line["id"]):
            raise GateError("every line needs an `id` of letters, digits, - and _")
        ident = line["id"]
        if ident in seen:
            raise GateError(f"two lines are called {ident}")
        seen.add(ident)
        unknown = sorted((k for k in line if k not in ("id", "feeds", "adapter", "stations", "workflow", "watch", "release_input", "batch")), key=str)
        if unknown:
            raise GateError(f"line {ident} has a key it does not know: {str(unknown[0])[:40]}" + (" (a gate goes under `stations`)" if "gate" in str(unknown[0]).lower() or unknown[0] == "station" else ""))
        workflow = line.get("workflow")
        if workflow is not None and not (isinstance(workflow, str) and WORKFLOW.fullmatch(workflow)):
            raise GateError(f"line {ident}: `workflow` is the file name of the workflow that releases the line, such as release.yml")
        apart = line.get("watch")
        if apart is not None and not (isinstance(apart, str) and WORKFLOW.fullmatch(apart) and workflow and apart != workflow):
            raise GateError(f"line {ident}: `watch` is the file name of the workflow the watch runs in when that is not the release workflow, "
                            "such as release-watch.yml; the line must name its `workflow` too")
        typed = line.get("release_input")
        if typed is not None and not (isinstance(typed, str) and INPUT.fullmatch(typed) and workflow):
            raise GateError(f"line {ident}: `release_input` is the name of the release workflow's input that a person types the word into, "
                            f"such as {RELEASE_INPUT}; the line must name its `workflow` too")
        try:
            batch = config.batch(line["batch"], f"line {ident} batch") if "batch" in line else None
        except config.ConfigError as e:
            raise GateError(str(e)) from e
        feeds = _patterns(line.get("feeds"), f"line {ident} feeds")
        if not feeds:
            raise GateError(f"line {ident} has no `feeds`: nothing would ever be on it")
        stations = line.get("stations") if line.get("stations") is not None else []
        if not isinstance(stations, list):
            raise GateError(f"line {ident} stations must be a list")
        gates = []
        for station in stations:
            if isinstance(station, str):
                name, settings = station, None
            elif isinstance(station, dict) and len(station) == 1 and isinstance(next(iter(station)), str):
                (name, settings), = station.items()
            else:
                raise GateError(f"line {ident}: each station is a name, or one name with its settings")
            if name == "gate":
                if settings is None:
                    raise GateError(f"line {ident}: a gate needs settings (`unattended` at least)")
                gates.append(settings)
            elif name.strip().lower().rstrip("s") == "gate":
                raise GateError(f"line {ident}: a station is called {name!r}; the gate is written `gate`")
            elif isinstance(settings, dict) and any(k in settings for k in ("unattended", "hold_when", "release_path", "wait_while")):
                raise GateError(f"line {ident}: station {name!r} has a gate's settings; they go under `gate`")
        if len(gates) > 1:
            raise GateError(f"line {ident} has more than one gate")
        out.append({"id": ident, "feeds": feeds, "gate": _gate(gates[0], f"line {ident} gate") if gates else None, "workflow": workflow, "watch": apart,
                    "release_input": typed or RELEASE_INPUT, "batch": batch})
    return out


def names(f) -> list[str] | None:
    """Both names of a changed file, as GitHub gives them: a rename is judged where it left and where it arrived.
    None when the entry cannot be trusted: a `status` that is not one of GitHub's, no plain `filename`, a
    `previous_filename` that is not a plain path, or a rename with no old name."""
    if type(f) is not dict or not plain_path(f.get("filename")) or type(f.get("status")) is not str or f["status"] not in STATUSES:
        return None
    old = f.get("previous_filename")
    if old is None:
        return None if f["status"] == "renamed" else [f["filename"]]
    if not plain_path(old):
        return None
    return list(dict.fromkeys((f["filename"], old)))


def _reason(code: str, text: str, files=()) -> dict:
    files = list(dict.fromkeys(files))
    return {"code": code, "text": text, "files": files[:MAX_FILES_NAMED], "files_in_all": len(files)}


def _answer(outcome: str, reasons: list[dict], carries: int | None = None) -> dict:
    return {"outcome": outcome, "release": outcome == RELEASE, "reasons": reasons, "carries": carries, "unattended": False}


def held(code: str, text: str) -> dict:
    """A hold for a reason found outside the rules (release.py: the previous release's watch has not finished)."""
    return _answer(HOLD, [_reason(code, text)])


def rule_files(cfg: dict, checked: bool = True) -> list:
    """The files that are the rules themselves: the factory file, the review standard, the lessons file when one is
    named, the judge and its files.
    With `checked`, raises ValueError if one is named in a way that could not be matched to a changed file."""
    review = cfg.get("review") or {}
    named = review.get("judge") or {}
    lessons = config.lessons_file(cfg)
    found = [config.FILE, *([review["standard"]] if review.get("standard") is not None else []),
             *([lessons] if lessons is not None else []),
             *([named["run"]] if named.get("run") is not None else []), *(named.get("with") or [])]
    if checked and not all(plain_path(f) for f in found):
        raise ValueError("a rule file is not named as a plain path")
    return found


def risk_reasons(tier) -> list[dict] | None:
    """A level of care's reasons, checked: None when it is not of the shape `risk.classify` and the judge give."""
    if not isinstance(tier, dict) or tier.get("review") not in (risk.NONE, risk.CODE, risk.HIGH) or not isinstance(tier.get("reasons"), list):
        return None
    for r in tier["reasons"]:
        if type(r) is not dict or type(r.get("area")) is not str or not r["area"] or type(r.get("file")) is not str:
            return None
    return tier["reasons"]


# The holds that are there to ask a person's judgement. Unattended mode (docs/UNATTENDED.md) lifts these, and only
# these. Every hold that means "this cannot be told" or "something has already gone wrong" stands, mode or not: the
# rules themselves changed, a workflow changed, a level of risk that cannot be placed, an open went-wrong issue,
# no record of the last release, a list of changes cut short, the repository's switch, and the rest.
JUDGEMENT = ("unattended.off", "changed.path", "changed.release_path", "risk.high")


def holds(line: dict, cfg: dict, files: list[dict], tier: dict | None = None, workflow: str | None = None) -> list[dict]:
    """Every rule about what changed that matches. `files` have all passed `names`. `tier` is the level of care
    already worked out for these same files (by the repository's judge); without it the factory file's lists are used.

    A reason for high risk holds when its file feeds this line, and also when its file is not one of the changed
    files at all (a judge that failed names no file): what cannot be placed is not assumed to be elsewhere."""
    return _plain(_all_holds(line, cfg, files, tier, workflow))


def split_holds(line: dict, cfg: dict, files: list[dict], tier: dict | None = None, workflow: str | None = None) -> tuple[list[dict], list[dict]]:
    """`holds`, in two: (those that stand in unattended mode, those that are there for a person's judgement)."""
    found = _all_holds(line, cfg, files, tier, workflow)
    return _plain([r for r in found if not r.get("judgement")]), _plain([r for r in found if r.get("judgement")])


def _all_holds(line: dict, cfg: dict, files: list[dict], tier: dict | None = None, workflow: str | None = None,
               accepted: str | None = None) -> list[dict]:
    gate, reasons = line["gate"], []
    every = list(dict.fromkeys(n for f in files for n in names(f)))
    fed = {n for f in files if any(risk.first_match(n, line["feeds"]) for n in names(f)) for n in names(f)}
    # `accepted`: the lessons file, when every change to it since the last release was the exact case the review
    # gate let through with no person (release.lessons_accepted, lessons.merge_when_clean). Then it alone neither
    # holds as a rule nor counts as high risk. Every other rule file, and every other reason, stands.
    rules = [n for n in every if n in rule_files(cfg) and n != accepted]
    if rules:
        reasons.append(_reason("changed.rules", "the rules that judge changes were themselves changed", rules))
    # When the gate runs in a workflow (the caller says which), a change to any workflow or local action holds,
    # whether or not the factory file lists it under `release_path`, unless the gate names it as taking no part in
    # a release (below). The release workflow is the release
    # itself, and it may call the others. This is also what makes the record of the last release sound: a release
    # goes out unattended only when every workflow file not so named is the same at the last release as at this one, so the run
    # that is taken for the last release ran workflow files that are on the releasing branch now, and reviewed.
    # A repository may name workflows that take no part in a release (the one that runs the tests, one that publishes
    # a site): a change to those does not hold. The release workflow itself and the line's watch workflow always do,
    # whatever is named: the first is what the record of the last release rests on.
    if workflow is not None:
        own = {workflow, ".github/workflows/" + line["watch"]} if line.get("watch") else {workflow}
        apart = gate.get("not_in_release") or []
        hit = [n for n in every if n in own or (risk.first_match(n, WORKFLOW_FILES) and not risk.first_match(n, apart))]
        if hit:
            reasons.append(_reason("changed.workflow", "a workflow (the release's own, or one it could call) was changed", hit))
    if gate["release_path_holds"]:
        hit = [n for n in every if risk.first_match(n, gate["release_path"])]
        if hit:
            reasons.append(_judgement(_reason("changed.release_path", "the release's own machinery changed", hit)))
    if gate["changed"]:
        hit = [n for n in every if risk.first_match(n, gate["changed"])]
        if hit:
            reasons.append(_judgement(_reason("changed.path", "a path that always waits for a person changed", hit)))
    if gate.get("changed_kept"):
        # A rename is not a removal: it is judged under both its names, as everywhere.
        hit = list(dict.fromkeys(n for f in files if f.get("status") != "removed" for n in names(f) if risk.first_match(n, gate["changed_kept"])))
        if hit:
            reasons.append(_judgement(_reason("changed.path", "a path that always waits for a person changed", hit)))
    # A level of risk that was handed over is looked at on every gate, for what cannot be placed: a judge that failed
    # must hold a line whether or not that line's rules mention risk. What can be placed holds only under `risk: high`.
    # Where the factory file names a judge, the lists are not what decides the level, so they are not used here
    # either: with no level handed over, the risk is not known, on any gate (a judge that failed would go unseen).
    if tier is None and (cfg.get("review") or {}).get("judge"):
        return reasons + [_reason("risk.unknown", "the repository's judge decides the level of risk, and its answer was not handed over")]
    found = tier if tier is not None else risk.classify(files, cfg) if gate["risk"] else None
    if found is not None and accepted and isinstance(found.get("reasons"), list):
        kept = [r for r in found["reasons"] if not (isinstance(r, dict) and r.get("file") == accepted and r.get("rule") == risk.LESSONS_RULE)]
        if len(kept) != len(found["reasons"]):
            found = {**found, "reasons": kept, "review": found["review"] if kept else risk.CODE}
    if found is not None:
        given = risk_reasons(found)
        if given is None:
            return reasons + [_reason("risk.unknown", "the level of risk could not be worked out")]
        # Two kinds: a high-risk file that feeds this line under `risk: high` (a person's judgement), and a reason
        # that cannot be placed at all (a file that is not among the changes, or no area named), which stands.
        # An area with any reason that cannot be placed stands whole.
        by_area: dict[str, list[str]] = {}
        unplaced: set[str] = set()
        for r in given:
            if r["file"] not in every or (gate["risk"] and r["file"] in fed):
                by_area.setdefault(r["area"], []).append(r["file"])
                if r["file"] not in every:
                    unplaced.add(r["area"])
        if found["review"] == risk.HIGH and not given:
            by_area["no area was named"] = []
            unplaced.add("no area was named")
        for area, hit in by_area.items():
            reason = _reason("risk.high", f"high risk: {area}", hit)
            reasons.append(reason if area in unplaced else _judgement(reason))
    return reasons


def _judgement(reason: dict) -> dict:
    """Marks a hold as one that is there for a person's judgement (JUDGEMENT): unattended mode lifts it."""
    return {**reason, "judgement": True}


def _plain(reasons: list[dict]) -> list[dict]:
    """Reasons as the answer gives them, without the working mark."""
    return [{k: v for k, v in r.items() if k != "judgement"} for r in reasons]


def decide(line: dict, cfg: dict, facts: dict, tier: dict | None = None) -> dict:
    """The gate's answer for one line. An error inside it is a hold, not an exception (only what stops a program on
    purpose, such as an interrupt, passes through). `line` comes from `lines`, and `cfg` from `config.parse`.

    `facts`:
      event            "person" (a person started this release by hand) or "merge"
      switched_off     True when the repository's switch for unattended releases is off
      last             the commit of the last release on this line (40 hex characters), or None when not known
      last_is_ancestor whether that commit is in the history being released; None when it could not be told
      files            everything changed since `last`, as GitHub lists files; None when it could not be worked out
      truncated        True when that list is known to be cut short
      open_actions     the kinds of action.needed now open; None when they could not be read
      workflow         (optional) the path of the workflow the release runs in; a change to it, or to any file under
                       .github/workflows/ or .github/actions/, then holds unless the gate's `not_in_release` names it

    Returns {"outcome": release|hold|nothing, "release": bool, "reasons": [{code, text, files, files_in_all}],
    "carries": how many changed files feed this line, or None when the gate stopped before counting}. `nothing` means nothing since the last release feeds this
    line and no rule holds: there is no release to make."""
    try:
        return _decide(line, cfg, facts, tier)
    except Exception as e:  # noqa: BLE001  whatever went wrong, the answer is not "release"
        return _answer(HOLD, [_reason("gate.failed", f"the gate itself failed ({type(e).__name__}); this is a fault to report")])


def _decide(line: dict, cfg: dict, facts: dict, tier: dict | None) -> dict:
    if type(facts) is not dict:
        return _answer(HOLD, [_reason("facts.unreadable", "the facts of this release could not be read")])
    event = facts.get("event")
    if type(event) is not str:
        return _answer(HOLD, [_reason("event.unknown", "this was started by something the gate does not know")])
    if type(cfg) is not dict or "review" not in cfg or type(cfg.get("risk")) is not list:
        raise ValueError("the settings are not what config.parse gives")
    if event == PERSON:
        return _answer(RELEASE, [_reason("person.started", "a person started this release by hand")])
    if event != MERGE:
        return _answer(HOLD, [_reason("event.unknown", "this was started by something the gate does not know")])
    if facts.get("switched_off") is not False:
        return _answer(HOLD, [_reason("switch.off", "unattended releases are switched off for this repository")])
    gate = line["gate"]
    if gate is None:
        return _answer(HOLD, [_reason("gate.none", "this line has no gate in the factory file, so nothing on it is released unattended")])
    mode = cfg.get("unattended")
    lifted = []                      # holds there only for a person's judgement, which unattended mode lifts
    if gate["unattended"] is not True:
        off = _reason("unattended.off", "every release on this line waits for a person")
        if not mode:
            return _answer(HOLD, [off])
        lifted.append(off)
    last = facts.get("last")
    if type(last) is not str or not SHA.fullmatch(last):
        return _answer(HOLD, [_reason("last.unknown", "there is no record of the last release on this line; release once by hand")])
    if facts.get("last_is_ancestor") is not True:
        return _answer(HOLD, [_reason("last.not_in_history", "the last release is not in the history being released")])
    opened = facts.get("open_actions")
    if type(opened) is not list or not all(type(k) is str for k in opened):
        return _answer(HOLD, [_reason("actions.unknown", "the open actions could not be read")])
    blocking = [_reason("action.open", f"an earlier problem is still open: {k}") for k in gate["open_actions"] if k in opened]
    files = facts.get("files")
    if type(files) is not list or facts.get("truncated") is not False or not all(names(f) for f in files):
        return _answer(HOLD, blocking + [_reason("changes.unknown", "what changed since the last release could not be worked out in full")])
    if tier is not None and risk_reasons(tier) is None:
        return _answer(HOLD, blocking + [_reason("risk.unknown", "the level of risk could not be worked out")])
    carries = len([f for f in files if any(risk.first_match(n, line["feeds"]) for n in names(f))])
    workflow = facts.get("workflow")
    if workflow is not None and not plain_path(workflow):
        raise ValueError("the release workflow is not named as a plain path")
    # An open problem holds whatever changed. But the person who then decides whether to release by hand is told
    # everything that would have held it anyway: that the held changes touch the release's own scripts, say.
    accepted = config.lessons_file(cfg) if facts.get("lessons_accepted") is True and config.lessons_merge_when_clean(cfg) else None
    found = _all_holds(line, cfg, files, tier, workflow, accepted)
    kept, judged = _plain([r for r in found if not r.get("judgement")]), _plain([r for r in found if r.get("judgement")])
    if not mode:
        found = blocking + _plain(found)
        if found:
            return _answer(HOLD, found, carries)
    else:
        lifted += judged
        if blocking or kept:
            # Held for what the mode never lifts. The person who looks is told what else would have held it too.
            return _answer(HOLD, blocking + kept + [_reason(r["code"], f"{r['text']} (this alone would not hold it: unattended mode is on)", r["files"])
                                                    for r in lifted], carries)
    if not carries and lifted:
        # Nothing feeds this line, but a judgement rule matched (the release's own scripts changed, say, or the line
        # waits for a person). Without the mode that holds, and a person hears of it now; the mode is not quieter.
        return _answer(HOLD, lifted, 0)
    if not carries:
        return _answer(NOTHING, [_reason("nothing.to_release", "nothing merged since the last release is on this line")], 0)
    if lifted:
        why = "; ".join(r["text"] for r in lifted)
        answer = _answer(RELEASE, [_reason(UNATTENDED_RELEASE, f"released without a person: unattended mode is on; without it this would have been held because {why}")]
                         + [_reason(LIFTED, f"not held, because unattended mode is on: {r['text']}", r["files"]) for r in lifted], carries)
        return {**answer, "unattended": True}
    return _answer(RELEASE, [_reason("rules.passed", "no rule holds what has been merged since the last release")], carries)
