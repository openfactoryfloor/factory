import contextlib
import io
import os
import sys
import tempfile
import unittest

from factory import release, watch
from tests.test_release import HEAD, Hub

W, N, U = watch.WELL, watch.NOT_WELL, watch.UNKNOWN
RULES = """
spec: factory/0.1
branch: main
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
lines:
  - id: api
    feeds: [api/**]
    workflow: deploy.yml           # (v0.124.0: the watch looks for later releases before an undo, in the line's release workflow)
    stations:
      - gate:
          unattended: true
          hold_when:
            - open_action: watch-failed
people:
  action_needed: [octocat]
"""


class Clock:
    def __init__(self):
        self.now, self.slept = 0.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def looks(*seen):
    """A `look` that answers from a script: each entry is the answer to one call; the last repeats."""
    calls, answers = [], list(seen)

    def look(command, timeout):
        calls.append(command)
        return answers.pop(0) if len(answers) > 1 else answers[0]
    look.calls = calls
    return look


class Loop(unittest.TestCase):
    def go(self, *seen, minutes=30, every=5, confirm=2, lost=3):
        clock, answers = Clock(), list(seen)
        look = lambda: answers.pop(0) if len(answers) > 1 else answers[0]      # noqa: E731
        with contextlib.redirect_stdout(io.StringIO()):
            return watch.watch(look, minutes, every, confirm, lost, clock, clock.sleep), clock

    def test_well_to_the_end(self):
        (outcome, n), clock = self.go(W)
        self.assertEqual((outcome, n), (watch.FINE, 7))            # at 0, 5, ... 30 minutes
        self.assertEqual(clock.now, 30 * 60)

    def test_one_bad_look_is_not_enough(self):
        (outcome, n), clock = self.go(W, N, W)
        self.assertEqual(outcome, watch.FINE)
        self.assertEqual(clock.slept[1], watch.SOON)               # it looked again a minute after the bad look

    def test_two_bad_looks_in_a_row_is_gone_wrong(self):
        self.assertEqual(self.go(W, N, N)[0], (watch.WENT_WRONG, 3))
        self.assertEqual(self.go(N, W, N, W)[0][0], watch.FINE)    # not in a row
        self.assertEqual(self.go(N, U, N)[0][0], watch.WENT_WRONG) # a look that could not tell does not clear a bad one

    def test_three_looks_that_could_not_tell_is_lost(self):
        self.assertEqual(self.go(W, U, U, U)[0], (watch.LOST, 4))
        self.assertEqual(self.go(U, U, W)[0][0], watch.FINE)

    def test_the_end_does_not_cut_a_doubt_short(self):
        (outcome, n), clock = self.go(N, N, minutes=0.01, confirm=2)
        self.assertEqual(outcome, watch.WENT_WRONG)
        (outcome, n), clock = self.go(N, W, minutes=0.01)
        self.assertEqual((outcome, n), (watch.FINE, 2))


class Command(unittest.TestCase):
    def test_how_a_command_ended_is_all_that_is_read(self):
        py = sys.executable
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(watch.run(f"{py} -c 'raise SystemExit(0)'", 20), W)
            self.assertEqual(watch.run(f"{py} -c 'raise SystemExit(10)'", 20), N)
            self.assertEqual(watch.run(f"{py} -c 'raise SystemExit(1)'", 20), U)        # how a crash ends: not an answer
            self.assertEqual(watch.run(f"{py} -c 'import nothing_of_this_name'", 20), U)
            self.assertEqual(watch.run(f"{py} -c 'raise SystemExit(3)'", 20), U)
            self.assertEqual(watch.run("no-such-program-anywhere --x", 20), U)
            self.assertEqual(watch.run(f"{py} -c 'import time; time.sleep(5)'", 1), U)
            self.assertEqual(watch.run("an 'unclosed quote", 20), U)

    def test_no_shell(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            mark = os.path.join(tmp, "made")
            watch.run(f"{sys.executable} -c pass ; touch {mark}", 20)
            self.assertFalse(os.path.exists(mark))


class Whole(unittest.TestCase):
    def go(self, look, *more, gh=None):
        gh = gh or Hub(rules=RULES)
        clock = Clock()
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "88", "GITHUB_RUN_NUMBER": "1000",
                   "GITHUB_STEP_SUMMARY": os.path.join(tmp, "sum")}
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = watch.main(["--line", "api", "--check", "check-live", *more], env, look, clock, clock.sleep, gh)
            summary = open(env["GITHUB_STEP_SUMMARY"]).read() if os.path.exists(env["GITHUB_STEP_SUMMARY"]) else ""
        return code, gh, out.getvalue() + err.getvalue(), summary

    def test_well_writes_nothing_and_passes(self):
        look = looks(W)
        code, gh, said, summary = self.go(look, "--undo", "undo-it")
        self.assertEqual((code, gh.sent), (0, []))
        self.assertIn("WELL", summary)
        self.assertNotIn("undo-it", look.calls)

    def test_gone_wrong_is_undone_checked_again_and_told(self):
        look = looks(N, N, W, W)                                   # two bad looks, the undo finishes, then well
        code, gh, said, summary = self.go(look, "--undo", "undo-it")
        self.assertEqual(code, 1)
        self.assertEqual(look.calls, ["check-live", "check-live", "undo-it", "check-live"])
        (method, path, body), = gh.sent
        self.assertEqual((method, path, body["title"], body["assignees"], body["labels"]),
                         ("POST", "issues", watch.title("api"), ["octocat"], [release.WRONG_LABEL]))
        self.assertIn("The release was undone", body["body"])
        self.assertIn("the live system was well", body["body"])
        self.assertTrue(body["body"].rstrip().endswith(release.wrong_mark("api", "watch-failed")))
        self.assertIn("WENT WRONG", summary)
        self.assertEqual(release.open_actions(gh, "api"), ["watch-failed"])      # and it holds the line

    def test_an_undo_that_fails_or_leaves_things_bad_is_said(self):
        code, gh, said, summary = self.go(looks(N, N, N, N), "--undo", "undo-it")
        self.assertIn("The undo did not finish", gh.sent[0][2]["body"])
        code, gh, said, summary = self.go(looks(N, N, W, N), "--undo", "undo-it")
        self.assertIn("STILL NOT WELL", gh.sent[0][2]["body"])

    def test_no_undo_command_reports_and_leaves_it(self):
        look = looks(N)
        code, gh, said, summary = self.go(look)
        self.assertEqual((code, look.calls), (1, ["check-live", "check-live"]))
        self.assertIn("Nothing was undone", gh.sent[0][2]["body"])
        self.assertIn("still live", gh.sent[0][2]["body"])

    def test_a_watch_that_cannot_tell_undoes_nothing_and_tells(self):
        look = looks(U)
        code, gh, said, summary = self.go(look, "--undo", "undo-it")
        self.assertEqual(code, 1)
        self.assertNotIn("undo-it", look.calls)
        self.assertIn("was not watched", gh.sent[0][2]["body"])
        self.assertIn("COULD NOT WATCH", summary)

    def test_a_second_time_adds_to_the_open_issue(self):
        code, gh, said, summary = self.go(looks(N))
        self.assertIn("Nothing was undone", gh.sent[0][2]["body"])
        self.go(looks(N, N, N, N), "--undo", "undo-it", gh=gh)                   # this time an undo was tried and failed
        self.assertEqual([(m, p) for m, p, _ in gh.sent], [("POST", "issues"), ("POST", f"issues/{gh.issues[0]['number']}/comments")])
        comment = gh.sent[1][2]["body"]
        self.assertIn("It happened again", comment)
        self.assertIn("The undo did not finish", comment)
        self.assertNotIn("<!--", comment)                                        # a comment carries no mark

    def test_an_issue_that_cannot_be_written_still_fails_the_run(self):
        gh = Hub(rules=RULES, issues=ValueError("no"))
        code, gh, said, summary = self.go(looks(N), gh=gh)
        self.assertEqual(code, 1)
        self.assertIn("could not be written", summary)

    def test_a_gate_that_does_not_hold_on_it_is_warned_about(self):
        gh = Hub(rules=RULES.replace("open_action: watch-failed", "open_action: release-failed"))
        code, gh, said, summary = self.go(looks(N), gh=gh)
        self.assertIn("will NOT hold the line", said)

    def test_settings_out_of_range_are_refused(self):
        for more in (["--minutes", "0"], ["--minutes", "999"], ["--confirm", "0"], ["--every", "0"]):
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(watch.main(["--line", "api", "--check", "x", *more], {}, looks(W)), 2)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(watch.main(["--line", "a b", "--check", "x"], {}, looks(W)), 2)

    def test_nothing_the_commands_print_reaches_the_issue(self):
        body = watch.text("api", HEAD, "https://x/run", watch.WENT_WRONG, W, W)
        self.assertNotIn("check-live", body)


def counts(errors, calls, old_errors=0, old_calls=1000, **more):
    return {"since": {"api": {"errors": errors, "calls": calls, **more}}, "before": {"api": {"errors": old_errors, "calls": old_calls}}}


class Counts(unittest.TestCase):
    def says(self, data, least=5, floor=0.02, multiple=3.0):
        return watch.judge(data, least, floor, multiple)

    def test_a_rise_needs_enough_failures_a_rate_over_the_floor_and_a_multiple_of_before(self):
        self.assertEqual(len(self.says(counts(7, 90, 4, 1000))), 1)                # 7.8% against 0.4%
        self.assertEqual(self.says(counts(4, 90, 4, 1000)), [])                    # too few failures
        self.assertEqual(self.says(counts(7, 1000, 0, 1000)), [])                  # 0.7%: under the floor
        self.assertEqual(self.says(counts(7, 90, 40, 1000)), [])                   # 7.8% against 4%: not three times
        self.assertEqual(len(self.says(counts(7, 90, 40, 1000), multiple=1.5)), 1)
        self.assertEqual("`api`: 7 failures in 90 runs since the release (7.8%); before the release 0.4% failed", self.says(counts(7, 90, 4, 1000))[0])

    def test_every_run_failing_is_a_rise_however_few(self):
        self.assertEqual(len(self.says(counts(2, 2))), 1)
        self.assertEqual(self.says(counts(1, 1)), [])
        self.assertEqual(self.says(counts(2, 2, 600, 1000)), [])                   # it mostly failed before, too

    def test_no_history_counts_as_never_having_failed(self):
        self.assertEqual(len(self.says({"since": {"new": {"errors": 6, "calls": 60}}, "before": {}})), 1)
        self.assertEqual(self.says({"since": {"new": {"errors": 0, "calls": 0}}, "before": {}}), [])       # nothing yet: steady

    def test_a_part_may_set_its_own_least(self):
        self.assertEqual(self.says(counts(7, 90, min_errors=10)), [])

    def test_counts_of_the_wrong_shape_are_not_well(self):
        for bad in (None, [], {}, {"since": {}, "before": {}}, {"since": {"api": 3}, "before": {}}, {"since": {"api": {"errors": "7", "calls": 90}}, "before": {}},
                    {"since": {"api": {"errors": -1, "calls": 90}}, "before": {}}, {"since": {"a\nb": {"errors": 1, "calls": 9}}, "before": {}},
                    {"since": {"api": {"errors": True, "calls": 9}}, "before": {}}, {"since": {"api": {"errors": 1, "calls": 9, "min_errors": 0}}, "before": {}},
                    {"since": {"api": {"errors": 1, "calls": 9}}},
                    {"since": {"api": {"failures": 70, "runs": 90}}, "before": {}},                    # misnamed: not nought
                    {"since": {"api": {"errors": 50}}, "before": {}}, {"since": {"api": {}}, "before": {}},
                    {"since": {"api": {"errors": 1, "calls": 9}}, "before": {"api": {"failed": 3, "runs": 100}}},
                    {"since": {"api": {"errors": 3, "calls": 2}}, "before": {}},                       # more failures than runs
                    {"since": {"api": {"errors": 1, "calls": 9}}, "before": {"api": {"errors": 9, "calls": 1}}}):
            self.assertIsNone(self.says(bad), bad)

    def test_the_command_prints_json_and_anything_else_is_not_an_answer(self):
        py = sys.executable
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(watch.read_counts(f"""{py} -c 'print("{{}}")'""", 20), {})
            self.assertIsNone(watch.read_counts(f"{py} -c 'print(1/0)'", 20))
            self.assertIsNone(watch.read_counts(f"{py} -c 'print(\"not json\")'", 20))
            self.assertIsNone(watch.read_counts("no-such-program-anywhere", 20))
            self.assertIsNone(watch.read_counts(f"""{py} -c 'print("[" * 100000)'""", 20))


class WholeWithCounts(Whole):
    def with_counts(self, seen, look=None, *more):
        answers = list(seen)
        count = lambda command, timeout: answers.pop(0) if len(answers) > 1 else answers[0]      # noqa: E731
        gh, clock, look = Hub(rules=RULES), Clock(), look or looks(W)
        with tempfile.TemporaryDirectory() as tmp:
            env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "88", "GITHUB_RUN_NUMBER": "1000", "GITHUB_STEP_SUMMARY": os.path.join(tmp, "s")}
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
                code = watch.main(["--line", "api", "--counts", "count-it", *more], env, look, clock, clock.sleep, gh, count)
        return code, gh, look, out.getvalue()

    def test_steady_counts_pass(self):
        code, gh, look, said = self.with_counts([counts(1, 500, 4, 1000)])
        self.assertEqual((code, gh.sent, look.calls), (0, [], []))

    def test_a_rise_seen_twice_is_undone_and_the_numbers_are_in_the_issue(self):
        code, gh, look, said = self.with_counts([counts(1, 50), counts(7, 90), counts(9, 95)], None, "--undo", "undo-it")
        self.assertEqual((code, look.calls), (1, ["undo-it"]))
        body = gh.sent[0][2]["body"]
        self.assertIn("failures on the live system rose", body)
        self.assertIn("- `api`: 9 failures in 95 runs since the release (9.5%)", body)
        self.assertIn("cannot say whether it is well now", body)
        self.assertTrue(body.rstrip().endswith(release.wrong_mark("api", "watch-failed")))

    def test_counts_that_cannot_be_had_undo_nothing(self):
        code, gh, look, said = self.with_counts([None], None, "--undo", "undo-it")
        self.assertEqual((code, look.calls), (1, []))
        self.assertIn("was not watched", gh.sent[0][2]["body"])

    def test_with_both_the_check_is_asked_only_when_the_counts_are_steady_and_checks_after_an_undo(self):
        code, gh, look, said = self.with_counts([counts(0, 50)], looks(N, N, W, W), "--check", "check-live", "--undo", "undo-it")
        self.assertEqual(look.calls, ["check-live", "check-live", "undo-it", "check-live"])
        self.assertIn("said it was not well", gh.sent[0][2]["body"])

    def test_neither_a_check_nor_counts_is_refused(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(watch.main(["--line", "api"], {}, looks(W)), 2)


if __name__ == "__main__":
    unittest.main()
