"""What a person's agents may use of that person's GitHub allowance (factory/agents.py, Share): SPEND questions in any
hour, however many agents ask, however fast, on however many copies. Played on the made-up Lambda floor with the real
reading of a made-up busy project (made_up_busy), on a floor with the stored copy and on one without."""
import io
import json
import os
import pathlib
import random
import sys
import threading
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import made_up_busy as mb  # noqa: E402
import made_up_http as httperror  # noqa: E402
import test_agents as ta  # noqa: E402
import test_listed as tl  # noqa: E402
import test_on_lambda as lam  # noqa: E402
from factory import agents, app, news, shared, status, store  # noqa: E402

GATHER, PARSE, NAMED = status.gather, app.config.parse, store.named
SHOP, SHOP_ID = tl.SHOP, tl.REPOS[tl.SHOP][0]
SAY = os.environ.get("FACTORY_SAY_FIGURES")      # set: what was used is printed
QUESTION = 0.16                          # seconds one question to GitHub takes


class Shares(unittest.TestCase):
    """The count itself, on two copies that share a store."""

    def setUp(self):
        self.now = [1_000_000.0]
        self.kept = store.Memory(clock=lambda: self.now[0])
        self.one, self.two = (agents.Share(self.kept, lambda: self.now[0], 7) for _ in range(2))

    def spend(self, share, most=10_000, keep=0):
        done = 0
        try:
            while done < most:
                share.one(keep)
                done += 1
        except agents.Spent:
            pass
        return done

    def test_never_more_in_an_hour_whichever_copy_asks(self):
        self.assertEqual((self.spend(self.one, 130), self.spend(self.two)), (130, agents.SPEND - 150))      # (150 taken: 20 are still the first copy's)
        self.assertEqual(self.spend(self.one), 20)
        self.now[0] += 61
        self.assertEqual((self.spend(self.one), self.spend(self.two)), (0, 0))
        self.now[0] += 3600 + agents.LATE
        self.assertEqual(self.spend(self.two) + self.spend(self.one), agents.SPEND)

    def test_any_hour_and_not_only_one_begun_on_the_clock(self):
        spent = []
        while self.now[0] < 1_000_000 + 4 * 3600:
            spent += [self.now[0]] * self.spend(self.one if len(spent) % 2 else self.two, 9)
            (self.one if len(spent) % 3 else self.two).settle()
            self.now[0] += 20
        for at in spent[::50]:
            self.assertLessEqual(sum(1 for one in spent if at <= one < at + 3600), agents.SPEND)
        self.assertGreater(len(spent), 3 * agents.SPEND)

    def test_what_is_not_used_goes_back_and_what_is_free_is_not_counted(self):
        for _ in range(3 * agents.SPEND):
            self.one.one()
            self.one.free()
        self.one.settle()
        self.assertEqual(self.kept.get("agentspent/7").value, {"spent": []})
        self.one.one()
        self.one.settle()
        self.assertEqual(self.spend(self.two), agents.SPEND - 1)

    def test_what_goes_back_goes_back_once_when_copies_clocks_differ(self):
        ahead = agents.Share(self.kept, lambda: self.now[0] + 240, 7)
        self.spend(ahead, 25)                            # its row is for the minute it will be in four minutes
        self.spend(self.one, 25)
        self.now[0] += 240
        self.spend(self.two, 1)                          # and here that minute is
        self.two.settle()
        self.assertEqual(self.two.left(), agents.SPEND - 51)

    def test_the_wait_goes_by_the_oldest_minute_though_a_copy_ahead_wrote_first(self):
        self.spend(agents.Share(self.kept, lambda: self.now[0] + 240, 7), 25)
        self.assertEqual(self.spend(self.one), agents.SPEND - 25)
        with self.assertRaises(agents.Spent) as said:
            self.two.one()
        self.assertLessEqual(said.exception.wait, 3600 + agents.LATE + 60)

    def test_no_hour_goes_over_with_five_copies_that_restart_and_whose_clocks_differ_by_four_minutes(self):
        """Each takes, uses some and gives the rest back, for three hours, as fast as it is let; now and then one ends in between."""
        sure, sent = random.Random(8), []
        behind = [0, 60, 120, 180, 240]
        copies = [agents.Share(self.kept, lambda late=late: self.now[0] - late, 7) for late in behind]
        for turn in range(3600):
            at = sure.randrange(5)
            for _ in range(sure.randrange(1, 40)):
                try:
                    copies[at].one()
                except agents.Spent:
                    break
                sent.append(self.now[0])
            if turn % 40 == 39:
                copies[at] = agents.Share(self.kept, lambda late=behind[at]: self.now[0] - late, 7)
            else:
                copies[at].settle()
            self.now[0] += 3
        dearest = max(sum(1 for t in sent if since <= t < since + 3600) for since in sorted(set(sent)))
        self.assertLessEqual(dearest, agents.SPEND)
        self.assertGreater(dearest, agents.SPEND - 60)       # and nearly all of it can be used

    def test_a_reading_leaves_some_for_the_rest(self):
        self.assertEqual(self.spend(self.one, keep=agents.KEEP), agents.READS)
        self.assertEqual(self.spend(self.one), agents.KEEP)

    def test_a_copy_that_dies_has_used_what_it_took_and_one_that_waits_long_may_not_use_it(self):
        self.one.one()
        self.now[0] += agents.HOLD
        self.assertEqual(self.spend(self.one), agents.SPEND - agents.BLOCK)

    def test_when_the_store_cannot_be_asked_nothing_is_asked_of_github(self):
        with mock.patch.object(self.kept, "get", side_effect=store.StoreError("no")):
            self.assertEqual(self.spend(self.one), 0)
        self.assertEqual(self.spend(self.one, 5), 5)

    def test_it_says_when_and_does_not_ask_the_store_at_every_question(self):
        self.spend(self.one)
        with self.assertRaises(agents.Spent) as no:
            self.one.one()
        self.assertRegex(str(no.exception), r"^Your agents have used their share of your GitHub allowance: 500 questions an hour\. Ask again in \d\d minutes\.$")
        with mock.patch.object(self.kept, "get", side_effect=AssertionError("asked")), self.assertRaises(agents.Spent):
            self.one.one()

    def test_many_at_the_same_moment(self):
        done = tl.together(*[lambda share=share: self.spend(share) for share in (self.one, self.two) * 4])
        self.assertEqual(sum(done), agents.SPEND)


class Busy(ta.Case):
    """The agents' floor of test_agents, with the real reading, of the made-up busy project, over the agents' own way."""

    def start(self, **more):
        super().start(**{"FACTORY_GITHUB_NEWS": "dynamodb://factory-floor", **more})
        self.busy, self.guard, self.charged = mb.Busy(), threading.Lock(), []
        self.busy.repo.update(id=SHOP_ID, private=False, visibility="public")
        self.busy_wire = mb.GitHub(self.busy)
        self.floor.wall[0] = mb.NOW.timestamp()

        def named(*a, **k):
            found = NAMED(*a, **k)
            found.clock = lambda: self.floor.wall[0]
            return found

        def gather(*a, **k):
            now = mb.datetime.datetime.fromtimestamp(self.floor.wall[0], mb.datetime.timezone.utc)
            return GATHER(*a, **{**k, "now": now})
        wall = lambda: self.floor.wall[0]                # noqa: E731

        class Room(shared.Room):
            def __init__(self, *a, **k):
                super().__init__(*a, **{**k, "clock": wall})
        here = types.SimpleNamespace(**{k: getattr(agents.time, k) for k in ("gmtime", "strptime", "strftime", "time")}, monotonic=wall)
        for patch in (mock.patch.object(store, "named", named), mock.patch.object(app.status, "gather", gather), mock.patch.object(app.config, "parse", PARSE), mock.patch.object(shared, "Room", Room), mock.patch.object(agents, "time", here),
                      mock.patch.object(agents, "A_MINUTE", 10 ** 6), mock.patch.object(agents, "AN_HOUR", 10 ** 6)):      # (as many agents as it takes)
            patch.start()
            self.addCleanup(patch.stop)
        self.floor.copy = self.new_copy()
        self.mine = self.floor.sign_in()[2]

    def new_copy(self, ahead=0):
        copy = self.wired(self.floor.new_copy())
        copy.signins.clock = copy.signins.agents.clock = copy.signins.store.clock = lambda: self.floor.wall[0] + ahead
        return copy

    def github(self, req, timeout=None):
        with self.guard:
            self.floor.wall[0] += QUESTION
            if f"/repos/{SHOP}" not in req.full_url:
                said = super().github(req, timeout)
                body = said.read()
                tag = 'W/"%x"' % (hash(body) & 0xFFFFFFFF)       # as GitHub tags these too
                if req.get_header("If-none-match") == tag:
                    raise httperror.HTTPError(req.full_url, 304, "Not Modified", {"ETag": tag}, io.BytesIO(b""))
                self.charged.append(self.floor.wall[0])
                return mb.Answer(body, {"ETag": tag})
            paid = self.busy_wire.paid
            try:
                return self.busy_wire(req, timeout)
            finally:
                if self.busy_wire.paid > paid:
                    self.charged.append(self.floor.wall[0])

    def told(self, number):
        news.leave(NAMED("dynamodb://factory-floor", os.environ, space=self.floor.host if hasattr(self.floor, "host") else lam.HOST), SHOP_ID, self.floor.wall[0], about={"changes": [number]})

    def asks(self, key, copy, fresh=False):
        """One question of an agent's, answered by one copy; a reading it left is made by another."""
        asked = len(self.world.api.invoked)
        code, said = self.look(f"projects/{SHOP}/state" + ("?fresh=1" if fresh else ""), key, copy=copy)
        if len(self.world.api.invoked) > asked:
            self.copies[self.copies.index(copy) - 1](tl.named(SHOP))
        return code, said

    def in_an_hour(self):
        """The most GitHub charged for in any hour."""
        return max((sum(1 for one in self.charged if at <= one < at + 3600) for at in self.charged), default=0)


class AnHour(Busy):
    """The project is busy (something is delivered every ten seconds), nobody has its page open, and three agents of one
    person ask as fast as they can, by turns "Read again", over three copies."""

    def play(self, seconds=3900, step=3, clocks=(0, 0, 0), restart=None):
        """`clocks`: how far each copy's own is from the right one. `restart`: a copy ends, and another begins, after so many questions."""
        self.copies = [self.new_copy(ahead) for ahead in clocks]
        keys = [self.connect(name) for name in ("One", "Two", "Three")]
        self.charged.clear()
        ends, turn, codes, seen = self.floor.wall[0] + seconds, 0, [], set()
        while self.floor.wall[0] < ends:
            if restart and turn % restart == restart - 1:
                at = turn // restart % len(clocks)
                self.copies[at] = self.new_copy(clocks[at])
            if turn % 3 == 0:
                for number in range(100, 112):           # (every change moves, every time)
                    self.busy.edit_comment(number, f"words {turn}")
                self.told(100 + turn % 12)
            code, said = self.asks(keys[turn % 3], self.copies[turn // 3 % len(clocks)], fresh=turn % 2 == 0)
            codes.append(code)
            if code == 200:
                seen.add(said["as_of"])
            self.floor.wall[0] += step
            turn += 1
        return codes, seen

    def held(self, codes, seen):
        self.assertLessEqual(self.in_an_hour(), agents.SPEND)
        self.assertGreater(len(self.charged), 200)       # it did read
        self.assertGreater(len(seen), 5)                 # and again within the hour, many times
        self.assertEqual(set(codes[2:]), {200})          # and was never told to wait: readings leave enough for the rest
        if SAY:
            sys.__stdout__.write(f"{self._testMethodName}: {len(codes)} questions, {self.in_an_hour()} charged in the dearest hour, {len(seen)} readings, {codes.count(429)} told to wait\n")

    def test_with_the_stored_copy(self):
        self.start(FACTORY_COPY="dynamodb://factory-floor")
        self.held(*self.play())

    def test_without_it(self):
        self.held(*self.play())

    def test_two_hours_with_copies_that_restart_and_whose_clocks_differ_by_minutes(self):
        codes, seen = self.play(7200, clocks=(0, -60, -120, -180, -240), restart=40)
        if SAY:
            sys.__stdout__.write(f"clocks that differ: {self.in_an_hour()} charged in the dearest hour, {len(seen)} readings\n")
        self.assertLessEqual(self.in_an_hour(), agents.SPEND)
        self.assertGreater(self.in_an_hour(), agents.READS)      # (it is the share that holds them)


class Readings(Busy):
    def setUp(self):
        super().setUp()
        self.copies = [self.floor.copy, self.new_copy()]
        self.key = self.connect()
        self.charged.clear()

    def mark(self):
        return self.rows("room/")["room/" + tl.kept_as(SHOP)].get("agents")

    def test_the_next_is_no_sooner_than_five_minutes_and_than_what_the_last_cost_says_on_every_copy(self):
        for paid, soon, later in ((0, 60, 300), (100, 900, 900), (228, 2052, 2052)):
            floor, _ = self.floors_of(self.copies[1])
            said = {"agents": {"tag": "x", "at": self.floor.wall[0], "wait": paid * 3600 / agents.READS}}
            for afresh, wait in ((True, soon), (False, later)):
                now = self.floor.wall[0]
                for ago, may in ((wait - 1, False), (wait, True)):
                    said["agents"]["at"] = now - ago
                    self.assertEqual(floor._may_read(said, afresh), may, (paid, afresh, ago))

    def floors_of(self, copy):
        its = copy.signins.agents
        return its._floors(its._find(shared.name_of(self.key))).opened(SHOP)

    def test_what_it_cost_is_kept_where_every_copy_sees_it(self):
        self.asks(self.key, self.copies[0])
        self.assertEqual(self.asks(self.key, self.copies[0])[0], 200)
        self.assertAlmostEqual(self.mark()["whole"], len(self.charged), delta=10)      # (the door's own questions are beside it)
        self.assertGreater(self.mark()["whole"], 200)
        self.assertEqual(sum(n for _, n in self.rows("agentspent/")[f"agentspent/{ta.ME}"]["spent"]), len(self.charged))      # what was taken and not used went back
        first, self.floor.wall[0] = len(self.charged), self.floor.wall[0] + 400
        self.busy.edit_comment(100, "other words")
        self.asks(self.key, self.copies[1], fresh=True)      # left to the other copy, which holds nothing: a whole one would not fit
        self.assertLess(len(self.charged) - first, 15)
        self.floor.wall[0] += 400
        self.asks(self.key, self.copies[0], fresh=True)      # and to the one that made it: nearly all of it is free
        self.assertLess(len(self.charged) - first, 60)
        self.assertGreater(self.mark()["wait"], 0)

    def test_a_job_left_twice_is_one_reading(self):
        self.asks(self.key, self.copies[0])
        charged = len(self.charged)
        floor, name = self.floors_of(self.copies[1])     # the copy that made it, where another would be free
        floor.room.ask("agents", floor.session)
        was = self.mark()
        self.assertIsNone(floor.run("agents"))
        self.assertEqual(self.mark(), was)
        self.assertEqual((self.jobs(SHOP), self.look(f"projects/{SHOP}/state", self.key)[0]), ([], 200))
        self.assertLess(len(self.charged) - charged, 5)

    def test_a_project_too_big_for_the_share_is_not_tried_again_all_day_and_is_given_once_a_person_opens_it(self):
        with mock.patch.multiple(agents, SPEND=200, READS=100):
            self.asks(self.key, self.copies[0])
            code, said = self.look(f"projects/{SHOP}/state", self.key)
            self.assertEqual((code, said["error"]), (503, agents.TOO_DEAR))
            self.assertLessEqual(self.in_an_hour(), 200)
            self.assertNotIn("tag", self.mark())         # nothing half read is kept
            for _ in range(5):
                self.floor.wall[0] += 4 * 3600 - 60
                charged = len(self.charged)
                self.asks(self.key, self.copies[1])
                self.assertLess(len(self.charged) - charged, 10)
            self.floor.wall[0] += 5 * 3600
            self.asks(self.key, self.copies[1])
            self.assertGreater(len(self.charged) - charged, 50)      # the next day, once more

    def test_a_reading_that_went_without_something_is_not_kept(self):
        def goes_on(gh, *a, **k):                        # (as the reading does with a line's batch)
            for n in range(10 ** 4):
                try:
                    gh.get(f"commits/{n:040x}")
                except agents.Spent:
                    return {"as_of": "2026-03-10T12:20:00Z", "open": []}
                except httperror.HTTPError as e:
                    e.close()
        with mock.patch.object(app.status, "gather", goes_on):
            self.asks(self.key, self.copies[0])
        self.assertNotIn("tag", self.mark())
        self.assertLessEqual(len(self.charged), agents.READS)      # and a hundred are left, by which others are answered
        self.assertGreaterEqual(self.copies[0].signins.agents.share(ta.ME).left(), agents.KEEP)
        for what in ("access", "my-requests"):
            self.assertEqual(self.look(f"projects/{SHOP}/{what}", self.key, copy=self.copies[1])[0], 200)

    def test_just_after_a_persons_reading_none_is_made_for_an_agent(self):
        floor, _ = self.floors_of(self.copies[0])
        report = {"as_of": "2026-03-10T12:20:00Z"}
        with mock.patch.object(shared.Projects, "_kept_for", lambda *a: 5.0):      # (a person's cost next to nothing, and something has just been delivered)
            self.assertEqual(floor._kept_for(SHOP, report), 300)
        with mock.patch.object(shared.Projects, "_kept_for", lambda *a: 900.0):
            self.assertEqual(floor._kept_for(SHOP, report), 900)

    def test_what_github_answered_is_remembered_for_that_access_and_project_alone_and_for_an_hour(self):
        its = self.copies[0].signins.agents
        held = its.answers("7.a", "Example/Shop")
        self.assertIs(its.answers("7.a", "example/shop"), held)
        for other in (("8.a", "example/shop"), ("7.a", "example/till"), ("7.a", "")):
            self.assertIsNot(its.answers(*other), held)
        self.floor.wall[0] += 3600
        self.assertIsNot(its.answers("7.a", "example/shop"), held)
        for n in range(100):
            its.answers("7.a", f"example/{n}")
        self.assertEqual(len(its.held), agents.ANSWERS)

    def test_told_to_wait_in_plain_words_by_either_way_in(self):
        share = self.floor.copy.signins.agents.share(ta.ME)
        with self.assertRaises(agents.Spent):
            while True:
                share.one()
        code, said, _, headers = self.ask("GET", f"/agent/projects/{SHOP}/state", key=self.key, copy=self.copies[1])
        self.assertEqual((code, headers["Retry-After"]), (429, "60"))
        self.assertIn("share of your GitHub allowance", said["error"])
        said = self.mcp("tools/call", {"name": "state", "arguments": {"project": SHOP}}, self.key)[1]
        self.assertTrue(said["result"]["isError"])
        self.assertIn("share of your GitHub allowance", said["result"]["content"][0]["text"])
        self.assertEqual(self.charged, [])

    def test_told_to_wait_in_the_middle_of_an_answer(self):
        self.look(f"projects/{SHOP}/access", self.key)   # the door has been asked
        share = self.floor.copy.signins.agents.share(ta.ME)
        with self.assertRaises(agents.Spent):
            while True:
                share.one()
        code, said = self.look(f"projects/{SHOP}/my-requests", self.key)
        self.assertEqual(code, 429, said)
        self.assertIn("share of your GitHub allowance", said["error"])

    def test_an_agent_never_has_the_cost_worked_out(self):
        code, said = self.look(f"projects/{SHOP}/cost", self.key)
        self.assertEqual((code, said["error"], self.jobs(SHOP)), (503, agents.NO_COST, []))
        room = self.floors_of(self.copies[0])[0].room
        tag = room.keep_cost({"total": 7})
        room.alter(lambda now: {**now, "cost": {"at": self.floor.wall[0] - 9000, "tag": tag, "questions": {"asked": 3}}})
        code, said = self.look(f"projects/{SHOP}/cost", self.key)
        self.assertEqual((code, said["report"], said["age_seconds"] >= 9000, said["working"], self.jobs(SHOP)), (200, {"total": 7}, True, False, []))

    def test_the_account_services_questions_count_too(self):
        its = self.copies[0].signins.agents
        its._floors(its._find(shared.name_of(self.key))).office_token()
        self.assertEqual(sum(n for _, n in self.rows("agentspent/")[f"agentspent/{ta.ME}"]["spent"]), agents.BLOCK)
        its.share(ta.ME).settle()
        self.assertEqual(sum(n for _, n in self.rows("agentspent/")[f"agentspent/{ta.ME}"]["spent"]), agents.ROLE_ASKS)

    def test_a_persons_own_press_is_not_counted(self):
        self.connect("Another")
        self.assertEqual(self.rows("agentspent/"), {})


if __name__ == "__main__":
    unittest.main()
