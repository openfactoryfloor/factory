"""From GitHub's delivery to an open page, in seconds, on the made-up Lambda floor that is told by GitHub and keeps the
stored copy: the real reading, through the real copy, of the made-up busy project, with the made-up clock moved on by
every question GitHub is asked. A question takes what one took on a real floor of 256 MB on 31 December 2026, all of the
floor's own work included: 54 of them, 8.6 seconds. AWS and GitHub are made up."""
import json
import os
import pathlib
import sys
import threading
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from factory import app, config, copied, keep, kept, shared, status, store  # noqa: E402
REAL_HUB, REAL_GATHER, REAL_PARSE, REAL_COST, REAL_NAMED = kept.KeptHub, status.gather, config.parse, app.Projects.cost, store.named      # (before a fixture replaces them)
import made_up_busy as mb  # noqa: E402
import test_github_news as told  # noqa: E402
import test_listed as tl  # noqa: E402
from factory import news  # noqa: E402

SAY = os.environ.get("FACTORY_SAY_FIGURES")      # set: the seconds are printed
QUESTION = 8.6 / 54                      # seconds
DELIVERED, STARTS = 1.3, 0.5             # from a change to its mark; from a reading asked for to its beginning
SHOP, SHOP_ID = told.SHOP, told.SHOP_ID


class Seconds(told.Told):
    def __init__(self, test):
        super().__init__(test, FACTORY_COPY="dynamodb://factory-floor", FACTORY_CHECK_OFTEN="1")
        self.busy, self.lock = mb.Busy(), threading.Lock()
        self.busy.repo.update(id=SHOP_ID, private=False, visibility="public")
        self.wire = mb.GitHub(self.busy)

        def ask(req, timeout=None):
            with self.lock:
                self.wall[0] += QUESTION
                return self.wire(req, timeout)

        def named(*a, **k):                              # (the project's own "now" is a day in March: what lapses, lapses by it)
            found = REAL_NAMED(*a, **k)
            found.clock = lambda: self.wall[0]
            return found

        def gather(*a, **k):
            now = mb.datetime.datetime.fromtimestamp(self.wall[0], mb.datetime.timezone.utc)
            return REAL_GATHER(*a, **{**k, "now": now})
        for patch in (mock.patch.object(store, "named", named), mock.patch.object(kept, "KeptHub", lambda name, token, held=None, opener=None: REAL_HUB(name, token, held or kept.Store(), opener=ask)),
                      mock.patch.object(app.status, "gather", gather), mock.patch.object(app.config, "parse", REAL_PARSE),
                      mock.patch.object(app.Projects, "cost", REAL_COST)):
            patch.start()
            test.addCleanup(patch.stop)
        self.wall[0] = mb.NOW.timestamp()
        self.copy = self.new_copy()
        self.mine = self.sign_in()[2]
        self.later(1)

    def when(self):
        return mb.at((mb.NOW.timestamp() - self.wall[0]) / 60)

    def request(self, number, labels=("feature",), state="open"):
        self.busy.issues[number] = {"number": number, "title": f"Request {number}", "state": state, "labels": [{"name": name} for name in labels], "created_at": self.when(), "updated_at": self.when(),
                                    "user": {"login": "bob", "type": "User", "id": 8}, "author_association": "COLLABORATOR", "body": "words"}

    def second(self):
        """One second of an open page: it asks whether the floor has changed; a reading that asks for is then made."""
        self.later(1)
        asked = len(self.world.api.invoked)
        self.about(self.mine, SHOP, "version")
        if len(self.world.api.invoked) > asked:
            self.later(STARTS)
            self.copy(tl.named(SHOP))

    def shows(self, number):
        said = self.about(self.mine, SHOP, "state")[1]
        return f'"Request {number}"' in json.dumps(said["hoppers"])

    def told(self, number):
        marks = store.named(told.NEWS["FACTORY_GITHUB_NEWS"], os.environ, space=self.host)
        news.leave(marks, SHOP_ID, self.wall[0], about={"changes": [number]})

    def until(self, change, right, about):
        """A change on GitHub: the seconds from it until the page shows it (300 at the most)."""
        began = self.wall[0]
        change()
        self.later(DELIVERED)
        self.told(about)
        while self.wall[0] - began < 300:
            self.second()
            if right():
                break
        return self.wall[0] - began

    def quiet(self, seconds):
        ends = self.wall[0] + seconds
        while self.wall[0] < ends:
            self.second()


class FromGitHubToThePage(unittest.TestCase):
    def setUp(self):
        self.floor = Seconds(self)
        self.floor.told(100)                             # (the floor has been told of this project before: what came since is then known)
        self.floor.later(60)
        self.floor.about(self.floor.mine, SHOP, "state")
        self.floor.copy(tl.named(SHOP))                  # the first reading there is: it pays for everything
        self.assertGreater(self.floor.wire.paid, 200)

    def test_a_request_opened_and_closed_and_one_labelled_later_are_each_shown_in_seconds(self):
        """As it was measured on the owner's floor, where the first took 92 seconds and the second over 100."""
        floor = self.floor
        floor.quiet(30)                                  # half a minute after the copy was switched on
        opened = floor.until(lambda: floor.request(20), lambda: floor.shows(20), 20)
        floor.quiet(20)
        closed = floor.until(lambda: floor.request(20, state="closed"), lambda: not floor.shows(20), 20)
        floor.request(21, labels=())
        floor.quiet(150)
        self.assertFalse(floor.shows(21))
        labelled = floor.until(lambda: floor.request(21), lambda: floor.shows(21), 21)
        if SAY:
            sys.__stdout__.write(f"opened {opened:.1f}, closed {closed:.1f}, labelled {labelled:.1f} seconds\n")
        for took in (opened, closed, labelled):
            self.assertLess(took, 6)

    def test_one_that_comes_when_everything_is_due_to_be_asked_does_not_wait_for_it(self):
        floor = self.floor
        floor.quiet(100)
        floor.until(lambda: floor.request(20), lambda: floor.shows(20), 20)
        floor.quiet(copied.WHOLE_SECONDS - 60)           # (whole readings are counted from the last whole one)
        self.assertLess(floor.until(lambda: floor.request(21), lambda: floor.shows(21), 21), 6)
        floor.wire.asked.clear()
        floor.quiet(400)                                 # and everything is asked once it is quiet
        self.assertGreater(len(floor.wire.asked), 150)


class WhatItMayUse(unittest.TestCase):
    """What deliveries have read is never more than the readings' share of the allowance, and a tenth of it once."""

    def test_over_two_hours_whatever_each_reading_costs(self):
        for each in (3, 60, 200, 700):
            now, said, paid = [0.0], {}, []
            room = types.SimpleNamespace(copies=object(), clock=lambda: now[0], glance=lambda: said, owed=0.0)
            cost = {"last_reading": {"paid": each}, "allowance": {"limit": 5000}}
            floor = object.__new__(shared.Projects)
            floor.__dict__.update(room=room, standing="write", _marks=lambda now=now: (now[0] + 9, None), _last_cost=lambda *a: None)
            with mock.patch.object(app.Projects, "_kept_for", lambda *a: 1e9):
                while now[0] < 7200:                     # a delivery every second
                    said = {"newest": {"at": now[0], "cost": cost}, "paid_until": max(now[0], said.get("paid_until", 0)) + app.afforded(cost)}
                    paid.append((now[0], each))
                    wait = floor._kept_for("p", {"as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now[0]))})
                    self.assertGreaterEqual(wait, shared.COPIED_SECONDS)
                    now[0] += wait
            for begins in range(0, 3600, 300):
                self.assertLessEqual(sum(p for at, p in paid if begins <= at < begins + 3600), 1000 + 500 + each, each)

    def played(self, floor, seconds=3600):
        """What GitHub charged for `seconds` of an open page on the real floor, while every open change's record is edited
        and told of, one each second."""
        floor.wire.counted()
        ends, n, words = floor.wall[0] + seconds, 0, [said[0]["body"] for said in floor.busy.comments.values()]
        while floor.wall[0] < ends:
            n += 1
            number = 100 + n % 12
            floor.busy.comments[number][0].update(body=f"{words[number - 100]}\n- Once more, {n}.", updated_at=floor.when())
            floor.busy.prs[number]["updated_at"] = floor.when()
            floor.told(number)
            floor.second()
        return floor.wire.counted()[0]

    def room(self, floor):
        return next(room for room in floor.copy.signins.rooms.values() if room.project == SHOP)

    def begun(self):
        floor = Seconds(self)
        floor.told(100)
        floor.later(60)
        floor.about(floor.mine, SHOP, "state")
        floor.copy(tl.named(SHOP))
        return floor

    def test_a_reading_is_written_down_as_it_was_charged(self):
        floor = self.begun()
        paid = floor.wire.counted()[0]
        self.assertGreater(paid, 200)
        self.assertAlmostEqual(self.room(floor).glance()["paid_until"], floor.wall[0] + paid * 3600 / 1000, delta=60)

    def test_a_played_hour_stays_within_it_whatever_cannot_be_written(self):
        """A fifth of the allowance, a tenth more once, and one reading (the fullest is under 300)."""
        real = shared.Room.alter

        def uncharged(room, how):                        # the store takes everything but what was charged
            def without(said):
                new = how(json.loads(json.dumps(said)))
                if new is not None and new.get("paid_until") != said.get("paid_until"):
                    raise store.Unreachable("made up")
                return new
            return real(room, without)
        spent = {}
        for name, broken in (("nothing", None), ("the history", mock.patch.object(keep.Bucket, "store", side_effect=keep.KeepError("made up"))), ("the account", mock.patch.object(shared.Room, "alter", uncharged))):
            with self.subTest(cannot=name):
                floor = self.begun()
                if broken is not None:
                    broken.start()
                    self.addCleanup(broken.stop)
                spent[name] = self.played(floor)
                if broken is not None:
                    broken.stop()
                self.assertLess(spent[name], 1000 + 500 + 300)
        if SAY:
            sys.__stdout__.write(f"charged in an hour: {spent}\n")

    def test_a_reading_that_did_not_end_is_charged_too(self):
        floor = self.begun()
        room = self.room(floor)
        before = room.glance()["paid_until"]
        floor.quiet(copied.WHOLE_SECONDS + 60)
        floor.busy.prs[103]["updated_at"] = floor.when()
        with mock.patch.object(shared.app, "history", side_effect=ValueError("made up")):
            floor.told(103)
            floor.quiet(20)
        self.assertGreater(room.glance()["paid_until"], before)


if __name__ == "__main__":
    unittest.main()
