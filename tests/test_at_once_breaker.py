"""The builder's limits, per requester, and fair turns (hoppers.gather, builder.pick, the status report;
docs/HOPPERS.md). A built change holds an `at_once` slot only while machines work on it; once it waits on a person
it is counted in its requester's own waiting brake. A requester whose own built changes are stuck (`stuck_most`) or
wait on a person (more than `waiting_most`) gets no new item started; everybody else's start as usual. Across the
project, only the backstop (`stuck_most_project`) stops everybody. Waiting requests are taken in turn: the requester
served least recently first. Who a requester is: hoppers.requester."""
import datetime
import unittest

from factory import builder, config, hoppers, status
from test_hoppers import ALICE, MALLORY, RULED, Ruled, issue

NOW = datetime.datetime(2026, 1, 20, 12, tzinfo=datetime.timezone.utc)
BOB = {"login": "bob", "type": "User"}
BUILDER_SAID = {"user": {"login": "github-actions[bot]"}, "body": "**The builder could not build this**, so it is in the bin.\n" + hoppers.BUILDER_BINNED}
WRITERS = ("alice", "bob", "example-owner")      # (example-owner: the request door's server account, which may write)


def change(number, item, **more):
    return {"number": number, "item": item, "title": "", "labels": [], "sent_back": 0, "stands": "waiting", "since": "2026-01-19T12:00:00Z",
            "opened": "2026-01-19T12:00:00Z", "last": "2026-01-20T11:30:00Z", "updated": "2026-01-20T11:30:00Z", "versions": 1, "draft": False,
            "tests": None, **more}


def failed(number, item, **more):
    """A built change stuck by a rule: its tests failed on its last allowed version (its newest event is fresh)."""
    return change(number, item, stands="ready", tests="failed", versions=3, **more)


def built(number, item, who, opened):
    """A pull request the builder built for `who` (as listed by GitHub, with the builder's mark in its body)."""
    return {"number": number, "created_at": opened, "body": f"Fixes #{item}\n" + hoppers.REQUESTER_MARK.format(who=who),
            "head": {"ref": f"factory/item-{item}", "repo": {"full_name": "example/shop"}}}


class Shop(Ruled):
    repo = "example/shop"

    def __init__(self, *a, comments=None, served=(), **kw):
        super().__init__(*a, **kw)
        self.comments, self.served = comments or {}, list(served)

    def get(self, path):
        if path.startswith("pulls?state=all&sort=created"):
            self.asked.append(path)
            return self.served
        return super().get(path)

    def pages(self, path, limit):
        if path.startswith("issues/") and path.endswith("/comments"):
            found = self.comments.get(int(path.split("/")[1]), [])
            if isinstance(found, Exception):
                raise found
            return found
        return super().pages(path, limit)


def gathered(gh, changes, text="", review="machine"):
    wanted = hoppers.settings(config.parse(RULED + text))
    return hoppers.gather(gh, wanted, NOW, "2026-01-13T12:00:00Z", changes, [], {}, None, lambda login: login in WRITERS, review=review)["builder"]


class OnMachinesOrAPerson(unittest.TestCase):
    def test_exactly_as_the_report_reads_it(self):
        machines = ({"stands": "waiting"}, {"stands": "quiet"}, {"stands": "sent_back"}, {"stands": "ready", "tests": None},
                    {"stands": "ready", "tests": "failed"}, {"stands": "waiting", "tests": "failed"})
        person = ({"stands": "person"}, {"stands": "error"}, {"stands": "ready", "tests": "passed"}, {"stands": "waiting", "draft": True},
                  {"stands": "sent_back", "draft": True})
        for more in machines:
            with self.subTest(machines=more):
                self.assertTrue(hoppers.on_machines(change(1, 1, **more), "machine"))
        for more in person:
            with self.subTest(person=more):
                self.assertFalse(hoppers.on_machines(change(1, 1, **more), "machine"))
        # Where a person gives every review, a change waiting for its review waits on a person.
        self.assertFalse(hoppers.on_machines(change(1, 1, stands="waiting"), "person"))
        self.assertTrue(hoppers.on_machines(change(1, 1, stands="sent_back"), "person"))
        # With no review station: its tests decide.
        self.assertTrue(hoppers.on_machines(change(1, 1, stands="quiet", tests=None), "none"))
        self.assertFalse(hoppers.on_machines(change(1, 1, stands="quiet", tests="passed"), "none"))
        self.assertEqual((hoppers.reviewed_by({}), hoppers.reviewed_by({"review": {"station": "qa"}}),
                          hoppers.reviewed_by({"review": {"station": "qa", "automatic": {"account": "x"}}})), ("none", "person", "machine"))


class WhatHoldsAtOnce(unittest.TestCase):
    def issues(self):
        return [issue(2, "Built", ["bug"], user=ALICE), issue(3, "Next", ["bug"], "2026-01-11T12:00:00Z", user=BOB)]

    def test_only_machines_work_holds_a_slot(self):
        self.assertEqual(gathered(Shop(issues=self.issues()), [change(50, 2)])["in_progress"], [50])
        for waits in ({"stands": "person"}, {"stands": "ready", "tests": "passed"}, {"draft": True}):
            with self.subTest(waits=waits):
                found = gathered(Shop(issues=self.issues()), [change(50, 2, **waits)])
                self.assertEqual((found["in_progress"], found["waiting"], found["next"]), ([], [50], 3))
        found = gathered(Shop(issues=self.issues()), [change(50, 2, labels=["factory-bin"])])
        self.assertEqual((found["in_progress"], found["stuck"], found["next"]), ([], [50], 3))

    def test_with_a_person_reviewing_everything_each_requester_stops_at_their_own_limit(self):
        issues = [issue(n, f"A {n}", ["bug"], user=ALICE) for n in range(10, 17)] + [issue(3, "B", ["bug"], user=BOB)]
        found = gathered(Shop(issues=issues), [change(60 + n, 10 + n) for n in range(6)], review="person")
        self.assertEqual(found["in_progress"], [])                                  # nobody's change holds a slot
        self.assertIn("alice", found["held"])                                        # alice: six wait on a person
        self.assertEqual(found["next"], 3)                                           # bob goes on

    def test_its_item_is_never_started_again_while_its_change_is_open(self):
        found = hoppers.gather(Shop(issues=self.issues()), hoppers.settings(config.parse(RULED)), NOW, "2026-01-13T12:00:00Z",
                               [change(50, 2, labels=["factory-bin"])], [], {}, None, lambda login: True)
        (bugs, _) = found["hoppers"]
        self.assertEqual({(i["number"], i["building"]) for i in bugs["waiting"]}, {(2, 50), (3, None)})


class NothingForgottenHoldsAPlace(unittest.TestCase):
    """The review of #199: a built change no machine will work on again holds no `at_once` place. Each case with one
    requester's change left so, and a second requester's request waiting, at `at_once: 1`."""

    def issues(self, closed=False):
        return [issue(2, "A's", ["bug"], user=ALICE, **({"state": "closed"} if closed else {})), issue(9, "B's", ["bug"], user=BOB)]

    def check(self, changes, issues=None, review="machine", tested=True, text=""):
        wanted = hoppers.settings(config.parse(RULED + text))
        found = hoppers.gather(Shop(issues=issues or self.issues()), wanted, NOW, "2026-01-13T12:00:00Z", changes, [], {}, None,
                               lambda login: login in WRITERS, review=review, tested=tested)["builder"]
        self.assertEqual((found["in_progress"], found["next"]), ([], 9))
        return found

    def test_a_passed_without_a_tests_station(self):
        self.check([change(50, 2, stands="ready", tests=None)], tested=False)
        self.check([change(50, 2, stands="quiet", tests=None)], review="none", tested=False)        # no review station and no tests station

    def test_b_tests_failed_and_versions_used_up_goes_to_the_bin(self):
        found = self.check([change(50, 2, stands="ready", tests="failed", versions=3)])
        self.assertEqual(found["stuck"], [50])
        binned = hoppers.in_the_bin({"label": "factory-bin", "sent_back": 3, "unanswered": 72, "held_after": 48}, [],
                                    [change(50, 2, stands="ready", tests="failed", versions=3)], NOW)
        self.assertIn("its tests failed on its last allowed version (3 of 3)", binned[0]["why"])

    def test_c_sent_back_or_failed_with_its_request_closed(self):
        closed = self.issues(closed=True)
        self.check([change(50, 2, stands="sent_back")], issues=closed)
        self.check([change(50, 2, stands="ready", tests="failed")], issues=closed)

    def test_d_nothing_happening_for_longer_than_three_hours(self):
        self.assertEqual(hoppers.STILL_HOURS, 3)
        self.check([change(50, 2, stands="quiet", last="2026-01-20T08:30:00Z")])                   # its review never given
        self.check([change(50, 2, stands="waiting", last="2026-01-20T08:30:00Z")])
        wanted = hoppers.settings(config.parse(RULED))
        found = hoppers.gather(Shop(issues=self.issues()), wanted, NOW, "2026-01-13T12:00:00Z", [change(50, 2, stands="quiet", last="2026-01-20T09:30:00Z")],
                               [], {}, None, lambda login: login in WRITERS, review="machine", tested=True)["builder"]
        self.assertEqual(found["in_progress"], [50])                                              # two and a half hours: still machines'


class TheBackstopCountsOnlyWhatIsFresh(unittest.TestCase):
    def test_ten_requesters_with_an_old_forgotten_item_each_stop_nobody(self):
        people = [{"login": f"p{n}", "type": "User"} for n in range(10)]
        issues = [issue(20 + n, "x", ["bug"], user=people[n]) for n in range(10)] + [issue(9, "next", ["bug"], user=BOB)]
        old = [failed(60 + n, 20 + n, last="2026-01-18T12:00:00Z") for n in range(10)]
        self.assertEqual(gathered(Shop(issues=issues), old)["stopped"], False)                    # two days old: a resting state
        fresh = [failed(60 + n, 20 + n, last="2026-01-20T06:00:00Z") for n in range(10)]
        self.assertEqual(gathered(Shop(issues=issues), fresh)["stopped"], True)                   # all within a day: something is broken
        self.assertEqual(hoppers.BACKSTOP_HOURS, 24)

    def test_comments_labels_and_edits_on_old_binned_changes_leave_it_unmoved(self):
        people = [{"login": f"p{n}", "type": "User"} for n in range(10)]
        issues = [issue(20 + n, "x", ["bug"], user=people[n]) for n in range(10)] + [issue(9, "next", ["bug"], user=BOB)]
        # Old, stuck by a rule; then commented on, labelled and edited today: GitHub's updated_at moves, its events do not.
        old = [failed(60 + n, 20 + n, last="2026-01-18T12:00:00Z", updated="2026-01-20T11:59:00Z", labels=["factory-bin"]) for n in range(10)]
        talk = {60 + n: [{"user": {"login": "mallory"}, "body": "bump", "created_at": "2026-01-20T11:59:00Z"}] for n in range(10)}
        self.assertFalse(gathered(Shop(issues=issues, comments=talk), old)["stopped"])
        # Given the bin's label by a person: never counts, however fresh.
        labelled = [change(60 + n, 20 + n, labels=["factory-bin"], last="2026-01-20T11:00:00Z") for n in range(10)]
        self.assertFalse(gathered(Shop(issues=issues), labelled)["stopped"])
        # Given it by the builder: from its own binning comment's time.
        said = {60 + n: [{**BUILDER_SAID, "created_at": "2026-01-20T10:00:00Z"}] for n in range(10)}
        self.assertTrue(gathered(Shop(issues=issues, comments=said), labelled)["stopped"])
        said_old = {60 + n: [{**BUILDER_SAID, "created_at": "2026-01-10T10:00:00Z"}] for n in range(10)}
        self.assertFalse(gathered(Shop(issues=issues, comments=said_old), labelled)["stopped"])
        # "Sent back, and no new version since" never counts as fresh.
        quiet = [change(60 + n, 20 + n, stands="sent_back", since="2026-01-10T10:00:00Z", last="2026-01-20T11:00:00Z") for n in range(10)]
        self.assertFalse(gathered(Shop(issues=issues), quiet)["stopped"])

    def test_the_builder_records_whose_request_it_binned(self):
        import io
        from test_builder import CFG, Site, BUG
        gh = Site(issues=[BUG])
        builder.to_the_bin(gh, 3, "factory-bin", "declined", "", CFG, "alice")
        body = gh.wrote[1][2]["body"]
        self.assertIn("\n" + hoppers.REQUESTER_MARK.format(who="alice") + "\n", body)
        # Read back: an edit to the issue afterwards (another opener) cannot move it out of alice's count.
        found = hoppers._binned_by_builder(type("G", (), {"pages": lambda self, path, limit: [{"user": {"login": "github-actions[bot]"}, "body": body,
                                                                                                    "created_at": "2026-01-20T10:00:00Z"}]})(), 3)
        self.assertEqual(found, ("2026-01-20T10:00:00Z", "alice"))

    def test_an_item_the_builder_binned_counts_from_its_binning_comment(self):
        people = [{"login": f"p{n}", "type": "User"} for n in range(10)]
        binned = [issue(20 + n, "x", ["bug", "factory-bin"], user=people[n]) for n in range(10)]
        said = lambda when: [{**BUILDER_SAID, "created_at": when}]                                 # noqa: E731
        self.assertFalse(gathered(Shop(issues=binned, comments={20 + n: said("2026-01-10T12:00:00Z") for n in range(10)}), [])["stopped"])
        self.assertTrue(gathered(Shop(issues=binned, comments={20 + n: said("2026-01-20T10:00:00Z") for n in range(10)}), [])["stopped"])


class PerRequester(unittest.TestCase):
    def test_a_requesters_own_stuck_changes_stop_only_their_new_items(self):
        issues = [issue(n, f"A {n}", ["bug"], user=ALICE) for n in (2, 4, 5)] + [issue(7, "A next", ["bug"], "2026-01-01T12:00:00Z", user=ALICE),
                                                                                  issue(8, "B next", ["bug"], user=BOB)]
        changes = [change(50 + n, n, labels=["factory-bin"]) for n in (2, 4, 5)]
        found = gathered(Shop(issues=issues), changes)
        self.assertEqual(found["held"], {"alice": {"why": "stuck", "changes": [52, 54, 55]}})
        self.assertEqual((found["stopped"], found["next"]), (False, 8))             # bob's starts; alice's older one does not
        said = builder.limits_said(found)
        self.assertIn("#52, #54, #55", said["held"]["alice"])
        found = gathered(Shop(issues=issues), changes[:2])
        self.assertEqual(found["held"], {})                                          # two stuck: not held
        self.assertEqual(found["next"], 8)                                           # (bob's turn all the same: alice has changes open)

    def test_the_waiting_brake_counts_per_requester(self):
        issues = [issue(n, f"A {n}", ["bug"], user=ALICE) for n in range(10, 16)] + [issue(3, "A next", ["bug"], "2026-01-01T12:00:00Z", user=ALICE),
                                                                                    issue(9, "B next", ["bug"], user=BOB)]
        passed = [change(60 + n, 10 + n, stands="ready", tests="passed") for n in range(6)]
        self.assertEqual(gathered(Shop(issues=issues), passed[:5])["held"], {})                    # five: as many as allowed
        found = gathered(Shop(issues=issues), passed)
        self.assertEqual((found["held"]["alice"]["why"], found["next"]), ("waiting", 9))         # six: alice held, bob on
        self.assertEqual(gathered(Shop(issues=issues), passed, "  waiting_most: 6\n")["held"], {})

    def test_what_cannot_be_read_is_nobodys_own_limit_and_counts_towards_the_backstop(self):
        issues = [issue(9, "B next", ["bug"], user=BOB)]

        class Unread(Shop):
            def get(self, path):
                if path.startswith("issues/") and path.split("/")[1].isdigit():
                    raise OSError("down")
                return super().get(path)
        found = gathered(Unread(issues=issues), [change(50 + n, 20 + n, labels=["factory-bin"]) for n in range(4)])
        self.assertEqual((found["held"], found["stuck"], found["next"]), ({}, [50, 51, 52, 53], 9))

    def test_the_requester_recorded_when_the_pull_request_was_opened_counts_and_an_edit_charges_nobody_else(self):
        issues = [issue(2, "A", ["bug"], user=ALICE), issue(9, "B next", ["bug"], user=BOB)]
        stuck = lambda who: [change(50 + n, 2, labels=["factory-bin"], requester=who) for n in range(3)]     # noqa: E731
        self.assertEqual(list(gathered(Shop(issues=issues), stuck("alice"))["held"]), ["alice"])            # mark and issue agree
        self.assertEqual(gathered(Shop(issues=issues), stuck("bob"))["held"], {})                            # they disagree: nobody's
        self.assertEqual(list(gathered(Shop(issues=issues), stuck(None))["held"]), ["alice"])               # no mark: the issue's
        gone = [issue(9, "B next", ["bug"], user=BOB)]

        class Unread(Shop):
            def get(self, path):
                if path.startswith("issues/") and path.split("/")[1].isdigit():
                    raise OSError("down")
                return super().get(path)
        self.assertEqual(list(gathered(Unread(issues=gone), stuck("alice"))["held"]), ["alice"])            # the issue unreadable: the mark
        self.assertEqual(hoppers.requester_marked({"body": "x\n" + hoppers.REQUESTER_MARK.format(who="alice")}), "alice")
        for body in ("", hoppers.REQUESTER_MARK.format(who="alice") * 2, hoppers.REQUESTER_MARK.format(who="alice") + "\nwords after it",
                     " " + hoppers.REQUESTER_MARK.format(who="alice"), hoppers.REQUESTER_MARK.format(who="Alice")):
            with self.subTest(body=body):
                self.assertIsNone(hoppers.requester_marked({"body": body}))

    def test_a_key_part_edited_or_added_still_charges_what_was_recorded(self):
        server = {"login": "example-owner", "type": "User"}
        k1, k2, k3 = "1" * 16, "2" * 16, "3" * 16
        door = lambda n, k: issue(n, f"#{n}", ["bug"], user=server, body="\n".join([hoppers.DOOR, hoppers.KEY_LINE.format(key=k), "> `x`"]))  # noqa: E731
        plain = issue(8, "the server's own", ["bug"], user=server)
        go = lambda i: {**i, "labels": i["labels"] + [{"name": "factory-go"}]}       # noqa: E731  (a person gave the go-ahead)
        issues = [door(2, k3), door(3, k3), door(4, k3),                              # K1's built items, their key lines since edited to K3
                  go(door(5, k2)), go(plain)]                                         # K2's waiting request, and a plain one by the same account
        changes = [change(50 + n, 2 + n, labels=["factory-bin"], requester=f"example-owner#{k1}") for n in range(3)]
        found = gathered(Shop(issues=issues), changes)
        self.assertEqual(list(found["held"]), [f"example-owner#{k1}"])                 # K1 stays held at its own limit
        self.assertNotIn(f"example-owner#{k2}", found["held"])
        self.assertNotIn("example-owner", found["held"])                               # nor the plain opener
        self.assertIn(found["next"], (5, 8))                                           # K2's and the plain one go on
        self.assertFalse(found["stopped"])
        # A door line added to the issue later, the record being the plain login: the plain login.
        added = [change(50 + n, 2 + n, labels=["factory-bin"], requester="example-owner") for n in range(3)]
        self.assertEqual(list(gathered(Shop(issues=issues), added)["held"]), ["example-owner"])
        # Not under-counted: K1's three and four more keys' threes reach the backstop.
        many = [failed(70 + n, 2, requester=f"example-owner#{str(n // 3) * 16}") for n in range(12)]
        self.assertTrue(gathered(Shop(issues=issues), many)["stopped"])

    def test_every_change_nobody_owns_counts_towards_the_backstop_in_full(self):
        issues = [issue(20 + n, "x", ["bug"], user=ALICE) for n in range(10)] + [issue(9, "B next", ["bug"], user=BOB)]
        moved = [failed(60 + n, 20 + n, requester="carol") for n in range(10)]     # marks edited to another opener
        found = gathered(Shop(issues=issues), moved)
        self.assertEqual((found["held"], found["stopped"], found["next"]), ({}, True, None))     # nobody's own, but all ten count

    def test_the_models_words_cannot_hide_or_forge_the_recorded_requester(self):
        sly = "Done. " + hoppers.REQUESTER_MARK.format(who="bob") + "\n" + hoppers.REQUESTER_MARK.format(who="bob")
        body = builder.describe({"item": 3, "summary": [sly], "untested": sly}, "alice")
        self.assertEqual(hoppers.requester_marked({"body": body}), "alice")          # read from its fixed place: the last line
        from test_builder import CFG, Site, BUG
        gh = Site(issues=[BUG])
        builder.to_the_bin(gh, 3, "factory-bin", "declined", sly, CFG, "alice")
        said = gh.wrote[1][2]["body"]
        self.assertEqual(hoppers.requester_in_binning(said), "alice")               # the line after the builder's mark
        self.assertNotIn("\n" + hoppers.REQUESTER_MARK.format(who="bob"), said)    # the model's words never form a line of their own
        self.assertIsNone(hoppers.requester_in_binning("**The builder could not build this**\n" + hoppers.REQUESTER_MARK.format(who="bob")))

    def test_a_managed_users_login_is_a_requester(self):
        self.assertEqual(hoppers.requester(issue(1, user={"login": "Jane_Doe-ab12", "type": "User"})), "jane_doe-ab12")
        self.assertEqual(hoppers.requester(issue(1, user={"login": "bad login", "type": "User"})), hoppers.NOT_KNOWN)

    def test_a_typed_key_line_is_charged_to_whoever_typed_it(self):
        door = lambda who, k: issue(1, "x", ["bug"], user=who, body="\n".join([hoppers.DOOR, "<!-- factory-request a -->", hoppers.KEY_LINE.format(key=k), "> `x`"]))  # noqa: E731
        server = {"login": "example-owner", "type": "User"}
        self.assertEqual(hoppers.requester(door(server, "a" * 16)), "example-owner#" + "a" * 16)
        self.assertEqual(hoppers.requester(door(MALLORY, "a" * 16)), "mallory#" + "a" * 16)     # not the real key's requester
        self.assertNotEqual(hoppers.requester(door(MALLORY, "a" * 16)), hoppers.requester(door(server, "a" * 16)))


class WhoARequesterIs(unittest.TestCase):
    def door(self, *head, user=None, rest="> `words`"):
        return {"user": user or {"login": "example-owner", "type": "User"}, "body": "\n".join([hoppers.DOOR, *head, rest])}

    def test_from_what_nobody_can_fake(self):
        k = "c" * 16
        token = "<!-- factory-request 0123 -->"
        self.assertEqual(hoppers.requester(issue(1, user=ALICE)), "alice")                          # opened on GitHub
        self.assertEqual(hoppers.requester(issue(1)), "github-actions")                               # the factory's own
        self.assertEqual(hoppers.requester(self.door(token, hoppers.KEY_LINE.format(key=k))), f"example-owner#{k}")
        self.assertEqual(hoppers.requester(self.door(token)), "example-owner#door")                   # filed before keys were told apart
        for head in ((token, hoppers.KEY_LINE.format(key=k), hoppers.KEY_LINE.format(key=k)),          # twice
                     (token, hoppers.KEY_LINE.format(key="C" * 16)), (token, hoppers.KEY_LINE.format(key=k[:15])),
                     (token, "not a comment", hoppers.KEY_LINE.format(key=k))):                         # not in the head block
            with self.subTest(head=head):
                self.assertEqual(hoppers.requester(self.door(*head)), "example-owner#door")
        self.assertEqual(hoppers.requester(self.door(token, rest="> `" + hoppers.KEY_LINE.format(key=k) + "`")), "example-owner#door")  # in the brief
        self.assertEqual(hoppers.requester({"body": "Plain words.", "user": BOB, "labels": []}), "bob")
        self.assertEqual(hoppers.requester(None), hoppers.NOT_KNOWN)
        self.assertEqual(hoppers.requester({"message": "Not Found"}), hoppers.NOT_KNOWN)
        self.assertEqual(hoppers.head_block("<!-- a -->\r\n<!-- b -->\r\nwords\n<!-- c -->"), ["<!-- a -->", "<!-- b -->"])

    def test_a_built_pull_request_says_whose_request_it_was_built_for(self):
        body = builder.describe({"item": 3, "summary": [], "untested": ""}, "alice")
        self.assertIn(hoppers.REQUESTER_MARK.format(who="alice"), body)
        self.assertEqual(hoppers.last_served(type("G", (), {"get": lambda self, path: [built(40, 3, "alice", "2026-01-18T12:00:00Z")]})(), "example/shop"),
                         {"alice": "2026-01-18T12:00:00Z"})
        self.assertEqual(hoppers.last_served(type("G", (), {"get": lambda self, path: [{**built(40, 3, "alice", "2026-01-18T12:00:00Z"),
                                                                                         "head": {"ref": "feature", "repo": {"full_name": "example/shop"}}}]})(),
                                             "example/shop"), {})                                     # not a built change: not counted
        loose = {**built(40, 3, "alice", "2026-01-18T12:00:00Z"), "body": "Fixes #3 and see " + hoppers.REQUESTER_MARK.format(who="alice") + " here"}
        self.assertEqual(hoppers.last_served(type("G", (), {"get": lambda self, path: [loose]})(), "example/shop"), {})   # not a whole line

    def test_a_start_by_hand_for_a_held_requesters_item_is_refused_with_their_reason(self):
        from unittest import mock
        from test_builder import CFG, NOW as BNOW, Site
        held = {"at_once": 1, "in_progress": [], "waiting": [], "stuck": [4, 5, 6], "stuck_most": 3, "stuck_most_project": 10, "stopped": False,
                "waiting_most": 5, "held": {"alice": {"why": "stuck", "changes": [4, 5, 6]}}, "next": None, "used": True}
        real = builder.hoppers.gather

        def gather(*a, **k):
            found = real(*a, **k)
            for h in found["hoppers"]:
                for i in h["waiting"]:
                    i["requester"] = "alice"
            return {**found, "builder": held}
        from test_builder import BUG
        with mock.patch.object(builder.hoppers, "gather", gather):
            picked = builder.pick(Site(issues=[BUG]), CFG, BNOW, only=3)
        self.assertIn("in the bin (#4, #5, #6", picked["why"])
        self.assertTrue(picked["limit"])


class TheBackstop(unittest.TestCase):
    def test_across_the_project_it_stops_everybody_and_revisions_go_on(self):
        people = [ALICE, BOB, {"login": "carol", "type": "User"}, {"login": "dan", "type": "User"}]
        issues, changes = [], []
        for n in range(10):
            issues.append(issue(20 + n, "x", ["bug"], user=people[n % 4]))
            changes.append(failed(60 + n, 20 + n))
        issues.append(issue(9, "next", ["bug"], user={"login": "erin", "type": "User"}))
        found = gathered(Shop(issues=issues), changes, review="machine")
        self.assertEqual((found["stopped"], found["next"]), (True, None))
        self.assertIn("across the project", builder.limits_said(found)["stopped"])
        self.assertEqual(gathered(Shop(issues=issues), changes[:9])["stopped"], False)

    def test_the_setting_is_read_strictly(self):
        for bad in ("0", "101", "ten", "true"):
            with self.subTest(bad=bad), self.assertRaises(hoppers.HopperError):
                hoppers.settings(config.parse(RULED + f"  stuck_most_project: {bad}\n"))
        self.assertEqual(hoppers.settings(config.parse(RULED + "  stuck_most_project: 4\n"))["builder"]["stuck_most_project"], 4)

    def test_one_requester_alone_never_reaches_it(self):
        issues = [issue(20 + n, "x", ["bug"], user=ALICE) for n in range(12)] + [issue(9, "B next", ["bug"], user=BOB)]
        found = gathered(Shop(issues=issues), [change(60 + n, 20 + n, labels=["factory-bin"]) for n in range(12)])
        self.assertEqual((found["stopped"], list(found["held"]), found["next"]), (False, ["alice"], 9))     # alice counts 3, not 12


class FairTurns(unittest.TestCase):
    def test_the_requester_served_least_recently_goes_first(self):
        issues = [issue(n, f"A {n}", ["bug"], f"2026-01-0{n}T12:00:00Z", user=ALICE) for n in (1, 2, 3)] + [issue(9, "B", ["bug"], "2026-01-15T12:00:00Z", user=BOB)]
        served = [built(40, 30, "alice", "2026-01-18T12:00:00Z"), built(41, 31, "bob", "2026-01-16T12:00:00Z")]
        found = gathered(Shop(issues=issues, served=served), [])
        self.assertEqual(found["next"], 9)                                           # bob was served longer ago: his turn
        served = [built(40, 30, "alice", "2026-01-16T12:00:00Z"), built(41, 31, "bob", "2026-01-18T12:00:00Z")]
        self.assertEqual(gathered(Shop(issues=issues, served=served), [])["next"], 1)  # alice's turn: her oldest
        self.assertEqual(gathered(Shop(issues=issues, served=[built(40, 30, "alice", "2026-01-18T12:00:00Z")]), [])["next"], 9)   # bob never served

    def test_turns_alternate_at_at_once_1(self):
        issues = [issue(n, f"A {n}", ["bug"], f"2026-01-0{n}T12:00:00Z", user=ALICE) for n in (1, 2, 3)] + [issue(9, "B", ["bug"], "2026-01-09T12:00:00Z", user=BOB)]
        served = [built(40, 30, "alice", "2026-01-18T12:00:00Z")]                    # alice's last one just merged
        self.assertEqual(gathered(Shop(issues=issues, served=served), [])["next"], 9)
        served.insert(0, built(41, 9, "bob", "2026-01-19T12:00:00Z"))                 # then bob's is built
        self.assertEqual(gathered(Shop(issues=issues[:3], served=served), [])["next"], 1)

    def test_one_read_and_only_when_more_than_one_requester_waits(self):
        gh = Shop(issues=[issue(n, "A", ["bug"], user=ALICE) for n in (1, 2)])
        gathered(gh, [])
        self.assertFalse([p for p in gh.asked if str(p).startswith("pulls?state=all")])
        gh = Shop(issues=[issue(1, "A", ["bug"], user=ALICE), issue(2, "B", ["bug"], user=BOB)])
        gathered(gh, [])
        self.assertEqual(len([p for p in gh.asked if str(p).startswith("pulls?state=all")]), 1)


class TheBinnedByTheBuilder(unittest.TestCase):
    def test_only_what_the_builder_binned_counts_and_an_unreadable_comment_list_counts(self):
        person = {"user": {"login": "alice"}, "body": "**The builder could not build this** (I wrote this)"}
        binned = [issue(n, "x", ["bug", "factory-bin"], user=ALICE) for n in (4, 5, 6)]
        gh = Shop(issues=binned, comments={4: [person], 5: [], 6: [{"user": {"login": "github-actions[bot]"}, "body": "something else"}]})
        self.assertEqual(gathered(gh, [])["stuck"], [])
        gh = Shop(issues=binned, comments={4: OSError("down"), 5: [BUILDER_SAID], 6: [{"user": {"login": "github-actions[bot]"}, "body": "**The builder could not build this**, so it is in the bin."}]})
        found = gathered(gh, [])
        self.assertEqual((found["stuck"], list(found["held"])), ([4, 5, 6], ["alice"]))

    def test_padding_cannot_hide_the_builders_comment(self):
        binned = [issue(4, "x", ["bug", "factory-bin"], user=ALICE)]
        padded = [{"user": {"login": "mallory"}, "body": "padding"}] * hoppers.COMMENTS_READ
        self.assertEqual(gathered(Shop(issues=binned, comments={4: padded}), [])["stuck"], [4])
        self.assertEqual(gathered(Shop(issues=binned, comments={4: padded[:50]}), [])["stuck"], [])

    def test_the_settings_are_read_strictly(self):
        for key, bad in (("stuck_most", "0"), ("stuck_most", "11"), ("waiting_most", "21"), ("waiting_most", "five")):
            with self.subTest(key=key, bad=bad), self.assertRaises(hoppers.HopperError):
                hoppers.settings(config.parse(RULED + f"  {key}: {bad}\n"))


class AwaitingTheNextRun(unittest.TestCase):
    def test_a_sent_back_change_quiet_for_three_hours_waits_for_the_builders_next_run_and_is_said_so(self):
        issues = [issue(2, "A's", ["bug"], user=ALICE), issue(9, "B's", ["bug"], user=BOB)]
        found = gathered(Shop(issues=issues), [change(50, 2, stands="sent_back", last="2026-01-20T08:00:00Z")])
        self.assertEqual((found["in_progress"], found["next_run"], found["waiting"], found["next"]), ([], [50], [], 9))
        lines = status.hopper_lines({"hoppers": [{"id": "bugs", "label": "bug", "pick_up": "agent", "waiting": [], "done": 0, "dropped": 0}],
                                     "builder": {**found, "used": True}, "bin": None,
                                     "times": {"done": 0, "asked_to_done": None, "traced": 0, "asked_to_live": None}}, 7)
        said = "\n".join(lines)
        self.assertIn("1 built change was sent back more than 3 hours ago and waits for the builder's next run", said)
        self.assertNotIn("waits on a person", said)


class TheReport(unittest.TestCase):
    def test_it_names_whose_limit_in_plain_words(self):
        k = "b" * 16
        found = {"hoppers": [{"id": "bugs", "label": "bug", "pick_up": "agent", "done": 0, "dropped": 0,
                              "waiting": [{"number": 31, "title": "x", "since": None, "waited": "a day", "requester": f"example-owner#{k}", "start": True, "held": "stuck"}]}],
                 "builder": {"at_once": 1, "in_progress": [], "waiting": [61], "stuck": [4, 5, 50] + list(range(70, 77)), "stuck_most": 3, "stuck_most_project": 10,
                             "stopped": True, "waiting_most": 5, "next": None, "used": True,
                             "held": {"alice": {"why": "stuck", "changes": [4, 5, 50]}, f"example-owner#{k}": {"why": "waiting", "changes": list(range(60, 66))}}},
                 "bin": None, "times": {"done": 0, "asked_to_done": None, "traced": 0, "asked_to_live": None}}
        said = "\n".join(status.hopper_lines(found, 7))
        self.assertIn("Requests opened by alice: no new request of theirs is started while 3 of their requests' built changes are in the bin (#4, #5, #50", said)
        self.assertIn("Requests filed with one door key (the same key as #31)", said)
        self.assertNotIn(k, said)
        self.assertIn("across the project", said)
        self.assertIn("It waits: its requester's own limit holds it", said)
        self.assertIn("1 built change waits on a person", said)


if __name__ == "__main__":
    unittest.main()
