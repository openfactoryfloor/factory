"""Safeguards for the default watch (v0.124.0; docs/WATCH.md, "What to know"), under one rule: an automatic undo is a
destructive act on production, so the watch undoes by itself only when it positively knows the release it watched is
still the one live for its line; whenever that cannot be told, it does not undo, and it tells a person through the
`watch-failed` issue, which holds the line. And an undo, once begun, is never later read as "nothing was undone".
Nothing reaches the network."""
import contextlib
import datetime
import io
import os
import pathlib
import signal
import tempfile
import unittest
from unittest import mock

from factory import events, release, watch
from tests.test_release import GO, HEAD, HELD, Hub
from tests.test_watch import RULES, Clock, N, W, looks
from tests.test_watch_apart import Whole as Apart
from tests.test_watch_start import started

NOW = datetime.datetime(2026, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)
RECENT, OLD = "2026-01-15T11:50:00Z", "2026-01-12T09:00:00Z"


def gate(at, attempt=1, went=True):
    """The gate's two jobs in one attempt, as GitHub lists them, the go job finished `at`."""
    return [{"id": 300 + attempt, "name": "gate / " + release.GATE_JOB, "conclusion": "success", "completed_at": at, "run_attempt": attempt},
            {"id": 400 + attempt, "name": "gate / " + release.go_job("api"), "conclusion": "success" if went else "skipped", "completed_at": at,
             "run_attempt": attempt}]


FRESH = gate(RECENT) + [{"id": 501, "name": "production", "conclusion": "success", "completed_at": RECENT, "run_attempt": 1}]


class Runs(Hub):
    """The made-up GitHub of the watch tests, also serving this watch's own run (88): its jobs, every attempt, and
    the notices on them."""

    def __init__(self, *a, jobs=FRESH, notes=None, **k):
        super().__init__(*a, **k)
        self.own_jobs, self.notes = jobs, notes or {}

    def get(self, path):
        if path.startswith("actions/runs/88/jobs"):
            if self.own_jobs is None:
                raise OSError("down")
            return {"jobs": self.own_jobs}
        if path.startswith("check-runs/"):
            found = self.notes.get(int(path.split("/")[1]), [])
            if isinstance(found, Exception):
                raise found
            return found
        return super().get(path)


def inline(look, *more, attempt=None, jobs=FRESH, number="1000", notes=None, gh=None):
    """The watch as a job of the release workflow. Returns (exit code, the hub, what it said)."""
    gh = gh or Runs(rules=RULES, jobs=jobs, notes=notes)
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


def stopped_at(when, *seen):
    """A `look` that GitHub stops (a cancel, the job's time limit) when it runs `when`: "undo-it", or the look after it."""
    plain, count = looks(*seen), {"check": 0}

    def look(command, timeout):
        plain.calls.append(command)
        if command == "check-live":
            count["check"] += 1
        if (when == "undo" and command == "undo-it") or (when == "after" and command == "check-live" and "undo-it" in plain.calls):
            raise watch.Stopped()
        plain.calls.pop()
        return plain(command, timeout)
    look.calls = plain.calls
    return look


class AnUndoOnceBegun(unittest.TestCase):
    def test_it_is_said_before_the_undo_starts(self):
        code, gh, said = inline(looks(N, N, W, W), "--undo", "undo-it")
        self.assertEqual(code, 1)
        self.assertLess(said.index(f"::notice title={watch.UNDOING}::line=api outcome=undoing"), said.index("undo: done"))
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=undone", said)        # (the end, as before)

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


class AReRun(unittest.TestCase):
    """GitHub's "Re-run failed jobs" and "Re-run all jobs" both run the watch's job again, in a new attempt of the same
    run (GITHUB_RUN_ATTEMPT 2 or more), perhaps days later."""

    OLD_JOBS = gate(OLD) + [{"id": 501, "name": "production", "conclusion": "success", "completed_at": OLD, "run_attempt": 1},
                            {"id": 502, "name": "watch", "conclusion": "failure", "completed_at": "2026-01-12T09:40:00Z", "run_attempt": 1}]

    def test_a_re_run_of_the_watch_alone_long_after_does_nothing_and_holds_nothing(self):
        look = looks(N, N, W, W)
        code, gh, said = inline(look, "--undo", "undo-it", attempt="2", jobs=self.OLD_JOBS)
        self.assertEqual((code, look.calls, gh.sent), (1, [], []))
        self.assertIn("NOTHING IS BEING WATCHED: nothing was released again", said)

    def test_re_run_all_jobs_long_after_released_again_and_that_release_is_watched(self):
        again = self.OLD_JOBS + gate(RECENT, attempt=2)
        code, gh, said = inline(looks(W), attempt="2", jobs=again)
        self.assertEqual(code, 0)

    def test_without_a_releasing_job_named_it_is_dated_only_from_the_gates_go_never_from_a_later_job(self):
        later_watch = self.OLD_JOBS + [{"id": 503, "name": "watch", "conclusion": "success", "completed_at": RECENT, "run_attempt": 2}]
        self.assertEqual(watch.released_at(Runs(jobs=later_watch), "88", "", "api"), OLD[:19])
        held_again = self.OLD_JOBS + gate(RECENT, attempt=2, went=False)
        self.assertEqual(watch.released_at(Runs(jobs=held_again), "88", "", "api"), OLD[:19])    # (a held attempt is no release)
        code, gh, said = inline(looks(W), attempt="2", jobs=later_watch)
        self.assertEqual((code, gh.sent), (1, []))

    def test_the_releasing_job_named_is_the_one_that_dates_it(self):
        mixed = self.OLD_JOBS + [{"id": 504, "name": "notify", "conclusion": "success", "completed_at": RECENT, "run_attempt": 2}]
        code, gh, said = inline(looks(W), "--release-job", "production", attempt="2", jobs=mixed)
        self.assertEqual(code, 1)
        fresh = mixed + [{"id": 505, "name": "production", "conclusion": "success", "completed_at": RECENT, "run_attempt": 2}]
        code, gh, said = inline(looks(W), "--release-job", "production", attempt="2", jobs=fresh)
        self.assertEqual(code, 0)

    def test_a_re_run_that_cannot_be_dated_is_refused_and_told_so_the_line_is_held(self):
        for jobs in (None, [], [{"id": 1, "name": "production", "conclusion": "success", "completed_at": RECENT}],     # no gate: give --release-job
                     [{"id": 2, "name": "x", "conclusion": "success"}] * 100):                                           # a full page: not all read
            look = looks(W)
            code, gh, said = inline(look, attempt="3", jobs=jobs)
            with self.subTest(jobs=str(jobs)[:60]):
                self.assertEqual((code, look.calls), (1, []))
                self.assertEqual(len(gh.sent), 1)
                self.assertIn("could not be told", gh.sent[0][2]["body"])
                self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=lost", said)

    def test_an_earlier_attempt_that_undid_means_no_undo_now_and_a_person_is_told(self):
        jobs = FRESH + [{"id": 502, "name": "watch", "conclusion": "failure", "completed_at": RECENT, "run_attempt": 1}]
        for notes, why in (({502: [{"title": watch.UNDOING, "message": "line=api outcome=undoing"}]}, "already ran the undo"),
                           ({502: [{"title": watch.NOTICE, "message": "line=api outcome=undone"}]}, "already ran the undo"),
                           ({502: OSError("down")}, "could not be read")):
            look = looks(N, N, W, W)
            code, gh, said = inline(look, "--undo", "undo-it", attempt="2", jobs=jobs, notes=notes)
            with self.subTest(why=why, notes=str(notes)[:50]):
                self.assertNotIn("undo-it", look.calls)
                self.assertIn("outcome=undo-held", said)
                self.assertIn(why, gh.sent[0][2]["body"])
        look = looks(N, N, W, W)
        code, gh, said = inline(look, "--undo", "undo-it", attempt="2", jobs=jobs, notes={502: []})
        self.assertIn("undo-it", look.calls)                              # no earlier undo: it undoes, as on a first attempt

    def test_started_by_the_release_a_re_run_long_after_is_refused_as_it_already_was(self):
        code, gh, said, calls = started(looks(N, N, W, W), now=NOW + datetime.timedelta(days=3), GITHUB_RUN_ATTEMPT="2")
        self.assertEqual((code, calls, gh.sent), (1, [], []))

    def test_the_old_wiring_on_its_first_attempt_is_unchanged(self):
        code, gh, said, seen, calls = Apart().go(looks(W))
        self.assertEqual(code, 0)


class TheReleasingJob(unittest.TestCase):
    def test_it_must_name_a_job_of_this_run_or_a_person_is_told_and_nothing_is_watched(self):
        for jobs, why in ((FRESH, "names no job of this run"), (None, "could not be read")):
            look = looks(W)
            code, gh, said = inline(look, "--release-job", "deploy-it", jobs=jobs)
            with self.subTest(why=why):
                self.assertEqual((code, look.calls), (1, []))
                self.assertIn(why, gh.sent[0][2]["body"])
        code, gh, said = inline(looks(W), "--release-job", "production")
        self.assertEqual(code, 0)


def later(number=1001, status="completed", conclusion="success", **over):
    return {"id": number, "run_number": number, "head_branch": "main", "event": "push", "status": status, "conclusion": conclusion, **over}


class Later(Hub):
    def __init__(self, runs, jobs, total=None):
        super().__init__(rules=RULES)
        self.listed, self.by_run, self.total = runs, jobs, total

    def get(self, path):
        if path.startswith("actions/workflows/"):
            if isinstance(self.listed, Exception):
                raise self.listed
            return {"workflow_runs": self.listed}
        if path.startswith("actions/runs/"):
            found = self.by_run.get(int(path.split("/")[2]))
            if isinstance(found, Exception):
                raise found
            return {"jobs": found or [], **({"total_count": self.total} if self.total else {})}
        return super().get(path)


LINE = {"id": "api", "workflow": "deploy.yml"}
PRODUCTION = lambda conclusion, status="completed": [{"name": "production", "conclusion": conclusion, "status": status, "run_attempt": 1}]  # noqa: E731


class NeverOverALaterRelease(unittest.TestCase):
    """Before an undo, every later run of the release workflow on the branch is judged by itself."""

    def state(self, runs, jobs, job="", total=None):
        return watch.later_release(Later(runs, jobs, total), LINE, "main", 1000, job)[0]

    def test_without_a_releasing_job_a_run_whose_gate_said_go_in_any_attempt_may_have_released(self):
        failed_after_go = GO[:2] + [{"name": "production", "conclusion": "failure"}]
        self.assertEqual(self.state([later(conclusion="failure")], {1001: failed_after_go}), watch.RELEASED)
        self.assertEqual(self.state([later()], {1001: HELD}), watch.NONE)                   # held in its only attempt: released nothing
        self.assertEqual(self.state([later(status="in_progress", conclusion=None)], {1001: HELD}), watch.UNKNOWN)   # still going
        self.assertEqual(self.state([later()], {1001: [{"name": "production", "conclusion": "success"}]}), watch.UNKNOWN)  # no gate to read

    def test_with_a_releasing_job_its_own_conclusion_decides(self):
        self.assertEqual(self.state([later(conclusion="failure")], {1001: GO[:2] + PRODUCTION("failure")}, "production"), watch.NONE)
        self.assertEqual(self.state([later(conclusion="cancelled")], {1001: PRODUCTION("cancelled")}, "production"), watch.NONE)
        self.assertEqual(self.state([later()], {1001: PRODUCTION("success")}, "production"), watch.RELEASED)
        self.assertEqual(self.state([later(status="queued", conclusion=None)], {1001: []}, "production"), watch.UNKNOWN)   # queued, no jobs yet
        self.assertEqual(self.state([later(status="in_progress", conclusion=None)], {1001: PRODUCTION(None, "queued")}, "production"),
                         watch.RELEASED)                                  # waiting to release: it will
        self.assertEqual(self.state([later()], {1001: [{"name": "other", "conclusion": "success"}]}, "production"), watch.UNKNOWN)

    def test_each_run_is_judged_by_itself_and_one_that_cannot_be_read_is_not_known(self):
        runs = [later(1001), later(1002)]
        self.assertEqual(self.state(runs, {1001: OSError("down"), 1002: HELD}), watch.UNKNOWN)
        self.assertEqual(self.state(runs, {1001: OSError("down"), 1002: GO}), watch.RELEASED)
        self.assertEqual(self.state(runs, {1001: HELD, 1002: HELD}), watch.NONE)

    def test_what_cannot_be_read_whole_is_not_known(self):
        self.assertEqual(self.state(OSError("down"), {}), watch.UNKNOWN)
        self.assertEqual(self.state([later()], {1001: HELD * 34}), watch.UNKNOWN)          # a full page of jobs: not all read
        self.assertEqual(self.state([later()], {1001: HELD}, total=500), watch.UNKNOWN)     # GitHub counts more than were listed
        full = [later(2000 + i) for i in range(100)]
        self.assertEqual(self.state(full, {r["id"]: HELD for r in full}), watch.UNKNOWN)   # later runs beyond the page
        many = [later(1001 + i) for i in range(watch.LATER_RUNS + 1)]
        self.assertEqual(self.state(many, {r["id"]: HELD for r in many}), watch.UNKNOWN)

    def test_an_attempt_with_no_gate_job_cannot_be_classified(self):
        attempts = [dict(j, run_attempt=1) for j in HELD] + [{"name": "production", "conclusion": "failure", "run_attempt": 2}]
        self.assertEqual(self.state([later()], {1001: attempts}), watch.UNKNOWN)

    def test_a_job_whose_attempt_cannot_be_read_means_an_earlier_undo_is_not_known(self):
        self.assertIsNone(watch.undone_before(Runs(jobs=[{"id": 9, "name": "watch", "conclusion": "failure"}]), "88", 2, "api"))

    def test_other_branches_and_events_are_not_releases_of_this_line(self):
        self.assertEqual(self.state([later(head_branch="dev"), later(1002, event="pull_request")], {1001: GO, 1002: GO}), watch.NONE)

    def test_as_a_job_of_the_release_a_line_with_no_release_workflow_never_undoes_by_itself(self):
        rules = RULES.replace("    workflow: deploy.yml           # (v0.124.0: the watch looks for later releases before an undo, in the line's release workflow)\n", "")
        self.assertNotEqual(rules, RULES)
        look = looks(N, N, W, W)
        code, gh, said = inline(look, "--undo", "undo-it", gh=Runs(rules=rules))
        self.assertNotIn("undo-it", look.calls)
        self.assertIn("outcome=undo-held", said)
        self.assertIn("names no release `workflow`", gh.sent[0][2]["body"])

    def test_as_a_job_of_the_release_with_nothing_released_since_it_undoes(self):
        look = looks(N, N, W, W)
        code, gh, said = inline(look, "--undo", "undo-it")
        self.assertIn("undo-it", look.calls)
        self.assertIn("outcome=undone", said)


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
        self.assertIn("undoes by itself only when it knows the release it watched is still the one live", guide)
        self.assertIn("--minutes 30", (root / "starter/factory-release-watch.yml").read_text())      # the default is unchanged


if __name__ == "__main__":
    unittest.main()
