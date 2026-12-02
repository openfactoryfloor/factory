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


REVIEW_KEYS = ("station", "uses", "standard", "skip_when_only", "never_skip", "automatic", "judge")


def parse(text: str) -> dict:
    """The factory file as {"review": the independent-review station or None, "risk": [...], "merge": how the app
    merges or None, "raw": everything}."""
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

    return {"review": review, "risk": risk, "merge": merge, "raw": raw}
