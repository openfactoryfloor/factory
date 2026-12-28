"""Starting the events workflow after a run a workflow's own token started (events-start.yml, sinks.start_sweep):
the batching timer's release and the watch the release starts. Offline: GitHub is made up."""
import datetime
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error
from unittest import mock

import yaml

from factory import config, events, keep, release, sinks, watch
import made_up_http as httperror
import test_release_events as rel

ROOT = pathlib.Path(__file__).resolve().parents[1]
WITH_SINK = rel.RULES + "events:\n  - sink: https://events.example.com/x\n"


class Hub:
    repo = "example/shop"

    def __init__(self, rules=WITH_SINK, dispatch=None, branch="main"):
        self.rules, self.dispatch, self.branch, self.sent = rules, dispatch, branch, []

    def _request(self, method, path, body=None, accept=None):
        if method == "GET" and path == f"contents/{config.FILE}":
            if self.rules is None:
                raise httperror.HTTPError("u", 404, "no", {}, io.BytesIO(b""))
            return self.rules.encode()
        if method == "POST":
            self.sent.append((path, body))
            if self.dispatch:
                raise self.dispatch
            return b""
        raise AssertionError((method, path))

    def get(self, path):
        if path == "":
            return {"default_branch": self.branch}
        raise AssertionError(path)


ENV = {"GITHUB_RUN_ID": "4242"}


class StartSweep(unittest.TestCase):
    def test_it_starts_only_the_projects_events_workflow_on_the_default_branch_with_this_runs_id(self):
        hub = Hub(branch="trunk")
        said = sinks.start_sweep(hub, ENV)
        self.assertEqual(hub.sent, [("actions/workflows/factory-events.yml/dispatches", {"ref": "trunk", "inputs": {"after_run": "4242"}})])
        self.assertIn("Started factory-events.yml on trunk", said)

    def test_it_starts_nothing_when_no_sink_is_named_or_the_file_cannot_be_read_or_this_is_not_a_run(self):
        for hub, env in ((Hub(rules=rel.RULES), ENV), (Hub(rules=None), ENV), (Hub(), {}), (Hub(), {"GITHUB_RUN_ID": "12; rm"}), (Hub(branch="a b"), ENV)):
            sinks.start_sweep(hub, env)
            self.assertEqual(hub.sent, [])

    def test_whatever_github_answers_it_says_so_and_never_raises(self):
        for error, words in ((httperror.HTTPError("u", 404, "no", {}, io.BytesIO(b"")), "There is no factory-events.yml"),
                             (httperror.HTTPError("u", 422, "no", {}, io.BytesIO(b"")), "copy the newer starter/factory-events.yml"),
                             (httperror.HTTPError("u", 403, "no", {}, io.BytesIO(b"")), "GitHub refused"),
                             (urllib.error.URLError("down"), "could not be started"), (TimeoutError(), "could not be started")):
            with self.subTest(error=error):
                self.assertIn(words, sinks.start_sweep(Hub(dispatch=error), ENV))

    def test_the_command_ends_well_whatever_happens(self):
        def broken(*a, **k):
            raise RuntimeError("anything")
        with mock.patch.object(sinks, "Once", broken), mock.patch.dict("os.environ", {"GITHUB_RUN_ID": "1"}, clear=True), mock.patch("builtins.print") as said:
            self.assertEqual(events.main(["start-sweep"]), 0)
        self.assertIn("scheduled sweep", said.call_args[0][0])


class WaitForTheRun(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.place = keep.under(keep.Files(pathlib.Path(self.dir.name)), "example/shop")

    def hub(self, states):
        class Runs(rel.Hub):
            def get(self, path):
                if path == "actions/runs/1030":
                    return {"status": states.pop(0) if len(states) > 1 else states[0]}
                return super().get(path)
        return Runs([rel.run(30, rel.A)], {30: [rel.gate(30)]})

    def test_it_waits_for_the_run_to_finish_then_sends_its_events(self):
        cfg = config.parse(WITH_SINK)
        waited, got = [], []
        code, said = sinks.run(self.hub(["in_progress", "in_progress", "completed"]), cfg, self.place, {}, now=datetime.datetime(2026, 1, 15, 12, 31, tzinfo=datetime.timezone.utc),
                               post=lambda a, b, h, t: got.append(json.loads(b)) or 200, sleep=lambda s: None, releases_only=True, wait=waited.append, after_run="1030")
        self.assertEqual(code, 0)
        self.assertEqual(waited[:2], [sinks.AFTER_RUN_EVERY, sinks.AFTER_RUN_EVERY])
        self.assertEqual([e["type"] for e in got], ["shipment.held"])

    def test_a_run_that_does_not_finish_in_time_is_left_to_the_sweep(self):
        clock = [0.0]
        waited, got = [], []

        def wait(seconds):
            waited.append(seconds)
            clock[0] += seconds
        code, said = sinks.run(self.hub(["in_progress"]), config.parse(WITH_SINK), self.place, {}, post=lambda *a: got.append(a) or 200, sleep=lambda s: None,
                               releases_only=True, wait=wait, after_run="1030", clock=lambda: clock[0])
        self.assertEqual((code, got), (0, []))
        self.assertIn("did not finish within 10 minutes", said[0])
        self.assertLessEqual(sum(waited), sinks.AFTER_RUN_MOST)

    def test_only_a_number_is_waited_for(self):
        self.assertFalse(sinks.finished(None, "1; rm -rf", lambda s: None))


class Workflows(unittest.TestCase):
    def load(self, path):
        data = yaml.safe_load((ROOT / path).read_text(encoding="utf-8"))
        data["on"] = data.pop(True, data.get("on"))
        return data

    def test_the_reusable_job_holds_only_actions_write_and_contents_read_and_cannot_fail(self):
        data = self.load(".github/workflows/events-start.yml")
        (job,) = data["jobs"].values()
        self.assertEqual(job["permissions"], {"actions": "write", "contents": "read"})
        self.assertEqual(job["name"], "factory-events-start")
        for step in job["steps"]:
            self.assertIs(step.get("continue-on-error"), True, step)
            self.assertNotIn("${{", step.get("run", ""))
        self.assertEqual(job["steps"][-1]["run"], "python3 -m factory.events start-sweep")
        self.assertEqual(sinks.SWEEP_WORKFLOW, "factory-events.yml")

    def test_the_release_starter_tells_only_after_the_timers_runs_from_a_job_of_its_own(self):
        jobs = self.load("starter/factory-release.yml")["jobs"]
        tell = jobs["tell"]
        self.assertEqual(tell["permissions"], {"actions": "write", "contents": "read"})
        self.assertTrue(tell["uses"].startswith("openfactoryfloor/factory/.github/workflows/events-start.yml@"))
        for words in ("github.event_name == 'workflow_dispatch'", "github.triggering_actor == 'github-actions[bot]'", "needs.gate.outputs.outcome == 'hold'",
                      "needs.production.result == 'success'", "!cancelled()"):
            self.assertIn(words, tell["if"])
        self.assertNotIn("actions", jobs["production"]["permissions"])          # the job that releases keeps its token
        self.assertNotIn("actions", self.load("starter/factory-release.yml").get("permissions") or {})

    def test_the_watch_starter_tells_only_when_the_watch_found_something(self):
        data = self.load("starter/factory-release-watch.yml")
        tell = data["jobs"]["tell"]
        self.assertEqual(tell["permissions"], {"actions": "write", "contents": "read"})
        self.assertIn("needs.watch.result == 'failure'", tell["if"])
        self.assertIn("github.triggering_actor == 'github-actions[bot]'", tell["if"])
        self.assertEqual(data["jobs"]["watch"]["permissions"].get("actions"), "read")   # the watch keeps its token
        self.assertEqual(data["permissions"], {"contents": "read"})

    def test_the_events_workflow_starts_nothing_and_takes_only_a_run_id(self):
        data = self.load("starter/factory-events.yml")
        (job,) = data["jobs"].values()
        self.assertNotIn("write", set(job["permissions"].values()))             # no actions: write: nothing loops
        self.assertEqual(set(data["on"]["workflow_dispatch"]["inputs"]), {"after_run"})
        self.assertNotIn("factory-events", data["on"]["workflow_run"]["workflows"])

    def test_the_tell_job_is_never_a_station_of_the_record(self):
        self.assertIsNone(events.failed_at([{"name": "tell / factory-events-start", "conclusion": "failure"}]))



# --- the tell job ending badly changes nothing the gate, the record or the watch read (F162) ---

ENDINGS = ("timed_out", "cancelled", "failure", "skipped", "success")
BOT = {"login": "github-actions[bot]", "type": "Bot"}


def tell(how):
    return {"name": "tell / " + release.TELL_JOB, "conclusion": how}


def run_said(how):
    """What GitHub may call the whole run when every other job succeeded and the tell job ended so."""
    return ("success",) if how in ("success", "skipped") else ("failure", "cancelled", "timed_out")


class PassedOver(unittest.TestCase):
    def timer_run(self, said, **over):
        from tests.test_release import run_of
        return run_of(event="workflow_dispatch", triggering_actor=BOT, conclusion=said, **over)

    def test_a_timer_release_stays_a_release_however_the_tell_job_ended(self):
        from tests.test_release import GO, WORKFLOW
        for how in ENDINGS:
            for said in run_said(how):
                run, jobs = self.timer_run(said), [*GO, tell(how)]
                self.assertEqual(release.concluded(run, jobs), "success", (how, said))
                self.assertTrue(release.was_release(run, jobs, "example/shop", "main", WORKFLOW, "api"), (how, said))

    def test_a_release_whose_production_failed_is_not_one_whatever_the_tell_job_did(self):
        from tests.test_release import GO, WORKFLOW
        failed = [*GO[:2], {"name": "production", "conclusion": "failure"}]
        for how in ENDINGS:
            for said in ("failure", "cancelled", "timed_out"):
                run = self.timer_run(said)
                self.assertNotEqual(release.concluded(run, [*failed, tell(how)]), "success", (how, said))
                self.assertFalse(release.was_release(run, [*failed, tell(how)], "example/shop", "main", WORKFLOW, "api"), (how, said))
        # A production cancelled half way is not a release either, whatever the tell job did.
        cancelled = [*GO[:2], {"name": "production", "conclusion": "cancelled"}]
        for how in ENDINGS:
            self.assertFalse(release.was_release(self.timer_run("cancelled"), [*cancelled, tell(how)], "example/shop", "main", WORKFLOW, "api"), how)

    def test_only_the_tell_job_is_passed_over_and_only_in_the_newest_attempt(self):
        from tests.test_release import GO
        run = self.timer_run("failure", run_attempt=2)
        older = [{**j, "run_attempt": 1} for j in [*GO, tell("success")]]
        newest = [{**j, "run_attempt": 2} for j in [*GO[:2], {"name": "production", "conclusion": "timed_out"}, tell("timed_out")]]
        self.assertEqual(release.concluded(run, older + newest), "failure")
        self.assertEqual(release.concluded(run, [{"name": "other / something-else", "conclusion": "timed_out"}, *GO]), "failure")
        self.assertEqual(release.concluded(run, [tell("timed_out")]), "failure")      # nothing else to judge by: GitHub's word

    def test_the_gate_finds_a_timer_release_as_its_last_release_however_the_tell_job_ended(self):
        from tests.test_release import GO, LAST, WORKFLOW, Hub
        for how in ENDINGS:
            for said in run_said(how):
                gh = Hub(runs=[self.timer_run(said)], jobs={77: [*GO, tell(how)]})
                self.assertEqual(release.last_release(gh, "api", "main", WORKFLOW, "88"), LAST, (how, said))
                self.assertIsNone(release.tried_at_head(gh, "api", "main", WORKFLOW, LAST), (how, said))

    def test_a_run_no_workflow_token_started_is_judged_by_githubs_word_and_its_jobs_are_not_read(self):
        from tests.test_release import GO, WORKFLOW, Hub, run_of
        gh = Hub(runs=[run_of(conclusion="failure")], jobs={77: [*GO, tell("timed_out")]})
        self.assertIsNone(release.last_release(gh, "api", "main", WORKFLOW, "88"))
        self.assertFalse(any("/jobs" in p for p in gh.asked))
        self.assertFalse(release.may_have_told(run_of(conclusion="failure", event="workflow_dispatch", triggering_actor={"login": "bob"})))

    def test_the_record_says_landed_however_the_tell_job_ended(self):
        from tests import test_release_events as tre
        for how in ENDINGS:
            for said in run_said(how):
                gh = tre.Hub([tre.run(1, tre.A, said, event="workflow_dispatch", triggering_actor=BOT)], {1: [tre.gate(1), tre.go(1), tell(how)]})
                self.assertEqual([e["type"] for e in tre.export(gh)], ["shipment.started", "shipment.landed"], (how, said))

    def test_what_the_next_release_carried_is_counted_from_a_timer_release_whose_tell_job_ended_badly(self):
        from tests import test_release_events as tre
        for how in ("timed_out", "cancelled", "failure"):
            gh = tre.Hub([tre.run(2, tre.C), tre.run(1, tre.A, "failure", event="workflow_dispatch", triggering_actor=BOT)],
                         {1: [tre.gate(1), tre.go(1), tell(how)], 2: [tre.gate(2), tre.go(2)]},
                         commits={f"commits/{tre.A}": tre.message("Fix a thing (#7)"), f"compare/{tre.A}...{tre.C}": {"commits": [tre.message("Fix another (#9)")]}})
            found = tre.export(gh)
            self.assertEqual([e.get("carries") for e in found if e["type"] == "shipment.started"], [[7], [9]], how)
            self.assertNotIn(f"commits/{tre.C}", gh.asked, how)      # counted from the release, not from nothing

    def test_the_record_says_a_failed_release_or_one_failed_before_the_gate_failed_and_never_blames_the_tell_job(self):
        from tests import test_release_events as tre
        for how in ENDINGS:
            gh = tre.Hub([tre.run(1, tre.A, "failure", event="workflow_dispatch", triggering_actor=BOT)],
                         {1: [tre.gate(1), tre.go(1), {"name": "production", "conclusion": "failure"}, tell(how)]})
            found = tre.export(gh)
            self.assertEqual([(e["type"], e.get("station")) for e in found], [("shipment.started", None), ("station.finished", "production")], how)
            gh = tre.Hub([tre.run(1, tre.A, "failure", event="workflow_dispatch", triggering_actor=BOT)],
                         {1: [{"name": "release / staging", "conclusion": "failure"}, tell(how)]})
            self.assertEqual([(e["type"], e.get("station")) for e in tre.export(gh)], [("station.finished", "staging")], how)
        gh = tre.Hub([tre.run(1, tre.A, "failure", event="workflow_dispatch", triggering_actor=BOT)], {1: [{"name": "release / staging", "conclusion": "skipped"}, tell("failure")]})
        self.assertEqual(tre.export(gh), [])

    def test_a_newer_timer_release_is_seen_by_the_watch_however_its_tell_job_ended(self):
        from tests.test_release import GO, Hub, run_of
        line = {"id": "api", "workflow": "deploy.yml", "watch": "release-watch.yml"}
        older = run_of(ident=70, when="2026-01-01T00:00:00Z")
        for how in ENDINGS:
            for said in run_said(how):
                newer = run_of(ident=77, when="2026-01-02T00:00:00Z", event="workflow_dispatch", triggering_actor=BOT, conclusion=said)
                gh = Hub(runs=[older, newer], jobs={70: GO, 77: [*GO, tell(how)]})
                self.assertTrue(watch.released_after(gh, line, "main", older, ""), (how, said))
                self.assertIsNotNone(watch.let_go(gh, newer, line, "", True), (how, said))

    def test_a_finished_watch_is_read_as_it_ended_whatever_its_tell_job_did(self):
        class Jobs:
            def __init__(self, jobs):
                self.jobs, self.asked = jobs, []

            def get(self, path):
                self.asked.append(path)
                return {"jobs": self.jobs}
        for watched in ("success", "failure"):
            for how in ENDINGS:
                for said in ((watched,) if how in ("success", "skipped") else ("failure", "cancelled", "timed_out")):
                    run = {"id": 50, "event": "workflow_dispatch", "triggering_actor": BOT, "conclusion": said}
                    found = watch.watch_concluded(Jobs([{"name": "watch", "conclusion": watched}, tell(how)]), run)
                    self.assertEqual(found, "failure" if watched == "failure" else (said if said == "success" else "success"), (watched, how, said))
        # A watch that was itself cancelled stays cancelled; a watch no workflow token started is not read again.
        run = {"id": 50, "event": "workflow_dispatch", "triggering_actor": BOT, "conclusion": "cancelled"}
        self.assertEqual(watch.watch_concluded(Jobs([{"name": "watch", "conclusion": "cancelled"}, tell("skipped")]), run), "cancelled")
        hub = Jobs([])
        self.assertEqual(watch.watch_concluded(hub, {**run, "event": "workflow_run"}), "cancelled")
        self.assertEqual(hub.asked, [])

    def test_the_record_reads_an_undo_whose_tell_job_was_cancelled_or_ran_out_of_time(self):
        from tests.test_watch_apart import Record, watch_run
        from tests import test_release_events as tre
        case = Record("test_a_release_undone_by_a_watch_of_its_own_is_released_then_undone")
        for said in ("failure", "cancelled", "timed_out"):
            watches = [{**watch_run(50, conclusion=said, event="workflow_dispatch"), "triggering_actor": BOT}]
            found, _ = case.events([tre.run(1, tre.A)], {1: [tre.gate(1), tre.go(1)]}, watches, {50: "line=api outcome=undone run=1001"})
            self.assertEqual([e["type"] for e in found], ["shipment.started", "shipment.landed", "shipment.rolled_back"], said)
        # A cancelled watch run that no workflow token started is not read: it is not this job's doing.
        found, gh = case.events([tre.run(1, tre.A)], {1: [tre.gate(1), tre.go(1)]}, [watch_run(50, conclusion="cancelled", event="workflow_run")],
                                {50: "line=api outcome=undone run=1001"})
        self.assertEqual([e["type"] for e in found], ["shipment.started", "shipment.landed"])

    def test_a_full_page_of_jobs_never_overrides_githubs_word(self):
        """The reviewer's case: a token-started run that failed, a bad tell job, and a page of 100 jobs that left
        out the failed production job. A failed release must not be counted."""
        from tests.test_release import GO, LAST, WORKFLOW, Hub
        from tests import test_release_events as tre
        filler = [{"name": f"check {n}", "conclusion": "success"} for n in range(100 - len(GO) - 1)]
        for how in ("timed_out", "cancelled", "failure"):
            for said in ("failure", "cancelled", "timed_out"):
                full = [*GO[:2], *filler, tell(how)]            # production (failed) is on the next page, not read
                self.assertEqual(len(full), release.JOBS_PAGE - 1)
                page = full + [{"name": "check last", "conclusion": "success"}]
                self.assertEqual(len(page), release.JOBS_PAGE)
                run = self.timer_run(said)
                self.assertEqual(release.concluded(run, page), said, (how, said))
                self.assertFalse(release.was_release(run, page, "example/shop", "main", WORKFLOW, "api"), (how, said))
                gh = Hub(runs=[run], jobs={77: page})
                self.assertIsNone(release.last_release(gh, "api", "main", WORKFLOW, "88"), (how, said))
                self.assertIsNotNone(release.tried_at_head(gh, "api", "main", WORKFLOW, LAST), (how, said))
                rgh = tre.Hub([tre.run(1, tre.A, said, event="workflow_dispatch", triggering_actor=BOT)],
                              {1: [tre.gate(1), tre.go(1), *filler, tell(how), {"name": "check last", "conclusion": "success"}]})
                self.assertNotIn("shipment.landed", [e["type"] for e in tre.export(rgh)], (how, said))
                # One job fewer, and every job is provably read: the tell job is passed over.
                self.assertEqual(release.concluded(run, full), "success", (how, said))

    def test_every_jobs_read_that_the_passing_over_relies_on_asks_for_a_full_page(self):
        import re as re_
        for name in ("release.py", "events.py", "watch.py"):
            text = (ROOT / "factory" / name).read_text()
            asked = re_.findall(r"/jobs\?per_page=(\d+)", text)
            self.assertTrue(asked, name)
            self.assertEqual(set(asked), {str(release.JOBS_PAGE)}, name)

    def test_the_tell_jobs_name_is_the_one_the_reusable_workflow_gives(self):
        text = yaml.safe_load((ROOT / ".github/workflows/events-start.yml").read_text())
        self.assertEqual([j["name"] for j in text["jobs"].values()], [release.TELL_JOB])
        self.assertTrue(text[True]["workflow_call"]["inputs"]["factory_ref"]["required"])
        self.assertNotIn("default", text[True]["workflow_call"]["inputs"]["factory_ref"])
        steps = text["jobs"]["start"]["steps"]
        self.assertTrue(all(isinstance(st.get("timeout-minutes"), int) and st["timeout-minutes"] <= 3 and st.get("continue-on-error") is True for st in steps))
        for name in ("factory-release.yml", "factory-release-watch.yml"):
            self.assertIn("tell", yaml.safe_load((ROOT / "starter" / name).read_text())["jobs"], name)

if __name__ == "__main__":
    unittest.main()
