"""Reads a building's `factory.yml` (spec/factory-file.md) and checks the parts the engine uses.

Only the parts that code in this package reads are checked. Keys the engine does not use yet are kept as they are.
"""
from __future__ import annotations

import datetime
import re

import yaml

FILE = "factory.yml"
SPEC_PREFIX = "factory/0."
REVIEW = "independent-review"
BOT_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\[bot\]")
AUTOMATIC_LEVELS = ("code", "high")      # the levels an automatic reviewer's pass can be allowed to count for
MERGE = ("commit", "squash", "rebase")   # how the app merges a change for a person, when the file says (`merge:`)
# Unattended mode (docs/UNATTENDED.md): people out of the loop. The key says "dangerously" on purpose, and the
# acknowledgement is this sentence and no other. The file is refused if it is not given word for word.
UNATTENDED = "dangerously_unattended"
ACKNOWLEDGEMENT = ("I understand that changes will be merged and released with no person checking them, "
                   "and I accept the consequences.")
PERSON_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")     # a GitHub account a person holds: a bot's ends [bot]
UNATTENDED_DOC = "docs/UNATTENDED.md"
EARLIEST_ACKNOWLEDGEMENT = "2026-12-01"   # no earlier day can be a real acknowledgement: the mode did not exist


class ConfigError(ValueError):
    """The factory file is missing or cannot be used. The message is one plain sentence."""


def _strings(value, where: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, str) and v for v in value):
        raise ConfigError(f"{where} must be a list of paths")
    return value


def _automatic(value, where: str) -> dict | None:
    """The review station's `automatic` reviewer: {"account", "passes"} and, when the file gives one,
    "credential_renewed" (a day, YYYY-MM-DD); or None when there is none.

    `credential_renewed` is only read by the reviewer health check (reviewer_health.py); the gate ignores it.
    The account must be a bot's login (it ends `[bot]`). The gate takes a record from this account at its word, with
    no permission lookup, so naming a person here would let that person's records count whatever they may do."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError(f"{where}.automatic must be a mapping with `account`")
    unknown = sorted((k for k in value if k not in ("account", "passes", "credential_renewed")), key=str)
    if unknown:
        raise ConfigError(f"{where}.automatic has a key it does not know: {unknown[0]}")
    account = value.get("account")
    if not isinstance(account, str) or not BOT_LOGIN.fullmatch(account):
        raise ConfigError(f"{where}.automatic.account must be a bot's login, such as github-actions[bot]")
    passes = value.get("passes", ["code"])
    if not isinstance(passes, list) or "code" not in passes or not all(p in AUTOMATIC_LEVELS for p in passes):
        raise ConfigError(f"{where}.automatic.passes must list code, or code and high")
    out = {"account": account, "passes": list(dict.fromkeys(passes))}
    renewed = _day(value.get("credential_renewed"), f"{where}.automatic.credential_renewed")
    return {**out, "credential_renewed": renewed} if renewed else out


def _path(value, where: str) -> str:
    """A file's path inside the repository, as the factory file gives it: relative, with no way out of the repository."""
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value \
            or any(part in ("", ".", "..") for part in value.split("/")) or any(ch < " " for ch in value):
        raise ConfigError(f"{where} must be a path inside the repository, such as scripts/ci/factory_judge.py")
    return value


def _judge(value, where: str) -> dict | None:
    """The review station's `judge`: {"run", "with", "contents"}, or None when there is none (see judge.py).

    `run` is the script; `with` lists other files it needs beside it; `contents` lists path patterns of changed
    files whose text, before and after, it is handed."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError(f"{where}.judge must be a mapping with `run`")
    unknown = sorted((k for k in value if k not in ("run", "with", "contents")), key=str)
    if unknown:
        raise ConfigError(f"{where}.judge has a key it does not know: {unknown[0]}")
    run = _path(value.get("run"), f"{where}.judge.run")
    if not run.endswith(".py"):
        raise ConfigError(f"{where}.judge.run must be a Python script (a path ending .py)")
    beside = value.get("with") if value.get("with") is not None else []
    if not isinstance(beside, list) or len(beside) > 20:
        raise ConfigError(f"{where}.judge.with must be a list of at most 20 paths")
    beside = [_path(b, f"{where}.judge.with") for b in beside]
    return {"run": run, "with": list(dict.fromkeys(b for b in beside if b != run)),
            "contents": _strings(value.get("contents"), f"{where}.judge.contents")}


def _day(value, where: str) -> str | None:
    """A calendar day as YYYY-MM-DD, or None. YAML reads an unquoted date as a date; a quoted one arrives as text."""
    if value is None:
        return None
    if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
        return value.isoformat()
    if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return datetime.date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    raise ConfigError(f"{where} must be a day written YYYY-MM-DD")


def today_anywhere() -> datetime.date:
    """The latest calendar day it is anywhere in the world now (UTC+14). A day after it is in the future for everybody."""
    return (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=14)).date()


def _unattended(raw: dict, review: dict | None) -> dict | None:
    """The `dangerously_unattended` block: {"acknowledged_by", "acknowledged_on"}, or None when the file has no such
    key (which is the factory's ordinary behaviour, with people in the loop). Anything less than a whole, plain
    acknowledgement is refused, never read as "off" and never as "on": a person meant to say something here."""
    if UNATTENDED not in raw:
        return None
    value, where = raw[UNATTENDED], UNATTENDED
    how = (f"{where} turns people out of the loop: changes are merged and released with nobody checking them "
           f"({UNATTENDED_DOC}). It needs `acknowledged_by` (a person's GitHub login), `acknowledged_on` (the day, "
           f"YYYY-MM-DD) and `acknowledgement`, which must be exactly: \"{ACKNOWLEDGEMENT}\"")
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a mapping. {how}")
    unknown = sorted((k for k in value if k not in ("acknowledged_by", "acknowledged_on", "acknowledgement")), key=str)
    if unknown:
        raise ConfigError(f"{where} has a key it does not know: {str(unknown[0])[:40]}. {how}")
    who = value.get("acknowledged_by")
    if not isinstance(who, str) or not PERSON_LOGIN.fullmatch(who):
        raise ConfigError(f"{where}.acknowledged_by must be the GitHub login of the person who accepts the risk, not a bot's. {how}")
    if value.get("acknowledged_on") is None:
        raise ConfigError(f"{where}.acknowledged_on is missing. {how}")
    day = _day(value.get("acknowledged_on"), f"{where}.acknowledged_on")
    if datetime.date.fromisoformat(day) > today_anywhere():
        raise ConfigError(f"{where}.acknowledged_on is a day in the future ({day}): give the day it was acknowledged")
    if day < EARLIEST_ACKNOWLEDGEMENT:
        raise ConfigError(f"{where}.acknowledged_on is {day}, before unattended mode existed: give the day it was acknowledged")
    if value.get("acknowledgement") != ACKNOWLEDGEMENT:
        raise ConfigError(f"{where}.acknowledgement must be exactly: \"{ACKNOWLEDGEMENT}\" "
                          "(word for word, on one line, as docs/UNATTENDED.md gives it)")
    if not review or not review.get("automatic"):
        # With no automatic reviewer, nothing would review a change at all: that is skipping the review, not taking
        # people out of it. The mode only lets the automatic reviewer's pass stand where a person's was needed.
        raise ConfigError(f"{where} needs an automatic reviewer (the {REVIEW} station's `automatic`): without one "
                          "changes would merge with no review at all, which this mode never allows")
    return {"acknowledged_by": who, "acknowledged_on": day}


REVIEW_KEYS = ("station", "uses", "standard", "skip_when_only", "never_skip", "automatic", "judge")


def parse(text: str) -> dict:
    """The factory file as {"review": the independent-review station or None, "risk": [...], "merge": how the app
    merges or None, "unattended": the `dangerously_unattended` acknowledgement or None (docs/UNATTENDED.md),
    "raw": everything}."""
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise ConfigError(f"{FILE} is not valid YAML: {str(e).splitlines()[0]}") from e
    except ValueError as e:
        # PyYAML lets a plain ValueError out for a value it cannot build: an unquoted value shaped like a date that
        # is not a real day, or a number too long to convert.
        raise ConfigError(f"{FILE} is not valid YAML: it has a value that cannot be read ({str(e).splitlines()[0][:120]})") from e
    if not isinstance(raw, dict):
        raise ConfigError(f"{FILE} must be a mapping")
    if not str(raw.get("spec", "")).startswith(SPEC_PREFIX):
        raise ConfigError(f"{FILE} must say `spec: factory/0.1`")

    # How a person's merge from the app is made (decide.py). Not given: as the project allows, a merge commit first.
    # A value that is not one of the three is refused, not passed over: read as absent it would merge another way.
    merge = raw.get("merge")
    if merge is not None and (not isinstance(merge, str) or merge not in MERGE):
        raise ConfigError(f"merge must be one of: {', '.join(MERGE)} (how the app merges a change)")

    review = None
    intake = raw["intake"] if raw.get("intake") is not None else []
    if not isinstance(intake, list):
        raise ConfigError("intake must be a list of stations")
    for station in intake:
        if not isinstance(station, dict) or not station.get("station") or not station.get("uses"):
            raise ConfigError("every intake station needs `station` and `uses`")
        if station["uses"] == REVIEW:
            if review is not None:
                raise ConfigError(f"intake has more than one {REVIEW} station")
            unknown = sorted((k for k in station if k not in REVIEW_KEYS), key=str)
            if unknown:
                # A misspelt `Judge:` or `never-skip:` read as absent would quietly weaken the rules.
                raise ConfigError(f"the {REVIEW} station has a key it does not know: {str(unknown[0])[:40]}")
            review = {"station": station["station"], "standard": station.get("standard"),
                      "skip_when_only": _strings(station.get("skip_when_only"), f"{station['station']}.skip_when_only"),
                      "never_skip": _strings(station.get("never_skip"), f"{station['station']}.never_skip"),
                      "automatic": _automatic(station.get("automatic"), station["station"]),
                      "judge": _judge(station.get("judge"), station["station"])}

    risk = []
    areas = raw["risk"] if raw.get("risk") is not None else []
    if not isinstance(areas, list):
        raise ConfigError("risk must be a list of areas")
    for area in areas:
        if not isinstance(area, dict) or not area.get("area"):
            raise ConfigError("every risk entry needs `area`")
        if not area.get("why"):
            raise ConfigError(f"risk area {area['area']!r} needs `why`: it is shown to the reviewer")
        paths = _strings(area.get("paths"), f"risk area {area['area']!r} paths")
        if not paths:
            raise ConfigError(f"risk area {area['area']!r} has no paths")
        risk.append({"area": str(area["area"]), "why": str(area["why"]), "paths": paths})

    # Last, once the review station is known: the mode needs its automatic reviewer.
    unattended = _unattended(raw, review)

    return {"review": review, "risk": risk, "merge": merge, "unattended": unattended, "raw": raw}
