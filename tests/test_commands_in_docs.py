"""Commands a person copies from the guides must work as written for someone who followed setup step 2: the one
dependency is installed only in the copy's own environment, so a bare `python3 -m factory.…` on a person's machine
stops with "No module named 'yaml'". Inside a workflow on GitHub it is different: the workflow installs the
dependency and runs `python3`, and those lines are left alone."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]

# `python3 -m factory.status`, `python -m factory.page`: not `.venv/bin/python -m …` or `/path/.venv/bin/python -m …`.
BARE = re.compile(r"(?<![\w./-])python3?\s+-m\s+factory\.[a-z_]+")

# Prose that describes what a workflow on GitHub runs, not a command for a person's machine.
IN_A_WORKFLOW = {
    ("docs/YOUR_OWN_PARTS.md", "`python3 -m factory.release released` after success closes the waiting issue"),
    ("docs/BATCHING.md", "It runs `python3 -m factory.release timer`."),
    ("spec/factory-file.md", "`python -m factory.release start` asks it in the release workflow"),
}


def lines_a_person_reads():
    """(file, line) for every line of the guides, the README, the specs and the site's own pages, and the comments
    of the starter files. In a guide, a fenced yaml block and a line that says `run:` are a workflow's, and skipped."""
    for path in sorted([*(ROOT / "docs").glob("*.md"), ROOT / "README.md", *(ROOT / "spec").glob("*.md")]):
        fence = None
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("```"):
                fence = None if fence is not None else stripped[3:].strip().lower()
                continue
            if fence in ("yaml", "yml") or "run:" in line:
                continue
            yield path.relative_to(ROOT).as_posix(), line
    for path in sorted((ROOT / "site" / "src").glob("*.html")):
        for line in path.read_text(encoding="utf-8").splitlines():
            yield path.relative_to(ROOT).as_posix(), line
    for path in sorted(p for p in (ROOT / "starter").rglob("*") if p.is_file()):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith("#"):
                yield path.relative_to(ROOT).as_posix(), line


class CommandsOnYourMachine(unittest.TestCase):
    def test_no_guide_shows_a_bare_python_for_a_persons_machine(self):
        found = []
        for name, line in lines_a_person_reads():
            if BARE.search(line) and not any(name == f and fragment in line for f, fragment in IN_A_WORKFLOW):
                found.append(f"{name}: {line.strip()[:140]}")
        self.assertEqual(found, [], "use the copy's own Python, `.venv/bin/python -m factory…` (docs/SETUP.md, step 2)")

    def test_the_allowed_lines_are_still_there(self):
        # An entry that no longer matches anything is an allowance waiting for a line nobody has checked.
        seen = {(name, fragment) for name, line in lines_a_person_reads() for f, fragment in IN_A_WORKFLOW
                if name == f and fragment in line and BARE.search(line)}
        self.assertEqual(seen, IN_A_WORKFLOW)

    def test_it_would_catch_one(self):
        for bad in ("python3 -m factory.status", "$ python3 -m factory.app --repo OWNER/REPO", "`python -m factory.page --out x`",
                    "GITHUB_TOKEN=x python3 -m factory.cost", "<span>$</span> python3 -m factory.cost"):
            self.assertTrue(BARE.search(bad), bad)
        for good in (".venv/bin/python -m factory.status", '"$FACTORY/.venv/bin/python" -m factory.app',
                     "/path/to/factory/.venv/bin/python -m factory.connector", "a plain `python3 -m factory...` stops"):
            self.assertFalse(BARE.search(good), good)

    def test_the_setup_guide_says_which_python_and_what_the_failure_looks_like(self):
        setup = (ROOT / "docs/SETUP.md").read_text(encoding="utf-8")
        for words in ("Python 3.13, 3.14 or 3.15", "3.14 at the time of writing", "python3 --version", "3.9 and older", "macOS 10.13 or 10.14", "No matching distribution found",
                      "Could not find a version that satisfies the requirement pyyaml==", "No module named 'yaml'"):
            self.assertIn(words, setup)
        pinned = re.search(r"^pyyaml==(\S+)", (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M).group(1)
        self.assertIn(f"pyyaml=={pinned}`", setup, "the error the guide quotes names the version requirements.txt pins")


if __name__ == "__main__":
    unittest.main()
