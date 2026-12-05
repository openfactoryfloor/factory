"""A factory file says the same thing whichever PyYAML release is installed. Every reader comes through
config.read_yaml, which works out merge keys (`<<`) itself, by the rule PyYAML 6.0.3 follows (6.0.4 changed which
value wins, by how long the key is). The one difference from 6.0.3 is on purpose: a file whose merges bring in more
than config.MOST_MERGED values is not read (6.0.3 runs until it is stopped), and each reader then does what it
already does with a factory file it cannot read."""
import ast
import io
import json
import pathlib
import subprocess
import sys
import unittest
import urllib.error

import yaml

import yaml_corpus
from factory import app, config, release, review_gate
from test_app import Hub as AppHub
from test_release import Command, Hub as ReleaseHub
from test_unattended import BASE, ON, RULES_FILE, judged

ROOT = pathlib.Path(__file__).resolve().parents[1]


def bomb(levels: int) -> str:
    """A few hundred bytes that ask for 2**levels copies: each level merges the one before it twice."""
    return "a0: &a0 {k: 0, why: x}\n" + "".join(f"a{i}: &a{i} {{<<: [*a{i - 1}, *a{i - 1}]}}\n" for i in range(1, levels + 1))


def reader(text):
    r = config._Reader(text)
    try:
        return r.get_single_data()
    finally:
        r.dispose()


class SameAs603(unittest.TestCase):
    def test_every_merge_shape_reads_as_6_0_3_reads_it_value_and_order(self):
        kept = json.loads(yaml_corpus.FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual((kept["pyyaml"], kept["corpus"]), ("6.0.3", yaml_corpus.corpus_digest()),
                         "the corpus changed: make the readings again with 6.0.3 (tests/yaml_corpus.py)")
        wrong, count = [], 0
        for name, text in yaml_corpus.cases():
            count += 1
            got = yaml_corpus.reading(reader, text)
            want = kept["extra"].get(name) or kept["readings"][name]
            if (got if name in kept["extra"] else yaml_corpus.digest(got)) != want:
                wrong.append(f"{name}: {got[:200]}")
        self.assertEqual(count, kept["count"])
        self.assertGreater(count, 4000)
        self.assertEqual(wrong, [], f"with PyYAML {yaml.__version__}")

    def test_the_two_templates_read_high_as_they_always_have(self):
        text = yaml_corpus.EXTRA["two templates"]
        self.assertEqual(config.read_yaml(text)["risk"][0], {"why": "shared reason", "level": "high", "area": "billing", "paths": ["api/billing/**"]})
        self.assertEqual(list(config.read_yaml(text)["risk"][0]), ["why", "level", "area", "paths"])

    def test_the_rule_in_plain_cases(self):
        read = config.read_yaml
        self.assertEqual(read("a: &a {x: 1}\nt: {x: 2, <<: *a}\n")["t"], {"x": 2})                       # the own key wins
        self.assertEqual(read("a: &a {xx: 1}\nb: &b {xx: 2}\nt: {<<: [*a, *b]}\n")["t"], {"xx": 1})        # the earlier one wins
        self.assertEqual(read("a: &a {xx: 1}\nb: &b {xx: 2}\nt:\n  <<: *a\n  <<: *b\n")["t"], {"xx": 2})   # two `<<`: the later
        self.assertEqual(read('a: &a {x: 1}\nt: {"<<": *a}\n')["t"], {"<<": {"x": 1}})                    # quoted: a plain key
        with self.assertRaises(config.ConfigError) as said:
            read("s: &s plain\nt: {<<: *s}\n")
        self.assertEqual(str(said.exception), "factory.yml is not valid YAML: while constructing a mapping")

    def test_anchors_and_aliases_without_merge_read_as_plain_yaml_does(self):
        text = yaml_corpus.EXTRA["an alias to a mapping and to a list, no merge"]
        self.assertEqual(config.read_yaml(text), yaml.safe_load(text))
        self.assertEqual(config.read_yaml(text)["t"], {"m": {"x": 1, "y": [1, 2]}, "s": [3, 4], "n": [{"x": 1, "y": [1, 2]}, [3, 4]]})


class TooMuch(unittest.TestCase):
    REFUSED = f"factory.yml cannot be read: its merge keys (`<<`) bring in more than {config.MOST_MERGED:,} values, far more than any factory file needs"

    def test_a_small_file_that_merges_without_end_is_refused_at_once(self):
        # In a process of its own with a time limit, so that a reader that no longer stops it cannot hang the tests.
        text = bomb(40)
        self.assertLess(len(text), 1500)
        code = "import sys; from factory import config\ntry:\n    config.read_yaml(sys.stdin.read())\nexcept config.ConfigError as e:\n    print(e)\n"
        done = subprocess.run([sys.executable, "-c", code], input=text, capture_output=True, text=True, timeout=60, cwd=ROOT)
        self.assertEqual(done.stdout.strip(), self.REFUSED, done.stderr)

    def test_the_limit_is_far_above_an_honest_file(self):
        for path in [ROOT / "factory.yml", *sorted(ROOT.glob("starter/*.yml"))]:
            r = config._Reader(path.read_text(encoding="utf-8"))
            r.get_single_data()
            self.assertEqual(r.merged, 0, path.name)
        many = "t: &t {" + ", ".join(f"k{i}: {i}" for i in range(50)) + "}\nrisk:\n" + "".join(f"  - {{<<: *t, area: a{i}}}\n" for i in range(1000))
        self.assertEqual(len(config.read_yaml(many)["risk"]), 1000)          # a thousand areas, each merging fifty values
        self.assertEqual(config.read_yaml(bomb(14))["a14"], {"k": 0, "why": "x"})      # 65,532 values brought in: read
        with self.assertRaises(config.ConfigError):
            config.read_yaml(bomb(15))                                                 # 131,068: not

    def test_a_file_nested_too_deeply_is_refused_plainly_not_a_crash(self):
        self.assertEqual(len(str(config.read_yaml("[" * 300 + "]" * 300))), 600)
        for text in ("[" * 5000 + "]" * 5000, "".join("  " * i + f"k{i}:\n" for i in range(2000)) + "  " * 2000 + "v\n"):
            with self.assertRaises(config.ConfigError) as said:
                config.read_yaml(text)
            self.assertEqual(str(said.exception), "factory.yml cannot be read: it is nested too deeply")

    def test_a_character_yaml_does_not_allow_is_said_as_before(self):
        with self.assertRaises(config.ConfigError) as said:
            config.read_yaml("a: \x00\n")
        self.assertIn("factory.yml is not valid YAML: unacceptable character", str(said.exception))


class EachReader(unittest.TestCase):
    """What each reader does with a factory file that cannot be read is what it did before: the refusal is one more
    way of not being readable."""
    TOO_MUCH = ON + bomb(20)

    def test_the_rules_say_why(self):
        with self.assertRaises(config.ConfigError) as said:
            config.parse(self.TOO_MUCH)
        self.assertIn("merge keys", str(said.exception))

    def test_the_review_gate_on_the_default_branch_cannot_decide(self):
        from test_review_gate import one, BILLING
        gh = one(BILLING)
        gh.factory = self.TOO_MUCH
        result = review_gate.evaluate(gh, 7)
        self.assertEqual((result["state"], result["description"][:40]), ("error", "Gate could not decide: factory.yml canno"))

    def test_the_review_gate_on_a_pull_requests_own_file_wants_a_person(self):
        found, gh = judged(ON, RULES_FILE, head_file=self.TOO_MUCH)
        self.assertEqual(found["state"], "failure")
        self.assertIn("always needs a person", found["description"])
        self.assertEqual(review_gate.head_rules(gh, {"head": {"sha": "a" * 40}}, RULES_FILE, config.parse(BASE)), review_gate.UNKNOWN)

    def test_a_pull_request_that_writes_the_same_rules_with_a_merge_key_is_read_as_the_same(self):
        block = "\n".join(line for line in ON.splitlines() if line.startswith(("dangerously_unattended", "  acknowledg")))
        merged = BASE + "said: &said\n" + "\n".join(block.splitlines()[1:]) + "\ndangerously_unattended:\n  <<: *said\n"
        self.assertEqual(config.read_yaml(merged)["dangerously_unattended"], config.read_yaml(ON)["dangerously_unattended"])
        self.assertFalse(review_gate.block_changed(config.read_yaml(merged), config.parse(ON), False))
        found, _ = judged(ON, RULES_FILE, head_file=merged)
        self.assertNotIn("always needs a person", found["description"])

    def test_the_release_gate_does_not_release(self):
        code, said, text = Command.go(self, ReleaseHub(rules=self.TOO_MUCH))
        self.assertEqual((code, said.get("go")), (1, "false"))
        self.assertIn("merge keys", text)

    def test_the_app_says_the_file_cannot_be_used(self):
        class Bad(AppHub):
            def _request(self, method, path, body=None, accept=None):
                return EachReader.TOO_MUCH.encode()
        with self.assertRaises(app.CannotAnswer) as said:
            app.Projects({"example/shop": "t"}, hub=Bad).describe("example/shop")
        self.assertIn("The factory file cannot be used: factory.yml cannot be read", str(said.exception))


class OneWayIn(unittest.TestCase):
    LOADS = {"load", "safe_load", "full_load", "unsafe_load", "load_all", "safe_load_all", "full_load_all", "unsafe_load_all",
             "compose", "compose_all", "parse", "scan"}

    def test_only_the_config_module_touches_yaml_and_it_never_loads_with_pyyaml_s_own_functions(self):
        found = []
        for path in sorted([*(ROOT / "factory").rglob("*.py"), *(ROOT / "hosting").rglob("*.py")]):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            name = path.relative_to(ROOT).as_posix()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "yaml" for a in node.names) \
                        or isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "yaml":
                    if name != "factory/config.py":
                        found.append(f"{name}: imports yaml (read through config.read_yaml)")
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "yaml" and node.attr in self.LOADS:
                    found.append(f"{name}: yaml.{node.attr}")
        self.assertEqual(found, [])

    def test_the_reader_is_pyyaml_s_safe_reader_written_in_python(self):
        self.assertTrue(issubclass(config._Reader, yaml.SafeLoader))
        self.assertFalse(any(c.__module__.startswith(("yaml.cyaml", "yaml._yaml", "_yaml")) for c in config._Reader.__mro__))
        with self.assertRaises(config.ConfigError):
            config.read_yaml("a: !!python/object/apply:os.system ['true']\n")

    def test_it_would_catch_one(self):
        tree = ast.parse("import yaml\nyaml.safe_load(x)\n")
        hits = [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "yaml"]
        self.assertEqual(hits, ["safe_load"])


if __name__ == "__main__":
    unittest.main()
