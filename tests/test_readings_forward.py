"""A copy never hands out a reading made before one it could know of: whichever copy a request reaches, the
readings one person is shown never go backwards. Through a decision and the page's twelve-minute watch after it,
with requests going round two and three copies: on AWS Lambda (factory/on_lambda.py), where every reading is a run
of its own, and on long-lived copies sharing a store. And readings are ordered by a number the store gives each
as it is begun, not by any copy's clock. AWS and GitHub are made up."""
import json
import pathlib
import sys
import time
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
import test_on_lambda as lam  # noqa: E402
import test_shared_rooms as rooms  # noqa: E402
from factory import app, on_lambda, shared, store  # noqa: E402

SHOP = lam.SHOP


class OnLambda(unittest.TestCase):
    def watch(self, copies, look_between=True):
        world = lam.Function(self)
        copies = [world.copy() for _ in range(copies)]
        wall = [time.time()]

        def later(seconds):
            wall[0] += seconds
            for copy in copies:
                copy.ready()
                copy.signins.own_clock.clock = lambda: wall[0]
                for room in copy.signins.rooms.values():
                    room.clock = lambda: wall[0]
        later(0)
        mine, turn, shown = world.sign_in(copies[0]), [0], []

        def ask(what, method="GET", body=None):
            copy = copies[turn[0] % len(copies)]          # each request reaches the next copy
            turn[0] += 1
            status, said, _, _ = lam.read(copy(lam.event(method, f"/api/v1/projects/{SHOP}/{what}", lam.OWN if method == "POST" else (), body, cookies=(mine,))))
            if what.startswith("state") and status == 200:
                shown.append((said["serial"], bool(said.get("reading"))))
            return status, said

        def run():
            copies[turn[0] % len(copies)](on_lambda.JOBS)
        ask("state"), run()
        for _ in range(len(copies)):                     # every copy has shown this person the first reading, and holds it as theirs
            ask("state")
        self.assertEqual(ask("go-ahead", "POST", b'{"request": 7}')[0], 200)
        later(20)
        for n in range(24):                              # the page's watch: an ask for a new reading every half minute, for twelve
            ask("state?watch=1")
            if look_between:
                ask("state"), ask("history")
            run()
            later(30)
        return world, [serial for serial, _ in shown]

    def test_with_two_copies_and_with_three_the_readings_shown_never_go_backwards(self):
        for copies in (2, 3):
            for look_between in (True, False):
                world, shown = self.watch(copies, look_between)
                self.assertEqual(shown, sorted(shown), (copies, shown))
                self.assertEqual(len(world.read), 1 + 5, copies)               # the first reading, and five in the watch's twelve minutes
                self.assertEqual(shown[-1], 6)
                self.doCleanups()

    def test_a_copys_own_reading_from_before_a_newer_one_is_not_handed_out_once_both_have_aged(self):
        world = lam.Function(self)
        a, b = world.copy(), world.copy()
        mine = world.sign_in(a)
        get = lambda copy, what="state": lam.read(copy(lam.event("GET", f"/api/v1/projects/{SHOP}/{what}", cookies=(mine,))))      # noqa: E731
        get(a), a(on_lambda.JOBS)                        # a made reading 1 as this person, and holds it as theirs
        self.assertEqual(get(a)[1]["serial"], 1)
        get(b, "state?fresh=1"), b(on_lambda.JOBS)       # b made reading 2
        self.assertEqual(get(b)[1]["serial"], 2)
        for copy in (a, b):                              # both have aged
            copy.signins.own_clock.last += app.KEPT_SECONDS + 1
            for room in copy.signins.rooms.values():
                room.clock = lambda: time.time() + app.KEPT_SECONDS + 1
        status, said, _, _ = get(a)
        self.assertEqual((status, said["serial"], said["reading"]), (200, 2, True))      # a hands out 2, the latest it can know of, while 3 is made: not its own 1
        self.assertNotIn("github", said)                 # (what reading 2 cost is its maker's to be told)


class LongLived(unittest.TestCase):
    def test_copies_that_read_for_themselves_never_show_an_earlier_reading_either(self):
        for copies in (2, 3):
            world = rooms.World(self, copies=copies)
            ann, turn, shown = world.sign_in(), [0], []

            def ask(what="state", query=""):
                copy = world.copies[turn[0] % copies]
                turn[0] += 1
                mine = copy.signins.projects_for(ann)
                status, said = app.answer(mine, f"/api/v1/projects/{rooms.SHOP}/{what}{query}", {})
                if what == "state":
                    shown.append(said["serial"])
            for _ in range(copies + 1):
                ask()
            self.assertEqual(world.copies[0].press(ann, 7)[0], 200)
            world.later(20)
            for _ in range(24):
                ask(query="?watch=1"), ask(), ask("history")
                world.later(30)
            self.assertEqual(shown, sorted(shown), (copies, shown))
            self.assertGreater(shown[-1], 2)
            self.doCleanups()


class TheOrder(unittest.TestCase):
    def test_readings_are_ordered_by_the_stores_number_and_not_by_the_time_a_copy_wrote_in_them(self):
        early, late = {"as_of": "2030-01-01T00:00:00Z", "serial": 4}, {"as_of": "2026-01-01T00:00:00Z", "serial": 5}      # 4 was dated by a copy whose clock is years ahead
        self.assertIs(shared.later_of(early, late), late)
        self.assertIs(shared.later_of(late, early), late)
        unnumbered = {"as_of": "2026-06-01T00:00:00Z"}   # (kept before readings were numbered: by the time written in them, as it always was)
        self.assertIs(shared.later_of(unnumbered, late), unnumbered)
        self.assertIs(shared.later_of(None, late), late)
        self.assertIs(shared.later_of(late, None), late)
        self.assertIs(shared.later_of(late, {"not": "a reading"}), late)

    def test_a_reading_dated_by_a_clock_that_is_ahead_does_not_stand_over_a_later_one(self):
        world = rooms.World(self, copies=2)
        a, b = world.copies
        ann = world.sign_in()
        a.ask(ann, "state")
        history = b.signins.rooms[rooms.SHOP].history
        history.catch_up()
        ahead = {**world.kept_history()["reading"], "as_of": "2099-01-01T00:00:00Z"}       # reading 1, as a copy an age ahead would have dated it
        history.add(ahead, [], {})
        history.save()
        self.assertEqual(world.kept_history()["reading"]["as_of"], "2099-01-01T00:00:00Z")
        world.later(app.KEPT_SECONDS + 1)
        a.ask(ann, "state")                              # reading 2, dated now
        kept = world.kept_history()["reading"]
        self.assertEqual((kept["serial"], kept["as_of"] < "2099"), (2, True))
        self.assertEqual(world.room()["newest"]["serial"], 2)


class IsItAnybodys(unittest.TestCase):
    def test_a_lease_can_be_looked_at_without_being_taken_in_memory_and_in_dynamodb(self):
        now, table = [1000.0], made_up_aws.Table()
        for kept in (store.Memory(clock=lambda: now[0]), store.Dynamo(table.name, table.region, "floor.example.com", access=lambda: made_up_aws.ACCESS, opener=table, clock=lambda: now[0])):
            self.assertFalse(kept.leased("job/reading/x"))
            self.assertTrue(kept.lease("job/reading/x", "me", 60))
            self.assertTrue(kept.leased("job/reading/x"))
            self.assertTrue(kept.lease("job/reading/x", "me", 60))            # looking took nothing: it is still its owner's
            self.assertFalse(kept.lease("job/reading/x", "you", 60))
            now[0] += 61
            self.assertFalse(kept.leased("job/reading/x"))                    # lapsed
            self.assertTrue(kept.lease("job/reading/x", "you", 60))
            kept.release("job/reading/x", "you")
            self.assertFalse(kept.leased("job/reading/x"))
            kept.put("a-value", {"owner": "not a lease"})
            self.assertFalse(kept.leased("a-value"))
            now[0] = 1000.0
        self.assertEqual({op for op, name, *_ in table.asked if "leased" in name}, set())
        self.assertNotIn("UpdateItem", [op for op, name, body, _ in table.asked if name.endswith("a-value")])


if __name__ == "__main__":
    unittest.main()
