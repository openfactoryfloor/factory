"""A watch that runs in a workflow of its own: the gate waits for it, it knows which release it guards, it does not
undo over a later release, and the record reads how it ended."""
import contextlib
import datetime
import io
import os
import tempfile
import unittest
from unittest import mock

from factory import config, events, release, release_gate as rg, status, watch
from tests.test_release import GO, HEAD, HELD, LAST, WORKFLOW, Command, Hub, changed, run_of
from tests.test_watch import Clock, N, W, looks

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
    workflow: deploy.yml
    watch: release-watch.yml
    stations:
      - gate:
          unattended: true
          hold_when:
            - open_action: watch-failed
people:
  action_needed: [octocat]
"""
NOW = datetime.datetime(2026, 1, 15, 12, 0, 0, tzinfo=datetime.timezone.utc)
LONG_AGO, JUST_NOW = "2026-01-15T10:00:00Z", "2026-01-15T11:59:30Z"
LINE = {"id": "api", "workflow": "deploy.yml", "watch": "release-watch.yml"}


class Apart(Hub):
    """The release workflow's runs as the other tests have them, and beside them the watch workflow's."""

    def __init__(self, watches=(), notes=None, **more):
        super().__init__(rules=RULES, **more)
        self.watches, self.notes, self.one = watches, notes or {}, {}

    def get(self, path):
        if path.startswith("actions/workflows/release-watch.yml/runs?"):
            self.asked.append(path)
            if isinstance(self.watches, Exception):
                raise self.watches
            return {"workflow_runs": list(self.watches)}
        if path.startswith("actions/runs/") and "/jobs" not in path:
            self.asked.append(path)
            return self.one[int(path.split("/")[2])]
        if path.startswith("check-runs/"):
            return self.notes.get(int(path.split("/")[1]), [])
        return super().get(path)


def done(ident=77, at=LONG_AGO, **over):
    return run_of(ident=ident, updated_at=at, html_url=f"https://github.test/runs/{ident}", **over)


class Settings(unittest.TestCase):
    def lines(self, more):
        return rg.lines(config.parse(RULES.replace("    watch: release-watch.yml\n", more)))

    def test_the_watch_workflow_is_named_beside_the_release_workflow(self):
        self.assertEqual(rg.lines(config.parse(RULES))[0]["watch"], "release-watch.yml")
        self.assertIsNone(self.lines("")[0]["watch"])
        for bad in ("    watch: deploy.yml\n", "    watch: ../x.yml\n", "    watch: 3\n"):
            with self.assertRaises(rg.GateError):
                self.lines(bad)
        with self.assertRaises(rg.GateError):                # a watch workflow without the release workflow says nothing
            rg.lines(config.parse(RULES.replace("    workflow: deploy.yml\n", "")))


class Going(unittest.TestCase):
    def test_a_watch_not_finished_is_going(self):
        for state in ("queued", "in_progress", "waiting", "requested", "pending"):
            self.assertTrue(release.watch_going(Apart(watches=[{"id": 5, "status": state}], runs=[done()]), LINE, "88", NOW), state)

    def test_finished_watches_and_an_old_release_are_not(self):
        self.assertFalse(release.watch_going(Apart(watches=[{"id": 5, "status": "completed"}], runs=[done()]), LINE, "88", NOW))
        self.assertFalse(release.watch_going(Apart(runs=[]), LINE, "88", NOW))

    def test_a_release_run_that_has_only_just_finished_may_not_have_its_watch_listed_yet(self):
        self.assertTrue(release.watch_going(Apart(runs=[done(at=JUST_NOW)]), LINE, "88", NOW))
        # This run itself does not count, whatever GitHub says of it.
        self.assertFalse(release.watch_going(Apart(runs=[done(ident=88, at=JUST_NOW)]), LINE, "88", NOW))

    def test_a_release_on_its_way_out_is_waited_for_and_a_run_whose_gate_has_not_answered_is_not(self):
        going = done(ident=80, at=LONG_AGO, status="in_progress", conclusion=None)
        nothing = [GO[0], {**GO[1], "steps": [{"name": release.NOTHING_STEP, "conclusion": "success"}]}]
        for jobs, waits in ((GO[:2], True), (HELD[:2], False), ([GO[0]], False), ([], False), (nothing, False)):
            self.assertEqual(release.watch_going(Apart(runs=[done(), going], jobs={77: GO, 80: jobs}), LINE, "88", NOW), waits, jobs)
        with self.assertRaises(ValueError):
            release.watch_going(Apart(runs=[done(), going], jobs={77: GO, 80: None}), LINE, "88", NOW)

    def test_what_cannot_be_read_raises(self):
        for gh in (Apart(watches=ValueError("x"), runs=[done()]), Apart(runs=[done(at=None)]), Apart(runs=[done(at="soon")])):
            with self.assertRaises(Exception):
                release.watch_going(gh, LINE, "88", NOW)


class Waiting(unittest.TestCase):
    def wait(self, answers, minutes=75):
        """`answers`: what `watch_going` says each time it is asked; the last repeats."""
        clock, said = Clock(), list(answers)

        def going(*_):
            answer = said.pop(0) if len(said) > 1 else said[0]
            if isinstance(answer, Exception):
                raise answer
            return answer
        now = lambda: NOW + datetime.timedelta(seconds=clock.now)      # noqa: E731
        with mock.patch("factory.release.watch_going", going), contextlib.redirect_stdout(io.StringIO()):
            return release.wait_for_watch(None, LINE, "88", minutes, now, clock.sleep), clock

    def test_nothing_going_does_not_wait(self):
        self.assertEqual(self.wait([False])[0:1] + (self.wait([False])[1].slept,), (None, []))

    def test_it_waits_until_the_watch_is_over(self):
        why, clock = self.wait([True, True, True, False])
        self.assertEqual((why, clock.slept), (None, [release.WATCH_POLL] * 3))

    def test_a_watch_that_never_ends_holds(self):
        why, clock = self.wait([True], minutes=10)
        self.assertIn("had not finished after 10 minutes", why)
        self.assertLessEqual(sum(clock.slept), 10 * 60 + release.WATCH_POLL)

    def test_not_being_able_to_ask_holds(self):
        self.assertIn("could not be found out", self.wait([True, OSError("net")])[0])

    def test_minutes_out_of_range_are_the_usual(self):
        self.assertEqual([release.wait_minutes({"WATCH_WAIT_MINUTES": v}) for v in ("", "20", "0", "999", "soon")], [75, 20, 75, 75, 75])


class Decide(Command):
    def test_with_no_watch_going_a_release_goes(self):
        gh = Apart(files=[changed("api/orders.py")], runs=[done()])
        code, said, text = self.go(gh)
        self.assertEqual((code, said), (0, {"go": "true", "outcome": "release"}))
        self.assertTrue(any("release-watch.yml" in p for p in gh.asked))

    def test_a_watch_that_does_not_finish_holds_and_a_person_is_told(self):
        gh = Apart(files=[changed("api/orders.py")], runs=[done()])
        with mock.patch("factory.release.wait_for_watch", lambda *a, **k: "the watch after the previous release had not finished after 75 minutes"):
            code, said, text = self.go(gh)
        self.assertEqual((code, said), (0, {"go": "false", "outcome": "hold"}))
        self.assertIn("had not finished", gh.sent[0][2]["body"])

    def test_after_the_wait_everything_is_asked_again(self):
        gh = Apart(files=[changed("api/orders.py")], runs=[done()])

        def ends_badly(*a, **k):                             # the watch ends while the gate waits, and opens its issue
            gh.issues.append({"number": 7, "body": release.wrong_mark("api", "watch-failed"), "title": watch.title("api")})
        with mock.patch("factory.release.wait_for_watch", ends_badly):
            code, said, text = self.go(gh)
        self.assertEqual(said, {"go": "false", "outcome": "hold"})
        self.assertIn("watch-failed", text)

    def test_a_hold_and_a_persons_start_do_not_wait(self):
        def never(*a, **k):
            raise AssertionError("waited")
        with mock.patch("factory.release.wait_for_watch", never):
            self.assertEqual(self.go(Apart(files=[changed("api/orders.py")], runs=[done()], issues=[{"number": 7, "body": release.wrong_mark("api", "watch-failed")}]))[1]["go"], "false")
            self.assertEqual(self.go(Apart(runs=[done()]), EVENT="workflow_dispatch", TYPED="release")[1]["go"], "true")


PROMOTE = "Promote to production"


class Which(unittest.TestCase):
    def hub(self, run, jobs, **more):
        gh = Apart(runs=[run], jobs={run["id"]: jobs}, **more)
        gh.one[run["id"]] = run
        return gh

    def test_a_run_that_released_is_the_release(self):
        found = watch.the_release(self.hub(done(sha=LAST), GO), LINE, "main", "77", "")
        self.assertEqual((found["head"], found["number"], found["at"], found["url"]), (LAST, 77, LONG_AGO, "https://github.test/runs/77"))

    def test_runs_that_released_nothing_are_not(self):
        nothing = [GO[0], {**GO[1], "steps": [{"name": release.NOTHING_STEP, "conclusion": "success"}]}]
        for run, jobs in ((done(), HELD), (done(), nothing), (done(conclusion="failure"), GO), (done(head_branch="other"), GO),
                          (done(event="pull_request"), GO), (done(path=".github/workflows/other.yml"), GO), (done(status="in_progress"), GO)):
            self.assertIsNone(watch.the_release(self.hub(run, jobs), LINE, "main", "77", ""), (run, jobs))

    def test_with_the_releasing_job_named_it_is_that_job_that_counts(self):
        at = "2026-01-15T09:30:00Z"
        ok = [{"name": PROMOTE, "conclusion": "success", "completed_at": at}, {"name": "tidy up", "conclusion": "failure"}]
        # The releasing job finished and a later job failed: the release is live, and is watched all the same.
        self.assertEqual(watch.the_release(self.hub(done(conclusion="failure"), ok), LINE, "main", "77", PROMOTE)["at"], at)
        for jobs in ([{"name": PROMOTE, "conclusion": "skipped"}], [{"name": PROMOTE, "conclusion": "failure"}]):
            self.assertIsNone(watch.the_release(self.hub(done(), jobs), LINE, "main", "77", PROMOTE))
        for jobs in ([], ok + ok, [{"name": "promote", "conclusion": "success"}]):      # a name that is no one job's: not "nothing to watch"
            with self.assertRaises(ValueError):
                watch.the_release(self.hub(done(), jobs), LINE, "main", "77", PROMOTE)


class Whole(unittest.TestCase):
    def go(self, look, *more, later=(), jobs=None, later_jobs=None):
        first = done(sha=LAST)
        gh = Apart(runs=[first, *later], jobs={77: GO if jobs is None else jobs, **(later_jobs or {})})
        gh.one[77] = first
        gh.without_this_run = True                           # the watch's own run is not one of the release workflow's
        clock, seen = Clock(), {}

        def looking(command, timeout):
            seen.update(watch.EXTRA)
            return look(command, timeout)
        with tempfile.TemporaryDirectory() as tmp:
            # Started by GitHub when the release workflow finished: the wiring before 0.91.0, which works as it did.
            env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t", "GITHUB_SHA": HEAD, "GITHUB_RUN_ID": "500", "GITHUB_STEP_SUMMARY": os.path.join(tmp, "sum"),
                   "GITHUB_EVENT_NAME": "workflow_run"}
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), mock.patch.dict(watch.EXTRA, clear=True):
                code = watch.main(["--line", "api", "--check", "check-live", "--undo", "undo-it", "--release-run", "77", *more], env, looking, clock, clock.sleep, gh)
        return code, gh, out.getvalue(), seen, look.calls

    def test_a_run_that_released_nothing_is_not_watched(self):
        code, gh, said, seen, calls = self.go(looks(W), jobs=HELD)
        self.assertEqual((code, calls, gh.sent), (0, [], []))
        self.assertIn("nothing to watch", said)
        self.assertNotIn("::notice", said)

    def test_the_commands_are_told_which_release_and_the_notice_names_its_run(self):
        code, gh, said, seen, calls = self.go(looks(W))
        self.assertEqual(code, 0)
        self.assertEqual(seen, {"FACTORY_RELEASE_RUN": "77", "FACTORY_RELEASE_HEAD": LAST, "FACTORY_RELEASED_AT": LONG_AGO})
        self.assertIn(f"::notice title={watch.NOTICE}::line=api outcome=well run=77", said)

    def test_gone_wrong_is_undone_and_the_issue_is_about_the_release_not_this_run(self):
        code, gh, said, seen, calls = self.go(looks(N, N, W, W))
        self.assertEqual((code, calls), (1, ["check-live", "check-live", "undo-it", "check-live"]))
        body = gh.sent[0][2]["body"]
        self.assertIn(f"After `{LAST[:7]}` was released", body)
        self.assertIn("actions/runs/500, watching the release made by https://github.test/runs/77", body)
        self.assertIn("outcome=undone run=77", said)

    def test_no_undo_over_a_later_release(self):
        """v0.124.0: the watch undoes by itself only when every later run is known to have ended without releasing. A
        later run that released, or may yet (still going, its gate or its releasing job not shown to have stopped it),
        leaves the undo to a person, who is told."""
        going, ended = dict(status="in_progress", conclusion=None), dict(status="completed", conclusion="success")
        skipped = [{"name": PROMOTE, "status": "completed", "conclusion": "skipped"}]
        for later_jobs, more, state, undone, said_as in (
                (GO, (), going, False, "superseded"),                     # the gate said go: it released, or is releasing
                (HELD, (), going, False, "undo-held"),                    # still going: not known to have ended without releasing
                (HELD, (), ended, True, "undone"),                        # ended, held by its gate: it released nothing
                ([{"name": PROMOTE, "status": "in_progress", "conclusion": None}], ("--release-job", PROMOTE), going, False, "superseded"),
                (skipped, ("--release-job", PROMOTE), going, False, "undo-held"),
                (skipped, ("--release-job", PROMOTE), dict(status="completed", conclusion="failure"), True, "undone")):
            jobs = [{"name": PROMOTE, "conclusion": "success", "completed_at": LONG_AGO}] if more else GO
            code, gh, said, seen, calls = self.go(looks(N, N, W, W), *more, later=[done(ident=78, sha=HEAD, **state)],
                                                  jobs=jobs, later_jobs={78: later_jobs})
            with self.subTest(later_jobs=later_jobs, state=state):
                self.assertEqual(("undo-it" in calls, code), (undone, 1))
                self.assertIn(f"outcome={said_as} run=77", said)
                self.assertEqual(len(gh.sent), 1)                         # a person is told, whichever it was
                if said_as == "superseded":
                    self.assertIn("released again while this release was being watched", gh.sent[0][2]["body"])
                if said_as == "undo-held":
                    self.assertIn("could not tell whether this release is still the one live", gh.sent[0][2]["body"])

    def test_when_later_releases_cannot_be_read_nothing_is_undone_and_a_person_is_told(self):
        with mock.patch("factory.watch.later_release", return_value=("unknown", "GitHub's list of the release workflow's runs could not be read")):
            code, gh, said, seen, calls = self.go(looks(N, N, W, W))
        self.assertNotIn("undo-it", calls)
        self.assertIn("outcome=undo-held run=77", said)
        self.assertIn("could not be read", gh.sent[0][2]["body"])

    def test_a_release_that_cannot_be_read_fails_and_says_nothing_is_watched(self):
        with mock.patch("factory.watch.the_release", side_effect=OSError("net")):
            code, gh, said, seen, calls = self.go(looks(W))
        self.assertEqual((code, calls), (1, []))
        self.assertIn("NOTHING IS BEING WATCHED", said)

    def test_the_settings_are_checked(self):
        clock = Clock()
        with contextlib.redirect_stderr(io.StringIO()):
            # (v0.124.0: --release-job is taken without --release-run too: the job whose success counts a later run as a release)
            self.assertEqual(watch.main(["--line", "api", "--check", "c", "--release-run", "abc"], {}, looks(W), clock, clock.sleep, Apart()), 2)


# --- the record ---

from tests import test_release_events as tre      # noqa: E402

RECORD_RULES = tre.RULES.replace("    workflow: release.yml\n", "    workflow: release.yml\n    watch: release-watch.yml\n")


def watch_run(ident, conclusion="failure", event="workflow_run", branch="main"):
    return {"id": ident, "status": "completed", "conclusion": conclusion, "event": event, "head_branch": branch,
            "updated_at": "2026-01-15T12:50:00Z", "html_url": f"https://github.test/watch/{ident}"}


def note(text):
    return [{"title": watch.NOTICE, "message": text}]


class RecordHub(tre.Hub):
    def __init__(self, runs, jobs, watches, watch_jobs, notes):
        super().__init__(runs, jobs, notes)
        self.watches, self.watch_jobs = watches, watch_jobs

    def get(self, path):
        if path.startswith("actions/workflows/release-watch.yml/runs?"):
            assert "event=" not in path, path
            how = path.split("status=")[1].split("&")[0]
            assert how in ("failure", "cancelled", "timed_out"), path
            return {"workflow_runs": [w for w in self.watches if w.get("conclusion") == how]}
        if path.startswith("actions/runs/") and int(path.split("/")[2]) in self.watch_jobs:
            return {"jobs": self.watch_jobs[int(path.split("/")[2])]}
        return super().get(path)


class Record(unittest.TestCase):
    def events(self, runs, jobs, watches, said):
        gh = RecordHub(runs, jobs, watches, {w["id"]: [{"id": 9000 + w["id"], "name": "watch", "conclusion": "failure"}] for w in watches},
                       {9000 + ident: note(text) for ident, text in said.items()})
        return events.export_releases(gh, config.parse(RECORD_RULES), recorded=tre.RECORDED), gh

    def test_a_release_undone_by_a_watch_of_its_own_is_released_then_undone(self):
        found, _ = self.events([tre.run(1, tre.A)], {1: [tre.gate(1), tre.go(1)]}, [watch_run(50)], {50: "line=api outcome=undone run=1001"})
        self.assertEqual([e["type"] for e in found], ["shipment.started", "shipment.landed", "shipment.rolled_back"])
        back = found[-1]
        self.assertEqual((back["shipment"], back["time"], back["evidence"], back["reason"]["code"]),
                         ("api-1", "2026-01-15T12:50:00Z", "https://github.test/watch/50", "watch.undone"))
        self.assertEqual(events.check_lines([__import__("json").dumps(e) for e in found]), (3, []))

    def test_the_other_endings_and_the_watches_that_do_not_count(self):
        for text, station, code in (("line=api outcome=superseded run=1001", "watch", "watch.superseded"), ("line=api outcome=lost run=1001", "watch", "watch.lost")):
            found, _ = self.events([tre.run(1, tre.A)], {1: [tre.gate(1), tre.go(1)]}, [watch_run(50)], {50: text})
            self.assertEqual((found[-1]["type"], found[-1]["station"], found[-1]["reason"]["code"]), ("station.finished", station, code))
        for watches, text in (([watch_run(50)], "line=other outcome=undone run=1001"), ([watch_run(50)], "line=api outcome=undone run=2222"),
                              ([watch_run(50)], "line=api outcome=undone"), ([watch_run(50, event="workflow_dispatch", branch="other")], "line=api outcome=undone run=1001"),
                              ([watch_run(50, event="push")], "line=api outcome=undone run=1001"),
([watch_run(50, conclusion="success")], "line=api outcome=undone run=1001")):
            found, _ = self.events([tre.run(1, tre.A)], {1: [tre.gate(1), tre.go(1)]}, watches, {50: text})
            self.assertEqual([e["type"] for e in found], ["shipment.started", "shipment.landed"], (watches, text))

    def test_a_line_without_a_watch_of_its_own_asks_nothing_more(self):
        gh = tre.Hub([tre.run(1, tre.A)], {1: [tre.gate(1), tre.go(1)]})
        events.export_releases(gh, config.parse(tre.RULES), recorded=tre.RECORDED)
        self.assertFalse(any("release-watch" in p for p in gh.asked))

    def test_the_report_says_undone_and_the_last_release_is_the_one_before(self):
        runs = [tre.run(1, tre.A), tre.run(2, tre.B)]
        gh = RecordHub(runs, {1: [tre.gate(1), tre.go(1)], 2: [tre.gate(2), tre.go(2)]}, [watch_run(50)],
                       {50: [{"id": 9050, "name": "watch", "conclusion": "failure"}]}, {9050: note("line=api outcome=undone run=1002")})
        now = datetime.datetime(2026, 1, 15, 13, 0, 0, tzinfo=datetime.timezone.utc)
        line, = status.release_lines(gh, config.parse(RECORD_RULES), "2026-01-01T00:00:00Z", "2026-01-15T13:00:00Z", now)
        self.assertEqual((line["now"]["what"], line["released"], line["undone"]), ("undone", 2, 1))
        self.assertEqual(line["last_released"]["when"], "2026-01-15T12:01:40Z")       # run 1's, not the undone run 2's
        self.assertNotIn("before_last", line)
        self.assertNotIn("shipment", line["now"])


if __name__ == "__main__":
    unittest.main()
