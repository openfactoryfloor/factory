"""A project just begun: the example factory file and nothing else, with no change, no run and no release, read on a
floor that keeps the copy and has the feed on. And what the log says when a reading fails. GitHub is made up."""
import hashlib
import json
import pathlib
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_busy as mb  # noqa: E402
import test_feed as tf  # noqa: E402
from factory import app, config, kept, shared, status  # noqa: E402

EXAMPLE = (pathlib.Path(__file__).resolve().parent.parent / "examples" / "factory.yml").read_text()
BARE = EXAMPLE.replace('"on": intake', "on: intake")     # as the example was until 0.160.12, and as a copy of it still is


class New(tf.Busy):
    def __init__(self, requests=0, rules=EXAMPLE):
        self.rules = rules
        super().__init__(open_changes=0, commits_each=0, merged=0)
        self.issues = {n: {**self.issues[10], "number": n, "labels": []} for n in range(1, requests + 1)}
        self.runs, self.ci = [], []

    def answer(self, path):
        return self.rules.encode() if path.partition("?")[0] == "contents/factory.yml" else super().answer(path)


class JustBegun(unittest.TestCase):
    def test_it_is_read_with_no_issue_and_with_one(self):
        self.assertIn(True, config.read_yaml(BARE)["extensions"][0])
        for requests, rules in ((0, EXAMPLE), (1, EXAMPLE), (0, BARE), (1, BARE)):
            with self.subTest(requests=requests, bare=rules is BARE):
                floor = tf.Floor(New(requests, rules))
                for _ in range(2):                       # the first reading, and one over what the first kept
                    report = floor.reading()[0]
                    self.assertEqual((report["repository"], report["open"]), (mb.SHOP, []))


class TheExample(unittest.TestCase):
    def test_every_key_in_it_is_words(self):
        """So that a copy of it can be read by any version: one before 0.160.10 could not read a bare `on`."""
        def keys(found):
            for one in found.values() if isinstance(found, dict) else found if isinstance(found, list) else ():
                yield from keys(one)
            yield from found if isinstance(found, dict) else ()
        self.assertEqual([k for k in keys(config.read_yaml(EXAMPLE)) if not isinstance(k, str)], [])


class TheRulesFingerprint(unittest.TestCase):
    def test_a_key_that_is_not_words_has_one_and_what_is_under_it_counts(self):
        of = lambda text: status.rules_of(config.read_yaml(text))      # noqa: E731
        self.assertEqual(of("{a: 1, on: intake, 7: [{on: x, b: y}]}"), of("{7: [{b: y, on: x}], on: intake, a: 1}"))
        self.assertNotEqual(of("{a: 1, on: intake}"), of("{a: 1, on: release}"))
        self.assertNotEqual(of("{a: [{on: x, b: y}]}"), of("{a: [{on: z, b: y}]}"))
        of("{a: 1, 2026-01-01: b, 1.5: c, null: d}")     # (whatever else YAML takes for a key)

    def test_a_file_with_words_for_keys_keeps_the_one_it_had(self):
        raw = config.read_yaml(mb.RULES)                 # so nothing that was remembered under it is read again
        self.assertEqual(status.rules_of(raw), hashlib.sha256(json.dumps(raw, sort_keys=True, default=str).encode()).hexdigest())


class WhereItFailed(unittest.TestCase):
    """The log's line for a failed reading names the place in the factory's own code, and nothing of the project's."""

    def said(self, wrong):
        floor = tf.Floor(New())
        floor.projects.kept.clear()
        with floor.timed(), mock.patch.object(status, "rules_of", side_effect=wrong):
            self.assertIsNone(floor.projects.run("reading"))
        return floor.said

    def test_a_failure_nobody_foresaw_says_its_class_and_the_file_and_line(self):
        said = self.said(TypeError("WORDS of a repository's"))
        self.assertEqual(len(said), 1)
        self.assertRegex(said[0], rf"\AThe reading of {mb.SHOP} failed: TypeError, at status\.py:\d+\.\Z")
        line = int(re.search(r":(\d+)\.\Z", said[0]).group(1))
        self.assertIn("rules_of(raw)", pathlib.Path(status.__file__).read_text().splitlines()[line - 1])

    def test_so_does_one_that_reached_the_job_as_it_was(self):
        floor = tf.Floor(New())                          # (not made into a CannotAnswer on its way)
        with mock.patch.object(floor.projects, "_read", side_effect=RuntimeError("WORDS")):
            self.assertIsNone(floor.projects.run("reading"))
        self.assertEqual(len(floor.said), 1)
        self.assertRegex(floor.said[0], rf"\AThe reading of {mb.SHOP} failed: RuntimeError, at shared\.py:\d+\.\Z")

    def test_a_failure_that_has_words_of_ours_says_those_and_no_place(self):
        self.assertEqual(self.said(kept.LowAllowance("WORDS")), [f"The reading of {mb.SHOP} failed: too little is left of the hourly allowance."])
        self.assertEqual(self.said(config.ConfigError("WORDS")), [f"The reading of {mb.SHOP} failed: the factory file cannot be used."])

    def test_a_place_outside_the_factory_is_not_named(self):
        try:
            raise ValueError("WORDS")
        except ValueError as e:
            self.assertEqual(shared.placed(e), "ValueError")
            self.assertEqual(shared.placed(app.CannotAnswer("WORDS")), "CannotAnswer")


if __name__ == "__main__":
    unittest.main()
