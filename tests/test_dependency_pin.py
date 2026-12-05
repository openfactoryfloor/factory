"""The one dependency is pinned in one place, requirements.txt, by version and by the hash of every file PyPI publishes
for it. Every workflow, starter and container installs it from that file, by hash, as a prebuilt file only; nothing
installs it by name, and nothing else names another version or another hash. So moving the pin is a change to that
file and to the guide's words, and a place left behind on the old version fails here."""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
PIN = ROOT / "requirements.txt"

# Where a person or a workflow installs it: everything but the tests, which only read these.
LOOKED_AT = (".github", "starter", "hosting", "docs", "spec", "examples", "site/src", "factory", "reviewer-runtime",
             "README.md", "factory.yml")
TEXT = {".yml", ".yaml", ".md", ".html", ".py", ".sh", ".json", ".txt", ".toml", ".Dockerfile", ""}   # "": Dockerfile

INSTALL = re.compile(r"\bpip3?\b[^\n]*\binstall\b|-m\s+pip\s+install\b")
HASHED = re.compile(r"\binstall\b(?: --no-cache-dir)? --require-hashes --only-binary :all: -r \S*requirements\.txt\b")
NAMED = re.compile(r"\bpyyaml==([0-9][0-9A-Za-z.]*[0-9A-Za-z])", re.I)
HASH = re.compile(r"--hash=sha256:([0-9a-f]{64})")          # a pip hash; not an image digest or an action pin


def pinned():
    """(version, [hashes]) from requirements.txt, refusing anything but the one requirement."""
    text = PIN.read_text(encoding="utf-8")
    requirements = [line for line in text.splitlines() if line and not line.startswith(("#", " "))]
    assert len(requirements) == 1, requirements
    version = re.fullmatch(r"pyyaml==(\S+) \\", requirements[0]).group(1)
    return version, HASH.findall(text)


def files():
    for name in LOOKED_AT:
        path = ROOT / name
        for p in sorted([path] if path.is_file() else (q for q in path.rglob("*") if q.is_file())):
            if p.suffix in TEXT and "node_modules" not in p.parts:
                yield p.relative_to(ROOT).as_posix(), p.read_text(encoding="utf-8")


def strays(found, version, hashes):
    """What a set of (name, text) does that the pin does not allow."""
    wrong = []
    for name, text in found:
        for line in text.splitlines():
            if INSTALL.search(line) and not HASHED.search(line):
                wrong.append(f"{name}: installs other than by hash from requirements.txt: {line.strip()[:120]}")
        wrong += [f"{name}: names pyyaml=={v}, not {version}" for v in NAMED.findall(text) if v != version]
        wrong += [f"{name}: a hash requirements.txt does not list: {h[:12]}" for h in HASH.findall(text) if h not in hashes]
    return wrong


class OnePin(unittest.TestCase):
    def test_requirements_pins_one_version_by_many_distinct_hashes_and_its_comment_names_that_version(self):
        version, hashes = pinned()
        self.assertGreater(len(hashes), 1)
        self.assertEqual(len(hashes), len(set(hashes)), "a hash listed twice")
        self.assertIn(f"# {version} was published on ", PIN.read_text(encoding="utf-8"))

    def test_every_place_installs_it_from_requirements_by_hash_and_names_no_other_version_or_hash(self):
        version, hashes = pinned()
        found = list(files())
        self.assertEqual(strays(found, version, hashes), [])
        installing = {name for name, text in found if HASHED.search(text)}
        for needed in (".github/workflows/review-gate.yml", ".github/workflows/release-gate.yml", ".github/workflows/tests.yml",
                       "starter/factory-release.yml", "hosting/Dockerfile", "hosting/lambda.Dockerfile", "docs/SETUP.md", "README.md"):
            self.assertIn(needed, installing, "a place that installs it was not looked at")

    def test_it_would_catch_one(self):
        version, hashes = pinned()
        for bad in ("python3 -m pip install pyyaml", "pip install -r requirements.txt",
                    "python3 -m pip install --require-hashes -r requirements.txt",
                    f"pyyaml==6.0.0 \\\n    --hash=sha256:{'0' * 64}", f"the error names `pyyaml==0.0.1`",
                    f"    --hash=sha256:{'a' * 64}"):
            self.assertTrue(strays([("x", bad)], version, hashes), bad)
        for good in ("python3 -m pip install --require-hashes --only-binary :all: -r requirements.txt",
                     "RUN python3 -m pip install --no-cache-dir --require-hashes --only-binary :all: -r /tmp/requirements.txt --target x",
                     '"$FACTORY/.venv/bin/pip" install --require-hashes --only-binary :all: -r "$FACTORY/requirements.txt"',
                     f"`pyyaml=={version}`", f"    --hash=sha256:{hashes[0]}", f"FROM python:3.13-slim@sha256:{'b' * 64}"):
            self.assertFalse(strays([("x", good)], version, hashes), good)


if __name__ == "__main__":
    unittest.main()
