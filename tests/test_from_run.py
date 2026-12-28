"""The gate, the reviewer and the leftovers started by `workflow_run`: which pull request the finished run was about is
found through the API from what GitHub put in the event, and nothing the run itself made or said is believed."""
import pathlib
import contextlib
import io
import json
import os
import tempfile
import unittest
import urllib.parse
from unittest import mock

from factory import from_run, leftovers, review_gate
from test_leftovers import HEAD as MERGED_HEAD, Shop
from test_review_gate import BILLING, DOCS, HEAD, NEW, FakeGitHub, marker, posted

OURS, FORK, STRANGER = 1, 2, 3            # repository ids: this repository, a contributor's fork, someone else's fork


def run(sha=HEAD, repo_id=FORK, owner="contributor", branch="fix-typo", event="pull_request", title="pull request opened", **more):
    """A `workflow_run` event as GitHub writes it, for a run of the project's pull request workflow."""
    workflow_run = {"event": event, "head_sha": sha, "head_branch": branch, "display_title": title, "pull_requests": [],
                    "name": "factory-pull-request", "conclusion": "success",
                    "head_repository": {"id": repo_id, "full_name": f"{owner}/r", "owner": {"login": owner}}, **more}
    return {"action": "completed", "workflow_run": workflow_run}


@contextlib.contextmanager
def started_by(event, name="workflow_run"):
    with tempfile.TemporaryDirectory() as where:
        path = os.path.join(where, "event.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(event, fh)
        yield {"GITHUB_EVENT_NAME": name, "GITHUB_EVENT_PATH": path, "GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t",
               "GITHUB_OUTPUT": os.path.join(where, "output")}


class Branches(FakeGitHub):
    """The gate's fake GitHub, with pull requests from forks: each pull request comes from a repository (its id and
    owner) and a branch, and can be listed by `head=owner:branch` as GitHub lists them. GitHub's listing of the pull
    requests on a commit leaves out those from forks."""

    def __init__(self, prs, origin=None, **kw):
        super().__init__(prs, **kw)
        self.origin = dict(origin or {})              # number -> (repository id, owner, branch)
        self.listings, self.merged = [], set()
        self.updated = {}                             # number -> when it last changed; by default, its number
        self.others = 0                               # statuses of other names on every commit, before the gate's

    def _from(self, number):
        return self.origin.get(number, (OURS, "o", f"branch-{number}"))

    def _pr(self, number, head=None):
        pr = super()._pr(number, head)
        repo_id, owner, branch = self._from(number)
        pr["head"].update(repo={"id": repo_id, "full_name": f"{owner}/r", "owner": {"login": owner}}, ref=branch, label=f"{owner}:{branch}")
        pr["base"]["repo"]["id"] = OURS
        pr["merged_at"] = "2026-01-15T13:00:00Z" if number in self.merged else None
        pr["updated_at"] = self.updated.get(number, f"2026-01-{number % 28 + 1:02d}T10:00:00Z")
        return pr

    def get(self, path):
        if path.startswith("commits/") and "/status?" in path:
            # GitHub's combined status: the latest of each name, a page at a time (30 when no size is asked for).
            self.paths.append(path)
            self._maybe_fail("status")
            query = urllib.parse.parse_qs(path.split("?", 1)[1])
            size, page = int(query.get("per_page", ["30"])[0]), int(query.get("page", ["1"])[0])
            sha = path.split("/")[1]
            latest = {f"other-{i}": {"context": f"other-{i}", "state": "success", "description": ""} for i in range(self.others)}
            for at, state, description, context in self.statuses:
                if at == sha:
                    latest.pop(context, None)
                    latest[context] = {"context": context, "state": state, "description": description}
            every = list(latest.values())
            return {"statuses": every[(page - 1) * size:page * size], "total_count": len(every)}
        return super().get(path)

    def pages(self, path, limit):
        if path.startswith("pulls?"):
            self.listings.append(path)
            self._maybe_fail("listing")
            query = urllib.parse.parse_qs(path.split("?", 1)[1])
            listed = sorted((self._pr(n) for n in self.prs), key=lambda p: p["updated_at"], reverse=True)   # newest change first
            if "head" in query:
                listed = [p for p in listed if p["head"]["label"] == query["head"][0]]
            return [p for p in listed if p["state"] == query["state"][0]][:limit]
        if path.startswith("commits/") and path.endswith("/pulls"):
            return [p for p in super().pages(path, limit) if p["head"]["repo"]["id"] == OURS]
        return super().pages(path, limit)


class WhatRan(unittest.TestCase):
    def test_what_github_says_about_the_run_is_read_and_nothing_else(self):
        seen = from_run.what_ran(run())
        self.assertEqual(seen, {"sha": HEAD, "repo_id": FORK, "owner": "contributor", "branch": "fix-typo", "hint": "opened"})

    def test_only_a_run_that_a_pull_request_started_is_about_a_pull_request(self):
        for event in ("push", "pull_request_target", "workflow_dispatch", "schedule", "issue_comment", None):
            with self.subTest(event=event):
                self.assertIsNone(from_run.what_ran(run(event=event)))

    def test_a_run_github_does_not_tie_to_a_commit_and_a_repository_is_about_nothing(self):
        broken = [run(sha="abc1234"), run(sha="g" * 40), run(sha=HEAD.upper()), run(sha=None), run(repo_id=True), run(repo_id="2"),
                  run(owner=""), run(branch=""), run(branch=None), {"workflow_run": None}, {}]
        gone = run()
        gone["workflow_run"]["head_repository"] = None                     # a fork deleted since
        for event in broken + [gone]:
            with self.subTest(event=event):
                self.assertIsNone(from_run.what_ran(event))

    def test_the_title_is_only_read_as_one_of_the_known_actions(self):
        for title, hint in (("pull request edited", "edited"), ("pull request closed", "closed"), ("Fix the typo", None),
                            ("pull request closed; rm -rf /", None), ("pull request $(id)", None), (None, None), (7, None)):
            with self.subTest(title=title):
                self.assertEqual(from_run.what_ran(run(title=title))["hint"], hint)

    def test_an_event_that_is_not_a_workflow_finishing_is_not_read(self):
        with started_by(run(), name="pull_request_target") as env:
            with self.assertRaises(from_run.NotUsable):
                from_run.read_event(env)
        with self.assertRaises(from_run.NotUsable):
            from_run.read_event({"GITHUB_EVENT_NAME": "workflow_run"})


class Finding(unittest.TestCase):
    def test_the_pull_request_is_the_one_whose_head_is_the_commit_from_that_repository(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        self.assertEqual([p["number"] for p in from_run.pulls(gh, from_run.what_ran(run()))], [7])
        self.assertEqual(gh.listings, ["pulls?state=open&head=contributor:fix-typo"])

    def test_a_branch_name_reaches_the_query_quoted_and_nowhere_else(self):
        branch = "x&state=closed&head=o:main;$(curl evil)#`id`"
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", branch)})
        found = from_run.pulls(gh, from_run.what_ran(run(branch=branch)))
        self.assertEqual([p["number"] for p in found], [7])
        query = urllib.parse.parse_qs(gh.listings[0].split("?", 1)[1])
        self.assertEqual(query, {"state": ["open"], "head": [f"contributor:{branch}"]})

    def test_a_pull_request_whose_head_has_moved_on_is_not_the_one(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        gh.move(7, NEW)
        self.assertEqual(from_run.pulls(gh, from_run.what_ran(run())), [])

    def test_a_commit_from_another_repository_is_not_this_one_though_the_name_and_commit_match(self):
        # Someone else's fork, under a login and branch that list this pull request: the repository id differs.
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        self.assertEqual(from_run.pulls(gh, from_run.what_ran(run(repo_id=STRANGER))), [])

    def test_closed_pull_requests_are_found_only_when_asked_for(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        gh.close(7)
        seen = from_run.what_ran(run())
        self.assertEqual((from_run.pulls(gh, seen, "open"), [p["number"] for p in from_run.pulls(gh, seen, "closed")]), ([], [7]))
        with self.assertRaises(ValueError):
            from_run.pulls(gh, seen, "all")


class Command(unittest.TestCase):
    def find(self, gh, event, *argv, name="workflow_run"):
        out = io.StringIO()
        with started_by(event, name) as env, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = from_run.main(list(argv), env, gh)
            said = pathlib.Path(env["GITHUB_OUTPUT"]).read_text(encoding="utf-8") if os.path.exists(env["GITHUB_OUTPUT"]) else ""
        return code, said, out.getvalue()

    def test_one_pull_request_is_handed_on_by_its_number(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        self.assertEqual(self.find(gh, run())[:2], (0, "pr=7\n"))

    def test_none_or_more_than_one_hands_on_nothing(self):
        gh = Branches({7: ("main", BILLING, []), 8: ("side", BILLING, [])},
                      {7: (FORK, "contributor", "fix-typo"), 8: (FORK, "contributor", "fix-typo")})
        code, said, out = self.find(gh, run())
        self.assertEqual((code, said), (0, ""))
        self.assertIn("exactly one", out)
        gh.close(7)
        gh.close(8)
        self.assertEqual(self.find(gh, run())[:2], (0, ""))

    def test_the_actions_it_is_told_to_skip_are_skipped_on_the_runs_word_alone(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        for title in ("pull request edited", "pull request closed"):
            with self.subTest(title=title):
                self.assertEqual(self.find(gh, run(title=title), "--skip", "edited,closed")[:2], (0, ""))
        self.assertEqual(gh.listings, [])                                  # nothing was even asked
        # A title that names no action is not a reason to skip: what runs next looks for itself.
        self.assertEqual(self.find(gh, run(title="Fix the typo"), "--skip", "edited,closed")[:2], (0, "pr=7\n"))
        self.assertEqual(self.find(gh, run(), "--skip", "merged")[0], 2)

    def test_anything_but_a_pull_requests_run_hands_on_nothing(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        self.assertEqual(self.find(gh, run(event="push"))[:2], (0, ""))
        self.assertEqual(self.find(gh, run(), name="pull_request_target")[:2], (0, ""))
        self.assertEqual(gh.listings, [])


class Gate(unittest.TestCase):
    def gate(self, gh, event, *argv):
        out = io.StringIO()
        with started_by(event) as env, mock.patch.object(review_gate, "GitHub", return_value=gh), \
                mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stdout(out):
            code = review_gate.main(["--from-event", *argv])
        return code, out.getvalue()

    def test_a_forks_pull_request_gets_its_status_on_its_head(self):
        gh = Branches({7: ("main", BILLING, [posted(marker())])}, {7: (FORK, "contributor", "fix-typo")})
        code, _ = self.gate(gh, run())
        self.assertEqual((code, [(s[0], s[1], s[3]) for s in gh.statuses]), (0, [(HEAD, "success", "independent-review")]))
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        self.assertEqual((self.gate(gh, run(), "--context", "trial")[0], [(s[1], s[3]) for s in gh.statuses]), (0, [("failure", "trial")]))

    def test_the_same_decision_as_when_the_number_is_given(self):
        for files, comments in ((BILLING, []), (BILLING, [posted(marker())]), (DOCS, []), (BILLING, [posted(marker(verdict="findings"))])):
            with self.subTest(files=files, comments=comments):
                found = Branches({7: ("main", files, list(comments))}, {7: (OURS, "o", "work")})
                named = Branches({7: ("main", files, list(comments))}, {7: (OURS, "o", "work")})
                self.gate(found, run(repo_id=OURS, owner="o", branch="work"))
                with mock.patch.object(review_gate, "GitHub", return_value=named), \
                        mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, clear=True), \
                        contextlib.redirect_stdout(io.StringIO()):
                    review_gate.main(["--pr", "7"])
                self.assertEqual(found.statuses, named.statuses)

    def test_a_fork_whose_head_is_also_a_commit_of_this_repository_is_judged_with_the_pull_request_already_on_it(self):
        # #5 is this repository's own, into main, unreviewed. The fork's #9 is the same commit into a side branch
        # with a review. The commit's status is the worse of the two, whichever pull request's run started it.
        gh = Branches({5: ("main", BILLING, []), 9: ("side", BILLING, [posted(marker())])},
                      {5: (OURS, "o", "feature"), 9: (FORK, "contributor", "fix-typo")})
        self.gate(gh, run())
        self.assertEqual([(s[1], "#5 into main" in s[2]) for s in gh.statuses], [("failure", True)])

    def test_a_commit_at_the_head_of_two_pull_requests_from_one_fork_branch_is_judged_for_both(self):
        # GitHub's listing of a commit's pull requests leaves out a fork's, so both come from the branch.
        gh = Branches({7: ("side", DOCS, []), 8: ("main", BILLING, [])},
                      {7: (FORK, "contributor", "fix-typo"), 8: (FORK, "contributor", "fix-typo")})
        self.gate(gh, run())
        self.assertEqual([(s[1], "#8 into main" in s[2]) for s in gh.statuses], [("failure", True)])

    def test_a_pull_request_closed_or_merged_before_the_gate_ran_gets_nothing(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        gh.close(7)
        code, out = self.gate(gh, run())
        self.assertEqual((code, gh.statuses), (0, []))
        self.assertIn("no status set", out)

    def test_a_newer_push_before_the_gate_ran_leaves_the_old_commit_alone(self):
        # The new head has its own run; this one finds no pull request whose head is the commit it was for.
        gh = Branches({7: ("main", BILLING, [posted(marker())])}, {7: (FORK, "contributor", "fix-typo")})
        gh.move(7, NEW)
        self.assertEqual((self.gate(gh, run())[0], gh.statuses), (0, []))

    def test_a_push_while_the_gate_runs_is_followed_to_the_new_head(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        gh.on_write = {1: lambda g: g.move(7, NEW)}
        self.gate(gh, run())
        self.assertEqual([(s[0], s[1]) for s in gh.statuses], [(HEAD, "failure"), (NEW, "failure")])

    def test_a_run_that_names_another_repositorys_commit_or_is_not_a_pull_requests_sets_nothing(self):
        for event in (run(repo_id=STRANGER), run(event="push"), run(event="pull_request_target"), run(sha="0" * 40), run(sha="nonsense")):
            with self.subTest(event=event["workflow_run"]["event"]):
                gh = Branches({7: ("main", DOCS, [])}, {7: (FORK, "contributor", "fix-typo")})
                self.assertEqual((self.gate(gh, event)[0], gh.statuses), (0, []))

    def test_the_runs_title_and_outcome_do_not_matter_to_the_gate(self):
        for more in ({"title": "pull request closed"}, {"title": "anything at all"}, {"conclusion": "failure"},
                     {"conclusion": "skipped"}, {"name": "renamed"}):
            with self.subTest(more=more):
                gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
                self.gate(gh, run(**more))
                self.assertEqual([s[1] for s in gh.statuses], ["failure"])

    def test_a_pull_request_that_changes_only_the_pull_request_workflow_still_needs_a_review(self):
        changed = [{"filename": ".github/workflows/factory-pull-request.yml", "status": "modified"}]
        gh = Branches({7: ("main", changed, [])}, {7: (FORK, "contributor", "fix-typo")})
        self.gate(gh, run())
        self.assertEqual([s[1] for s in gh.statuses], ["failure"])

    def test_a_failed_listing_fails_the_job_and_sets_nothing(self):
        gh = Branches({7: ("main", BILLING, [])}, {7: (FORK, "contributor", "fix-typo")})
        with mock.patch.object(gh, "pages", side_effect=OSError("HTTP 502")):
            with self.assertRaises(OSError):
                self.gate(gh, run())
        self.assertEqual(gh.statuses, [])

    def test_the_number_and_the_event_are_not_both_given(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            review_gate.main(["--pr", "7", "--from-event"])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            review_gate.main([])


class Leftovers(unittest.TestCase):
    class MergedShop(Shop):
        """The leftovers' fake GitHub, with the merged pull request #42 listed under its branch."""
        listed = None

        def pages(self, path, limit):
            if path.startswith("pulls?"):
                self.asked.append(path)
                return self.listed if self.listed is not None else [
                    {"number": 42, "state": "closed", "merged_at": "2026-01-15T13:00:00Z" if self.merged else None,
                     "head": {"sha": MERGED_HEAD, "repo": {"id": FORK}}}]
            return super().pages(path, limit)

    def leftovers(self, gh, event):
        out = io.StringIO()
        with started_by(event) as env, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = leftovers.main(["--from-event"], env, gh)
        return code, out.getvalue()

    def test_a_merged_pull_request_found_from_the_run_gets_its_issue(self):
        code, out = self.leftovers(self.MergedShop(), run(sha=MERGED_HEAD, title="pull request closed"))
        self.assertEqual(code, 0)
        self.assertIn("Leftovers of #42: opened issue #77", out)

    def test_whether_it_merged_is_decided_from_the_api_not_from_the_runs_title(self):
        # With the starter's `if:` taken out, every run comes here: the title says nothing to the program.
        code, out = self.leftovers(self.MergedShop(), run(sha=MERGED_HEAD, title="pull request edited"))
        self.assertIn("Leftovers of #42: opened issue #77", out)
        code, out = self.leftovers(self.MergedShop(merged=False), run(sha=MERGED_HEAD, title="pull request closed"))
        self.assertIn("Nothing to do", out)

    def test_one_closed_without_merging_or_not_found_gets_nothing(self):
        for shop in (self.MergedShop(merged=False), self.MergedShop()):
            with self.subTest(merged=shop.merged):
                event = run(sha=MERGED_HEAD) if not shop.merged else run(sha=MERGED_HEAD, repo_id=STRANGER)
                code, out = self.leftovers(shop, event)
                self.assertEqual((code, shop.sent), (0, []))
                self.assertIn("Nothing to do", out)

    def test_anything_but_a_pull_requests_run_gets_nothing(self):
        shop = self.MergedShop()
        self.assertEqual((self.leftovers(shop, run(sha=MERGED_HEAD, event="push"))[0], shop.sent, shop.asked), (0, [], []))


if __name__ == "__main__":
    unittest.main()
