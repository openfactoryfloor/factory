"""The request door's mark (hoppers.DOOR): a request that came in through the door never starts by itself."""
import unittest

from factory import builder, config, hoppers, status
from test_builder import Site
from test_hoppers import ALICE, MALLORY, RULED, issue, report
from test_status import NOW
import test_unattended as unattended

DOOR_BODY = hoppers.DOOR + "\nThis request came in through the request door from example-form.\n\n> Export orders as a spreadsheet"


class TheRule(unittest.TestCase):
    def test_a_door_request_waits_for_a_person_whoever_opened_it_and_whatever_the_hopper_says(self):
        wanted = hoppers.settings(config.parse(unattended.ON + unattended.HOPPERS))      # unattended mode on
        ideas = wanted["hoppers"][0]
        self.assertEqual((ideas["pick_up"], ideas.get("unattended")), ("agent", True))
        door = {"number": 3, "user": ALICE, "labels": [{"name": "idea"}], "body": DOOR_BODY}
        self.assertEqual(hoppers.may_start(door, ideas, wanted["builder"], lambda login: True),
                         (False, "it came in through the request door, so it waits for a person's go-ahead"))
        plain = {**door, "body": "Export orders as a spreadsheet"}
        self.assertTrue(hoppers.may_start(plain, ideas, wanted["builder"], lambda login: True)[0])     # the same issue without the mark starts
        own = {**door, "user": {"login": "github-actions[bot]", "type": "Bot"}}                          # even the factory's own account
        self.assertFalse(hoppers.may_start(own, ideas, wanted["builder"], lambda login: True)[0])

    def test_a_persons_go_ahead_still_lets_it_go(self):
        wanted = hoppers.settings(config.parse(RULED))
        bugs = [h for h in wanted["hoppers"] if h["id"] == "bugs"][0]
        door = {"number": 3, "user": ALICE, "labels": [{"name": "bug"}, {"name": "factory-go"}], "body": DOOR_BODY}
        self.assertEqual(hoppers.may_start(door, bugs, wanted["builder"], lambda login: True), (True, "a person gave it the go-ahead"))

    def test_the_mark_is_read_wherever_and_however_it_is_written_since_it_only_ever_makes_an_item_wait(self):
        for body in (hoppers.DOOR, "words\n<!--factory-request-door-->", "> quoted <!-- FACTORY-REQUEST-DOOR v=2 -->", "x " * 500 + hoppers.DOOR):
            self.assertTrue(hoppers.came_through_door({"body": body}), body[:40])
        for body in ("", None, "factory-request-door", "<!-- factory-request-doors -->", "<!-- a factory-request-door -->"):
            self.assertFalse(hoppers.came_through_door({"body": body}), body)

    def test_a_stranger_who_types_the_mark_only_makes_their_own_issue_wait(self):
        wanted = hoppers.settings(config.parse(RULED))
        bugs = [h for h in wanted["hoppers"] if h["id"] == "bugs"][0]
        theirs = {"number": 4, "user": MALLORY, "labels": [{"name": "bug"}], "body": hoppers.DOOR}
        self.assertFalse(hoppers.may_start(theirs, bugs, wanted["builder"], lambda login: login == "alice")[0])


class ReportedAndNotPicked(unittest.TestCase):
    def test_in_an_agent_hopper_with_unattended_mode_on_it_is_reported_as_waiting_and_not_picked(self):
        rules = unattended.ON + "hoppers:" + RULED.split("hoppers:", 1)[1].replace("    pick_up: agent\n", "")    # bugs says no pick_up: unattended makes it an agent's
        cfg = config.parse(rules)
        self.assertTrue(cfg.get("unattended"))
        door = issue(3, "Export orders", ["bug"], body=DOOR_BODY, user=ALICE)
        gh = Site(issues=[door])
        found = status.gather(gh, cfg, 7, NOW)
        item = [i for h in found["hoppers"]["hoppers"] for i in h["waiting"] if i["number"] == 3][0]
        self.assertFalse(item["start"])
        self.assertIn("Waits for a person: it came in through the request door, so it waits for a person's go-ahead.",
                      " ".join(status.render(found).split()))
        self.assertEqual(builder.pick(gh, cfg, NOW), {"why": "nothing waiting may be started"})
        self.assertIn("may not be started", builder.pick(gh, cfg, NOW, 3)["why"])
        same = issue(3, "Export orders", ["bug"], body="Export orders", user=ALICE)       # without the mark it would have been picked
        self.assertEqual(builder.pick(Site(issues=[same]), cfg, NOW)["item"]["number"], 3)


class InAPersonsHopper(unittest.TestCase):
    def test_the_report_says_an_item_came_through_the_door_in_a_persons_hopper_too(self):
        door = issue(5, "Export orders", ["enhancement"], body=DOOR_BODY, user=ALICE)
        found = report(Site(issues=[door]), RULED)
        self.assertIn("#5: waiting", status.render(found))
        self.assertIn("Came in through the request door.", " ".join(status.render(found).split()))
        plain = issue(5, "Export orders", ["enhancement"], body="Export orders", user=ALICE)
        self.assertNotIn("request door", status.render(report(Site(issues=[plain]), RULED)))


if __name__ == "__main__":
    unittest.main()
