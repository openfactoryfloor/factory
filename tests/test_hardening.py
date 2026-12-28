"""The faults ordinary use could meet, from the tracking list: each was a remark in an earlier review."""
import pathlib
import contextlib
import io
import os
import sys
import tempfile
import time
import unittest

from factory import config, release, watch
from tests import test_watch as tw
from tests.test_release import HEAD, LAST, PROMOTE, Beside, BesideHub, Hub, changed, run_of
from tests.test_watch_apart import Apart, LINE, done

N, W = watch.NOT_WELL, watch.WELL


class Settings(unittest.TestCase):
    def test_a_misspelt_key_in_the_review_station_is_refused(self):
        self.assertIsNotNone(config.parse(tw.RULES)["review"])
        for wrong in ("    Judge: {run: scripts/j.py}\n", "    never-skip: [AGENTS.md]\n", "    skip_when: [docs/**]\n"):
            with self.assertRaises(config.ConfigError) as caught:
                config.parse(tw.RULES.replace("    standard: docs/REVIEW_STANDARD.md\n", "    standard: docs/REVIEW_STANDARD.md\n" + wrong))
            self.assertIn("does not know", str(caught.exception))

    def test_other_stations_keep_their_own_keys(self):
        config.parse(tw.RULES.replace("intake:\n", "intake:\n  - station: testing\n    uses: checks\n    require: [tests]\n    anything: else\n"))


class BesideMore(Beside):
    def test_nothing_to_release_beside_a_run_that_did_not_release_is_the_same(self):
        code, out, said = self.run_it(BesideHub(did="skipped", files=[changed("web/page.html")]))
        self.assertEqual(out, {"same": "true", "factory": "nothing", "yours": "held"})
        self.assertIn("THE SAME", said)

    def test_a_release_forty_runs_back_is_found(self):
        earlier = [run_of(LAST, 40)] + [run_of(HEAD, n) for n in range(41, 90)]
        jobs = {40: [{"name": PROMOTE, "conclusion": "success"}], **{n: [{"name": PROMOTE, "conclusion": "skipped"}] for n in range(41, 90)}}
        code, out, said = self.run_it(BesideHub(earlier=earlier, jobs=jobs, files=[changed("api/views.py")]))
        self.assertEqual(out, {"same": "true", "factory": "release", "yours": "released"})

    def test_when_the_look_back_runs_out_it_says_so(self):
        earlier = [run_of(HEAD, n) for n in range(-20, 90)]          # 110 runs before this one, none of them a release
        gh = BesideHub(earlier=earlier, jobs={r["id"]: [{"name": PROMOTE, "conclusion": "skipped"}] for r in earlier}, files=[changed("api/views.py")])
        code, out, said = self.run_it(gh)
        self.assertEqual(out["factory"], "hold")
        self.assertIn("there may be one further back", said)


class WatchIssue(tw.Whole):
    def test_the_issue_does_not_claim_to_hold_a_line_it_does_not_hold(self):
        gh = Hub(rules=tw.RULES.replace("          hold_when:\n            - open_action: watch-failed\n", ""))
        code, gh, said, summary = self.go(tw.looks(N, N, W, W), "--undo", "undo-it", gh=gh)
        body = gh.sent[0][2]["body"]
        self.assertIn("**What is stopped:** NOTHING", body)
        self.assertNotIn("every unattended release", body)
        code, gh, said, summary = self.go(tw.looks(N, N, W, W), "--undo", "undo-it")
        self.assertIn("**What is stopped:** every unattended release of line `api`", gh.sent[0][2]["body"])

    def test_a_line_the_factory_file_does_not_have_is_found_before_the_watch_not_after(self):
        look, clock = tw.looks(W), tw.Clock()
        env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD}
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            code = watch.main(["--line", "apii", "--check", "check-live"], env, look, clock, clock.sleep, Hub(rules=tw.RULES))
        self.assertEqual((code, look.calls), (2, []))
        self.assertIn("no line called apii", err.getvalue())

    def test_a_factory_file_that_cannot_be_read_just_then_does_not_stop_the_watch(self):
        class Down(Hub):
            def raw_file(self, path, ref):
                raise OSError("net")
        code, gh, said, summary = self.go(tw.looks(W), gh=Down(rules=tw.RULES))
        self.assertEqual(code, 0)
        self.assertIn("watching all the same", said)


class Cancelled(unittest.TestCase):
    def test_a_cancelled_run_without_the_releasing_job_is_nothing_to_watch(self):
        run = done(conclusion="cancelled")
        gh = Apart(runs=[run], jobs={77: [{"name": "staging", "conclusion": "cancelled"}]})
        gh.one[77] = run
        self.assertIsNone(watch.the_release(gh, LINE, "main", "77", PROMOTE))


class Hanging(unittest.TestCase):
    def test_a_command_whose_child_hangs_is_ended_with_its_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "hang.sh")
            with open(script, "w") as fh:
                fh.write("#!/bin/sh\nsleep 30 &\necho $! > \"$1\"\nwait\n")
            os.chmod(script, 0o755)
            pid_file = os.path.join(tmp, "pid")
            started = time.monotonic()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(watch.run(f"{script} {pid_file}", 2), watch.UNKNOWN)
                self.assertIsNone(watch.read_counts(f"{script} {pid_file}.2", 2))
            self.assertLess(time.monotonic() - started, 15)
            time.sleep(0.3)
            for name in (pid_file, pid_file + ".2"):
                with self.assertRaises(OSError):             # the child is gone too
                    os.kill(int(pathlib.Path(name).read_text()), 0)

    def test_counts_are_still_read(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(watch.read_counts(f"{sys.executable} -c 'print(\"{{}}\")'", 20), {})


if __name__ == "__main__":
    unittest.main()
