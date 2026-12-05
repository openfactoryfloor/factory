"""The repository's address. On 5 December 2026 it moved from theaiengineers/factory to openfactoryfloor/factory.
A `uses:` line at the old address does not start, so the old address must not creep back into a starter, a workflow,
a guide or the code. Only the move note itself names it, and this test. GitHub reads a name without regard to case,
so neither does this. The trial repositories theaiengineers/factory-trial
and theaiengineers/factory-trial-2 did not move, so a name that goes on with `-trial` is not the old address."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
OLD = re.compile(r"theaiengineers/factory(?!-trial)", re.IGNORECASE)
# How many times each file may name the old address, all of them in its move note. Exactly that many: one more (a
# `uses:` line or a clone command put back) fails, and so does one fewer, which means the note was changed.
MAY_NAME_IT = {"README.md": 2,              # the note: moved from it; a `uses:` line at it does not start
               "docs/SETUP.md": 6}          # the note: moved from it; the two lines to change; the command (twice); an old pin's checkout
NOT_OURS = {".git", ".venv", "out", "__pycache__", "node_modules"}


def files():
    for path in sorted(ROOT.rglob("*")):
        parts = path.relative_to(ROOT).parts
        if path.is_file() and not NOT_OURS.intersection(parts):
            yield path


class NewHome(unittest.TestCase):
    def test_the_old_address_is_named_only_in_the_move_note(self):
        found = []
        for path in files():
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue                                             # fonts, pictures: not text
            name = path.relative_to(ROOT).as_posix()
            if name == "tests/test_new_home.py":
                continue
            times = len(OLD.findall(text))
            if times != MAY_NAME_IT.get(name, 0):
                found += [f"{name}: {times} time(s), {MAY_NAME_IT.get(name, 0)} allowed: line(s) "
                          + ", ".join(str(n) for n, line in enumerate(text.splitlines(), 1) if OLD.search(line))]
        self.assertEqual(found, [], "the repository is at openfactoryfloor/factory now")

    def test_in_the_guide_every_mention_is_inside_the_note(self):
        text = (ROOT / "docs/SETUP.md").read_text(encoding="utf-8")
        start, end = text.index("**Set up before 5 December 2026?**"), text.index("**The automatic reviewer's credential.**")
        self.assertTrue(start < end)
        self.assertEqual(len(OLD.findall(text[start:end])), MAY_NAME_IT["docs/SETUP.md"])
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        note = next(p for p in readme.split("\n\n") if p.startswith("**The repository has moved.**"))
        self.assertEqual(len(OLD.findall(note)), MAY_NAME_IT["README.md"])

    def test_the_move_note_is_where_a_returning_reader_looks(self):
        for name in ("README.md", "docs/SETUP.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("theaiengineers/factory", text, name)
            self.assertIn("openfactoryfloor/factory", text, name)

    def test_the_check_tells_the_old_address_from_the_trials(self):
        self.assertTrue(OLD.search("uses: theaiengineers/factory/.github/workflows/review-gate.yml@abc"))
        self.assertTrue(OLD.search("repository: theaiengineers/factory"))
        self.assertFalse(OLD.search("theaiengineers/factory-trial"))
        self.assertFalse(OLD.search("theaiengineers/factory-trial-2"))
        self.assertFalse(OLD.search("openfactoryfloor/factory"))
        self.assertTrue(OLD.search("uses: TheAIEngineers/Factory/.github/workflows/reviewer.yml@abc"))


if __name__ == "__main__":
    unittest.main()
