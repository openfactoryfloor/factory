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

from factory import config, events, keep, sinks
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
                raise urllib.error.HTTPError("u", 404, "no", {}, io.BytesIO(b""))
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
        for error, words in ((urllib.error.HTTPError("u", 404, "no", {}, io.BytesIO(b"")), "There is no factory-events.yml"),
                             (urllib.error.HTTPError("u", 422, "no", {}, io.BytesIO(b"")), "copy the newer starter/factory-events.yml"),
                             (urllib.error.HTTPError("u", 403, "no", {}, io.BytesIO(b"")), "GitHub refused"),
                             (urllib.error.URLError("down"), "could not be started"), (TimeoutError(), "could not be started")):
            with self.subTest(error=error):
                self.assertIn(words, sinks.start_sweep(Hub(dispatch=error), ENV))

    def test_the_command_ends_well_whatever_happens(self):
        def broken(*a, **k):
            raise RuntimeError("anything")
        with mock.patch.object(sinks, "Once", broken), mock.patch.dict("os.environ", {"GITHUB_RUN_ID": "1"}, clear=True), mock.patch("builtins.print") as said:
            self.assertEqual(events.main(["start-sweep"]), 0)
        self.assertIn("six-hourly sweep", said.call_args[0][0])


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


if __name__ == "__main__":
    unittest.main()
