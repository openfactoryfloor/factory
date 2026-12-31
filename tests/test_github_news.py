"""A floor that GitHub's deliveries are marked for (factory/news.py): when it reads GitHub again, when it asks again who
may look, that nothing is decided from a mark, and that a floor given no such table is exactly as it was."""
import ast
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_busy as mb  # noqa: E402
import test_listed as tl  # noqa: E402
import test_on_lambda as lam  # noqa: E402
import test_read_what_changed as slice_one  # noqa: E402
import test_refresh_by_itself as refresh  # noqa: E402
from factory import app, feed, fields, github_events, kept, news, on_lambda, shared, store  # noqa: E402

REAL = news.News                 # (whatever a fixture patches later)
ROOT = pathlib.Path(__file__).resolve().parent.parent
SHOP, SHOP_ID = tl.SHOP, tl.REPOS[tl.SHOP][0]
NEWS = {"FACTORY_GITHUB_NEWS": "dynamodb://factory-floor"}      # (the made-up AWS has one table: the marks have names of their own in it)


class Told(tl.Floor):
    """A listed floor on Lambda, as test_listed's, told what GitHub's deliveries marked. Readings bear the time of
    the made-up clock, and each one is of what GitHub then holds (`self.world.read` counts them)."""

    host = lam.HOST

    def __init__(self, test, **settings):
        patch = mock.patch.object(news, "News", lambda *a, **k: REAL(*a, clock=lambda: self.wall[0], **k))
        patch.start()
        test.addCleanup(patch.stop)
        super().__init__(test, **{**NEWS, **settings})
        self.paid = 0
        real = app.status.gather

        def gather(*a, **k):
            stamp = datetime.datetime.fromtimestamp(self.wall[0], datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return {**real(*a, **k), "as_of": stamp}
        cost = lambda projects, name: {"last_reading": {"paid": self.paid}, "allowance": {"limit": 5000}}      # noqa: E731
        for patch in (mock.patch.object(app.status, "gather", gather), mock.patch.object(app.Projects, "cost", cost)):
            patch.start()
            test.addCleanup(patch.stop)

    def later(self, seconds):
        super().later(seconds)
        for room in self.copy.signins.rooms.values():                             # everybody's clock, for what is shared
            room.clock = lambda: self.wall[0]

    def came(self, moved=False, number=SHOP_ID):
        """A delivery is marked, by the very code the receiver marks with."""
        news.leave(store.named(NEWS["FACTORY_GITHUB_NEWS"], os.environ, space=self.host), number, self.wall[0], moved)

    def look(self, mine, copy=None):
        """What an open page does at each check: asks for the version; any reading left to be done is then done."""
        status, said = self.about(mine, SHOP, "version", copy)
        (copy or self.copy)(tl.named(SHOP))
        return status, said


class Opened(unittest.TestCase):
    def setUp(self):
        self.floor = Told(self)
        self.mine = self.floor.sign_in()[2]
        self.floor.later(1)
        self.floor.about(self.mine, SHOP, "state")
        self.floor.copy(tl.named(SHOP))
        self.floor.later(1)

    @property
    def readings(self):
        return len(self.floor.world.read)

    def word(self):
        return self.floor.look(self.mine)[1]["version"]


class WhenItIsReadAgain(Opened):
    def test_the_version_moves_within_seconds_of_a_delivery(self):
        was = self.word()
        self.floor.later(20)
        self.assertEqual((self.word(), self.readings), (was, 1))
        self.floor.came()
        self.floor.later(3)
        self.floor.look(self.mine)                                                # this check finds the mark, and has GitHub read behind it
        self.assertEqual(self.readings, 2)
        self.floor.later(3)
        self.assertNotEqual(self.word(), was)

    def test_with_nothing_marked_since_it_is_served_as_it_is_and_read_again_all_the_same_in_time(self):
        self.floor.came()
        self.floor.later(20)
        self.floor.look(self.mine)
        self.assertEqual(self.readings, 2)
        for _ in range(9):
            self.floor.later(30)
            self.floor.look(self.mine)
        self.assertEqual(self.readings, 2)
        self.floor.later(31)                                                      # a lost delivery is made up for: five minutes, as a floor that is not told
        self.floor.look(self.mine)
        self.assertEqual(self.readings, 3)

    def test_a_burst_of_deliveries_is_a_few_readings_and_nobody_looking_is_none(self):
        for _ in range(60):
            self.floor.later(1)
            self.floor.came()
        self.assertEqual(self.readings, 1)
        for _ in range(60):
            self.floor.later(1)
            self.floor.came()
            self.floor.look(self.mine)
        self.assertLessEqual(self.readings, 1 + 60 // shared.MARKED_SECONDS + 1)
        self.assertGreater(self.readings, 2)

    def test_deliveries_never_have_it_read_beyond_the_share_of_the_allowance_nor_later_than_untold(self):
        self.floor.paid = 60                                                      # 60 of 5,000 each: no more than one in 216 seconds
        self.floor.came()
        self.floor.later(20)
        self.floor.look(self.mine)
        self.assertEqual(self.readings, 2)
        for _ in range(10):
            self.floor.later(20)
            self.floor.came()
            self.floor.look(self.mine)
        self.assertEqual(self.readings, 2)
        self.floor.later(20)
        self.floor.look(self.mine)
        self.assertEqual(self.readings, 3)

    def test_a_reading_begun_as_the_delivery_came_counts_as_from_before_it(self):
        self.floor.later(400)
        self.floor.came()
        self.floor.later(1.5)
        self.floor.look(self.mine)                                                # read a second after it was marked: GitHub may not have shown it yet
        self.floor.later(shared.MARKED_SECONDS + 1)
        self.floor.look(self.mine)
        self.assertEqual(self.readings, 3)

    def test_another_projects_mark_and_a_mark_that_cannot_be_used_change_nothing(self):
        marks = self.floor.copy.signins.store
        for put in (lambda: self.floor.came(number=tl.REPOS[tl.TILL][0]), *(lambda at=at: marks.put(f"news/{SHOP_ID}", {"at": at}) for at in
                    (None, "now", True, [], -1, float("1e300"), self.floor.wall[0] + 9999))):
            put()
            self.floor.later(5)
            self.floor.look(self.mine)
        self.assertEqual(self.readings, 1)

    def test_marks_that_cannot_be_read_leave_it_as_a_floor_that_is_not_told(self):
        self.floor.came()
        with mock.patch.object(REAL, "_read", return_value=None):
            self.floor.later(20)
            self.floor.look(self.mine)
            self.assertEqual(self.readings, 1)
            self.floor.later(300)
            self.assertEqual(self.floor.look(self.mine)[0], 200)
            self.assertEqual(self.readings, 2)

        class Down:
            def get(self, key):
                raise store.Unreachable("no")
        self.assertEqual(REAL(Down()).of(1), (None, None))

    def test_the_page_may_ask_often_only_where_the_floor_was_told_so(self):
        self.assertNotIn("often", self.floor.look(self.mine)[1])
        often = Told(self, FACTORY_CHECK_OFTEN="1")
        mine = often.sign_in()[2]
        self.assertIs(often.look(mine)[1]["often"], True)


class ByItsOwnRoute(Told):
    """The same floor at an address of its own, whose API gives "has this project changed?" a route of its own."""

    host = lam.NAME

    def __init__(self, test):
        def event(method, target, headers=(), body=None, source="203.0.113.9", cookies=()):
            return lam.through_gateway(method, target, headers, body, source, cookies, route=on_lambda.VERSION_ROUTE if target.endswith("/version") else "$default")
        patch = mock.patch.object(lam, "event", event)
        patch.start()
        test.addCleanup(patch.stop)
        super().__init__(test, FACTORY_HOSTED=lam.OWN_ADDRESS, FACTORY_CHECK_OFTEN="1")

    def github(self):
        """How many questions GitHub has been asked, of every kind."""
        return len(self.gh.asked) + len(self.gh.user) + len(self.world.gh.asked) + len(self.world.read)


class TheVersionByItsOwnRoute(unittest.TestCase):
    def setUp(self):
        self.floor = ByItsOwnRoute(self)
        self.mine = self.floor.sign_in()[2]
        self.floor.later(1)
        self.floor.about(self.mine, SHOP, "state")
        self.floor.copy(tl.named(SHOP))
        self.floor.later(1)
        self.floor.look(self.mine)

    def test_asked_every_few_seconds_it_asks_github_nothing_while_nothing_has_changed(self):
        self.floor.came()                                                         # told once, and read since
        self.floor.later(20)
        self.floor.look(self.mine)
        self.floor.later(3)
        _, was = self.floor.look(self.mine)
        asked, stored = self.floor.github(), len(self.floor.world.table.asked)
        for _ in range(80):                                                       # four minutes of an open page
            self.floor.later(3)
            self.assertEqual(self.floor.about(self.mine, SHOP, "version"), (200, was))
        self.assertEqual(self.floor.github(), asked)
        self.assertLessEqual(len(self.floor.world.table.asked) - stored, 80 * 8)

    def test_a_change_shows_at_the_second_ask_after_a_delivery(self):
        was = self.floor.look(self.mine)[1]["version"]
        self.floor.later(20)
        self.floor.came()
        self.floor.later(3)
        self.floor.look(self.mine)
        self.floor.later(3)
        self.assertNotEqual(self.floor.look(self.mine)[1]["version"], was)

    def test_while_a_reading_is_made_the_answer_moves_within_half_a_second_of_its_end(self):
        was = self.floor.look(self.mine)[1]["version"]
        self.floor.later(20)
        self.floor.came()
        self.floor.later(1)
        said = self.floor.about(self.mine, SHOP, "version")[1]
        self.assertEqual((said["version"], said["reading"]), (was, True))
        self.floor.copy(tl.named(SHOP))
        self.floor.later(0.4)                                                     # (not from memory: another is being made)
        self.assertNotEqual(self.floor.about(self.mine, SHOP, "version")[1]["version"], was)

    def test_it_says_nothing_to_somebody_not_signed_in_nor_of_a_project_they_cannot_reach(self):
        for cookie in (None, "__Host-factory_session=" + "x" * 43):
            answers = [self.floor.about(cookie, name, "version") for name in (SHOP, tl.UNSEEN, tl.NOTHING)]
            self.assertEqual([a[0] for a in answers], [401] * 3)
            self.assertEqual(answers[1:], answers[:1] * 2)                          # the same, of a project here and of none
        self.floor.gh.rights[tl.UNSEEN] = "gone"
        asked = self.floor.github()
        self.assertEqual(self.floor.about(self.mine, tl.UNSEEN, "version"), self.floor.about(self.mine, tl.NOTHING, "version"))
        self.assertEqual(self.floor.about(self.mine, tl.UNSEEN, "version"), tuple(tl.NOT_HERE))
        self.assertLessEqual(self.floor.github() - asked, 3)
        self.floor.gh.rights[SHOP] = "gone"                                       # and once access is taken away
        self.floor.came(moved=True)
        self.floor.later(3)
        self.assertEqual(self.floor.about(self.mine, SHOP, "version"), tuple(tl.NOT_HERE))


class WhoMayLook(Opened):
    def test_access_taken_away_shuts_the_door_at_the_next_request_and_looks_like_no_such_project(self):
        self.floor.gh.rights[SHOP] = "gone"
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)      # GitHub's yes of a moment ago still stands
        self.floor.came()                                                         # something happened, and nothing about who may see it
        self.floor.later(2)
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)
        self.floor.came(moved=True)
        self.floor.later(2)
        nothing = self.floor.about(self.mine, tl.NOTHING, "state")
        for what in ("state", "history", "version", "describe", "access", "cost"):
            self.assertEqual(self.floor.about(self.mine, SHOP, what), nothing, what)
        self.assertEqual(nothing, tuple(tl.NOT_HERE))

    def test_the_while_a_yes_is_good_for_when_github_is_down_ends_too(self):
        self.floor.gh.rights[SHOP] = "down"
        self.floor.later(app.KEPT_SECONDS + 1)
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)      # GitHub cannot answer: yesterday's yes, for a while
        self.floor.came(moved=True)
        self.floor.later(2)
        self.floor.about(self.mine, SHOP, "state")
        self.assertNotEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)

    def test_it_ends_too_when_read_again_had_let_go_of_githubs_answer(self):
        """The reviewer's sequence (0.146.1): "Read again" while GitHub is down drops the kept answer; then a delivery."""
        self.floor.gh.rights[SHOP] = "down"
        self.floor.later(5)
        self.assertEqual(self.floor.about(self.mine, SHOP, "state?fresh=1")[0], 200)
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)      # the while a yes is good for
        self.assertIsNone(self.floor.floors(self.mine).floors[SHOP].kept.get((SHOP, "access")))
        self.floor.later(60)
        self.floor.came()                                                         # nothing to do with access: the while goes on
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)
        self.floor.came(moved=True)
        self.floor.later(2)
        for what in ("state", "history", "version"):
            self.assertNotEqual(self.floor.about(self.mine, SHOP, what)[0], 200, what)
        self.floor.gh.rights[SHOP] = tl.WRITE                                      # GitHub answers again, and says yes
        self.floor.later(120)
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)

    def test_it_is_githubs_yes_the_mark_is_held_against_and_not_when_that_yes_was_last_used(self):
        real, unread = REAL.of, mock.patch.object(REAL, "of", lambda self, repository: (None, None))
        self.floor.later(60)
        self.floor.came(moved=True)
        self.floor.later(60)
        with unread:                                                              # the marks could not be read just then: the kept yes is used again
            self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)
            self.floor.gh.rights[SHOP] = "down"
            self.assertEqual(self.floor.about(self.mine, SHOP, "state?fresh=1")[0], 200)
        self.assertIs(REAL.of, real)
        self.assertNotEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)

    def test_a_mark_never_says_no_by_itself_and_never_says_yes(self):
        self.floor.came(moved=True)                                               # wrong: nothing about access has changed
        self.floor.later(2)
        self.assertEqual(self.floor.about(self.mine, SHOP, "state")[0], 200)      # GitHub was asked, and still says yes
        other = self.floor.sign_in()[2]
        self.floor.gh.rights[SHOP] = "gone"
        self.floor.later(app.KEPT_SECONDS + 61)
        self.floor.came()                                                         # "nothing to do with access": GitHub's no still counts when it is due
        self.assertEqual(self.floor.about(other, SHOP, "state"), tuple(tl.NOT_HERE))


class NothingIsDecidedFromAMark(slice_one.DecidedOnGitHubNotOnWhatIsKept):
    """[F1] Every one of the guards of 0.145.0 again, on a shared floor whose marks are WRONG ON PURPOSE: they say
    nothing has come since long before the reading, which is itself wrong. GitHub's answer at the press decides."""

    def floor(self):
        with mock.patch.object(app, "Projects", self.told):
            return super().floor()

    @staticmethod
    def told(tokens, hub, histories, deciding, opener, clock, whoami):
        lying = store.Memory()
        lying.put("news/1", {"at": 1.0})
        room = shared.Room(mb.SHOP, ("admin", "write"), store.Memory(clock), Place(), "h", "c", clock=clock, own_clock=clock)
        room.news = news.News(lying)
        floor = shared.Projects(tokens, hub=hub, deciding=deciding, opener=opener, clock=clock, whoami=whoami, room=room)
        floor.repository = (1, False)
        assert room.news.of(1) == (1.0, None)
        return floor


class Place:
    """A kept place that keeps nothing."""

    def __getattr__(self, name):
        raise app.keep.KeepError("nothing is kept here")


class OnlyWhereItSays(unittest.TestCase):
    """Widened on the owner's word, 31 December 2026: the part that hears from GitHub may keep titles, labels, states and
    usernames of a delivery in the feed's own table (feed.py), never a description, a comment, code or an e-mail address,
    and nothing decides from it. On his word of the same day, branch names and a fork's repository name as well. The marks themselves still hold numbers only."""

    def test_the_marks_are_read_in_two_places_and_by_nothing_that_decides(self):
        """Every use of a mark in the package, by the innermost function it is in. A new one fails here: a mark says
        "ask GitHub again" and nothing else, so a new use is a reviewed change to this list and never a decision. And every
        use of the feed, the same way: it is read by the stored copy alone, and by the page's reading through that."""
        loads, reads, feeds, fed = set(), set(), set(), set()

        def walk(node, path, where):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, ast.ImportFrom) and child.level == 1:
                    loads.update({path.name} if "news" in {a.name for a in child.names} | {child.module} else ())
                    feeds.update({(path.name, where)} if "feed" in {a.name for a in child.names} | {child.module} else ())
                if isinstance(child, ast.Attribute) and child.attr in ("feed", "fed", "against", "feeding", "compare", "shown", "asks", "young", "dropped", "draw"):
                    fed.add((path.name, where, child.attr))
                if isinstance(child, ast.Attribute) and child.attr in ("news", "_marks", "_ask_again"):
                    reads.add((path.name, where, child.attr))
                walk(child, path, child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else where)
        for path in sorted((ROOT / "factory").glob("*.py")):
            walk(ast.parse(path.read_text(encoding="utf-8")), path, "")
        self.assertEqual(loads, {"app.py", "github_events.py"})
        self.assertEqual({one for one in reads if one[0] != "github_events.py"}, {
            ("shared.py", "__init__", "news"), ("shared.py", "room_for", "news"),      # handed on
            ("shared.py", "_marks", "news"),                                            # read, for these two:
            ("shared.py", "_kept_for", "_marks"), ("shared.py", "_ask_again", "_marks"),
            ("shared.py", "_still_let_in", "_ask_again"),
            ("shared.py", "page_reading", "news"),                                      # which numbers to ask GitHub about again: the page's reading, and nothing else
            ("shared.py", "version", "news"), ("shared.py", "share", "news")})         # whether there are any, not what they say
        for name in ("decide.py", "intake.py"):
            self.assertNotIn("news", (ROOT / "factory" / name).read_text(encoding="utf-8").replace("newest", ""))
            self.assertIsNone(re.search(r"\bfeed\b", (ROOT / "factory" / name).read_text(encoding="utf-8")), name)
        self.assertEqual(feeds, {("app.py", "build"), ("github_events.py", "feeding_from"),            # each only where it was given a table for it
                                 ("copied.py", "remove")})                                             # to delete it
        self.assertEqual({one for one in fed if one[0] != "feed.py"}, {
            ("app.py", "build", "feed"), ("served.py", "main", "feed"),                                 # the setting
            ("github_events.py", "__init__", "feeding"), ("github_events.py", "_take", "feeding"),      # the receiver writes
            ("copied.py", "__init__", "feed"), ("copied.py", "write", "feed"),      # (`write`: only whether there is one, for how long the copy is kept)
            ("copied.py", "fed", "feed"), ("copied.py", "against", "feed"), ("copied.py", "against", "against"),
            ("shared.py", "page_reading", "fed"), ("shared.py", "page_reading", "against"),             # the page's reading: what there is, and the line for the log
            # (0.160.2, `on`) What the page is drawn with before GitHub is asked, and what GitHub is then asked: the page's reading, and nothing else.
            ("shared.py", "page_reading", "draw"), ("shared.py", "page_reading", "shown"), ("shared.py", "page_reading", "asks"), ("shared.py", "page_reading", "dropped"), ("shared.py", "page_reading", "young"),
            ("copied.py", "ask_again", "asks"), ("copied.py", "_request", "asks"), ("builder.py", "with_failed_output", "shown"),      # (others of the same names: Touched.asks, and what a check printed)
            ("shared.py", "__init__", "compare"), ("shared.py", "page_reading", "compare"), ("shared.py", "_run_job", "compare")})      # which is written once the reading is done

    def test_what_is_kept_of_a_delivery_is_these_fields_and_no_others(self):
        """Every kind of delivery the receiver takes, with words in every place GitHub puts them: what is then in its two
        tables, by the names of the fields. A new field fails here."""
        user = {"login": "alice", "type": "User", "id": 7, "email": "alice@mail.example", "name": "Alice Private"}
        thing = {"number": 5, "state": "open", "title": "A title", "html_url": "https://github.com/example/shop/pull/5", "created_at": "2026-03-10T08:00:00Z", "updated_at": "2026-03-10T08:00:01Z", "closed_at": None,
                 "labels": [{"name": "a-label", "description": "Private words"}], "user": user, "body": "Private words, mail bob@mail.example", "assignee": user, "milestone": {"title": "Private words"}}
        change = {**thing, "merged_at": None, "draft": False, "merge_commit_sha": "d" * 40, "auto_merge": None, "merged_by": None, "mergeable": True, "additions": 3,
                  "base": {"ref": "main", "sha": "b" * 40}, "head": {"ref": "a-branch", "sha": "c" * 40, "repo": {"full_name": "example/shop", "description": "Private words"}}}
        issue = {**thing, "html_url": "https://github.com/example/shop/issues/5", "state_reason": None}
        said = {"id": 900, "body": "Private words", "user": user, "html_url": "https://github.com/example/shop/issues/5#issuecomment-900"}
        words = {"id": "e" * 40, "message": "A change (#5)\n\nPrivate words", "author": {"name": "Alice Private", "email": "alice@mail.example"}, "added": ["private.py"]}
        sent = [("pull_request", {"action": "edited", "pull_request": change}), ("issues", {"action": "edited", "issue": issue}), ("issue_comment", {"action": "edited", "issue": issue, "comment": said}),
                ("pull_request_review", {"action": "submitted", "pull_request": change, "review": {**said, "state": "approved"}}), ("status", {"sha": "c" * 40, "context": "a-check", "description": "Private words", "state": "success"}),
                ("push", {"ref": "refs/heads/main", "before": "a" * 40, "after": "e" * 40, "commits": [words], "head_commit": words, "pusher": {"name": "alice", "email": "alice@mail.example"}}),
                ("check_suite", {"action": "completed", "check_suite": {"head_sha": "c" * 40, "head_branch": "a-branch", "head_commit": words, "conclusion": "success"}}),
                ("workflow_run", {"action": "completed", "workflow_run": {"id": 77, "head_sha": "c" * 40, "head_commit": words, "display_title": "Private words", "name": "Tests"}})]
        now = datetime.datetime(2026, 3, 10, 8, 1, tzinfo=datetime.timezone.utc).timestamp()
        table = store.Memory(lambda: now)
        table.put("watched/1", {"at": now}, until=now + 86_400)
        log = []
        taking = feed.Taking(table, (7001,), (9001,), log.append)
        for name, more in sent:
            event = {"sender": user, "installation": {"id": 7001, "account": user}, "repository": {"id": 1, "full_name": "example/shop", "private": True, "default_branch": "main", "pushed_at": int(now), "description": "Private words",
                                                                                                  "owner": {"login": "example", "id": 9001}}, **more}
            self.assertTrue(taking.wants(event))
            taking.take(name, event, 1, now)
        held = {name: table.get(name).value for name in table.held}

        def names(value, at=""):
            if isinstance(value, dict):
                return {one for k, v in value.items() for one in names(v, f"{at}.{k}" if at else k)}
            return {one for v in value for one in names(v, at + "[]")} if isinstance(value, list) and any(isinstance(v, (dict, list)) for v in value) else {at}
        self.assertEqual(set(held), {"fed/1", "watched/1", "counted/7001"})
        self.assertEqual(held["counted/7001"], {"taken": [[int(now // 60), feed.BLOCK]]})      # numbers and nothing else: how much of the installation's hour is taken
        rows = {row["kind"]: names({k: v for k, v in row.items() if k not in ("kind", "i")}) for row in held["fed/1"]["rows"]}
        dated = {"value." + name for name in ("number", "state", "title", "html_url", "created_at", "updated_at", "closed_at", "labels[].name", "user.login", "user.type", "user.id", "body")}
        self.assertEqual(rows, {
            "change": dated | {"marks", *("value." + name for name in ("merged_at", "draft", "merge_commit_sha", "auto_merge", "merged_by", "base.ref", "head.ref", "head.sha", "head.repo.full_name"))},
            "request": dated | {"value.state_reason"}, "tip": {"branch", "before", "after", "at"}, "merged": {"commits[]"}, "gone": {"what", "n", "on"}})
        self.assertEqual(set(held["fed/1"]), {"of", "rows", "needs", "told", "minute", "hour", "missed"})
        self.assertEqual({row["value"]["body"] for row in held["fed/1"]["rows"] if "value" in row}, {fields.OTHER})      # there was one, and no more
        kept = json.dumps(held) + "".join(log)
        for words in ("Private", "@", "private.py", "a-check", "success", "approved"):
            self.assertNotIn(words, kept)

    def test_a_server_given_no_such_table_loads_neither_module(self):
        done = subprocess.run([sys.executable, "-c", "import sys; from factory import app, on_lambda, shared; print([m for m in sys.modules if m in ('factory.news', 'factory.github_events')])"],
                              cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "[]"), done.stderr)

    def test_the_floors_own_server_has_no_such_address(self):
        floor = Told(self)
        mine = floor.sign_in()[2]
        for method, headers in (("POST", ()), ("POST", lam.OWN), ("GET", ())):
            status, said, cookies, _ = lam.read(floor.copy(lam.event(method, github_events.PATH, headers, b"{}" if method == "POST" else None, cookies=(mine,))))
            self.assertIn(status, (403, 404), (method, said))
            self.assertEqual(cookies, [])


class Settings(unittest.TestCase):
    refused = tl.Settings.refused

    def test_what_cannot_be_is_refused_at_start(self):
        store_floor = {"FACTORY_PROJECTS": "store", "GITHUB_REPOSITORY": None}
        self.refused("goes with --projects store", **NEWS)
        self.refused("takes dynamodb://TABLE", **store_floor, FACTORY_GITHUB_NEWS="factory-inbox")
        self.refused("goes with --github-news", **store_floor, FACTORY_CHECK_OFTEN="1")


@unittest.skipUnless(refresh.NODE, "no node here")
class ThePage(unittest.TestCase):
    def test_it_asks_every_few_seconds_somebody_at_it_or_not_only_where_the_server_says_it_may(self):
        script = """
          const said = %s;
          answerVersion = () => ({version: "v" + iso(shownAt) + "/", reading: false, failed: false, ...said});
          const shownAt = now; show(floor(1, now));
          await advance(40 * 1000); checks = [];
          autoSeen = Date.now(); await advance(60 * 1000); const used = checks.length;
          autoSeen = Date.now() - 10 * 60 * 1000; await advance(40 * 1000); checks = []; await advance(10 * 60 * 1000);
          console.log(JSON.stringify([used, checks.length]));"""
        used, quiet = refresh.run_node(script % '{often: true}')
        self.assertTrue(48 <= used <= 60, used)                                    # (0.155.0) somebody at it: every second and a little
        self.assertTrue(140 <= quiet <= 201, quiet)                                # a floor on a wall, nobody touching it, keeps up as well
        used, quiet = refresh.run_node(script % '{}')
        self.assertTrue(1 <= used <= 3, used)
        self.assertTrue(3 <= quiet <= 6, quiet)

    def test_a_change_is_on_the_page_about_a_second_after_its_reading_could_be_made(self):
        """From the mark of a delivery to the floor drawn again, by the page's own code: every answer of the server takes
        0.1 of a second, a reading starts 0.2 after it is asked for and takes 0.6 (docs/SERVERLESS.md, "The stored copy")."""
        got = refresh.run_node("""
          const took = [], real = api, slow = ms => new Promise(r => setTimeout(r, ms));
          let marked = Infinity, ready = Infinity, n = 1, word = "v1";
          api = async path => {
            await slow(50);
            if (now >= ready) { ready = marked = Infinity; word = "v" + (++n); }
            if (now >= marked && ready === Infinity) ready = now + 800;
            const said = path.endsWith("/version") ? (checks.push(path), {version: word, reading: ready < Infinity, failed: false, often: true})
              : path.endsWith("/history") ? {steps: []} : {...floor(n, now), version: word, reading: ready < Infinity};
            await slow(50);
            return said;
          };
          show({...floor(1, now), version: "v1"});
          await advance(40 * 1000);
          for (let i = 0; i < 40; i++) {
            autoSeen = Date.now(); await advance(7000 + i * 31);
            const was = drawn; marked = now; const from = now;
            while (drawn === was && now - from < 20000) await advance(10);
            took.push(now - from);
          }
          checks = []; const from = now; autoSeen = now; await advance(60 * 1000);
          console.log(JSON.stringify({most: Math.max(...took), mean: took.reduce((a, b) => a + b) / took.length, checks: checks.length}));""")
        self.assertLessEqual(got["most"], 2900, got)
        self.assertLessEqual(got["mean"], 2300, got)
        if os.environ.get("FACTORY_SAY_FIGURES"):
            print("from the mark to the page:", got)

    def test_the_page_lets_go_of_a_newer_reading_when_somebody_opens_the_history_meanwhile(self):
        got = refresh.run_node("""
          let word = "v1";
          answerVersion = () => ({version: word, reading: word === "v1", failed: false, often: true});
          show({...floor(1, now), version: "v1"}); autoOften = true; stamp();
          while (!checks.length) await advance(50);
          at = 2; word = "v2"; answer = path => floor(2, now);
          await advance(5000);
          console.log(JSON.stringify({drawn, asked, checks: checks.length}));""")
        self.assertEqual(got, {"drawn": 0, "asked": [], "checks": 1})

    def test_a_long_reading_is_left_to_the_pages_own_wait(self):
        got = refresh.run_node("""
          answerVersion = () => ({version: "v1", reading: true, failed: false, often: true});
          answer = path => ({...state, reading: true, progress: {stage: "changes"}});
          show({...floor(1, now), version: "v1"}); autoOften = true; stamp();
          await advance(60 * 1000);
          console.log(JSON.stringify({checks: checks.length, asked, looked: looked.length}));""")
        self.assertEqual(got, {"checks": 7, "asked": ["projects/example/shop/state"], "looked": 1})

    def test_one_failure_while_asking_often_is_tried_again_in_half_a_minute_and_more_back_off(self):
        got = refresh.run_node("""
          const said_ = [];
          answerVersion = () => ({version: "v" + iso(shownAt) + "/", reading: false, failed: false, often: true});
          const shownAt = now; show(floor(1, now));
          await advance(40 * 1000);
          const well = answerVersion, down = () => { throw Object.assign(new Error("Too many requests"), {}); };
          const next = async () => { const n = checks.length, from = now; while (checks.length === n) { autoSeen = Date.now(); await advance(1000); } return Math.round((now - from) / 1000); };
          answerVersion = down; await next();
          const words = said[said.length - 1], beside = els["auto-said"].textContent, after = [];
          for (let i = 0; i < 4; i++) after.push(await next());
          answerVersion = well; await next(); await next();
          answerVersion = down; await next(); const once = await (answerVersion = well, next()), pace = await next();
          console.log(JSON.stringify({words, beside, after, once, pace}));""")
        self.assertTrue(got["words"].endswith("Trying again in half a minute."), got)
        self.assertEqual(got["beside"], "could not check just now: trying again in half a minute")
        for took, wanted in zip(got["after"], (30, 600, 1200, 1800)):
            self.assertAlmostEqual(took, wanted, delta=3)
        self.assertAlmostEqual(got["once"], 30, delta=3)
        self.assertLessEqual(got["pace"], 5)                                       # and straight back to every few seconds


if __name__ == "__main__":
    unittest.main()
