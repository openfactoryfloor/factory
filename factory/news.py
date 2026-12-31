"""What GitHub has said lately, for a hosted floor that is told by webhook: THAT something happened, and to
which numbers.

A floor finds out what changed by asking GitHub (kept.py). With this it is also told: GitHub sends a delivery to an
address of the floor's, a small function of its own checks it (github_events.py), and leaves a mark here. The floor
reads the marks to know whether the reading it holds is still the newest there could be.

WHAT IS KEPT, in a table of its own of the shape store.py has (one key, `name`), each thing for a day:

    news/ID      GitHub's number for a repository: when a delivery that may change its floor last came   {"at": seconds}
    moved/ID     when a delivery that may change who can see it last came                                {"at": seconds}
    seen/GUID    a delivery's own id, so that the same one sent again is refused                         {}
    what/ID      (0.155.0) what those deliveries were about, by number, for the last WHILE seconds       {"from", "changes", "commits", "runs"}

ALL THAT IS KEPT OF A DELIVERY HERE (the feed, feed.py, has a table of its own) is the number of the change or request, the commit's id (40 hex digits) and the workflow
run's number, each with the time it came. NEVER a title, a name, a login or any other text: `numbers_of` lets nothing
else through, whoever calls, and `numbers_since` reads nothing else back. `what/ID` tells of everything that came since
its `from`; a delivery that cannot be said in such numbers (a push to the main branch, say) begins it afresh, and the
floor then looks for itself. A mark can be wrong, early, late or
missing, and the worst is that GitHub is asked once more, or a few minutes later than it could have been.

NOTHING DECIDES FROM A MARK. It says when to read again, and when to ask GitHub again who may look. Only shared.py
reads the marks: when, in two places (`Projects._kept_for`, `Projects._ask_again`), and the numbers in one, the page's
own reading through the stored copy (`Projects._through_the_copy`), where they say only what GitHub is asked again.
tests/test_github_news.py holds that.

A FLOOR THAT IS NOT TOLD goes on exactly as it did. A project counts as told only while there is a mark for it, which
is for a day after its last delivery; when the table cannot be read, or holds what is not a mark, there is none.
"""
from __future__ import annotations

import re
import threading
import time

DAY = 86_400                     # how long a mark, and a delivery's id, are kept
REMEMBERED = 1                   # seconds one copy goes on with what it read here, for everybody at one project
ROOM = 2000                      # projects it remembers that for at most
WHILE = 600                      # seconds the numbers are kept for: past the stored copy's whole reading (copied.WHOLE_SECONDS), which asks everything
MOST = 200                       # numbers of each kind kept for one repository: past these the oldest go, and it tells of a shorter while
KINDS = ("changes", "commits", "runs")
COMMIT = re.compile(r"[0-9a-f]{40}")
AHEAD = 60                       # a mark further ahead of this copy's clock than this is not one


def _is(kind: str, value) -> bool:
    """Is this a number of that kind, and nothing else?"""
    return isinstance(value, str) and COMMIT.fullmatch(value) is not None if kind == "commits" else type(value) is int and 0 < value < 10 ** 18


def numbers_of(about) -> dict:
    """{kind: [numbers]} of `about`, or {} when any of it is not a number of its kind: then nothing of it is kept."""
    if not isinstance(about, dict) or not all(kind in KINDS and isinstance(found, (list, tuple)) and all(_is(kind, one) for one in found) for kind, found in about.items()):
        return {}
    return {kind: list(found) for kind, found in about.items() if found}


def _tell(store, repository: int, now: float, about: dict) -> None:
    """Add these numbers to what the repository's deliveries were about. With none to add, it begins afresh from now."""
    key = f"what/{repository}"
    for _ in range(4):                                   # (another delivery may be writing it at the same moment)
        item = store.get(key)
        if item is None and not about:
            return                                       # nothing is said, and nothing need be unsaid
        value = {"from": now}
        if about:
            since, held = _said(item.value if item is not None else None, now) or (now, {kind: {} for kind in KINDS})
            for kind, found in about.items():
                held[kind].update(dict.fromkeys(found, now))
            value = {"from": max(since, now - WHILE)}
            for kind in KINDS:
                rows = sorted(((one, at) for one, at in held[kind].items() if at > now - WHILE), key=lambda row: -row[1])
                if len(rows) > MOST:
                    value["from"] = max(value["from"], rows[MOST][1])
                value[kind] = [list(row) for row in rows[:MOST]]
        if (store.put_new(key, value, until=now + DAY) if item is None else store.put_if(key, value, item.version, until=now + DAY)) is not None:
            return
    store.put(key, {"from": now}, until=now + DAY)       # always something else there first: nothing is told, and the floor looks for itself


def _said(value, now: float) -> tuple | None:
    """(since when, {kind: {number: when it came}}) of what is kept under `what/`, or None when it is not that."""
    def time_(at):
        return type(at) in (int, float) and 0 < at <= now + AHEAD
    if not isinstance(value, dict) or not time_(value.get("from")):
        return None
    out = {}
    for kind in KINDS:
        rows = value.get(kind, [])
        if not isinstance(rows, list) or not all(isinstance(row, list) and len(row) == 2 and _is(kind, row[0]) and time_(row[1]) for row in rows):
            return None
        out[kind] = {row[0]: row[1] for row in rows}
    return value["from"], out


def leave(store, repository: int, now: float, moved: bool = False, about: dict | None = None) -> None:
    """Mark that something came for this repository. `moved`: it may change who can see it, too. `about`: the numbers of
    what it was about, {"changes": [...], "commits": [...], "runs": [...]}; without them (or with anything else in them)
    only that it came."""
    if moved:                                            # first: if the second write fails, the one about access stands
        store.put(f"moved/{repository}", {"at": now}, until=now + DAY)
    try:
        _tell(store, repository, now, numbers_of(about))     # before the mark itself: whoever sees that finds these
    except Exception:
        store.put(f"what/{repository}", {"from": now}, until=now + DAY)      # nothing is told, rather than something left out
        raise                                            # (the delivery is not remembered, and is taken whole when it is sent again)
    finally:                                             # whatever became of the numbers, that something came is not lost with them
        store.put(f"news/{repository}", {"at": now}, until=now + DAY)


def taken(store, repository: int, now: float) -> None:
    """Mark that who may see it may have changed, and no more: for one of very many."""
    store.put(f"moved/{repository}", {"at": now}, until=now + DAY)


def came_before(store, delivery: str) -> bool:
    """Has everything this delivery marks been marked already?"""
    return store.get(f"seen/{delivery}") is not None


def done(store, delivery: str, now: float) -> None:
    """Said only when every mark a delivery leaves has been left: one cut short is marked whole when it is sent again.
    (Two copies given the same delivery at the same moment may both mark it, which is harmless: a mark is a time.)"""
    store.put(f"seen/{delivery}", {}, until=now + DAY)


class News:
    """The marks, as the floor reads them."""

    def __init__(self, store, clock=time.time, often: bool = False):
        self.store, self.clock, self.lock, self.held = store, clock, threading.Lock(), {}
        self.often = often       # an open page may ask "has it changed?" every few seconds (app: --check-often)

    def _read(self, key: str):
        try:
            found = self.store.get(key)
            at = found.value.get("at") if found is not None else None
        except Exception:  # noqa: BLE001  it cannot be read: as if nothing had been said, and the floor reads as it always did
            return None
        return float(at) if type(at) in (int, float) and 0 < at <= self.clock() + AHEAD else None

    def of(self, repository) -> tuple:
        """(when something last came for it, when something that may change who can see it did): seconds, or None."""
        if type(repository) is not int:
            return None, None
        now = self.clock()
        with self.lock:
            held = self.held.get(repository)
        if held is not None and 0 <= now - held[0] < REMEMBERED:
            return held[1]
        found = (self._read(f"news/{repository}"), self._read(f"moved/{repository}"))
        with self.lock:
            if len(self.held) >= ROOM:
                self.held.clear()
            self.held[repository] = (now, found)
        return found

    def numbers_since(self, repository, when: float) -> dict | None:
        """{kind: the numbers deliveries were about since `when`}, or None when that is not known: nothing is kept, it does
        not go back so far, or something came that cannot be said in numbers. For the page's own reading alone."""
        try:
            found = self.store.get(f"what/{repository}") if type(repository) is int else None
            said = _said(found.value, self.clock()) if found is not None else None
        except Exception:  # noqa: BLE001  it cannot be read: as if nothing had been said
            return None
        return None if said is None or said[0] > when else {kind: frozenset(n for n, at in rows.items() if at >= when) for kind, rows in said[1].items()}
