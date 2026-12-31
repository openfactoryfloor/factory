"""What a hosted floor's own work takes, in its log: a measuring aid for whoever runs one, loaded and used ONLY when
FACTORY_MEASURE_READINGS is exactly "1" (kept.measuring; `--measure-readings on`; docs/APP.md, "Measuring what a reading
is made of"). It changes nothing the floor does or answers, asks nobody anything, and keeps nothing but the log's lines.

THE LINES are fixed phrases and numbers, each beginning "Measured". The one name in them is the project's, as in the line
there was (app.Projects.made_of). A kind of question is the shape of its path (kept.path_kind): never a title, a login, a
branch, a file, a commit or a token.

    Measured reading of X: ...        one reading left to be done, from its beginning to when it is everybody's
    Measured questions of X: ...      by kind: how many, how they were answered, and the seconds they took
    Measured draw of X: ...           the same page worked out again from the answers that reading held, with GitHub out of reach
    Measured copy of X: ...           the stored copy's size, and how long it takes to open (copied.py), on a floor that keeps one
    Measured start: ...               a copy of the server on Lambda that has just started, and its first answer
    Measured events: ...              what a copy that was already awake took over its last EVENTS

"processor" is the time the processor worked (time.process_time). On a small Lambda copy a second of it takes several to
pass: 256 MB is given about a seventh of one processor."""
from __future__ import annotations

import io
import threading
import time

from . import app, review_gate

EVENTS = 50                      # events a copy that is awake answers between two lines about them


class Clock:
    def __init__(self):
        self.wall, self.cpu = time.perf_counter(), time.process_time()

    def took(self) -> tuple[float, float]:
        return time.perf_counter() - self.wall, time.process_time() - self.cpu


class NoGitHub:
    """What a reading is given to ask in GitHub's place while it is drawn again: it answers nothing, and counts the asks."""

    def __init__(self, repo: str):
        self.repo, self.asked, self.lock = repo, 0, threading.Lock()

    def conditional(self, path, *a):
        with self.lock:
            self.asked += 1
        raise review_gate.HTTPError("", 404, "Not held", {}, io.BytesIO(b""))

    def _request(self, *a, **k):
        return self.conditional("")

    graphql = raw_file = _request


def lines(head: str, parts: list[str]) -> list[str]:
    """`head` and the parts, on as many lines as it takes for each to be let through whole (app.LOG_MOST)."""
    out, now = [], ""
    for part in parts:
        if now and len(head) + len(now) + len(part) + 2 > app.LOG_MOST:
            out, now = [*out, head + now], ""
        now += ("; " if now else "") + part
    return [*out, head + now] if now else out


def questions(kinds: dict, spent: dict) -> tuple[str, list[str]]:
    """(all of them, by kind, the longest first) from a hub's counts. The seconds are each question's own, added up: they are
    asked several at a time, so there are more of them than went by."""
    by_kind, sums = [], [0, 0, 0, 0, 0.0]
    for kind, (sent, took, failed) in sorted(spent.items(), key=lambda kv: (-kv[1][1], kv[0])):
        paid, free = kinds.get(kind, (0, 0))
        by_kind.append(f"{kind} {sent} asked {paid} charged {free} free {failed} failed {took:.2f} s")
        sums = [a + b for a, b in zip(sums, (sent, paid, free, failed, took))]
    sent, paid, free, failed, took = sums
    return f"{sent} asked, {paid} charged, {free} free, {failed} failed, {took:.2f} s of them added up", by_kind


def reading(say, project: str, took: tuple, hub, held) -> None:
    """The lines about one reading that has ended. `held`: what it was made with (shared.Projects._to_draw)."""
    everything, by_kind = questions(getattr(hub, "kinds", None) or {}, getattr(hub, "spent", None) or {})
    say(f"Measured reading of {project}: {took[0]:.2f} s, processor {took[1]:.2f} s; {everything}")
    for line in lines(f"Measured questions of {project}: ", by_kind):
        say(line)
    if held is None:
        return
    made, a, k, remembered, copy = held
    answers, copied = copy() if copy is not None else (None, None)
    nobody, count = NoGitHub(getattr(made.hub, "repo", project)), len(made.answers)
    made.hub, clock = nobody, Clock()
    app.status.gather(made, *a, **{**k, **({"remembered": remembered} if remembered is not None else {})})
    wall, cpu = clock.took()
    say(f"Measured draw of {project}: {wall:.3f} s, processor {cpu:.3f} s; {count} answers held, {nobody.asked} not held")
    if copied is not None:
        text, clock = copied.pack(answers), Clock()
        copied.unpack(text)
        say(f"Measured copy of {project}: {len(text)} characters packed, {len(answers)} answers, opened in {clock.took()[0]:.3f} s")


class Events:
    """One copy on Lambda: its start, and what each event took it. (It answers one event at a time.)"""

    def __init__(self, say, loaded: float):
        self.say, self.loaded, self.first, self.held, self.since = say, loaded, True, {}, 0

    def took(self, kind: str, seconds: float, built: float | None) -> None:
        if self.first:
            self.first = False
            self.say(f"Measured start: loaded in {self.loaded:.2f} s, built in {built or 0:.2f} s, first answered in {seconds:.2f} s ({kind})")
            return
        held = self.held.setdefault(kind, [0, 0.0, 0.0])
        held[0], held[1], held[2], self.since = held[0] + 1, held[1] + seconds, max(held[2], seconds), self.since + 1
        if self.since >= EVENTS:
            said = "; ".join(f"{name} {n}, {total / n:.3f} s on average, {most:.3f} s at the longest" for name, (n, total, most) in sorted(self.held.items()))
            self.held, self.since = {}, 0
            self.say(f"Measured events: {said}")
