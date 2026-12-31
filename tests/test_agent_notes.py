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
                      "Do not merge the pull request yourself unless you are asked to."):
            self.assertIn(words, block)

    def test_it_is_true_of_every_change(self):
        """A change the rules need no review for gets no review comment (a project's rules may skip some: the starter shows how), so the
        agent is told when to stop waiting; and a change a person must merge (a risky one at `ordinary`, or any change
        before changes are held) is never promised a merge by itself."""
        block = agent_notes.block()
        self.assertIn("wait for the factory's review, which is posted on the pull request as a comment; a change the rules need no "
                      "review for passes its checks without one.", block)
        self.assertIn('# skip_when_only: ["**/*.md"]', (ROOT / "starter" / "factory.yml").read_text(encoding="utf-8"))      # (such changes are real)
        sentences = [s.strip() for s in re.split(r"(?<=[.;])\s+", block) if "merges" in s]
        self.assertEqual(sentences, ["Where the project is set to merge by itself, the factory merges it once the review and the checks have "
                                     "passed, unless it is a change a person must merge."])
        setup = (ROOT / "docs" / "SETUP.md").read_text(encoding="utf-8")
        self.assertNotIn("It is true at every setting", setup)
        self.assertIn("a change a person must merge is left for them", setup)

    def test_the_guides_say_what_claude_codes_own_documentation_says_and_nothing_of_other_agents(self):
        for name in ("docs/SETUP.md", "docs/T3_CODE.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            with self.subTest(name=name):
                self.assertIn("(https://code.claude.com/docs/en/memory)", text)
                self.assertIn("reads `AGENTS.md` by itself only when the project has no `CLAUDE.md`; a project that has a `CLAUDE.md` should "
                              "add the line `@AGENTS.md` to it", text)
                self.assertNotIn("can paste the same block there", text)
                self.assertNotIn("can paste the block there", text)

    def test_the_guides_say_to_leave_the_block_alone(self):
        for name in ("docs/SETUP.md", "docs/T3_CODE.md"):
            self.assertIn("not change what is between the marker lines; write your own notes outside them", (ROOT / name).read_text(encoding="utf-8"))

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

    def test_a_marker_counts_only_as_a_whole_line(self):
        """A marker in a sentence or a code span is a person's words, not the block: the file is refused and left for
        them (the safer reading: never treated as absent, which would add a block beside words that name it)."""
        b, e = agent_notes.BEGIN, agent_notes.END
        for text in (f"The block runs from {b} to {e} in this file.\n", f"Search for `{b}`.\n", f"{b}\nwords\n{e}\nAlso `{e}`.\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                agent_notes.written_into(text)
        indented = f"# Notes\n  {b}\nold\n  {e}\n"                  # (a whole line, give or take spaces round it)
        self.assertEqual(agent_notes.written_into(indented), "# Notes\n" + agent_notes.block() + "\n")

    def test_the_files_own_line_endings_are_kept(self):
        crlf = "# Notes\r\n\r\nRun the tests.\r\n"
        out = agent_notes.written_into(crlf)
        self.assertEqual(out, "# Notes\r\n\r\nRun the tests.\r\n\r\n" + agent_notes.block().replace("\n", "\r\n") + "\r\n")
        self.assertNotIn("\n", out.replace("\r\n", ""))                 # no bare newline anywhere
        self.assertEqual(agent_notes.written_into(out), out)
        replaced = agent_notes.written_into("a\r\n" + agent_notes.BEGIN + "\r\nold\r\n" + agent_notes.END + "\r\nb\r\n")
        self.assertEqual(replaced, "a\r\n" + agent_notes.block().replace("\n", "\r\n") + "\r\nb\r\n")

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
        self.assertIn("on a project set to merge by itself", text)
        self.assertIn("Nothing has to be set up in T3 Code for the factory.", text)
        tried = text[text.index("## What was tried"):]
        self.assertIn("Without the paragraph, that agent stopped once it had opened the pull request", tried)
        self.assertEqual(text.count("Without the paragraph"), 1)                # (only as seen, with that one agent)
        self.assertIn("Write with whatever tool you like: the factory reviews every change its rules send for review, before it merges.", text)
        self.assertNotIn("makes sure it is good", text)
        self.assertNotIn("open-source app for working with coding agents", text)       # (T3 Code by name and link only)
        for never in ("phone", "mobile", "workflows feature", ".png", ".svg", "<img", "logo"):
            self.assertNotIn(never, text.lower())


if __name__ == "__main__":
    unittest.main()
