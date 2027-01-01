"""The engine of "Talking it over first" (factory/talker.py): the nearest key that works, the service's own words when one does not, and never
the key itself. Anthropic, GitHub, AWS and every key here are made up: nothing is asked of anybody."""
import io
import json
import pathlib
import sys
import time
import unittest
import unittest.mock
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_ai_keys as made_up  # noqa: E402
import test_conversation as talking  # noqa: E402
from factory import ai_keys, intake, kms, shared, store, talker  # noqa: E402

setUpModule = talking.setUpModule
KEY, OTHER, ME, PROJECT = made_up.KEY, made_up.OTHER, made_up.ME, talking.PROJECT
OWNERS = [["project", 11], ["organisation", 22], ["person", 7]]


def stream(*texts, end="end_turn", stop=True):
    said = [{"type": "message_start", "message": {}}, {"type": "ping"}, {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "hm"}},
            *({"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": one}} for one in texts),
            {"type": "message_delta", "delta": {"stop_reason": end}}, *([{"type": "message_stop"}] if stop else [])]
    return b"".join(f"event: {one['type']}\ndata: {json.dumps(one)}\n\n".encode() for one in said)


def refusal(status, kind, words, code=None):
    body = json.dumps({"type": "error", "error": {"type": kind, "message": words, **({"details": {"error_code": code}} if code else {})}}).encode()
    return urllib.error.HTTPError(talker.ADDRESS, status, "no", {}, io.BytesIO(body))


class Service:
    """Anthropic, made up: what it says to each key, in turn."""

    def __init__(self, **says):
        self.says, self.asked = says, []

    def __call__(self, req, timeout=None):
        key = req.get_header("X-api-key")
        self.asked.append((req.full_url, key[-4:], json.loads(req.data)))
        said = self.says[key[-4:]]
        if isinstance(said, BaseException):
            raise said
        return io.BytesIO(said)


class Writing(unittest.TestCase):
    def setUp(self):
        self.keys, self.talks = made_up.made(), intake.Talks(store.Memory(), PROJECT)
        self.keys.model = talker.MODEL
        self.keys.put("project", 11, KEY, ME)

    def write(self, service, owners=OWNERS, brief="Refunds\n\nTake refunds off."):
        value = self.talks.begin(1, ME, brief)
        talker.write(self.talks.reply_for(1, 1, [{"who": "person", "text": brief}]), self.keys, owners, service)
        view = self.talks.view(self.talks.read(1))
        self.assertEqual(len(value["turns"]), 2)
        self.assertTrue(view["turns"][1]["sealed"])
        self.assertNotIn(KEY, json.dumps(view))
        self.assertNotIn(KEY, json.dumps(self.keys.look("project", 11)))
        return view["turns"][1], view["versions"]

    def test_a_reply_is_asked_for_as_the_documentation_says_and_its_request_becomes_a_version(self):
        service = Service(abcd=stream("You want refunds ", "off the total. <req", "uest>Refunds\nTake them", " off.</request>"))
        turn, versions = self.write(service)
        self.assertEqual((turn["text"], [v["text"] for v in versions]), ("You want refunds off the total. ", ["Refunds\nTake them off."]))
        self.assertFalse({"cut", "why"} & set(turn))
        (address, _, body), = service.asked
        self.assertEqual((address, body["model"], body["stream"], body["messages"]),
                         ("https://api.anthropic.com/v1/messages", "claude-sonnet-5-6", True, [{"role": "user", "content": "Refunds\n\nTake refunds off."}]))
        self.assertEqual(set(body), {"model", "max_tokens", "stream", "output_config", "system", "messages"})

    def test_a_refused_key_is_marked_and_said_and_the_next_is_used(self):
        self.keys.put("person", 7, OTHER, ME)
        for error, why in ((refusal(401, "authentication_error", f"invalid x-api-key {KEY}"), "refused"), (refusal(403, "permission_error", "no"), "refused"), (refusal(402, "billing_error", "pay"), "credit"),
                           (refusal(429, "rate_limit_error", "limit", "enforced_spend_limit_reached"), "credit"), (refusal(400, "invalid_request_error", "Your credit balance is too low"), "credit")):
            self.setUp()
            self.keys.put("person", 7, OTHER, ME)
            turn, _ = self.write(Service(abcd=error, wxyz=stream("Yes.")))
            self.assertEqual((turn["text"], self.keys.look("project", 11)["stopped"]["why"], self.keys.look("person", 7)["stopped"]), ("Yes.", why, None))
            self.assertTrue(turn["why"]["said"].startswith("This project's AI key "))
            self.assertEqual(turn["why"]["status"], error.code)

    def test_a_service_that_is_down_is_not_held_against_the_key_and_the_request_can_go_ahead_as_written(self):
        for error, status in ((refusal(529, "overloaded_error", "Overloaded"), 529), (refusal(500, "api_error", "x"), 500), (TimeoutError(), None), (urllib.error.URLError("x"), None), (stream("Yes", stop=False), None)):
            self.setUp()
            self.keys.put("person", 7, OTHER, ME)
            service = Service(abcd=error)
            turn, versions = self.write(service)
            self.assertEqual((turn["cut"], turn["why"]["said"], turn["why"]["status"]), (True, "The AI service isn't answering right now.", status))
            self.assertEqual((len(service.asked), self.keys.look("project", 11)["stopped"]), (1, None))
            self.assertEqual([v["text"] for v in versions], ["Refunds\n\nTake refunds off."])

    def test_a_key_that_stopped_is_left_alone_for_a_while_and_working_clears_it(self):
        self.write(Service(abcd=refusal(401, "authentication_error", "no")))
        self.talks.store = store.Memory()
        service = Service(abcd=stream("Yes."))
        self.assertEqual(self.write(service)[0]["why"]["said"], talker.SAID["none"])
        self.assertEqual(service.asked, [])
        self.keys.clock = lambda: 1000 + ai_keys.RESTS
        self.talks.store = store.Memory()
        self.assertEqual(self.write(service)[0]["text"], "Yes.")
        self.assertIsNone(self.keys.look("project", 11)["stopped"])

    def test_a_key_opens_for_its_owner_alone_and_nothing_is_asked_where_it_cannot_be_opened(self):
        item = self.keys.store.get("ai-key/project/11").value
        self.keys.store.put("ai-key/project/12", item)
        self.assertIsNone(self.keys.opened("project", 12))
        self.keys.locker.unlock = lambda *a: (_ for _ in ()).throw(kms.Unreachable("x"))
        service = Service()
        self.assertEqual((self.write(service)[0]["why"]["said"], service.asked), (ai_keys.NOT_READ, []))

    def test_an_answer_the_service_declines_or_cuts_short_is_no_version(self):
        self.assertEqual(self.write(Service(abcd=stream(end="refusal")))[0]["why"]["said"], "The AI would not answer that.")
        self.talks.store = store.Memory()
        self.assertEqual(self.write(Service(abcd=stream("Yes. <request>half of it")))[1], [])


class OnTheFloor(talking.Base):
    def test_it_is_on_exactly_where_a_key_resolves_and_says_what_is_missing(self):
        floor = self.floor()
        floor.ai_keys = keys = made_up.made()
        self.assertEqual({k: v for k, v in floor.my_requests(PROJECT).items() if k.startswith("talk")}, {"talk_needs": "key"})
        mine = floor.login()["id"]
        keys.put("person", mine, KEY, ME)
        self.assertTrue(floor.my_requests(PROJECT)["talk"])
        keys.mark("person", mine, keys.store.get(f"ai-key/person/{mine}").version, "refused", 401, "no")
        self.assertEqual(floor.my_requests(PROJECT)["talk_needs"], "working")

    def test_somebody_who_may_only_read_is_told_nothing_of_the_keys(self):
        floor = self.floor()
        floor.ai_keys = keys = made_up.made()
        self.shop.push = False
        for held in (False, True):
            if held:
                keys.put("person", floor.login()["id"], KEY, ME)
            listed = floor.my_requests(PROJECT)
            self.assertEqual((listed["ready"], listed["may"], [k for k in listed if k.startswith("talk")]), (True, False, []))

    def test_on_a_floor_whose_copies_share_a_store_the_reply_is_left_by_number_and_written_once(self):
        floor = self.floor()
        floor.ai_keys, floor.talk_store = made_up.made(), store.Memory()
        floor.ai_keys.model = talker.MODEL
        floor.ai_keys.put("person", floor.login()["id"], KEY, ME)
        copies = type("Copies", (), {"store": floor.talk_store, "clock": staticmethod(time.time), "ai_keys": floor.ai_keys, "rooms": {}})()
        floor.talk_later = lambda *a: shared.SignIns._leave_reply(copies, *a)
        number = self.sent(floor)["number"]
        left = floor.talk_store.get(f"replies/{PROJECT.lower()}").value
        self.assertEqual(left["replies"][0][:2], [number, 1])
        self.assertNotIn(KEY, json.dumps(left))
        service = Service(abcd=stream("Yes."))
        with unittest.mock.patch.object(talker.write, "__defaults__", (service, *talker.write.__defaults__[1:])):
            self.assertEqual([shared.SignIns._write_replies(copies, PROJECT) for _ in range(2)], [1, 0])
        self.assertEqual(floor.talk_read(PROJECT, number, 1, 0)["turns"][0]["text"], "Yes.")


if __name__ == "__main__":
    unittest.main()
