"""A floor whose table begins afresh while its kept history stays. Moving a floor to an address of its own does that:
everything in the table is under the address, and the history is in the floor's folder of the bucket, which is not. The
numbers readings are ordered by then began at 1 again, under a kept reading numbered 10, and that one was shown as the
newest, with nothing said, until ten more had been made. On the made-up Lambda floor that GitHub's deliveries are marked
for (tests/test_github_news.py). AWS and GitHub are made up."""
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_github_news as told  # noqa: E402
import test_listed as tl  # noqa: E402
from made_up_http import HTTPError  # noqa: E402  (GitHub's errors, made up: this holds nothing open)
from factory import app, config, shared, store  # noqa: E402

SHOP = tl.SHOP


class TheTableBeginsAfresh(unittest.TestCase):
    def setUp(self):
        self.floor = told.Told(self, FACTORY_CHECK_OFTEN="1")
        self.sign_in()
        for n in range(10):                              # ten readings at the old address
            self.look(400)
        self.old = self.state()
        self.assertEqual((self.old["serial"], self.old.get("reading")), (10, None))
        # The move: every item is under the old address, and none of them is found from the new one. The bucket is as it was.
        self.floor.later(18 * 3600)
        self.floor.world.table.items.clear()
        self.floor.copy, self.other = self.floor.new_copy(), self.floor.new_copy()
        self.floor.put(SHOP)
        self.sign_in()
        self.floor.paid = 60                             # a copy that has just started pays for a whole reading: no other for 216 seconds

    def sign_in(self):
        self.mine = self.floor.sign_in()[2]

    def look(self, seconds, copy=None):
        self.floor.later(seconds)
        for room in getattr(self, "other", self.floor.copy).signins.rooms.values():
            room.clock = lambda: self.floor.wall[0]
        self.floor.about(self.mine, SHOP, "state"), self.floor.copy(tl.named(SHOP))      # a page asks, and what it left to be done is done, by the first copy

    def state(self, copy=None):
        status, said = self.floor.about(self.mine, SHOP, "state", copy)
        self.assertEqual(status, 200, said)
        return said

    def test_the_first_reading_after_it_is_the_newest_on_every_copy(self):
        self.look(1)                                     # the reading of 18 hours ago is shown, and a newer one made
        self.floor.later(1)
        for copy in (self.floor.copy, self.other):
            said = self.state(copy)
            self.assertGreater(said["as_of"], self.old["as_of"])
            self.assertEqual((said["serial"], said.get("reading")), (11, None))
        self.assertEqual(self.floor.world.log().count("had begun again below the kept one's (10), so this one is number 11."), 1)

    def test_a_delivery_after_it_brings_a_newer_one_and_the_word_moves(self):
        self.look(1)
        self.state(self.other)
        was = self.floor.about(self.mine, SHOP, "version", self.other)[1]["version"]
        self.floor.came()
        self.look(300)
        self.floor.later(5)
        self.assertNotEqual(self.floor.about(self.mine, SHOP, "version", self.other)[1]["version"], was)
        self.assertEqual(self.state(self.other)["serial"], 12)

    def test_a_store_that_will_not_count_on_leaves_it_to_the_times(self):
        real = store.Dynamo.count

        def once(table, key, by=1, until=None):
            if key.startswith("made/") and by > 1:
                raise store.Unreachable("made up")
            return real(table, key, by, until)
        with mock.patch.object(store.Dynamo, "count", once):
            self.look(1)
        said = self.state(self.other)
        self.assertGreater(said["as_of"], self.old["as_of"])
        self.assertNotIn("serial", said)
        self.assertEqual(self.floor.world.log().count(f"The store would not number a reading of {SHOP} (Unreachable): it is ordered by its time.\n"), 1)


class WhatTheLogSays(unittest.TestCase):
    """A reading left to be done that goes wrong is said in the server's log, and one that goes well is not."""

    def setUp(self):
        self.floor = told.Told(self)
        self.mine = self.floor.sign_in()[2]

    def look(self, seconds=1):
        self.floor.later(seconds)
        self.floor.about(self.mine, SHOP, "state")
        before = len(self.floor.world.log())
        self.floor.copy(tl.named(SHOP))
        return self.floor.world.log()[before:]

    def test_one_that_goes_well_says_nothing(self):
        self.look()                                      # (the first says no history is kept yet)
        self.assertEqual(self.look(400), "")
        self.assertEqual(len(self.floor.world.read), 2)

    def test_one_that_fails_says_why_and_not_twice_running(self):
        def wrong(gh):
            raise RuntimeError("words of its own")
        self.floor.world.read_how = wrong
        self.assertIn(f"The reading of {SHOP} failed: ", self.look())
        self.assertNotIn("failed", self.look(400))
        self.floor.world.read_how = None
        self.look(400)
        self.floor.world.read_how = wrong
        self.assertIn(f"The reading of {SHOP} failed: ", self.look(400))
        self.assertNotIn("words of its own", self.floor.world.log())

    def test_what_a_repository_wrote_is_told_to_whoever_asked_and_never_to_the_log(self):
        forged = f"The reading of {SHOP} was dropped"
        for wrong, sort in ((config.ConfigError(f"unknown key STATION\n{forged}\r\x1b[2K\u2028\u202e" + "x" * 10_000), "the factory file cannot be used"),
                            (HTTPError("https://api.github.com/STATION", 403, f"STATION\n{forged}", {}, None), "GitHub answered 403"),
                            (KeyError(f"STATION\n{forged}"), "KeyError")):
            def fail(gh, wrong=wrong):
                raise app.CannotAnswer(str(wrong)) from wrong
            self.floor.world.read_how = fail
            said = self.look(400)
            self.assertEqual(said, f"The reading of {SHOP} failed: {sort}.\n")
        self.assertNotIn("STATION", self.floor.world.log())
        self.assertIn("STATION", self.floor.about(self.mine, SHOP, "state")[1]["error"])      # whoever asked is told the words

    def test_whatever_it_is_given_the_log_has_one_line_of_it_and_a_short_one(self):
        before = len(self.floor.world.log())
        self.floor.copy.signins.rooms[SHOP].tell("a\nThe reading of x failed\r\x1b[2K\u2028\u202e\x00" + "x" * 10_000)
        said = self.floor.world.log()[before:]
        self.assertEqual((said.count("\n"), len(said.splitlines()), len(said)), (1, 1, app.LOG_MOST + 1))
        self.assertTrue(said[:-1].isprintable())

    def test_one_that_did_not_end_or_whose_ending_was_not_written_is_said(self):
        self.look()
        real = shared.Room.alter

        def refused(room, how):
            if how.__name__ == "done":
                raise store.Unreachable("made up")
            return real(room, how)
        with mock.patch.object(shared.Room, "alter", refused):
            self.assertIn(f"That the reading of {SHOP} ended could not be written in the store (Unreachable).", self.look(400))
        said = self.look()
        self.assertIn(f"The reading of {SHOP} was begun before and did not end: begun again (time 2 of {shared.JOB_TRIES}).", said)
        self.assertTrue(self.floor.about(self.mine, SHOP, "state")[1]["as_of"])

    def test_one_left_by_somebody_signed_out_is_dropped_and_said(self):
        self.look()
        self.floor.later(400)
        self.floor.about(self.mine, SHOP, "state")
        self.floor.copy.signins.out(self.mine.partition("=")[2])
        self.floor.copy(tl.named(SHOP))
        self.assertIn(f"The reading of {SHOP} was dropped: whoever asked for it is signed out, or is not let in.", self.floor.world.log())

    def test_one_left_for_another_repository_than_the_record_now_names_is_dropped_and_said(self):
        floor = self.floor
        floor.about(self.mine, SHOP, "state")            # left for the shop's repository, 101
        jobs = floor.new_copy()
        real, room = jobs.signins.rooms.get, jobs.signins.rooms.get(SHOP)
        floor.gh.repos[SHOP]["id"] = 999                 # the name is another repository's now, and its record is put again
        floor.put(SHOP, number=999)
        jobs.signins.serving.held = {}
        first = []                                       # the run finds the room the job was left in; the person's floor is then the new repository's
        jobs.signins.rooms.get = lambda project, default=None: first.pop() if first else real(project, default)
        room.clock = lambda: floor.wall[0]
        words = f"The reading of {SHOP} was dropped: it was left for another repository than the project's record now names.\n"
        first.append(room), jobs(tl.named(SHOP))
        self.assertEqual((floor.jobs(SHOP, 101), words in floor.world.log()), (["reading"], False))      # (just left: it may be told better in a moment)
        floor.later(shared.JOB_START + 1)
        first.append(room), jobs(tl.named(SHOP))
        self.assertEqual((floor.jobs(SHOP, 101), floor.world.log().count(words), floor.world.read), ([], 1, []))      # and never done


if __name__ == "__main__":
    unittest.main()
