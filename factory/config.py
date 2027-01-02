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
# 0.120.0 (docs/MERGING.md): which reviewed changes GitHub is asked to merge by themselves (factory/merger.py). Not given:
# nothing, so a file without it reads exactly as before.
MERGE_BY_ITSELF = ("everything", "ordinary", "nothing")
# Unattended mode (docs/UNATTENDED.md): people out of the loop. The key says "dangerously" on purpose, and the
# acknowledgement is this sentence and no other. The file is refused if it is not given word for word.
UNATTENDED = "dangerously_unattended"
ACKNOWLEDGEMENT = ("I understand that changes will be merged and released with no person checking them, "
                   "and I accept the consequences.")
PERSON_LOGIN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?")     # a GitHub account a person holds: a bot's ends [bot]
UNATTENDED_DOC = "docs/UNATTENDED.md"
LESSONS_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*(?:/[A-Za-z0-9_][A-Za-z0-9._-]*)*")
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


def _path(value, where: str, example: str = "scripts/ci/factory_judge.py") -> str:
    """A file's path inside the repository, as the factory file gives it: relative, with no way out of the repository."""
    if not isinstance(value, str) or not value or value.startswith("/") or "\\" in value \
            or any(part in ("", ".", "..") for part in value.split("/")) or any(ch < " " for ch in value):
        raise ConfigError(f"{where} must be a path inside the repository, such as {example}")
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


# Batched releases (docs/BATCHING.md): a line's `batch` block. Read by release_gate.lines, which reads the rest of a
# line; it is here because it is a setting like the others in this file, and is checked as strictly.
BATCH_KEYS = ("at_most", "no_longer_than", "alone", "staging", "hours")
BATCH_DEFAULTS = {"at_most": 8, "no_longer_than": 4, "alone": "high", "staging": "together", "hours": None}
BATCH_MOST = 50          # the most changes a batch may gather: well inside the 99 runs the release gate looks through
BATCH_LONGEST = 168      # the most hours the oldest change may be set to wait: one week
BATCH_ALONE = ("code", "high")           # the levels of risk (risk.py) at which a change is released by itself
BATCH_STAGING = ("together", "each")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")      # in the order Python numbers them, Monday 0
CLOCK = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])|24:00")
ZONE = re.compile(r"UTC|[A-Z][A-Za-z_+-]{1,30}(?:/[A-Za-z0-9_+-]{1,30}){1,2}")


def _whole(value, where: str, most: int) -> int:
    """A whole number from 1 to `most`. YAML's true and false are not numbers here, nor is 2.5."""
    if type(value) is not int or not 1 <= value <= most:
        raise ConfigError(f"{where} must be a whole number from 1 to {most}")
    return value


def _clock(value, where: str, end: bool = False) -> int:
    """A time of day written "HH:MM" in quotes, as minutes after midnight. (Unquoted, YAML reads 18:00 as the number
    1080.) "24:00" is the end of the day, and is only a `to`."""
    if not isinstance(value, str) or not CLOCK.fullmatch(value) or (value == "24:00" and not end):
        raise ConfigError(f"{where} must be a time of day in quotes, from \"00:00\" to \"23:59\"" + (" or \"24:00\" for the end of the day" if end else "")
                          + (" (written without quotes, YAML reads it as a number)" if type(value) is int else ""))
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def _zone_known(name: str) -> bool:
    import zoneinfo
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True


def _hours(value, where: str) -> dict:
    """When a release may start: {"days": [...], "from": minutes, "to": minutes, "timezone": name}. Every key is
    needed: a window written in part is more likely a slip than a wish for every day or every hour.

    A window that crosses midnight is refused. "22:00" to "06:00" on `fri` could mean Friday night into Saturday, or
    the small hours of Friday and its evening; the two differ, so neither is guessed."""
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a mapping with `days`, `from`, `to` and `timezone`")
    unknown = sorted((k for k in value if k not in ("days", "from", "to", "timezone")), key=str)
    if unknown:
        raise ConfigError(f"{where} has a key it does not know: {str(unknown[0])[:40]}")
    missing = [k for k in ("days", "from", "to", "timezone") if value.get(k) is None]
    if missing:
        raise ConfigError(f"{where} needs `{missing[0]}`: give `days`, `from`, `to` and `timezone`")
    days = value["days"]
    if not isinstance(days, list) or not days or not all(isinstance(d, str) and d in DAYS for d in days) or len(set(days)) != len(days):
        raise ConfigError(f"{where}.days must be a list of days, each once, from: {', '.join(DAYS)}")
    start, end = _clock(value["from"], f"{where}.from"), _clock(value["to"], f"{where}.to", end=True)
    if start == end:
        raise ConfigError(f"{where}: `from` and `to` are the same time, so the window has no length (leave `hours` out for any time)")
    if start > end:
        raise ConfigError(f"{where}: `from` is after `to`. A window that crosses midnight is not read, since which day it belongs to "
                          "is not plain: keep it within one day, and end it at \"24:00\" or start it at \"00:00\" if it must touch midnight")
    zone = value["timezone"]
    if not isinstance(zone, str) or not ZONE.fullmatch(zone) or not _zone_known(zone):
        raise ConfigError(f"{where}.timezone must be a time zone's name, such as Europe/London or UTC")
    return {"days": [d for d in DAYS if d in days], "from": start, "to": end, "timezone": zone}


def batch(value, where: str) -> dict | None:
    """A line's `batch` block (docs/BATCHING.md), with every default filled in. Called only when the line has the key:
    a line without it releases on every merge, as it always has. Anything that cannot be read is refused, never taken
    as absent (a slip would then release every merge) and never guessed (it would hold work back). That includes the
    key with nothing after it, which YAML reads as nothing at all: `batch: {}` takes every default."""
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a mapping, such as `at_most: 8` (`batch: {{}}` takes every default)")
    unknown = sorted((k for k in value if k not in BATCH_KEYS), key=str)
    if unknown:
        raise ConfigError(f"{where} has a key it does not know: {str(unknown[0])[:40]}")
    out = dict(BATCH_DEFAULTS)
    if "at_most" in value:
        out["at_most"] = _whole(value["at_most"], f"{where}.at_most", BATCH_MOST)
    if "no_longer_than" in value:
        out["no_longer_than"] = _whole(value["no_longer_than"], f"{where}.no_longer_than", BATCH_LONGEST)
    if "alone" in value:
        if not isinstance(value["alone"], str) or value["alone"] not in BATCH_ALONE:
            raise ConfigError(f"{where}.alone must be a level of risk, code or high: a change at that level or above is released by itself")
        out["alone"] = value["alone"]
    if "staging" in value:
        if not isinstance(value["staging"], str) or value["staging"] not in BATCH_STAGING:
            raise ConfigError(f"{where}.staging must be `together` (staging only with the release) or `each` (every merge goes to staging)")
        out["staging"] = value["staging"]
    if "hours" in value:
        out["hours"] = _hours(value["hours"], f"{where}.hours")
    return out


REVIEW_KEYS = ("station", "uses", "standard", "skip_when_only", "never_skip", "automatic", "judge")

# Reading the file as YAML. Every reader of a factory file comes through `read_yaml`, so that the file says the same
# thing whichever release of PyYAML is installed. Two releases differ in one place, merge keys (`<<`): 6.0.4 changed
# which value wins, and its answer depends on how long the key is. So merge keys are worked out here, not by PyYAML,
# by the rule 6.0.3 follows, which is how every factory file has been read so far (spec/factory-file.md):
#   - the mapping's own keys win over any merged one, wherever the `<<` stands among them;
#   - `<<: [*a, *b]` merges each in turn, and the earlier one wins;
#   - two `<<` keys in one mapping: the later one wins;
#   - a merged mapping that has merges of its own is worked out first;
#   - keys keep the order 6.0.3 gives: merged keys first (for a list, the last mapping's first), then the own keys;
#   - a `<<` whose value is not a mapping, or a list of mappings, is an error, as it is in 6.0.3.
# The one difference from 6.0.3: a file whose merges bring in more than MOST_MERGED values is not read. Each `<<`
# copies what it merges, so a few lines of `<<: [*a, *a]` repeated can ask for billions; 6.0.3 runs until it is
# stopped. No honest factory file comes near it.
MERGE_TAG, VALUE_TAG, STR_TAG = "tag:yaml.org,2002:merge", "tag:yaml.org,2002:value", "tag:yaml.org,2002:str"
MOST_MERGED = 100_000


class _TooMuchMerged(Exception):
    pass


class _Reader(yaml.SafeLoader):
    """PyYAML's safe reader (plain data only, never code), with merge keys worked out by the rule above."""

    def __init__(self, text):
        super().__init__(text)
        self.merged = 0

    def _bring_in(self, pairs: list, into: list) -> None:
        self.merged += len(pairs)
        if self.merged > MOST_MERGED:
            raise _TooMuchMerged()
        into.extend(pairs)

    def flatten_mapping(self, node):
        # Called by PyYAML's construct_mapping, in 6.0.3 and 6.0.4 alike, before a mapping is built. The node is
        # changed in place, as PyYAML does: the `<<` keys are taken out and what they bring in is put in front, so a
        # mapping reached again through an alias is not worked out twice.
        brought = []
        i = 0
        while i < len(node.value):
            key, value = node.value[i]
            if key.tag != MERGE_TAG:
                if key.tag == VALUE_TAG:          # a bare `=` as a key is the string "="
                    key.tag = STR_TAG
                i += 1
                continue
            del node.value[i]
            if isinstance(value, yaml.MappingNode):
                self.flatten_mapping(value)
                self._bring_in(value.value, brought)
            elif isinstance(value, yaml.SequenceNode):
                each = []
                for one in value.value:
                    if not isinstance(one, yaml.MappingNode):
                        raise yaml.constructor.ConstructorError(
                            "while constructing a mapping", node.start_mark,
                            f"expected a mapping for merging, but found {one.id}", one.start_mark)
                    self.flatten_mapping(one)
                    each.append(one.value)
                for pairs in reversed(each):       # the last first, so that the earlier, set later, wins
                    self._bring_in(pairs, brought)
            else:
                raise yaml.constructor.ConstructorError(
                    "while constructing a mapping", node.start_mark,
                    f"expected a mapping or list of mappings for merging, but found {value.id}", value.start_mark)
        if brought:
            node.value = brought + node.value


def read_yaml(text: str):
    """A factory file's text as plain data, read the same whichever PyYAML release is installed (see above).
    ConfigError, in one plain sentence, when it cannot be read."""
    reader = None
    try:
        reader = _Reader(text)                    # (this already reads the text, and can refuse a character in it)
        return reader.get_single_data()
    except yaml.YAMLError as e:
        raise ConfigError(f"{FILE} is not valid YAML: {str(e).splitlines()[0]}") from e
    except _TooMuchMerged as e:
        raise ConfigError(f"{FILE} cannot be read: its merge keys (`<<`) bring in more than {MOST_MERGED:,} values, "
                          "far more than any factory file needs") from e
    except RecursionError as e:
        raise ConfigError(f"{FILE} cannot be read: it is nested too deeply") from e
    except ValueError as e:
        # PyYAML lets a plain ValueError out for a value it cannot build: an unquoted value shaped like a date that
        # is not a real day, or a number too long to convert.
        raise ConfigError(f"{FILE} is not valid YAML: it has a value that cannot be read ({str(e).splitlines()[0][:120]})") from e
    finally:
        if reader is not None:
            reader.dispose()


def positions(text: str):
    """Where each value stands in a factory file's text: PyYAML's tree of nodes, each with its marks, read by the same
    reader as read_yaml (project_settings.py changes one value in place by it). Nothing is built from it."""
    reader = None
    try:
        reader = _Reader(text)
        return reader.get_single_node()
    except (yaml.YAMLError, RecursionError) as e:
        raise ConfigError(f"{FILE} is not valid YAML") from e
    finally:
        if reader is not None:
            reader.dispose()


def parse(text: str) -> dict:
    """The factory file as {"review": the independent-review station or None, "risk": [...], "merge": how the app
    merges or None, "unattended": the `dangerously_unattended` acknowledgement or None (docs/UNATTENDED.md),
    "raw": everything}."""
    raw = read_yaml(text)
    if not isinstance(raw, dict):
        raise ConfigError(f"{FILE} must be a mapping")
    if not str(raw.get("spec", "")).startswith(SPEC_PREFIX):
        raise ConfigError(f"{FILE} must say `spec: factory/0.1`")

    # How a person's merge from the app is made (decide.py). Not given: as the project allows, a merge commit first.
    # A value that is not one of the three is refused, not passed over: read as absent it would merge another way.
    merge = raw.get("merge")
    if merge is not None and (not isinstance(merge, str) or merge not in MERGE):
        raise ConfigError(f"merge must be one of: {', '.join(MERGE)} (how the app merges a change)")

    by_itself = raw.get("merge_by_itself")
    if by_itself is not None and (not isinstance(by_itself, str) or by_itself not in MERGE_BY_ITSELF):
        raise ConfigError(f"merge_by_itself must be one of: {', '.join(MERGE_BY_ITSELF)}")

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

    out = {"review": review, "risk": risk, "merge": merge, "unattended": unattended, "raw": raw}
    lessons = _lessons(raw.get("lessons"), review)
    if lessons:
        out["lessons"] = lessons             # only when named: a factory file without the key reads exactly as before
    if by_itself and by_itself != "nothing":
        out["merge_by_itself"] = by_itself   # likewise
    return out


def merge_by_itself(cfg: dict) -> str:
    """Which reviewed changes are asked to merge by themselves: everything, ordinary or nothing (docs/MERGING.md)."""
    return cfg.get("merge_by_itself") or "nothing"


def _lessons(value, review: dict | None) -> dict | None:
    """The `lessons` block: {"file": path}, or None when the file has no such key (spec/factory-file.md, `lessons`).

    The file it names is one of the rules that judge, as the review standard is: always high risk, the release gate
    always holds for a change to it, and it is read from the default branch only. So it must be a plain path, and a
    file of its own: the factory file and the standard are rules already. A key it does not know is refused, not
    passed over."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ConfigError("lessons must be a mapping with `file`")
    unknown = sorted((k for k in value if k not in ("file", "merge_when_clean")), key=str)
    if unknown:
        raise ConfigError(f"lessons has a key it does not know: {str(unknown[0])[:40]}")
    # Off unless the project says so in so many words: a lessons edit from the factory's own request that passes
    # the fixed checks and the lessons check then merges with no person (lesson_check.py). It needs the automatic
    # reviewer, whose account and key carry the check's record.
    clean = value.get("merge_when_clean", False)
    if type(clean) is not bool:
        raise ConfigError("lessons.merge_when_clean is true or false")
    if clean and not (review or {}).get("automatic"):
        raise ConfigError("lessons.merge_when_clean needs the automatic reviewer (`automatic` on the review station): it makes the lessons check")
    path = _path(value.get("file"), "lessons.file", "docs/LESSONS.md")
    from . import release_gate                 # (here, not above: release_gate reads this module)
    # The name is put into the builder's instructions, so it is held to a plain path's characters: letters, digits,
    # `.`, `_` and `-`, each part starting with a letter, digit or `_` (no hidden file), and no spaces or marks.
    if not release_gate.plain_path(path) or len(path) > 200 or not LESSONS_PATH.fullmatch(path):
        raise ConfigError("lessons.file must be a plain path of letters, digits, `.`, `_`, `-` and `/`, such as docs/LESSONS.md, "
                          "with each part starting with a letter, a digit or `_` (not a hidden file or folder such as .github/), "
                          "and at most 200 characters: the name is put into the builder's instructions")
    if path == FILE or path == (review or {}).get("standard"):
        raise ConfigError(f"lessons.file must be a file of its own, not {FILE} or the review standard")
    return {"file": path, **({"merge_when_clean": True} if clean else {})}


def lessons_merge_when_clean(cfg: dict | None) -> bool:
    """Does the factory file let a clean lessons edit from the factory's own request merge with no person?"""
    return bool(((cfg or {}).get("lessons") or {}).get("merge_when_clean"))


def lessons_file(cfg: dict | None) -> str | None:
    """The lessons file the factory file names, or None when it names none: lessons are off."""
    return ((cfg or {}).get("lessons") or {}).get("file")
