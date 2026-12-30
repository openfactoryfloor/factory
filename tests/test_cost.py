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
import made_up_http as httperror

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
    refused = {}      # {workflow file name: the HTTP code GitHub refuses its reading with}
    changed = {}      # {change: the files it changes}
    requests = {}     # {request: its labels}

    def raw_file(self, path, ref):
        self.asked.append(path)
        name = path.rsplit("/", 1)[-1]
        if name in self.refused:
            raise httperror.HTTPError(path, self.refused[name], "Refused", None, None)
        if self.files is None:
            return "jobs:\n  x:\n    uses: someone/factory/.github/workflows/reviewer.yml@abc\n"
        if name not in self.files:
            raise httperror.HTTPError(path, 404, "Not Found", None, None)
        return self.files[name]

    def get(self, path):
        self.asked.append(path)
        if path.startswith("actions/runs?"):
            page = int(path.rsplit("page=", 1)[1])
            first, last = path.split("created=", 1)[1].split("&", 1)[0].split("..")
            mine = [r for r in self.runs if first <= r["created_at"] <= last][:1000]      # GitHub gives a thousand for a search, and no more
            return {"workflow_runs": mine[(page - 1) * 100:page * 100], **({"total_count": self.total} if self.total is not None else {})}
        if path.startswith("pulls/"):
            return [{"filename": f} if isinstance(f, str) else f for f in self.changed.get(int(path.split("/")[1]), [])]
        if path.startswith("issues/"):
            number = int(path.split("/")[1])
            if number not in self.requests:
                raise httperror.HTTPError(path, 404, "Not Found", None, None)
            return {"number": number, "labels": [{"name": lb} for lb in self.requests[number]]}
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
        # Counted, not priced (0.132.0): #1's two runs took 2 and 1 minutes, and asked no model.
        self.assertEqual(report["merged_each"], {"changes": 1, "left_out": 0, "minutes": 3.0, "calls": 0.0, "untied_minutes": 7})
        self.assertIn("Each merged change opened in these days took at least 3 machine minutes and 0 model calls, on average", text)
        self.assertIn("(counted, not priced; over 1 change). 7 machine minutes were tied to no change: some of them may be these changes'.", text)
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

    def test_a_projects_own_name_for_its_caller_of_the_factory_is_named_for_what_it_calls(self):
        runs = [run(n, f, "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z") for n, f in enumerate(["factory-shadow.yml", "factory-shadow.yml", "factory-two.yml", "factory-own.yml", "factory-gone.yml", "tests.yml"], 1)]
        hub = Hub(runs)
        hub.files = {"factory-shadow.yml": "jobs:\n  gate:\n    # v1\n    uses: someone/factory/.github/workflows/review-gate.yml@abc123\n",
                     "factory-two.yml": "jobs:\n  a:\n    uses: someone/factory/.github/workflows/review-gate.yml@a\n  b:\n    uses: someone/factory/.github/workflows/builder.yml@a\n",
                     "factory-own.yml": "jobs:\n  a:\n    runs-on: ubuntu-latest\n    # uses: someone/factory/.github/workflows/review-gate.yml@a\n"}
        by = {r["workflow"]: r["what"] for r in cost.gather(hub, None, 7, self.PRICES, False, NOW)["workflows"]}
        self.assertEqual(by, {"factory-shadow.yml": "the review gate", "factory-two.yml": None, "factory-own.yml": None, "factory-gone.yml": None, "tests.yml": None})
        self.assertEqual(sorted(a for a in hub.asked if a.startswith(".github/workflows/")),
                         [".github/workflows/factory-gone.yml", ".github/workflows/factory-own.yml", ".github/workflows/factory-shadow.yml", ".github/workflows/factory-two.yml"])

    def test_small_points(self):
        # A workflow with an ordinary name is the factory's only when its own text says so: asked once, however many runs.
        runs = [run(n, "review.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z") for n in (1, 2)] + [run(3, "gate.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z"),
                run(4, "factory-builder.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z")]
        hub = Hub(runs)
        hub.files = {"review.yml": "jobs:\n  lint:\n    runs-on: ubuntu-latest\n", "gate.yml": "      - run: python3 -m factory.review_gate\n"}
        by = {r["workflow"]: r["what"] for r in cost.gather(hub, None, 7, self.PRICES, False, NOW)["workflows"]}
        self.assertEqual(by, {"review.yml": None, "gate.yml": "the review gate", "factory-builder.yml": "the builder"})
        self.assertEqual(len([a for a in hub.asked if a.startswith(".github/workflows/")]), 2)
        hub.files = {}                                                   # a file that is not there is the project's own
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

    def test_a_workflow_with_an_ordinary_name_is_the_factorys_only_when_its_own_text_not_a_comment_says_so(self):
        ours = ("      - run: python3 -m factory.review_gate --pr 1\n",
                "jobs:\n  gate:\n    uses: someone/factory/.github/workflows/review-gate.yml@abc\n",
                "jobs:\n  gate:\n    uses: 'someone/factory/.github/workflows/review-gate.yml@abc'   # pinned\n",
                "jobs:\n  gate:\n    uses: ./.github/workflows/review-gate.yml\n    with:\n      factory_ref: main\n",                       # the factory's own repository
                "jobs:\n  gate:\n    uses: someone/our-copy/.github/workflows/review-gate.yml@abc\n    with:\n      factory_ref: abc\n")       # a copy kept under another name
        theirs = ("jobs:\n  lint:\n    runs-on: ubuntu-latest\n",
                  "# We used to call openfactoryfloor/factory/.github/workflows/review-gate.yml@abc here.\njobs:\n  lint:\n    runs-on: ubuntu-latest\n",
                  "#   uses: someone/factory/.github/workflows/review-gate.yml@abc\n#   run: python3 -m factory.review_gate\njobs: {}\n",
                  "jobs:\n  lint:\n    runs-on: ubuntu-latest   # not python3 -m factory.review_gate\n",
                  "jobs:\n  lint:\n    name: see someone/factory/.github/workflows/review-gate.yml@abc\n",                                     # named, not called
                  "jobs:\n  gate:\n    uses: someone/shared/.github/workflows/review-gate.yml@abc\n",                                          # somebody's own workflow of the name
                  "jobs:\n  gate:\n    uses: someone/shared/.github/workflows/review-gate.yml@abc\n    # with:\n    #   factory_ref: abc\n",
                  "# factory_ref: abc\njobs:\n  lint:\n    steps:\n      - uses: actions/checkout@v4\n      - run: echo factory_ref: x\n")
        for text, wanted in [*((t, True) for t in ours), *((t, False) for t in theirs)]:
            hub = Hub([])
            hub.files = {"gate.yml": text}
            self.assertIs(cost.is_ours(hub, "gate.yml"), wanted, text)

    def test_a_name_github_would_not_let_be_checked_is_said_and_one_not_there_is_the_projects_own(self):
        runs = [run(1, "review.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z"), run(2, "gate.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z"),
                run(3, "builder.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z")]
        hub = Hub(runs, jobs={1: [{"id": 11}]}, annotations={11: [note(usd=0.5)]})
        hub.files, hub.refused = {"builder.yml": "      - run: python3 -m factory.builder build\n"}, {"review.yml": 403}      # gate.yml is not there: 404
        report = cost.gather(hub, None, 7, self.PRICES, False, NOW)
        self.assertEqual({r["workflow"]: r["what"] for r in report["workflows"]}, {"review.yml": None, "gate.yml": None, "builder.yml": "the builder"})
        self.assertEqual((report["names_not_checked"], report["model_calls"]), (["review.yml"], 0))      # not known to be the factory's: its notes are not read
        text = cost.render(report)
        self.assertIn("NOT CHECKED: GitHub would not let review.yml be read", text)
        self.assertNotIn("gate.yml be read", text)
        for code in (401, 403, 429, 500, 503):
            hub.refused = {"gate.yml": code}
            self.assertIsNone(cost.is_ours(hub, "gate.yml"), code)
        hub.refused = {"gate.yml": 404}
        self.assertIs(cost.is_ours(hub, "gate.yml"), False)
        hub.raw_file = lambda path, ref: (_ for _ in ()).throw(OSError("no network"))
        self.assertIsNone(cost.is_ours(hub, "gate.yml"))
        self.assertNotIn("NOT CHECKED", cost.render(cost.gather(Hub(runs), None, 7, self.PRICES, False, NOW)))

    def test_a_run_a_comment_started_is_the_one_open_change_of_that_title_and_otherwise_no_changes(self):
        def said(n, title, start="2026-11-30T10:00:00Z", event="issue_comment"):
            return {**run(n, "factory-gate.yml", start, "2026-11-30T10:01:00Z" if start < "2026-11-30T10:01:00Z" else start), "event": event, "head_branch": "main", "display_title": title}

        def change(n, title, opened="2026-11-30T09:00:00Z", closed=None):
            return {"number": n, "title": title, "head": {"ref": f"b{n}"}, "created_at": opened, "closed_at": closed, "updated_at": closed or opened, "state": "closed" if closed else "open"}
        pulls = [change(1, "Fix the parser"), change(2, "Tidy"), change(3, "Tidy"), change(4, "Done long ago", closed="2026-11-30T09:30:00Z"),
                 change(5, "Not yet", opened="2026-11-30T11:00:00Z"), change(6, "Closed by it", closed="2026-11-30T09:58:00Z"), change(7, "")]
        runs = [said(1, "Fix the parser"),                                   # the one change of that title, open then
                said(2, "Tidy"),                                             # two changes of the title: neither
                said(3, "Done long ago"),                                    # closed well before
                said(4, "Not yet"),                                          # not opened yet
                said(5, "Closed by it"),                                     # just after its closing: the closing's own
                said(6, "fix the parser"), said(7, "Fix the parser "),       # not the exact title
                said(8, ""), said(9, None), said(10, "A request nobody built"),
                said(11, "Fix the parser", event="schedule"),                # only a comment's run is tied by its title
                said(12, "Fix the parser", event="workflow_dispatch")]
        report = cost.gather(Hub(runs, pulls=pulls), None, 7, self.PRICES, False, NOW)
        self.assertEqual(sorted((c["change"], c["runs"]) for c in report["changes"]), [(1, 1), (6, 1)])
        self.assertEqual(report["on_no_change"]["runs"], 10)
        self.assertIn("by the change's title", cost.render(report))

    def test_cost_is_said_for_each_release_line_and_each_hopper_only_when_the_factory_file_has_them(self):
        from factory import config

        def on(n, branch, minutes=1, file="tests.yml", event="pull_request"):
            return {**run(n, file, "2026-11-30T10:00:00Z", f"2026-11-30T10:{minutes:02d}:00Z"), "event": event, "head_branch": branch, "head_repository": {"full_name": "example/shop"}}

        def change(n, branch, source="example/shop"):
            return {"number": n, "head": {"ref": branch, "repo": {"full_name": source}}, "created_at": "2026-11-30T09:00:00Z", "closed_at": None, "updated_at": "2026-11-30T09:00:00Z", "state": "open"}
        pulls = [change(1, "api-fix"), change(2, "site"), change(3, "both"), change(4, "docs"), change(5, "factory/item-8"), change(6, "factory/item-9"),
                 change(7, "factory/item-10"), change(8, "factory/item-8", source="someone/shop"), change(9, "quiet")]
        runs = [on(1, "api-fix", 2), on(2, "site"), on(3, "both"), on(4, "docs"), on(5, "factory/item-8", 3), on(6, "factory/item-9"), on(7, "factory/item-10"), on(8, "main", event="push"),
                {**on(9, "factory/item-8"), "head_repository": {"full_name": "someone/shop"}}]
        text = """spec: factory/0.1
lines:
  - id: api
    feeds: [api/**]
  - id: site
    feeds: [site/**]
  - id: unused
    feeds: [never/**]
hoppers:
  - {id: bugs, label: bug}
  - {id: ideas, label: Idea}
bin: {}
"""
        cfg = config.parse(text)
        hub = Hub(runs, pulls=pulls)
        hub.changed = {1: ["api/x.py"], 2: ["site/index.html"], 3: ["api/y.py", "site/y.html"], 4: ["README.md"], 5: [{"filename": "lib/z.py", "previous_filename": "api/z.py"}],
                       6: ["site/a.html"], 7: [], 8: ["api/q.py"]}
        hub.requests = {8: ["Bug", "idea"], 9: ["idea"]}                # request 10 is gone
        report = cost.gather(hub, cfg, 7, self.PRICES, False, NOW)
        lines = report["by_line"]
        self.assertEqual([(t["line"], t["changes"], t["runs"], t["machine_usd"]) for t in lines["lines"]], [("api", 4, 4, 0.042), ("site", 3, 3, 0.018), ("unused", 0, 0, 0.0)])
        self.assertEqual((lines["on_no_line"]["changes"], lines["not_asked"]["changes"], lines["asked"], lines["more_files"]), (2, 0, 8, 0))      # #9 had no run: not asked about
        built = report["by_hopper"]
        self.assertEqual([(t["hopper"], t["changes"], t["machine_usd"]) for t in built["hoppers"]], [("bugs", 1, 0.018), ("ideas", 1, 0.006)])      # two hoppers' labels: the first
        self.assertEqual((built["no_hopper"]["changes"], built["asked"]), (1, 3))                           # a branch of that name in a fork is not a built change
        asked = [a for a in hub.asked if a.startswith("pulls/") or a.startswith("issues/")]
        self.assertEqual((len([a for a in asked if a.startswith("pulls/")]), sorted(a for a in asked if a.startswith("issues/"))), (8, ["issues/10", "issues/8", "issues/9"]))
        said = cost.render(report)
        for words in ("By release line", "api                         4 changes", "on no line                  2 changes", "counted under each", "What the builder built", "bugs                        1 change ", "no hopper now"):
            self.assertIn(words, said)
        self.assertEqual(json.loads(json.dumps(report))["by_line"], lines)                                  # --json carries the same
        # A factory file with neither says neither, and asks nothing more; so does one whose lines cannot be used.
        for other in (None, config.parse("spec: factory/0.1\n"), {"raw": {"lines": [{"id": "api"}], "hoppers": "x"}}):
            plain_hub = Hub(runs, pulls=pulls)
            plain = cost.gather(plain_hub, other, 7, self.PRICES, False, NOW)
            self.assertEqual((plain["by_line"], plain["by_hopper"]), (None, None))
            self.assertFalse([a for a in plain_hub.asked if a.startswith("pulls/") or a.startswith("issues/")])
            self.assertNotIn("By release line", cost.render(plain))
            self.assertNotIn("What the builder built", cost.render(plain))
        # Lines and no hoppers, and the other way about: only the table the file has.
        only_lines = cost.gather(hub, config.parse(text.split("hoppers:")[0]), 7, self.PRICES, False, NOW)
        self.assertEqual((only_lines["by_hopper"], len(only_lines["by_line"]["lines"])), (None, 3))
        # More changes than are asked about are said, not left out; and a hundred files is said to be perhaps not all.
        real, cost.LINES_ASKED = cost.LINES_ASKED, 2
        try:
            hub.changed = {**hub.changed, 5: [f"lib/{n}.py" for n in range(100)]}
            few = cost.gather(hub, cfg, 7, self.PRICES, False, NOW)["by_line"]
        finally:
            cost.LINES_ASKED = real
        self.assertEqual((few["asked"], few["not_asked"]["changes"], few["more_files"], [t["changes"] for t in few["lines"]]), (2, 6, 1, [1, 0, 0]))      # the dearest two: #5 and #1
        self.assertIn("not asked about", cost.render({**report, "by_line": few}))
        self.assertIn("only the first hundred", cost.render({**report, "by_line": few}))

    def test_the_tables_by_line_and_by_hopper_can_be_left_out_and_a_request_built_for_twice_is_asked_about_once(self):
        from factory import config

        def on(n, branch):
            return {**run(n, "tests.yml", "2026-11-30T10:00:00Z", "2026-11-30T10:01:00Z"), "event": "pull_request", "head_branch": branch, "head_repository": {"full_name": "example/shop"}}

        def change(n, branch, closed=None):
            return {"number": n, "head": {"ref": branch, "repo": {"full_name": "example/shop"}}, "created_at": "2026-11-30T09:00:00Z", "closed_at": closed, "updated_at": "2026-11-30T09:00:00Z",
                    "state": "closed" if closed else "open"}
        cfg = config.parse("spec: factory/0.1\nlines:\n  - id: api\n    feeds: [api/**]\nhoppers:\n  - {id: bugs, label: bug}\nbin: {}\n")
        # Request 8 was built for twice (the first try was closed, the second is open), on branches of their own times.
        first, second = change(5, "factory/item-8", closed="2026-11-30T10:30:00Z"), {**change(6, "factory/item-8"), "created_at": "2026-11-30T11:00:00Z"}
        runs = [on(1, "factory/item-8"), {**on(2, "factory/item-8"), "run_started_at": "2026-11-30T11:10:00Z", "created_at": "2026-11-30T11:10:00Z", "updated_at": "2026-11-30T11:11:00Z"}, on(3, "other")]
        hub = Hub(runs, pulls=[first, second, change(7, "other")])
        hub.requests = {8: ["bug"]}
        built = cost.gather(hub, cfg, 7, self.PRICES, False, NOW)["by_hopper"]
        self.assertEqual(([(t["hopper"], t["changes"]) for t in built["hoppers"]], built["asked"]), ([("bugs", 2)], 2))      # both changes are counted,
        self.assertEqual([a for a in hub.asked if a.startswith("issues/")], ["issues/8"])                      # and the request asked about once
        # Left out: neither table, and not one of the questions they cost. The rest of the report is the same.
        quiet = Hub(runs, pulls=[first, second, change(7, "other")])
        without, with_them = cost.gather(quiet, cfg, 7, self.PRICES, False, NOW, lines_and_hoppers=False), cost.gather(hub, cfg, 7, self.PRICES, False, NOW)
        self.assertEqual((without["by_line"], without["by_hopper"]), (None, None))
        self.assertFalse([a for a in quiet.asked if a.startswith("pulls/") or a.startswith("issues/")])
        self.assertEqual({k: v for k, v in without.items() if k not in ("by_line", "by_hopper")}, {k: v for k, v in with_them.items() if k not in ("by_line", "by_hopper")})
        self.assertNotIn("By release line", cost.render(without))
        # The command's flag is that switch.
        import os
        from unittest import mock
        seen = {}
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t"}, clear=True), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(cost.review_gate, "GitHub", lambda repo, token: Hub(runs)), \
                mock.patch.object(cost, "gather", lambda gh, cfg, days, prices, exact, **more: seen.update(more) or without):
            self.assertEqual((cost.main(["--no-lines-or-hoppers"]), seen), (0, {"lines_and_hoppers": False}))
            self.assertEqual((cost.main([]), seen), (0, {"lines_and_hoppers": True}))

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
                raise httperror.HTTPError("u", 404, "gone", {}, None)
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
