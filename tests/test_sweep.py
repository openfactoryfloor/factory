"""The gate's sweep: the open pull requests judged as a push would judge them, a status corrected only where it is not
what the gate would set, and nothing else done. And the comment path judging a fork branch's pull requests together."""
import contextlib
import io
import os
import unittest
import urllib.error
from unittest import mock

from factory import review_gate
import made_up_http as httperror
from test_from_run import FORK, OURS, STRANGER, Branches
from test_review_gate import BILLING, DOCS, HEAD, NEW, OLD, marker, posted

CONTEXT = "independent-review"


def sweep(gh, *argv):
    out = io.StringIO()
    with mock.patch.object(review_gate, "GitHub", return_value=gh), \
            mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, clear=True), contextlib.redirect_stdout(out):
        code = review_gate.main(["--sweep", *argv])
    return code, out.getvalue()


def comment_run(gh, number):
    with mock.patch.object(review_gate, "GitHub", return_value=gh), \
            mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "o/r", "GITHUB_TOKEN": "t"}, clear=True), contextlib.redirect_stdout(io.StringIO()):
        return review_gate.main(["--pr", str(number)])


def states(gh):
    return [(s[0][:3], s[1]) for s in gh.statuses]


class Sweep(unittest.TestCase):
    def test_a_pull_request_that_never_got_a_status_gets_one(self):
        gh = Branches({7: ("main", BILLING, [])})
        code, out = sweep(gh)
        self.assertEqual((code, states(gh)), (0, [("aaa", "failure")]))
        self.assertIn("has no status, and should be failure", out)

    def test_a_sweep_that_changes_nothing_writes_nothing(self):
        gh = Branches({7: ("main", BILLING, [posted(marker())]), 8: ("main", DOCS, [])})
        gh.move(8, NEW)
        sweep(gh)
        written = list(gh.statuses)
        self.assertEqual(len(written), 2)
        code, out = sweep(gh)
        self.assertEqual((code, gh.statuses), (0, written))
        self.assertEqual(out.count("is already"), 2)

    def test_a_green_left_standing_by_a_change_of_base_is_put_right(self):
        # The commit was judged green against one base; against the base it now has, it needs a review. With its
        # runs skipped, nothing else would judge it again.
        gh = Branches({7: ("release", BILLING, [])}, {7: (FORK, "contributor", "docs-fix")})
        gh.statuses.append((HEAD, "success", "No code changed: no independent review needed", CONTEXT))
        code, _ = sweep(gh)
        self.assertEqual((code, states(gh)[-1]), (0, ("aaa", "failure")))

    def test_pull_requests_sharing_a_head_are_judged_together_whichever_fork_they_come_from(self):
        # A reviewed pull request from one fork; an unreviewed one from another fork on the same commit, into main.
        gh = Branches({7: ("side", BILLING, [posted(marker())]), 8: ("main", BILLING, [])},
                      {7: (FORK, "contributor", "fix"), 8: (STRANGER, "someone", "copy")})
        gh.statuses.append((HEAD, "success", "Review record for aaaaaaa says pass (a process control, not proof) (high risk: payments)", CONTEXT))
        sweep(gh)
        self.assertEqual(states(gh)[-1], ("aaa", "failure"))
        self.assertIn("#8 into main", gh.statuses[-1][2])

    def test_with_few_commits_every_one_is_judged(self):
        gh = Branches({7: ("main", BILLING, []), 8: ("main", BILLING, []), 9: ("main", BILLING, [])})
        gh.move(8, NEW)
        gh.move(9, OLD)
        code, out = sweep(gh)
        self.assertEqual((code, sorted(s[0][:3] for s in gh.statuses)), (0, ["aaa", "bbb", "ccc"]))
        self.assertNotIn("judged this time", out)

    def test_a_red_is_never_turned_green_by_judging_part_of_a_commits_pull_requests(self):
        # The reviewer's case: #5 needs a review and has not had one; #6 is the same commit from another branch name
        # of the same fork, prose only, into a side branch, and was touched a moment ago. Twenty-five other pull
        # requests changed after #5, so #5 is far down the list. The commit stands at failure, rightly.
        prs = {5: ("main", BILLING, []), 6: ("side", DOCS, [])}
        origin = {5: (FORK, "contributor", "one"), 6: (FORK, "contributor", "two")}
        gh = Branches(prs, origin)
        gh.updated = {5: "2026-01-01T00:00:00Z", 6: "2026-02-01T00:00:00Z"}
        for n in range(100, 125):
            gh.open(n, "main", DOCS, head=f"{n:040x}")
            gh.updated[n] = f"2026-01-20T10:{n - 100:02d}:00Z"
        gh.statuses.append((HEAD, "failure", "earlier", CONTEXT))
        for slot in range(40):
            with self.subTest(slot=slot):
                with mock.patch.object(review_gate.time, "time", return_value=slot * 1800):
                    sweep(gh, "--limit", "4")
                self.assertNotIn((HEAD, "success"), [(s[0], s[1]) for s in gh.statuses])

    def test_every_commit_is_reached_in_turn_whatever_order_the_changes_are_in(self):
        gh = Branches({})
        for n in range(1, 31):
            gh.open(n, "main", BILLING, head=f"{n:040x}")
            gh.updated[n] = "2026-01-15T10:00:00Z" if n > 2 else "2026-03-01T10:00:00Z"   # #1 and #2 always newest
        for slot in range(15):                         # 28 commits taken in turn, 2 at a time: 14 sweeps reach them all
            with mock.patch.object(review_gate.time, "time", return_value=slot * 1800):
                code, out = sweep(gh, "--limit", "4")
        self.assertEqual(len({s[0] for s in gh.statuses}), 30)
        self.assertIn("4 are judged this time", out)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            sweep(gh, "--limit", "0")

    def test_more_open_pull_requests_than_it_will_read_judges_nothing_and_fails(self):
        gh = Branches({7: ("main", BILLING, []), 8: ("main", DOCS, [])})
        gh.move(8, NEW)
        with mock.patch.object(review_gate, "OPEN_CEILING", 1), self.assertRaises(review_gate.TooMany):
            sweep(gh)
        self.assertEqual(gh.statuses, [])

    def test_the_gates_own_status_is_found_among_many_others(self):
        gh = Branches({7: ("main", BILLING, [])})
        gh.others = 140                                # more than one page of other names on the commit
        sweep(gh)
        self.assertEqual(len(gh.statuses), 1)
        code, out = sweep(gh)
        self.assertEqual((code, len(gh.statuses)), (0, 1))
        self.assertIn("is already failure", out)
        self.assertTrue(all("per_page=100" in p for p in gh.paths if "/status?" in p))

    def test_a_pull_request_it_cannot_read_keeps_its_status_and_the_others_are_still_judged(self):
        gh = Branches({7: ("main", BILLING, []), 8: ("main", BILLING, [])})
        gh.move(8, NEW)
        gh.statuses.append((HEAD, "success", "an old pass", CONTEXT))
        real = gh.get

        def refuse(path):
            if path == "pulls/7":
                raise httperror.HTTPError("u", 502, "Bad Gateway", None, None)
            return real(path)
        with mock.patch.object(gh, "get", refuse):
            code, out = sweep(gh)
        self.assertEqual((code, states(gh)), (1, [("aaa", "success"), ("ccc", "failure")]))
        self.assertIn("left as it is", out)

    def test_what_cannot_be_judged_is_an_error_never_a_pass(self):
        gh = Branches({7: ("main", BILLING, [posted(marker())])}, fail_on="comments")
        gh.statuses.append((HEAD, "success", "an old pass", CONTEXT))
        code, _ = sweep(gh)
        self.assertEqual((code, states(gh)[-1]), (1, ("aaa", "error")))

    def test_a_listing_it_cannot_read_fails_the_job_and_writes_nothing(self):
        gh = Branches({7: ("main", BILLING, [])}, fail_on="listing")
        with self.assertRaises(OSError):
            sweep(gh)
        self.assertEqual(gh.statuses, [])

    def test_closed_pull_requests_are_not_judged(self):
        gh = Branches({7: ("main", BILLING, [])})
        gh.close(7)
        code, _ = sweep(gh)
        self.assertEqual((code, gh.statuses, [p for p in gh.paths if p.startswith("pulls/")]), (0, [], []))

    def test_a_look_only_run_writes_nothing(self):
        gh = Branches({7: ("main", BILLING, [])})
        code, out = sweep(gh, "--dry-run")
        self.assertEqual((code, gh.statuses), (0, []))
        self.assertIn("should be failure", out)

    def test_a_token_that_cannot_write_fails_the_job_without_stopping_the_others(self):
        gh = Branches({7: ("main", BILLING, []), 8: ("main", BILLING, [])})
        gh.move(8, NEW)
        tried = []

        def refused(sha, state, description, target_url, context=CONTEXT):
            tried.append(sha)
            raise httperror.HTTPError("u", 403, "Resource not accessible by integration", None, None)
        with mock.patch.object(gh, "set_status", refused):
            code, _ = sweep(gh)
        self.assertEqual((code, sorted(t[:3] for t in tried)), (1, ["aaa", "ccc"]))

    def test_it_sets_statuses_and_nothing_else(self):
        gh = Branches({7: ("main", BILLING, [])})
        self.assertFalse(hasattr(gh, "_request"))       # the fake cannot post: a sweep that tried would fail here
        sweep(gh, "--context", "trial")
        self.assertEqual([(s[1], s[3]) for s in gh.statuses], [("failure", "trial")])

    def test_the_old_entry_point_is_unchanged(self):
        gh = Branches({7: ("main", BILLING, [])})
        self.assertEqual((comment_run(gh, 7), states(gh)), (0, [("aaa", "failure")]))


class CommentOnAForkBranch(unittest.TestCase):
    def test_a_comment_on_either_of_two_pull_requests_from_one_fork_branch_judges_both(self):
        # #8 is prose into main and passes alone; #41 is the same commit into release, where it changes code.
        for asked in (8, 41, 8):
            with self.subTest(asked=asked):
                gh = Branches({8: ("main", DOCS, []), 41: ("release", BILLING, [])},
                              {8: (FORK, "contributor", "fix"), 41: (FORK, "contributor", "fix")})
                gh.fork = True                         # GitHub lists neither for the commit
                comment_run(gh, asked)
                self.assertEqual(states(gh), [("aaa", "failure")])
                self.assertIn("#41 into release", gh.statuses[-1][2])

    def test_two_branch_names_of_one_fork_on_one_commit_are_judged_together_by_every_path(self):
        def made():
            gh = Branches({1: ("main", BILLING, []), 2: ("side", DOCS, [])},
                          {1: (FORK, "contributor", "one"), 2: (FORK, "contributor", "two")})
            return gh
        for asked in (1, 2):
            with self.subTest(path="comment", asked=asked):
                gh = made()
                comment_run(gh, asked)
                self.assertEqual(states(gh), [("aaa", "failure")])
        for branch in ("one", "two"):
            with self.subTest(path="push", branch=branch):
                gh = made()
                from test_from_run import Gate, run
                Gate().gate(gh, run(branch=branch))
                self.assertEqual(states(gh), [("aaa", "failure")])
        with self.subTest(path="sweep"):
            gh = made()
            sweep(gh)
            self.assertEqual(states(gh), [("aaa", "failure")])

    def test_two_forks_on_one_commit_are_judged_together_by_a_comment(self):
        gh = Branches({7: ("side", BILLING, [posted(marker())]), 8: ("main", BILLING, [])},
                      {7: (FORK, "contributor", "fix"), 8: (STRANGER, "someone", "copy")})
        comment_run(gh, 7)
        self.assertEqual(states(gh), [("aaa", "failure")])
        self.assertIn("#8 into main", gh.statuses[-1][2])

    def test_more_open_pull_requests_than_the_gate_will_read_is_an_error_never_a_pass(self):
        gh = Branches({7: ("main", BILLING, [posted(marker())]), 8: ("main", DOCS, [])})
        gh.move(8, NEW)
        with mock.patch.object(review_gate, "OPEN_CEILING", 1):
            self.assertEqual((comment_run(gh, 7), states(gh)), (1, [("aaa", "error")]))

    def test_a_failed_listing_of_open_pull_requests_is_an_error_never_a_pass(self):
        gh = Branches({7: ("main", BILLING, [posted(marker())])}, {7: (FORK, "contributor", "fix")}, fail_on="listing")
        self.assertEqual((comment_run(gh, 7), states(gh)), (1, [("aaa", "error")]))


if __name__ == "__main__":
    unittest.main()
