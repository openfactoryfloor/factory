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
            env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "88",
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


if __name__ == "__main__":
    unittest.main()
