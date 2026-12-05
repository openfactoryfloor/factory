"""The repository's address. On 5 December 2026 it moved from theaiengineers/factory to openfactoryfloor/factory.
A `uses:` line at the old address does not start, so the old address must not creep back into a starter, a workflow,
a guide or the code. Only the move note itself names it, and this test. The trial repositories theaiengineers/factory-trial
and theaiengineers/factory-trial-2 did not move, so a name that goes on with `-trial` is not the old address."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
OLD = re.compile(r"theaiengineers/factory(?!-trial)")
MAY_NAME_IT = {"README.md", "docs/SETUP.md", "tests/test_new_home.py"}      # the move note, and this test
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
            if name not in MAY_NAME_IT:
                found += [f"{name}:{n}" for n, line in enumerate(text.splitlines(), 1) if OLD.search(line)]
        self.assertEqual(found, [], "the repository is at openfactoryfloor/factory now")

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


if __name__ == "__main__":
    unittest.main()
