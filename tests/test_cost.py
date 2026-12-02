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

    def __init__(self, runs, jobs=None, annotations=None, pulls=()):
        self.runs, self.jobs, self.annotations, self.asked, self.pulls = runs, jobs or {}, annotations or {}, [], list(pulls)

    total = None      # what GitHub says a day's search found in all, when a test says
    files = None      # {workflow file name: its text}; None: every workflow asked about calls the factory

    def raw_file(self, path, ref):
        self.asked.append(path)
        name = path.rsplit("/", 1)[-1]
        if self.files is None:
            return "jobs:\n  x:\n    uses: someone/factory/.github/workflows/reviewer.yml@abc\n"
        if name not in self.files:
            raise cost.urllib.error.HTTPError(path, 404, "Not Found", None, None)
        return self.files[name]

    def get(self, path):
        self.asked.append(path)
        if path.startswith("actions/runs?"):
            page = int(path.rsplit("page=", 1)[1])
            first, last = path.split("created=", 1)[1].split("&", 1)[0].split("..")
            mine = [r for r in self.runs if first <= r["created_at"] <= last][:1000]      # GitHub gives a thousand for a search, and no more
            return {"workflow_runs": mine[(page - 1) * 100:page * 100], **({"total_count": self.total} if self.total is not None else {})}
        if path.startswith("pulls?"):
            page = int(path.rsplit("page=", 1)[1])
            return sorted(self.pulls, key=lambda p: p["updated_at"], reverse=True)[(page - 1) * 100:page * 100]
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
        self.assertEqual(report["changes"], [{"change": 7, "ended": "still open", "runs": 2, "machine_usd": 0.024, "model_usd": 0.0}])
        self.assertEqual(len(hub.asked), 8)                      # one question for each day: no run of these asks a model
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
        self.assertEqual(report["changes"][0], {"change": 9, "ended": "still open", "runs": 2, "machine_usd": 0.012, "model_usd": 0.04})
        self.assertFalse(any(p.startswith("actions/runs/2/") for p in hub.asked))      # the tests' run is not asked about

    def test_cost_is_put_against_how_each_change_ended(self):
        def on(n, file, start, end, branch, event="pull_request", source="example/shop"):
            return {**run(n, file, start, end), "event": event, "head_branch": branch, "head_repository": {"full_name": source}}

        def change(n, branch, opened, closed=None, merged=False, labels=(), state=None, source="example/shop"):
            return {"number": n, "head": {"ref": branch, "repo": {"full_name": source}}, "created_at": opened, "closed_at": closed, "updated_at": closed or opened,
                    "merged_at": closed if merged else None, "state": state or ("closed" if closed else "open"), "labels": [{"name": lb} for lb in labels]}
        pulls = [change(1, "fix", "2026-11-30T09:00:00Z", "2026-11-30T11:00:00Z", merged=True),
                 change(2, "idea", "2026-11-30T09:00:00Z", labels=["Factory-Bin"]),
                 change(3, "old", "2026-11-30T09:00:00Z", "2026-11-30T10:00:00Z"),
                 change(4, "fix", "2026-11-30T12:00:00Z"),                                     # the branch name used again, later
                 change(5, "factory/item-8", "2026-11-30T14:03:00Z", labels=["factory-bin"]),
                 change(6, "theirs", "2026-11-30T09:00:00Z", source="someone/shop")]
        runs = [on(1, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:03:00Z", "fix"),                       # #1, merged
                on(2, "review.yml", "2026-11-30T11:00:30Z", "2026-11-30T11:01:30Z", "fix", "pull_request_target"),   # #1: started by its closing
                on(3, "tests.yml", "2026-11-30T12:01:00Z", "2026-11-30T12:02:00Z", "fix"),                       # #4, the later one
                on(4, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:06:00Z", "idea"),                      # #2, in the bin
                on(5, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:02:00Z", "old"),                       # #3, closed
                on(6, "tests.yml", "2026-11-30T10:30:00Z", "2026-11-30T10:31:00Z", "old"),                       # after #3 closed: no change's
                on(7, "factory-builder.yml", "2026-11-30T14:00:00Z", "2026-11-30T14:04:00Z", "main", "workflow_dispatch"),   # built #5
                on(8, "factory-builder.yml", "2026-11-30T15:00:00Z", "2026-11-30T15:04:00Z", "main", "workflow_dispatch"),   # built nothing
                on(9, "gate.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:02:00Z", "main", "issue_comment"),
                on(10, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:02:00Z", "theirs"),                   # the same branch name in this repository, not the fork's
                on(11, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:02:00Z", "theirs", source="someone/shop")]
        cfg = {"raw": {"bin": {"label": "factory-bin"}}}
        report = cost.gather(Hub(runs, pulls=pulls), cfg, 7, self.PRICES, False, NOW)
        self.assertEqual([(o["ended"], o["changes"], o["runs"], o["machine_usd"]) for o in report["outcomes"]],
                         [("merged", 1, 2, 0.018), ("in the bin", 2, 2, 0.054), ("closed without merging", 1, 1, 0.006), ("still open", 2, 2, 0.012)])
        self.assertEqual(report["on_no_change"], {"runs": 4, "machine_usd": 0.042, "model_usd": 0.0})
        self.assertEqual(sum(o["runs"] for o in report["outcomes"]) + report["on_no_change"]["runs"], report["runs"])
        self.assertEqual([(c["change"], c["ended"]) for c in report["changes"][:3]], [(2, "in the bin"), (5, "in the bin"), (1, "merged")])      # the five that cost most, dearest first
        self.assertEqual(len(report["changes"]), 5)
        text = cost.render(report)
        self.assertIn("in the bin                  2 changes     2 runs", text)
        self.assertIn("on no one change", text)
        self.assertFalse(report["changes_cut_short"])
        without = cost.gather(Hub(runs, pulls=pulls), None, 7, self.PRICES, False, NOW)      # no factory file: no bin to be in
        self.assertEqual([o["ended"] for o in without["outcomes"]], ["merged", "closed without merging", "still open"])

    def test_two_changes_that_fit_a_run_are_none_and_changes_untouched_in_the_period_are_not_read(self):
        both = [{"number": n, "head": {"ref": "fix"}, "created_at": "2026-11-30T09:00:00Z", "closed_at": None, "updated_at": "2026-11-30T09:00:00Z", "state": "open"} for n in (1, 2)]
        long_ago = {"number": 3, "head": {"ref": "was"}, "created_at": "2026-10-01T09:00:00Z", "closed_at": None, "updated_at": "2026-10-01T09:00:00Z", "state": "open"}
        runs = [{**run(1, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:02:00Z"), "event": "pull_request", "head_branch": "fix"},
                {**run(2, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:02:00Z"), "event": "pull_request", "head_branch": "was"},
                {**run(3, "tests.yml", "2026-11-30T09:01:00Z", "2026-11-30T09:02:00Z", pulls=[3]), "event": "pull_request", "head_branch": "was"}]
        report = cost.gather(Hub(runs, pulls=[*both, long_ago]), None, 7, self.PRICES, False, NOW)
        self.assertEqual((report["on_no_change"]["runs"], report["outcomes"]), (2, [{"ended": "still open", "changes": 1, "runs": 1, "machine_usd": 0.006, "model_usd": 0.0}]))
        many = [{"number": n, "head": {"ref": f"b{n}"}, "created_at": "2026-11-30T09:00:00Z", "updated_at": "2026-11-30T09:00:00Z", "state": "open"} for n in range(1, 1002)]
        self.assertTrue(cost.gather(Hub([], pulls=many), None, 7, self.PRICES, False, NOW)["changes_cut_short"])
        self.assertIn("NOT EVERY CHANGE WAS READ", cost.render({**report, "changes_cut_short": True}))

    def test_small_points(self):
        # A workflow with an ordinary name is the factory's only when its own text says so: asked once, however many runs.
        runs = [run(n, "review.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z") for n in (1, 2)] + [run(3, "gate.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z"),
                run(4, "factory-builder.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z")]
        hub = Hub(runs)
        hub.files = {"review.yml": "jobs:\n  lint:\n    runs-on: ubuntu-latest\n", "gate.yml": "      - run: python3 -m factory.review_gate\n"}
        by = {r["workflow"]: r["what"] for r in cost.gather(hub, None, 7, self.PRICES, False, NOW)["workflows"]}
        self.assertEqual(by, {"review.yml": None, "gate.yml": "the review gate", "factory-builder.yml": "the builder"})
        self.assertEqual(len([a for a in hub.asked if a.startswith(".github/workflows/")]), 2)
        hub.files = {}                                                   # a file that cannot be read is the project's own
        self.assertIsNone({r["workflow"]: r["what"] for r in cost.gather(hub, None, 7, self.PRICES, False, NOW)["workflows"]}["gate.yml"])
        # A day of exactly a thousand runs is whole when GitHub says a thousand is all there were.
        day = [run(n, "tests.yml", "2026-11-30T13:00:00Z", "2026-11-30T13:01:00Z") for n in range(1000)]
        whole, short, unsaid = Hub(day), Hub(day), Hub(day)
        whole.total, short.total = 1000, 1001
        self.assertEqual([cost.gather(h, None, 1, self.PRICES, False, NOW)["cut_short"] for h in (whole, short, unsaid)], [False, True, True])
        # A push to a change's own branch is the change's, after it has merged too; a push to main is nobody's.
        merged = {"number": 4, "head": {"ref": "fix"}, "created_at": "2026-11-30T09:00:00Z", "closed_at": "2026-11-30T11:00:00Z", "merged_at": "2026-11-30T11:00:00Z",
                  "updated_at": "2026-11-30T11:00:00Z", "state": "closed"}
        pushes = [{**run(1, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z"), "event": "push", "head_branch": "fix"},
                  {**run(2, "tests.yml", "2026-11-30T11:00:10Z", "2026-11-30T11:01:00Z"), "event": "push", "head_branch": "main"}]
        report = cost.gather(Hub(pushes, pulls=[merged]), None, 7, self.PRICES, False, NOW)
        self.assertEqual(([(o["ended"], o["runs"]) for o in report["outcomes"]], report["on_no_change"]["runs"]), ([("merged", 1)], 1))
        # With runs and none of them a change's, the report still says so, and says when not every change was read.
        none = cost.gather(Hub(pushes[1:]), None, 7, self.PRICES, False, NOW)
        text = cost.render({**none, "changes_cut_short": True})
        self.assertIn("on no one change", text)
        self.assertIn("NOT EVERY CHANGE WAS READ", text)
        # The model named is the one that cost most, not the first by alphabet.
        said = reviewer.spend({"total_cost_usd": 0.5, "usage": {"input_tokens": 10}, "modelUsage": {"claude-haiku-5-5": {"costUSD": 0.01}, "claude-sonnet-5-5": {"costUSD": 0.49}}})
        self.assertEqual(said["model"], "claude-sonnet-5-5")
        self.assertEqual(reviewer.spend({"usage": {"input_tokens": 10}, "modelUsage": {"b": "x", "a": {"costUSD": float("nan")}}})["model"], "a")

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
