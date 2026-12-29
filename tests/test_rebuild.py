"""A built change that no longer fits the latest code, rebuilt on it (v0.129.0; docs/BUILDER.md, "When a built change no
longer fits"), with security-read findings 7 to 11: the same "somebody who may write stands behind it" as a revision, a
closed request refused, the door's rules kept by the pull request's own record; the merger counts what it asks, and stops
at two; only a head the builder itself pushed, pushed over with a lease on it; never on unknown mergeability; rebuilds
count against the builds a request may use; and Update branch for a change only behind, where its rules require it."""
import subprocess
import unittest
from unittest import mock

from factory import builder, hoppers
import test_builder as tb
from test_builder import ALICE, BUG, CFG, ENV, NOW, built_pr, model, repo

BOT = {"login": "github-actions[bot]", "type": "Bot", "id": hoppers.OWN_ACCOUNT_ID}
HEAD = "b" * 40


class Clashing(tb.Again):
    """A shop whose one built change clashes with the default branch (or as said), its head pushed by the builder (or not)."""

    def __init__(self, pr=None, mergeable=False, state="dirty", pushed_by=BOT, asked=(), writes=("alice",), giver="alice", **kw):
        super().__init__(pr or built_pr(head=HEAD), **kw)
        self.mergeable, self.state, self.pushed_by, self.writes, self.giver = mergeable, state, pushed_by, writes, giver
        number = next(iter(self.prs))
        self.comments[number] = [{"id": 9 + n, "body": builder.REBUILD_ASKED.format(sha=sha) + "\nAsked.", "created_at": when, "user": BOT}
                                 for n, (sha, when) in enumerate(asked)]

    def get(self, path):
        if path.startswith("pulls/") and path.split("/")[1].isdigit():
            return {**self.prs[int(path.split("/")[1])], "mergeable": self.mergeable, "mergeable_state": self.state, "state": "open",
                    "base": {"ref": "main"}}
        if path.startswith("collaborators/"):
            return {"permission": "write" if path.split("/")[1] in self.writes else "read"}
        return super().get(path)

    def pages(self, path, limit):
        if path.startswith("commits/") and path.endswith("/statuses"):
            return [{"context": builder.PUSHED_CONTEXT, "state": "success", "creator": self.pushed_by}] if self.pushed_by else []
        if path.startswith("issues/") and path.endswith("/events"):
            return [{"event": "labeled", "label": {"name": "factory-go"}, "actor": {"login": self.giver}}]
        return super().pages(path, limit)


class WhatMayBeRebuilt(unittest.TestCase):
    def test_a_change_that_clashes_whose_head_the_builder_pushed(self):
        found = builder.rebuildable(Clashing(), CFG, 3)
        self.assertEqual((found["pr"]["number"], found["item"], found["head"], found["asked"]), (60, 3, HEAD, []))

    def test_otherwise_nothing(self):
        stranger = {**BUG, "user": {"login": "mallory", "type": "User"}, "labels": [{"name": "bug"}, {"name": "factory-go"}]}
        cases = {
            "it can be merged": Clashing(mergeable=True, state="clean"),
            "not known yet (finding 10)": Clashing(mergeable=None, state="unknown"),
            "not a clash": Clashing(mergeable=False, state="blocked"),
            "a head nobody vouched for (finding 9)": Clashing(pushed_by=None),
            "a head somebody else's status names": Clashing(pushed_by={"login": "alice", "type": "User", "id": 7}),
            "a draft": Clashing(pr={**built_pr(head=HEAD), "draft": True}),
            "in the bin": Clashing(pr=built_pr(head=HEAD, labels=("factory-bin",))),
            "its request closed (finding 7)": Clashing(),
            "nobody who may write stands behind it (finding 7)": Clashing(writes=()),
            "its go-ahead given by its opener, who may not write": Clashing(writes=("bob",), giver="mallory"),
            "past the builds its request may use (finding 10)": Clashing(pr=built_pr(head=HEAD, commits=2), asked=((HEAD, "2026-01-15T10:00:00Z"),)),
        }
        cases["its request closed (finding 7)"].open_issues = [{**BUG, "state": "closed"}]
        for name in ("nobody who may write stands behind it (finding 7)", "its go-ahead given by its opener, who may not write"):
            cases[name].open_issues = [stranger]
        for name, gh in cases.items():
            with self.subTest(name):
                self.assertIsNone(builder.rebuildable(gh, CFG, 3))


class TheMergerAsks(unittest.TestCase):
    """builder.next_to_start, which the merge job runs: a clashing change first, counted as it is asked, two at most."""

    def test_it_asks_counts_and_hands_the_item_out(self):
        gh = Clashing()
        self.assertEqual(builder.next_to_start(gh, CFG, NOW), 3)
        ((method, path, body),) = [w for w in gh.wrote if w[1].endswith("/comments")]
        self.assertEqual((method, path), ("POST", "issues/60/comments"))
        self.assertTrue(body["body"].startswith(builder.REBUILD_ASKED.format(sha=HEAD)))
        self.assertIn("(1 of 2)", body["body"])

    def test_two_asked_whatever_the_builder_did_and_then_never_again(self):
        gh = Clashing(asked=((HEAD, "2026-01-14T10:00:00Z"), ("c" * 40, "2026-01-14T11:00:00Z")))
        self.assertIsNone(builder.to_rebuild(gh, CFG, NOW))
        self.assertEqual([w for w in gh.wrote if w[1].endswith("/comments")], [])

    def test_not_asked_again_at_the_same_head_within_the_hour(self):
        recent = (NOW - builder.datetime.timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIsNone(builder.to_rebuild(Clashing(asked=((HEAD, recent),)), CFG, NOW))
        old = (NOW - builder.datetime.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertIsNotNone(builder.to_rebuild(Clashing(asked=((HEAD, old),)), CFG, NOW))      # (the start was refused then: asked once more, counted)

    def test_an_asked_comment_by_anybody_else_counts_for_nothing(self):
        gh = Clashing()
        gh.comments[60] = [{"id": 1, "body": builder.REBUILD_ASKED.format(sha=HEAD), "created_at": "2026-01-15T10:00:00Z", "user": ALICE}] * 2
        self.assertIsNotNone(builder.to_rebuild(gh, CFG, NOW))


class TheBuilderRebuilds(unittest.TestCase):
    def test_built_again_from_its_words_on_the_latest_code_and_pushed_with_a_lease(self):
        work = repo()
        gh = Clashing()
        call = model()
        result = builder.build(gh, ENV, work, CFG, now=NOW, call=call, only=3)
        self.assertEqual((result["action"], result["pr"], result["item"], result["head"]), ("rebuild", 60, 3, HEAD))
        self.assertIn("NO LONGER FITS", call.prompt)
        self.assertNotIn("YOU HAVE BUILT THIS BEFORE", call.prompt)                          # (that is a revision's, on the old change)
        self.assertIn("Take refunds off the total.", call.prompt)                          # the request's own words
        subprocess.run(["git", "-C", work, "reset", "-q", "--hard"], check=True)
        pushed = []

        def run(command, **more):
            if "push" in command:
                pushed.append(command)
                return subprocess.CompletedProcess(command, 0, "", "")
            return subprocess.run(command, **more)
        statuses = []
        gh.set_status = lambda sha, state, said, url, context: statuses.append((sha, context))
        said = builder.record(gh, result, work, CFG, "main", now=NOW, run=run, run_gate=lambda: 0)
        self.assertEqual(said, "Rebuilt pull request #60 on the latest code.")
        ((*_, lease, remote, ref),) = pushed
        self.assertEqual((lease, remote, ref), (f"--force-with-lease=refs/heads/factory/item-3:{HEAD}", "origin", "HEAD:refs/heads/factory/item-3"))
        new = subprocess.run(["git", "-C", work, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        self.assertEqual(statuses, [(new, builder.PUSHED_CONTEXT)])                          # what lets it be rebuilt again later
        self.assertIn("Rebuilt on the latest code", [w for w in gh.wrote if w[1] == "issues/60/comments"][0][2]["body"])
        log = subprocess.run(["git", "-C", work, "log", "--format=%s"], capture_output=True, text=True).stdout.split("\n")
        self.assertEqual(log[1], "start")                                                     # on the default branch's code, not the old branch

    def test_the_record_job_asks_again_and_records_nothing_where_it_no_longer_holds(self):
        result = {"action": "rebuild", "pr": 60, "item": 3, "head": HEAD, "patch": "x", "title": "t", "summary": [], "untested": ""}
        for name, gh in {"mended meanwhile": Clashing(mergeable=True, state="clean"), "another commit on it": Clashing(pr=built_pr(head="c" * 40)),
                         "nobody stands behind it": Clashing(writes=())}.items():
            if name == "nobody stands behind it":
                gh.open_issues = [{**BUG, "user": {"login": "mallory", "type": "User"}, "labels": [{"name": "bug"}, {"name": "factory-go"}]}]
            with self.subTest(name):
                said = builder.record(gh, result, "/nowhere", CFG, "main", now=NOW, run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("git")))
                self.assertIn("nothing recorded", said)
                self.assertEqual(gh.wrote, [])

    def test_a_door_requests_rules_hold_by_the_pull_requests_own_record(self):
        record = hoppers.DOOR_RECORD.format(how="person")
        gh = Clashing(pr={**built_pr(head=HEAD), "body": f"Fixes #3\n{record}\n" + hoppers.REQUESTER_MARK.format(who="alice")})
        found = builder.rebuildable(gh, CFG, 3)
        self.assertTrue(builder.door_item(found["issue"], found["pr"]))                     # the issue's mark deleted: still a door request


class UpdateBranch(unittest.TestCase):
    """The merger, for a built change only behind where the rules require it to be up to date: GitHub's Update branch."""

    def run_merger(self, ref="factory/item-3", state="behind"):
        from test_merger import GitHub, run
        gh = GitHub({"head": {"sha": "a" * 40, "ref": ref, "repo": {"id": 1, "full_name": "example/shop"}}, "mergeable_state": state})
        real = gh.get
        gh.get = lambda path: {"state": "open", "body": "An ordinary issue."} if path == "issues/3" else real(path)
        asked = []
        asker = gh.builder()
        asker._request = lambda method, path, body=None: asked.append((method, path, body))
        said, *_ = run(gh=gh, asker=asker)
        return said, asked

    def test_a_built_change_only_behind_is_brought_up_to_date_at_its_head(self):
        said, asked = self.run_merger()
        self.assertEqual(asked, [("PUT", "pulls/7/update-branch", {"expected_head_sha": "a" * 40})])
        self.assertIn("asked GitHub to bring it up to date", said)

    def test_anybody_elses_change_is_not(self):
        said, asked = self.run_merger(ref="feature")
        self.assertEqual(asked, [])


if __name__ == "__main__":
    unittest.main()
