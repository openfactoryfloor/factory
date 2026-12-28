"""The factory's paragraph for a project's coding agents (factory/agent_notes.py; starter/AGENTS.md; docs/SETUP.md,
step 7; docs/T3_CODE.md). One source, two fixed markers, and a block that is put in once and replaced in place, never
written twice. Nothing reaches the network."""
import importlib.util
import pathlib
import re
import tempfile
import unittest

from factory import agent_notes

ROOT = pathlib.Path(__file__).resolve().parent.parent


class TheBlock(unittest.TestCase):
    def test_the_markers_never_change(self):
        self.assertEqual(agent_notes.BEGIN, "<!-- open-factory-floor:agents:begin -->")
        self.assertEqual(agent_notes.END, "<!-- open-factory-floor:agents:end -->")
        self.assertEqual(agent_notes.SOURCE, ROOT / "starter" / "AGENTS.md")

    def test_the_one_source_holds_one_block_and_the_words(self):
        text = agent_notes.SOURCE.read_text(encoding="utf-8")
        self.assertEqual((text.count(agent_notes.BEGIN), text.count(agent_notes.END)), (1, 1))
        block = agent_notes.block()
        self.assertTrue(block.startswith(agent_notes.BEGIN) and block.endswith(agent_notes.END))
        for words in ("This project uses Open Factory Floor.", "wait for the factory's review", "fix what it says and push again",
                      "Do not merge the pull request yourself unless you are asked to.",
                      "Where the project is set to merge by itself, it merges once the review and the checks have passed."):
            self.assertIn(words, block)

    def test_it_promises_no_merge_where_none_is_set(self):
        block = agent_notes.block()
        sentences = [s.strip() for s in re.split(r"(?<=[.;])\s+", block) if "merges" in s]
        self.assertTrue(sentences and all(s.startswith("Where the project is set to merge by itself") for s in sentences), sentences)

    def test_every_copy_in_the_guides_is_the_one_block(self):
        for name in ("docs/SETUP.md", "docs/T3_CODE.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(name=name):
                self.assertEqual(text.count(agent_notes.BEGIN), 1)
                start = text.index(agent_notes.BEGIN)
                self.assertEqual(text[start:text.index(agent_notes.END) + len(agent_notes.END)], agent_notes.block())


class WrittenInto(unittest.TestCase):
    def test_into_a_new_file_and_after_what_is_there(self):
        block = agent_notes.block()
        self.assertEqual(agent_notes.written_into(""), block + "\n")
        self.assertEqual(agent_notes.written_into("# Notes\n\nRun the tests.\n"), "# Notes\n\nRun the tests.\n\n" + block + "\n")

    def test_never_twice_and_replaced_in_place(self):
        once = agent_notes.written_into("# Notes\n")
        self.assertEqual(agent_notes.written_into(once), once)
        old = "# Notes\n\n" + agent_notes.BEGIN + "\nan older paragraph\n" + agent_notes.END + "\n\n## After\n"
        new = agent_notes.written_into(old)
        self.assertEqual(new, "# Notes\n\n" + agent_notes.block() + "\n\n## After\n")
        self.assertEqual(new.count(agent_notes.BEGIN), 1)

    def test_a_block_a_person_has_broken_is_left_for_them(self):
        b, e = agent_notes.BEGIN, agent_notes.END
        for broken in (b + "\nhalf", "half\n" + e, b + e + b + e, e + "\n" + b):
            with self.subTest(broken=broken):
                with self.assertRaises(ValueError):
                    agent_notes.written_into(broken)

    def test_a_source_without_one_pair_is_refused(self):
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp) / "AGENTS.md"
            for text in ("no markers", agent_notes.BEGIN, agent_notes.END + agent_notes.BEGIN, (agent_notes.BEGIN + agent_notes.END) * 2):
                path.write_text(text)
                with self.subTest(text=text), self.assertRaises(ValueError):
                    agent_notes.block(path)


spec = importlib.util.spec_from_file_location("site_build_for_agents", ROOT / "site" / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class TheGuide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as out:
            cls.org = build.build(pathlib.Path(out))["org"]

    def test_it_builds_and_is_listed(self):
        page = self.org["guides/t3-code/index.html"].decode()
        self.assertIn("Using Open Factory Floor with T3 Code", page)
        self.assertIn('href="/guides/t3-code/"', self.org["guides/index.html"].decode())
        self.assertIn("t3-code", dict(build.GROUPS)["Start here"])
        self.assertIn("(docs/T3_CODE.md)", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_it_says_only_what_was_tried(self):
        text = (ROOT / "docs" / "T3_CODE.md").read_text(encoding="utf-8")
        self.assertIn("[T3 Code](https://github.com/pingdotgg/t3code)", text)
        self.assertIn("Open Factory Floor is not affiliated with T3 Code.", text)
        self.assertIn("tried in December 2026 with T3 Code's desktop app, with Claude as the agent", text)
        for never in ("phone", "mobile", "workflows feature", ".png", ".svg", "<img", "logo"):
            self.assertNotIn(never, text.lower())


if __name__ == "__main__":
    unittest.main()
