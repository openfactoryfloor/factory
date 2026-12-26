"""The watch's undo, once begun, is never read as "nothing was undone" (v0.124.0; docs/WATCH.md, "What to know"). The
undo is said to be starting before it starts, a stop GitHub signals is caught until the issue and the final notice are
written, and the record reads an undo said to be starting with no end as an undo that did not finish. Nothing about WHEN
the watch undoes changes. Nothing reaches the network."""
import contextlib
import io
import os
import pathlib
import signal
import tempfile
import unittest
from unittest import mock

from factory import events, watch
from tests.test_release import HEAD, Hub
from tests.test_watch import RULES, Clock, N, W, looks


def inline(look, *more):
    """The watch as a job of the release workflow. Returns (exit code, the hub, what it said)."""
    gh = Hub(rules=RULES)
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "88",
               "GITHUB_STEP_SUMMARY": os.path.join(tmp, "sum")}
        out = io.StringIO()
        clock = Clock()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = watch.main(["--line", "api", "--check", "check-live", *more], env, look, clock, clock.sleep, gh)
    return code, gh, out.getvalue()


def stopped_at(when, *seen):
    """A `look` that GitHub stops (a cancel, the job's time limit) when it runs `when`: "undo", or the look after it."""
    plain = looks(*seen)

    def look(command, timeout):
        if (when == "undo" and command == "undo-it") or (when == "after" and command == "check-live" and "undo-it" in plain.calls):
            plain.calls.append(command)
            raise watch.Stopped()
        return plain(command, timeout)
    look.calls = plain.calls
    return look


class AnUndoOnceBegun(unittest.TestCase):
    def test_it_is_said_before_the_undo_starts(self):
        code, gh, said = inline(looks(N, N, W, W), "--undo", "undo-it")
        self.assertEqual(code, 1)
        self.assertLess(said.index(f"::notice title={watch.UNDOING}::line=api outcome=undoing"), said.index("undo: done"))
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undone", said)        # (the end, as before)

    def test_when_it_undoes_is_unchanged(self):
        look = looks(N, N, W, W)
        code, gh, said = inline(look, "--undo", "undo-it")
        self.assertEqual(look.calls, ["check-live", "check-live", "undo-it", "check-live"])
        look = looks(N)
        code, gh, said = inline(look)
        self.assertNotIn(watch.UNDOING, said)                             # no undo command: nothing said to start

    def test_stopped_during_the_undo_it_is_told_as_not_known_never_as_nothing_undone(self):
        look = stopped_at("undo", N, N, W)
        code, gh, said = inline(look, "--undo", "undo-it")
        self.assertEqual((code, look.calls), (1, ["check-live", "check-live", "undo-it"]))
        body = gh.sent[0][2]["body"]
        self.assertIn("The undo was started, and the job was stopped before it ended", body)
        self.assertNotIn("Nothing was undone", body)
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undo-failed", said)

    def test_stopped_during_the_look_after_the_undo_it_is_told_as_undone(self):
        look = stopped_at("after", N, N, W)
        code, gh, said = inline(look, "--undo", "undo-it")
        self.assertEqual(code, 1)
        body = gh.sent[0][2]["body"]
        self.assertIn("**The release was undone:**", body)
        self.assertIn("Whether the live system is well now could not be told", body)
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undone", said)

    def test_a_signal_while_the_issue_is_written_is_noted_and_the_issue_and_notice_still_written(self):
        real = watch.tell

        def telling(*a, **k):
            os.kill(os.getpid(), signal.SIGTERM)                          # GitHub begins stopping the job just now
            return real(*a, **k)
        before = signal.getsignal(signal.SIGTERM)
        with mock.patch.object(watch, "tell", telling):
            code, gh, said = inline(looks(N, N, W, W), "--undo", "undo-it")
        self.assertEqual((code, len(gh.sent)), (1, 1))
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undone", said)
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)        # put back on the way out, never left ignored

    def test_a_real_signal_during_a_guarded_command_stops_it_and_the_handlers_are_put_back(self):
        def undo(command, timeout):
            os.kill(os.getpid(), signal.SIGTERM)
            raise AssertionError("not stopped")
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
        with contextlib.redirect_stdout(io.StringIO()), watch.Guard() as guard:
            self.assertEqual(guard.run(undo, "undo-it", 5), watch.STOPPED)
            self.assertEqual(guard.run(looks(W), "check-live", 5), watch.STOPPED)      # once stopping, nothing more is run
        self.assertEqual((signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT)), before)

    def test_a_signal_outside_a_guarded_command_is_only_noted(self):
        with watch.Guard() as guard:
            os.kill(os.getpid(), signal.SIGTERM)                          # (between commands: no exception escapes)
            self.assertTrue(guard.stopped)


class TheRecord(unittest.TestCase):
    class Notes:
        def __init__(self, notes):
            self.notes = notes

        def get(self, path):
            return self.notes.get(int(path.split("/")[1]), [])

    def ended(self, jobs, notes):
        return events.watch_ended(self.Notes(notes), jobs, "api", True)

    def test_an_undo_said_to_start_with_no_end_is_an_undo_that_did_not_finish(self):
        undoing = [{"title": watch.UNDOING, "message": "line=api outcome=undoing run=77"}]
        for conclusion in ("failure", "cancelled", "timed_out"):
            with self.subTest(conclusion=conclusion):
                self.assertEqual(self.ended([{"id": 4, "conclusion": conclusion}], {4: undoing}), ("undo-failed", "77"))

    def test_the_watchs_own_word_on_how_it_ended_comes_first(self):
        notes = [{"title": watch.UNDOING, "message": "line=api outcome=undoing run=77"},
                 {"title": watch.NOTICE, "message": "line=api outcome=undone run=77"}]
        self.assertEqual(self.ended([{"id": 4, "conclusion": "failure"}], {4: notes}), ("undone", "77"))
        stopped = [{"title": watch.NOTICE, "message": "line=api outcome=undo-failed run=77"}]
        self.assertEqual(self.ended([{"id": 4, "conclusion": "cancelled"}], {4: stopped}), ("undo-failed", "77"))

    def test_another_lines_and_a_successful_job_are_not_read(self):
        undoing = [{"title": watch.UNDOING, "message": "line=docs outcome=undoing run=77"}]
        self.assertIsNone(self.ended([{"id": 4, "conclusion": "cancelled"}], {4: undoing}))
        self.assertIsNone(self.ended([{"id": 4, "conclusion": "success"}], {4: [{"title": watch.UNDOING, "message": "line=api outcome=undoing"}]}))


class TheGuides(unittest.TestCase):
    def test_the_shorter_watch_and_the_wait_timer_are_written_down(self):
        root = pathlib.Path(__file__).resolve().parents[1]
        cost, guide = (root / "docs/COST.md").read_text(), (root / "docs/WATCH.md").read_text()
        for row in ("| 30 (the starter's) | about 31 to 35 |", "| 15 | about 16 to 19 |", "| 10 | about 11 to 14 |"):
            self.assertIn(row, cost)
        self.assertIn("`--every` alone saves nothing", cost)
        self.assertIn("may need a lower `--min-errors`", cost)
        self.assertIn("not possible on a private repository below Enterprise", cost)
        self.assertIn("standard machines are not billed", cost)
        self.assertIn("usually a second or two within that job's minute; at most about a minute", cost)
        self.assertIn("**A shorter watch costs less**", guide)
        self.assertIn("`factory-watch-undoing`", guide)
        self.assertIn("This changes nothing about when the watch undoes.", guide)
        self.assertIn("--minutes 30", (root / "starter/factory-release-watch.yml").read_text())      # the default is unchanged


if __name__ == "__main__":
    unittest.main()
