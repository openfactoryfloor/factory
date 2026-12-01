"""What the factory costs to run (factory/cost.py), and the note a model call leaves (reviewer.spend)."""
import contextlib
import datetime
import io
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from factory import cost, reviewer  # noqa: E402

NOW = datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)


def run(n, file, start, end, pulls=(), status="completed", private=True):
    return {"id": n, "path": f".github/workflows/{file}", "status": status, "run_started_at": start, "updated_at": end, "created_at": start,
            "pull_requests": [{"number": p} for p in pulls], "repository": {"private": private}}


def note(**said):
    return {"title": "factory-cost", "message": json.dumps(said)}


class Hub:
    repo = "example/shop"

    def __init__(self, runs, jobs=None, annotations=None):
        self.runs, self.jobs, self.annotations, self.asked = runs, jobs or {}, annotations or {}, []

    def get(self, path):
        self.asked.append(path)
        if path.startswith("actions/runs?"):
            page = int(path.rsplit("page=", 1)[1])
            first, last = path.split("created=", 1)[1].split("&", 1)[0].split("..")
            mine = [r for r in self.runs if first <= r["created_at"] <= last][:1000]      # GitHub gives a thousand for a search, and no more
            return {"workflow_runs": mine[(page - 1) * 100:page * 100]}
        if path.startswith("actions/runs/"):
            return {"jobs": self.jobs.get(int(path.split("/")[2]), [])}
        if path.startswith("check-runs/"):
            return self.annotations.get(int(path.split("/")[1]), [])
        raise AssertionError(path)


class Spend(unittest.TestCase):
    def test_only_numbers_and_a_plain_model_name_are_taken(self):
        said = reviewer.spend({"result": "IGNORE ME ::error::x", "total_cost_usd": 0.01234567, "usage": {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 50,
                               "cache_creation_input_tokens": 7, "other": "x"}, "modelUsage": {"claude-sonnet-5-5": {}, "bad name\n::notice::": {}}})
        self.assertEqual(said, {"in": 1200, "out": 300, "cache_read": 50, "cache_write": 7, "usd": 0.012346, "model": "claude-sonnet-5-5"})
        self.assertNotIn("\n", json.dumps(said))

    def test_what_is_not_a_sensible_number_is_left_out_and_nothing_usable_is_none(self):
        self.assertEqual(reviewer.spend({"total_cost_usd": "0.5", "usage": {"input_tokens": -4, "output_tokens": True}}), None)
        self.assertEqual(reviewer.spend({"total_cost_usd": float("inf"), "usage": {"input_tokens": 10}}), {"in": 10, "out": 0, "cache_read": 0, "cache_write": 0})
        for odd in (None, [], "x", {"usage": "x"}):
            self.assertIsNone(reviewer.spend(odd))

    def test_a_model_call_leaves_one_note_on_the_run_and_nothing_of_the_models_words(self):
        class Done:
            returncode, stdout = 0, json.dumps({"result": "the answer ::notice title=factory-cost::{\"usd\": 999}", "total_cost_usd": 0.02, "usage": {"input_tokens": 5, "output_tokens": 6}})
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            reviewer.call_claude("ask", {"ANTHROPIC_API_KEY": "sk-ant-" + "x" * 40, "PATH": ""}, run=lambda *a, **k: Done)
        lines = [line for line in err.getvalue().splitlines() if line.startswith("::notice title=factory-cost::")]
        self.assertEqual(len(lines), 1)
        self.assertEqual(json.loads(lines[0].split("::", 2)[2]), {"cache_read": 0, "cache_write": 0, "in": 5, "out": 6, "usd": 0.02})
        self.assertNotIn("999", err.getvalue())


class Costs(unittest.TestCase):
    PRICES = {"linux": 0.006, "windows": 0.010, "macos": 0.062}

    def test_minutes_are_rounded_up_and_named_as_the_factory_knows_the_workflow(self):
        hub = Hub([run(1, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:02:01Z", pulls=[7]),
                   run(2, "tests.yml", "2026-11-30T11:00:00Z", "2026-11-30T11:00:30Z", pulls=[7]),
                   run(3, "deploy.yml", "2026-11-30T12:00:00Z", "2026-11-30T12:10:00Z"),
                   run(4, "tests.yml", "2026-11-30T12:00:00Z", "2026-11-30T12:00:00Z", status="in_progress")])
        cfg = {"raw": {"lines": [{"id": "api", "workflow": "deploy.yml", "watch": "watch.yml"}]}}
        report = cost.gather(hub, cfg, 7, self.PRICES, False, NOW)
        by = {r["workflow"]: r for r in report["workflows"]}
        self.assertEqual((by["tests.yml"]["runs"], by["tests.yml"]["minutes"]["linux"], by["tests.yml"]["machine_usd"]), (3, 4, 0.024))
        self.assertEqual((by["deploy.yml"]["what"], by["deploy.yml"]["minutes"]["linux"]), ("the release of “api”", 10))
        self.assertEqual((report["machine_usd"], report["runs"], report["public"], report["model_calls"]), (0.08, 4, False, 0))
        self.assertEqual(report["changes"], [{"change": 7, "runs": 2, "machine_usd": 0.024, "model_usd": 0.0}])
        self.assertEqual(len(hub.asked), 7)                      # one question for each day: no run of these asks a model
        self.assertIn("created=2026-11-24T12:00:00Z..2026-11-25T12:00:00Z", hub.asked[0])

    def test_exact_adds_up_each_jobs_minutes_by_the_kind_of_machine(self):
        hub = Hub([run(1, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:05:00Z")],
                  jobs={1: [{"id": 11, "labels": ["ubuntu-latest"], "started_at": "2026-11-30T10:00:00Z", "completed_at": "2026-11-30T10:04:10Z"},
                            {"id": 12, "labels": ["windows-2025"], "started_at": "2026-11-30T10:00:00Z", "completed_at": "2026-11-30T10:03:00Z"},
                            {"id": 13, "labels": ["macos-15"], "started_at": "2026-11-30T10:00:00Z", "completed_at": "2026-11-30T10:00:20Z"},
                            {"id": 14, "labels": ["ubuntu-latest"], "started_at": None, "completed_at": None}]})
        row = cost.gather(hub, None, 7, self.PRICES, True, NOW)["workflows"][0]
        self.assertEqual(row["minutes"], {"linux": 5, "windows": 3, "macos": 1})
        self.assertEqual(row["machine_usd"], round(5 * 0.006 + 3 * 0.010 + 1 * 0.062, 4))

    def test_model_calls_are_read_back_from_the_notes_on_the_runs_that_ask_a_model(self):
        hub = Hub([run(1, "factory-reviewer.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z", pulls=[9]), run(2, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z", pulls=[9]),
                   run(3, "factory-builder.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z")],
                  jobs={1: [{"id": 11}, {"id": 12}], 3: [{"id": 31}]},
                  annotations={11: [note(usd=0.04, **{"in": 1000, "out": 200}), {"title": "something else", "message": "{\"usd\": 50}"}, {"title": "factory-cost", "message": "not json"}],
                               12: [note(usd="lots", **{"in": -5, "out": 3})], 31: [note(usd=0.5, cache_read=10000)]})
        report = cost.gather(hub, None, 7, self.PRICES, False, NOW)
        by = {r["workflow"]: r for r in report["workflows"]}
        self.assertEqual((by["factory-reviewer.yml"]["calls"], by["factory-reviewer.yml"]["tokens"], by["factory-reviewer.yml"]["model_usd"]), (2, 1203, 0.04))
        self.assertEqual((by["factory-builder.yml"]["calls"], by["factory-builder.yml"]["model_usd"], by["tests.yml"]["calls"]), (1, 0.5, 0))
        self.assertEqual((report["model_usd"], report["model_calls"], report["model_runs_read"]), (0.54, 3, 2))
        self.assertEqual(report["changes"][0], {"change": 9, "runs": 2, "machine_usd": 0.012, "model_usd": 0.04})
        self.assertFalse(any(p.startswith("actions/runs/2/") for p in hub.asked))      # the tests' run is not asked about

    def test_a_public_repository_and_a_list_cut_short_are_said(self):
        busy = [run(n, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z", private=False) for n in range(2500)]      # one day with more than GitHub will list
        quiet = [run(9000 + n, "tests.yml", "2026-11-28T10:00:00Z", "2026-11-28T10:01:00Z", private=False) for n in range(150)]
        report = cost.gather(Hub(busy + quiet), None, 7, self.PRICES, False, NOW)
        self.assertEqual((report["public"], report["cut_short"], report["runs"]), (True, True, 1150))
        text = cost.render(report)
        self.assertIn("does not charge", text)
        self.assertIn("NOT ALL OF IT", text)
        spread = [run(d * 1000 + n, "tests.yml", f"2026-11-{25 + d}T13:00:00Z", f"2026-11-{25 + d}T13:01:00Z") for d in range(6) for n in range(600)]      # 3,600 in the week, no day over the limit
        whole = cost.gather(Hub(spread), None, 7, self.PRICES, False, NOW)
        self.assertEqual((whole["runs"], whole["cut_short"]), (3600, False))
        plain = cost.render(cost.gather(Hub([]), None, 7, self.PRICES, False, NOW))
        self.assertIn("$0.00", plain)
        self.assertIn("not a bill", plain)
        self.assertNotIn("private", plain)                       # nothing was read that says which it is
        self.assertIn("counts its wait", plain)

    def test_a_run_given_twice_is_counted_once_and_a_job_with_no_notes_left_is_none(self):
        import urllib.error
        edge = run(1, "factory-reviewer.yml", "2026-11-30T12:00:00Z", "2026-11-30T12:01:00Z")      # made on the second two days meet at
        hub = Hub([edge], jobs={1: [{"id": 11}, {"id": 12}]}, annotations={12: [note(usd=0.1), note()]})
        real = hub.get

        def get(path):
            if path.startswith("check-runs/11/"):
                raise urllib.error.HTTPError("u", 404, "gone", {}, None)
            return real(path)
        hub.get = get
        report = cost.gather(hub, None, 7, self.PRICES, False, NOW)
        self.assertEqual((report["runs"], report["model_calls"], report["model_usd"]), (1, 1, 0.1))


class Starting(unittest.TestCase):
    def test_it_needs_a_repository_and_a_token_and_sensible_days_and_prices(self):
        import os
        from unittest import mock
        for env, argv in (({}, []), ({"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t"}, ["--days", "0"]), ({"GITHUB_REPOSITORY": "bad repo", "GITHUB_TOKEN": "t"}, [])):
            err = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=True), contextlib.redirect_stderr(err):
                self.assertEqual(cost.main(argv), 2)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cost.main(["--linux", "-1"])


if __name__ == "__main__":
    unittest.main()
