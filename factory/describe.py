"""The factory describes itself: its shape, from the factory file, as plain data.

    What comes in        the hoppers, and the bin that work lands in when the line could not sort it
    The front door       the stations every change passes before it may merge (the factory file's `intake`)
    The lines            each release line: what feeds it, its stations in order, its gate and the gate's rules
    Who is told          the people named for when something needs a person

This is the first of the three questions the API answers (docs/API.md): what are you? It reads only the factory
file. It asks GitHub nothing, so it is the same answer until the file changes. The other two (what is your state,
what has happened) are worked out from GitHub by status.py and events.py.

WHOSE WORDS. Everything here is the factory file's own: ids, labels, paths and reasons written by people who may
change the repository's rules. A part of the file that cannot be used is described by the error it raised, in the
factory's words, and the rest is still described.

    python3 -m factory.describe            (GITHUB_REPOSITORY and GITHUB_TOKEN set, as for the status report)
"""
from __future__ import annotations

import json
import os
import sys

from . import config, hoppers, release_gate, review_gate

VERSION = 1                      # of this description's layout; a reader checks it before drawing anything
REVIEW = "independent-review"
CHECKS = "checks"


def _words(value, limit: int = 300) -> str:
    return " ".join(str(value).split())[:limit]


def _list(value, limit: int = 50) -> list[str]:
    return [_words(v, 200) for v in value[:limit] if isinstance(v, str)] if isinstance(value, list) else []


def front_door(cfg: dict) -> list[dict]:
    """The intake stations in order. Each has `id`, `kind` (checks, review, or other) and what it asks for."""
    out = []
    for station in (cfg.get("raw") or {}).get("intake") or []:
        if not isinstance(station, dict):
            continue
        uses = station.get("uses")
        item = {"id": _words(station.get("station") or uses or "station", 60),
                "kind": "checks" if uses == CHECKS else "review" if uses == REVIEW else "other"}
        if uses == CHECKS:
            item["requires"] = _list(station.get("require"))
        elif uses == REVIEW:
            automatic = station.get("automatic") if isinstance(station.get("automatic"), dict) else None
            item.update(standard=_words(station.get("standard") or "", 200) or None,
                        skipped_when_only=_list(station.get("skip_when_only")),
                        judged_by_the_repository=isinstance(station.get("judge"), dict),
                        automatic_reviewer=bool(automatic),
                        automatic_passes=_list((automatic or {}).get("passes")) or (["code"] if automatic else []))
        out.append(item)
    return out


def gate_rules(gate: dict | None, lessons: bool = False) -> dict | None:
    """A line's gate, as what it does: may it release without a person, and what makes it wait for one. `lessons`:
    the factory file names a lessons file, which is one of the rules too."""
    if gate is None:
        return None
    holds = []
    if gate.get("risk"):
        holds.append({"when": "risk", "text": "a high-risk change is in the release"})
    if gate.get("changed"):
        holds.append({"when": "changed", "text": "one of these paths changed", "paths": list(gate["changed"])})
    if gate.get("changed_kept"):
        holds.append({"when": "changed_unless_removed", "text": "a file on one of these paths was added or altered (a file only deleted does not count)",
                      "paths": list(gate["changed_kept"])})
    if gate.get("release_path_holds"):
        holds.append({"when": "release_path", "text": "the release's own machinery changed", "paths": list(gate.get("release_path") or [])})
    for kind in gate.get("open_actions") or []:
        holds.append({"when": "open_action", "text": f"an alert of kind {kind} is open", "kind": kind})
    # What holds whatever the settings say (docs/RELEASE_GATE.md): said here so that a picture of the gate is whole.
    always = ["the factory file, the review standard, the lessons file or the repository's judge changed" if lessons
              else "the factory file, the review standard or the repository's judge changed",
              "a workflow changed that is not named as taking no part in a release",
              "anything the gate could not work out"]
    return {"unattended": bool(gate.get("unattended")), "holds_when": holds, "always_holds_when": always,
            "not_in_release": list(gate.get("not_in_release") or [])}


def lines(cfg: dict) -> tuple[list[dict], str | None]:
    """(the release lines, why they could not be read or None). Stations are in the order the file gives them."""
    raw = (cfg.get("raw") or {}).get("lines")
    if raw is None:
        return [], None
    try:
        parsed = {ln["id"]: ln for ln in release_gate.lines(cfg)}
    except release_gate.GateError as e:
        return [], _words(e)
    out = []
    for line in raw:
        known = parsed[line["id"]]
        stations = []
        for station in line.get("stations") or []:
            name = station if isinstance(station, str) else next(iter(station))
            stations.append({"id": _words(name, 60), "kind": "gate", "gate": gate_rules(known["gate"], bool(config.lessons_file(cfg)))} if name == "gate"
                            else {"id": _words(name, 60), "kind": "station"})
        out.append({"id": line["id"], "feeds": list(known["feeds"]), "stations": stations, "workflow": known.get("workflow"),
                    "watch": known.get("watch"), "has_gate": known["gate"] is not None,
                    # A line with no gate never releases unattended: every release on it is started by a person.
                    "unattended": bool((known["gate"] or {}).get("unattended"))})
    return out, None


def coming_in(cfg: dict) -> tuple[dict | None, str | None]:
    """(hoppers, bin and the builder's settings, or None when the file names none; why they could not be read)."""
    try:
        wanted = hoppers.settings(cfg)
    except hoppers.HopperError as e:
        return None, _words(e)
    if not wanted:
        return None, None
    return {"hoppers": [{"id": h["id"], "label": h["label"], "pick_up": h.get("pick_up", "person"), "takes_leftovers": bool(h.get("leftovers")),
                         **({"unattended": True} if h.get("unattended") else {})}
                        for h in wanted["hoppers"]],
            "bin": wanted["bin"], "builder": wanted.get("builder")}, None


def describe(cfg: dict, project: str) -> dict:
    """The factory's shape. `project` is OWNER/REPO, as the caller knows it: the description names what it is of."""
    raw = cfg.get("raw") or {}
    the_lines, lines_error = lines(cfg)
    incoming, incoming_error = coming_in(cfg)
    people = raw.get("people") if isinstance(raw.get("people"), dict) else {}
    mode = cfg.get("unattended") if isinstance(cfg.get("unattended"), dict) else None
    return {"version": VERSION, "project": project, "factory": _words(raw.get("factory") or "", 80) or None,
            # Unattended mode (docs/UNATTENDED.md): on while this is not None. Who acknowledged it, and when.
            "unattended": {"acknowledged_by": _words(mode["acknowledged_by"], 40), "acknowledged_on": _words(mode["acknowledged_on"], 10)} if mode else None,
            "branch": _words(raw.get("branch") or "", 100) or None,
            "merge": cfg.get("merge") if cfg.get("merge") in config.MERGE else None,      # how the app merges, when the file says
            # v0.138.0 (the floor's Project settings section): which changes merge by themselves, when the file says
            "merge_by_itself": config.merge_by_itself(cfg),      # everything, ordinary or nothing (the default)
            "front_door": front_door(cfg),
            "risk_areas": [{"area": _words(a.get("area"), 80), "why": _words(a.get("why"))} for a in cfg.get("risk") or [] if isinstance(a, dict)],
            "lines": the_lines, "lines_error": lines_error,
            "hoppers": (incoming or {}).get("hoppers") or [], "bin": (incoming or {}).get("bin"),
            "builder": (incoming or {}).get("builder"), "hoppers_error": incoming_error,
            "told_when_a_person_is_needed": _list(people.get("action_needed"))}


def main(argv: list[str] | None = None) -> int:
    repo, token = os.environ.get("GITHUB_REPOSITORY") or "", os.environ.get("GITHUB_TOKEN") or ""
    if "/" not in repo or not token:
        print("Set GITHUB_REPOSITORY (OWNER/REPO) and GITHUB_TOKEN (a token that can read it).", file=sys.stderr)
        return 2
    gh = review_gate.GitHub(repo, token)
    try:
        cfg = config.parse(gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json").decode("utf-8", "replace"))
    except config.ConfigError as e:
        print(str(e), file=sys.stderr)
        return 2
    json.dump(describe(cfg, repo), sys.stdout, indent=2)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
