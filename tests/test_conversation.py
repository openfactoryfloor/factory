"""The conversation before building, the floor's side (v0.131.0; intake.Talks, intake.Engine): kept in the floor's
store, each reply sealed when done, each proposed version a numbered snapshot, Go ahead writing exactly the version
shown, for somebody who may write, then the builder by name. Off unless an engine is fitted; here a test engine."""
import json
import unittest
from unittest import mock

from factory import app, decide, hoppers, intake, review_gate
from factory import store as stores
from test_request_page import ASKED, FREE, ME, NOW, PROJECT, SAFE, History, Shop, Writing


def setUpModule():
    told = mock.patch.dict("os.environ", {intake.BUILDER_COMMITS: SAFE})
    told.start()
    unittest.addModuleCleanup(told.stop)


class Answering(intake.Engine):
    """A test engine: answers at once, in two pieces, and proposes a version."""

    def __init__(self, proposal="Add a refund line to the till, and a test for it."):
        self.proposal, self.asked = proposal, []

    def begin(self, reply):
        self.asked.append([dict(t) for t in reply.history])
        reply.piece("We read it as: a refund line. ")
        reply.piece("Is a test wanted too?")
        reply.done(self.proposal)


class Silent(intake.Engine):
    def __init__(self):
        self.replies = []

    def begin(self, reply):
        self.replies.append(reply)


class Shop2(Shop):
    def write(self, method, path, body):
        if method == "POST" and path.endswith("/labels"):
            one = self.issues[int(path.split("/")[1])]
            one["labels"] = one["labels"] + [{"name": n} for n in body["labels"]]
            self.wrote.append((method, path, body))
            return []
        return super().write(method, path, body)


class Base(unittest.TestCase):
    def setUp(self):
        app._LOCAL_TALKS = None                          # a fresh store for each test
        self.shop = Shop2()
        self.wire = Writing(self.shop)
        patched = mock.patch("urllib.request.urlopen", self.wire)
        patched.start()
        self.addCleanup(patched.stop)

    def floor(self, engine=None, who=ME):
        made = app.Projects({PROJECT: "t"}, hub=lambda name, token: review_gate.GitHub(name, token), whoami=lambda: who, deciding=True,
                            histories=lambda name: History(), opener=self.wire)
        made.talk_engine = engine
        made._page(PROJECT)._builder_limit = lambda gh, projects: FREE
        return made

    def sent(self, floor, title="Refunds", body="Take refunds off the total."):
        return floor.send_request(PROJECT, {"title": title, "body": body, "talk": True})



class Floor(Base):
    def test_off_unless_an_engine_is_fitted_and_nothing_changes(self):
        floor = self.floor()
        self.assertNotIn("talk", floor.my_requests(PROJECT))
        with self.assertRaises(decide.Refused) as said:
            self.sent(floor)
        self.assertEqual(str(said.exception), intake.NOT_ON)
        self.assertEqual(self.shop.wrote, [])
        with self.assertRaises(decide.Refused):
            floor.talk_say(PROJECT, 100, "Hello")
        said = floor.send_request(PROJECT, {"title": "Refunds", "body": "Take refunds off."})       # today's send, as before
        self.assertEqual((said["started"], [w[2]["labels"] for w in self.shop.wrote if w[1] == "issues"]), (True, [["request", "factory-go"]]))

    def test_a_request_sent_to_talk_over_waits_without_the_go_ahead_and_the_factory_answers(self):
        engine = Answering()
        floor = self.floor(engine)
        self.assertTrue(floor.my_requests(PROJECT)["talk"])
        said = self.sent(floor)
        self.assertTrue(said["talk"])
        self.assertEqual([w[2]["labels"] for w in self.shop.wrote if w[1] == "issues"], [["request"]])       # no go-ahead
        self.assertEqual(self.shop.dispatched, [])                                                          # nothing started
        self.assertEqual(engine.asked, [[{"who": "person", "text": "Refunds\n\nTake refunds off the total."}]])
        view = floor.talk_read(PROJECT, said["number"], 0, 0)
        self.assertEqual([(t["who"], t["sealed"]) for t in view["turns"]], [("person", True), ("factory", True)])
        self.assertEqual(view["turns"][1]["text"], "We read it as: a refund line. Is a test wanted too?")
        self.assertEqual(view["versions"][0]["n"], 1)
        self.assertEqual(floor.my_requests(PROJECT)["requests"][0]["talking"], "open")
        # Only what is new since a turn and a character is handed back.
        self.assertEqual(floor.talk_read(PROJECT, said["number"], 1, 15)["turns"][0]["text"], "a refund line. Is a test wanted too?")

    def test_a_reply_is_sealed_at_done_and_bounded_by_the_floor(self):
        engine = Silent()
        floor = self.floor(engine)
        number = self.sent(floor)["number"]
        reply = engine.replies[0]
        self.assertEqual(sorted(k for k in vars(reply) if not k.startswith("_")), ["history"])       # three functions, and the history: no store
        self.assertFalse(floor._talks(PROJECT).piece(number, 1, 2, "out of order"))
        self.assertTrue(reply.piece("x" * intake.TALK_PIECE))
        self.assertFalse(reply.piece("x" * (intake.TALK_PIECE + 1)))
        with self.assertRaises(decide.Refused):
            floor.talk_say(PROJECT, number, "Hurry up")                                 # the factory is still answering
        self.assertTrue(reply.done("Version one."))
        self.assertFalse(reply.piece("after done"))
        self.assertFalse(reply.done("Version two, rewritten after it was read."))      # the snapshot never changes
        view = floor.talk_read(PROJECT, number, 0, 0)
        self.assertEqual([v["text"] for v in view["versions"]], ["Version one."])
        self.assertNotIn("after done", view["turns"][1]["text"])

    def test_a_reply_left_open_is_closed_as_cut_short(self):
        engine = Silent()
        floor = self.floor(engine)
        number = self.sent(floor)["number"]
        talks = floor._talks(PROJECT)
        talks.clock = lambda: intake.time.time() + intake.TALK_STALE + 5
        self.assertTrue(talks.view(talks.read(number))["turns"][1]["cut"])

    def test_bounds_are_conditional_store_writes_and_fail_closed(self):
        floor = self.floor(Answering())
        talks = floor._talks(PROJECT)
        for n in range(intake.TALK_PER_DAY):
            talks.reserve(ME)
            talks.begin(1000 + n, ME, "brief")
        with self.assertRaises(intake.TalkError):
            talks.reserve(ME)
        value = talks.read(1000)
        talks.done(1000, len(value["turns"]) - 1, None)
        for n in range(intake.TALK_REPLIES - 1):
            value = talks.say(1000, ME, f"more {n}")
            talks.done(1000, len(value["turns"]) - 1, None)
        with self.assertRaises(intake.TalkError):
            talks.say(1000, ME, "one too many")

        class Broken(stores.Memory):
            def get(self, key):
                raise stores.Unreachable("down")
        with self.assertRaises(intake.TalkError):
            intake.Talks(Broken(), PROJECT).read(1)

    def test_who_may_read_and_add_to_it(self):
        floor = self.floor(Answering())
        number = self.sent(floor)["number"]
        other = self.floor(Answering(), who={"login": "bob", "name": None, "id": 99})
        self.shop.push = False                                                           # bob may not write
        with self.assertRaises(decide.Refused):
            other.talk_read(PROJECT, number, 0, 0)
        self.assertTrue(floor.talk_read(PROJECT, number, 0, 0)["turns"])                 # the person who began it still may
        self.shop.push = True
        self.assertTrue(self.floor(Answering(), who={"login": "bob", "name": None, "id": 99}).talk_read(PROJECT, number, 0, 0)["turns"])

    def test_go_ahead_writes_exactly_the_version_shown_then_the_builder_by_name(self):
        floor = self.floor(Answering())
        number = self.sent(floor)["number"]
        version = floor.talk_read(PROJECT, number, 0, 0)["versions"][0]
        for v, digest in ((2, version["digest"]), (1, "0" * 64), (1, "not a digest"), ("1", version["digest"])):
            with self.subTest(v=v, digest=digest[:6]), self.assertRaises(decide.Refused):
                floor.talk_go(PROJECT, number, v, digest)
        self.assertEqual([w for w in self.shop.wrote if w[0] == "PATCH" or w[1].endswith("/labels")], [])
        said = floor.talk_go(PROJECT, number, 1, version["digest"])
        self.assertEqual((said["version"], said["started"]), (1, True))
        ((_, _, patched),) = [w for w in self.shop.wrote if w[0] == "PATCH"]
        body = patched["body"]
        self.assertEqual(hoppers.head_block(body)[:3], [hoppers.DOOR, hoppers.KIND_LINE.format(kind="person"), hoppers.MERGES_PERSON])
        self.assertIn("> `Add a refund line to the till, and a test for it.`", body)
        self.assertIn("> `Take refunds off the total.`", body)                            # the request as first sent, below
        self.assertIn("factory-go", hoppers._labels(self.shop.issues[number]))
        self.assertEqual(self.shop.dispatched, [{"ref": "main", "inputs": {"item": str(number)}}])
        self.assertEqual(floor.talk_read(PROJECT, number, 0, 0)["state"], "agreed")
        with self.assertRaises(decide.Refused):
            floor.talk_go(PROJECT, number, 1, version["digest"])                          # once
        with self.assertRaises(decide.Refused):
            floor.talk_say(PROJECT, number, "One more thing")                              # finished

    def test_go_ahead_needs_somebody_who_may_write_now(self):
        floor = self.floor(Answering())
        number = self.sent(floor)["number"]
        version = floor.talk_read(PROJECT, number, 0, 0)["versions"][0]
        self.shop.push = False
        with self.assertRaises(decide.Refused):
            floor.talk_go(PROJECT, number, 1, version["digest"])
        self.assertEqual(floor.talk_read(PROJECT, number, 0, 0)["state"], "open")


class TheReviewsFindings(Base):
    """F210: the shared store used; nothing opened when the conversation is refused; a Go ahead that stopped half-way
    finished by the same version; and the remarks."""

    def test_a_refused_conversation_opens_nothing(self):
        floor = self.floor(Answering())
        talks = floor._talks(PROJECT)
        for n in range(intake.TALK_PER_DAY):
            talks.reserve(ME)
        with self.assertRaises(decide.Refused) as said:
            self.sent(floor)
        self.assertIn("Nothing was sent", str(said.exception))
        self.assertEqual([w for w in self.shop.wrote if w[1] == "issues"], [])

        class Down(stores.Memory):
            def count(self, *a, **k):
                raise stores.Unreachable("down")
        floor = self.floor(Answering())
        floor.talk_store = Down()
        with self.assertRaises(decide.Refused):
            self.sent(floor)
        self.assertEqual([w for w in self.shop.wrote if w[1] == "issues"], [])

    def test_a_store_that_fails_after_the_count_sends_it_the_ordinary_way(self):
        class Flaky(stores.Memory):
            def put_new(self, *a, **k):
                raise stores.Unreachable("down")
        floor = self.floor(Answering())
        floor.talk_store = Flaky()
        said = self.sent(floor)
        self.assertFalse(said["talk"])
        self.assertTrue(said["said"].startswith("Sent the ordinary way"))
        self.assertIn("factory-go", hoppers._labels(self.shop.issues[said["number"]]))       # never left waiting for a label
        self.assertEqual(self.shop.dispatched, [{"ref": "main", "inputs": {"item": str(said["number"])}}])

    def test_a_go_ahead_that_stopped_half_way_is_finished_by_the_same_version(self):
        floor = self.floor(Answering())
        number = self.sent(floor)["number"]
        version = floor.talk_read(PROJECT, number, 0, 0)["versions"][0]
        talks = floor._talks(PROJECT)
        talks._change(number, lambda held: {**held, "state": "agreed", "agreed": {"n": 1, "by": "alice", "at": 0}})     # stopped after the mark
        with self.assertRaises(decide.Refused):
            floor.talk_go(PROJECT, number, 2, version["digest"])                           # another version: no
        said = floor.talk_go(PROJECT, number, 1, version["digest"])
        self.assertTrue(said["started"])
        self.assertIn("factory-go", hoppers._labels(self.shop.issues[number]))
        self.assertIn("> `Add a refund line to the till, and a test for it.`", self.shop.issues[number]["body"])

    def test_a_lost_answer_after_the_label_is_not_taken_back(self):
        floor = self.floor(Answering())
        number = self.sent(floor)["number"]
        version = floor.talk_read(PROJECT, number, 0, 0)["versions"][0]
        real = self.shop.write

        def lost(method, path, body):
            said = real(method, path, body)
            if path.endswith("/labels"):
                raise intake.urllib.error.URLError("the answer was lost")
            return said
        self.shop.write = lost
        said = floor.talk_go(PROJECT, number, 1, version["digest"])
        self.assertTrue(said["started"])
        self.assertEqual(floor.talk_read(PROJECT, number, 0, 0)["state"], "agreed")

    def test_each_message_asks_the_right_to_write_and_a_closed_request_takes_none(self):
        floor = self.floor(Answering())
        number = self.sent(floor)["number"]
        self.shop.push = False
        with self.assertRaises(decide.Refused):
            floor.talk_say(PROJECT, number, "One more thing")                              # even the person who began it
        self.shop.push = True
        self.shop.issues[number]["state"] = "closed"
        with self.assertRaises(decide.Refused) as said:
            floor.talk_say(PROJECT, number, "One more thing")
        self.assertIn("closed", str(said.exception))
        self.shop.issues[number]["state"] = "open"
        self.assertEqual(floor.talk_say(PROJECT, number, "One more thing")["turns"][0]["who"], "person")

    def test_a_hosted_floor_keeps_its_conversations_in_the_table_it_was_started_with(self):
        import test_shared_sign_ins as hosted
        world = hosted.World(copies=1)
        copy = hosted.Copy(world, "a")
        mine = copy.signins._person("tok-a")
        floor = mine.maker("example/shop")
        self.assertIs(floor.talk_store, copy.store)
        self.assertIs(floor._talks("example/shop").store, copy.store)                     # the copies' shared table, not a memory of its own


class Routes(unittest.TestCase):
    def test_the_conversations_routes_are_the_pages_own(self):
        for path in (f"/api/v1/projects/{PROJECT}/my-requests/31/talk", f"/api/v1/projects/{PROJECT}/my-requests/31/go"):
            self.assertTrue(app.ASKS.fullmatch(path), path)
            self.assertIsNone(app.REQUESTS.fullmatch(path))
            self.assertIsNone(app.JOB.fullmatch(path))
        self.assertTrue(app.TALK_READ.fullmatch(f"/api/v1/projects/{PROJECT}/my-requests/31/talk"))
        self.assertIsNone(app.TALK_READ.fullmatch(f"/api/v1/projects/{PROJECT}/my-requests/0/talk"))


if __name__ == "__main__":
    unittest.main()
