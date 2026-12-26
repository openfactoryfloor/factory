"""Two safeguards for the default watch (v0.124.0; docs/WATCH.md, "What to know"). An undo is said to be starting before
it starts, and an undo GitHub stops part-way is told as an undo whose end is not known, never as nothing undone. A re-run
of the watch long after the release looks at, concludes on and undoes nothing, and a watch never undoes a release that a
later one has replaced. Nothing reaches the network."""
import contextlib
import datetime
import io
import os
import pathlib
import tempfile
import unittest
from unittest import mock

from factory import events, watch
from tests.test_release import HEAD, Hub
from tests.test_watch import RULES, Clock, N, W, looks
from tests.test_watch_apart import Whole as Apart
from tests.test_watch_start import started

NOW = datetime.datetime(2026, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)


RECENT_JOBS = [{"name": "production", "conclusion": "success", "completed_at": "2026-01-15T11:50:00Z", "run_attempt": 1}]


class Runs(Hub):
    """The made-up GitHub of the watch tests, also serving this watch's own run's jobs (88), every attempt."""

    def __init__(self, *a, jobs=RECENT_JOBS, **k):
        super().__init__(*a, **k)
        self.own_jobs = jobs

    def get(self, path):
        if path.startswith("actions/runs/88/jobs"):
            if self.own_jobs is None:
                raise OSError("down")
            return {"jobs": self.own_jobs}
        return super().get(path)


def inline(look, *more, attempt=None, jobs=RECENT_JOBS, number=None):
    """The watch as a job of the release workflow. Returns (exit code, the hub, what it said)."""
    gh = Runs(rules=RULES, jobs=jobs)
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "88",
               "GITHUB_STEP_SUMMARY": os.path.join(tmp, "sum")}
        if attempt:
            env["GITHUB_RUN_ATTEMPT"] = attempt
        if number:
            env["GITHUB_RUN_NUMBER"] = number
        out = io.StringIO()
        clock = Clock()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = watch.main(["--line", "api", "--check", "check-live", *more], env, look, clock, clock.sleep, gh, now=lambda: NOW)
    return code, gh, out.getvalue()


def stopping(*seen):
    """A `look` whose undo is stopped by GitHub part-way (a cancel, the job's time limit)."""
    plain = looks(*seen)

    def look(command, timeout):
        if command == "undo-it":
            plain.calls.append(command)
            raise watch.Stopped()
        return plain(command, timeout)
    look.calls = plain.calls
    return look


class AnUndoStoppedPartWay(unittest.TestCase):
    def test_it_is_said_before_the_undo_starts(self):
        code, gh, said = inline(looks(N, N, W, W), "--undo", "undo-it")
        self.assertEqual(code, 1)
        self.assertLess(said.index(f"::notice title={watch.UNDOING}::line=api outcome=undoing"), said.index("undo: done"))
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undone", said)        # (the end, as before)

    def test_stopped_part_way_it_is_told_as_not_known_never_as_nothing_undone(self):
        look = stopping(N, N, W)
        code, gh, said = inline(look, "--undo", "undo-it")
        self.assertEqual((code, look.calls), (1, ["check-live", "check-live", "undo-it"]))     # no look after: there is no time
        body = gh.sent[0][2]["body"]
        self.assertIn("The undo was started, and the job was stopped before it ended", body)
        self.assertIn("NOT KNOWN", body)
        self.assertNotIn("Nothing was undone", body)
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undo-failed", said)

    def test_the_handler_is_put_back_after_the_undo(self):
        import signal
        before = signal.getsignal(signal.SIGTERM)
        self.assertEqual(watch.undo_once(looks(W), "undo-it", 5), W)
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

    def test_a_real_signal_during_the_undo_is_stopped(self):
        import signal

        def undo(command, timeout):
            os.kill(os.getpid(), signal.SIGTERM)
            raise AssertionError("not stopped")
        before = (signal.getsignal(signal.SIGTERM), signal.getsignal(signal.SIGINT))
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(watch.undo_once(undo, "undo-it", 5), watch.STOPPED)
            # stopped, further signals are ignored for the few seconds GitHub leaves, so that the telling is not cut short
            self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
        finally:
            signal.signal(signal.SIGTERM, before[0])
            signal.signal(signal.SIGINT, before[1])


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


class AReRun(unittest.TestCase):
    """GitHub's "Re-run failed jobs" and "Re-run all jobs" both run the watch's job again, in a new attempt of the same
    run (GITHUB_RUN_ATTEMPT 2 or more), perhaps days later."""

    OLD = [{"name": "production", "conclusion": "success", "completed_at": "2026-01-12T09:00:00Z", "run_attempt": 1},
           {"name": "watch", "conclusion": "failure", "completed_at": "2026-01-12T09:40:00Z", "run_attempt": 1}]

    def test_as_a_job_of_the_release_a_re_run_of_the_watch_alone_long_after_does_nothing_and_holds_nothing(self):
        look = looks(N, N, W, W)
        code, gh, said = inline(look, "--undo", "undo-it", attempt="2", jobs=self.OLD)
        self.assertEqual((code, look.calls, gh.sent), (1, [], []))
        self.assertIn("NOTHING IS BEING WATCHED: nothing was released again", said)
        self.assertNotIn("::notice", said)

    def test_re_run_all_jobs_long_after_released_again_and_that_release_is_watched(self):
        """The run was made days ago; "Re-run all jobs" released again five minutes ago: watched, as any release."""
        again = self.OLD + [{"name": "production", "conclusion": "success", "completed_at": "2026-01-15T11:55:00Z", "run_attempt": 2}]
        look = looks(W)
        code, gh, said = inline(look, attempt="2", jobs=again)
        self.assertEqual(code, 0)
        self.assertTrue(look.calls)

    def test_the_releasing_job_named_is_the_one_that_dates_it(self):
        mixed = self.OLD + [{"name": "notify", "conclusion": "success", "completed_at": "2026-01-15T11:55:00Z", "run_attempt": 2}]
        code, gh, said = inline(looks(W), "--release-job", "production", attempt="2", jobs=mixed)
        self.assertEqual(code, 1)                                         # production itself last ran days ago
        code, gh, said = inline(looks(W), attempt="2", jobs=mixed)
        self.assertEqual(code, 0)                                         # (with no name, the last job that succeeded)

    def test_a_re_run_that_cannot_be_dated_is_refused_and_told_so_the_line_is_held(self):
        for jobs in (None, [], [{"name": "production", "conclusion": "failure", "completed_at": "2026-01-15T11:55:00Z"}]):
            look = looks(W)
            code, gh, said = inline(look, attempt="3", jobs=jobs)
            with self.subTest(jobs=jobs):
                self.assertEqual((code, look.calls), (1, []))
                self.assertEqual(len(gh.sent), 1)                         # the watch-failed issue, which holds the line
                self.assertIn("could not be read, so the watch did not look", gh.sent[0][2]["body"])
                self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=lost", said)

    def test_a_re_run_soon_after_watches_as_before_and_a_first_attempt_is_unchanged(self):
        for attempt in ("2", None, "1"):
            look = looks(W)
            code, gh, said = inline(look, attempt=attempt)
            with self.subTest(attempt=attempt):
                self.assertEqual(code, 0)
                self.assertTrue(look.calls and set(look.calls) == {"check-live"})

    def test_started_by_the_release_a_re_run_long_after_is_refused_as_it_already_was(self):
        """`prove` refuses a release that finished more than an hour ago, on every attempt."""
        code, gh, said, calls = started(looks(N, N, W, W), now=NOW + datetime.timedelta(days=3), GITHUB_RUN_ATTEMPT="2")
        self.assertEqual((code, calls, gh.sent), (1, [], []))
        self.assertIn("NOTHING IS BEING WATCHED", said)

    def test_started_when_the_release_finished_the_old_wiring_a_re_run_long_after_does_nothing(self):
        apart = Apart()
        with mock.patch.dict(os.environ, {}), mock.patch.object(watch, "too_old", wraps=watch.too_old) as checked:
            real = watch.main

            def again(argv, env, *a, **k):
                return real(argv, {**env, "GITHUB_RUN_ATTEMPT": "2"}, *a, **k)
            with mock.patch.object(watch, "main", again):
                code, gh, said, seen, calls = apart.go(looks(N, N, W, W))
        self.assertEqual((code, calls, gh.sent), (1, [], []))             # the made-up release went out long ago
        self.assertTrue(checked.called)

    def test_the_old_wiring_on_its_first_attempt_is_unchanged(self):
        code, gh, said, seen, calls = Apart().go(looks(W))
        self.assertEqual(code, 0)


class NeverOverALaterRelease(unittest.TestCase):
    def test_a_later_run_that_released_nothing_never_stops_an_undo(self):
        """Finished, a later run counts only as a release (its releasing job succeeded, or `release.was_release`);
        still going, only if it is releasing. A run whose production failed, was cancelled or held changed nothing."""
        runs = [{"id": 90, "run_number": 42, "head_branch": "main", "event": "push", "status": "completed"},
                {"id": 91, "run_number": 43, "head_branch": "main", "event": "push", "status": "in_progress"}]
        seen = []
        with mock.patch.object(watch, "release_runs", lambda gh, line: runs), \
                mock.patch.object(watch, "let_go", lambda gh, r, line, job, finished: seen.append((r["id"], finished))):
            self.assertFalse(watch.released_since(None, {"id": "api"}, "main", 41, "production"))
        self.assertEqual(seen, [(90, True), (91, False)])

    def test_finished_with_its_releasing_job_failed_it_is_not_a_release(self):
        from tests.test_watch_apart import LINE, Apart as Hub2, done
        failed = done(ident=90, run_number=42, conclusion="failure")
        jobs = [{"name": "production", "conclusion": "failure", "status": "completed"}]
        gh = Hub2(runs=[failed], jobs={90: jobs})
        line = LINE
        self.assertFalse(watch.released_since(gh, line, "main", 41, "production"))
        gh = Hub2(runs=[done(ident=90, run_number=42)], jobs={90: [{"name": "production", "conclusion": "success", "status": "completed"}]})
        self.assertTrue(watch.released_since(gh, line, "main", 41, "production"))

    def test_as_a_job_of_the_release_it_asks_whether_the_line_was_released_again(self):
        with mock.patch.object(watch, "released_since", return_value=True) as asked, mock.patch.dict(watch.release.__dict__):
            line = {"id": "api", "workflow": "release.yml", "gate": {}}
            with mock.patch.object(watch.release, "setup", lambda env, line_id, gh=None: (gh, {}, line, "main")):
                look = looks(N, N, W, W)
                code, gh, said = inline(look, "--undo", "undo-it", number="41")
        self.assertEqual(look.calls, ["check-live", "check-live"])           # the undo is not run
        self.assertEqual(asked.call_args[0][3], 41)                           # this run's own number
        self.assertIn("outcome=superseded", said)

    def test_with_no_release_workflow_named_it_undoes_as_before(self):
        with mock.patch.object(watch, "released_since") as asked:
            look = looks(N, N, W, W)
            code, gh, said = inline(look, "--undo", "undo-it", number="41")
        self.assertFalse(asked.called)
        self.assertIn("undo-it", look.calls)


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
        self.assertIn("--minutes 30", (root / "starter/factory-release-watch.yml").read_text())      # the default is unchanged


if __name__ == "__main__":
    unittest.main()
