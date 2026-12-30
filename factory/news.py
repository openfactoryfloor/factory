"""What GitHub has said lately, for a hosted floor that is told by webhook: only THAT something happened, never what.

A floor finds out what changed by asking GitHub (kept.py). With this it is also told: GitHub sends a delivery to an
address of the floor's, a small function of its own checks it (github_events.py), and leaves a mark here. The floor
reads the marks to know whether the reading it holds is still the newest there could be.

WHAT IS KEPT, in a table of its own of the shape store.py has (one key, `name`), each thing for a day:

    news/ID      GitHub's number for a repository: when a delivery that may change its floor last came   {"at": seconds}
    moved/ID     when a delivery that may change who can see it last came                                {"at": seconds}
    seen/GUID    a delivery's own id, so that the same one sent again is refused                         {}

NOTHING OF A DELIVERY IS KEPT: no title, no name, no login, no number of a change. A mark can be wrong, early, late or
missing, and the worst is that GitHub is asked once more, or a few minutes later than it could have been.

NOTHING DECIDES FROM A MARK. It says when to read again, and when to ask GitHub again who may look. Only shared.py
reads the marks, in two places (`Projects._kept_for`, `Projects._ask_again`); tests/test_github_news.py holds that.

A FLOOR THAT IS NOT TOLD goes on exactly as it did. A project counts as told only while there is a mark for it, which
is for a day after its last delivery; when the table cannot be read, or holds what is not a mark, there is none.
"""
from __future__ import annotations

import threading
import time

DAY = 86_400                     # how long a mark, and a delivery's id, are kept
REMEMBERED = 1                   # seconds one copy goes on with what it read here, for everybody at one project
ROOM = 2000                      # projects it remembers that for at most
AHEAD = 60                       # a mark further ahead of this copy's clock than this is not one


def leave(store, repository: int, now: float, moved: bool = False) -> None:
    """Mark that something came for this repository. `moved`: it may change who can see it, too."""
    if moved:                                            # first: if the second write fails, the one about access stands
        store.put(f"moved/{repository}", {"at": now}, until=now + DAY)
    store.put(f"news/{repository}", {"at": now}, until=now + DAY)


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
