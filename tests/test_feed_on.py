"""The page drawn from the stored copy and what GitHub's deliveries say, before GitHub is asked (`--feed on`): feed.shown,
copied.draw, shared.Projects._show_first. The project and GitHub are made up."""
import calendar
import copy as copying
import datetime
import json
import pathlib
import random
import re
import sys
import time
import types
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import made_up_busy as mb  # noqa: E402
import test_copied as tc  # noqa: E402
import test_feed as tf  # noqa: E402
import test_github_news as told  # noqa: E402
import test_listed as tl  # noqa: E402
import test_seconds as seconds  # noqa: E402
from factory import agents, app, copied, feed, keep, kept, shared  # noqa: E402
from test_feed import ALICE, KNOWN, OF, SECRET, change, delivery, of, request  # noqa: E402


class Kept:
    """A kept place in memory."""

    def __init__(self):
        self.held, self.n = {}, 0

    def fetch(self, name, tag=None):
        text, now = self.held.get(name, (None, None))
        return (keep.SAME, tag) if tag is not None and tag == now else (text, now)

    def store(self, name, text, tag=None):
        if self.held.get(name, (None, None))[1] != tag:
            raise keep.Clash(name)
        self.n += 1
        self.held[name] = (text, str(self.n))
        return str(self.n)


class On(tf.Floor):
    """A floor whose page is drawn from the feed first."""

    def __init__(self, on=True, deciding=False):
        super().__init__(**({"deciding": True} if deciding else {}))
        self.room.copies.feed.on = on
        self.room.history.place = Kept()
        self.told(changes=[1])                           # (so that the marks go back to before the copy)
        self.at[0] += 100
        self.reading()
        self.reading(40)
        self.at[0] += 40
        self.said.clear()

    def looked(self, later=1):
        """A reading: (what everybody had to look at when GitHub was first asked, what it ended with, the paths asked)."""
        held, hub = [], self.projects.reading_hub
        ask = hub.opener

        def opener(req, timeout=None):
            held.append(self.room.history.reading)
            return ask(req, timeout)
        with mock.patch.object(hub, "opener", opener):
            report, *_, asked = self.reading(later)
        return held[0] if held else None, report, asked


def titles(report):
    return {one["number"]: one["title"] for part in ("open", "accepted", "closed") for one in report[part]}


def bare(report):
    return tc.drawn({k: v for k, v in report.items() if k not in ("reading", "again")})


def stands(report, number):
    return next(one["stands"] for one in report["open"] if one["number"] == number)


class ShownFirst(unittest.TestCase):
    def test_the_page_is_there_before_github_is_asked_and_is_what_github_then_says(self):
        floor = On()
        when = floor.when()
        floor.busy.prs[104].update(title="Another title", updated_at=when)
        floor.busy.prs[106].update(state="closed", closed_at=when, updated_at=when)
        floor.busy.issues[12].update(title="Another request", updated_at=when)
        for sent in (change(floor.busy, 104), change(floor.busy, 106, "closed"), request(floor.busy, 12)):
            self.assertTrue(floor.comes(*sent))
        first, report, asked = floor.looked()
        self.assertEqual(bare(first), bare(report))
        self.assertEqual((titles(first)[104], [one["number"] for one in first["closed"]], first["reading"]), ("Another title", [106], True))
        self.assertIn("Another request", json.dumps(first))
        self.assertGreater(report["serial"], first["serial"])
        self.assertLessEqual(first["as_of"], report["as_of"])
        self.assertRegex(floor.said[0], r"^Shown first, project 1: drawn in \d+\.\d\d s, \d+\.\d s after the last row came\.$")
        self.assertRegex(floor.said[1], r"^Feed of 1, part: told 3 .* different 0; better 0")      # [L8] held against GitHub all the same
        self.assertLess(len(asked), 25, asked)

    def test_it_is_there_first_on_a_project_whose_lists_are_large(self):
        """A list GitHub answers with too many bytes to keep whole is in the copy all the same: without it nothing could be drawn."""
        with mock.patch.object(kept, "MAX_BODY", 3_000):
            floor = On()
            when = floor.when()
            floor.busy.prs[106].update(state="closed", closed_at=when, updated_at=when)
            floor.comes(*change(floor.busy, 106, "closed"))
            first, report, _ = floor.looked()
        self.assertEqual(([one["number"] for one in first["closed"]], first["reading"], bare(first)), ([106], True, bare(report)))

    def test_nothing_that_happened_is_written_down_before_github_has_said_it(self):
        floor = On()
        steps, seen, when = dict(floor.room.history.steps), [], floor.when()
        floor.busy.prs[106].update(state="closed", closed_at=when, merged_at=when, updated_at=when)
        floor.comes(*change(floor.busy, 106, "closed"))
        ask = floor.projects.reading_hub.opener
        with mock.patch.object(floor.projects.reading_hub, "opener", lambda req, timeout=None: (seen.append(dict(floor.room.history.steps)), ask(req, timeout))[1]):
            with mock.patch.object(floor.room.history, "add", wraps=floor.room.history.add) as added:
                floor.reading(1)
        self.assertEqual(seen[0], steps)
        self.assertEqual(added.call_count, 1)            # by the reading that asked, and by no other: neither what moved between the hoppers

    def test_nothing_of_a_number_still_to_be_asked_is_shown_first(self):
        """As GitHub last said, until it is asked."""
        for name, sent in (("label", lambda f, now: change(f.busy, 104, "labeled", labels=[{"name": "x"}], title="NEW", updated_at=now)),
                           ("version", lambda f, now: change(f.busy, 104, "synchronize", head={"sha": "9" * 40, "ref": "change-104"}, title="NEW", updated_at=now)),
                           ("a stranger", lambda f, now: change(f.busy, 104, user={"login": "mallory", "type": "User", "id": 66}, title="NEW", updated_at=now)),
                           ("same second", lambda f, now: change(f.busy, 104, title="NEW", updated_at=f.busy.prs[104]["updated_at"])),
                           ("opened", lambda f, now: change(f.busy, 104, "opened", number=140, html_url=f"https://github.com/{mb.SHOP}/pull/140", title="NEW", created_at=now, updated_at=now)),
                           ("deleted", lambda f, now: request(f.busy, 11, "deleted"))):
            with self.subTest(name):
                floor = On()
                before = floor.room.history.reading
                self.assertTrue(floor.comes(*sent(floor, floor.when())))
                first, *_ = floor.looked()
                self.assertEqual(first["serial"], before["serial"])      # there was nothing to show, and nothing was drawn
                self.assertNotIn("NEW", json.dumps(first))

    def test_a_number_asked_about_holds_back_every_row_of_it_and_no_other(self):
        floor = On()
        floor.comes(*change(floor.busy, 104, title="Held back", updated_at=floor.when(-1)))
        floor.comes(*change(floor.busy, 104, "labeled", title="Held back", labels=[{"name": "x"}], updated_at=floor.when(-2)))
        floor.comes(*change(floor.busy, 107, title="Shown", updated_at=floor.when(-1)))
        floor.comes(*change(floor.busy, 109, title="Held back", updated_at=floor.when(-1)))      # (a record of the factory's on it was edited)
        floor.comes(*delivery(floor.busy, "issue_comment", "edited", issue={"number": 109}, comment=dict(floor.busy.comments[109][0])))
        first, *_ = floor.looked(3)
        self.assertEqual([titles(first)[n] for n in (104, 109, 107)], ["Change 104", "Change 109", "Shown"])

    def test_a_record_deleted_takes_its_pass_off_the_page_at_once(self):
        """[S1b] The gate's own status still says it passed, so whether the change is ready is GitHub's to say; the record is gone."""
        floor = On()
        record = floor.busy.comments[105][0]
        path = "issues/105/comments?per_page=100&page=1"
        self.assertTrue(floor.comes(*delivery(floor.busy, "issue_comment", "deleted", issue={"number": 105}, comment=dict(record))))
        shown = feed.shown(floor.held(), floor.clock() - 40, floor.there(), KNOWN)
        self.assertIn(record["id"], [one.get("id") for one in of(floor.held(), path)])
        self.assertNotIn(record["id"], [one.get("id") for one in of(shown, path)])

    def test_no_deliveries_in_any_order_show_anything_better_or_of_what_is_to_be_asked(self):
        """A dozen each: late, twice, lost, of the same second, in any order. What the page is drawn with is as GitHub last said, or worse."""
        base, drawn = On(), 0
        held, at = base.held(), base.clock()
        listed = lambda answers, n: [row for path in answers if path.startswith("pulls?") for row in of(answers, path) if row["number"] == n]      # noqa: E731
        for seed in range(60):
            dice, sent = random.Random(seed), []
            base.fed_.held.pop(feed.key(1), None)
            for k in range(12):
                n, now = dice.choice((100, 103, 106, 107, 109)), base.when(dice.choice((60_000, 0, 0, -1, -2)))
                what = dice.choice(("title",) * 6 + ("close", "merge", "draft", "ready", "label", "push", "base"))
                sent.append(copying.deepcopy(change(base.busy, n, updated_at=now, **{
                    "title": {"title": f"T{seed}-{k}"}, "close": {"state": "closed", "closed_at": now}, "merge": {"state": "closed", "closed_at": now, "merged_at": now},
                    "draft": {"draft": True}, "ready": {"draft": False}, "label": {"labels": [{"name": "factory-go"}]}, "push": {"head": {"sha": mb.sha(n, 30 + k), "ref": f"change-{n}"}},
                    "base": {"base": {"ref": "other"}}}[what])))
            sent += dice.sample(sent, 3)
            dice.shuffle(sent)
            for one in sent[:-2]:
                base.taking.take(*one, 1, base.clock())
            fed = base.there()
            shown, asked = feed.shown(held, at, fed, KNOWN), feed.fold(held, at, fed, KNOWN).needs["changes"]
            now, drawn = {**held, **shown}, drawn + bool(shown)
            for n in (100, 103, 106, 107, 109):
                for mine, was in zip(listed(now, n), listed(held, n)):
                    if n in asked:
                        self.assertEqual(mine, was, (seed, n))
                    self.assertEqual((mine["head"]["sha"], mine["labels"], mine["base"]), (was["head"]["sha"], was["labels"], was["base"]), (seed, n))
                    self.assertFalse(was["draft"] and not mine["draft"], (seed, n))
        self.assertGreater(drawn, 10)

    def test_somebody_decided_since_and_only_githubs_word_is_everybodys(self):
        floor = On()
        floor.comes(*change(floor.busy, 104, title="Too early", updated_at=floor.when()))
        floor.room.alter(lambda said: {**said, "decided": floor.clock() + 100, "newest": None})
        floor.reading(1)
        self.assertIsNone(floor.room.look().get("newest"))

    def test_what_cannot_be_drawn_leaves_the_reading_as_it_was(self):
        floor = On()
        floor.comes(*change(floor.busy, 104, title="T", updated_at=floor.when()))
        with mock.patch.object(copied, "draw", side_effect=RuntimeError(SECRET)):
            self.assertTrue(floor.reading(1)[0]["as_of"])
        self.assertEqual(floor.said[0], "Shown first, project 1: could not be drawn (RuntimeError).")
        self.assertRegex(floor.said[1], "^Feed of 1, part")

    def test_it_asks_nobody_and_says_what_it_lacks(self):
        hub = kept.KeptHub(mb.SHOP, "made-up", kept.Store(), opener=mock.Mock(side_effect=AssertionError("asked")))
        by_ids = f"compare/{'a' * 40}...{'b' * 40}"

        def gather(path):
            def work(reading):
                try:
                    reading.get(path)
                except copied.NotHeld:
                    pass                                 # (as a line's batch does: what is wrong is that line's alone)
                return {"lines": [{"line": "api", "batch": {"error": "x"}}]}
            return work
        before, some = {"lines": [{"line": "api", "batch": {"waiting": 2}}]}, {"pulls/1": ["", "{}"]}
        self.assertIsNone(copied.draw(hub, some, {}, gather("pulls/1"), before))
        self.assertEqual(copied.draw(hub, {}, some, gather(by_ids), before)["lines"], before["lines"])      # a line's batch as it was, until what it needs is asked
        self.assertIsNone(copied.draw(hub, {}, some, gather("pulls/2"), before))
        self.assertIsNone(copied.draw(hub, {}, some, gather(by_ids), None))
        for ask in (lambda: copied.Drawn(hub, {}).graphql("q", {}), lambda: copied.Drawn(hub, {})._request("POST", "issues/1/comments", {}), lambda: copied.Drawn(hub, {}).raw_file("factory.yml", "main")):
            self.assertRaises(copied.NotHeld, ask)

    def test_with_shadow_nothing_of_this_is_done(self):
        floor = On(on=False)
        before = floor.room.history.reading
        floor.comes(*change(floor.busy, 104, title="T", updated_at=floor.when()))
        first, report, _ = floor.looked(1)
        self.assertIs(first, before)
        self.assertNotIn("again", report)
        self.assertEqual((floor.there().rows, len(floor.said)), ([], 1))

    def test_an_agent_is_given_the_same_page_and_told_a_newer_one_is_being_made(self):
        """[S4c] An agent is answered with everybody's newest (agents.Looking._report), which this is."""
        floor = On()
        floor.comes(*change(floor.busy, 104, title="At once", updated_at=floor.when()))
        given, ask = [], floor.projects.reading_hub.opener
        look = types.SimpleNamespace(hubs={mb.SHOP: None}, _still_let_in=lambda project: None, room=floor.room, _ours=lambda said: None, afresh=set(), standing="write", session="s",
                                     _kept_for=lambda *a: 300.0, _begun=lambda report: floor.clock())

        def opener(req, timeout=None):
            given.append(agents.Looking._report(look, mb.SHOP))
            return ask(req, timeout)
        with mock.patch.object(floor.projects.reading_hub, "opener", opener):
            floor.reading(1)
        self.assertEqual((titles(given[0])[104], given[0]["reading"]), ("At once", True))


class AnswersFromBefore(unittest.TestCase):
    """GitHub may say "not modified" a second after a change. The page then kept what was there until another delivery came."""

    def test_one_does_not_put_the_page_back(self):
        floor = On()
        when = floor.when()
        floor.comes(*request(floor.busy, 12, title="New words", updated_at=when))      # (GitHub's own answers do not know of it yet)
        first, report, _ = floor.looked(1)
        self.assertIn("New words", json.dumps(first))
        self.assertIn("New words", json.dumps(report))
        self.assertNotIn("New words", json.dumps(floor.held()))      # the copy keeps GitHub's word, and nothing else
        self.assertRegex(floor.said[-1], "behind [1-9]")
        self.assertIs(report["again"], True)
        self.assertEqual([row["value"]["title"] for row in floor.there().rows], ["New words"])
        self.assertLessEqual(floor.projects._kept_for(mb.SHOP, report), shared.SECOND_LOOK)      # it is asked once more by itself
        floor.busy.issues[12].update(title="New words", updated_at=when)
        _, report, asked = floor.looked(shared.SECOND_LOOK)
        self.assertTrue([path for path in asked if path.startswith("issues?")], asked)
        self.assertIn("New words", json.dumps(report))
        self.assertNotIn("again", report)
        self.assertEqual(floor.there().rows, [])
        self.assertIn("New words", json.dumps(floor.held()))

    def test_what_happened_is_written_down_only_once_github_says_it(self):
        floor = On()
        when, merged = floor.when(), lambda: [step for step in floor.room.history.steps.values() if step.get("change") == 106 and step.get("step") == "merged"]
        ended = {"state": "closed", "closed_at": when, "merged_at": when, "updated_at": when, "merged_by": dict(ALICE), "merge_commit_sha": "d" * 40}
        floor.comes(*change(floor.busy, 106, "closed", **ended))
        _, report, _ = floor.looked(1)
        self.assertIn(106, [one["number"] for one in report["accepted"]])
        self.assertEqual(merged(), [])
        self.assertNotIn(106, floor.projects._settled(mb.SHOP))
        self.assertEqual(floor.room.history.reading["serial"], report["serial"])
        floor.busy.prs[106].update(ended)
        floor.looked(shared.SECOND_LOOK)
        self.assertEqual(len(merged()), 1)

    def test_a_label_is_asked_about_until_github_knows_of_it(self):
        """[R1] Never shown from the delivery; and an answer from before it does not settle it."""
        floor = On()
        when = floor.when()
        floor.comes(*request(floor.busy, 11, "labeled", labels=[{"name": "bug"}], updated_at=when))
        floor.looked(1)
        floor.looked(shared.SECOND_LOOK)
        self.assertEqual([n for n, _ in floor.there().needs["requests"]], [11])
        floor.busy.issues[11].update(labels=[{"name": "bug"}], updated_at=when)
        floor.looked(5)
        self.assertEqual((floor.there().rows, floor.there().needs), ([], {}))

    def test_what_github_never_says_is_dropped_in_the_end(self):
        floor = On()
        floor.comes(*request(floor.busy, 12, title="Never so", updated_at=floor.when()))
        for _ in range(8):
            report = floor.looked(100)[1]
        self.assertNotIn("Never so", json.dumps(report))
        self.assertEqual(floor.there().rows, [])

    def test_a_status_is_asked_again_once_it_has_settled_and_little_else_is(self):
        floor = On()
        sha = floor.busy.prs[105]["head"]["sha"]
        path = f"commits/{sha}/statuses?per_page=100&page=1"
        floor.comes(*delivery(floor.busy, "status", None, sha=sha, context="x"))
        _, report, asked = floor.looked(1)
        self.assertIn(path, asked)
        self.assertFalse([one for one in asked if "/runs" in one and "check-runs" not in one or "compare/" in one], asked)
        self.assertLessEqual(len(asked), 10, asked)
        self.assertIs(report["again"], True)
        self.assertEqual([n for n, _ in floor.there().needs["commits"]], [sha])
        _, report, asked = floor.looked(shared.SECOND_LOOK)
        self.assertIn(path, asked)
        self.assertNotIn("again", report)
        self.assertEqual(floor.there().needs, {})

    def test_the_second_look_is_waited_for_and_then_made_by_itself(self):
        """The reading made since a status came is `again`: it is handed out until SECOND_LOOK after that, and then one more is made."""
        floor = On()
        sha = floor.busy.prs[105]["head"]["sha"]
        floor.comes(*delivery(floor.busy, "status", None, sha=sha, context="x"))
        _, report, _ = floor.looked(shared.SETTLE + 1)
        began = lambda report: calendar.timegm(time.strptime(report["as_of"], "%Y-%m-%dT%H:%M:%SZ"))      # noqa: E731
        came = began(report) - shared.SETTLE - 1
        with mock.patch.object(floor.projects, "_marks", lambda: (came, None)):
            kept = floor.projects._kept_for(mb.SHOP, report)
            self.assertEqual((report["again"], began(report) + kept), (True, came + shared.SECOND_LOOK))
            self.assertGreaterEqual(floor.projects._kept_for(mb.SHOP, {k: v for k, v in report.items() if k != "again"}), app.KEPT_SECONDS)      # nothing to ask again: kept as long as ever
        _, report, asked = floor.looked(kept)            # and by then what it may ask of is old enough
        self.assertTrue([path for path in asked if sha in path], asked)
        self.assertNotIn("again", report)
        self.assertEqual(began(report), came + shared.SECOND_LOOK)
        with mock.patch.object(floor.projects, "_marks", lambda: (came, None)):
            self.assertGreaterEqual(floor.projects._kept_for(mb.SHOP, {**report, "again": True}), app.KEPT_SECONDS)      # never a third, whatever the page says

    def test_a_flood_has_github_asked_about_thirty_numbers_a_minute(self):
        """[S7]"""
        share, now = [1_800_000_000.0, 0], 1_800_000_000.0
        fed = feed.Fed(OF, [], {"commits": [[f"{n:040x}", 10 ** 15 + n] for n in range(100)]}, {}, None)
        none = {"changes": frozenset(), "commits": frozenset(), "runs": frozenset()}
        asks = lambda at: feed.Seen(1, fed, at, None, True, share, set()).asks(none, {"open": []})["commits"]      # noqa: E731
        self.assertEqual(asks(now + 1), {f"{n:040x}" for n in range(70, 100)})      # the newest
        self.assertEqual(asks(now + 30), frozenset())
        self.assertEqual(len(asks(now + 61)), feed.ASKS)


class MoreThanAMinutesShare(unittest.TestCase):
    """More to ask than ASKS: nothing is lost, the page says it is not whole, and no change stands ready on what was not asked."""
    READY = 105

    def fails(self, floor, number=READY):
        """The tests of a change's present version now fail on GitHub."""
        sha = floor.busy.prs[number]["head"]["sha"]
        floor.busy.checks[sha] = [{**floor.busy.checks[sha][0], "conclusion": "failure", "completed_at": floor.when()}]
        return sha

    def flood(self, floor, how_many=60):
        """Deliveries about versions of no open change, all later than what came before."""
        for n in range(how_many):
            floor.taking.take(*delivery(floor.busy, "status", None, sha=f"{n + 1:040x}", context="x"), 1, floor.clock())

    def test_what_there_was_no_share_left_for_is_kept_though_no_delivery_named_it_as_a_need(self):
        """Only a mark or a row named it. A whole reading asks everything, and a floor that only compares asks as it always did."""
        for on, whole, kept in ((True, False, True), (True, True, False), (False, False, False)):
            floor = On()
            floor.comes(*request(floor.busy, 12, updated_at=floor.when()))
            place, sha = floor.room.copies.feed, "e" * 40
            seen = place.read(1, OF)._replace(on=on, dropped={("commits", sha), ("changes", 104)})
            place.against(seen, floor.held(), floor.clock(), {}, whole)
            self.assertEqual({what: [n for n, _ in pairs] for what, pairs in floor.there().needs.items()}, {"commits": [sha], "changes": [104]} if kept else {}, (on, whole))

    def test_a_change_shown_ready_whose_tests_failed_since_is_asked_about_whatever_else_there_is(self):
        floor = On()
        self.assertEqual(stands(floor.room.history.reading, self.READY), "ready")
        sha = self.fails(floor)
        self.assertTrue(floor.comes(*delivery(floor.busy, "status", None, sha=sha, context="x")))      # the oldest of them all
        self.flood(floor)
        _, report, asked = floor.looked(2)
        self.assertIn(f"commits/{sha}/check-runs", " ".join(asked))
        self.assertEqual(next(one["tests"] for one in report["open"] if one["number"] == self.READY), "failed")
        self.assertEqual((report["partial"], report["reading"]), (True, True))      # the rest was not asked: it is said

    def test_of_ready_changes_sixty_numbers_in_a_reading_and_the_rest_the_next(self):
        """Two for each of thirty: a flood about ready changes has GitHub asked no more than that, and nothing is merged from the page meanwhile."""
        ready = {"open": [{"number": n, "head": f"{n:040x}", "stands": "ready"} for n in range(1, 41)] + [{"number": 90, "head": "a" * 40, "stands": "waiting"}]}
        when = lambda n: 10 ** 15 + n      # noqa: E731
        fed = feed.Fed(OF, [], {"changes": [[n, when(n)] for n in range(1, 41)] + [[90, when(999)]], "commits": [[f"{n:040x}", when(n)] for n in range(1, 41)]}, {}, None)
        none, now = {"changes": frozenset(), "commits": frozenset(), "runs": frozenset()}, 10 ** 9 + 5.0
        seen = feed.Seen(1, fed, now, None, True, [now, 0], set())
        asked = seen.asks(none, ready)
        self.assertEqual(asked, {"changes": frozenset(range(11, 41)), "commits": frozenset(f"{n:040x}" for n in range(11, 41)), "runs": frozenset()})      # the newest thirty
        self.assertEqual(seen.dropped, {("changes", n) for n in (*range(1, 11), 90)} | {("commits", f"{n:040x}") for n in range(1, 11)})      # said on the page (`partial`), and kept
        left = fed._replace(needs={what: [pair for pair in pairs if (what, pair[0]) in seen.dropped] for what, pairs in fed.needs.items()})
        again = feed.Seen(1, left, now + 21, None, True, seen.share, set())
        self.assertEqual({what: len(numbers) for what, numbers in again.asks(none, ready).items()}, {"changes": 10, "commits": 10, "runs": 0})
        self.assertEqual(again.dropped, {("changes", 90)})      # the minute's share is used up, and it is not ready

    def test_even_when_the_minutes_share_is_used_up(self):
        floor = On()
        self.flood(floor, 40)
        floor.looked(1)
        self.assertEqual(floor.room.copies.feed.asked[1][1], feed.ASKS)
        sha = self.fails(floor)
        self.assertTrue(floor.comes(*delivery(floor.busy, "status", None, sha=sha, context="x")))
        report = floor.looked(5)[1]
        self.assertEqual(next(one["tests"] for one in report["open"] if one["number"] == self.READY), "failed")
        self.assertIs(report["partial"], True)

    def test_and_so_is_a_new_version_of_one(self):
        floor = On()
        self.assertTrue(floor.comes(*change(floor.busy, self.READY, title="T", updated_at=floor.when(), head={"sha": "9" * 40, "ref": f"change-{self.READY}"})))
        seen = floor.there()
        rows_ = [{**row, "value": {**row["value"], "number": self.READY, "head": {**row["value"]["head"], "sha": "9" * 40}}} for row in seen.rows if row["kind"] == "change"]
        fed = seen._replace(rows=rows_, needs={})
        self.assertTrue(rows_)
        asked = feed.Seen(1, fed, floor.clock(), None, True, [floor.clock(), feed.ASKS], set()).asks({"changes": frozenset({7}), "commits": frozenset(), "runs": frozenset()}, floor.room.history.reading)
        self.assertEqual((asked["changes"], asked["commits"]), ({self.READY}, {"9" * 40}))

    def test_what_was_left_out_is_asked_by_the_readings_that_follow_until_there_is_none(self):
        floor = On()
        self.flood(floor)
        counts = []
        for _ in range(4):
            floor.at[0] += 61
            floor.looked(0)
            counts.append(len(floor.there().needs.get("commits", [])))
            report = floor.room.history.reading
            if not report.get("partial"):
                break
            self.assertLessEqual(floor.projects._kept_for(mb.SHOP, report), shared.SECOND_LOOK)      # the next is made soon, by itself
        self.assertEqual(counts, [30, 0])
        self.assertNotIn("partial", report)
        self.assertIsNot(report.get("reading"), True)

    def test_a_number_only_a_mark_named_is_kept_as_well(self):
        floor = On()
        fed, share = feed.Fed(OF, [], {}, {}, None), [floor.clock(), 0]
        told = {"changes": frozenset(range(200, 250)), "commits": frozenset(), "runs": frozenset()}
        self.assertTrue(floor.comes(*request(floor.busy, 12, title="T", updated_at=floor.when())))
        seen = feed.Seen(1, floor.there(), floor.clock(), None, True, share, set())
        asked = seen.asks(told, {"open": []})["changes"]
        self.assertEqual((len(asked), len(seen.dropped)), (feed.ASKS, 51 - feed.ASKS))
        self.assertFalse(asked & {n for _, n in seen.dropped})
        self.assertTrue(floor.room.copies.feed.taken(seen, (), frozenset(), seen.dropped))
        self.assertEqual({("changes", n) for n, _ in floor.there().needs["changes"]}, seen.dropped)
        self.assertIsNone(feed.Seen(1, fed, 1.0, None, True, [1.0, 0], set()).asks({**told, "changes": frozenset(range(1, 300))}, {"open": []}))      # too many to keep: everything is asked
        self.assertIsNone(feed.Seen(1, fed, 1.0, None, True, [1.0, 0], set()).asks(told, None))      # and where it is not known what is shown

    def test_with_nowhere_to_keep_them_everything_is_asked(self):
        seen = feed.Feed(shared.stores.Memory(), lambda: 1000.0, (), on=True).read(1, OF)
        told = {"changes": frozenset(range(1, 60)), "commits": frozenset(), "runs": frozenset()}
        self.assertEqual((seen.fed.rows, seen.on, seen.asks(told, {"open": []})), ([], True, None))
        self.assertEqual(len(seen.asks({**told, "changes": frozenset({1, 2})}, {"open": []})["changes"]), 2)

    def test_nothing_is_dropped_for_its_age_that_was_never_asked(self):
        fed = feed.Fed(OF, [], {"commits": [["a" * 40, 10 ** 15]], "changes": [[7, 10 ** 15]]}, {}, None)
        seen = feed.Seen(1, fed, 10 ** 9 + 5_000.0, None, True, None, {("commits", "a" * 40), ("changes", 7)})
        self.assertEqual(feed.open_still(seen, {}, {"issues?x": ["", "[]"]}, False)[1], {("commits", "a" * 40, 10 ** 15), ("changes", 7, 10 ** 15)})
        self.assertEqual(feed.open_still(seen, {}, {}, True)[1], set())


class Merging(unittest.TestCase):
    """Whatever the copy, the feed or the page says, a merge is judged by what GitHub says at the press."""
    READY = MoreThanAMinutesShare.READY

    def setUp(self):
        self.floor = On(deciding=True)
        self.report = self.floor.room.history.reading
        self.assertEqual((stands(self.report, self.READY), self.report["fed"]), ("ready", True))
        self.floor.wire.asked.clear()
        self.floor.wire.wrote.clear()

    def press(self, **page):
        with mock.patch.object(self.floor.projects, "_report", lambda project: {**self.report, **page}):
            return self.floor.projects.act(mb.SHOP, "merge", {"change": self.READY})

    def refused(self, words, **page):
        with self.assertRaises(shared.decide.Refused) as said:
            self.press(**page)
        self.assertIn(words, str(said.exception))
        self.assertEqual(self.floor.wire.wrote, [])          # nothing was sent

    def test_the_gates_status_and_the_tests_of_the_very_version_are_read_and_then_it_is_sent(self):
        sha = self.floor.busy.prs[self.READY]["head"]["sha"]
        self.press()
        self.assertEqual([(how, path, body["sha"]) for how, path, body in self.floor.wire.wrote], [("PUT", f"pulls/{self.READY}/merge", sha)])
        asked = " ".join(self.floor.wire.asked)
        for path in (f"pulls/{self.READY} ", f"commits/{sha}/statuses", f"commits/{sha}/check-runs", f"issues/{self.READY}/comments"):
            self.assertIn(path.strip(), asked)

    def questions(self, sha):
        """What GitHub is asked about the change itself, for a merge."""
        return [f"pulls/{self.READY}", f"issues/{self.READY}/comments", f"commits/{sha}/statuses", f"commits/{sha}/check-runs"]

    def test_github_is_asked_once_and_not_once_for_the_feed_and_again_for_the_floor(self):
        sha, before = self.floor.busy.prs[self.READY]["head"]["sha"], []
        real = mb.GitHub.__call__

        def call(wire, req, timeout=None):
            if req.get_method() == "PUT":
                before.extend(path.split("?")[0] for path in wire.asked)
            return real(wire, req, timeout)
        with mock.patch.object(mb.GitHub, "__call__", call):
            self.press()
        again = f"commits/{sha}/statuses"                # (for the tests as well, which may be reported so: "not modified", and not charged)
        self.assertEqual(sorted(path for path in before if path.startswith(("pulls", "issues", "commits"))), sorted([*self.questions(sha), again]))

    def test_and_refused_when_any_one_of_the_four_is_not_answered(self):
        real = mb.GitHub.__call__
        for broken in self.questions(self.floor.busy.prs[self.READY]["head"]["sha"]):
            tried = []

            def call(wire, req, timeout=None, broken=broken, tried=tried):
                if req.full_url.split("?")[0].endswith("/" + broken):
                    tried.append(broken)
                    raise OSError("made up")
                return real(wire, req, timeout)
            with self.subTest(broken), mock.patch.object(mb.GitHub, "__call__", call):
                self.refused("GitHub could not be asked how that change stands")
                self.assertTrue(tried)

    def test_a_change_the_page_shows_ready_whose_tests_have_failed_since(self):
        MoreThanAMinutesShare.fails(self, self.floor)
        self.refused("tests have not reported as passed")

    def test_or_whose_review_no_longer_passes(self):
        head = self.floor.busy.prs[self.READY]["head"]["sha"]
        self.floor.busy.comments[self.READY] = self.floor.busy.comments[self.READY][1:]
        self.floor.busy.statuses[head].append({**self.floor.busy.statuses[head][-1], "id": 99, "created_at": mb.at(1), "state": "failure", "description": f"No independent review recorded for {head[:7]}"})
        self.refused("has not passed everything it must")

    def test_or_that_has_another_version_or_is_closed_or_a_draft_or_in_the_bin_or_clashes(self):
        pr = dict(self.floor.busy.prs[self.READY])
        for words, now in (("has changed since", {"head": {"sha": "d" * 40, "ref": "x"}}), ("not open on GitHub now", {"state": "closed"}), ("not open on GitHub now", {"base": {"ref": "other"}}),
                           ("is a draft", {"draft": True}), ("in the bin", {"labels": [{"name": "factory-bin"}]}), ("clashes with", {"mergeable": False})):
            with self.subTest(words):
                self.floor.busy.prs[self.READY] = {**pr, **now}
                self.refused(words)

    def test_or_when_github_cannot_be_asked(self):
        with mock.patch.object(shared.decide.review_gate, "CONTEXT", None), mock.patch("factory.events.head_review_events", side_effect=OSError("x")):
            self.refused("GitHub could not be asked how that change stands")

    def test_or_when_something_came_of_it_within_the_second(self):
        head = self.floor.busy.prs[self.READY]["head"]["sha"]
        soon = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.floor.busy.statuses[head].append({**self.floor.busy.statuses[head][-1], "id": 99, "created_at": soon, "updated_at": soon, "state": "failure", "description": f"Review of {head[:7]} has open findings"})
        self.refused("Something has just happened")

    def test_or_from_a_page_that_is_not_whole(self):
        self.refused("not fresh enough to merge by", partial=True, reading=True)

    def test_a_flood_does_not_make_it_mergeable(self):
        """The played case: more to ask than the share, and the tests of a change shown ready have failed."""
        floods = MoreThanAMinutesShare()
        sha = floods.fails(self.floor)
        self.floor.comes(*delivery(self.floor.busy, "status", None, sha=sha, context="x"))
        floods.flood(self.floor)
        self.report = self.floor.looked(2)[1]
        self.assertNotEqual(next(one["tests"] for one in self.report["open"] if one["number"] == self.READY), "passed")
        self.refused("not fresh enough to merge by")
        self.refused("tests have not reported as passed", reading=False)      # and were it taken for whole


class InSeconds(unittest.TestCase):
    """The whole way, on the made-up Lambda floor (tests/test_seconds.py): the delivery, the word an open page asks for, the job, the page."""

    def test_what_a_delivery_says_is_everybodys_before_the_first_question_about_the_project(self):
        real = told.Told.__init__
        more = {"FACTORY_FEED": "on", "FACTORY_FEED_PROOF": Proven.WHOLE, "FACTORY_GITHUB_FEED": "dynamodb://factory-floor", "FACTORY_FEED_ACCOUNTS": str(tf.ACCOUNT)}
        with mock.patch.object(told.Told, "__init__", lambda one, test, **settings: real(one, test, **settings, **more)):
            floor = seconds.Seconds(self)
        floor.busy.repo["owner"] = {"login": seconds.SHOP.split("/")[0], "id": tf.ACCOUNT}
        author = {"login": floor.ask(floor.mine, "/api/v1/me")[1]["login"], "id": 77, "type": "User"}
        for issue in floor.busy.issues.values():
            issue.update(user=author, html_url=f"https://github.com/{seconds.SHOP}/issues/{issue['number']}", closed_at=None)
        floor.told(100)
        floor.later(app.KEPT_SECONDS + 1)                # (past what GitHub said of the repository at sign-in, before it had an owner here)
        floor.about(floor.mine, seconds.SHOP, "access")
        copies = next(iter(floor.copy.signins.rooms.values())).copies
        copies.clock = copies.feed.clock = lambda: floor.wall[0]      # (the project's own "now")
        floor.about(floor.mine, seconds.SHOP, "state")
        floor.copy(tl.named(seconds.SHOP))
        floor.quiet(20)
        table = seconds.store.named("dynamodb://factory-floor", seconds.os.environ, space=floor.host)
        log = []
        taking, first, show = feed.Taking(table, (tf.INSTALLATION,), (tf.ACCOUNT,), log.append), [], shared.Projects._show_first

        def shown(*a):
            show(*a)
            first.append((floor.wall[0], len(floor.wire.asked)))
        began, before = floor.wall[0], len(floor.wire.asked)
        when = floor.when()

        def closes():
            floor.busy.issues[12].update(state="closed", closed_at=when, updated_at=when)
            taking.take("issues", {"action": "closed", "installation": {"id": tf.INSTALLATION}, "issue": copying.deepcopy(floor.busy.issues[12]),
                                   "repository": {"id": seconds.SHOP_ID, "full_name": seconds.SHOP, "private": False, "visibility": "public", "owner": {"login": "x", "id": tf.ACCOUNT}, "default_branch": "main"}}, seconds.SHOP_ID, floor.wall[0])
        with mock.patch.object(shared.Projects, "_show_first", shown):
            took = floor.until(closes, lambda: not floor.shows(12), 12)
        self.assertEqual(log, ["feed: request: kept, begun afresh (1 rows, 0 numbers)"])
        self.assertEqual(len(first), 1)
        if seconds.SAY:
            sys.__stdout__.write(f"everybody's {first[0][0] - began:.1f} s after the change, with {first[0][1] - before} questions asked; and GitHub's own word {took:.1f} s after it\n")
        self.assertLess(first[0][0] - began, 5)
        self.assertLess(took, 7)


class Proven(unittest.TestCase):
    """`on` is a setting, refused until the shadow's numbers are there."""
    WHOLE = "fold=1 count=3 lines=100 whole=5 hours=48 same=30 samework=10 better=0 late=0 betterlines=0 sameday=0 doubts=2 explained=2 change=30 review=0 request=30 push=30 comment=30 status=30 suite=30 run=30"
    refused = tl.Settings.refused

    def test_each_number_that_is_short_refuses_it(self):
        self.assertEqual(feed.short_of(self.WHOLE), [])
        for name, bad in (("fold", "fold=2"), ("better", "better=1"), ("explained", "explained=1"), ("explained", "explained=0"), ("lines", "lines=99"), ("whole", "whole=4"), ("hours", "hours=47"), ("same", "same=29"), ("samework", "samework=9"),
                          *((kind, f"{kind}=29") for kind in feed.BAR if kind not in ("lines", "whole", "hours", "same", "samework"))):
            for text in (re.sub(rf"\b{name}=\d+", bad, self.WHOLE), re.sub(rf"\b{name}=\d+ ?", "", self.WHOLE)):
                self.assertEqual(feed.short_of(text), [name], text)
        self.assertEqual(len(feed.short_of("yes")), len(feed.BAR) + 4)

    def test_it_says_which_count_made_it(self):
        for count in ("", "count=2 ", "count=4 ", "count=33 "):
            self.assertEqual(feed.short_of(self.WHOLE.replace("count=3 ", count)), ["count"], count)

    def test_a_better_is_taken_only_as_counted_and_all_of_it_late(self):
        """[M6]"""
        said = lambda better, late, lines, sameday=0: feed.short_of(re.sub(r"better=.* doubts", f"better={better} late={late} betterlines={lines} sameday={sameday} doubts", self.WHOLE))      # noqa: E731
        for good in ((0, 0, 0), (1, 1, 1), (2, 2, 1), (6, 6, 3), (3, 3, 3)):
            self.assertEqual(said(*good), [], good)
        for bad in ((1, 0, 1), (2, 1, 1), (0, 1, 0), (0, 0, 1), (2, 2, 0), (4, 4, 4), (2, 2, 2, 1), (1, 1, 2)):
            self.assertEqual(said(*bad), ["better"], bad)
        for name in ("late", "betterlines", "sameday"):
            self.assertEqual(feed.short_of(re.sub(rf"\b{name}=\d+ ", "", self.WHOLE)), ["better"], name)

    def test_the_floor_starts_with_it_and_not_without(self):
        settings = {**tf.Settings.COPY, **tf.Settings.ON, "FACTORY_FEED": "on"}
        self.refused("is short of: request.", **{**settings, "FACTORY_FEED_PROOF": self.WHOLE.replace("request=30", "request=3")})
        for mode, on in (("on", True), ("shadow", False)):
            floor = tl.Floor(self, FACTORY_COPY="dynamodb://factory-floor", **{**tf.Settings.ON, "FACTORY_FEED": mode, "FACTORY_FEED_PROOF": self.WHOLE})
            floor.about(floor.sign_in()[2], tl.SHOP, "state")
            self.assertEqual({room.copies.feed.on for room in floor.copy.signins.rooms.values()}, {on})

    def test_the_script_writes_what_the_floor_reads(self):
        sys.path.insert(0, str(ROOT / "hosting"))
        self.addCleanup(sys.path.remove, str(ROOT / "hosting"))
        import feed_count
        self.assertEqual(feed_count.FOLD, feed.FOLD)
        fed = feed.Fed(OF, [], {}, dict.fromkeys(feed.KINDS, 1), None)
        lines = [f"2026-03-{10 + n // 24:02}T{n % 24:02}:00:00 " + feed.line(1, fed, {"same": {"changes": 1}} if n < 10 else {"same": {"tip": 1}} if n < 30 else {}, 0, n < 5) for n in range(100)]
        short = lambda some: feed.short_of(feed_count.proof(feed_count.total(some)))      # noqa: E731
        self.assertEqual(short(lines), [])
        wrong = "2026-03-15T00:00:00 " + feed.line(1, fed, {"different": {"changes": 2}}, 0, False)
        for more, doubts in (([wrong], 2), ([wrong.replace("different 2", "different  2")], 1), (["2026-03-15T00:00:00 Feed of 1: could not be compared (OSError)."], 1), ([wrong.replace("missed 0", "missed 1")], 3)):
            said = feed_count.proof(feed_count.total(lines + more))
            self.assertIn(f" doubts={doubts} explained=0 ", said)
            self.assertEqual(feed.short_of(said), ["explained"])
            self.assertEqual(feed.short_of(said.replace("explained=0", f"explained={doubts}")), [])
        late = [f"2026-03-15T00:0{k}:00 " + feed.line(1, fed, {"behind": {"changes": 1}}, 0, False, None, {104}) for k in (0, 2)]
        self.assertIn(" doubts=1 explained=0 ", feed_count.proof(feed_count.total(lines + late)))      # one that goes on being behind
        self.assertIn(" doubts=0 explained=0 ", feed_count.proof(feed_count.total(lines + late[:1])))
        self.assertEqual(short(lines + [wrong.replace("better 0", "better 1").replace("different 2 (changes 2)", "different 0")]), ["better"])
        at = lambda when, project=1: f"2026-03-{when} " + feed.line(project, fed, {"different": {"changes": 1}}, 1, False)      # noqa: E731
        for more, words in (([at("16T00:00:00")], "better=1 late=0 betterlines=1 sameday=0"), ([at("16T00:00:00"), at("16T23:59:59")], "better=2 late=0 betterlines=2 sameday=1"),
                            ([at("16T00:00:00"), at("16T00:00:09", 2), at("17T00:00:00")], "better=3 late=0 betterlines=3 sameday=0")):
            said = feed_count.proof(feed_count.total(lines + more))
            self.assertIn(f" {words} ", said)
            named = re.sub(r"late=0", f"late={len(more)}", said).replace("explained=0", f"explained={len(more)}")
            self.assertEqual((feed.short_of(said), feed.short_of(named)), (["better", "explained"], ["better"] if "sameday=1" in words else []))
        self.assertIn(" betterlines=1 sameday=0 ", feed_count.proof(feed_count.total([at("15T00:00:09"), wrong])))      # (one that was `different` alone is no second)
        self.assertEqual(short(lines[:99]), ["lines"])
        for was, now, lacks in (("same 1 (tip 1)", "same 0", ["same"]), ("same 1 (changes 1)", "same 1 (tip 1)", ["samework"]), ("same 1 (changes 1)", "same 1 (requests 1)", []), ("same 1 (changes 1)", "same 1 (comments 1)", ["samework"])):
            changed = [lines[0].replace(was, now), *lines[1:]] if was in lines[0] else [*lines[:29], lines[29].replace(was, now), *lines[30:]]
            self.assertEqual(short(changed), lacks, (was, now))
        self.assertEqual(feed_count.WORK, feed.WORK)
        self.assertIn("hours", short(lines[:40]))
        self.assertTrue(short([]))


if __name__ == "__main__":
    unittest.main()
