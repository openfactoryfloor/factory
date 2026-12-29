"""Starting the builder when a place comes free (v0.128.0; docs/BUILDER.md, "When a place comes free"), read from the
workflows as data, and the start job's script run against a stand-in `curl`. The merge job only decides which item,
with its permissions as they were; the start job, in the caller's own file, holds actions: write alone, uses no secret,
reads the builder's runs once and starts at most one."""
import datetime
import json
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

from factory import builder, config
import test_builder as tb

ROOT = pathlib.Path(__file__).resolve().parent.parent
FLOWS = [ROOT / ".github/workflows/merger.yml", ROOT / ".github/workflows/merger-with-pass.yml"]
STARTERS = [ROOT / "starter/factory-merger.yml", ROOT / "starter/factory-merger-with-pass.yml"]
# Exactly what the shared merger workflows' job asked for before this (v0.127.3). Nothing may be added: a caller that
# grants only these (a project's older merger file) must still start.
BEFORE = {"contents": "read", "pull-requests": "write", "issues": "write", "checks": "read", "statuses": "read"}


class TheSharedWorkflows(unittest.TestCase):
    def test_they_ask_for_no_new_permission_and_hand_the_decision_out(self):
        for path in FLOWS:
            with self.subTest(path.name):
                flow = yaml.safe_load(path.read_text())
                want = {**BEFORE, **({"id-token": "write"} if "pass" in path.name else {})}
                self.assertEqual(flow["jobs"]["merge"]["permissions"], want)
                self.assertEqual(list(flow["jobs"]), ["merge"])
                self.assertEqual(flow[True]["workflow_call"]["outputs"]["next"]["value"], "${{ jobs.merge.outputs.next }}")
                merge = flow["jobs"]["merge"]
                self.assertEqual(merge["outputs"], {"next": "${{ steps.next.outputs.item }}"})
                step = next(s for s in merge["steps"] if s.get("id") == "next")
                self.assertTrue(step["continue-on-error"])
                self.assertEqual(set(step["env"]), {"GITHUB_TOKEN", "BRANCH"})              # the workflow's own token, and no secret
                self.assertIn("python3 -m factory.builder next-to-start", step["run"])
                self.assertIn("unset ACTIONS_ID_TOKEN_REQUEST_URL ACTIONS_ID_TOKEN_REQUEST_TOKEN", step["run"])

    def test_the_merger_is_started_by_nothing_new(self):
        for path in STARTERS:
            with self.subTest(path.name):
                on = yaml.safe_load(path.read_text())[True]
                self.assertEqual(on["workflow_run"]["workflows"], ["factory-pull-request", "factory-gate", "factory-reviewer"])   # no test workflows, no builder


class TheStartersStartJob(unittest.TestCase):
    def jobs(self, path):
        return yaml.safe_load(path.read_text())["jobs"]

    def test_it_holds_actions_write_alone_and_the_merge_job_is_not_given_it(self):
        for path in STARTERS:
            with self.subTest(path.name):
                jobs = self.jobs(path)
                self.assertNotIn("actions", jobs["merge"]["permissions"])
                start = jobs["start"]
                self.assertEqual(start["permissions"], {"actions": "write"})
                self.assertEqual(start["needs"], "merge")
                self.assertIn("needs.merge.outputs.next != ''", start["if"])
                self.assertFalse([s for s in start["steps"] if "uses" in s])
                (step,) = start["steps"]
                self.assertEqual(step["env"]["ITEM"], "${{ needs.merge.outputs.next }}")
                self.assertNotIn("${{", step["run"])
                self.assertEqual(step["run"].count("curl "), 2)                           # the runs, read once; the start, once
                self.assertFalse([v for v in step["env"].values() if "secrets." in str(v)])

    def test_both_starters_carry_the_same_start_job(self):
        self.assertEqual(self.jobs(STARTERS[0])["start"], self.jobs(STARTERS[1])["start"])

    @unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "needs bash and jq")
    def test_its_script_starts_one_item_only_within_its_bounds(self):
        script = self.jobs(STARTERS[0])["start"]["steps"][0]["run"]
        now = datetime.datetime.now(datetime.timezone.utc)
        ago = lambda minutes: (now - datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")      # noqa: E731
        run_of = lambda title, minutes, status="completed", event="workflow_dispatch": {"display_title": title, "created_at": ago(minutes),      # noqa: E731
                                                                                         "status": status, "event": event}
        with tempfile.TemporaryDirectory() as d:
            bin_ = pathlib.Path(d) / "bin"
            bin_.mkdir()
            calls, runs = pathlib.Path(d) / "calls", pathlib.Path(d) / "served.json"
            (bin_ / "curl").write_text(f'''#!/bin/bash
echo "$@" >> "{calls}"
out=""; prev=""
for a in "$@"; do [ "$prev" = "-o" ] && out="$a"; prev="$a"; done
case "$*" in
  *"/dispatches"*) printf 204 ;;
  *"/runs?"*) cat "{runs}" > "$out"; printf "${{RUNS_CODE:-200}}" ;;
esac
''')
            (bin_ / "curl").chmod(0o755)

            def go(item, listed=(), total=None, code="200", hourly="6"):
                runs.write_text(json.dumps({"total_count": len(listed) if total is None else total, "workflow_runs": list(listed)}))
                if calls.exists():
                    calls.unlink()
                env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "RUNNER_TEMP": d, "GH_TOKEN": "t", "ITEM": item, "WORKFLOW": "factory-builder.yml",
                       "HOURLY": hourly, "REPO": "example/shop", "REF": "main", "RUNS_CODE": code}
                said = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
                self.assertEqual(said.returncode, 0, said.stderr)
                return said.stdout, ("/dispatches" in calls.read_text()) if calls.exists() else False

            said, started = go("12", [run_of("build item 12", 120), run_of("build the next item", 30, event="schedule")])
            self.assertTrue(started, said)
            self.assertIn("Started factory-builder.yml for item #12.", said)
            self.assertIn("/repos/example/shop/actions/workflows/factory-builder.yml/runs?created=%3E%3D", calls.read_text())
            self.assertEqual((pathlib.Path(d) / "start.json").read_text().replace(" ", "").replace("\n", ""), '{"ref":"main","inputs":{"item":"12"}}')
            cases = {
                "a builder run going": ([run_of("build item 9", 5, status="in_progress")], None, "200", "A builder run is going already"),
                "one queued": ([run_of("build the next item", 1, status="queued")], None, "200", "A builder run is going already"),
                "the hour's starts used": ([run_of(f"build item {n}", 10 + n) for n in range(6)], None, "200", "started 6 times in the last hour"),
                "this item twice today": ([run_of("build item 12", 300), run_of("build item 12", 600)], None, "200", "was started twice in the last day"),
                "more runs than one reading holds": ([], 101, "200", "More builder runs in the last day than one reading holds"),
                "the runs not to be read": ([], None, "403", "could not be read (status 403)"),
                "a builder file older than v0.126.0": ([run_of("factory-builder", 300)], None, "200", "older than v0.126.0"),
                "a run with no title": ([{**run_of("x", 300), "display_title": None}], None, "200", "older than v0.126.0"),
            }
            for name, (listed, total, code, words) in cases.items():
                with self.subTest(name):
                    said, started = go("12", listed, total, code)
                    self.assertFalse(started, said)
                    self.assertIn(words, said)
                    self.assertIn("nothing", said.lower())
            said, started = go("12", [run_of(f"build item {n}", 70 + n) for n in range(6)])        # older than the hour: they do not count
            self.assertTrue(started, said)
            said, started = go("12", [run_of("factory-builder", 300, event="schedule")])            # a scheduled run's name does not matter
            self.assertTrue(started, said)
            for shape in ('{"workflow_runs": "x", "total_count": 1}', '[]', 'not json'):             # quietly, with nothing started
                with self.subTest(shape=shape):
                    runs.write_text(shape)
                    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "RUNNER_TEMP": d, "GH_TOKEN": "t", "ITEM": "12", "WORKFLOW": "factory-builder.yml",
                           "HOURLY": "6", "REPO": "example/shop", "REF": "main", "RUNS_CODE": "200"}
                    if calls.exists():
                        calls.unlink()
                    said = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
                    self.assertEqual(said.returncode, 0, said.stderr)
                    self.assertIn("was not of the shape it should be: nothing started", said.stdout)
                    self.assertNotIn("/dispatches", calls.read_text())
            for item in ("", "12; rm -rf /", "1" * 10, "-1", "12\n13"):
                with self.subTest(item=item):
                    said, started = go(item)
                    self.assertIn("nothing started", said)
                    self.assertFalse(calls.exists())                                         # nothing asked at all


class WhichItem(unittest.TestCase):
    """The merge job's decision (builder.next_to_start): the builder's own pick, with its limits; and nothing at all
    read beyond the factory file where it names no builder."""

    def test_the_fair_next_request_when_a_place_is_free_else_nothing(self):
        self.assertEqual(builder.next_to_start(tb.Site(issues=[tb.BUG]), tb.CFG, tb.NOW), 3)
        busy = tb.Again(tb.built_pr(), failed=[])                                            # its built change holds the one place
        self.assertIsNone(builder.next_to_start(busy, tb.CFG, tb.NOW))

    def test_a_factory_file_with_no_builder_reads_nothing(self):
        class Nothing:
            repo = "example/shop"

            def __getattr__(self, name):
                raise AssertionError(f"read {name}")
        for text in (tb.RULED.replace("builder:\n  go: factory-go\n", "").replace("    pick_up: agent\n", ""),
                     tb.RULED.split("hoppers:")[0]):
            with self.subTest(text=text[-80:]):
                self.assertIsNone(builder.next_to_start(Nothing(), config.parse(text), tb.NOW))


if __name__ == "__main__":
    unittest.main()
