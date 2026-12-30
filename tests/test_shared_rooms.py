"""Several copies of a hosted server sharing one store (factory/shared.py): what the people let in to a project
share. Decisions (asked once, one at a time), the shared reading, the history, the cost report, and what is left
to be done later (jobs), with requests going to whichever copy. DynamoDB, S3, KMS and GitHub are all made up."""
import datetime
import http.client
import http.server
import json
import pathlib
import random
import sys
import threading
import time
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
import test_shared_sign_ins as signing  # noqa: E402  (its made-up GitHub sign-in, and a copy's own line to the store)
import test_stay_signed_in as before  # noqa: E402
from factory import app, decide, keep, kms, shared, store  # noqa: E402

NAME, SERVER, T0 = signing.NAME, signing.SERVER, signing.T0
SHOP = "example/shop"
WRITE, READ = {"push": True, "pull": True}, {"pull": True}
Died, together = signing.Died, signing.together


class World:
    """Copies of the server, and everything they share: the table, the bucket, KMS, GitHub's sign-in, and a
    made-up GitHub for the project itself, which counts what it is asked and by whom."""

    def __init__(self, test, copies=2, let_in="write"):
        self.now, self.table, self.s3, self.kms, self.gh = [T0], made_up_aws.Table(), made_up_aws.Bucket(), before.Kms(), signing.GitHub()
        self.rights, self.read, self.sent, self.costed, self.let_in, self.cookies = {}, [], [], [], let_in, []
        self.read_gate, self.reading, self.send, self.cost_how = None, threading.Event(), None, None
        world = self

        class Hub:
            def __init__(self, repo, token):
                self.repo, self.token, self.counts, self.allowance = repo, token, {"asked": 3, "free": 1, "paid": 2}, None

            def _request(self, method, path, body=None, accept=None):
                return b"version: 1\n"

            def raw_file(self, path, ref):
                return "version: 1\n"

            def get(self, path):
                right = world.rights.get(self.token, WRITE)
                if right == "down":
                    raise OSError("unreachable")
                return {"permissions": right}
        self.Hub = Hub

        def gather(gh, cfg, days, keep_events=True, remembered=None):
            world.reading.set()
            if world.read_gate is not None:
                world.read_gate.wait(5)
            if callable(world.read_how):
                world.read_how(gh)
            world.read.append(gh.token)
            n = len(world.read)
            return {"days": 7, "rules": "r", "open": [], "accepted": [], "closed": [], "lines": None, "repository": gh.repo,
                    "as_of": datetime.datetime.fromtimestamp(world.now[0] + n, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        self.read_how = None

        def go_ahead(gh, cfg, report, number, opener, shown=None):
            if number >= 9000:
                raise decide.Refused("That request is not waiting.")      # refused before anything is sent
            if world.before_send is not None:
                world.before_send(number)
            decide.send(gh, f"issues/{number}/labels", {"labels": ["go-ahead"]}, opener)      # the real sending, through the person's own opener
            return {"did": "go-ahead", "request": number}

        def github(req, timeout=60):                     # GitHub itself, made up: what reaches here was sent
            number = int(req.full_url.split("/issues/")[1].split("/")[0])
            world.sent.append((req.get_header("Authorization").split()[1], number))
            if world.send is not None:
                world.send(None, number)
            return before.Resp({})
        self.github, self.before_send = github, None

        def cost_gather(gh, cfg, days, prices, exact):
            if callable(world.cost_how):
                world.cost_how(gh)
            world.costed.append(gh.token)
            return {"made": len(world.costed), "days": days}
        for patch in (mock.patch.object(app.status, "gather", gather), mock.patch.object(app.config, "parse", lambda text: {}),
                      mock.patch.object(app.decide, "go_ahead", go_ahead), mock.patch.object(app.cost, "gather", cost_gather),
                      mock.patch.object(shared, "ACT_WAIT", 0.3), mock.patch.object(app, "COST_WAIT", 0.2), mock.patch.object(shared, "BEAT", 3600)):
            patch.start()
            test.addCleanup(patch.stop)
        self.copies = [Copy(self, letter) for letter in "ABCDEFGH"[:copies]]

    def sign_in(self, begin=None, finish=None):
        begin, finish = begin or self.copies[0], finish or self.copies[0]
        held, url = begin.signins.start()
        how, sid, _ = finish.signins.came_back(held, signing.World.state(url), "the-code")
        assert how == "", how
        self.cookies += [held, sid]
        return sid

    def later(self, seconds):
        self.now[0] += seconds

    def room(self):
        return json.loads(self.table.items[f"{NAME}|room/{SHOP}"]["value"]["S"])

    def kept_history(self):
        return json.loads(self.s3.held["/floors/history.json"])


class Copy:
    def __init__(self, world, letter):
        self.world, self.letter, self.wire, self.said, self.runs = world, letter, signing.Wire(world.table), [], "now"
        clock = lambda: world.now[0]      # noqa: E731
        self.store = store.Dynamo(world.table.name, world.table.region, NAME, access=lambda: made_up_aws.ACCESS, opener=self.wire, clock=clock)
        self.s3_dead = False

        def s3(req, timeout):
            if self.wire.dead or self.s3_dead:
                raise Died()
            return world.s3(req, timeout)
        when = lambda: datetime.datetime.fromtimestamp(world.now[0], datetime.timezone.utc)      # noqa: E731
        self.place = keep.Bucket(world.s3.name, "floors", world.s3.region, access=lambda: made_up_aws.ACCESS, opener=s3, clock=when)
        key = kms.Key(before.KEY, "eu-west-2", access=lambda: made_up_aws.ACCESS, opener=world.kms, clock=when)

        def make(token):
            mine = app.Floors(token, clock=clock, whoami=lambda: {"login": "person-" + token[-5:], "name": None})
            mine.floors = {SHOP: shared.Projects({SHOP: token}, clock=clock, hub=world.Hub, room=self.signins.rooms[SHOP], whoami=mine.whoami, deciding=True, opener=world.github)}
            return mine

        def start(work):                                 # what is left to be done: done there and then, or by nobody (until somebody runs the jobs)
            if self.runs == "now":
                work()
        self.signins = shared.SignIns("Iv1.client", SHOP, self.store, key, SERVER, opener=world.gh, clock=clock, make=make, let_in=world.let_in, secret=signing.SECRET_MARK,
                                      say=self.said.append, places={SHOP: (self.place, "history.json", "cost.json")}, start=start, deciding=True)
        self.signins.rooms[SHOP].own_clock = clock
        self.callers = shared.Callers(self.store, most=50, clock=clock)

    def ask(self, sid, what):
        mine = self.signins.projects_for(sid)
        return app.answer(mine, f"/api/v1/projects/{SHOP}/{what}", {}) if mine is not None else (401, {})

    def press(self, sid, number, what="go-ahead"):
        mine = self.signins.projects_for(sid)
        if mine is None:                                 # as the handler answers somebody it cannot take to be signed in
            return 401, {"error": "Sign in with GitHub first."}
        return app.act(mine, f"/api/v1/projects/{SHOP}/{what}", {}, json.dumps({"request": number}).encode())


class Rooms(unittest.TestCase):
    copies = 2

    def setUp(self):
        self.world = World(self, self.copies)
        self.a, self.b = self.world.copies[:2]
        self.ann, self.bob = self.world.sign_in(self.a, self.b), self.world.sign_in(self.b, self.a)
        self.addCleanup(self.nothing_secret_is_kept_or_said)
        hook = threading.excepthook
        threading.excepthook = lambda args: None if args.exc_type is Died else hook(args)      # a copy that has died says nothing more, in any thread
        self.addCleanup(lambda: setattr(threading, "excepthook", hook))

    def nothing_secret_is_kept_or_said(self):
        kept, said = self.world.table.texts() + self.world.s3.texts(), "\n".join(line for one in self.world.copies for line in one.said)
        for secret in (*self.world.gh.issued, *self.world.cookies, signing.SECRET_MARK, made_up_aws.ACCESS["secret"], made_up_aws.ACCESS["token"]):
            self.assertNotIn(secret, kept)
            self.assertNotIn(secret, said)

    def token(self, sid):
        return self.a.signins.projects_for(sid).token


class Decisions(Rooms):
    def test_the_same_thing_pressed_on_two_copies_one_after_the_other_is_sent_once(self):
        self.assertEqual(self.a.press(self.ann, 7)[0], 200)
        code, said = self.b.press(self.bob, 7)
        self.assertEqual(code, 409)
        self.assertIn("already asked for from here", said["error"])
        self.assertEqual(self.world.sent, [(self.token(self.ann), 7)])
        self.world.later(app.ASKED_SECONDS)              # a quarter of an hour on, it may be asked again, on any copy
        with mock.patch.object(shared.History, "asked_ago", lambda *a, **k: None):      # (the note in the history is timed by the wall's own clock, which this test does not move)
            self.assertEqual(self.b.press(self.bob, 7)[0], 200)

    def test_the_same_thing_pressed_on_two_copies_at_the_same_instant_is_sent_once_every_time(self):
        third = Copy(self.world, "C")
        cat = self.world.sign_in(third, third)
        for number in range(100, 112):
            answers = together(lambda: self.a.press(self.ann, number), lambda: self.b.press(self.bob, number), lambda: third.press(cat, number))
            self.assertEqual(sorted(code for code, _ in answers), [200, 409, 409], answers)
            self.assertEqual(len([1 for _, sent in self.world.sent if sent == number]), 1)
            self.assertTrue(all("already asked" in said["error"] for code, said in answers if code == 409), answers)

    def test_a_lost_answer_holds_everybody_back_on_every_copy(self):
        def lost(gh, number):
            raise decide.NotKnown("GitHub could not be reached, so it is not known whether this was done. Look on GitHub before trying again.")
        self.world.send = lost
        code, said = self.a.press(self.ann, 7)
        self.assertEqual((code, said.get("not_known")), (409, True))
        self.world.send = None
        for one, who in ((self.b, self.bob), (self.a, self.ann)):
            code, said = one.press(who, 7)
            self.assertEqual(code, 409)
            self.assertIn("already asked", said["error"])
        self.assertEqual(len(self.world.sent), 1)

    def test_what_was_refused_before_anything_was_sent_may_be_asked_again_at_once_on_any_copy(self):
        self.assertEqual(self.a.press(self.ann, 9001)[0], 409)
        code, said = self.b.press(self.bob, 9001)
        self.assertEqual((code, said["error"]), (409, "That request is not waiting."))      # refused for its own reason, not as "already asked"
        self.assertEqual(self.world.sent, [])
        self.assertEqual([name for name in self.world.table.items if "|asked/" in name], [])

    def test_decisions_are_taken_one_at_a_time_across_copies(self):
        gate, sending, order = threading.Event(), threading.Event(), []

        def slow(gh, number):
            order.append(("sent", number))
            if number == 1:
                sending.set()
                gate.wait(5)
            order.append(("done", number))
        self.world.send = slow
        with mock.patch.object(shared, "ACT_WAIT", 5):
            first = threading.Thread(target=lambda: self.a.press(self.ann, 1))
            first.start()
            self.assertTrue(sending.wait(5))
            second = threading.Thread(target=lambda: self.b.press(self.bob, 2))
            second.start()
            second.join(0.3)
            self.assertEqual(order, [("sent", 1)])       # B's decision is waiting for its turn
            gate.set()
            first.join(5), second.join(5)
        self.assertEqual(order, [("sent", 1), ("done", 1), ("sent", 2), ("done", 2)])

    def test_a_decision_that_cannot_have_its_turn_is_refused_and_nothing_is_sent(self):
        self.assertTrue(self.a.store.lease(f"acting/{SHOP}", "somebody-else", 60))
        code, said = self.b.press(self.bob, 7)
        self.assertEqual(code, 409)
        self.assertIn("nothing was sent", said["error"])
        self.assertEqual(self.world.sent, [])
        self.assertEqual(self.b.press(self.bob, 7)[0], 409)
        self.world.later(61)                             # the lease lapses: whoever held it died, or was frozen
        self.assertEqual(self.b.press(self.bob, 7)[0], 200)

    def test_a_copy_that_dies_in_the_middle_of_a_decision_holds_that_thing_back_and_nothing_else_for_long(self):
        def dies(gh, number):
            self.a.wire.dead = True                      # sent to GitHub, perhaps; and A is gone before it could say so
            raise Died()
        self.world.send = dies
        with self.assertRaises(Died):
            self.a.press(self.ann, 7)
        self.world.send = None
        code, said = self.b.press(self.bob, 7)
        self.assertEqual(code, 409)                      # (A still holds the turn: nothing is sent)
        self.world.later(shared.LEASE + 1)
        code, said = self.b.press(self.bob, 7)
        self.assertEqual((code, said.get("not_known")), (409, True))           # the turn has lapsed; the mark A wrote before sending has not
        self.assertIn("may already have been asked for", said["error"])        # and the words say no more than is known:
        self.assertIn("not known whether it was sent", said["error"])          # sending had begun, and nothing says how it ended
        self.assertNotIn("This was already asked for", said["error"])
        self.assertEqual(self.b.press(self.bob, 8)[0], 200)      # anything else may be decided
        self.assertEqual([number for _, number in self.world.sent], [7, 8])

    def test_a_copy_that_dies_after_writing_its_mark_and_before_sending_holds_nothing_back_once_its_turn_has_lapsed(self):
        def dies(number):
            self.a.wire.dead = True                      # marked as being asked for; A is gone before anything was sent
            raise Died()
        self.world.before_send = dies
        with self.assertRaises(Died):
            self.a.press(self.ann, 7)
        self.world.before_send = None
        code, said = self.b.press(self.bob, 7)
        self.assertEqual(code, 409)
        self.assertIn("nothing was sent", said["error"])                       # A still holds the turn, as far as anybody can tell
        self.world.later(shared.LEASE + 1)
        self.assertEqual(self.b.press(self.bob, 7)[0], 200)                    # its sending never began, so nothing was sent: it is not "already asked"
        self.assertEqual(self.world.sent, [(self.b.signins.projects_for(self.bob).token, 7)])

    def test_a_copy_frozen_in_the_middle_of_a_decision_for_longer_than_its_turn_sends_nothing_when_it_wakes(self):
        seen = []

        def frozen(number):
            if number == 7:                              # A holds the turn and has checked the reading; and is frozen for over a minute
                self.world.before_send = None
                self.world.later(shared.LEASE + 3)
                seen.append(self.b.press(self.bob, 8)[0])                      # meanwhile another decision has its turn, and the floor moves on
        self.world.before_send = frozen
        code, said = self.a.press(self.ann, 7)           # A wakes, and is about to send on the reading it took before
        self.assertEqual((seen, code), ([200], 409))
        self.assertIn("no longer its turn to decide, so nothing was sent", said["error"])
        self.assertEqual([number for _, number in self.world.sent], [8])
        self.assertEqual(self.a.press(self.ann, 7)[0], 200)                    # pressed again, on a turn of its own, it goes
        self.assertEqual([number for _, number in self.world.sent], [8, 7])

    def test_a_copy_frozen_while_another_is_in_the_middle_of_its_turn_sends_nothing_either(self):
        def frozen(number):
            self.world.before_send = None
            self.world.later(shared.LEASE + 3)
            self.assertTrue(self.b.store.lease(f"acting/{SHOP}", "another-copys-turn", 60))
        self.world.before_send = frozen
        code, said = self.a.press(self.ann, 7)
        self.assertEqual((code, self.world.sent), (409, []))
        self.assertIn("nothing was sent", said["error"])

    def test_when_the_store_cannot_be_told_that_sending_is_beginning_nothing_is_sent(self):
        def store_fails(number):
            self.world.table.how = "ThrottlingException"
        self.world.before_send = store_fails
        code, said = self.a.press(self.ann, 7)
        self.world.table.how = self.world.before_send = None
        self.assertEqual((code, self.world.sent), (409, []))
        self.assertIn("nothing was sent", said["error"])

    def test_whatever_request_to_the_store_fails_during_a_decision_it_is_never_sent_twice_and_never_sent_unmarked(self):
        """Each request the store is sent while somebody decides is made to fail, one run for each. Then the same
        thing is pressed on the other copy. However it went, GitHub was sent it at most once; and if it was sent,
        the second press is refused."""
        n, steps = 0, None
        while steps is None or n < steps:
            number, count = 200 + n, [0]
            self.a.signins.projects_for(self.ann), self.b.signins.projects_for(self.bob)

            def fail_one(op, name, count=count, n=n):
                count[0] += 1
                return count[0] == n + 1
            self.world.table.how, self.world.table.only = "InternalServerError", fail_one
            code, said = self.a.press(self.ann, number)
            self.world.table.how = None
            if count[0] <= n:
                steps = n
            sent = len([1 for _, one in self.world.sent if one == number])
            self.assertLessEqual(sent, 1, n)
            if code != 200:                              # refused, in words, with nothing sent
                self.assertEqual((sent, code in (401, 409), bool(said["error"])), (0, True, True), (n, said))
            again, said = self.b.press(self.bob, number)
            self.assertEqual(len([1 for _, one in self.world.sent if one == number]), 1, n)      # sent once in all, by one press or the other
            self.assertEqual(again, 409 if sent else 200, (n, said))
            self.world.later(shared.LEASE + 1)           # (a lease the failure left held has lapsed before the next run)
            n += 1
        self.assertGreater(steps, 6)

    def test_what_one_person_decided_is_in_the_history_every_copy_shows(self):
        self.a.press(self.ann, 7)
        code, said = self.b.ask(self.bob, "history")
        mine = [step for step in said["steps"] if step.get("step") == "go_ahead"]
        self.assertEqual([(step["request"], step["by"]) for step in mine], [(7, "person-" + self.token(self.ann)[-5:])])

    def test_a_copy_does_not_hand_out_its_own_reading_from_before_a_decision_made_through_another_copy(self):
        was = self.a.ask(self.ann, "state")[1]           # Ann's own reading, held by A, and young
        self.world.later(2)
        self.b.press(self.ann, 7)                        # she decides through B, and her page asks B to watch it come through
        now = self.b.ask(self.ann, "state?watch=1")[1]
        self.assertGreater(now["as_of"], was["as_of"])
        again = self.a.ask(self.ann, "state")[1]         # back on A: not the reading from before she decided, handed out as current
        self.assertEqual((again["as_of"], again.get("reading")), (now["as_of"], None))
        self.a.runs = self.b.runs = "nobody"
        self.world.later(2)
        self.b.ask(self.bob, "state?watch=1")            # and when the newer reading is still only left to be done, A says so
        said = self.a.ask(self.ann, "state")[1]
        self.assertTrue(said["reading"])

    def test_somebody_who_decided_through_one_copy_is_owed_a_reading_at_once_by_any_other(self):
        self.assertEqual(self.a.ask(self.ann, "state")[0], 200)
        read = len(self.world.read)
        self.a.press(self.ann, 7)
        code, said = self.b.ask(self.ann, "state?watch=1")       # the page asks to see it come through, and reaches the other copy
        self.assertEqual(code, 200)
        self.assertEqual(len(self.world.read), read + 1)         # GitHub was read again, though the last reading was young
        self.assertIsNone(said.get("reading_failed"))
        self.assertEqual(self.a.ask(self.bob, "state")[1]["as_of"], said["as_of"])      # and it is everybody's newest, on every copy


class Readings(Rooms):
    def test_a_reading_made_through_one_copy_is_everybodys_on_every_copy_and_github_is_not_asked_again(self):
        code, mine = self.a.ask(self.ann, "state")
        self.assertEqual((code, mine["github"]["last_reading"]), (200, {"asked": 3, "free": 1, "paid": 2}))
        code, theirs = self.b.ask(self.bob, "state")
        self.assertEqual((code, theirs["as_of"]), (200, mine["as_of"]))
        self.assertNotIn("github", theirs)               # what it cost the one who made it is not handed on
        self.assertEqual(self.b.ask(self.ann, "history")[1]["to"], mine["as_of"])
        self.assertEqual(self.world.read, [self.token(self.ann)])

    def test_an_aged_reading_is_handed_out_marked_and_reading_again_is_left_as_a_job_any_copy_can_do(self):
        first = self.a.ask(self.ann, "state")[1]
        self.world.later(app.KEPT_SECONDS + 1)
        self.a.runs = self.b.runs = "nobody"             # frozen between requests: nothing happens behind the scenes
        code, said = self.a.ask(self.ann, "state")
        self.assertEqual((code, said["as_of"], said["reading"], said["reading_failed"]), (200, first["as_of"], True, None))
        self.assertEqual(self.world.room()["jobs"], {"reading": {"by": shared.name_of(self.ann), "asked": self.world.now[0]}})
        self.assertTrue(self.b.ask(self.bob, "state")[1]["reading"])      # every copy says, honestly, that it is being read
        self.assertEqual(len(self.world.read), 1)
        self.assertEqual(self.b.signins.run_jobs(), 1)   # whichever copy next has the chance does it,
        self.assertEqual(self.world.read[-1], self.token(self.ann))      # as the person who asked, with their own access
        self.assertEqual(self.world.room()["jobs"], {})
        for one, who in ((self.a, self.ann), (self.b, self.bob)):
            said = one.ask(who, "state")[1]
            self.assertGreater(said["as_of"], first["as_of"])
            self.assertFalse(said.get("reading"))
        self.assertEqual((len(self.world.read), self.b.signins.run_jobs()), (2, 0))

    def test_a_long_lived_copy_is_told_nothing_of_how_far_a_reading_has_got_and_keeps_nothing_of_it(self):
        self.a.ask(self.ann, "state")
        self.world.later(app.KEPT_SECONDS + 1)
        self.a.runs = self.b.runs = "nobody"
        code, said = self.a.ask(self.ann, "state")
        self.assertEqual((said["reading"], "progress" in said), (True, False))
        before = len(self.world.table.asked)
        self.assertEqual(self.b.signins.run_jobs(), 1)   # the reading is made as it always was: the made-up one here takes no `progress`, and would fail if it were handed one
        self.assertEqual(self.world.room()["failed"].get("reading"), {})
        self.assertFalse([name for _, name, *_ in self.world.table.asked[before:] if "progress/" in name])      # and nothing is asked of the store about it, or written
        self.assertFalse([name for name in self.world.table.items if "progress/" in name])

    def test_two_copies_running_the_jobs_at_the_same_instant_read_github_once(self):
        self.a.ask(self.ann, "state")
        for round_ in range(8):
            self.world.later(app.KEPT_SECONDS + 1)
            self.a.runs = self.b.runs = "nobody"
            self.a.ask(self.ann, "state")
            read = len(self.world.read)
            done = together(self.a.signins.run_jobs, self.b.signins.run_jobs)
            self.assertEqual((sorted(done), len(self.world.read) - read), ([0, 1], 1), round_)

    def test_a_copy_that_dies_in_the_middle_of_a_reading_leaves_a_lease_that_lapses_and_the_job_for_the_next(self):
        self.a.ask(self.ann, "state")
        self.world.later(app.KEPT_SECONDS + 1)
        self.a.runs = self.b.runs = "nobody"
        self.a.ask(self.ann, "state")

        def dies(gh):
            self.a.wire.dead = True
            raise Died()
        self.world.read_how = dies
        with self.assertRaises(Died):
            self.a.signins.run_jobs()
        self.world.read_how = None
        self.assertEqual(self.b.signins.run_jobs(), 0)   # A's lease has not lapsed: nobody else begins
        self.assertTrue(self.b.ask(self.bob, "state")[1]["reading"])
        self.world.later(shared.LEASE + 1)
        self.assertEqual(self.b.signins.run_jobs(), 1)
        self.assertFalse(self.b.ask(self.bob, "state")[1].get("reading"))

    def test_a_reading_left_to_be_done_that_nobody_begins_is_done_by_the_next_request_that_wants_it(self):
        first = self.a.ask(self.ann, "state")[1]
        self.world.later(app.KEPT_SECONDS + 1)
        self.a.runs = self.b.runs = "nobody"
        self.assertTrue(self.a.ask(self.ann, "state")[1]["reading"])
        self.world.later(shared.JOB_GRACE)
        code, said = self.b.ask(self.bob, "state")       # nobody ran the jobs: this request reads GitHub itself, as Bob
        self.assertEqual((code, said.get("reading"), self.world.read[-1]), (200, None, self.token(self.bob)))
        self.assertGreater(said["as_of"], first["as_of"])
        self.assertEqual(self.world.room()["jobs"], {})

    def test_a_job_left_by_somebody_who_has_signed_out_is_dropped_and_left_again_by_the_next_to_ask(self):
        self.a.ask(self.ann, "state")
        self.world.later(app.KEPT_SECONDS + 1)
        self.a.runs = self.b.runs = "nobody"
        self.a.ask(self.ann, "state")
        self.b.signins.out(self.ann)
        self.assertEqual((self.b.signins.run_jobs(), self.world.room()["jobs"], len(self.world.read)), (0, {}, 1))      # nothing is read with a token nobody is signed in by
        self.assertTrue(self.b.ask(self.bob, "state")[1]["reading"])
        self.assertEqual(self.world.room()["jobs"]["reading"]["by"], shared.name_of(self.bob))
        self.assertEqual(self.a.signins.run_jobs(), 1)

    def test_a_reading_that_failed_is_said_to_whoever_asked_on_every_copy_and_not_tried_again_for_five_minutes(self):
        self.a.ask(self.ann, "state")
        self.world.later(app.KEPT_SECONDS + 1)

        def fails(gh):
            raise OSError("unreachable")
        self.world.read_how = fails
        code, said = self.a.ask(self.ann, "state")
        self.assertEqual((code, said["reading"], said["reading_failed"]), (200, False, "GitHub could not be reached, or its answer could not be read."))
        self.world.read_how = None
        self.assertEqual(self.b.ask(self.ann, "state")[1]["reading_failed"], said["reading_failed"])      # the same on the other copy,
        self.assertEqual(len(self.world.read), 1)                                                         # which does not try again at once
        self.world.later(app.KEPT_SECONDS)
        self.assertIsNone(self.b.ask(self.ann, "state")[1].get("reading_failed"))
        self.assertEqual(len(self.world.read), 2)

    def test_one_persons_failed_reading_is_theirs_alone_and_stops_nobody_else_reading(self):
        self.a.ask(self.ann, "state")
        self.world.later(app.KEPT_SECONDS + 1)

        def fails(gh):
            raise app.kept.LowAllowance("GitHub's hourly allowance for your login is nearly used (12 of 5,000 requests left).")
        self.world.read_how = fails
        self.assertIn("12 of 5,000", self.a.ask(self.ann, "state")[1]["reading_failed"])
        self.world.read_how = None
        code, said = self.b.ask(self.bob, "state")       # Bob is told nothing of Ann's allowance, and his own access reads
        self.assertEqual((code, said.get("reading_failed"), self.world.read[-1]), (200, None, self.token(self.bob)))

    def test_read_again_reads_with_your_own_access_whatever_is_shared(self):
        self.a.ask(self.ann, "state")
        self.world.later(1)
        code, said = self.b.ask(self.bob, "state?fresh=1")
        self.assertEqual((code, self.world.read), (200, [self.token(self.ann), self.token(self.bob)]))
        self.assertEqual(self.a.ask(self.ann, "state")[1]["as_of"], said["as_of"])      # and the newer one is now everybody's

    def test_a_reading_begun_before_somebody_decided_is_not_everybodys_newest(self):
        self.a.ask(self.ann, "state")
        self.world.later(app.KEPT_SECONDS + 1)
        self.world.read_gate = threading.Event()
        self.world.reading.clear()
        slow = threading.Thread(target=lambda: self.a.ask(self.ann, "state?fresh=1"))
        slow.start()
        self.assertTrue(self.world.reading.wait(5))      # Ann's reading is under way on A
        self.world.later(1)
        self.b.signins.projects_for(self.bob).floor(SHOP).watch(SHOP)      # Bob decided something meanwhile, on B
        self.world.read_gate.set()
        slow.join(5)
        self.world.read_gate = None
        self.assertIsNone(self.world.room().get("newest"))
        read = len(self.world.read)
        self.b.ask(self.bob, "state")
        self.assertEqual(len(self.world.read), read + 1)         # so the next ask reads again

    def test_somebody_who_may_only_read_is_given_the_writers_reading_and_theirs_is_never_everybodys(self):
        world = World(self, let_in="read")
        a, b = world.copies
        writer, reader = world.sign_in(a, a), world.sign_in(b, b)
        world.rights[b.signins.projects_for(reader).token] = READ
        b.signins.local.clear()                          # (B learns their standing afresh)
        code, theirs = b.ask(reader, "state")
        self.assertEqual(code, 200)
        self.assertIsNone(world.room().get("newest"))    # a reader's reading is theirs alone
        mine = a.ask(writer, "state")[1]
        self.assertEqual(len(world.read), 2)
        self.assertEqual(world.room()["newest"]["as_of"], mine["as_of"])
        self.world = world

    def test_when_the_store_cannot_be_asked_about_readings_each_person_reads_for_themselves(self):
        self.a.ask(self.ann, "state")
        mine = self.b.signins.projects_for(self.bob)
        self.world.table.how, self.world.table.only = "ThrottlingException", lambda op, name: "|room/" in name
        code, said = app.answer(mine, f"/api/v1/projects/{SHOP}/state", {})
        self.assertEqual((code, len(self.world.read)), (200, 2))                # sharing is a saving: without it the floor is still shown
        self.world.table.how = None


class TheHistory(Rooms):
    def note(self, one, n):
        history = one.signins.rooms[SHOP].history
        history.note({"request": n, "step": "go_ahead", "when": f"2026-01-16T12:00:{n % 60:02d}Z", "by": one.letter})
        return history.save()

    def test_two_copies_adding_steps_at_the_same_instant_lose_neither(self):
        for round_ in range(10):
            tags = together(lambda: self.note(self.a, 2 * round_), lambda: self.note(self.b, 2 * round_ + 1))
            self.assertTrue(all(tags), tags)
            kept = {step["request"] for step in self.world.kept_history()["steps"].values()}
            self.assertEqual(kept, set(range(2 * round_ + 2)), round_)

    def test_a_copy_that_lost_the_race_reads_the_others_version_and_adds_its_own_to_it(self):
        self.note(self.a, 1)

        def meanwhile(method, path):                     # between A's reading of the object and A's write, B writes
            if method == "PUT":
                self.world.s3.before = None
                self.note(self.b, 2)
        self.world.s3.before = meanwhile
        self.assertTrue(self.note(self.a, 3))
        self.assertEqual({step["request"] for step in self.world.kept_history()["steps"].values()}, {1, 2, 3})
        self.assertIn({"if-match": mock.ANY}, [sent for method, _, sent in self.world.s3.asked if method == "PUT"])
        self.assertEqual([sent for method, _, sent in self.world.s3.asked if method == "PUT" and not sent], [])      # never written without a condition

    def test_a_copy_that_dies_in_the_middle_of_writing_the_history_leaves_it_whole_for_the_others(self):
        self.note(self.a, 1)
        was = self.world.s3.held["/floors/history.json"]
        self.a.s3_dead = True
        with self.assertRaises(Died):
            self.note(self.a, 2)
        self.assertEqual(self.world.s3.held["/floors/history.json"], was)
        self.assertTrue(self.note(self.b, 3))
        self.assertEqual({step["request"] for step in self.world.kept_history()["steps"].values()}, {1, 3})

    def test_a_history_deleted_from_the_bucket_under_a_running_copy_is_written_afresh_with_what_the_copy_holds(self):
        self.note(self.a, 1)
        self.note(self.b, 2)
        self.a.signins.rooms[SHOP].history.catch_up()
        del self.world.s3.held["/floors/history.json"]   # somebody removed it; A's memory, and the table's pointer, still say the old version
        self.assertTrue(self.note(self.a, 3))
        self.assertEqual({step["request"] for step in self.world.kept_history()["steps"].values()}, {1, 2, 3})      # nothing A held is lost
        self.assertTrue(self.note(self.b, 4))            # and the other copy, which also remembers the old version, carries on from A's
        self.assertEqual({step["request"] for step in self.world.kept_history()["steps"].values()}, {1, 2, 3, 4})

    def test_a_kept_place_that_fails_stops_no_reading_and_is_said_once_without_anything_secret(self):
        self.world.s3.how = 500
        for _ in range(2):
            code, said = self.a.ask(self.ann, "state?fresh=1")
            self.assertEqual(code, 200)
        told = [line for line in self.a.said if "S3 refused" in line]
        self.assertEqual((len(told), len(set(told))), (2, 2))                   # once that it could not be read back, once that it could not be kept
        self.assertNotIn(made_up_aws.AWS_WORDS, "\n".join(self.a.said))
        self.world.s3.how = None
        self.a.ask(self.ann, "state?fresh=1")
        self.assertEqual(self.b.ask(self.bob, "state")[1]["as_of"], self.a.ask(self.ann, "state")[1]["as_of"])      # kept and shared again once S3 answers

    def test_an_older_reading_never_takes_the_place_of_a_newer_one_another_copy_kept(self):
        self.a.ask(self.ann, "state")
        newer = self.world.kept_history()["reading"]
        stale = {**newer, "as_of": "2020-01-01T00:00:00Z"}
        history = self.b.signins.rooms[SHOP].history
        history.add(stale, [], {})
        history.save()
        self.assertEqual(self.world.kept_history()["reading"]["as_of"], newer["as_of"])


class TheCost(Rooms):
    def test_the_cost_is_left_as_a_job_worked_out_once_by_one_copy_and_handed_out_by_all(self):
        self.a.runs = self.b.runs = "nobody"
        code, said = self.a.ask(self.ann, "cost")
        self.assertEqual((code, said["report"], said["working"]), (200, None, True))
        self.assertTrue(self.b.ask(self.bob, "cost")[1]["working"])              # every copy says it is being worked out
        self.assertEqual(self.world.costed, [])
        self.assertEqual(self.b.signins.run_jobs(), 1)
        self.assertEqual(self.world.costed, [self.token(self.ann)])             # with the access of whoever asked first
        self.world.later(60)
        for one, who in ((self.a, self.ann), (self.b, self.bob)):
            code, said = one.ask(who, "cost")
            self.assertEqual((code, said["report"], said["age_seconds"], said["working"], said["failed"], said["questions"]),
                             (200, {"made": 1, "days": 7}, 60, False, None, {"asked": 3, "free": 1, "paid": 2}))
        self.assertEqual(len(self.world.costed), 1)

    def test_only_one_copy_works_a_cost_report_out_at_a_time(self):
        for round_ in range(6):
            self.a.runs = self.b.runs = "nobody"
            self.world.later(app.COST_SECONDS + 1)
            self.a.ask(self.ann, "cost")
            made = len(self.world.costed)
            done = together(self.a.signins.run_jobs, self.b.signins.run_jobs)
            self.assertEqual((sorted(done), len(self.world.costed) - made), ([0, 1], 1), round_)

    def test_past_the_hour_the_old_report_is_handed_out_while_a_new_one_is_worked_out(self):
        self.a.ask(self.ann, "cost")
        self.assertEqual(self.b.ask(self.bob, "cost")[1]["report"]["made"], 1)
        self.world.later(app.COST_SECONDS + 1)
        self.a.runs = self.b.runs = "nobody"
        code, said = self.b.ask(self.bob, "cost")
        self.assertEqual((said["report"]["made"], said["working"], said["age_seconds"]), (1, True, app.COST_SECONDS + 1))
        self.a.signins.run_jobs()
        self.assertEqual(self.b.ask(self.ann, "cost")[1]["report"]["made"], 2)

    def test_a_copy_that_dies_in_the_middle_of_a_cost_report_leaves_a_lease_that_lapses(self):
        self.a.runs = self.b.runs = "nobody"
        self.a.ask(self.ann, "cost")

        def dies(gh):
            self.a.wire.dead = True
            raise Died()
        self.world.cost_how = dies
        with self.assertRaises(Died):
            self.a.signins.run_jobs()
        self.world.cost_how = None
        self.assertEqual(self.b.signins.run_jobs(), 0)
        self.assertTrue(self.b.ask(self.bob, "cost")[1]["working"])
        self.world.later(shared.LEASE + 1)
        self.assertEqual(self.b.signins.run_jobs(), 1)
        self.assertEqual(self.b.ask(self.bob, "cost")[1]["report"]["made"], 1)

    def test_a_cost_report_that_failed_is_said_on_every_copy_and_not_tried_again_for_a_minute(self):
        def fails(gh):
            raise OSError("unreachable")
        self.world.cost_how = fails
        code, said = self.a.ask(self.ann, "cost")
        self.assertEqual((code, said["error"]), (503, "GitHub could not be reached, or its answer could not be read."))
        self.world.cost_how = None
        self.assertEqual(self.b.ask(self.bob, "cost")[0], 503)
        self.assertEqual(self.world.costed, [])
        self.world.later(60)
        self.assertEqual(self.b.ask(self.bob, "cost")[1]["report"]["made"], 1)

    def test_each_report_adds_its_summary_to_the_history_every_copy_shows(self):
        with mock.patch.object(app.cost, "summary", lambda report: {"day": "2026-01-16", "as_of": "2026-01-16T12:00:00Z", "days": 7}), \
                mock.patch.object(app.cost, "well_summed", lambda one: one):
            self.a.ask(self.ann, "cost")
            self.assertEqual(self.b.ask(self.bob, "cost")[1]["history"], [{"day": "2026-01-16", "as_of": "2026-01-16T12:00:00Z", "days": 7}])

    def test_when_the_store_cannot_be_asked_the_cost_says_so_in_words_and_nothing_is_worked_out(self):
        mine = self.a.signins.projects_for(self.ann)
        self.world.table.how = "ThrottlingException"
        code, said = app.answer(mine, f"/api/v1/projects/{SHOP}/cost", {})
        self.assertEqual((code, said["error"], self.world.costed), (503, "The cost could not be asked for just now. Try again in a moment.", []))
        self.world.table.how = None


class WorkThatTakesAWhile(unittest.TestCase):
    """The lease a copy holds while it works (shared.Held)."""

    def test_a_copy_that_is_still_working_keeps_its_lease_and_one_that_has_stopped_loses_it(self):
        kept = store.Memory()
        with mock.patch.object(shared, "LEASE", 1), mock.patch.object(shared, "BEAT", 0.1):
            working, dead = shared.Held(kept, "job/reading/example/shop"), shared.Held(kept, "job/cost/example/shop")
            self.assertTrue(working.take() and dead.take())
            dead.over.set()                              # this copy died, or was frozen: it takes its lease again no more
            time.sleep(2.2)
            self.assertFalse(kept.lease("job/reading/example/shop", "another", 1))      # still working: still its own, long after one lease's length
            self.assertTrue(kept.lease("job/cost/example/shop", "another", 1))          # lapsed: another copy has it
            working.give_back()
            self.assertTrue(kept.lease("job/reading/example/shop", "another", 1))

    def test_a_cost_report_that_cannot_be_read_back_is_worked_out_again_at_the_next_ask(self):
        world = World(self)
        a, b = world.copies
        ann = world.sign_in(a, a)
        self.assertEqual(a.ask(ann, "cost")[1]["report"]["made"], 1)
        del world.s3.held["/floors/cost.json"]           # somebody removed it from the bucket
        self.assertIsNone(b.ask(ann, "cost")[1]["report"])
        self.assertEqual(b.ask(ann, "cost")[1]["report"]["made"], 2)


class OverTheWire(unittest.TestCase):
    """Three real servers (the real handler), one store and one bucket between them, and two people's browsers
    whose every request goes to a server picked at random."""

    def setUp(self):
        self.world, self.ports = World(self, copies=3), []
        for one in self.world.copies:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", one.signins, app.Site(SERVER), one.callers))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.ports.append(server.server_address[1])
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.rng, self.seen = random.Random(7), []

    def ask(self, method, path, cookies=(), body=None, copy=None):
        copy = self.rng.randrange(3) if copy is None else copy
        conn = http.client.HTTPConnection("127.0.0.1", self.ports[copy], timeout=10)
        headers = {"Host": NAME, "X-Forwarded-For": "203.0.113.9", **({"Cookie": "; ".join(cookies)} if cookies else {})}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-Factory": "decide", "Origin": SERVER})
        conn.request(method, path, body=json.dumps(body or {}) if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode()
        conn.close()
        self.seen.append(f"{resp.status}\n{resp.msg}\n{raw}")
        return resp.status, raw, resp.msg

    def sign_in(self):
        code, _, headers = self.ask("GET", "/signin/start")
        attempt = next(line.split(";")[0] for line in headers.get_all("Set-Cookie") if line.startswith("__Host-factory_signin="))
        state = dict(urllib.parse.parse_qsl(headers["Location"].partition("?")[2]))["state"]
        code, _, headers = self.ask("GET", f"/signin/callback?code=the-code&state={state}", [attempt])
        self.assertEqual(code, 200)
        session = next(line.split(";")[0] for line in headers.get_all("Set-Cookie") if line.startswith("__Host-factory_session="))
        self.world.cookies += [attempt.split("=", 1)[1], state, session.split("=", 1)[1]]
        return session

    def get(self, session, what):
        code, raw, _ = self.ask("GET", f"/api/v1/projects/{SHOP}/{what}", [session])
        return code, json.loads(raw)

    def test_two_people_and_three_servers_are_one_floor(self):
        ann, bob = self.sign_in(), self.sign_in()
        for _ in range(4):                               # everybody is signed in everywhere, and listed the project
            for who in (ann, bob):
                code, raw, _ = self.ask("GET", "/api/v1/projects", [who])
                self.assertEqual((code, [one["id"] for one in json.loads(raw)["projects"]]), (200, [SHOP]))
        states = [self.get(who, "state") for who in (ann, bob, ann, bob, ann, bob)]
        self.assertEqual({code for code, _ in states}, {200})
        self.assertEqual(len({said["as_of"] for _, said in states}), 1)         # one reading, whoever asked and wherever
        self.assertLessEqual(len(self.world.read), 1)
        for _ in range(3):
            self.assertEqual(self.get(bob, "history")[1]["to"], states[0][1]["as_of"])
        answers = [self.ask("POST", f"/api/v1/projects/{SHOP}/go-ahead", [who], {"request": 7})[0] for who in (ann, bob, ann, bob)]
        self.assertEqual((sorted(answers), len(self.world.sent)), ([200, 409, 409, 409], 1))
        for _ in range(3):
            code, said = self.get(bob, "history")
            self.assertEqual([step["request"] for step in said["steps"] if step.get("step") == "go_ahead"], [7])
        reports = [self.get(who, "cost")[1]["report"] for who in (ann, bob, bob, ann)]
        self.assertEqual((reports, len(self.world.costed)), ([{"made": 1, "days": 7}] * 4, 1))
        self.assertEqual(self.ask("POST", "/api/v1/sign-out", [ann])[0], 200)
        for copy in range(3):                            # signed out of every server at once; Bob is not
            self.assertEqual(self.ask("GET", f"/api/v1/projects/{SHOP}/state", [ann], copy=copy)[0], 401)
            self.assertEqual(self.ask("GET", f"/api/v1/projects/{SHOP}/state", [bob], copy=copy)[0], 200)
        said, kept = "\n".join(self.seen), self.world.table.texts() + self.world.s3.texts()
        for secret in (*self.world.gh.issued, signing.SECRET_MARK, made_up_aws.ACCESS["secret"], *self.world.kms.held):
            self.assertNotIn(secret, said)
        for secret in (*self.world.gh.issued, *self.world.cookies, signing.SECRET_MARK, made_up_aws.ACCESS["secret"]):
            self.assertNotIn(secret, kept)


if __name__ == "__main__":
    unittest.main()


class ReleaseOnce(Rooms):
    """(0.145.2) A release pressed on two copies is started once: the mark for that line's hold is in the store every
    copy shares. Another line, or a later hold on the same line, is its own."""

    def release(self, copy, sid, line, when):
        mine = copy.signins.projects_for(sid)
        body = json.dumps({"line": line, "held": {"when": when, "carries": [7]}}).encode()
        return app.act(mine, f"/api/v1/projects/{SHOP}/release", {}, body)

    def test_two_copies_start_one_hold_once_and_another_line_or_hold_is_not_held_up(self):
        world, lines = self.world, {"api": 1, "web": 2}

        def release_held(gh, cfg, report, line_id, opener, shown=None):
            decide.send(gh, f"issues/{lines[line_id]}/labels", {"labels": ["started"]}, opener)      # the real sending, through the person's opener
            return {"did": "release", "line": line_id, "carries": shown["carries"], "workflow": "deploy.yml", "branch": "main"}
        with mock.patch.object(app.decide, "release_held", release_held):
            self.assertEqual(self.release(self.a, self.ann, "api", "2026-01-16T12:00:00Z")[0], 200)
            code, body = self.release(self.b, self.bob, "api", "2026-01-16T12:00:00Z")      # the same hold, pressed on the other copy
            self.assertEqual(code, 409)
            self.assertIn("so the release was not started again", body["error"])
            self.assertEqual(self.release(self.b, self.bob, "web", "2026-01-16T12:00:00Z")[0], 200)      # another line
            self.assertEqual(self.release(self.b, self.bob, "api", "2026-01-16T12:05:00Z")[0], 200)      # a later hold on the line
        self.assertEqual([n for _, n in world.sent], [1, 2, 1])
