"""The starter files a new project copies: they must at least be readable, and the guide's example must be accepted."""
import pathlib
import unittest

import yaml

from factory import config, release_gate

ROOT = pathlib.Path(__file__).resolve().parents[1]


class Starters(unittest.TestCase):
    def test_every_starter_workflow_is_yaml_with_jobs(self):
        found = sorted((ROOT / "starter").glob("*.yml"))
        self.assertGreaterEqual(len(found), 6)
        for path in found:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            self.assertIsInstance(data, dict, path.name)
            if path.name != "factory.yml":
                self.assertTrue(data.get("jobs"), path.name)

    def test_the_release_starter_releases_only_on_go_and_fails_until_it_is_filled_in(self):
        jobs = yaml.safe_load((ROOT / "starter/factory-release.yml").read_text(encoding="utf-8"))["jobs"]
        self.assertEqual(jobs["production"]["if"], "needs.gate.outputs.go == 'true'")
        self.assertEqual(jobs["production"]["needs"], "gate")
        for name in ("staging", "production"):
            self.assertIn("exit 1", jobs[name]["steps"][0]["run"], name)

    def test_the_starter_scripts_do_not_answer_well_until_written(self):
        check = (ROOT / "starter/scripts/live_check.sh").read_text(encoding="utf-8")
        undo = (ROOT / "starter/scripts/undo_release.sh").read_text(encoding="utf-8")
        self.assertIn("\nexit 3\n", check)               # could not tell: never "well", never "not well"
        self.assertIn("\nexit 1\n", undo)

    def test_the_release_guides_example_line_is_accepted(self):
        doc = (ROOT / "docs/SETUP_RELEASE.md").read_text(encoding="utf-8")
        snippet = doc[doc.index("```yaml\nlines:") + 8:]
        snippet = snippet[:snippet.index("```")]
        cfg = config.parse((ROOT / "starter/factory.yml").read_text(encoding="utf-8") + "\n" + snippet)
        line, = release_gate.lines(cfg)
        self.assertEqual((line["workflow"], line["watch"], line["gate"]["unattended"]), ("release.yml", "release-watch.yml", False))


if __name__ == "__main__":
    unittest.main()
