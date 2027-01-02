"""What has happened, kept: the history a reading of GitHub gives is added to what earlier readings gave.

A reading of GitHub (status.py) looks back a week. The app's history was that week and no more, and it forgot
whatever GitHub no longer says: a request that sat in the bin and was then taken out leaves no trace there. So each
reading's steps are added to a file on this machine, and the history the app shows is everything in that file:

    steps       each thing that happened, once, however many readings saw it: a change opened, passed, was sent back,
                accepted; a release held, let go, stopped at a station, undone; a request arriving in a hopper,
                landing in the bin, leaving
    titles      of the changes and requests the steps name
    the last reading, whole, so that the app can show the floor the moment it starts and read GitHub behind it
    costs       a small dated summary of each cost report the app made (cost.summary): one a day at most, the last
                ninety, so that the app can show how the cost has moved

WHAT IS KEPT is what GitHub said about the project (titles are other people's words), in the person's own cache
directory, in a file only they can read: the same care as kept.py. The token is never kept. It is a cache of
GitHub's account and of nothing else: deleting it loses the steps older than a week and nothing more.
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import threading

from . import cost, events, kept

FORMAT = 1
MAX_STEPS = 20_000               # the oldest go first
MAX_NAMED = 5_000                # titles kept, of changes and of requests
MAX_COSTS = 90                   # summaries of cost reports kept, one a day at most; the oldest go first


def key(step: dict) -> str:
    return "|".join(str(step.get(k) if step.get(k) is not None else "") for k in ("when", "change", "request", "line", "step"))


def waiting_steps(report: dict) -> tuple[list[dict], dict, dict, bool]:
    """(steps, {request: where it waits now}, {request: title and link}, whether every waiting request was named)
    from a report's hoppers: each request's arrival in its hopper, and each landing in the bin."""
    found = report.get("hoppers") if isinstance(report.get("hoppers"), dict) else {}
    # A reading in which the hoppers could not be read (GitHub failed on that part, or the file's hoppers cannot be
    # used) names nothing, and that is not the same as nothing waiting: it is not whole, and nothing has "left".
    steps, where, named, whole = [], {}, {}, isinstance(found.get("hoppers"), list) and not found.get("error") and not found.get("cut_short")
    for hopper in found.get("hoppers") or []:
        listed = hopper.get("waiting") or []
        for item in listed:
            if type(item.get("number")) is int and item.get("since"):
                steps.append({"when": item["since"], "request": item["number"], "step": "arrived", "hopper": hopper["id"]})
                where[str(item["number"])] = hopper["id"]
                named[str(item["number"])] = {"title": item.get("title") or "", "url": item.get("url")}
    listed = (found.get("bin") or {}).get("items") or []
    for item in listed:
        if type(item.get("number")) is int and item.get("since"):
            what = "change" if item.get("change") else "request"
            # `since` is when the item was made, which is all GitHub's listing says. A request's landing in the
            # bin is timed by History.add, which knows where it waited at the last reading.
            steps.append({"when": item["since"], what: item["number"], "step": "binned", "why": item.get("why")})
            if what == "request":
                where[str(item["number"])] = "bin"
                named[str(item["number"])] = {"title": item.get("title") or "", "url": item.get("url")}
    return steps, where, named, whole


def an_event(event, number: int) -> bool:
    """Is this one of change `number`'s events as events.py writes them, with every part a reading goes on to use
    (status.gather, app.history) of the kind it is used as? Being a mapping with a `type` is not enough: a reading
    reads the event's change, its time, and for a checks station's event its outcome and which checks failed."""
    if events.problems(event) or not isinstance(event.get("change"), dict) or event["change"].get("number") != number:
        return False
    made = (event.get("data") or {}).get("factory")
    if made is not None and not isinstance(made, dict):
        return False
    checks = (made or {}).get("checks")
    return checks is None or (isinstance(checks, dict) and event["type"] == "station.finished" and isinstance(checks.get("failed"), list)
                              and all(isinstance(name, str) for name in checks["failed"]))


def a_change(change) -> bool:
    """Is this a change as a reading carries one: numbered, and every event it carries an event of its own?"""
    return isinstance(change, dict) and type(change.get("number")) is int and isinstance(change.get("events", []), list) \
        and all(an_event(e, change["number"]) for e in change.get("events", []))


def well_made(reading):
    """A kept reading, with whatever in it this app could not have written left out. None when it is not a reading
    at all (GitHub is then read afresh).

    What is ill made is dropped, never kept and never a reason to stop: an ended change's events are remembered
    and worked from again at every reading (status.gather), so one that is not an event, kept here, would fail
    every reading until somebody able to write to the kept place mended it. A change dropped is simply read from
    GitHub again."""
    if not isinstance(reading, dict) or not isinstance(reading.get("as_of"), str):
        return None
    if any(not isinstance(reading.get(part), list) for part in ("open", "accepted", "closed")):
        return None
    if not isinstance(reading.get("lines"), (list, type(None))) or not isinstance(reading.get("hoppers"), (dict, type(None))):
        return None
    out = {**reading, **{part: [c for c in reading[part] if a_change(c)] for part in ("open", "accepted", "closed")}}
    if reading.get("lines") is not None and not all(isinstance(line, dict) for line in reading["lines"]):
        out["lines"] = None
    found = reading.get("hoppers") or {}
    listed = lambda held: isinstance(held, list) and all(isinstance(i, dict) for i in held)      # noqa: E731
    the_bin = found.get("bin")
    if not (isinstance(found.get("hoppers", []), list) and all(isinstance(h, dict) and listed(h.get("waiting", [])) for h in found.get("hoppers", []))
            and (the_bin is None or (isinstance(the_bin, dict) and listed(the_bin.get("items", []))))):
        out["hoppers"] = None
    return out


def costs_kept(held) -> list[dict]:
    """The kept summaries of cost reports, oldest first: whatever is not one this app wrote left out
    (cost.well_summed), one for a day (the last given), and the newest MAX_COSTS."""
    by_day = {}
    for one in held if isinstance(held, list) else []:
        made = cost.well_summed(one)
        if made:
            by_day[made["day"]] = made
    return [by_day[day] for day in sorted(by_day)][-MAX_COSTS:]


class History:
    """One project's kept history. In memory, and in one file when a path is given. A file that cannot be read is
    treated as empty."""

    def __init__(self, path: pathlib.Path | None = None, keeper=None, name: str = "", say=None):
        # `keeper` (keep.py), for a hosted copy: kept somewhere that outlives the container, under `name`, in place
        # of a file here. What goes wrong with it is told to `say` once each way, and never stops a reading.
        self.path, self.lock = path, threading.Lock()
        self.keeper, self.name, self.say, self.last, self.saving, self.waiting_text, self.told = keeper, name, say or (lambda text: None), None, False, None, set()
        self.steps, self.changes, self.requests, self.waiting, self.reading, self.since, self.costs = {}, {}, {}, {}, None, None, []
        text = None
        if keeper is not None:
            try:
                text = keeper.load(name)
            except Exception as e:  # noqa: BLE001  begun empty: it is a cache
                self._tell("load", str(e) if type(e).__name__ == "KeepError" else f"What was kept could not be read back ({type(e).__name__}).")
        elif path is not None:
            kept.sweep(path)
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, ValueError):
                text = None
        if text is not None:
            # What was kept is not trusted to be well made, wherever it was kept: anything that is not what this
            # app writes is left out, and whatever goes wrong the history begins empty. It is a cache.
            try:
                found = json.loads(text)
                if isinstance(found, dict) and found.get("format") == FORMAT:
                    plain = lambda held: {str(k): v for k, v in held.items()} if isinstance(held, dict) else {}      # noqa: E731
                    self.steps = {k: v for k, v in plain(found.get("steps")).items() if isinstance(v, dict) and isinstance(v.get("when"), str)}
                    self.changes = {k: v for k, v in plain(found.get("changes")).items() if k.isdigit() and isinstance(v, dict)}
                    self.requests = {k: v for k, v in plain(found.get("requests")).items() if k.isdigit() and isinstance(v, dict)}
                    self.waiting = {k: v for k, v in plain(found.get("waiting")).items() if k.isdigit() and isinstance(v, str)}
                    self.since = found.get("since") if isinstance(found.get("since"), str) else None
                    self.reading = well_made(found.get("reading"))
                    self.costs = costs_kept(found.get("costs"))
            except Exception:  # noqa: BLE001  (RecursionError from text nested too deep is one of them)
                self.steps, self.changes, self.requests, self.waiting, self.reading, self.since, self.costs = {}, {}, {}, {}, None, None, []

    def _tell(self, which: str, text: str) -> None:
        if which not in self.told:
            self.told.add(which)
            self.say(text)

    def add_cost(self, report: dict) -> None:
        """Keep a small summary of a cost report just made (cost.summary): the day's, in place of an earlier one of
        the same day. A report that cannot be summed up is not kept, and stops nothing."""
        try:
            made = cost.well_summed(cost.summary(report))
        except Exception:  # noqa: BLE001  the report is the answer; its summary is a convenience
            made = None
        if made:
            with self.lock:
                self.costs = costs_kept([*self.costs, made])

    def cost_history(self) -> list[dict]:
        """The kept summaries of cost reports, oldest first."""
        with self.lock:
            return [dict(one) for one in self.costs]

    def add(self, report: dict, steps: list[dict], changes: dict, shown: bool = True) -> None:
        """Add one reading: its steps, the titles it knows, and the report itself. `shown` False is for a reading
        that is not everybody's to be shown (app.Projects._read): its steps are added, and the reading kept stays
        the one there was."""
        arrived, where, named, whole = waiting_steps(report)
        with self.lock:
            self.since = self.since or report.get("as_of")
            for step in [*steps, *arrived]:
                if not isinstance(step.get("when"), str):
                    continue
                if step.get("request") is not None and step["step"] in ("arrived", "binned"):
                    # A request's moves between a hopper and the bin are told by where it waited at the last
                    # reading. Nothing new when it is where it was. Seen for the first time, it is timed by when it
                    # was made (all that is known). Moved since the last reading, it is timed by this reading, and
                    # says where it came from: out of a hopper into the bin, or out of the bin back to a hopper.
                    number, now_in = str(step["request"]), "bin" if step["step"] == "binned" else step.get("hopper")
                    was_in = self.waiting.get(number)
                    if was_in == now_in:
                        continue
                    if was_in is not None:
                        step = {**step, "when": report["as_of"], "from": was_in}
                    elif any(s.get("request") == step["request"] and s.get("step") == "left" for s in self.steps.values()):
                        step = {**step, "when": report["as_of"]}      # it had left and waits again (reopened): noticed now
                held = self.steps.get(key(step))
                if held and str(held.get("by") or "").startswith("@") and step.get("by") == "a person":
                    step = {**step, "by": held["by"]}    # a reading that could not name the person does not unname them
                self.steps[key(step)] = step             # otherwise the newest reading's account of a step stands (it may know more)
            # A request that waited last time and is not there now has left: taken up, or closed. Said only when
            # this reading named everything that waits, and timed by this
            # reading: when it left between two readings is not known.
            if whole:
                for number in [n for n in self.waiting if n not in where]:
                    step = {"when": report["as_of"], "request": int(number), "step": "left", "from": self.waiting[number]}
                    self.steps.setdefault(key(step), step)
                self.waiting = where
            else:
                self.waiting.update(where)
            self.changes.update({str(n): c for n, c in changes.items()})
            self.requests.update(named)
            for held in (self.changes, self.requests):
                for old in list(held)[:max(0, len(held) - MAX_NAMED)]:
                    del held[old]
            if len(self.steps) > MAX_STEPS:
                for old in sorted(self.steps, key=lambda k: self.steps[k]["when"])[:len(self.steps) - MAX_STEPS]:
                    del self.steps[old]
            if shown:
                self.reading = report

    def note(self, step: dict) -> None:
        """Add one step that did not come from a reading: something a person decided from the app."""
        with self.lock:
            self.steps.setdefault(key(step) + ("|" + str(step["head"]) if step.get("head") else ""), step)      # one for each version sent back

    def asked_ago(self, what: str, of, now: datetime.datetime | None = None, head: str | None = None) -> float | None:
        """How many seconds ago this was last asked for from the app (a release of line `of`, or a go-ahead for
        request `of`), by the notes kept here. None when it never was."""
        now = now or datetime.datetime.now(datetime.timezone.utc)
        want, field = {"release": ("asked_release", "line"), "merge": ("asked_merge", "change"), "send-back": ("asked_send_back", "change"), "review": ("asked_review", "change"),
                       "bin": ("asked_bin", "change"), "unbin": ("asked_unbin", "item")}.get(what, ("go_ahead", "request"))
        # Putting in the bin and taking out undo each other: what was asked last is what counts.
        undo = {"bin": "asked_unbin", "unbin": "asked_bin"}.get(what)
        with self.lock:
            times = [s.get("when") for s in self.steps.values() if s.get("step") == want and s.get(field) == of and (head is None or s.get("head") == head)]
            undone = [s.get("when") for s in self.steps.values() if undo and s.get("step") == undo and (s.get("change") == of or s.get("item") == of)]
        if times and any(isinstance(u, str) and all(isinstance(t, str) and u > t for t in times) for u in undone):
            return None
        read = []
        for t in times:                                  # a note that cannot be read is passed over; it does not hide the others
            try:
                read.append(datetime.datetime.strptime(t, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc))
            except (ValueError, TypeError):
                pass
        return (now - max(read)).total_seconds() if read else None

    def unsure_of_bin(self, number: int) -> bool:
        """Was GitHub's answer lost when change `number` was last sent to the bin from the app?"""
        with self.lock:
            asked = [s for s in self.steps.values() if s.get("step") == "asked_bin" and s.get("change") == number]
        return bool(asked and max(asked, key=lambda s: str(s.get("when"))).get("unsure"))

    def answer(self, report: dict) -> dict:
        """The history as the API gives it: every kept step, oldest first."""
        with self.lock:
            steps = sorted(self.steps.values(), key=lambda s: s["when"])
            return {"from": steps[0]["when"] if steps else report["as_of"], "to": report["as_of"], "days": report.get("days"), "steps": steps,
                    "changes": {int(n): c for n, c in self.changes.items() if n.isdigit()},
                    "requests": {int(n): c for n, c in self.requests.items() if n.isdigit()},
                    "kept": self.path is not None or self.keeper is not None, "kept_since": self.since}

    def save(self) -> None:
        if self.path is None and self.keeper is None:
            return
        with self.lock:
            text = json.dumps({"format": FORMAT, "since": self.since, "steps": self.steps, "changes": self.changes, "requests": self.requests,
                               "waiting": self.waiting, "reading": self.reading, "costs": self.costs})
            if self.keeper is not None:
                # Sent behind the scenes, one at a time, and only when it has changed: nobody waits for it, and a
                # save asked for while one is being sent goes next, the newest only.
                if text == self.last:
                    return
                self.last = text
                if self.saving:
                    self.waiting_text = text
                    return
                self.saving = True
                threading.Thread(target=self._send, args=(text,), daemon=True).start()
                return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = self.path.with_suffix(f".{os.getpid()}.tmp")      # two copies of the app on one project each write their own
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, self.path)
        except OSError:
            pass                                         # a failure to keep it is not a failure of the reading

    def _send(self, text: str) -> None:
        while text is not None:
            try:
                self.keeper.save(self.name, text)
                self.told.discard("save")
            except Exception as e:  # noqa: BLE001  a failure to keep it is not a failure of the reading
                self._tell("save", str(e) if type(e).__name__ == "KeepError" else f"It could not be kept ({type(e).__name__}).")
                with self.lock:
                    self.last = None                     # not kept: the next save tries again even if nothing changed
            with self.lock:
                text, self.waiting_text = self.waiting_text, None
                if text is None:
                    self.saving = False


def history_for(project: str, environ=os.environ) -> History:
    return History(kept.cache_dir(environ) / (project.replace("/", "__") + ".history.json"))
