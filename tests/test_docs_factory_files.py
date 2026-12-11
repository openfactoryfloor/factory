"""Every factory-file example a guide prints must be one the factory accepts. The examples are read from the guides
themselves (docs/*.md, README.md, spec/*.md, examples/*.yml is checked elsewhere), so a guide that drifts fails here.

A fenced ```yaml block is taken as a factory-file example when every top-level key in it is one the factory file
has. Workflows (`on:`, `jobs:`) and fragments of a deeper level (`batch:` under a line) are not. Each example is
joined to a small whole factory file (its own keys taking the place of the base's) and read as the factory reads it:
config.parse, then the hoppers' rules, the release lines' rules and the event sinks' rules where it names them.

A guide may print a file the factory refuses on purpose, to show the refusal: it is listed in REFUSED_ON_PURPOSE
with the words it is refused with."""
import pathlib
import re
import unittest

import yaml

from factory import config, hoppers, release_gate, sinks

ROOT = pathlib.Path(__file__).resolve().parents[1]
TOP = {"spec", "factory", "building", "branch", "merge", "intake", "hoppers", "bin", "builder", "risk", "lines", "dangerously_unattended",
       "people", "events", "extensions", "lessons"}
BASE = """spec: factory/0.1
factory: example
building: example/shop
branch: main
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    automatic:
      account: github-actions[bot]
lessons:
  file: docs/LESSONS.md
"""
# The base has what a guide's later step can take for granted from an earlier one or another guide: an automatic
# reviewer (unattended mode needs one) and a lessons file (a lessons hopper needs one). An example that names
# either key itself replaces the base's.
# (guide, a few words of the block, the words it is refused with): a refusal shown on purpose.
REFUSED_ON_PURPOSE: set = set()


def yaml_blocks(text: str):
    """Each fenced ```yaml block of a Markdown text, dedented, with the line it starts on."""
    found, inside, block, start = [], False, [], 0
    for n, line in enumerate(text.splitlines(), 1):
        if not inside and line.strip() == "```yaml":
            inside, block, start = True, [], n
        elif inside and line.strip() == "```":
            inside = False
            lines = [ln for ln in block if ln.strip()]
            indent = min((len(ln) - len(ln.lstrip()) for ln in lines), default=0)
            found.append((start, "\n".join(ln[indent:] for ln in block) + "\n"))
        elif inside:
            block.append(line)
    return found


def factory_examples():
    """(where, the example's text) for every factory-file example in the guides and specs."""
    paths = sorted([*(ROOT / "docs").glob("*.md"), ROOT / "README.md", *(ROOT / "spec").glob("*.md")])
    for path in paths:
        for start, text in yaml_blocks(path.read_text(encoding="utf-8")):
            try:
                data = yaml.safe_load(text)
            except yaml.YAMLError:
                continue
            if isinstance(data, dict) and data and set(data) <= TOP:
                yield f"{path.relative_to(ROOT)}:{start}", text, data


def accepted(text: str, data: dict) -> str | None:
    """Why the factory refuses this example, joined to the base file; None when it accepts it."""
    base = yaml.safe_load(BASE)
    whole = yaml.safe_dump({k: v for k, v in base.items() if k not in data}, sort_keys=False) + text
    try:
        cfg = config.parse(whole)
        if "hoppers" in data or "bin" in data or "builder" in data:
            hoppers.settings(cfg)
        if "lines" in data:
            release_gate.lines(cfg)
        if "events" in data:
            names = set(re.findall(r"(?:sink_secret|sign_with):\s*([A-Za-z_][A-Za-z0-9_]*)", text))
            for sink in sinks.read_sinks(cfg, {n: "https://events.example.com/x" if "KEY" not in n else "k" * 40 for n in names}):
                if sink.problem:
                    return f"events: {sink.detail}"
    except (config.ConfigError, hoppers.HopperError, release_gate.GateError) as e:
        return str(e)
    return None


class EveryExampleIsAccepted(unittest.TestCase):
    def test_every_factory_file_example_in_the_guides_is_accepted(self):
        seen = 0
        for where, text, data in factory_examples():
            seen += 1
            with self.subTest(where=where):
                why = accepted(text, data)
                if why and not any(where.startswith(g) and words in text and said in why for g, words, said in REFUSED_ON_PURPOSE):
                    self.fail(f"{where} prints a factory file the factory refuses: {why}")
        self.assertGreater(seen, 20)

    def test_it_would_catch_a_refused_one(self):
        bad = "hoppers:\n  - id: outside\n    label: request\nbuilder:\n  go: factory-go\n"
        self.assertIn("bin.label", accepted(bad, yaml.safe_load(bad)))
        self.assertIsNone(accepted(bad.replace("builder:", "bin:\n  label: factory-bin\nbuilder:"), yaml.safe_load(bad.replace("builder:", "bin:\n  label: factory-bin\nbuilder:"))))

    def test_the_hopper_guides_worked_example_is_read(self):
        found = [where for where, _, _ in factory_examples() if where.startswith("docs/FEEDING_A_HOPPER.md")]
        self.assertGreaterEqual(len(found), 2)


if __name__ == "__main__":
    unittest.main()
