"""The feed (factory/feed.py): what GitHub's deliveries say, kept in a table of its own and, so far, only compared with
what GitHub answers. Everything here is made up. (S1a and the like, and [R1]: the rulings each test holds.)"""
import ast
import copy as copying
import datetime
import json
import os
import pathlib
import random
import re
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_busy as mb  # noqa: E402
import test_copied as tc  # noqa: E402
import test_github_events as ev  # noqa: E402
import test_listed as tl  # noqa: E402
from factory import copied, feed, fields, github_events, removal, served, status, store  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
SECRET = tc.SECRET
INSTALLATION, ACCOUNT = 7001, 9001
OF = [mb.SHOP, False]
SHA = "a" * 40
ALICE = {"login": "alice", "type": "User", "id": 7}
KNOWN = frozenset(("alice",))


class Busy(mb.Busy):
    """The made-up project, whose lists of requests hold its changes too, filtered and in order, as GitHub's do."""

    def answer(self, path):
        bare, _, query = path.partition("?")
        if bare != "issues":
            return super().answer(path)
        q = dict(mb.re.findall(r"([a-z_]+)=([^&]*)", query))
        names = ("number", "state", "title", "html_url", "created_at", "updated_at", "closed_at", "labels", "user", "body")
        rows = [*self.issues.values(), *({**{name: pr[name] for name in names}, "pull_request": {"merged_at": pr["merged_at"]}} for pr in self.prs.values())]
        rows = [r for r in rows if q.get("state", "open") in ("all", r["state"]) and {n.lower() for n in q.get("labels", "").split(",") if n} <= {one["name"].lower() for one in r["labels"]}]
        rows.sort(key=lambda r: (r[q.get("sort", "created") + "_at"], r["number"]), reverse=True)
        size, page = int(q.get("per_page", "30")), int(q.get("page", "1"))
        return rows[(page - 1) * size:page * size]


def delivery(busy, header, action="edited", **more):
    """One of GitHub's messages about the made-up project, with what GitHub sends beside it."""
    return header, {"action": action, "sender": {"login": "somebody", "id": 5}, "installation": {"id": INSTALLATION},
                    "repository": {"id": 1, "full_name": mb.SHOP, "private": True, "default_branch": "main", "owner": {"login": "example", "id": ACCOUNT}, "description": SECRET}, **more}


def change(busy, one, action="edited", **more):
    pr = {**busy.answer(f"pulls/{one}"), **more}
    return delivery(busy, "pull_request", action, number=one, pull_request=pr)


def request(busy, one, action="edited", **more):
    return delivery(busy, "issues", action, issue={**busy.issues[one], "html_url": f"https://github.com/{mb.SHOP}/issues/{one}", "closed_at": None, **more})


class Floor(tc.Floor):
    """A floor that keeps the copy, with the feed on, and the receiver beside it."""

    def __init__(self, busy=None, installations=(INSTALLATION,), accounts=(ACCOUNT,), **more):
        super().__init__(busy or Busy(), **more)
        self.fed_ = store.Memory(self.clock)
        self.room.copies.feed = feed.Feed(self.fed_, self.clock, accounts)
        self.busy.repo["owner"] = {"login": "example", "id": ACCOUNT}
        self.said, self.log = [], []
        self.room.say = self.said.append
        self.taking = feed.Taking(self.fed_, installations, accounts, self.log.append)
        self.projects.whoami = lambda: dict(ALICE)      # the author of all there is here, whose reading it is
        for issue in self.busy.issues.values():
            issue.update(user=dict(ALICE), html_url=f"https://github.com/{mb.SHOP}/issues/{issue['number']}", closed_at=None)

    def when(self, ago=0.0):
        return mb.at((mb.NOW.timestamp() - self.clock()) / 60 + ago / 60)

    def comes(self, header, event):
        """A delivery, taken by the receiver, and marked as every one is."""
        kept = self.taking.take(header, event, 1, self.clock())
        self.told(**github_events.Door.numbers(header, event))
        return kept

    def there(self):
        item = self.fed_.get(feed.key(1))
        return feed.parsed(item.value, self.clock()) if item else None

    def folded(self, held=None):
        held = held or self.held()
        return feed.fold(held, self.table.get(tc.KEY).value["at"], self.there(), KNOWN)


def of(answers, path):
    return json.loads(answers[path][1])


def opens(floor, number=130, **more):
    """A new change, opened just now."""
    pr = copying.deepcopy(floor.busy.prs[111])
    pr.update({"number": number, "title": f"Change {number}", "html_url": f"https://github.com/{mb.SHOP}/pull/{number}", "created_at": Floor.when(floor), "updated_at": Floor.when(floor), **more})
    pr["head"] = {**pr["head"], "sha": mb.sha(number, 3), "ref": f"change-{number}"}
    floor.busy.prs[number], floor.busy.commits[number], floor.busy.comments[number] = pr, copying.deepcopy(floor.busy.commits[111]), []
    floor.busy.statuses[pr["head"]["sha"]], floor.busy.checks[pr["head"]["sha"]] = [], []
    return pr


class Better(unittest.TestCase):
    """THE RULE [S1]: a delivery alone may make a change look worse or the same."""

    def setUp(self):
        self.floor = Floor()
        self.floor.reading()
        self.floor.at[0] += 90
        self.held = self.floor.held()

    def test_nothing_that_looks_better_is_made_by_any_one_delivery(self):
        now, pr = self.floor.when(), self.floor.busy.prs[104]      # (its record says findings)
        for what, more in (("ready", {"draft": False}), ("another author", {"user": {"login": "carol", "type": "User", "id": 9}}), ("merged by itself", {"auto_merge": {"x": 1}}),
                           ("a label more", {"labels": [{"name": "factory-go"}]}), ("reopened", {"state": "open"}), ("its marks", {"body": "Reverts #101"})):
            held = dict(self.held)
            if what in ("ready", "reopened"):
                was = {"draft": True} if what == "ready" else {"state": "closed", "closed_at": now}
                held = {path: [tag, json.dumps(self.with_(json.loads(text), 104, was))] for path, (tag, text) in held.items()}
            self.floor.fed_.held.clear()
            self.floor.room.copies.feed.look(1, ACCOUNT, mb.SHOP)
            self.assertTrue(self.floor.comes(*change(self.floor.busy, 104, **{**more, "updated_at": now})), what)
            folded = self.floor.folded(held)
            self.assertIn(104, folded.needs["changes"], what)
            for path in folded.patched:
                self.assertFalse([row for row in (of(folded.answers, path) if isinstance(of(folded.answers, path), list) else []) if row.get("number") == 104 and row["updated_at"] == now], (what, path))
        self.assertEqual(pr["number"], 104)

    @staticmethod
    def with_(said, number, was):
        if isinstance(said, list):
            return [{**row, **was} if isinstance(row, dict) and row.get("number") == number and "title" in row else row for row in said]
        return {**said, **was} if isinstance(said, dict) and said.get("number") == number and "title" in said else said

    def test_whether_it_clashes_is_never_taken_from_a_delivery(self):
        said = feed.rows(*change(self.floor.busy, 103, mergeable=True, mergeable_state="clean"))
        self.assertFalse({"mergeable", "mergeable_state"} & set(said.rows[0]["value"]))
        self.floor.busy.prs[103].update(mergeable=False, mergeable_state="dirty", title="Another title", updated_at=self.floor.when())
        held = {**self.held, "pulls/103": ["", json.dumps({**of(self.held, "pulls/103"), "mergeable": False, "mergeable_state": "dirty"})]}
        self.floor.comes(*change(self.floor.busy, 103, mergeable=True))
        self.assertIs(of(self.floor.folded(held).answers, "pulls/103")["mergeable"], False)

    def test_a_new_version_has_no_results_no_reviews_and_nobodys_word(self):
        new = mb.sha(103, 9)
        pr = self.floor.busy.prs[103]
        pr.update(head={**pr["head"], "sha": new}, updated_at=self.floor.when())
        held = {**self.held, f"commits/{new}/statuses?per_page=100&page=1": ['W/"1"', json.dumps([{"state": "success", "context": "independent-review", "description": "passed"}])]}
        self.floor.comes(*change(self.floor.busy, 103, "synchronize"))
        folded = self.floor.folded(held)
        self.assertEqual(of(folded.answers, "pulls/103")["head"]["sha"], new)
        self.assertEqual((of(folded.answers, "pulls/103")["mergeable"], of(folded.answers, "pulls/103")["mergeable_state"]), (None, "unknown"))
        self.assertFalse([path for path in folded.answers if path.startswith((f"commits/{new}/", "pulls/103/"))])
        self.assertTrue({103} <= folded.needs["changes"] and {new} <= folded.needs["commits"])

    def test_no_run_of_deliveries_in_any_order_ever_looks_better_than_github(self):
        """Made-up runs of a dozen deliveries each: some late, some twice, some lost, in any order."""
        for seed in range(25):
            dice, busy = random.Random(seed), Busy()
            floor = Floor(busy)
            floor.room.copies.feed.look(1, ACCOUNT, mb.SHOP)
            at = floor.clock()
            held = self.held
            sent = []
            for k in range(12):
                number, now = dice.choice((100, 103, 106)), mb.at((mb.NOW.timestamp() - at - 5 * k) / 60)
                pr = busy.prs[number]
                happened = dice.choice(("title", "push", "close", "open", "draft", "ready", "label", "unlabel", "comment", "gone"))
                pr["updated_at"] = now
                if happened == "title":
                    pr["title"] = f"Title {k}"
                elif happened == "push":
                    pr["head"] = {**pr["head"], "sha": mb.sha(number, 20 + k)}
                elif happened in ("close", "open"):
                    pr.update(state="closed" if happened == "close" else "open", closed_at=now if happened == "close" else None)
                elif happened in ("draft", "ready"):
                    pr["draft"] = happened == "draft"
                elif happened in ("label", "unlabel"):
                    pr["labels"] = [{"name": "factory-go"}] if happened == "label" else []
                record = busy.comments[number][0]
                sent.append(delivery(busy, "issue_comment", "deleted" if happened == "gone" else "created", issue={"number": number}, comment=dict(record)) if happened in ("comment", "gone")
                            else copying.deepcopy(change(busy, number, {"push": "synchronize", "label": "labeled", "unlabel": "unlabeled"}.get(happened, "edited"))))
                if happened == "gone":
                    record["body"] = ""
            sent += dice.sample(sent, 3)
            dice.shuffle(sent)
            floor.at[0] += 100
            for header, event in sent[:-2]:
                floor.taking.take(header, event, 1, floor.clock())
            folded = feed.fold(held, at, floor.there(), KNOWN)
            listed = lambda answers, n: [row for path in answers if path.startswith("pulls?") for row in of(answers, path) if row["number"] == n]      # noqa: E731
            for n in {100, 103, 106} - folded.needs["changes"]:      # (what is asked is not shown until GitHub has answered)
                for shown, was in zip(listed(folded.answers, n)[:1], listed(held, n)[:1]):
                    for name in ("labels", "body", "auto_merge", "user", "draft"):
                        self.assertTrue((shown[name] or None) == (was[name] or None) or (name == "draft" and shown[name]), (seed, n, name))
                    self.assertEqual(shown["head"]["sha"], was["head"]["sha"], (seed, n))      # another version is always asked about

    def test_a_record_that_passed_goes_and_one_that_did_not_stays_until_github_is_asked(self):
        for number, gone in ((103, True), (104, False)):      # a pass, and findings
            floor = Floor()
            floor.reading()
            record = floor.busy.comments[number][0]
            for action, body in (("edited", "no mark any more"), ("deleted", record["body"])):
                floor.fed_.held.pop("feed", None)
                self.assertTrue(floor.comes(*delivery(floor.busy, "issue_comment", action, issue={"number": number}, comment={**record, "body": body})))      # [S1b]
                folded = floor.folded()
                said = of(folded.answers, f"issues/{number}/comments?per_page=100&page=1")
                self.assertEqual(record["id"] in [one.get("id") for one in said], not gone, (number, action))
                self.assertIn(number, folded.needs["comments"])


class Gone(unittest.TestCase):
    def test_what_is_gone_stays_gone_until_a_whole_reading(self):
        """[S1c] No later delivery brings it back, late, early or the same one again."""
        floor = Floor()
        floor.reading()
        record = dict(floor.busy.comments[103][0])
        path = "issues/103/comments?per_page=100&page=1"
        gone = delivery(floor.busy, "issue_comment", "deleted", issue={"number": 103}, comment=record)
        floor.comes(*gone)
        for again in (delivery(floor.busy, "issue_comment", "created", issue={"number": 103}, comment=record), change(floor.busy, 103, updated_at=floor.when(-5)), gone):
            floor.comes(*again)
            self.assertNotIn(record["id"], [one.get("id") for one in of(floor.folded().answers, path)])
        floor.reading()                                  # GitHub still says it: it was answering from before
        self.assertIn(record["id"], [one.get("id") for one in of(floor.held(), path)])
        self.assertEqual({row["kind"] for row in floor.there().rows}, {"gone"})      # all else was taken out
        self.assertNotIn(record["id"], [one.get("id") for one in of(floor.folded().answers, path)])
        for _ in range(3):
            floor.reading(copied.WHOLE_SECONDS + 1)
        self.assertIn(", whole: ", floor.said[-1])
        self.assertEqual(floor.there().rows, [])

    def test_strangers_comments_are_not_kept_for_it(self):
        floor = Floor()
        floor.reading()
        for n in range(20):
            floor.comes(*delivery(floor.busy, "issue_comment", "deleted", issue={"number": 103}, comment={"id": 50_000 + n, "body": "words"}))
        self.assertEqual(floor.folded().gone, [])
        floor.reading()
        self.assertEqual(floor.there().rows, [])

    def test_a_request_deleted_is_in_no_list(self):
        floor = Floor()
        floor.reading()
        floor.comes(*request(floor.busy, 12, "deleted"))
        floor.comes(*request(floor.busy, 12, updated_at=floor.when(-50)))
        folded = floor.folded()
        self.assertFalse([path for path in folded.answers if path.startswith("issues?") and 12 in [row["number"] for row in of(folded.answers, path)]])
        self.assertIn(12, folded.needs["requests"])


    def test_no_later_word_brings_a_request_back_that_was_deleted(self):
        floor = Floor()
        floor.reading()
        held = floor.held()
        now = floor.when(-60)
        new = {"number": 99, "html_url": f"https://github.com/{mb.SHOP}/issues/99", "body": "", "labels": [], "created_at": now, "updated_at": now}      # opened since the copy: nothing else about it would be asked
        for n, more in ((12, {"updated_at": now}), (99, new)):
            for later_first in (False, True):            # (as they happened, and the other way round)
                floor.fed_.held.clear()
                floor.room.copies.feed.look(1, ACCOUNT, mb.SHOP)
                sent = [request(floor.busy, 12, "deleted", **more), request(floor.busy, 12, **more, title="Back again")]
                for one in reversed(sent) if later_first else sent:
                    floor.comes(*one)
                folded = floor.folded(held)
                self.assertNotIn("Back again", json.dumps(folded.answers), (n, later_first))
                self.assertFalse([path for path in folded.answers if path.startswith("issues?") and n in [row["number"] for row in of(folded.answers, path)]])
                self.assertIn(n, folded.needs["requests"])


class WhatIsAsked(unittest.TestCase):
    def test_a_new_one_with_a_label_or_from_before_the_copy_is_asked(self):
        floor = Floor()
        floor.reading()
        held, now = floor.held(), floor.when(-60)
        for more, asked in (({}, False), ({"labels": [{"name": "factory-go"}]}, True), ({"created_at": mb.at(600)}, True), ({"state": "closed", "closed_at": now}, True)):
            for made, n, kind in ((change(floor.busy, 104, "opened", **{"number": 131, "title": "New one", "html_url": f"https://github.com/{mb.SHOP}/pull/131", "body": "", "labels": [], "created_at": now, "updated_at": now, **more}), 131, "changes"),
                                  (request(floor.busy, 12, "opened", **{"number": 99, "title": "New one", "html_url": f"https://github.com/{mb.SHOP}/issues/99", "body": "", "labels": [], "created_at": now, "updated_at": now, **more}), 99, "requests")):
                floor.fed_.held.clear()
                floor.room.copies.feed.look(1, ACCOUNT, mb.SHOP)
                floor.comes(*made)
                folded = floor.folded(held)
                self.assertEqual((n in folded.needs[kind], "New one" in json.dumps(folded.answers)), (asked or kind == "changes", not asked), (more, kind))      # (whether a new change clashes is always asked)

    def test_equal_times_labels_and_who_cannot_write_are_asked(self):
        """[S1d] [R1] [S2]"""
        floor = Floor()
        floor.reading()
        held, now = floor.held(), floor.when(-60)
        fork = {"head": {"sha": SHA, "ref": "x", "repo": {"full_name": "stranger/shop"}}}
        for what, sent, kind, n in (("the same time", change(floor.busy, 104, title="Other"), "changes", 104), ("a label less", request(floor.busy, 12, "unlabeled", labels=[], updated_at=now), "requests", 12),
                                    ("a label more", request(floor.busy, 12, "labeled", labels=[{"name": "feature"}, {"name": "x"}], updated_at=now), "requests", 12),
                                    ("a stranger's request", request(floor.busy, 12, "opened", number=99, html_url=f"https://github.com/{mb.SHOP}/issues/99", labels=[], user={"login": "stranger", "type": "User", "id": 77},
                                                                     created_at=now, updated_at=now), "requests", 99),
                                    ("a stranger's change", change(floor.busy, 104, "opened", number=131, html_url=f"https://github.com/{mb.SHOP}/pull/131", user={"login": "stranger", "type": "User", "id": 77},
                                                                   created_at=now, updated_at=now, **fork), "changes", 131)):
            floor.fed_.held.clear()
            floor.room.copies.feed.look(1, ACCOUNT, mb.SHOP)
            floor.comes(*sent)
            folded = floor.folded(held)
            self.assertIn(n, folded.needs[kind], what)
            self.assertFalse([path for path in folded.patched if json.dumps(of(folded.answers, path)) != json.dumps(of(held, path))], what)
        # no time, or one that is not one: not a row at all, and asked
        said = feed.rows(*change(floor.busy, 104, updated_at=None))
        self.assertEqual((said.rows, said.needs), ([], {"changes": [104]}))

    def test_an_older_one_says_nothing_new(self):
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104, title="Before", updated_at=mb.at(5000)))
        folded = floor.folded()
        self.assertEqual((folded.patched, folded.needs["changes"]), (set(), set()))


class ItsForm(unittest.TestCase):
    def test_what_a_row_may_change_to_the_letter(self):
        """[S1e]"""
        self.assertEqual(feed.PATCHES, {"change": ("pulls/N", "pulls?", "issues?"), "request": ("issues/N", "issues?"), "tip": ("branches/B",), "merged": ("final commits/SHA",),
                                        "gone": ("issues/N/comments", "issues/comments/ID", "issues/N", "issues?")})
        self.assertEqual(set(feed.FORMS), set(feed.PATCHES))
        allowed = tuple(p.replace("/N/", "/").split("/")[0].split("?")[0] for places in feed.PATCHES.values() for p in places)
        floor = Floor()
        floor.reading()
        floor.at[0] += 90
        for number in (100, 104):
            floor.comes(*change(floor.busy, number, "edited", title="New", updated_at=floor.when()))
        floor.comes(*request(floor.busy, 11, title="New", updated_at=floor.when()))
        floor.comes(*delivery(floor.busy, "push", ref="refs/heads/main", before=SHA, after="b" * 40, commits=[{"id": "b" * 40, "message": "Merge pull request (#100)"}]))
        folded = floor.folded()
        self.assertTrue(folded.patched)
        for path in folded.patched:
            self.assertTrue(path.startswith(allowed) and not path.startswith("commits/"), path)
            self.assertEqual(folded.answers[path][0], "", path)      # and it has no tag of GitHub's
        good = floor.there().rows[0]
        for bad in ({**good, "kind": "status"}, {**good, "kind": ["change"]}, {**good, "more": 1}, {name: v for name, v in good.items() if name != "marks"}):
            self.assertFalse(feed.fits(bad, OF), bad)

    def test_every_field_of_every_row_to_the_letter(self):
        """[ruling 6] From a delivery holding every field there could be."""
        self.assertEqual(self.names(), {
            "change": {"kind", "marks", "value.number", "value.state", "value.title", "value.html_url", "value.created_at", "value.updated_at", "value.closed_at", "value.merged_at", "value.draft",
                       "value.merge_commit_sha", "value.commits", "value.auto_merge", "value.body", "value.labels.name", "value.base.ref", "value.head.sha", "value.head.ref", "value.head.repo.full_name",
                       "value.user.login", "value.user.type", "value.user.id", "value.merged_by.login", "value.merged_by.type", "value.merged_by.id"},
            "request": {"kind", "value.number", "value.state", "value.title", "value.html_url", "value.created_at", "value.updated_at", "value.closed_at", "value.state_reason", "value.body",
                        "value.labels.name", "value.user.login", "value.user.type", "value.user.id"},
            "tip": {"kind", "branch", "before", "after", "at"}, "merged": {"kind", "commits"}, "gone": {"kind", "what", "n", "on"}})

    @staticmethod
    def full(value):
        """The same, with words nobody may see at every place in it."""
        if isinstance(value, dict):
            return {**{name: ItsForm.full(one) for name, one in value.items()}, "email": f"{SECRET}@example.com", "body_text": SECRET, "node_id": SECRET, "patch": SECRET}
        return [ItsForm.full(one) for one in value] if isinstance(value, list) else value

    def names(self):
        busy, found = Busy(), {}
        words = f"{SECRET}\n\nReverts #3\nFixes #10\n<!-- {SECRET} -->\nmore {SECRET}"
        merged = {"body": words, "commits": 4, "additions": 5, "auto_merge": None, "labels": [{"name": "feature", "description": SECRET}], "milestone": {"title": SECRET},
                  "head": {**busy.prs[115]["head"], "label": SECRET, "repo": {"full_name": mb.SHOP, "description": SECRET}}}
        sent = [change(busy, 115, "closed", **merged),
                request(busy, 11, "closed", body=words, state="closed", closed_at=mb.at(1), state_reason="completed"), request(busy, 11, "deleted", body=words),
                delivery(busy, "issue_comment", "edited", issue={"number": 103, "title": SECRET}, comment={"id": 5, "body": words, "user": {"login": SECRET}}, changes={"body": {"from": words}}),
                delivery(busy, "push", None, ref="refs/heads/main", before=SHA, after="b" * 40, pusher={"name": SECRET, "email": f"{SECRET}@example.com"},
                         commits=[{"id": "b" * 40, "message": f"{SECRET} (#100)\n\n{SECRET}", "author": {"name": SECRET, "email": f"{SECRET}@example.com"}, "added": [SECRET]}]),
                delivery(busy, "status", None, sha=SHA, context=SECRET, description=SECRET, state="success", commit={"commit": {"message": SECRET}}),
                delivery(busy, "check_suite", "completed", check_suite={"head_sha": SHA, "head_commit": {"message": SECRET}}),
                delivery(busy, "workflow_run", "completed", workflow_run={"id": 7, "head_sha": SHA, "display_title": SECRET, "head_commit": {"message": SECRET}}),
                delivery(busy, "pull_request_review", "submitted", pull_request={"number": 104, "title": SECRET}, review={"body": SECRET, "state": "approved"})]
        floor = Floor(busy)
        floor.room.copies.feed.look(1, ACCOUNT, mb.SHOP)
        for header, event in sent:
            event = self.full(event)
            event["repository"].update(pushed_at=1_773_000_000)
            self.assertTrue(floor.taking.take(header, event, 1, floor.clock()), header)
        item = floor.fed_.get(feed.key(1)).value
        self.assertNotIn(SECRET, json.dumps(item))
        self.assertNotIn("@", json.dumps(item))
        self.assertEqual(set(item), {"of", "rows", "needs", "told", "missed", "minute", "hour"})
        self.assertEqual(set(self.fed(floor)), {"fed/1", "watched/1", f"counted/{INSTALLATION}", f"account/{ACCOUNT}", "accounts"})
        for row in item["rows"]:
            found.setdefault(row["kind"], set()).update(tc.named({name: v for name, v in row.items() if name not in ("i", "commits")}) | ({"commits"} if "commits" in row else set()))
        self.assertEqual(next(row for row in item["rows"] if row["kind"] == "merged")["commits"], [["b" * 40, "(#100)"]])
        self.assertEqual(item["needs"]["commits"], [[one, i] for one, i in item["needs"]["commits"]])
        self.assertTrue(all(isinstance(n, int) or feed.SHA.fullmatch(n) for pairs in item["needs"].values() for n, _ in pairs))
        return found

    @staticmethod
    def fed(floor):
        return {name.split("|")[-1] for name in floor.fed_.held}

    def test_a_kind_that_is_not_its_header_is_nothing(self):
        busy = Busy()
        header, event = change(busy, 104)
        for wrong in ("issues", "push", "star", "security_advisory", "repository_advisory", ""):      # [S1g] the header is not signed: the body's own shape counts
            self.assertIsNone(feed.rows(wrong, event))
        for more in ({"issue": {"number": 1}}, {"comment": {}}, {"pull_request": None}, {"repository": None}, {"repository": {"full_name": SECRET}}):
            self.assertIsNone(feed.rows(header, {**event, **more}), more)
        self.assertEqual(set(feed.HEADERS) | {"repository"}, set(github_events.EVENTS))

    def test_a_link_must_be_the_thing_itself(self):
        said = feed.rows(*change(Busy(), 104, html_url="https://elsewhere.example/x"))
        self.assertEqual((said.rows, said.needs), ([], {"changes": [104]}))


class InAnyOrder(unittest.TestCase):
    def test_late_twice_and_out_of_order_end_as_a_whole_reading_does(self):
        """[S7] A morning of deliveries, in any order: what is folded is what GitHub says, or is asked."""
        for seed in range(8):
            dice, floor = random.Random(seed), Floor()
            floor.reading()
            floor.at[0] += 90
            before, at = floor.held(), floor.table.get(tc.KEY).value["at"]
            sent = []
            for k in range(6):
                number = dice.choice((100, 104, 107))
                floor.at[0] += 3
                floor.busy.prs[number].update(title=f"Title {k}", updated_at=floor.when())
                sent.append(change(floor.busy, number))
                floor.busy.issues[11].update(title=f"Request {k}", updated_at=floor.when())
                sent.append(request(floor.busy, 11))
            opens(floor)
            sent += [change(floor.busy, 130, "opened"), dice.choice(sent)]
            dice.shuffle(sent)
            for one in sent:
                floor.taking.take(*one, 1, floor.clock())
            folded = feed.fold(before, at, floor.there(), KNOWN)
            twice = feed.fold(folded.answers, at, floor.there(), KNOWN)
            self.assertEqual({p: of(twice.answers, p) for p in folded.patched & set(twice.answers)}, {p: of(folded.answers, p) for p in folded.patched & set(twice.answers)}, seed)
            floor.reading(copied.WHOLE_SECONDS + 1)
            floor.reading(copied.WHOLE_SECONDS + 1)      # whole
            real = floor.held()
            for path in folded.patched:
                if path in real and path.startswith(("pulls?state=open", "issues?")):
                    asked = folded.needs["changes"] | folded.needs["requests"]
                    ours, theirs = ({row["number"]: row["title"] for row in of(which, path) if row["number"] not in asked} for which in (folded.answers, real))
                    self.assertEqual(ours, {n: t for n, t in theirs.items() if n not in asked}, (seed, path))

    def test_one_a_day_old_sent_again_changes_nothing(self):
        floor = Floor()
        floor.reading()
        old = change(floor.busy, 104)
        floor.busy.prs[104].update(title="Newer", updated_at=floor.when(-30))
        floor.reading(86_400)
        floor.reading(5)
        floor.comes(*old)
        self.assertNotIn(104, [row["number"] for path in floor.folded().patched if path.startswith("pulls?") for row in of(floor.folded().answers, path) if row["title"] != "Newer"])
        self.assertEqual(floor.folded().patched, set())

    def test_the_lists_filters_are_githubs(self):
        """[S6] Each list's test, on made-up answers: a thing is in the list the feed makes exactly when GitHub's own has it."""
        rows = [{"number": n, "state": "open" if n % 2 else "closed", "labels": [{"name": name} for name in ("Feature", "bin")[:n % 3]], "user": {"login": ("Bob", "alice")[n % 2]}, "created_at": mb.at(n), "updated_at": mb.at(100 - n)}
                for n in range(1, 13)]

        def github(q):                                   # as GitHub's own words for the question say
            found = [r for r in rows if q.get("state", "open") in ("all", r["state"])]
            for name in filter(None, q.get("labels", "").split(",")):
                found = [r for r in found if name.lower() in [one["name"].lower() for one in r["labels"]]]
            if "creator" in q:
                found = [r for r in found if r["user"]["login"].lower() == q["creator"].lower()]
            if "since" in q:
                found = [r for r in found if r["updated_at"] >= q["since"]]
            return [r["number"] for r in sorted(found, key=lambda r: (r[q.get("sort", "created") + "_at"], r["number"]), reverse=True)]
        asked = [{"state": state, "sort": sort, "direction": "desc", "per_page": "100"} for state in ("open", "closed", "all") for sort in ("created", "updated")]
        asked += [{"state": "all", "per_page": "100", **more} for more in ({"labels": "feature"}, {"labels": "feature,bin"}, {"creator": "bob"}, {"since": mb.at(94)})]
        for q in asked:
            path = "issues?" + "&".join(f"{k}={v}" for k, v in q.items())
            one = feed.Listed(path)
            self.assertEqual([r["number"] for r in sorted(filter(one.holds, rows), key=one.order, reverse=True)], github(q), path)
        floor = Floor()                                  # every list the floor does ask is one of those known, or is asked of GitHub again
        floor.reading()
        for path in floor.held():
            if path.startswith(("pulls?", "issues?")):
                feed.Listed(path)
        for bad in ("issues?state=open&assignee=bob", "pulls?state=open&direction=asc", "issues?state=open&state=closed", "issues?per_page=1000"):
            self.assertRaises(ValueError, feed.Listed, bad)


class Floods(unittest.TestCase):
    def setUp(self):
        self.at = [1_800_000_000.0]
        self.busy, self.log = Busy(), []
        self.table = store.Memory(lambda: self.at[0])
        self.table.put(feed.watched(1), {"at": self.at[0]})
        self.table.put(feed.watched(2), {"at": self.at[0]})
        self.taking = feed.Taking(self.table, (INSTALLATION,), (ACCOUNT,), self.log.append)

    def send(self, n=1, number=1, header="issues", **more):
        sent = request(self.busy, 11, **more) if header == "issues" else delivery(self.busy, header, **more)
        return sum(self.taking.take(*sent, number, self.at[0]) for _ in range(n))

    def test_the_minutes_the_hours_and_the_installations_share(self):
        """[S7]"""
        self.assertEqual((feed.A_MINUTE, feed.AN_HOUR, feed.FOR_ONE), (60, 600, 3000))
        with mock.patch.multiple(feed, A_MINUTE=6, AN_HOUR=60, FOR_ONE=220):              # a tenth, and less, of each: the same counting
            self.assertEqual(self.send(10), 6)
            self.assertEqual(self.send(1, number=2), 1)  # another project is not held up by it
            kept = 6
            for _ in range(20):
                self.at[0] += 60
                kept += self.send(10)
            self.assertEqual(kept, 60)
            taken = self.table.get(f"counted/{INSTALLATION}").value["taken"]
            self.assertEqual(sum(n for _, n in taken) - self.taking.held[INSTALLATION][0], 211)
            self.log.clear()
            self.assertEqual(self.send(20, number=2), 6)
            self.at[0] += 60
            self.assertEqual(self.send(20, number=2), 0)
            self.assertIn(f"feed: request: {feed.INSTALLATION}", self.log)
            self.at[0] += 3600 + feed.HOLD + 60
            self.assertEqual(self.send(1, number=2), 1)

    def test_the_installations_share_is_one_for_every_copy_of_the_receiver_in_any_hour(self):
        """[R3] Played: up to six copies at once, some ending with what they took unused, a hundred repositories, three hours."""
        sure, sent = random.Random(5), []
        with mock.patch.multiple(feed, FOR_ONE=300), mock.patch.object(feed, "leave", lambda *a: sent.append(self.at[0]) or feed.KEPT):
            new = lambda: feed.Taking(self.table, (INSTALLATION,), (ACCOUNT,), lambda line: None)      # noqa: E731
            copies = [new() for _ in range(6)]
            for turn in range(3600):
                at = sure.randrange(6)
                for _ in range(sure.randrange(1, 4)):
                    copies[at].take(*request(self.busy, 11), sure.randrange(1, 100), self.at[0])
                if turn % 200 == 199:
                    copies[at] = new()
                self.at[0] += 3
        dearest = max(sum(1 for t in sent if since <= t < since + 3600) for since in sorted(set(sent)))
        self.assertLessEqual(dearest, 300)
        self.assertGreater(dearest, 300 - 6 * feed.BLOCK)      # (at most a block a copy lies unused)

    def test_a_quiet_installation_is_not_held_to_what_was_taken_and_not_used(self):
        for _ in range(300):                             # one delivery in 61 seconds, for five hours
            self.at[0] += 61
            self.assertTrue(self.taking._share(INSTALLATION, self.at[0]))
        self.assertLessEqual(sum(n for _, n in self.table.get(f"counted/{INSTALLATION}").value["taken"]), 60 + feed.BLOCK)

    def test_two_copies_that_take_at_the_same_moment_are_both_counted(self):
        other = feed.Taking(self.table, (INSTALLATION,), (ACCOUNT,), self.log.append)
        for step in ("put_new", "put_if"):
            real, once = getattr(self.table, step), [True]

            def meanwhile(name, *a, real=real, once=once, **k):
                if once and name.startswith("counted/"):
                    once.clear()
                    self.assertTrue(other._share(INSTALLATION, self.at[0]))
                return real(name, *a, **k)
            before = sum(n for _, n in (self.table.get(f"counted/{INSTALLATION}") or store.Item({"taken": []}, None, None)).value["taken"])
            with mock.patch.object(self.table, step, meanwhile):
                self.assertTrue(self.taking._share(INSTALLATION, self.at[0]))
            self.assertEqual((once, sum(n for _, n in self.table.get(f"counted/{INSTALLATION}").value["taken"]) - before), ([], 2 * feed.BLOCK - (2 * (feed.BLOCK - 1) if step == "put_if" else 0)))
            self.at[0] += feed.HOLD

    def test_what_goes_back_goes_back_once_even_when_the_write_was_made_and_not_answered(self):
        self.taking._share(INSTALLATION, self.at[0])
        self.at[0] += feed.HOLD
        real = self.table.put_if

        def lost(*a, **k):
            real(*a, **k)
            raise store.Unreachable("made up")
        with mock.patch.object(self.table, "put_if", lost):
            self.assertRaises(store.Unreachable, self.taking._share, INSTALLATION, self.at[0])
        self.taking._share(INSTALLATION, self.at[0])
        self.assertEqual(sum(n for _, n in self.table.get(f"counted/{INSTALLATION}").value["taken"]), 1 + 2 * feed.BLOCK)

    def test_when_it_cannot_be_counted_nothing_is_kept_and_a_flood_past_it_asks_the_table_once_a_minute(self):
        with mock.patch.object(self.table, "get", side_effect=store.Unreachable("made up")):
            self.assertEqual((self.send(), self.log), (0, [f"feed: request: {feed.DOWN}"]))
        self.assertFalse(self.table.there(feed.key(1)))
        self.table.put(f"counted/{INSTALLATION}", {"taken": [["x", 1], [int(self.at[0] // 60), feed.FOR_ONE], 7]})      # (what is not of its form is not counted)
        asked = []
        real = self.table.get
        with mock.patch.object(self.table, "get", lambda name: asked.append(name) or real(name)):
            self.assertEqual((self.send(40), asked), (0, [f"counted/{INSTALLATION}"]))
        self.assertEqual(self.table.held[f"counted/{INSTALLATION}"]["until"], self.at[0] + 7200)

    def test_what_is_past_the_limit_is_paid_for_at_most_once_in_ten_minutes(self):
        self.send(100)
        real, written = self.table._write, []
        with mock.patch.object(self.table, "_write", lambda name, *a: written.append(name) or real(name, *a)):
            self.assertEqual(self.send(500), 0)
        self.assertEqual(written, [f"counted/{INSTALLATION}"] * (500 // feed.BLOCK))      # nothing of the project's; and the installation's share, once in so many
        self.assertIsNotNone(self.table.get(feed.key(1)).value["missed"])

    def test_nothing_is_made_of_one_that_is_not_kept(self):
        """Its lists and its share are looked at first."""
        event = change(Busy(), 104)
        with mock.patch.object(feed, "rows", side_effect=AssertionError("made")):
            for taking in (feed.Taking(self.table, (5,), (ACCOUNT,), self.log.append), feed.Taking(self.table, (INSTALLATION,), (5,), self.log.append)):
                self.assertFalse(taking.take(*event, 1, 1000.0))
            with mock.patch.object(feed, "FOR_ONE", 0):
                self.assertFalse(self.taking.take(*event, 1, 1000.0))
        self.assertEqual(self.log[-3:], [f"feed: change: {feed.NOT_LISTED}"] * 2 + [f"feed: change: {feed.INSTALLATION}"])

    def test_two_million_bytes_of_anything_are_done_with_at_once(self):
        """Bodies made to be slow to look through: as long as a delivery may be, and as long as GitHub lets one be written."""
        busy, most = Busy(), (0.0, "")
        fillers = ("closes" + " " * 100, "closes ", " ", "\n", "\r\n", "<!--", "<!--" + " " * 50, "closes #1 ", "Reverts a", "a/", "<!-- factory-release-hold line=", "<!-- factory-lessons ", "<!-- x -->\n",
                   "<!-- factory-release-went-wrong line=a kind=", "\u2028")
        for size in (feed.BODY, 2_000_000):
            for filler in (*fillers, "closes" + " " * size):
                body = (filler * (size // len(filler) + 1))[:size]
                for header, event in (change(busy, 104, body=body), request(busy, 11, body=body), delivery(busy, "push", ref="refs/heads/main", before=SHA, after=SHA, commits=[{"id": SHA, "message": body}])):
                    began = time.process_time()
                    feed.rows(header, event)
                    most = max(most, (time.process_time() - began, f"{header} {size} {filler[:40]!r}"))
        self.assertLess(most[0], 0.25, most)             # (milliseconds here; a shared machine may be many times slower)
        for made, n, what in ((change, 104, "changes"), (request, 11, "requests")):
            said = feed.rows(*made(busy, n, body="x" * (feed.BODY + 1)))
            self.assertEqual((said.rows, said.needs), ([], {what: [n]}))

    def test_a_full_one_is_never_emptied(self):
        most, held = 0, 0
        for minute in range(9):
            for n in range(60):
                self.send(title=f"{minute}-{n} " + "x" * 200, labels=[{"name": "y" * 100}] * 10)
            item = self.table.get(feed.key(1)).value
            self.assertGreaterEqual(len(item["rows"]), held)
            most, held = max(most, len(json.dumps(item))), len(item["rows"])
            self.at[0] += 61
        self.assertLessEqual(most, feed.LARGEST + 100)
        self.assertGreater(held, 10)
        self.assertIn(f"feed: request: {feed.FULL}", self.log)
        self.table.held.pop("fed/1")
        for n in range(feed.MOST + 50):                  # numbers alone
            self.at[0] += 7
            self.send(header="status", sha=f"{n:040x}", context="x")
        self.assertEqual(len(self.table.get(feed.key(1)).value["needs"]["commits"]), feed.MOST)

    def test_a_flood_makes_no_reading_whole_that_was_not(self):
        """[S7] Everything is asked no more often with it than without."""
        def wholes(flooded):
            floor, asked = Floor() if flooded else tc.Floor(), []
            for n in range(24):
                if flooded:
                    for k in range(30):
                        floor.taking.take(*request(floor.busy, 11, title=f"{n} {k} " + "x" * 200, updated_at=floor.when()), 1, floor.clock())
                floor.told(changes=[11])
                with mock.patch.object(copied.Reading, "look_whole", autospec=True, side_effect=copied.Reading.look_whole) as whole:
                    floor.reading()
                asked.append(whole.call_count)
            return asked
        self.assertEqual(wholes(True), wholes(False))


class Hostile(unittest.TestCase):
    def test_a_feed_that_is_not_one_is_none_and_never_an_error(self):
        """[S7]"""
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104, title="New", updated_at=floor.when(-60)))
        good = json.loads(json.dumps(floor.fed_.get(feed.key(1)).value))
        item = store.Item
        for bad in (None, [], {}, {"of": OF}, {**good, "of": ["other/shop", False]}, {**good, "of": [mb.SHOP, True]}, {**good, "rows": {}}, {**good, "needs": []}, {**good, "told": None},
                    {**good, "rows": good["rows"] * 200}):
            for spoil in (bad,):
                with mock.patch.object(floor.fed_, "get", lambda name, bad=spoil: item(bad if name.startswith("fed/") else {"at": floor.clock()}, None, 1)):
                    floor.said.clear()
                    report = floor.reading()[0]
                    self.assertFalse([line for line in floor.said if "could not" in line], (bad, floor.said))
                    self.assertTrue(report["as_of"])
        row = good["rows"][0]
        for name, value in (("i", 0), ("i", int((floor.clock() + 1000) * 1e6)), ("i", "1"), ("marks", SECRET), ("marks", None and 1)):
            spoiled = {**good, "rows": [{**row, name: value}]}
            self.assertEqual(len(feed.parsed(spoiled, floor.clock()).rows), int(value is None and name == "marks"), (name, value))
        for name, value in (("title", "x" * 300), ("title", ["x"]), ("updated_at", "yesterday"), ("updated_at", "2026-03-10T12:20:00Z\n"), ("state", "merged"), ("body", SECRET), ("html_url", "javascript:alert(1)"),
                            ("user", {"login": "a b", "type": "User", "id": 1}), ("number", True), ("labels", [{"name": "x"}] * 21), ("merged_at", "2026-03-10T12:20:00Z")):
            self.assertEqual(feed.parsed({**good, "rows": [{**row, "value": {**row["value"], name: value}}]}, floor.clock()).rows, [], name)

    def test_a_table_that_cannot_be_asked_leaves_the_reading_as_it_was(self):
        for how in ({"side_effect": store.Unreachable("made up")}, {"side_effect": RuntimeError(SECRET)}):
            floor = Floor()
            with mock.patch.object(floor.fed_, "get", **how):
                self.assertTrue(floor.reading()[0]["as_of"])
            self.assertEqual(len(floor.said), 1)
            self.assertRegex(floor.said[0], r"^Feed: could not be read \(\w+\)\.$")
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104))
        with mock.patch.object(feed, "fold", side_effect=RuntimeError(SECRET)):
            self.assertTrue(floor.reading()[0]["as_of"])
        self.assertEqual(floor.said, ["Feed of 1: could not be compared (RuntimeError)."])

    def test_a_lost_trim_drops_nothing_that_was_not_folded(self):
        """[S7] What comes while a reading is made stays; so does everything when it cannot be taken out."""
        floor = Floor()
        floor.reading()
        side = floor.room.copies.feed
        floor.comes(*change(floor.busy, 104, title="One", updated_at=floor.when(-60)))
        seen = side.read(1, OF)
        floor.comes(*change(floor.busy, 107, title="Two", updated_at=floor.when(-60)))
        floor.comes(*delivery(floor.busy, "status", None, sha=SHA, context="x"))
        with mock.patch.object(floor.fed_, "put_if", return_value=None):
            self.assertFalse(side.taken(seen))
        self.assertEqual(len(floor.there().rows), 2)
        self.assertTrue(side.taken(seen))
        self.assertEqual([row["value"]["number"] for row in floor.there().rows], [107])
        self.assertEqual({what: [n for n, _ in pairs] for what, pairs in floor.there().needs.items()}, {"commits": [SHA]})
        self.assertEqual(floor.there().told, {"change": 1, "status": 1})
        self.assertTrue(side.taken(seen))                # twice is once
        self.assertEqual(len(floor.there().rows), 1)

    def test_rows_stay_when_the_copy_could_not_be_written(self):
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104, title="One", updated_at=floor.when(-60)))
        with mock.patch.object(floor.table, "put", side_effect=store.Unreachable("made up")):
            floor.busy.prs[104].update(title="One", updated_at=floor.when(-60))
            floor.reading()
        self.assertEqual(len(floor.there().rows), 1)


class Receiver(ev.Endpoint):
    """The made-up receiver of tests/test_github_events.py, with the feed on."""

    def __init__(self, installations=(ev.OURS,), accounts=(ACCOUNT,), keeping=True):
        super().__init__()
        self.fed = store.Memory(lambda: self.at[0])
        self.fed.put(feed.watched(ev.NUMBER), {"at": self.at[0]})
        self.door.feeding = feed.Taking(self.fed, installations, accounts, self.said.append, keeping)
        self.copies = store.Memory(lambda: self.at[0])
        self.copies.put(copied.key(ev.NUMBER), {})
        self.door.forget, self.door.sleep = lambda numbers: copied.wipe(self.copies, numbers), lambda seconds: None
        self.n = 0

    def comes(self, header, event, number=ev.NUMBER, shop=ev.SHOP, installation=ev.OURS):
        self.n += 1
        body = json.dumps({**event, "installation": {"id": installation}, "repository": {**event["repository"], "id": number, "full_name": shop}} if "repository" in event else event).encode()
        return self.door.take("POST", ev.headers_for(header, body, n=self.n), body)

    def there(self):
        """What the feed's table holds of a repository. (Beside it: how much of the installation's hour is taken, and which projects each account has here.)"""
        return sorted(name for name in self.fed.held if not name.startswith(("counted/", "account")))


class AtTheDoor(unittest.TestCase):
    def setUp(self):
        self.busy = Busy()

    def test_only_what_is_on_every_list_is_kept(self):
        """[S2] [ruling 9]"""
        both = [f"fed/{ev.NUMBER}", f"watched/{ev.NUMBER}"]
        floor = Receiver()
        self.assertEqual((floor.comes(*change(self.busy, 104)), floor.there()), (202, both))
        for floor, more in ((Receiver(installations=(5,)), {}), (Receiver(accounts=(5,)), {}), (Receiver(installations=()), {}), (Receiver(accounts=()), {}), (Receiver(keeping=False), {}),
                            (Receiver(), {"number": 5}), (Receiver(), {"shop": "other/shop"}), (Receiver(), {"installation": ev.THEIRS})):
            floor.comes(*change(self.busy, 104), **more)
            self.assertEqual(floor.there(), both[1:], (more, floor.said))
        for header in ("star", "security_advisory", "repository_advisory", "discussion", "member"):
            floor = Receiver()
            floor.comes(header, change(self.busy, 104)[1])
            self.assertEqual((floor.there(), floor.kept()), (both[1:], {}), header)
        floor = Receiver()                               # nobody has looked within the ceiling
        floor.at[0] += feed.DAYS * 86_400
        floor.comes(*change(self.busy, 104))
        self.assertEqual((floor.fed.get(feed.key(ev.NUMBER)), floor.said[0]), (None, f"feed: change: {feed.UNWATCHED}"))

    def test_the_marks_are_what_they_were(self):
        for header, sent in (change(self.busy, 104), request(self.busy, 11), delivery(self.busy, "issue_comment", "created", issue={"number": 7}, comment={"id": 1, "body": "<!-- x -->"})):
            plain, floor = Receiver(), Receiver()
            plain.door.feeding = None
            for one in (plain, floor):
                self.assertEqual(one.comes(header, sent), 202)
            self.assertEqual(plain.kept(), floor.kept())
            floor = Receiver()
            with mock.patch.object(floor.fed, "get", side_effect=store.Unreachable("made up")):
                self.assertEqual(floor.comes(header, sent), 202)      # and when the feed cannot be written, still
            self.assertEqual((plain.kept(), floor.said), (floor.kept(), [f"feed: {feed.HEADERS[header]}: {feed.DOWN}", github_events.NOT_TIDY, github_events.KEPT]))

    def test_a_comment_edited_with_no_mark_left_is_told_to_the_feed_alone(self):
        """[S1b] It may have been one of the factory's records. It asks for no reading, as before."""
        for action, kept in (("edited", True), ("deleted", True), ("created", False)):
            floor = Receiver()
            floor.comes(*delivery(self.busy, "issue_comment", action, issue={"number": 7}, comment={"id": 5, "body": "words"}))
            self.assertEqual(f"fed/{ev.NUMBER}" in floor.there(), kept)
            self.assertEqual({name.split("/")[0] for name in floor.kept()}, {"seen"} if kept else set())
        floor = Receiver(accounts=(5,))
        floor.comes(*delivery(self.busy, "issue_comment", "edited", issue={"number": 7}, comment={"id": 5, "body": "words"}))
        self.assertEqual((floor.kept(), floor.said), ({}, [github_events.NO_USE]))

    def test_the_log_holds_kinds_and_numbers_only(self):
        """[ruling 8]"""
        floor = Receiver()
        for sent in (change(self.busy, 104, title=SECRET, body=SECRET), request(self.busy, 11, title=SECRET), delivery(self.busy, "issue_comment", "edited", issue={"number": 7}, comment={"id": 5, "body": SECRET}),
                     delivery(self.busy, "status", None, sha=SHA, context=SECRET), change(self.busy, 104, title=SECRET * 100)):
            floor.comes(*sent)
        floor.at[0] += 1
        with mock.patch.object(floor.fed, "get", side_effect=store.Unreachable(SECRET)):
            floor.comes(*change(self.busy, 104))
        for line in [line for line in floor.said if line not in github_events.WORDS]:
            self.assertRegex(line, rf"^feed: ({'|'.join(feed.KINDS)}): ({'|'.join(feed.WORDS)})( \(\d+ rows, \d+ numbers\))?( [0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}})?$")
        self.assertEqual(len(floor.said), 12)
        floor = Floor()                                  # and the floor's own line
        floor.reading()
        floor.comes(*change(floor.busy, 104, title=SECRET, updated_at=floor.when(-60)))
        floor.reading()
        self.assertEqual(len(floor.said), 1)
        words = {"Feed", "of", "whole", "part", "told", "rows", "missed", "better", *feed.KINDS, *feed.OUTCOMES, "other", *(name for _, name in feed.PLACES)}
        self.assertEqual(set("".join(c if c.isalpha() else " " for c in floor.said[0]).split()) - words, set())

    def test_githubs_id_ends_the_line_of_a_delivery_that_was_kept_or_that_failed(self):
        """[M7] So that a person can find it on the App's page. In no other line, and of no other shape."""
        floor = Receiver()
        floor.comes(*change(self.busy, 104))
        self.assertRegex(floor.said[0], rf"^feed: change: kept, begun afresh \(1 rows, \d numbers\) {ev.guid(1)}$")
        self.assertEqual(floor.said[1:], [github_events.KEPT])
        with mock.patch.object(floor.fed, "get", side_effect=store.Unreachable(SECRET)):
            floor.comes(*change(self.busy, 104))
        self.assertEqual(floor.said[2:], [f"feed: change: {feed.DOWN}", github_events.KEPT])
        with mock.patch.object(floor.marks, "get", side_effect=store.Unreachable(SECRET)):      # GitHub is answered 503, and shows it as one that failed
            self.assertEqual(floor.comes(*change(self.busy, 104)), 503)
        self.assertEqual(floor.said[4:], [f"{github_events.NOT_KEPT} {ev.guid(3)}"])
        for other in (Receiver(accounts=(5,)), Receiver(keeping=False)):      # whose feed it is not
            other.comes(*change(self.busy, 104))
            with mock.patch.object(other.marks, "get", side_effect=store.Unreachable(SECRET)):
                other.comes(*change(self.busy, 104))
            self.assertFalse([line for line in other.said if re.search(feed.DELIVERY.pattern, line)], other.said)
        whole = "0123abcd-4567-89ab-cdef-0123456789ab"
        self.assertEqual([feed.Taking.named(one) for one in (whole, whole.upper())], [" " + whole] * 2)
        for wrong in (None, 5, "", SECRET, whole[:-1], whole + "0", whole + "\n", " " + whole, whole.replace("-", ""), whole.replace("a", "g"), whole.replace("0", "\u0660"), f"{whole} {whole}", whole.replace("4567-89ab", "456789-ab")):
            self.assertEqual(feed.Taking.named(wrong), "", wrong)

    def test_the_line_says_when_nothing_of_the_project_was_there_before(self):
        """[M10] And then, and only then or past a share, the floor's line says that something may be missing."""
        floor, key = Receiver(), feed.key(ev.NUMBER)
        word = lambda: next(line for line in reversed(floor.said) if line.startswith("feed: ")).split(": ")[2].split(" (")[0]      # noqa: E731
        missed = lambda: floor.fed.get(key).value["missed"]      # noqa: E731
        steps = [("the first", lambda: None, feed.AFRESH), ("the next", lambda: None, feed.KEPT), ("the item is gone", lambda: floor.fed.delete(key), feed.AFRESH), ("the next again", lambda: None, feed.KEPT),
                 ("another name", lambda: floor.fed.put(key, {**floor.fed.get(key).value, "of": ["example/other", False]}), feed.AFRESH),
                 ("other people see it", lambda: floor.fed.put(key, {**floor.fed.get(key).value, "of": [ev.SHOP, True]}), feed.AFRESH), ("it cannot be read", lambda: floor.fed.put(key, {"of": 5}), feed.AFRESH)]
        for name, happens, said in steps:
            with self.subTest(name):
                happens()
                if said == feed.KEPT:                    # (as a reading leaves it, which has taken out what it compared)
                    floor.fed.put(key, {**floor.fed.get(key).value, "missed": None})
                self.assertEqual(floor.comes(*change(self.busy, 104)), 202)
                self.assertEqual((word(), missed() is not None), (said, said == feed.AFRESH))
                self.assertRegex(next(line for line in reversed(floor.said) if line.startswith("feed: ")), r" [0-9a-f-]{36}$")
        with mock.patch.object(feed, "A_MINUTE", 1):     # past a share: that word, and no other, says why
            floor.comes(*change(self.busy, 104))
            self.assertEqual((word(), missed() is not None), (feed.MINUTE, True))
            floor.fed.put(key, {**floor.fed.get(key).value, "of": ["example/other", False]})      # both at once: nothing of it is there, and its share is used up. The share's word says why this one is not kept
            floor.comes(*change(self.busy, 104))
            self.assertEqual((word(), missed() is not None, floor.fed.get(key).value["rows"]), (feed.MINUTE, True, []))

    def test_when_the_app_or_the_repository_is_taken_away_it_all_goes_at_once(self):
        """[R1] [R4] By the receiver itself, with the feed on or off."""
        for keeping in (True, False):
            for name, what, moved in ev.MARKS:
                floor = Receiver()
                floor.comes(*change(self.busy, 104))
                floor.door.feeding.keeping = keeping
                floor.n += 1
                gone = name.startswith("installation") or (name, what["action"]) in (("repository", "transferred"), ("repository", "deleted"))
                self.assertEqual(floor.send(name, what, n=floor.n), 202)
                self.assertEqual((floor.there() == [], not floor.copies.held), (gone, gone), (name, what["action"]))      # its stored copy too
                if gone:                                 # and nothing that comes late begins it again
                    floor.comes(*change(self.busy, 104, title="Late"))
                    self.assertEqual(floor.there(), [])
        floor = Receiver()
        floor.comes(*change(self.busy, 104))
        with mock.patch.object(floor.fed, "delete", side_effect=store.Unreachable("made up")):
            self.assertEqual(floor.send(*ev.MARKS[-1][:2], n=9), 503)
        self.assertIn(f"moved/{ev.NUMBER}", floor.kept())      # that who may see it changed is said all the same
        self.assertFalse(floor.copies.held)              # and its copy went, whatever became of the feed
        floor.copies.put(copied.key(ev.NUMBER), {})
        with mock.patch.object(floor.copies, "wipe", side_effect=store.Unreachable("made up")):
            self.assertEqual(floor.send(*ev.MARKS[-1][:2], n=9), 503)      # and the other way round
        self.assertFalse(floor.there())
        self.assertEqual((floor.send(*ev.MARKS[-1][:2], n=9), floor.there()), (202, []))      # sent again, it is taken whole

    def test_everything_a_delivery_says_was_taken_away_goes_however_many(self):
        """The hundred are of the marks only. What is not there, or not served, is no reason to leave another."""
        for name, action, key in (("installation", "deleted", "repositories"), ("installation", "suspend", "repositories"), ("installation_repositories", "removed", "repositories_removed")):
            for shop in (ev.SHOP, "example/not-served"):
                floor = Receiver()
                many = [ev.NUMBER, *range(1000, 1350)]
                for n in many:
                    floor.fed.put(feed.key(n), {"rows": []}), floor.fed.put(feed.watched(n), {"at": 1})
                what = {"action": action, "installation": {"id": ev.OURS}, key: [*({"id": n, "full_name": shop if n == ev.NUMBER else f"example/r{n}"} for n in many), None, {"id": "7"}, {"id": True}]}
                real, slow = floor.fed.delete, [True]

                def refuses(name, *a, real=real, slow=slow, **k):
                    if name == feed.key(1200) and slow:
                        raise store.Unreachable("made up")
                    return real(name, *a, **k)
                with mock.patch.object(floor.fed, "delete", refuses):
                    self.assertEqual(floor.send(name, what), 503)      # not all went: it counts as not having come
                    self.assertNotIn(f"seen/{ev.guid()}", floor.kept())
                    slow.clear()
                    self.assertEqual((floor.send(name, what), floor.there()), (202, []), (name, action, shop))

    def test_one_taken_away_between_the_reading_and_the_writing_is_not_left_behind(self):
        """`remove` played in between, at every step `leave` takes."""
        said = feed.rows(*change(self.busy, 104))
        for step in ("get", "put_new", "put_if"):
            for before in (True, False):
                table = store.Memory(lambda: 1000.0)
                table.put(feed.watched(1), {"at": 900.0})
                if step == "put_if":
                    feed.leave(table, 1, said, 1000.0)
                real, once = getattr(table, step), [True]

                def meanwhile(*a, real=real, once=once, table=table, step=step, before=before, **k):
                    now = once and (step != "get" or a[0] == feed.key(1))
                    if now:
                        once.clear()
                    if now and before:
                        feed.remove(table, 1)
                    got = real(*a, **k)
                    if now and not before:
                        feed.remove(table, 1)
                    return got
                with mock.patch.object(table, step, meanwhile):
                    self.assertEqual(feed.leave(table, 1, said, 1000.0), feed.UNWATCHED, (step, before))
                self.assertEqual((sorted(table.held), once), ([], []), (step, before))
        table = store.Memory(lambda: 1000.0)             # and the other way round: a delivery that comes in the middle of the removing
        table.put(feed.watched(1), {"at": 900.0})
        real = table.delete

        def delete(name):
            real(name)
            self.assertEqual(feed.leave(table, 1, said, 1000.0), feed.UNWATCHED)
        with mock.patch.object(table, "delete", delete):
            feed.remove(table, 1)
        self.assertEqual(sorted(table.held), [])

    def test_a_body_of_another_kind_is_never_taken_for_one_that_takes_something_away(self):
        """GitHub signs the body alone, so whoever has one of its deliveries can send it under any event's name. Each body here is
        signed with the secret, and where its kind has an action it is the one that would take something away (an issue is `deleted` and `transferred` too)."""
        busy, repo = self.busy, {"id": ev.NUMBER, "full_name": ev.SHOP, "private": True}
        bodies = [change(busy, 104)[1], request(busy, 11)[1], delivery(busy, "issue_comment", "deleted", issue={"number": 104}, comment={"id": 9, "body": "words"})[1],
                  delivery(busy, "push", None, ref="refs/heads/main", before=SHA, after=SHA, commits=[])[1], delivery(busy, "status", None, sha=SHA, context="x", state="success")[1],
                  delivery(busy, "check_suite", check_suite={"head_sha": SHA})[1], delivery(busy, "workflow_run", workflow_run={"id": 1, "head_sha": SHA})[1],
                  delivery(busy, "release", release={"id": 1})[1], delivery(busy, "label", label={"id": 1})[1], delivery(busy, "member", member={"id": 1})[1], delivery(busy, "star", starred_at=None)[1],
                  ev.MARKS[-1][1], {**ev.event(repository=None), "repositories_added": ev.repos((ev.SHOP, ev.NUMBER)), "repositories_removed": []}, ev.MARKS[-3][1]]
        tried = 0
        for body in bodies:
            for name, actions in github_events.GONE.items():
                for action in actions:
                    if body in (ev.MARKS[-1][1], ev.MARKS[-3][1]) and "repositories_removed" in body and name == "installation_repositories" or "repositories" in body and name == "installation":
                        continue                         # (that one is of its kind)
                    floor = Receiver()
                    floor.comes(*change(busy, 104))
                    self.assertEqual(floor.comes(name, {**body, **({"action": action} if body.get("action") else {}), **({"repository": repo} if "repository" in body else {})}), 202)
                    self.assertTrue(floor.copies.held and floor.there(), (name, action, sorted(body)))
                    tried += 1
        self.assertGreater(tried, 60)
        for name, body, _ in ev.MARKS[-4:]:              # and GitHub's own go on being taken, with a word more than there is today
            floor = Receiver()
            floor.comes(*change(busy, 104))
            floor.comes(name, {**body, "organization": {"id": 1}, "enterprise": {"id": 2}, "something_new": "a word"})
            self.assertFalse(floor.copies.held or floor.there(), (name, body["action"]))

    def test_only_what_the_record_lets_be_shown_is_kept(self):
        """The door's own rule (served.serves_as), by what the delivery says of the repository."""
        both = [f"fed/{ev.NUMBER}", f"watched/{ev.NUMBER}"]

        def sent(show, private, header="pull_request", action="edited", **more):
            floor = Receiver()
            floor.records.put(served.key(ev.SHOP), served.record(ev.SHOP, ev.NUMBER, show, False, None))
            floor.fed.put(feed.key(ev.NUMBER), {"rows": []})
            floor.fed.held.pop(feed.key(ev.NUMBER)) if header == "pull_request" and show == "always" else None
            said = change(self.busy, 104) if header == "pull_request" else delivery(self.busy, header, action)
            said[1]["repository"].update({"private": private, **more})
            self.assertEqual(floor.comes(*said), 202)
            self.assertEqual(bool(floor.copies.held), bool(floor.there()))      # its stored copy with it: nobody may be shown that either
            return floor.there()
        self.assertEqual([sent("public", False), sent("always", True), sent("always", False)], [both] * 3)
        self.assertEqual([sent("public", True), sent("public", None), sent("public", False, visibility="internal"), sent("public", True, "repository", "privatized")], [[]] * 4)
        self.assertEqual(sent("always", True, "repository", "privatized"), both)      # it may be shown all the same

    def test_one_made_private_loses_its_copy_with_the_feed_off_too_and_what_is_cut_off_is_finished(self):
        def floor_(show="public"):
            floor = Receiver()
            floor.records.put(served.key(ev.SHOP), served.record(ev.SHOP, ev.NUMBER, show, False, None))
            removal.begin(floor.fed, ACCOUNT, ev.NUMBER, ev.SHOP, floor.at[0])
            slept = []
            floor.door.sleep = slept.append
            return floor, slept
        private = delivery(self.busy, "repository", "privatized")
        for feeding in ("on", "off", "none"):
            floor, slept = floor_()
            if feeding != "on":
                floor.door.feeding = None if feeding == "none" else feed.Taking(floor.fed, (), (), floor.said.append, False)
            self.assertEqual((floor.comes(*private), floor.copies.held, slept), (202, {}, [github_events.UNDER_WAY]), feeding)      # (a reading under way may still write it)
            self.assertIn(f"moved/{ev.NUMBER}", floor.kept())
        floor, slept = floor_()                          # that message was lost: any other of the project says the same, and holds nobody up
        self.assertEqual((floor.comes(*change(self.busy, 104)), floor.copies.held, floor.there(), slept), (202, {}, [], [0]))
        floor, _ = floor_()
        with mock.patch.object(floor.copies, "wipe", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            floor.comes(*private)
        self.assertEqual(floor.fed.get(removal.account(ACCOUNT)).value["going"], [ev.NUMBER])
        floor.door.tidied = 0.0
        floor.door.tidy(floor.door.feeding, floor.at[0])
        self.assertEqual((floor.copies.held, floor.there()), ({}, []))
        floor, _ = floor_()
        with mock.patch.object(removal, "take", side_effect=store.Unreachable("made up")):
            self.assertEqual((floor.comes(*private), floor.copies.held), (503, {}))
        floor, _ = floor_("always")                      # it may be shown all the same
        floor.comes(*private)
        self.assertTrue(floor.copies.held and floor.there())

    def test_a_row_does_not_stay_when_it_cannot_be_told_whether_its_project_was_taken_away(self):
        """The table fails in the instant after the write."""
        floor = Receiver()
        real, asked = floor.fed.get, []

        def get(name):
            asked.append(name)
            if len(asked) == 4:                          # (the first is of the installation's share)
                raise store.Unreachable("made up")
            return real(name)
        with mock.patch.object(floor.fed, "get", get):
            self.assertEqual(floor.comes(*change(self.busy, 104)), 202)      # (the marks are as they were)
        self.assertEqual((asked[3], floor.there()), (feed.watched(ev.NUMBER), [feed.watched(ev.NUMBER)]))
        self.assertIn(f"feed: change: {feed.DOWN}", floor.said)

    def test_what_may_not_be_shown_is_never_written_and_then_taken_out(self):
        for header, event in (change(self.busy, 104), delivery(self.busy, "issue_comment", "deleted", issue={"number": 104}, comment={"id": 9, "body": "words"})):
            floor = Receiver()
            floor.records.put(served.key(ev.SHOP), served.record(ev.SHOP, ev.NUMBER, "public", False, None))
            with mock.patch.object(floor.door.feeding, "take", side_effect=AssertionError("taken")), mock.patch.object(floor.fed, "_write", side_effect=AssertionError("written")):
                self.assertEqual(floor.comes(header, event), 202)      # (`private`: true, as every made-up delivery says)

    def test_a_copy_is_kept_twelve_months_only_while_the_feed_is_on(self):
        floor = Floor()
        for feeding, days in ((floor.room.copies.feed, 365), (None, 14), (floor.room.copies.feed, 365)):
            floor.room.copies.feed = feeding
            floor.reading(301)
            self.assertEqual(floor.table.get(tc.KEY).until, floor.clock() + days * 86_400, days)

    def test_two_projects_on_one_floor_and_only_the_listed_accounts_is_kept_twelve_months(self):
        """One server: its table of copies, its feed and its list are the same for both."""
        mine, theirs = Floor(), Floor()
        theirs.busy.repo.update({"id": 2, "owner": {"login": "stranger", "id": 9002}})
        theirs.projects.entry_of = lambda: tc.ENTRY._replace(repo=2)
        theirs.room.copies = mine.room.copies
        for floor in (mine, theirs):
            floor.reading()
        lives = lambda n: mine.table.get(copied.key(n)).until - mine.clock()      # noqa: E731
        self.assertEqual((lives(1), lives(2)), (365 * 86_400, 14 * 86_400))
        self.assertEqual(sorted(mine.fed_.held), [f"account/{ACCOUNT}", "accounts", "watched/1"])      # and the other has nothing in the feed's table, not even that somebody looked
        with mock.patch.object(mine.room.copies.feed, "read", side_effect=AssertionError("read")):
            theirs.reading(301)
        self.assertEqual((lives(2), theirs.said), (14 * 86_400, []))

    def test_an_account_that_leaves_the_list_goes_back_to_fourteen_days_and_its_feed_goes(self):
        for leaves in ("the list", "the repository", "a word", "unsaid"):
            floor = Floor()
            floor.reading()
            floor.comes(*change(floor.busy, 104))
            self.assertEqual((floor.table.get(tc.KEY).until - floor.clock(), sorted(floor.fed_.held)), (365 * 86_400, [f"account/{ACCOUNT}", "accounts", f"counted/{INSTALLATION}", "fed/1", "watched/1"]))
            if leaves == "the list":                     # (a setting changed: the next server's)
                floor.room.copies.feed = feed.Feed(floor.fed_, floor.clock, (9002,))
            else:                                        # moved to another account, or GitHub does not say whose it is in a number
                floor.busy.repo["owner"] = {"the repository": {"id": 9002}, "a word": {"id": str(ACCOUNT)}, "unsaid": None}[leaves]
                floor.projects.kept.pop((mb.SHOP, "access"))
            floor.reading(301)
            self.assertEqual(sorted(floor.fed_.held), [f"account/{ACCOUNT}", "accounts", f"counted/{INSTALLATION}"], leaves)      # (of no project, and gone by itself in two hours)
            floor.reading(301)                           # (the first of the two found nothing changed, and wrote nothing)
            self.assertEqual(floor.table.get(tc.KEY).until - floor.clock(), 14 * 86_400, leaves)
            floor.comes(*change(floor.busy, 104, title="Later"))      # (even while the receiver still has the older list)
            self.assertEqual(sorted(floor.fed_.held), [f"account/{ACCOUNT}", "accounts", f"counted/{INSTALLATION}"])

    def test_the_ceiling_ends_what_a_lost_message_left(self):
        """[R4] The message that it was taken away never came."""
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104))
        self.assertEqual({floor.fed_.get(name).until for name in ("fed/1", "watched/1")} | {floor.table.get(tc.KEY).until}, {floor.clock() + 365 * 86_400, floor.clock() - 30 + 365 * 86_400} & {floor.table.get(tc.KEY).until})
        floor.at[0] += 366 * 86_400
        self.assertEqual([floor.fed_.get("fed/1"), floor.fed_.get("watched/1"), floor.table.get(tc.KEY)], [None] * 3)


class TakenAwayLater(unittest.TestCase):
    """[ruling 7] [R4] What is taken away goes though a delivery names only some of it, is cut off, or never comes (removal.py)."""

    def setUp(self):
        self.busy = Busy()

    def account(self, many, start=1000):
        """A receiver, and `many` projects of the account, each served, looked at and with a copy; and one of another account."""
        floor = Receiver(accounts=(ACCOUNT, 9002))
        look = feed.Feed(floor.fed, lambda: floor.at[0], (ACCOUNT, 9002))
        floor.fed.held.clear()
        floor.copies.held.clear()
        for owner, n, name in [(ACCOUNT, start + i, f"example/p{i}") for i in range(many)] + [(ACCOUNT, ev.NUMBER, ev.SHOP), (9002, 7, "other/seven")]:
            floor.records.put(served.key(name), served.record(name, n, "always", False, None))
            look.look(n, owner, name)
            floor.fed.put(feed.key(n), {})
            floor.copies.put(copied.key(n), {})
        floor.look = look
        return floor

    @staticmethod
    def left(floor):
        """The projects that have anything at all, by number."""
        return {int(name.split("/")[1]) for table in (floor.fed, floor.copies) for name in table.held if name.startswith(("fed/", "watched/", "copy/"))}

    def says(self, floor, action="deleted", named=(), header="installation"):
        field = {"installation": "repositories", "installation_repositories": "repositories_removed"}[header]
        return floor.comes(header, {"action": action, "installation": {"id": ev.OURS, "account": {"id": ACCOUNT, "login": "example"}}, field: ev.repos(*named)})

    def busy_elsewhere(self, floor, minutes=1):
        """Something else happens at the other account's project, which has nothing to do with it."""
        for _ in range(minutes):
            floor.at[0] += 61
            self.assertEqual(floor.comes(*change(self.busy, 104), number=7, shop="other/seven"), 202)

    def test_an_uninstall_takes_everything_of_the_account_whatever_it_names(self):
        for action in ("deleted", "suspend"):
            for named in ((), (("example/p0", 1000),), ((ev.SHOP, ev.NUMBER), ("example/never-seen", 5))):
                floor = self.account(120)
                self.assertEqual((self.says(floor, action, named), self.left(floor)), (202, {7}))
                self.assertEqual(floor.fed.get(removal.account(ACCOUNT)).value["of"], {})
                self.assertEqual({int(name.split("/")[1]) for name in floor.marks.held if name.startswith("moved/")}, {ev.NUMBER, *range(1000, 1120)} | {n for _, n in named} - {5})      # all marked, too

    def test_a_removal_takes_what_it_names_and_everything_when_its_list_may_be_cut(self):
        floor = self.account(60)
        self.says(floor, "removed", [("example/p1", 1001), ("example/p2", 1002)], "installation_repositories")
        self.assertEqual(self.left(floor), {7, ev.NUMBER, *range(1000, 1060)} - {1001, 1002})
        self.says(floor, "removed", [(f"example/p{i}", 1000 + i) for i in range(10, 10 + github_events.CUT)], "installation_repositories")
        self.assertEqual(self.left(floor), {7})

    def test_one_cut_off_is_finished_by_later_runs_some_at_a_time_on_any_copy(self):
        for at in ("watched/", "copy/", "fed/"):
            floor = self.account(130)
            cut, real = [], floor.fed.delete if at != "copy/" else floor.copies.delete

            def delete(name, cut=cut, real=real, at=at):
                if name.startswith(at) and len(cut) >= 20:
                    raise KeyboardInterrupt              # as Lambda ends it: nothing after this is done, nor answered
                cut.append(name)
                return real(name)
            with mock.patch.object(floor.fed if at != "copy/" else floor.copies, "delete", delete), self.assertRaises(KeyboardInterrupt):
                self.says(floor)
            self.assertGreater(len(self.left(floor)), 50)
            sizes = [len(self.left(floor))]
            for _ in range(12):
                fresh = Receiver(accounts=(ACCOUNT, 9002))      # another copy each time, over the same tables
                fresh.at, fresh.fed, fresh.copies, fresh.marks, fresh.records, fresh.n = floor.at, floor.fed, floor.copies, floor.marks, floor.records, floor.n
                fresh.door.feeding.store, fresh.door.store, fresh.door.serving.store = floor.fed, floor.marks, floor.records
                self.busy_elsewhere(fresh)
                floor.n = fresh.n
                sizes.append(len(self.left(floor)))
            self.assertEqual(self.left(floor), {7}, at)
            self.assertLessEqual(max(a - b for a, b in zip(sizes, sizes[1:])), removal.SOME)      # bounded, each run

    def test_when_the_message_never_comes_what_is_no_longer_served_goes_within_a_day_and_what_is_stays(self):
        floor = self.account(120)
        for i in range(0, 120, 2):
            floor.records.delete(served.key(f"example/p{i}"))
        floor.records.put(served.key("example/p1"), served.record("example/p1", 999_999, "always", False, None))      # another repository of that name
        floor.at[0] += 86_400
        with mock.patch.object(floor.door.serving, "has", side_effect=served.Unavailable("made up")):
            floor.door.tidy(floor.door.feeding, floor.at[0])
        self.assertEqual((len(self.left(floor)), floor.said[-1]), (122, github_events.NOT_TIDY))      # it could not be told: nothing goes
        self.busy_elsewhere(floor, 10)
        self.assertEqual(self.left(floor), {7, ev.NUMBER, *range(1003, 1120, 2)})
        asked = []
        real = floor.door.serving.has
        with mock.patch.object(floor.door.serving, "has", lambda name: asked.append(name) or real(name)):
            self.busy_elsewhere(floor, 30)
        self.assertEqual(set(asked), {"other/seven"})    # (the delivery's own.) Looked at once a day, and no more

    def test_so_many_are_looked_at_in_one_run_and_the_last_is_come_to(self):
        floor = self.account(130)
        floor.records.delete(served.key("example/p129"))
        floor.at[0] += 86_400
        asked = []
        real = floor.door.serving.has
        with mock.patch.object(floor.door.serving, "has", lambda name: asked.append(name) or real(name)):
            for _ in range(4):
                before = len(asked)
                self.busy_elsewhere(floor)
                self.assertLessEqual(len([name for name in asked[before:] if name.startswith("example/")]), removal.SOME)
        self.assertNotIn(1129, self.left(floor))

    def test_what_a_delivery_names_goes_though_the_feeds_table_cannot_be_asked(self):
        """The marks and the copy do not wait for it; and it is not taken as having come, so that it is taken whole when sent again."""
        for named, there in (((ev.SHOP, ev.NUMBER), True), (("example/p0", 1000), False)):
            floor = self.account(2)
            if not there:
                floor.records.delete(served.key(named[0]))
            with mock.patch.object(floor.fed, "get", side_effect=store.Unreachable("made up")), mock.patch.object(floor.fed, "delete", side_effect=store.Unreachable("made up")):
                self.assertEqual(self.says(floor, named=[named]), 503)
            self.assertNotIn(copied.key(named[1]), floor.copies.held)
            self.assertEqual(floor.marks.there(f"moved/{named[1]}"), there)
            with mock.patch.object(removal, "take", side_effect=store.Unreachable("made up")):      # only the first of its steps
                self.assertEqual(self.says(floor, named=[named]), 503)
            self.assertNotIn(named[1], self.left(floor))
            floor.n -= 1                                 # the same delivery again
            self.assertEqual((self.says(floor), self.left(floor)), (202, {7}))

    def test_a_repository_deleted_or_transferred_is_looked_for_under_the_account_that_had_it(self):
        """GitHub says only the installation's own number in an event of a repository."""
        owner = lambda n: {"id": n, "login": "x"}      # noqa: E731
        for action, mine, changes, known in (("deleted", ACCOUNT, None, True), ("transferred", 555, {"owner": {"from": {"user": owner(ACCOUNT)}}}, True), ("transferred", 555, {"owner": {"from": {"organization": owner(ACCOUNT)}}}, True),
                                             ("transferred", ACCOUNT, None, False), ("transferred", ACCOUNT, {"owner": {"from": "x"}}, False), ("deleted", None, None, False)):
            for cut in (False, True):
                floor = self.account(3)
                event = {"action": action, "sender": {}, "repository": {"private": True, **({"owner": owner(mine)} if mine else {})}, **({"changes": changes} if changes else {})}
                if cut:
                    with mock.patch.object(floor.fed, "delete", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                        floor.comes("repository", event)
                else:
                    self.assertEqual(floor.comes("repository", event), 202)
                    self.assertNotIn(ev.NUMBER, self.left(floor))      # what it names goes, whether it says whose it was or not
                held = floor.fed.get(removal.account(ACCOUNT)).value
                self.assertEqual((ev.NUMBER in held["going"], str(ev.NUMBER) in held["of"]), (cut and known, cut or not known), (action, changes, cut))
                self.assertEqual(github_events.WHOSE in floor.said, not known)
                if cut and known:
                    self.busy_elsewhere(floor)
                    self.assertEqual(self.left(floor), {7, 1000, 1001, 1002})

    def test_a_look_written_as_its_project_is_taken_away_does_not_stay(self):
        """The removal lands between what is written down first and the look; or part-way, so that it is still going; or it cannot be told."""
        def whole(floor):
            self.says(floor)

        def begun(floor):
            removal.take(floor.fed, ACCOUNT, None, floor.at[0])

        def down(floor):
            floor.fed.get = mock.Mock(side_effect=store.Unreachable("made up"))
        for meanwhile in (whole, begun, down):
            floor = self.account(0)
            floor.fed.delete(feed.watched(ev.NUMBER))
            real, once = floor.fed.put, [True]

            def put(name, *a, floor=floor, real=real, once=once, meanwhile=meanwhile, **k):
                if once and name == feed.watched(ev.NUMBER):
                    once.clear()
                    meanwhile(floor)
                return real(name, *a, **k)
            with mock.patch.object(floor.fed, "put", put):
                floor.look.look(ev.NUMBER, ACCOUNT, ev.SHOP)
            self.assertEqual((once, feed.watched(ev.NUMBER) in floor.fed.held), ([], False), meanwhile.__name__)

    def test_one_looked_at_again_meanwhile_is_kept(self):
        floor = self.account(3)
        self.assertEqual(removal.take(floor.fed, ACCOUNT, None, floor.at[0]), [ev.NUMBER, 1000, 1001, 1002])
        floor.fed.delete(feed.watched(1001))             # its delete was under way as somebody let in looked
        floor.look.look(1001, ACCOUNT, "example/p1")
        removal.gone(floor.fed, ACCOUNT, [ev.NUMBER, 1000, 1001, 1002], floor.at[0])
        self.assertEqual(floor.fed.get(removal.account(ACCOUNT)).value, {"of": {"1001": "example/p1"}, "going": [], "after": 0})

    def test_everything_of_an_account_that_left_the_list_goes_and_not_because_the_feed_is_off(self):
        floor = self.account(60)
        floor.at[0] += 86_400
        floor.door.feeding = feed.Taking(floor.fed, (ev.OURS,), (), floor.said.append, False)      # turned off
        self.busy_elsewhere(floor, 8)
        self.assertEqual(len(self.left(floor)), 62)
        floor.at[0] += 86_400
        floor.door.feeding = feed.Taking(floor.fed, (ev.OURS,), (9002,), floor.said.append)
        self.busy_elsewhere(floor, 8)
        self.assertEqual(self.left(floor), {7})

    def test_it_is_written_down_first_and_a_project_that_cannot_be_is_not_kept_long(self):
        floor = Floor()
        with mock.patch.object(removal, "MOST", 0):
            floor.reading()
        self.assertEqual((set(floor.fed_.held), floor.table.get(tc.KEY).until - floor.clock()), ({"accounts"}, 14 * 86_400))
        floor = Floor()
        order, real = [], floor.fed_._write
        with mock.patch.object(floor.fed_, "_write", lambda name, *a: order.append(name) or real(name, *a)):
            floor.reading()
        self.assertEqual(order, ["accounts", f"account/{ACCOUNT}", feed.watched(1)])
        self.assertEqual(floor.fed_.get(f"account/{ACCOUNT}").value, {"of": {"1": mb.SHOP}, "going": [], "after": 0})      # its name as the feed has it, and numbers
        for name in ("accounts", f"account/{ACCOUNT}"):  # and it ends after all it speaks of, however late that is written
            self.assertGreater(floor.fed_.get(name).until, floor.clock() + (365 + 29) * 86_400)
        floor.at[0] += 45 * 86_400                       # written again when that would no longer be so, and not at each look
        floor.reading(301)
        self.assertGreater(floor.fed_.get(f"account/{ACCOUNT}").until, floor.clock() + (365 + 29) * 86_400)
        floor.at[0] += 86_401
        with mock.patch.object(floor.fed_, "_write", lambda name, *a: order.append(name) or real(name, *a)):
            order.clear()
            floor.reading(301)
        self.assertEqual(order[0], feed.watched(1))

    def test_a_copy_written_as_its_project_is_taken_away_does_not_stay(self):
        """A reading of a public repository goes on though the App is gone from it, and ends after everything was deleted."""
        floor = Floor()
        floor.reading()
        real = floor.table.put

        def put(name, *a, **k):
            feed.Taking(floor.fed_, (INSTALLATION,), (ACCOUNT,), lambda line: None).drop([1], lambda: floor.table.delete(name))
            return real(name, *a, **k)
        with mock.patch.object(floor.table, "put", put):
            floor.reading(301)
            floor.reading(301)
        self.assertIsNone(floor.table.get(tc.KEY))

    def test_two_that_change_it_at_once_both_stand(self):
        table = store.Memory(lambda: 1000.0)
        removal.begin(table, ACCOUNT, 1, "example/one", 1000.0)
        real, once = table.put_if, [True]

        def meanwhile(name, *a, **k):
            if once and name == f"account/{ACCOUNT}":
                once.clear()
                removal.begin(table, ACCOUNT, 3, "example/three", 1000.0)
            return real(name, *a, **k)
        with mock.patch.object(table, "put_if", meanwhile):
            removal.begin(table, ACCOUNT, 2, "Example/Two", 1000.0)
        self.assertEqual(table.get(f"account/{ACCOUNT}").value["of"], {"1": "example/one", "2": "example/two", "3": "example/three"})

    def test_what_is_not_of_its_form_is_not_there(self):
        table = store.Memory(lambda: 1000.0)
        for bad in ({}, {"of": []}, {"of": {"x": "a/b", "1": 5}, "going": "all", "after": "9"}, {"of": {"\u0661": "a/b", "-1": "a/b"}, "going": [True, 5]}):
            table.put(f"account/{ACCOUNT}", bad)
            table.put("accounts", {"seen": {"x": 1, str(ACCOUNT): 0}})
            self.assertIsNone(removal.due(table, lambda *a: self.fail(a), (ACCOUNT,), 1000.0 + 86_400), bad)


class Settings(unittest.TestCase):
    refused = tl.Settings.refused
    COPY = {"FACTORY_PROJECTS": "store", "GITHUB_REPOSITORY": None, "FACTORY_COPY": "dynamodb://factory-floor"}
    ON = {"FACTORY_FEED": "shadow", "FACTORY_GITHUB_FEED": "dynamodb://factory-floor", "FACTORY_FEED_ACCOUNTS": "9001"}

    def test_what_cannot_be_is_refused_at_start(self):
        self.refused("off or shadow", **self.COPY, **{**self.ON, "FACTORY_FEED": "on"})
        self.refused("goes with --copy", **{**self.COPY, "FACTORY_COPY": ""}, **self.ON)
        self.refused("goes with --copy", **self.COPY, **{**self.ON, "FACTORY_GITHUB_FEED": ""})
        self.refused("takes dynamodb://TABLE", **self.COPY, **{**self.ON, "FACTORY_GITHUB_FEED": "feed"})
        for said in ("", "all", "*", "9001,", "0", "9001 9002"):      # [ruling 9]
            self.refused("goes with --feed-accounts", **self.COPY, **{**self.ON, "FACTORY_FEED_ACCOUNTS": said})

    def test_off_the_floor_does_not_read_it(self):
        """[S6]"""
        for more, wanted in ((self.ON, True), ({**self.ON, "FACTORY_FEED": "off"}, False), ({}, False)):
            floor = tl.Floor(self, FACTORY_COPY="dynamodb://factory-floor", **more)
            floor.about(floor.sign_in()[2], tl.SHOP, "state")
            rooms = list(floor.copy.signins.rooms.values())
            self.assertTrue(rooms and all((room.copies.feed is not None) == wanted for room in rooms), more)
            self.assertTrue(not wanted or all(room.copies.feed.accounts == {9001} for room in rooms))

    def test_with_none_a_reading_asks_the_table_nothing(self):
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104, title="New", updated_at=floor.when(-60)))
        floor.room.copies.feed = None
        with mock.patch.object(floor.fed_, "get", side_effect=AssertionError("read")):
            floor.reading()
        self.assertEqual(floor.said, [])

    def test_the_receivers(self):
        table = {"FACTORY_GITHUB_FEED": "dynamodb://feed", "FACTORY_FEED": "shadow", "FACTORY_FEED_INSTALLATIONS": "7001", "FACTORY_FEED_ACCOUNTS": "9001, 9002"}
        said = []
        named = lambda where, environ, space=None: (where, space)      # noqa: E731
        made = lambda **more: github_events.feeding_from({**table, **more}, said.append, named, "h")      # noqa: E731
        found = made()
        self.assertEqual((found.store, found.keeping, found.installations, found.accounts, said), (("dynamodb://feed", "h"), True, {7001}, {9001, 9002}, []))
        for more in ({"FACTORY_FEED": "on"}, {"FACTORY_FEED_INSTALLATIONS": ""}, {"FACTORY_FEED_ACCOUNTS": "all"}, {"FACTORY_FEED_ACCOUNTS": "*"}):
            self.assertIs(made(**more).keeping, False)
        self.assertEqual(len(said), 4)
        self.assertFalse([line for line in said if "7001" in line or "9001" in line])
        self.assertIs(made(FACTORY_FEED="off").keeping, False)
        self.assertIsNone(made(FACTORY_GITHUB_FEED=""))
        self.assertEqual(len(said), 5)


class TakenOff(unittest.TestCase):
    """[S2a] [R4] Every way a project stops being on a floor: nothing is shown of it, and what is kept of it goes."""

    def setUp(self):
        self.tables = {name: store.Memory() for name in "abc"}
        self.tables["a"].put(served.key(mb.SHOP), served.record(mb.SHOP, 1, "always", True))
        self.fill(1)

    def fill(self, number):
        self.tables["b"].put(copied.key(number), {"format": 1})
        self.tables["c"].put(feed.key(number), {"rows": []})
        self.tables["c"].put(feed.watched(number), {"at": 1})

    def left(self):
        return sorted([*self.tables["b"].held, *self.tables["c"].held])

    def run_it(self, *argv, copy=True, fed=True, **how):
        out, err, slept = tc_io(), tc_io(), []
        given = ["--store", "a", "--hosted", "https://floor.example", *(["--copy", "b"] if copy else []), *(["--feed", "c"] if fed else [])]
        with mock.patch.object(sys, "stdout", out), mock.patch.object(sys, "stderr", err):
            code = served.main([*given, *argv], environ={}, make=lambda where, environ, space=None: self.tables[where], sleep=slept.append, **how)
        return code, out.getvalue(), err.getvalue(), slept

    def test_the_record_removed_takes_all_three(self):
        code, out, err, slept = self.run_it("remove", mb.SHOP)
        self.assertEqual((code, err, self.left()), (0, "", []))
        self.assertIn("Removed its stored copy from b.\nRemoved its record of GitHub's deliveries from c.\n", out)
        self.assertEqual(slept, [served.CACHE_SECONDS + 1])      # (until no copy of the floor still serves it: a reading under way may write the copy until then)

    def test_no_table_given_is_said_never_passed_over(self):
        code, out, err, _ = self.run_it("remove", mb.SHOP, copy=False, fed=False)
        self.assertEqual((code, len(self.left())), (0, 3))
        for words in ("No table was given for its stored copy", "No table was given for its record of GitHub's deliveries", "still kept", "14 days", "twelve months", f"remove {mb.SHOP} --number 1"):
            self.assertIn(words, err)
        code, _, err, _ = self.run_it("remove", mb.SHOP, "--number", "1", fed=False)
        self.assertEqual((code, self.left()), (0, [feed.key(1), feed.watched(1)]))
        self.assertIn("No table was given for its record of GitHub's deliveries", err)

    def test_each_table_is_cleaned_by_itself_and_one_left_is_never_a_success(self):
        self.assertEqual((self.run_it("remove", mb.SHOP, copy=False)[0], self.left()), (0, [copied.key(1)]))      # the feed goes with no table of copies given
        for bad, kept, said in (("b", [copied.key(1)], "ITS STORED COPY MAY STILL BE IN b"), ("c", [feed.key(1), feed.watched(1)], "ITS RECORD OF GITHUB'S DELIVERIES MAY STILL BE IN c")):
            self.setUp()
            with mock.patch.object(self.tables[bad], "delete", side_effect=store.Unreachable("made up")):
                code, _, err, _ = self.run_it("remove", mb.SHOP)
            self.assertEqual((code, self.left()), (1, kept))
            self.assertIn(said, err)
        self.setUp()
        self.tables["a"].delete(served.key(mb.SHOP))
        code, _, err, _ = self.run_it("remove", mb.SHOP, copy=False)
        self.assertEqual((code, len(self.left())), (1, 3))
        self.assertIn("ITS RECORD OF GITHUB'S DELIVERIES WAS NOT REMOVED from c", err)

    def test_a_number_that_cannot_be_read_ends_it_with_a_failure_and_can_be_given(self):
        for spoil in (lambda: self.tables["a"].delete(served.key(mb.SHOP)), lambda: self.tables["a"].put(served.key(mb.SHOP), {"repo": "one"})):
            self.setUp()
            spoil()
            code, _, err, _ = self.run_it("remove", mb.SHOP)
            self.assertEqual((code, len(self.left())), (1, 3))
            self.assertIn("ITS STORED COPY WAS NOT REMOVED", err)
            self.assertEqual((self.run_it("remove", mb.SHOP, "--number", "1")[0], self.left()), (0, []))

    def test_a_table_that_refuses_ends_it_with_a_failure(self):
        with mock.patch.object(self.tables["c"], "delete", side_effect=store.Unreachable("made up")):
            code, out, err, _ = self.run_it("remove", mb.SHOP)
        self.assertEqual(code, 1)
        self.assertIn("MAY STILL BE IN c", err)
        self.assertNotIn("Removed its record", out)

    def test_another_repository_at_the_same_name_takes_the_one_before_away(self):
        self.fill(2)
        code, out, _, _ = self.run_it("put", mb.SHOP, "--repo", "2", "--show", "always")
        self.assertEqual((code, self.left()), (0, [copied.key(2), feed.key(2), feed.watched(2)]))
        self.assertIn("another repository before", out)
        self.assertEqual(self.run_it("put", mb.SHOP, "--repo", "2", "--show", "public")[3], [])      # the same one: nothing goes
        self.assertEqual(len(self.left()), 3)

    def test_with_the_items_still_there_no_route_uses_them(self):
        """What is no longer of this very repository, or not served, or whose person GitHub no longer lets in, is not read."""
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104, title="New", updated_at=floor.when(-60)))
        self.assertIsNotNone(floor.room.copies.fed(floor.projects, mb.SHOP))
        for of_ in ([mb.SHOP, True], ["example/renamed", False]):      # made public, renamed
            self.assertIsNone(floor.room.copies.feed.read(1, of_))
        with mock.patch.object(floor.projects, "_still_let_in", side_effect=tc.app.CannotAnswer("no")):      # [R4] one person's no: nothing is shown to them, and nothing goes
            self.assertRaises(tc.app.CannotAnswer, floor.room.copies.fed, floor.projects, mb.SHOP)
        self.assertIsNotNone(floor.there())
        with mock.patch.object(floor.projects, "_still_let_in"), mock.patch.object(floor.projects, "standing", "read"):
            self.assertIsNone(floor.room.copies.fed(floor.projects, mb.SHOP))


def tc_io():
    import io
    return io.StringIO()


class Compared(unittest.TestCase):
    def test_what_is_folded_is_what_github_says_and_nothing_is_shown_from_it(self):
        floor, plain = Floor(), Floor()
        plain.room.copies.feed = None
        floor.reading(), plain.reading()
        for one in (floor, plain):
            one.at[0] += 90
        floor.busy.prs[104].update(title="Another title", updated_at=floor.when())
        plain.busy.prs[104].update(title="Another title", updated_at=floor.when())
        opens(floor), opens(plain)
        floor.busy.issues[11].update(title="Another request", updated_at=floor.when())
        plain.busy.issues[11].update(title="Another request", updated_at=floor.when())
        for sent in (change(floor.busy, 104), change(floor.busy, 130, "opened"), request(floor.busy, 11)):
            self.assertTrue(floor.comes(*sent))
        plain.told(changes=[104, 130, 11])
        ours, theirs = floor.reading(), plain.reading()
        self.assertEqual(tc.drawn(ours[0]), tc.drawn(theirs[0]))
        self.assertEqual(sorted(ours[3]), sorted(theirs[3]))      # GitHub is asked exactly what it was
        self.assertEqual(floor.held().keys(), plain.held().keys())
        line = floor.said[-1]
        self.assertRegex(line, r"^Feed of 1, part: told 3 \(change 2, request 1\), rows 3, missed 1; same [1-9]")      # (the first there ever was: what came before it is not known)
        self.assertRegex(line, r", untold 0, different 0; better 0\.$")
        self.assertEqual((floor.there().rows, floor.there().needs, floor.there().told), ([], {}, {}))

    def same(self, *happens, on=False, lost=()):
        """What the line says is the `same`, and the whole line, after these happened one after another and a reading."""
        floor = Floor()
        floor.room.copies.feed.on = on
        floor.reading()
        floor.said.clear()
        floor.at[0] += 90
        for one in happens:
            one(floor)
            floor.at[0] += 5
        if lost:
            item = floor.table.get(tc.KEY)
            floor.table.put(tc.KEY, {**item.value, "answers": copied.pack({path: said for path, said in floor.held().items() if not path.startswith(lost)})})
        floor.reading()
        line = next(said for said in floor.said if said.startswith("Feed of 1"))
        return re.search(r"; same (.*?) of told rows, asked", line).group(1), line

    @staticmethod
    def moves(n, action="edited", **more):
        """A change or a request moves on GitHub, and its delivery comes."""
        def happens(floor):
            now = {name: floor.when() if value == "now" else value for name, value in more.items()}
            of_ = floor.busy.prs if n in floor.busy.prs else floor.busy.issues
            of_[n].update(**now, updated_at=floor.when())
            floor.comes(*(change(floor.busy, n, action) if of_ is floor.busy.prs else request(floor.busy, n, action, closed_at=of_[n].get("closed_at"))))
        return happens

    @staticmethod
    def recorded(n=104):
        """A review record on a change: it moves the change, and only the record is told of."""
        def happens(floor):
            said = {**floor.busy.comments[n][0], "id": 7000 + n, "created_at": floor.when(), "updated_at": floor.when()}
            floor.busy.comments[n].append(said)
            floor.busy.prs[n]["updated_at"] = floor.when()
            floor.comes(*delivery(floor.busy, "issue_comment", "created", issue={"number": n}, comment=said))
        return happens

    def test_the_same_is_counted_by_the_change_or_request_and_once_for_each(self):
        moves, merged = self.moves, self.moves(106, "closed", state="closed", merged_at="now", closed_at="now", merge_commit_sha="a" * 40)
        closed, asked = self.moves(11, "closed", state="closed", closed_at="now"), self.moves(12, title="Another request")
        for name, happens, right in (
                ("merged", [merged], "1 (change 1)"), ("closed", [moves(106, "closed", state="closed", closed_at="now")], "1 (change 1)"), ("another title", [moves(104, title="Another")], "1 (change 1)"),
                ("another title, twice", [moves(104, title="Another"), moves(104, title="A third")], "1 (change 1)"), ("a request closed", [closed], "1 (request 1)"), ("a request edited", [asked], "1 (request 1)"),
                ("four of them", [merged, moves(104, title="Another"), closed, asked], "4 (change 2, request 2)"), ("merged, and a record on another of the same lists", [merged, self.recorded()], "1 (change 1)"),
                ("another title, and a change opened above it", [moves(104, title="Another"), lambda floor: (opens(floor), floor.comes(*change(floor.busy, 130, "opened")))], "1 (change 1)")):
            for on in (False, True):
                with self.subTest(name, on=on):
                    found, line = self.same(*happens, on=on)
                    self.assertEqual(found, right, line)
                    self.assertRegex(line, r"different 0; better 0[.;]")

    def test_what_waits_for_github_is_never_the_same(self):
        """Right as it is, nothing of it would have been shown before GitHub had answered."""
        moves = self.moves
        for name, happens in (("opened", [lambda floor: (opens(floor), floor.comes(*change(floor.busy, 130, "opened")))]), ("a new version", [moves(104, "synchronize", head={"sha": "9" * 40, "ref": "change-104", "repo": {"full_name": mb.SHOP}})]),
                              ("a label", [moves(104, "labeled", labels=[{"name": "x"}])]), ("a request's label", [moves(11, "labeled", labels=[{"name": "feature"}, {"name": "x"}])]), ("a record", [self.recorded()]),
                              ("another title, then a record on it", [moves(104, title="Another"), self.recorded()]), ("closed by somebody not known to write", [moves(106, "closed", state="closed", closed_at="now", user={"login": "mallory", "type": "User", "id": 66})]),
                              ("a request reopened", [moves(11, "reopened", state="open")])):
            with self.subTest(name):
                found, line = self.same(*happens)
                self.assertEqual(found, "0", line)
                self.assertRegex(line, r"asked [1-9]")

    def test_and_github_must_agree_in_every_answer_that_has_it(self):
        moves = self.moves
        silent = lambda floor: floor.busy.prs[106].update(title="Changed again, and nobody said so", updated_at=floor.when())      # noqa: E731
        merged = moves(106, "closed", state="closed", merged_at="now", closed_at="now")
        self.assertEqual(self.same(merged, silent)[0], "0")
        self.assertEqual(self.same(merged, moves(104, title="Another"), silent)[0], "1 (change 1)")
        real, lists = feed._View.place, []
        for what in ("pulls", "issues"):                 # the feed has it wrong in one list, and right in all else
            with mock.patch.object(feed._View, "place", lambda one, where, n, value, what=what: real(one, where, n, {**value, "title": "Wrong"} if where == what and n == 104 else value)):
                found, line = self.same(merged, moves(104, title="Another"))
                lists.append(found)
                self.assertRegex(line, r"different [1-9]")
        self.assertEqual(lists, ["1 (change 1)"] * 2)
        row = lambda n, title="T", at="2026-03-10T08:00:00Z": {"number": n, "title": title, "state": "open", "labels": [], "created_at": at, "updated_at": at}      # noqa: E731
        path, one = "pulls?state=open", "pulls/5"
        said = lambda *rows_: ["", json.dumps(list(rows_))]      # noqa: E731
        held, first = {path: said(row(6), row(5)), one: ["", json.dumps(row(5))]}, {path: said(row(6), row(5, "New")), one: ["", json.dumps(row(5, "New"))]}
        self.assertEqual(feed.right(held, first, dict(first)), {"change": 1})
        for name, asked in (("one not asked again", {path: first[path]}), ("it is not there", {**first, path: said(row(6))}), ("nothing asked", {}),
                            ("as it was", dict(held)), ("one of the two as it was", {**first, one: held[one]})):
            self.assertEqual(feed.right(held, first, asked), {}, name)
        early, late = row(5, "New"), row(6, at="2026-03-10T09:00:00Z")
        self.assertEqual([feed.right({path: said(late, row(5))}, {path: said(late, early)}, {path: said(*order)}) for order in ((late, early), (early, late))], [{"change": 1}, {}])      # the same rows, in another order
        for others in ((row(6, "Otherwise"), row(5, "New")), (row(5, "New"), row(6, "Otherwise", "2026-03-10T07:00:00Z")), (row(7), row(6), row(5, "New")), (row(5, "New"),)):      # another thing in the same list is another thing
            self.assertEqual(feed.right(held, first, {**first, path: said(*others)}), {"change": 1})

    def test_nor_may_an_answer_say_otherwise_that_the_copy_did_not_hold_or_the_feed_did_not_change(self):
        row = lambda n, title="New", **more: {"number": n, "title": title, "state": "open", "body": "as cut", **more}      # noqa: E731
        said = lambda what: ["", json.dumps(what)]      # noqa: E731
        path = "pulls?state=open"
        held, first = {path: said([row(5, "T"), row(6)])}, {path: said([row(5), row(6)])}
        for name, more, counts in (("its own answer, as shown", {"pulls/5": row(5, commits=3, mergeable=True)}, True), ("and otherwise", {"pulls/5": row(5, "T")}, False), ("another list", {"pulls?state=closed": [row(5, state="closed")]}, False),
                                   ("a request's answer about it, cut another way", {"issues/5": row(5, body="marks")}, True), ("and otherwise", {"issues?state=open": [row(5, "T")]}, False),
                                   ("a change's, and its words are others", {"pulls/5": row(5, body="other")}, False), ("a list without it", {"pulls?state=closed": []}, True), ("of another thing", {"pulls/6": row(6, "Otherwise")}, True),
                                   ("no change or request", {"issues/5/comments": [row(5, "T")]}, True)):
            with self.subTest(name, more=more):
                self.assertEqual(feed.right(held, first, {**first, **{one: said(what) for one, what in more.items()}}), {"change": 1} if counts else {})
        for what, counts in ((row(5, "T"), False), (row(5), True)):      # one the copy held, and the feed changed nothing in
            self.assertEqual(feed.right({**held, "pulls/5": said(row(5))}, first, {**first, "pulls/5": said(what)}), {"change": 1} if counts else {})
        real, own = copied.Copies.against, "pulls/104"      # (the copy holds no such answer, and it is made up here)
        for title, counts in (("Another", "1 (change 1)"), ("Otherwise", "0")):      # and in a reading: only its own answer, which the copy had not
            def against(one, seen, held, at, asked, whole, title=title):
                return real(one, seen, {path: answer for path, answer in held.items() if path != own}, at, {**asked, own: said({**next(row for path in asked if path.startswith("pulls?state=open") for row in of(asked, path) if row["number"] == 104), "title": title})}, whole)
            with mock.patch.object(copied.Copies, "against", against):
                self.assertEqual(self.same(self.moves(104, title="Another"))[0], counts)

    def test_the_one_that_falls_off_the_end_of_a_full_list_is_not_counted(self):
        floor = Floor(Busy(merged=100))
        closed = [one for one in floor.busy.prs.values() if one["state"] == "closed"]
        for one in closed:
            one.update({name: mb.at(700 + one["number"]) for name in ("updated_at", "merged_at", "closed_at")})
        floor.reading()
        floor.said.clear()
        path = next(path for path in floor.held() if path.startswith("pulls?state=closed"))
        before = {one["number"] for one in of(floor.held(), path)}
        self.moves(106, "closed", state="closed", merged_at="now", closed_at="now")(floor)
        floor.reading()
        self.assertEqual((len(before), len(before - {one["number"] for one in of(floor.held(), path)})), (100, 1))
        self.assertRegex(floor.said[0], r"; same 1 \(change 1\) of told rows, asked 0,")

    def test_the_last_of_a_full_list_that_goes_off_its_end_is_untold_and_no_fault(self):
        """[M11] Held back: a draft made ready and merged. So the list is as the copy had it, or as another row changed it."""
        full = [one["number"] for one in Busy(merged=100).prs.values() if one["state"] == "closed"]
        for name, merged, edited in (("nothing else in the list", 100, None), ("and another in it was edited", 100, full[40]), ("the list is not full", 90, None)):
            with self.subTest(name):
                floor = Floor(Busy(merged=merged))
                for one in floor.busy.prs.values():
                    if one["state"] == "closed":
                        one.update({name: mb.at(700 + one["number"]) for name in ("updated_at", "merged_at", "closed_at")})
                floor.busy.prs[104]["draft"] = True
                floor.reading()
                floor.said.clear()
                for happens in [*([self.moves(edited, title="Edited")] if edited else []), self.moves(104, "ready_for_review", draft=False), self.moves(104, "closed", state="closed", merged_at="now", closed_at="now")]:
                    happens(floor)
                    floor.at[0] += 5
                floor.reading()
                self.assertRegex(floor.said[0], rf"; same {'1 .change 1.' if edited else 0} of told rows, asked .* untold {'1 .changes 1.' if merged == 100 else 0}, different 0; better 0")
                self.assertIn(" doubts=1 ", self.script_proof(floor.said[0]))      # (the `missed` of the first there ever was)

    def script_proof(self, line):
        count = AddedUp.script(self)
        return count.proof(count.total(["2026-03-10T08:00:00 " + line]))

    def test_and_only_then(self):
        path = "pulls?state=closed&sort=updated&direction=desc&per_page=3"
        row = lambda n: {"number": n, "updated_at": f"2026-03-10T08:0{n}:00Z"}      # noqa: E731
        rows_ = lambda *numbers: {n: row(n) for n in numbers}      # noqa: E731
        was = rows_(5, 4, 3)
        for name, given, fell in (("the last, as one came in", (was, was, rows_(6, 5, 4), path, {6}), {3}), ("two, as two came in", (was, was, rows_(7, 6, 5), path, {6, 7}), {3, 4}), ("nobody told of the one that came in", (was, was, rows_(6, 5, 4), path, {5}), set()),
                                  ("it was not the last", (was, was, rows_(6, 5, 3), path, {6}), set()), ("more left than came in", (was, was, rows_(7, 6, 5), path, {7}), {3}), ("not full before", (rows_(5, 4), rows_(5, 4), rows_(6, 5), path, {6}), set()),
                                  ("not full after", (was, was, rows_(6, 5), path, {6}), set()), ("the feed had put it in itself", (was, rows_(6, 5, 4), rows_(6, 5, 2), path, {6}), set()), ("it had been there, and the feed lost it", (was, rows_(5, 4, 2), was, path, {3}), set()),
                                  ("one page of several", (was, was, rows_(6, 5, 4), path + "&page=1", {6}), set()), ("no list", (was, was, rows_(6, 5, 4), "pulls/5", {6}), set())):
            self.assertEqual(feed.fell_off(*given), fell, name)

    def test_with_no_copy_yet_nothing_is_said_to_have_been_quiet_or_sent_back(self):
        floor = Floor()
        floor.room.copies.feed.look(1, ACCOUNT, mb.SHOP)
        for _ in range(2):
            floor.comes(*request(floor.busy, 11, updated_at=floor.when()))
        floor.reading()
        self.assertRegex(floor.said[-1], r"^Feed of 1, whole: told 2 \(request 2\), rows 2, missed 1; same 0 of told rows, .* better 0\.$")

    def test_a_feed_made_anew_says_that_something_was_missed_until_a_reading_has_taken_it_out(self):
        """One is made anew after a delete as well (`leave`: a second look that failed), and what was deleted is not known."""
        floor = Floor()
        floor.reading()
        for step in ("the first", "after a delete"):
            floor.at[0] += 90
            floor.comes(*request(floor.busy, 11, updated_at=floor.when()))
            self.assertIsNotNone(floor.there().missed, step)
            floor.comes(*request(floor.busy, 11, updated_at=floor.when()))
            self.assertIsNotNone(floor.there().missed, step)
            floor.reading()
            self.assertIn(" missed 1;", floor.said[-1], step)
            floor.at[0] += 90
            floor.comes(*request(floor.busy, 11, updated_at=floor.when()))
            self.assertIsNone(floor.there().missed, step)
            floor.reading()
            self.assertIn(" missed 0;", floor.said[-1], step)
            floor.fed_.delete(feed.key(1))

    def test_an_answer_older_than_its_delivery_is_said_to_be_behind(self):
        """GitHub may answer as it was a moment after the delivery. That is told apart, and hides nothing that looked better."""
        def said(theirs, ours, heard):
            made = feed.Folded({"issues/11": ["", json.dumps(ours)]}, [], {what: set() for what in feed.NEEDS}, {"issues/11"}, set(), False)
            return feed.compare(made, {"issues/11": ["", json.dumps(theirs)]}, 1_800_000_000, {11: heard} if heard else {})
        old, new = ({"number": 11, "state": "open", "title": title, "labels": [], "updated_at": at} for title, at in (("Old", "2026-03-10T08:00:00Z"), ("New", "2026-03-10T08:00:05Z")))
        self.assertEqual(said(old, new, new["updated_at"]), ({"behind": {"request": 1}}, 0))
        self.assertEqual(said(old, new, None), ({"different": {"request": 1}}, 0))
        self.assertEqual(said({**new, "title": "Other"}, new, new["updated_at"]), ({"different": {"request": 1}}, 0))      # as new as the delivery: no excuse
        self.assertEqual(said({**old, "state": "closed"}, new, new["updated_at"]), ({"behind": {"request": 1}}, 1))

    def planted(self, wait, fault=None, number=104):
        """A change closed, GitHub caught up with it, and the reading `wait` seconds after: the counts of the line."""
        floor = Floor()
        floor.reading()
        floor.at[0] += 90
        real, when = feed._View.place, floor.when()
        with mock.patch.object(feed._View, "place", (lambda one, what, n, value: real(one, what, n, fault(value) if what == "pulls" else value)) if fault else real):
            floor.busy.prs[number].update(state="closed", closed_at=when, updated_at=when)
            floor.comes(*change(floor.busy, number, "closed"))
            floor.reading(wait)
        return {word: int(n) for word, n in re.findall(r"(behind|later|untold|different|better) (\d+)", floor.said[-1])}

    def test_a_fault_of_the_fold_is_different_however_soon_the_reading_is(self):
        """A closed change kept in the open list, with a GitHub that knows. The rows are then taken out, so it is counted once."""
        none = {"later": 0, "behind": 0, "untold": 0, "different": 0, "better": 0}
        for wait in (0, 2, 9, 30, 120):
            with self.subTest(wait):
                self.assertEqual(self.planted(wait), none)
                self.assertEqual(self.planted(wait, lambda value: {**value, "state": "open", "closed_at": None}), {**none, "different": 2, "better": 1})
                self.assertGreaterEqual(self.planted(wait, lambda value: {**value, "title": "Wrong"})["different"], 1)

    def test_whether_a_closed_change_clashes_is_no_difference_and_an_open_one_is(self):
        self.assertEqual(self.planted(2, number=106), {"later": 0, "behind": 0, "untold": 0, "different": 0, "better": 0})      # (one that had passed: it was asked about on its own)
        theirs = {"number": 1, "state": "closed", "title": "T", "mergeable": True, "mergeable_state": "clean"}
        ours = {**theirs, "mergeable": None, "mergeable_state": "unknown"}
        self.assertTrue(feed._agree(ours, theirs))
        for wrong in ({**ours, "title": "X"}, {**ours, "state": "open"}, {**theirs, "mergeable": False}, None):
            self.assertFalse(feed._agree(wrong, theirs), wrong)
        self.assertFalse(feed._agree({**ours, "state": "open"}, {**theirs, "state": "open"}))

    def test_what_githubs_answer_does_not_list_is_never_behind(self):
        thing = lambda n, at, **more: {"number": n, "state": "open", "title": "T", "labels": [], "updated_at": f"2026-03-10T08:00:{at:02}Z", **more}      # noqa: E731
        now = datetime.datetime(2026, 3, 10, 8, 0, 9, tzinfo=datetime.timezone.utc).timestamp()
        path = "pulls?state=open"

        def said(ours, theirs, heard=None, was=(), touched=True):
            made = feed.Folded({path: ["", json.dumps(ours)]}, [], {what: set() for what in feed.NEEDS}, {path} if touched else set(), set(), False)
            return feed.compare(made, {path: ["", json.dumps(theirs)]}, now, {5: f"2026-03-10T08:00:{heard:02}Z"} if heard else {}, {path: ["", json.dumps(list(was))]})
        five = thing(5, 8)
        self.assertEqual(said([five], [], 8), ({"different": {"changes": 1}}, 1))                       # shown, and GitHub does not list it: in doubt, better
        self.assertEqual(said([thing(5, 8, state="closed")], [], 8), ({"different": {"changes": 1}}, 0))
        self.assertEqual(said([thing(5, 8, state="closed", merged_at="x")], [], 8)[1], 1)
        self.assertEqual(said([], [five], 8), ({"different": {"changes": 1}}, 0))                       # told of, listed as told, and lost
        self.assertEqual(said([], [thing(5, 3)], 8), ({"behind": {"changes": 1}}, 0))                   # listed as it was before it was told of
        self.assertEqual(said([], [thing(5, 3)], None, [thing(5, 3)]), ({"different": {"changes": 1}}, 0))      # nobody told of it, it was there, and it was lost
        self.assertEqual(said([], [thing(5, 3)]), ({"later": {"changes": 1}}, 0))                       # new, and nobody told of it (yet)
        self.assertEqual(said([thing(5, 1)], [five], 8), ({"different": {"changes": 1}}, 0))            # GitHub has just what was told: not `later`, however young
        self.assertEqual(said([thing(5, 1)], [five], 4), ({"later": {"changes": 1}}, 0))
        self.assertEqual(said([five], [], None, [five], False), ({"untold": {"changes": 1}}, 0))        # GitHub took it away, and nobody said so

    def test_the_numbers_of_what_was_behind_are_in_the_line(self):
        floor = Floor()
        floor.reading()
        floor.at[0] += 90
        floor.comes(*request(floor.busy, 12, title="GitHub does not say so yet", updated_at=floor.when()))
        floor.busy.issues[11].update(title="Moves the list", updated_at=floor.when(5))
        floor.reading(2)
        self.assertRegex(floor.said[-1], r", behind [1-9]\d* \([a-z 0-9,]+\), .*; better \d+; behind 12[.;]")

    def test_what_github_changes_by_itself_where_nothing_was_made_is_untold(self):
        """[M8] A run of a change that was merged: GitHub takes the change off it and gives the run no new time."""
        floor = Floor()
        floor.busy.ci[-1].update(pull_requests=[{"number": 104}])
        floor.reading()
        floor.at[0] += 90
        floor.busy.ci[-1].update(pull_requests=[])
        floor.comes(*delivery(floor.busy, "workflow_run", "completed", workflow_run={**floor.busy.ci[-2], "name": SECRET}))
        floor.reading()
        self.assertRegex(floor.said[-1], r", untold 2 \(runs 2\), different 0; better 0[.;]")
        self.assertNotIn(SECRET, floor.said[-1])

    def test_only_an_answer_nothing_was_made_of_about_a_thing_nobody_told_of_is_untold(self):
        """[M8] The same difference, with no later time: whose it is decides, and not which field or which list."""
        when, sha = "2026-03-10T08:00:00Z", "c" * 40
        thing = lambda title, n=5: {"number": n, "id": n, "title": title, "state": "open", "labels": [], "created_at": when, "updated_at": when}      # noqa: E731
        run = lambda *changes: {"workflow_runs": [{"id": 5, "updated_at": when, "pull_requests": list(changes)}]}      # noqa: E731
        tip, merged = ({"commit": {"sha": one * 40}} for one in "ab"), ({"commit": {"message": f"(#{n})"}} for n in (1, 2))
        for path, (ours, theirs), what in (("actions/workflows/ci.yml/runs?per_page=100", (run({"number": 1}), run()), "runs"), ("pulls?state=open", ([thing("a")], [thing("b")]), "changes"),
                                           ("pulls/5", (thing("a"), thing("b")), "change"), ("issues/5", (thing("a"), thing("b")), "request"), ("commits/" + sha + "/statuses?per_page=100", ([thing("a")], [thing("b")]), "statuses"),
                                           ("branches/main", tip, "tip"), ("final commits/" + sha, merged, "merged"), ("pulls?state=open&per_page=100", ([thing("a", 5), {**thing("a", 6), "created_at": "2026-03-10T07:00:00Z"}],
                                                                                                                                                        [{**thing("a", 6), "created_at": "2026-03-10T07:00:00Z"}, thing("a", 5)]), "changes")):
            def said(made=False, heard=False, path=path, ours=ours, theirs=theirs):
                given = {path: ["", json.dumps(ours)]}
                folded = feed.Folded(given, [], {name: set() for name in feed.NEEDS}, {path} if made else set(), set(), False)
                return feed.compare(folded, {path: ["", json.dumps(theirs)]}, 1e10, {5: when} if heard and what not in ("tip", "merged") else {}, given, told_of=frozenset([path] if heard else []))[0]
            with self.subTest(path):
                self.assertEqual([said(), said(made=True), said(heard=True)], [{"untold": {what: 1}}, {"different": {what: 1}}, {"different": {what: 1}}])

    def test_a_branch_a_row_told_of_that_github_says_otherwise_of_is_different(self):
        for told, word in ((True, "different"), (False, "untold")):
            floor = Floor()
            floor.reading()
            now = floor.at[0] + 90
            fed = feed.Fed(OF, [{"kind": "tip", "branch": "main", "before": "a" * 40, "after": "b" * 40, "at": int(now), "i": 1}, {"kind": "merged", "commits": [["d" * 40, "(#5)"]], "i": 2}] if told else [], {}, {}, None)
            held = {name: ["", json.dumps(value)] for name, value in (("branches/main", {"commit": {"sha": "b" * 40}}), ("final commits/" + "d" * 40, {"commit": {"message": "(#5)"}}))}
            asked = {"branches/main": ["", json.dumps({"commit": {"sha": "c" * 40}})], "final commits/" + "d" * 40: ["", json.dumps({"commit": {"message": "(#6)"}})]}
            self.assertIn(f", {word} 2 (merged 1, tip 1)", floor.room.copies.feed.against(feed.Seen(1, fed, now, None), held, now - 60, asked, False))

    def test_the_numbers_of_what_was_different_are_in_the_line(self):
        """A change closed whose delivery is late, on a list another delivery changed."""
        floor = Floor()
        floor.reading()
        floor.at[0] += 90
        when = floor.when()
        floor.busy.prs[106].update(state="closed", closed_at=when, updated_at=when)
        floor.busy.prs[104].update(title=SECRET, updated_at=when)
        floor.comes(*change(floor.busy, 104))
        floor.reading(2)
        self.assertRegex(floor.said[-1], r"; different changes 106, requests 106[.;]")
        self.assertNotIn(SECRET, floor.said[-1])
        count = AddedUp.script(self)
        self.assertIn("what was different, by GitHub's numbers:\n  project 1: 2026-03-10T08:00:01 changes 106, requests 106\n", count.words(count.total(["2026-03-10T08:00:01 " + floor.said[-1]])))

    def test_only_a_number_is_said_of_what_was_different_and_thirty_at_most(self):
        path = "pulls?state=open"
        for ours, theirs, wrong in (([{"number": 5, "title": "a"}], [{"number": 5, "title": "b"}], {("changes", 5)}), ([{"number": 5, "id": 9, "state": "open"}], [], {("changes", 5)}),
                                    ([{"sha": SECRET, "a": 1}], [{"sha": SECRET, "a": 2}], set()), ([{"id": SECRET, "a": 1}], [{"id": SECRET, "a": 2}], set())):
            found, which = set(), {path: ["", json.dumps(ours)]}
            out, _ = feed.compare(feed.Folded(which, [], {name: set() for name in feed.NEEDS}, {path}, set(), False), {path: ["", json.dumps(theirs)]}, 1e9, {}, None, None, found)
            self.assertEqual((out, found), ({"different": {"changes": 1}}, wrong))
        found, one = set(), {"pulls/5": ["", json.dumps({"number": 5, "id": 9, "title": "a"})]}      # (a change's own answer, not a list's)
        feed.compare(feed.Folded(one, [], {name: set() for name in feed.NEEDS}, {"pulls/5"}, set(), False), {"pulls/5": ["", json.dumps({"number": 5, "id": 9, "title": "b"})]}, 1e9, {}, None, None, found)
        self.assertEqual(found, {("change", 5)})
        fed = feed.Fed(["example/shop", True], [], {}, {"run": 1}, None)
        said = feed.line(1, fed, {"different": {"runs": 40}}, 0, False, None, (), {("runs", 10 ** 11 + n) for n in range(40)})
        count = AddedUp.script(self)
        self.assertEqual((len(count.read(said)["which"].split(", ")), feed.WRONG_SAID, count.WRONG_SAID), (30, 30, 30))

    def test_what_happened_is_said_in_fixed_words(self):
        floor = Floor()
        floor.reading()
        floor.at[0] += 90
        when = floor.when()
        floor.comes(*change(floor.busy, 104, "closed", state="closed", merged_at=when, closed_at=when, updated_at=when))
        floor.comes(*request(floor.busy, 11, "labeled", labels=[{"name": "another"}], updated_at=when))
        floor.comes(*request(floor.busy, 12, updated_at="2020-01-01T00:00:00Z"))
        floor.reading()
        saw = floor.said[-1].partition("; saw ")[2]
        self.assertEqual(saw, "merged 1, labels 1, old 1.")
        floor.at[0] += 2 * 86_400
        floor.comes(*change(floor.busy, 106, "synchronize", head={"sha": "9" * 40, "ref": "renamed", "repo": {"full_name": "someone/shop"}}, updated_at=floor.when()))
        floor.reading()
        saw = floor.said[-1].partition("; saw ")[2]
        for words in ("new version 1", "branch renamed 1", "from a fork 1", "after a quiet day 1"):
            self.assertIn(words, saw)
        self.assertEqual({re.sub(r" \d+$", "", one) for one in saw.rstrip(".").split(", ")} - set(feed.SAW), set())

    def test_what_no_delivery_told_of_is_counted(self):
        floor = Floor()
        floor.reading()
        floor.at[0] += 90
        floor.comes(*request(floor.busy, 11, title="New", updated_at=floor.when()))
        floor.busy.issues[11].update(title="New", updated_at=floor.when())
        floor.busy.issues[12].update(title="Nobody said so", updated_at=floor.when())
        floor.at[0] += 30
        floor.reading()
        self.assertRegex(floor.said[-1], r"untold [1-9]")

    def test_what_would_have_looked_better_is_counted_apart(self):
        ours = {"number": 1, "state": "open", "draft": False, "labels": [], "head": {"sha": SHA}}
        self.assertFalse(feed.better(ours, dict(ours)))
        for theirs in ({"draft": True}, {"state": "closed"}, {"labels": [{"name": "x"}]}, {"head": {"sha": "b" * 40}}, {"body": "·"}):
            self.assertTrue(feed.better(ours, {**ours, **theirs}), theirs)

    def test_it_is_done_once_the_reading_is_everybodys(self):
        """On Lambda: after the lease is given back, so that no page waits for it."""
        floor = Floor()
        floor.reading()
        floor.comes(*change(floor.busy, 104, title="New", updated_at=floor.when(-60)))
        floor.room.later = True
        floor.reading()
        self.assertEqual(floor.said, [])
        floor.room.compare()
        self.assertEqual(len(floor.said), 1)

    def test_a_merge_told_of_by_a_push(self):
        floor = Floor()
        floor.reading()
        held = {**floor.held(), "branches/main": ['W/"1"', json.dumps({"commit": {"sha": SHA}})]}
        push = delivery(floor.busy, "push", None, ref="refs/heads/main", before=SHA, after="b" * 40, commits=[{"id": "b" * 40, "message": "Merge pull request #100 from x (#100)"}])
        push[1]["repository"]["pushed_at"] = int(floor.clock())
        floor.comes(*push)
        folded = floor.folded(held)
        self.assertEqual((of(folded.answers, "branches/main"), of(folded.answers, "final commits/" + "b" * 40)), ({"commit": {"sha": "b" * 40}}, {"commit": {"message": "(#100)"}}))
        self.assertTrue(folded.pushed and {n for n in range(100, 112)} <= folded.needs["changes"])      # any open change may clash with it
        push[1]["before"] = "c" * 40                     # one was missed between them: asked
        floor.fed_.held.pop("fed/1")
        floor.comes(*push)
        self.assertIn("branches/main", floor.folded(held).asked)


class Loaded(unittest.TestCase):
    def test_a_floor_not_given_it_loads_nothing_of_it_and_it_never_loads_the_copy(self):
        import subprocess
        done = subprocess.run([sys.executable, "-c", "import sys; from factory import app, on_lambda, shared, served, copied, github_events; print('factory.feed' in sys.modules)"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "False"), done.stderr)
        for name in ("feed.py", "fields.py", "github_events.py"):
            found = [a.name for n in ast.walk(ast.parse((ROOT / "factory" / name).read_text(encoding="utf-8"))) if isinstance(n, ast.ImportFrom) for a in n.names]
            # The same one use as in tests/test_copied.py (`test_what_hears_from_github_may_delete_a_copy_and_nothing_else`), on the owner's word.
            self.assertEqual({"copied", "shared", "decide", "intake"} & set(found), {"copied"} if name == "github_events.py" else set(), name)
            self.assertLessEqual(found.count("copied"), 1)



class AddedUp(unittest.TestCase):
    """hosting/feed_count.py: the floor's lines, added up."""
    LINE = "2026-03-10T08:00:0{} Feed of 1, {}: told 3 (change 2, request 1), rows 3, missed 0; same 2 (changes 1, requests 1), asked 0, later 0, behind 1 (request 1), untold 0, different 0; better 0; behind 11; saw merged 1, old 2.\n"

    def counted(self, text, *more):
        done = subprocess.run([sys.executable, str(ROOT / "hosting" / "feed_count.py"), *more], input=text, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr), (0, ""))
        return done.stdout

    def test_what_the_floor_writes_is_what_it_reads(self):
        sys.path.insert(0, str(ROOT / "hosting"))
        self.addCleanup(sys.path.remove, str(ROOT / "hosting"))
        import feed_count
        self.assertEqual((feed_count.KINDS, feed_count.OUTCOMES, feed_count.SAW), (tuple(feed.KINDS), feed.OUTCOMES, feed.SAW))
        self.assertEqual(set(feed_count.PLACES), {name for _, name in feed.PLACES} | {"other"})
        fed = feed.Fed(["example/shop", True], [], {}, dict.fromkeys(feed.KINDS, 2), 5.0)
        written = feed.line(1, fed, {name: {"changes": 1, "tip": 2} for name in feed.OUTCOMES}, 4, True, dict.fromkeys(feed.SAW, 3), {107, 9}, {("tip", 7), ("changes", 12), ("changes", 9)})
        one = feed_count.read(written)
        self.assertEqual((one["told"], one["saw"], one["better"], one["missed"], one["whole"]), (fed.told, dict.fromkeys(feed.SAW, 3), 4, 1, True))
        self.assertEqual(one["by"], {name: {"all": 3, "changes": 1, "tip": 2} for name in feed.OUTCOMES})
        self.assertEqual((one["late"], one["which"]), ([9, 107], "changes 9, changes 12, tip 7"))
        self.assertTrue(feed_count.read(written + " It could not be taken out, and is folded again.")["again"])

    def script(self):
        sys.path.insert(0, str(ROOT / "hosting"))
        self.addCleanup(sys.path.remove, str(ROOT / "hosting"))
        import feed_count
        return feed_count

    GOOD = "2026-03-10T08:00:01 Feed of 1, part: told 3 (change 2, request 1), rows 3, missed 0; same 2 (changes 1, requests 1), asked 0, later 0, behind 0, untold 0, different 5 (changes 5); better 2."

    def test_a_line_that_is_not_exactly_the_floors_is_never_read_as_nothing_wrong(self):
        count, good = self.script(), self.GOOD
        self.assertEqual(count.total([good])["by"]["different"]["all"], 5)
        forged = "Feed of 1, whole: told 500 (change 500), rows 9, missed 0; same 9 (changes 9), asked 0, later 0, behind 0, untold 0, different 0; better 0."
        self.assertEqual(count.total(["2026-03-10T08:00:02 " + forged])["lines"], 1)
        bad = {
            "inside other text": f"2026-03-10T08:00:02 A request path /x?q={forged}", "after a word": f"2026-03-10T08:00:02 x {forged}", "after other text in the stream's place": f"2026-03-10T08:00:02 2026/03/10/a b {forged}",
            "two spaces": good.replace("different 5", "different  5"), "different twice": good.replace("different 5 (changes 5)", "different 5 (changes 5), different 0"),
            "junk between": good.replace("untold 0, different 5 (changes 5)", "untold 0 | DIFFERENT 5"), "outcomes missing": good.replace(", asked 0, later 0, behind 0, untold 0, different 5 (changes 5)", ""),
            "different missing": good.replace(", different 5 (changes 5)", ""), "another order": good.replace("asked 0, later 0", "later 0, asked 0"),
            "not its parts": good.replace("different 5 (changes 5)", "different 0 (changes 5)"), "less than its parts": good.replace("different 5 (changes 5)", "different 4 (changes 5)"), "no parts": good.replace("different 5 (changes 5)", "different 5"),
            "told not its parts": good.replace("told 3 (", "told 9 ("), "a part twice": good.replace("(changes 5)", "(changes 2, changes 5)"), "a part of none": good.replace("(changes 5)", "(changes 5, runs 0)"), "text after it": good + " trailing",
            "a space after it": good + " ", "a huge number": good.replace("told 3 (change 2, request 1)", f"told {'9' * 400} (change {'9' * 400})"), "other digits": good.replace("rows 3", "rows \u0663"),
            "no date": good[20:], "a day there is not": good.replace("2026-03-10", "2026-13-40"), "two dates": "2020-01-01T00:00 " + good, "a date with no seconds": good.replace("08:00:01", "08:00"),
            **{f"what was different, {name}": good.replace("better 2.", f"better 2; different {words}.") for name, words in (("no number", "changes"), ("of nothing counted", "runs 5"), ("not in order", "changes 9, changes 5"),
                                                                                                                         ("twice", "changes 5, changes 5"), ("other words", "changes 5 x"), ("not its place", "changes 5; behind 5"), ("zero", "changes 0"), ("a zero first", "changes 05"),
                                                                                                                         ("more than the floor writes", ", ".join(f"changes {n}" for n in range(1, 32))))}}
        for name, line in bad.items():
            for dates in ({}, {"since": "2026-01-01T00:00"}, {"until": "2027-01-01T00:00"}):
                with self.subTest(name, **dates):
                    found = count.total([line], **dates)
                    self.assertEqual((found["not read"], found["lines"], sum(found["told"].values())), (1, 0, 0))

    def test_the_date_is_the_one_before_it_and_the_same_line_counts_once(self):
        count, good = self.script(), self.GOOD
        self.assertEqual(count.total([good, good + "\n", good.replace("08:00:01", "08:00:02")])["lines"], 2)
        self.assertEqual(count.total([good, good])["twice"], 1)
        long = good.replace("08:00:01 ", "08:00:01.123000+00:00 2026/03/10/floor[$LATEST]0123456789abcdef ")      # (as `aws logs tail` writes it without --format short)
        self.assertEqual((count.total([long])["lines"], count.total([long])["first"]), (1, "2026-03-10T08:00:01"))
        self.assertEqual(count.total([good], since="2026-03-11T00:00")["lines"], 0)

    def test_one_that_goes_on_being_behind_is_listed(self):
        count = self.script()
        line = lambda at, numbers, project=1: f"2026-03-10T08:{at} Feed of {project}, part: told 1 (request 1), rows 1, missed 0; same 0, asked 0, later 0, behind 1 (requests 1), untold 0, different 0; better 0; behind {numbers}."      # noqa: E731
        found = count.total([line("00:00", "11, 12"), line("00:40", "12"), line("01:00", "12"), line("01:01", "11"), line("09:00", "12", 2)])
        self.assertEqual(count.repeats(found), [("1", 11, "2026-03-10T08:00:00", "2026-03-10T08:01:01")])
        self.assertIn("behind in two readings more than a minute apart: 1\n  number 11 of project 1: 2026-03-10T08:00:00 to 2026-03-10T08:01:01\n", count.words(found))
        good = line("00:00", "11")
        for bad in (line("00:00", "12, 11"), line("00:00", "11, 11"), line("00:00", "x"), good.replace("; behind 11", ""), good.replace("behind 1 (requests 1)", "behind 0"), good.replace("behind 1 (requests 1), ", "")):
            self.assertEqual(count.total([bad])["not read"], 1, bad)

    def test_numbers_that_were_behind_with_none_counted_are_read_as_the_floor_writes_them(self):
        """An answer counts once, by what was worst in it: a list with one thing behind and another closed with no delivery is `different`."""
        count, floor = self.script(), Floor()
        floor.reading()
        floor.at[0] += 90
        floor.comes(*change(floor.busy, 104, "edited", title="GitHub does not say so yet", updated_at=floor.when()))
        floor.busy.prs[106].update(state="closed", closed_at=floor.when(200), updated_at=floor.when(200))
        floor.reading()
        self.assertRegex(floor.said[-1], r"behind 0, untold 2 \(.*\), different 2 \(.*\); better 2; behind 104; different changes 106, requests 106\.")
        found = count.total([self.GOOD[:20] + floor.said[-1]])
        self.assertEqual((found["not read"], found["by"]["different"]["all"], found["better"], list(found["late"])), (0, 2, 2, [("1", 104)]))

    def test_thirty_numbers_at_most_are_written(self):
        count, fed = self.script(), feed.Fed(["example/shop", True], [], {what: [] for what in feed.NEEDS}, {}, None)
        for n in (30, 31, 400):
            written = feed.line(1, fed, {"behind": {"requests": 1}}, 0, False, None, set(range(1, n + 1)))
            self.assertEqual(count.read(written)["late"], list(range(1, 31)), n)

    def test_the_next_line_is_put_beside_one_that_was_different_and_is_as_clean_after_a_fault(self):
        """Why the guide asks when the delivery came: a late one and a fault of the fold are followed by the same."""
        count = self.script()

        def play(late):
            floor, real = Floor(), feed._View.place
            floor.reading()
            floor.at[0] += 90
            when = floor.when()
            floor.busy.prs[106].update(state="closed", closed_at=when, updated_at=when)
            closed = change(floor.busy, 106, "closed")
            with mock.patch.object(feed._View, "place", real if late else lambda one, what, n, value: real(one, what, n, {**value, "state": "open", "closed_at": None} if what == "pulls" and n == 106 else value)):
                floor.busy.prs[104].update(title="Another, told of", updated_at=when)
                floor.comes(*(change(floor.busy, 104) if late else closed))
                floor.reading(2)
            floor.at[0] += 9
            floor.comes(*closed)                         # late; or another about it, for a label put on since
            floor.reading(2)
            return count.total(f"2026-03-10T08:00:{at:02} {said}" for at, said in enumerate(floor.said[-2:]))
        for late in (True, False):
            found = play(late)
            ((first, after),) = count.followed(found)
            self.assertTrue(first[2] and first[3], late)
            self.assertEqual((first[1][-2:], after[1][-2:], after[2:]), ("00", "01", (0, 0, 0, {"change": 1}, 1)), late)
        self.assertRegex(count.words(found), r"lines with `different` or `better`: 1\n  project 1: 2026-03-10T08:00:00 different \d, better 1, missed \d, told change 1; next: 2026-03-10T08:00:01 different 0, better 0, missed 0, told change 1, old 1\n")
        self.assertIsNone(count.followed(count.total([self.GOOD, self.GOOD.replace("Feed of 1,", "Feed of 2,").replace("08:00:01", "08:00:09")]))[0][1])      # another project's is no next
        none = "2026-03-10T08:00:03 Feed of 1, part: told 0, rows 0, missed 0; same 0, asked 0, later 0, behind 0, untold 0, different 0; better 0."
        self.assertIsNone(count.followed(count.total([self.GOOD, none]))[0][1])      # nor is one that told of nothing

    def test_the_same_of_a_line_that_counted_answers_is_left_out_and_all_else_of_it_counts(self):
        count, new = self.script(), self.GOOD.replace("same 2 (changes 1, requests 1)", "same 2 (change 1, request 1) of told rows").replace("08:00:01", "08:00:02")
        found = count.total([self.GOOD, new])
        self.assertEqual((found["lines"], found["told"]["change"], found["by"]["same"]["all"], found["by"]["different"]["all"], found["same before"]), (2, 4, 2, 10, 1))
        self.assertIn(" same=2 samework=2 ", count.proof(found))
        self.assertIn("lines of before 0.160.16 whose `same` is left out: 1 ", count.words(found))
        self.assertEqual((count.OF_ROWS, count.COUNT), (feed.OF_ROWS, feed.COUNT))
        between = new.replace(" of told rows", " of rows")      # of 0.160.14 and 0.160.15: a merge could count twice
        self.assertEqual([count.total([between])[name] for name in ("lines", "same before", "not read")] + [count.total([between])["by"]["same"]["all"]], [1, 1, 0, 0])
        self.assertEqual(count.total([between.replace(" behind 0,", "")])["not read"], 1)
        for bad in (new.replace(" of told rows", " of told  rows"), new.replace(" of told rows", " of told rows of rows"), self.GOOD.replace("asked 0", "asked 0 of told rows"), new.replace(" behind 0,", "")):
            self.assertEqual(count.total([bad])["not read"], 1, bad)

    def test_steps_made_on_purpose_are_counted_apart(self):
        """[M11] By the window written down beforehand, and the project."""
        count = self.script()
        line = lambda at, project, same, missed=0: f"2026-03-10T{at}:00 Feed of {project}, part: told 1 (change 1), rows 1, missed {missed}; same {same} (change {same}) of told rows, asked 0, later 0, behind 0, untold 0, different 0; better 0."      # noqa: E731
        given = [line("08:00", 1, 1), line("09:00", 1, 2, 1), line("09:30", 2, 4, 1), line("10:00", 1, 8), "2026-03-10T09:10:00 Feed of 2: could not be compared (KeyError).", "2026-03-10T09:20:00 Feed of x"]
        window = {"since": "2026-03-10T09:00", "until": "2026-03-10T10:00"}
        said = lambda **more: [count.total(given, **more)[name] for name in ("lines", "failed", "not read")] + [count.total(given, **more)["by"]["same"]["all"]]      # noqa: E731
        self.assertEqual([said(), said(**window), said(**window, project="2"), said(**window, project="1"), said(project="1")], [[4, 1, 1, 15], [2, 1, 1, 6], [1, 1, 1, 4], [1, 0, 1, 2], [3, 0, 1, 11]])
        self.assertEqual([one[0] for one in count.missed(given, only="2")], ["2"])
        told = self.counted("\n".join(given), "--since", window["since"], "--until", window["until"], "--project", "2")
        self.assertIn(" same=4 samework=4 ", told)
        self.assertNotIn("project 1:", told)
        for wrong in ("x", "0", "1 2"):
            self.assertEqual(subprocess.run([sys.executable, str(ROOT / "hosting" / "feed_count.py"), "--project", wrong], input="", capture_output=True, text=True, timeout=60).returncode, 2, wrong)

    def test_a_line_of_before_is_left_out_and_said(self):
        count, old = self.script(), self.GOOD.replace(" behind 0,", "")
        found = count.total([self.GOOD, old])
        self.assertEqual((found["lines"], found["old"], found["not read"], found["told"]["change"]), (1, 1, 0, 2))
        self.assertIn("lines of before 0.160.0, left out: 1 ", count.words(found))
        self.assertEqual(count.total([old.replace("better 2.", "better 2; saw old 1.")])["not read"], 1)      # (none was ever written so)

    def test_what_may_explain_a_missed_is_put_beside_it_and_explains_nothing_by_itself(self):
        """[M10]"""
        count, guid = self.script(), "0123abcd-4567-89ab-cdef-0123456789ab"
        self.assertEqual(count.CAUSES, (feed.AFRESH, feed.MINUTE, feed.HOUR, feed.FULL))
        floors = lambda at, missed, project=1: f"2026-03-10T08:{at} Feed of {project}, part: told 1 (request 1), rows 1, missed {missed}; same 0, asked 0, later 0, behind 0, untold 0, different 0; better 0."      # noqa: E731
        afresh = lambda at: f"2026-03-10T08:{at} feed: request: kept, begun afresh (1 rows, 0 numbers) {guid}"      # noqa: E731
        share = "2026-03-10T08:09:30 feed: suite: past the minute's share"
        given = [floors("05:00", 0), floors("10:00", 1), floors("20:00", 1), floors("10:00", 1, 2), afresh("03:59"), afresh("04:01"), afresh("09:00"), share, afresh("10:01"), "2026-03-10T08:09:10 feed: request: kept (1 rows, 0 numbers) " + guid,
                 "2026-03-10T08:09:11 feed: push: nobody has looked", afresh("09:12") + " " + SECRET, "2026-03-10T08:09:13 x " + afresh("09:13")[20:], "2026-13-40T08:09:14 " + afresh("09:14")[20:]]
        early, late = [afresh("03:59"), afresh("04:01")], [afresh("09:00"), share]
        self.assertEqual(count.missed(given), [("1", "2026-03-10T08:10:00", [early[1], *late]), ("1", "2026-03-10T08:20:00", [*late, afresh("10:01")]), ("2", "2026-03-10T08:10:00", [*early, *late])])      # (to each: what came since a minute before the one before it)
        self.assertEqual(count.missed(given, since="2026-03-10T08:15"), [("1", "2026-03-10T08:20:00", [*late, afresh("10:01")])])
        self.assertEqual(count.total(given)["not read"], 0)
        said = self.counted("\n".join(given))
        self.assertIn(f"  project 1: 2026-03-10T08:20:00\n    {late[0]}\n    {late[1]}\n    {afresh('10:01')}\n", said)
        self.assertRegex(said, r" doubts=3 explained=0 ")      # it is a person who explains
        self.assertNotIn(SECRET, said)
        self.assertIn("  project 1: 2026-03-10T08:10:00: nothing", self.counted(floors("10:00", 1)))
        self.assertNotIn("what may explain", self.counted(floors("10:00", 0)))

    def test_long_lines_are_read_at_once(self):
        count, began = self.script(), time.monotonic()
        for more in ("Feed of 1, part: told 1 (" + "a, " * 20000 + ")", "Feed of 1, part: told 1 (" + "a 1, " * 20000, "Feed of 1, part: told 1 (" + "a " * 20000, "Feed of 1, part: told 1 (change 1), rows 1, missed 0; " + "same 1 (" * 5000):
            self.assertEqual(count.total([self.GOOD[:20] + more])["not read"], 1)
        self.assertLess(time.monotonic() - began, 2)

    def test_it_adds_them_up_and_says_nothing_else_of_what_is_there(self):
        given = self.LINE.format(1, "part") + self.LINE.format(5, "whole") + f"2026-03-10T08:00:04 Feed of 1: could not be compared (RuntimeError).\nFeed of {SECRET}\n{SECRET}\n" \
            + self.LINE.format(6, "part").replace("merged 1", f"{SECRET} 1")
        said = self.counted(given)
        for words in ("2 lines (1 whole, 2 with deliveries), 1 projects, 2026-03-10T08:00:01 to 2026-03-10T08:00:05", "deliveries compared: 6", "  change: 4", "  behind: 2 (request 2)", "  merged: 2", "  old: 4",
                      "could not be compared: 1", "lines that could not be read: 2"):
            self.assertIn(words, said)
        self.assertNotIn(SECRET, said)
        self.assertIn("deliveries compared: 3", self.counted(given, "--since", "2026-03-10T08:00:03"))
        self.assertIn("deliveries compared: 3", self.counted(given, "--until", "2026-03-10T08:00:03"))


if __name__ == "__main__":
    unittest.main()
