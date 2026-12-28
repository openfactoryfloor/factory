"""Starting the builder after a send-back (docs/BUILDER.md, "When a built change is sent back"), read from the
reviewer's workflows as data: the record job decides and hands on a number or nothing; a separate start job holds
actions: write alone, runs only with a number, checks it again, checks nothing out, and makes the one call."""
import pathlib
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
FLOWS = [ROOT / ".github/workflows/reviewer.yml", ROOT / ".github/workflows/reviewer-with-identity.yml"]
STARTERS = [ROOT / "starter/factory-reviewer.yml", ROOT / "starter/factory-reviewer-with-identity.yml"]


class TheStartJob(unittest.TestCase):
    def test_it_holds_actions_write_alone_and_runs_only_with_a_number(self):
        for path in FLOWS:
            with self.subTest(path.name):
                jobs = yaml.safe_load(path.read_text())["jobs"]
                start = jobs["start"]
                self.assertEqual(start["permissions"], {"actions": "write"})
                self.assertEqual(start["needs"], "record")
                self.assertIn("needs.record.outputs.again != ''", start["if"])
                self.assertIn("inputs.builder_workflow != ''", start["if"])
                self.assertFalse([s for s in start["steps"] if "uses" in s])                 # nothing checked out, no action run
                (step,) = start["steps"]
                self.assertEqual(step["env"]["ITEM"], "${{ needs.record.outputs.again }}")
                self.assertNotIn("${{", step["run"])                                          # every value through the environment
                self.assertIn("grep -Eqx '[0-9]{1,9}'", step["run"])
                self.assertEqual(step["run"].count("curl "), 1)
                self.assertFalse([k for k in step["env"] if "secret" in str(step["env"][k]).lower()])
                for name, job in jobs.items():
                    if name != "start":
                        self.assertNotIn("actions", job.get("permissions", {}), name)        # no other job asks for it

    def test_the_record_job_decides_from_github_and_keeps_its_permissions(self):
        for path in FLOWS:
            with self.subTest(path.name):
                record = yaml.safe_load(path.read_text())["jobs"]["record"]
                self.assertEqual(record["permissions"], {"contents": "read", "pull-requests": "write", "statuses": "write"})
                self.assertEqual(record["outputs"], {"again": "${{ steps.again.outputs.item }}"})
                again = next(s for s in record["steps"] if s.get("id") == "again")
                self.assertTrue(again["continue-on-error"])
                self.assertIn("python3 -m factory.builder start-again", again["run"])
                self.assertNotIn("RESULT", again.get("env", {}))                            # never the model's output

    def test_the_starters_grant_it_and_name_the_builder(self):
        for path in STARTERS:
            with self.subTest(path.name):
                job = yaml.safe_load(path.read_text())["jobs"]["review"]
                self.assertEqual(job["permissions"]["actions"], "write")
                self.assertEqual(job["with"]["builder_workflow"], "factory-builder.yml")

    def test_no_new_trigger(self):
        for path in FLOWS:
            self.assertEqual(list(yaml.safe_load(path.read_text())[True]), ["workflow_call"])


if __name__ == "__main__":
    unittest.main()
