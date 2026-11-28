"""The release gate's rules: may what has been merged since the last release go out without a person?

This module is the decision alone. It reads nothing and writes nothing: it is handed the gate's settings from the
factory file and the facts of the moment, and answers release, hold or nothing-to-release, with every reason. What
gathers the facts (the last release, what changed since, which actions are open) and what tells a person about a
hold are separate, and not built yet.

A gate judges everything since the last release on its line, not only the newest merge, because a release sends
all of it.

EVERY UNKNOWN IS A HOLD. No record of the last release, a last release that is not in this history, a list of
changes that could not be worked out or is cut short, a list of open actions that could not be read, a fact of the
wrong kind: each holds. Nothing here can turn "not known" into "release".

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

from . import config, risk

RELEASE, HOLD, NOTHING = "release", "hold", "nothing"
PERSON, MERGE = "person", "merge"
SHA = re.compile(r"[0-9a-f]{40}")
KIND = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
LINE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")
WAITS = ("previous_watch_running",)
MAX_FILES_NAMED = 40             # files named in one reason; the count is always given in full


class GateError(config.ConfigError):
    """The factory file's `lines` cannot be used. A gate that cannot read its settings must hold, not guess."""


def _patterns(value, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(p, str) and p for p in value):
        raise GateError(f"{where} must be a list of path patterns")
    for p in value:
        risk.compile_glob(p)
    return list(value)


def _gate(value, where: str) -> dict:
    if not isinstance(value, dict):
        raise GateError(f"{where} must be a mapping with `unattended`")
    unknown = sorted((k for k in value if k not in ("unattended", "hold_when", "release_path", "wait_while")), key=str)
    if unknown:
        raise GateError(f"{where} has a key it does not know: {unknown[0]}")
    if not isinstance(value.get("unattended"), bool):
        raise GateError(f"{where}.unattended must be true or false")
    gate = {"unattended": value["unattended"], "risk": False, "changed": [], "release_path_holds": False, "open_actions": [],
            "release_path": _patterns(value.get("release_path"), f"{where}.release_path"), "wait_while": None}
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
        elif key == "changed_release_path" and what is True:
            gate["release_path_holds"] = True
        elif key == "open_action" and isinstance(what, str) and KIND.fullmatch(what):
            gate["open_actions"].append(what)
        else:
            raise GateError(f"{where}.hold_when has a rule it does not know: {str(key)[:40]}: {str(what)[:40]}")
    if gate["release_path"] and not gate["release_path_holds"]:
        raise GateError(f"{where}.release_path is set but `changed_release_path: true` is not among hold_when, so it would do nothing")
    wait = value.get("wait_while")
    if wait is not None:
        if wait not in WAITS:
            raise GateError(f"{where}.wait_while must be one of: {', '.join(WAITS)}")
        gate["wait_while"] = wait
    return gate


def lines(cfg: dict) -> list[dict]:
    """The factory file's lines that have a gate: [{"id", "feeds", "gate": {...}}]. Raises GateError if `lines` is
    there but cannot be used. A line with no gate station is left out: nothing here decides for it."""
    raw = (cfg.get("raw") or {}).get("lines")
    if raw is None:
        return []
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
        feeds = _patterns(line.get("feeds"), f"line {ident} feeds")
        if not feeds:
            raise GateError(f"line {ident} has no `feeds`: nothing would ever be on it")
        stations = line.get("stations") if line.get("stations") is not None else []
        if not isinstance(stations, list):
            raise GateError(f"line {ident} stations must be a list")
        gates = [s["gate"] for s in stations if isinstance(s, dict) and "gate" in s]
        if any(s == "gate" for s in stations):
            raise GateError(f"line {ident}: a gate needs settings (`unattended` at least)")
        if len(gates) > 1:
            raise GateError(f"line {ident} has more than one gate")
        if gates:
            out.append({"id": ident, "feeds": feeds, "gate": _gate(gates[0], f"line {ident} gate")})
    return out


def names(f) -> list[str]:
    """Both names of a changed file: a rename is judged where it left and where it arrived."""
    if not isinstance(f, dict):
        return []
    return list(dict.fromkeys(n for n in (f.get("filename"), f.get("previous_filename")) if isinstance(n, str) and n))


def _reason(code: str, text: str, files=()) -> dict:
    files = list(dict.fromkeys(files))
    return {"code": code, "text": text, "files": files[:MAX_FILES_NAMED], "files_in_all": len(files)}


def _answer(outcome: str, reasons: list[dict], carries: int = 0) -> dict:
    return {"outcome": outcome, "release": outcome == RELEASE, "reasons": reasons, "carries": carries}


def holds(line: dict, cfg: dict, files: list[dict], tier: dict | None = None) -> list[dict]:
    """Every `hold_when` rule about what changed that matches. `tier` is the level of care already worked out for
    these files (by the repository's judge); without it the factory file's own lists are used."""
    gate, reasons = line["gate"], []
    every = [n for f in files for n in names(f)]
    fed = {n for f in files if any(risk.first_match(n, line["feeds"]) for n in names(f)) for n in names(f)}
    if gate["release_path_holds"]:
        hit = [n for n in every if n == config.FILE or risk.first_match(n, gate["release_path"])]
        if hit:
            reasons.append(_reason("changed.release_path", "the release's own machinery, or the factory file, changed", hit))
    if gate["changed"]:
        hit = [n for n in every if risk.first_match(n, gate["changed"])]
        if hit:
            reasons.append(_reason("changed.path", "a path that always waits for a person changed", hit))
    if gate["risk"]:
        found = tier if tier is not None else risk.classify(files, cfg)
        by_area: dict[str, list[str]] = {}
        for r in found.get("reasons") or []:
            if isinstance(r, dict) and r.get("file") in fed:
                by_area.setdefault(str(r.get("area") or "high risk"), []).append(r["file"])
        for area, hit in by_area.items():
            reasons.append(_reason("risk.high", f"high risk: {area}", hit))
    return reasons


def decide(line: dict, cfg: dict, facts: dict, tier: dict | None = None) -> dict:
    """The gate's answer for one line.

    `facts`:
      event            "person" (a person started this release by hand) or "merge"
      switched_off     True when the repository's switch for unattended releases is off
      last             the commit of the last release on this line (40 hex characters), or None when not known
      last_is_ancestor whether that commit is in the history being released; None when it could not be told
      files            everything changed since `last`, as GitHub lists files; None when it could not be worked out
      truncated        True when that list is known to be cut short
      open_actions     the kinds of action.needed now open; None when they could not be read

    Returns {"outcome": release|hold|nothing, "release": bool, "reasons": [{code, text, files, files_in_all}],
    "carries": how many changed files feed this line}. `nothing` means nothing since the last release feeds this
    line and no rule holds: there is no release to make."""
    gate = line["gate"]
    if not isinstance(facts, dict):
        return _answer(HOLD, [_reason("facts.unreadable", "the facts of this release could not be read")])
    event = facts.get("event")
    if event == PERSON:
        return _answer(RELEASE, [_reason("person.started", "a person started this release by hand")])
    if event != MERGE:
        return _answer(HOLD, [_reason("event.unknown", "this was started by something the gate does not know")])
    if facts.get("switched_off") is not False:
        return _answer(HOLD, [_reason("switch.off", "unattended releases are switched off for this repository")])
    if not gate["unattended"]:
        return _answer(HOLD, [_reason("unattended.off", "every release on this line waits for a person")])
    last = facts.get("last")
    if not isinstance(last, str) or not SHA.fullmatch(last):
        return _answer(HOLD, [_reason("last.unknown", "there is no record of the last release on this line; release once by hand")])
    if facts.get("last_is_ancestor") is not True:
        return _answer(HOLD, [_reason("last.not_in_history", "the last release is not in the history being released")])
    opened = facts.get("open_actions")
    if not isinstance(opened, list) or not all(isinstance(k, str) for k in opened):
        return _answer(HOLD, [_reason("actions.unknown", "the open actions could not be read")])
    blocking = [k for k in gate["open_actions"] if k in opened]
    if blocking:
        return _answer(HOLD, [_reason("action.open", f"an earlier problem is still open: {k}") for k in blocking])
    files = facts.get("files")
    if not isinstance(files, list) or facts.get("truncated") is not False or not all(names(f) for f in files):
        return _answer(HOLD, [_reason("changes.unknown", "what changed since the last release could not be worked out in full")])
    if tier is not None and not (isinstance(tier, dict) and isinstance(tier.get("reasons"), list)):
        return _answer(HOLD, [_reason("risk.unknown", "the level of risk could not be worked out")])
    carries = len([f for f in files if any(risk.first_match(n, line["feeds"]) for n in names(f))])
    found = holds(line, cfg, files, tier)
    if found:
        return _answer(HOLD, found, carries)
    if not carries:
        return _answer(NOTHING, [_reason("nothing.to_release", "nothing merged since the last release is on this line")])
    return _answer(RELEASE, [_reason("rules.passed", "no rule holds what has been merged since the last release")], carries)
