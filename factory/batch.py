"""Batched releases: should a release start now? (docs/BATCHING.md)

This module is the answer alone. It reads nothing and writes nothing: it is handed a line's `batch` settings (from
config.batch) and the facts of the moment, and answers two things:

    staging   run the staging pass now
    release   carry on to the release gate, and from there to production if the gate says go

What gathers the facts (the last release, what has been merged since, how risky it is) is release.py, `start`.

BATCHING DECIDES WHEN A RELEASE STARTS, NEVER WHETHER IT MAY GO WITHOUT A PERSON. A release this answer starts goes
to the release gate as every release does, and the gate judges everything since the last release, as it always has.
Nothing here can let anything past the gate.

WHAT CANNOT BE WORKED OUT STARTS A RELEASE. Holding back is not the cautious answer here: a batch held back by a
fault would wait with nobody told, until something else came along. Starting the release hands everything to the
gate, which judges it as it judges any merge, holds what it cannot tell, and asks a person in an issue. So the last
release not known, a history that cannot be followed, a level of risk that cannot be placed, a time that cannot be
read, an error in here: each answers "release now", and says why.

The answer for each kind of start:

    no `batch` block on the line     release now, as every merge always has
    a person's start by hand         release now, whatever is waiting and whatever the hour: that is the person's call
    a merge                          release now if the batch is due and it is inside the release hours; else wait
    a batch start (`batch` typed)    as a merge, and due because it was asked; still only inside the release hours,
                                     and only when something waits
    anything else                    carry on as before: the gate holds what is neither a merge nor a person's start

To the gate a batch start IS a merge (release.started_by): every hold applies, a hold asks a person, and it is never
a person's start. Here alone is it told apart, and only to make it due.

On a line that batches, a merge or a batch start also waits while an earlier run of the release workflow is going
on to release the line (`batch.in_progress`): what waits goes with the next release, and one release follows
another. A run whose answer is not yet known is not counted (release.release_under_way), so what cannot be told
goes on to the gate.

A batch is due when as many changes wait as `at_most` says, when the oldest has waited `no_longer_than` hours, when
something waiting is at the `alone` level of risk, or when so many runs of the release workflow have passed since the
last release that it would soon fall out of the gate's view (WINDOW). With `staging: each` every merge goes to
staging even when the release waits; with `together`, staging goes with the release.
"""
from __future__ import annotations

import datetime
import zoneinfo

from . import config, risk

# Reason codes, in the scheme of the release gate's (release_gate.py).
OFF = "batch.off"                      # the line does not batch: every merge is released, as always
PERSON = "batch.person"                # a person started it by hand: what waits goes now
NOT_MERGE = "batch.not_merge"          # neither a merge nor a person's start: left to the gate, which holds it
WAITING = "batch.waiting"              # waiting for its batch
NOTHING_WAITING = "batch.nothing_waiting"      # nothing merged since the last release is on this line
DUE_COUNT = "batch.due.count"          # as many changes wait as `at_most`
DUE_AGE = "batch.due.age"              # the oldest has waited `no_longer_than` hours
DUE_ALONE = "batch.due.alone"          # something waiting is at the `alone` level of risk
DUE_WINDOW = "batch.due.window"        # the last release would soon be out of the gate's view
OUTSIDE_HOURS = "batch.outside_hours"  # due, but outside the release hours: it waits for them
UNKNOWN = "batch.unknown"              # something could not be worked out: released, for the gate to judge
DUE_ASKED = "batch.due.asked"          # a batch start asked for what waits to go now
IN_PROGRESS = "batch.in_progress"      # an earlier run is releasing the line now: what waits goes with the next

ASKED = "batch"                        # the kind of start (release.start_kind) when `batch` was typed

# The release gate looks through the release workflow's 99 most recent runs for the last release (release.MAX_RUNS).
# A batch that waits adds runs; once this many have passed since the last release, a release is due whatever else
# says, so that the gate can still find it. Outside the release hours it waits all the same; if the last release
# then falls out of view, the next answer cannot be worked out, so it starts a release, and the gate holds it for a
# person with "no record of the last release".
WINDOW = 80
GATE_RUNS = 99                         # release.MAX_RUNS, named here so that this module reads nothing of release.py
SKEW = datetime.timedelta(minutes=10)  # how far ahead of this clock a change's time may be before it is not believed
LEVELS = (risk.NONE, risk.CODE, risk.HIGH)


def _reason(code: str, text: str) -> dict:
    return {"code": code, "text": text}


def _answer(staging: bool, release: bool, reasons: list[dict]) -> dict:
    return {"staging": staging, "release": release, "reasons": reasons, "code": reasons[0]["code"]}


def unknown(text: str) -> dict:
    """The answer when something could not be worked out: release now, and the gate judges (see the top)."""
    return _answer(True, True, [_reason(UNKNOWN, f"{text}; so the release starts now, and the release gate judges it as it judges any merge")])


def in_hours(hours: dict | None, now: datetime.datetime) -> bool:
    """Is `now` inside the release hours? No hours: always. The days and times are the zone's own wall clock, so a
    window from 08:00 is from 08:00 in summer and in winter. Raises if the time or the zone cannot be read."""
    if hours is None:
        return True
    if not isinstance(now, datetime.datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("the time now is not known with its zone")
    local = now.astimezone(zoneinfo.ZoneInfo(hours["timezone"]))
    minute = local.hour * 60 + local.minute
    return config.DAYS[local.weekday()] in hours["days"] and hours["from"] <= minute < hours["to"]


def next_open(hours: dict | None, now: datetime.datetime) -> datetime.datetime | None:
    """When the release hours next open after `now`, in their own zone; None when there are no hours (any time) or
    it is inside them now. Raises if the time or the zone cannot be read."""
    if hours is None or in_hours(hours, now):
        return None
    zone = zoneinfo.ZoneInfo(hours["timezone"])
    local = now.astimezone(zone)
    for ahead in range(0, 8):
        day = local.date() + datetime.timedelta(days=ahead)
        if config.DAYS[day.weekday()] not in hours["days"]:
            continue
        opens = datetime.datetime(day.year, day.month, day.day, hours["from"] // 60, hours["from"] % 60, tzinfo=zone)
        if opens > now:
            return opens
    return None


def placed_level(tier, names_changed: list[str], fed: list[str]) -> str | None:
    """How risky what waits on this line is, from a level of care for everything since the last release (the judge's,
    or risk.classify's): high when a high-risk reason names a file that feeds this line, names a file that is not
    among the changes (it cannot be placed, so it is not assumed to be elsewhere), or is about the rules themselves
    (which the gate holds on every line); or when the level is high and names no reason at all. Code when the level
    is code or high and anything feeds the line. Otherwise none. None when the level is not of the shape it should be."""
    if not isinstance(tier, dict) or tier.get("review") not in LEVELS or not isinstance(tier.get("reasons"), list):
        return None
    for r in tier["reasons"]:
        if type(r) is not dict or type(r.get("area")) is not str or not r["area"] or type(r.get("file")) is not str:
            return None
    if any(r["file"] in fed or r["file"] not in names_changed or r["area"] == risk.RULES_AREA for r in tier["reasons"]) \
            or (tier["review"] == risk.HIGH and not tier["reasons"]):
        return risk.HIGH
    return risk.CODE if tier["review"] != risk.NONE and fed else risk.NONE


def answer(settings: dict | None, facts: dict, now: datetime.datetime) -> dict:
    """Should a release start now? `settings` is the line's `batch` (config.batch), or None when the line has none.

    `facts`:
      event       "person" or "merge" (release_gate.PERSON, MERGE), or what else started it
      trouble     words saying what could not be worked out, or None
      waiting     how many merged changes since the last release feed this line (a whole number)
      oldest      when the oldest of them was merged (a datetime with its zone), or None when none waits
      level       how risky what waits is (placed_level): none, code or high
      runs_since  how many runs of the release workflow are newer than the last release's (a whole number)

    Returns {"staging": bool, "release": bool, "reasons": [{code, text}], "code": the first reason's code}. An error
    in here answers "release now" (see the top), never "wait"."""
    try:
        return _decide(settings, facts, now)
    except Exception as e:  # noqa: BLE001  whatever went wrong, the work is not left waiting with nobody told
        return unknown(f"the answer itself failed ({type(e).__name__}); this is a fault to report")


def _decide(settings: dict | None, facts: dict, now: datetime.datetime) -> dict:
    from . import release_gate
    if settings is None:
        return _answer(True, True, [_reason(OFF, "this line does not batch: every merge is released")])
    if type(facts) is not dict or type(facts.get("event")) is not str:
        return unknown("what started this could not be read")
    event = facts["event"]
    if event == release_gate.PERSON:
        return _answer(True, True, [_reason(PERSON, "a person started this release by hand: everything waiting goes now, whatever the hour")])
    if event not in (release_gate.MERGE, ASKED):
        # As before batching: the gate holds a start that is neither a merge nor a person's.
        return _answer(True, True, [_reason(NOT_MERGE, "this was neither a merge nor a person's start; it is left to the release gate")])
    if facts.get("trouble") is not None:
        return unknown(str(facts["trouble"]))
    waiting, oldest, level, since = facts.get("waiting"), facts.get("oldest"), facts.get("level"), facts.get("runs_since")
    if type(waiting) is not int or waiting < 0 or type(since) is not int or since < 0 or level not in LEVELS:
        return unknown("what waits on this line could not be worked out")
    if waiting and not (isinstance(oldest, datetime.datetime) and oldest.utcoffset() is not None):
        return unknown("when the oldest waiting change was merged could not be read")
    if not isinstance(now, datetime.datetime) or now.utcoffset() is None:
        return unknown("the time now could not be read")
    waited = (now - oldest).total_seconds() / 3600 if waiting else 0.0
    if waited < -SKEW.total_seconds() / 3600:
        return unknown("the oldest waiting change is dated in the future")
    waited = max(waited, 0.0)
    each = settings["staging"] == "each"
    under = facts.get("under_way")
    if type(under) is int and under > 0:        # a run's number; anything else is not a run, and is not waited for
        return _answer(each, False, [_reason(IN_PROGRESS, f"run {under} of the release workflow is releasing this line now: what waits goes with the next release")])

    due = []
    if event == ASKED and waiting:
        due.append(_reason(DUE_ASKED, f"a batch start asked for the {waiting} waiting change{'s' if waiting != 1 else ''} to go now"))
    if waiting >= settings["at_most"]:
        due.append(_reason(DUE_COUNT, f"{waiting} changes wait, and a release starts at {settings['at_most']}"))
    if waiting and waited >= settings["no_longer_than"]:
        due.append(_reason(DUE_AGE, f"the oldest waiting change has waited {waited:.1f} hours, and none waits longer than {settings['no_longer_than']}"))
    if LEVELS.index(level) >= LEVELS.index(settings["alone"]):
        due.append(_reason(DUE_ALONE, f"something waiting is at {level} risk, and a change at {settings['alone']} risk or above is released by itself"))
    if since >= WINDOW:
        due.append(_reason(DUE_WINDOW, f"the release workflow has run {since} times since the last release, and the release gate looks back through only {GATE_RUNS}"))

    if due:
        try:
            inside = in_hours(settings["hours"], now)
        except Exception as e:  # noqa: BLE001
            return unknown(f"whether this is inside the release hours could not be told ({type(e).__name__})")
        if inside:
            return _answer(True, True, due)
        return _answer(each, False, [_reason(OUTSIDE_HOURS, "the batch is due, but this is outside the release hours: it waits for them")] + due)
    if not waiting:
        return _answer(each, False, [_reason(NOTHING_WAITING, ("a batch start asked, but " if event == ASKED else "") + "nothing merged since the last release is on this line, so nothing waits to be released")])
    return _answer(each, False, [_reason(WAITING, f"waiting for its batch: {waiting} change{'s' if waiting != 1 else ''} wait{'' if waiting != 1 else 's'} "
                                                  f"(a release starts at {settings['at_most']}), the oldest for {waited:.1f} hours (at most {settings['no_longer_than']})")])
