"""Starting the builder after a send-back (docs/BUILDER.md, "When a built change is sent back"), read from the
workflows as data. The shared reviewer workflows ask for no permission they did not ask for before (a called
workflow's job asking for more than its caller grants stops the whole call at set-up, so an unchanged caller must
still start): they only hand the record job's decision out as an output of the call. The small start job lives in
the caller's own file (the reviewer starters), holds actions: write alone, runs only with a number, checks it again,
checks nothing out, and makes the one call. Its script is run here too, against a stand-in `curl`."""
import os
import pathlib
import shutil
import subprocess
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FLOWS = [ROOT / ".github/workflows/reviewer.yml", ROOT / ".github/workflows/reviewer-with-identity.yml"]
STARTERS = [ROOT / "starter/factory-reviewer.yml", ROOT / "starter/factory-reviewer-with-identity.yml"]

# Exactly what each job of the shared reviewer workflows asked for before this (main at 4c9d46e). Nothing may be added:
# a caller that grants only these must still start.
BEFORE = {"find": {"contents": "read", "pull-requests": "read"},
          "review": {"contents": "read", "pull-requests": "read", "checks": "read", "statuses": "read"},
          "record": {"contents": "read", "pull-requests": "write", "statuses": "write"}}


class TheSharedWorkflows(unittest.TestCase):
    def test_they_ask_for_no_permission_they_did_not_before(self):
        for path in FLOWS:
            with self.subTest(path.name):
                flow = yaml.safe_load(path.read_text())
                self.assertEqual(flow["permissions"], {})
                want = {j: dict(p) for j, p in BEFORE.items()}
                if "identity" in path.name:
                    want["review"]["id-token"] = "write"
                self.assertEqual({j: v.get("permissions") for j, v in flow["jobs"].items()}, want)

    def test_they_hand_the_record_jobs_decision_out_and_take_no_new_input(self):
        for path in FLOWS:
            with self.subTest(path.name):
                flow = yaml.safe_load(path.read_text())
                call = flow[True]["workflow_call"]
                self.assertEqual(call["outputs"]["again"]["value"], "${{ jobs.record.outputs.again }}")
                self.assertNotIn("builder_workflow", call["inputs"])
                record = flow["jobs"]["record"]
                self.assertEqual(record["outputs"], {"again": "${{ steps.again.outputs.item }}"})
                again = next(s for s in record["steps"] if s.get("id") == "again")
                self.assertTrue(again["continue-on-error"])
                self.assertIn("python3 -m factory.builder start-again", again["run"])
                self.assertNotIn("RESULT", again.get("env", {}))                            # never the model's output
                self.assertEqual(list(flow[True]), ["workflow_call"])                        # no new trigger

    def test_this_repositorys_own_reviewer_caller_is_unchanged_and_grants_no_more(self):
        own = yaml.safe_load((ROOT / ".github/workflows/review.yml").read_text())
        granted = set().union(*(set(j.get("permissions", {})) for j in own["jobs"].values()))
        asked = set().union(*(set(p) for p in BEFORE.values()))
        self.assertLessEqual(asked, granted)
        self.assertNotIn("actions", granted)


class TheStartersStartJob(unittest.TestCase):
    def job(self, path):
        return yaml.safe_load(path.read_text())["jobs"]

    def test_it_holds_actions_write_alone_and_the_call_is_not_given_it(self):
        for path in STARTERS:
            with self.subTest(path.name):
                jobs = self.job(path)
                self.assertNotIn("actions", jobs["review"]["permissions"])
                self.assertNotIn("builder_workflow", jobs["review"]["with"])
                start = jobs["start"]
                self.assertEqual(start["permissions"], {"actions": "write"})
                self.assertEqual(start["needs"], "review")
                self.assertIn("needs.review.outputs.again != ''", start["if"])
                self.assertFalse([s for s in start["steps"] if "uses" in s])                 # nothing checked out, no action run
                (step,) = start["steps"]
                self.assertEqual(step["env"]["ITEM"], "${{ needs.review.outputs.again }}")
                self.assertEqual(step["env"]["WORKFLOW"], "factory-builder.yml")
                self.assertNotIn("${{", step["run"])                                          # every value through the environment
                self.assertEqual(step["run"].count("curl "), 1)
                self.assertFalse([v for v in step["env"].values() if "secrets." in str(v)])

    def test_both_starters_carry_the_same_start_job(self):
        self.assertEqual(self.job(STARTERS[0])["start"], self.job(STARTERS[1])["start"])     # (the script test below runs the first)

    @unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "needs bash and jq")
    def test_its_script_checks_the_number_and_the_name_and_makes_one_call(self):
        script = self.job(STARTERS[0])["start"]["steps"][0]["run"]
        with tempfile.TemporaryDirectory() as d:
            bin_ = pathlib.Path(d) / "bin"
            bin_.mkdir()
            calls = pathlib.Path(d) / "calls"
            (bin_ / "curl").write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\nprintf 204\n')
            (bin_ / "curl").chmod(0o755)

            def run(item, workflow="factory-builder.yml"):
                env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "RUNNER_TEMP": d, "GH_TOKEN": "t", "ITEM": item,
                       "WORKFLOW": workflow, "REPO": "example/shop", "REF": "main"}
                return subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True)
            said = run("12")
            self.assertEqual(said.returncode, 0, said.stderr)
            self.assertIn("Started factory-builder.yml for item #12.", said.stdout)
            self.assertIn("/repos/example/shop/actions/workflows/factory-builder.yml/dispatches", calls.read_text())
            self.assertEqual((pathlib.Path(d) / "start.json").read_text().replace(" ", "").replace("\n", ""), '{"ref":"main","inputs":{"item":"12"}}')
            calls.unlink()
            for item in ("", "12; rm -rf /", "1" * 10, "-1", "12\n13"):
                with self.subTest(item=item):
                    self.assertIn("nothing started", run(item).stdout)
            for workflow in ("../x.yml", "a/b.yml", "builder", "factory builder.yml", "x.yml\ny"):
                with self.subTest(workflow=workflow):
                    self.assertIn("not a workflow file's name: nothing started", run("12", workflow).stdout)
            self.assertFalse(calls.exists())                                                   # never called


if __name__ == "__main__":
    unittest.main()
