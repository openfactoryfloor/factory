"""Request office, step 1: what holds the builder's `at_once`, and the circuit breaker (hoppers.gather,
builder.pick, the status report). A built change in the bin is a person's and no longer holds `at_once`; nor does
one that passed its review and tests and waits only for a person to merge. While `builder.stuck_most` of the
builder's own items are in the bin, no new item is started; changes sent back are still taken up again."""
import datetime
import unittest

from factory import config, hoppers, status
from test_hoppers import ALICE, RULED, Ruled, issue

NOW = datetime.datetime(2026, 1, 20, 12, tzinfo=datetime.timezone.utc)
BUILDER_SAID = {"user": {"login": "github-actions[bot]"}, "body": "**The builder could not build this**, so it is in the bin.\n" + hoppers.BUILDER_BINNED}


def change(number, item, **more):
    return {"number": number, "item": item, "title": "", "labels": [], "sent_back": 0, "stands": "waiting", "since": "2026-01-19T12:00:00Z",
            "draft": False, "tests": None, **more}


class Shop(Ruled):
    def __init__(self, *a, comments=None, **kw):
        super().__init__(*a, **kw)
        self.comments = comments or {}

    def pages(self, path, limit):
        if path.startswith("issues/") and path.endswith("/comments"):
            found = self.comments.get(int(path.split("/")[1]), [])
            if isinstance(found, Exception):
                raise found
            return found
        return super().pages(path, limit)


def gathered(gh, changes, text=""):
    wanted = hoppers.settings(config.parse(RULED + text))
    return hoppers.gather(gh, wanted, NOW, "2026-01-13T12:00:00Z", changes, [], {}, None, lambda login: login == "alice")["builder"]


class WhatHoldsAtOnce(unittest.TestCase):
    def issues(self):
        return [issue(2, "Built", ["bug"], user=ALICE), issue(3, "Next", ["bug"], "2026-01-11T12:00:00Z", user=ALICE)]

    def test_one_being_worked_on_holds_it(self):
        found = gathered(Shop(issues=self.issues()), [change(50, 2)])
        self.assertEqual((found["in_progress"], found["next"]), ([50], None))

    def test_one_in_the_bin_does_not(self):
        found = gathered(Shop(issues=self.issues()), [change(50, 2, labels=["factory-bin"])])
        self.assertEqual((found["in_progress"], found["stuck"], found["next"]), ([], [50], 3))
        found = gathered(Shop(issues=self.issues()), [change(50, 2, sent_back=3, stands="sent_back")])       # by the bin's own rule
        self.assertEqual((found["in_progress"], found["next"]), ([], 3))

    def test_one_that_passed_and_waits_only_for_a_person_to_merge_does_not(self):
        found = gathered(Shop(issues=self.issues()), [change(50, 2, stands="ready", tests="passed")])
        self.assertEqual((found["in_progress"], found["for_merging"], found["next"]), ([], [50], 3))
        for unfinished in ({"stands": "ready", "tests": None}, {"stands": "ready", "tests": "failed"}, {"stands": "waiting", "tests": "passed"},
                           {"stands": "ready", "tests": "passed", "draft": True}):
            with self.subTest(unfinished=unfinished):
                found = gathered(Shop(issues=self.issues()), [change(50, 2, **unfinished)])
                self.assertEqual(found["in_progress"], [50])

    def test_its_item_is_never_started_again_while_its_change_is_open(self):
        found = hoppers.gather(Shop(issues=self.issues()), hoppers.settings(config.parse(RULED)), NOW, "2026-01-13T12:00:00Z",
                               [change(50, 2, labels=["factory-bin"])], [], {}, None, lambda login: True)
        (bugs, _) = found["hoppers"]
        self.assertEqual([(i["number"], i["building"]) for i in bugs["waiting"]], [(2, 50), (3, None)])


class TheWaitingBrake(unittest.TestCase):
    def test_no_new_item_while_more_than_waiting_most_wait_only_for_a_person(self):
        issues = [issue(n, f"Built {n}", ["bug"], user=ALICE) for n in range(10, 16)] + [issue(3, "Next", ["bug"], "2026-01-01T12:00:00Z", user=ALICE)]
        passed = [change(60 + n, 10 + n, stands="ready", tests="passed") for n in range(6)]
        found = gathered(Shop(issues=issues), passed[:5])                  # five wait: as many as allowed, so on
        self.assertEqual((found["waiting_full"], found["next"]), (False, 3))
        found = gathered(Shop(issues=issues), passed)                      # six: more than five
        self.assertEqual((found["waiting_full"], found["next"]), (True, None))
        found = gathered(Shop(issues=issues), passed, "  waiting_most: 6\n")
        self.assertEqual(found["next"], 3)

    def test_the_setting_is_read_strictly(self):
        for bad in ("0", "21", "five", "true"):
            with self.subTest(bad=bad), self.assertRaises(hoppers.HopperError):
                hoppers.settings(config.parse(RULED + f"  waiting_most: {bad}\n"))

    def test_the_report_says_so(self):
        lines = status.hopper_lines({"hoppers": [{"id": "bugs", "label": "bug", "pick_up": "agent", "waiting": [], "done": 0, "dropped": 0}],
                                     "builder": {"at_once": 1, "in_progress": [], "for_merging": list(range(60, 66)), "stuck": [], "stuck_most": 3,
                                                 "stopped": False, "waiting_most": 5, "waiting_full": True, "next": None, "used": True},
                                     "bin": None, "times": {"done": 0, "asked_to_done": None, "traced": 0, "asked_to_live": None}}, 7)
        self.assertIn("No new item is started: 6 built changes wait only for a person to merge them, more than builder.waiting_most (5)", "\n".join(lines))


class TheBreaker(unittest.TestCase):
    def test_it_stops_new_items_at_stuck_most(self):
        binned = [issue(n, f"Could not {n}", ["bug", "factory-bin"], user=ALICE) for n in (4, 5)]
        ready = issue(3, "Next", ["bug"], "2026-01-11T12:00:00Z", user=ALICE)
        gh = Shop(issues=[ready, *binned], comments={4: [BUILDER_SAID], 5: [BUILDER_SAID]})
        found = gathered(gh, [change(50, 2, labels=["factory-bin"])])
        self.assertEqual((found["stuck"], found["stopped"], found["next"]), ([4, 5, 50], True, None))
        found = gathered(gh, [change(50, 2, labels=["factory-bin"])], "  stuck_most: 4\n")
        self.assertEqual((found["stopped"], found["next"]), (False, 3))

    def test_only_what_the_builder_binned_counts_and_an_unreadable_comment_list_counts(self):
        person = {"user": {"login": "alice"}, "body": "**The builder could not build this** (I wrote this)"}
        binned = [issue(n, "x", ["bug", "factory-bin"], user=ALICE) for n in (4, 5, 6)]
        gh = Shop(issues=binned, comments={4: [person], 5: [], 6: [{"user": {"login": "github-actions[bot]"}, "body": "something else"}]})
        self.assertEqual(gathered(gh, [])["stuck"], [])
        gh = Shop(issues=binned, comments={4: OSError("down"), 5: [BUILDER_SAID], 6: [{"user": {"login": "github-actions[bot]"}, "body": "**The builder could not build this**, so it is in the bin."}]})
        self.assertEqual(gathered(gh, [])["stuck"], [4, 5, 6])          # the old words without the mark still count

    def test_padding_cannot_hide_the_builders_comment(self):
        binned = [issue(4, "x", ["bug", "factory-bin"], user=ALICE)]
        padded = [{"user": {"login": "mallory"}, "body": "padding"}] * hoppers.COMMENTS_READ          # as many as are read: not all were
        self.assertEqual(gathered(Shop(issues=binned, comments={4: padded}), [])["stuck"], [4])
        self.assertEqual(gathered(Shop(issues=binned, comments={4: padded[:50]}), [])["stuck"], [])

    def test_the_setting_is_read_strictly(self):
        for bad in ("0", "11", "two", "true"):
            with self.subTest(bad=bad), self.assertRaises(hoppers.HopperError):
                hoppers.settings(config.parse(RULED + f"  stuck_most: {bad}\n"))
        self.assertEqual(hoppers.settings(config.parse(RULED + "  stuck_most: 1\n"))["builder"]["stuck_most"], 1)

    def test_the_report_says_why_nothing_new_starts(self):
        lines = status.hopper_lines({"hoppers": [{"id": "bugs", "label": "bug", "pick_up": "agent", "waiting": [], "done": 0, "dropped": 0}],
                                     "builder": {"at_once": 1, "in_progress": [], "for_merging": [61], "stuck": [4, 5, 50], "stuck_most": 3, "stopped": True,
                                                 "next": None, "used": True},
                                     "bin": None, "times": {"done": 0, "asked_to_done": None, "traced": 0, "asked_to_live": None}}, 7)
        said = "\n".join(lines)
        self.assertIn("No new item is started: 3 of the builder's items are in the bin", said)
        self.assertIn("Changes sent back are still taken up again", said)
        self.assertIn("1 built change has passed and waits only for a person to merge", said)


if __name__ == "__main__":
    unittest.main()
