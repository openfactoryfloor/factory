import itertools
import pathlib
import random
import unittest

from factory import config, release_gate as rg

LAST = "a" * 40
RULES = """
spec: factory/0.1
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    skip_when_only: ["**/*.md"]
risk:
  - area: payments
    why: moves money
    paths: [api/billing/**]
  - area: site sign-in
    why: decides who is let in
    paths: [site/auth/**]
lines:
  - id: api
    feeds: [api/**, migrations/**]
    stations:
      - staging: { check: smoke }
      - gate:
          unattended: true
          hold_when:
            - risk: high
            - changed: [migrations/**]
            - changed_release_path: true
            - open_action: release-failed
          release_path: [.github/workflows/deploy.yml, "scripts/release/**"]
          wait_while: previous_watch_running
      - shipping
  - id: docs-site
    feeds: [site/**]
    stations: [build]
"""


def changed(name, **more):
    return {"filename": name, "status": "modified", **more}


def facts(*files, **over):
    return {"event": "merge", "switched_off": False, "last": LAST, "last_is_ancestor": True, "files": list(files), "truncated": False,
            "open_actions": [], **over}


def setup(rules=RULES):
    cfg = config.parse(rules)
    return cfg, rg.lines(cfg)[0]


def decide(*files, rules=RULES, tier=None, **over):
    cfg, line = setup(rules)
    return rg.decide(line, cfg, facts(*files, **over), tier)


def codes(answer):
    return [r["code"] for r in answer["reasons"]]


class Settings(unittest.TestCase):
    def test_a_line_with_a_gate_is_read_and_one_without_is_left_out(self):
        cfg, line = setup()
        self.assertEqual([l["id"] for l in rg.lines(cfg)], ["api"])
        self.assertEqual(line["gate"], {"unattended": True, "risk": True, "changed": ["migrations/**"], "release_path_holds": True,
                                        "open_actions": ["release-failed"], "release_path": [".github/workflows/deploy.yml", "scripts/release/**"],
                                        "wait_while": "previous_watch_running"})
        self.assertEqual(rg.lines(config.parse("spec: factory/0.1\n")), [])

    def test_the_published_example_reads(self):
        example = (pathlib.Path(__file__).parent.parent / "examples" / "factory.yml").read_text()
        self.assertTrue(rg.lines(config.parse(example)))

    def test_settings_that_cannot_be_used_are_refused_not_guessed(self):
        base = "spec: factory/0.1\nlines:\n"
        for bad, said in (("  nope\n", "must be a list"), ("  - feeds: [a]\n", "needs an `id`"), ("  - id: a b\n    feeds: [a]\n", "needs an `id`"),
                          ("  - id: a\n", "no `feeds`"), ("  - id: a\n    feeds: [x]\n  - id: a\n    feeds: [x]\n", "two lines"),
                          ("  - id: a\n    feeds: [x]\n    stations: [gate]\n", "needs settings"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {}\n", "unattended must be"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: yes please}\n", "unattended must be"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, hold: 1}\n", "does not know: hold"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, hold_when: [{risk: low}]}\n", "rule it does not know"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, hold_when: [{risk: high, changed: [a]}]}\n", "one key"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, hold_when: [{changed: []}]}\n", "no paths"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, hold_when: [{open_action: Bad Kind}]}\n", "rule it does not know"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, release_path: [a]}\n", "would do nothing"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, wait_while: forever}\n", "wait_while must be"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true}\n      - gate: {unattended: true}\n", "more than one gate")):
            with self.assertRaises(rg.GateError, msg=bad) as caught:
                rg.lines(config.parse(base + bad))
            self.assertIn(said, str(caught.exception))
        self.assertTrue(issubclass(rg.GateError, config.ConfigError))

    def test_a_bad_lines_section_does_not_stop_the_review_gate_reading_the_file(self):
        config.parse("spec: factory/0.1\nlines: nope\n")


class Decide(unittest.TestCase):
    def test_ordinary_code_on_the_line_is_released(self):
        got = decide(changed("api/orders.py"), changed("README.md"))
        self.assertEqual((got["outcome"], got["release"], codes(got), got["carries"]), ("release", True, ["rules.passed"], 1))

    def test_each_rule_about_what_changed_holds_and_all_that_match_are_given(self):
        got = decide(changed("api/billing/charge.py"), changed("migrations/3.sql"), changed("scripts/release/go.py"), changed("api/x.py"))
        self.assertEqual((got["outcome"], got["release"]), ("hold", False))
        self.assertEqual(sorted(codes(got)), ["changed.path", "changed.release_path", "risk.high"])
        by = {r["code"]: r for r in got["reasons"]}
        self.assertEqual((by["risk.high"]["text"], by["risk.high"]["files"]), ("high risk: payments", ["api/billing/charge.py"]))
        self.assertEqual(by["changed.release_path"]["files"], ["scripts/release/go.py"])

    def test_the_factory_file_is_always_on_the_release_path(self):
        self.assertEqual(codes(decide(changed("factory.yml"))), ["changed.release_path"])

    def test_a_rename_is_judged_where_it_left_and_where_it_arrived(self):
        for new, old, code in (("notes/old.sql", "migrations/3.sql", "changed.path"), ("docs/x.md", "api/billing/charge.py", "risk.high"),
                               ("x.yml", ".github/workflows/deploy.yml", "changed.release_path"), ("api/billing/new.py", "tmp/a.py", "risk.high")):
            self.assertIn(code, codes(decide(changed(new, status="renamed", previous_filename=old))), (new, old))

    def test_risk_holds_only_for_what_feeds_this_line_but_paths_hold_wherever_they_are(self):
        self.assertEqual(decide(changed("site/auth/login.py"))["outcome"], "nothing")           # high risk, on another line
        self.assertEqual(decide(changed("site/auth/login.py"), changed("api/x.py"))["outcome"], "release")
        self.assertEqual(decide(changed("scripts/release/go.py"))["outcome"], "hold")           # feeds no line, still holds

    def test_nothing_on_the_line_is_nothing_to_release(self):
        got = decide(changed("README.md"))
        self.assertEqual((got["outcome"], got["release"], codes(got)), ("nothing", False, ["nothing.to_release"]))
        self.assertEqual(decide()["outcome"], "nothing")

    def test_a_person_starting_it_is_the_approval(self):
        got = decide(changed("migrations/3.sql"), event="person", switched_off=True, last=None, open_actions=["release-failed"])
        self.assertEqual((got["outcome"], codes(got)), ("release", ["person.started"]))

    def test_every_unknown_holds(self):
        f = changed("api/x.py")
        for over, code in (({"event": "schedule"}, "event.unknown"), ({"event": None}, "event.unknown"),
                           ({"switched_off": True}, "switch.off"), ({"switched_off": None}, "switch.off"), ({"switched_off": "false"}, "switch.off"),
                           ({"last": None}, "last.unknown"), ({"last": "abc"}, "last.unknown"), ({"last": "A" * 40}, "last.unknown"), ({"last": LAST + "\n"}, "last.unknown"),
                           ({"last_is_ancestor": False}, "last.not_in_history"), ({"last_is_ancestor": None}, "last.not_in_history"), ({"last_is_ancestor": 1}, "last.not_in_history"),
                           ({"open_actions": None}, "actions.unknown"), ({"open_actions": "release-failed"}, "actions.unknown"), ({"open_actions": [1]}, "actions.unknown"),
                           ({"open_actions": ["release-failed", "other"]}, "action.open"),
                           ({"files": None}, "changes.unknown"), ({"truncated": True}, "changes.unknown"), ({"truncated": None}, "changes.unknown"),
                           ({"files": [{}]}, "changes.unknown"), ({"files": ["api/x.py"]}, "changes.unknown"), ({"files": [{"filename": 3}]}, "changes.unknown")):
            got = decide(f, **over)
            self.assertEqual((got["outcome"], got["release"], codes(got)), ("hold", False, [code]), over)
        cfg, line = setup()
        self.assertEqual(codes(rg.decide(line, cfg, None)), ["facts.unreadable"])
        self.assertEqual(codes(rg.decide(line, cfg, {})), ["event.unknown"])
        self.assertEqual(codes(decide(f, tier={"reasons": None})), ["risk.unknown"])
        self.assertEqual(codes(decide(f, tier="high")), ["risk.unknown"])

    def test_an_open_action_of_another_kind_does_not_hold(self):
        self.assertEqual(decide(changed("api/x.py"), open_actions=["something-else"])["outcome"], "release")

    def test_a_gate_that_is_not_unattended_holds_everything(self):
        got = decide(changed("api/x.py"), rules=RULES.replace("unattended: true", "unattended: false"))
        self.assertEqual(codes(got), ["unattended.off"])

    def test_a_judges_reasons_are_used_when_given(self):
        tier = {"review": "high", "reasons": [{"area": "sign-in", "file": "api/index.py", "rule": "login() changed", "why": "w"},
                                             {"area": "elsewhere", "file": "site/x.py"}]}
        got = decide(changed("api/index.py"), changed("site/x.py"), tier=tier)
        self.assertEqual([(r["code"], r["text"], r["files"]) for r in got["reasons"]], [("risk.high", "high risk: sign-in", ["api/index.py"])])
        self.assertEqual(decide(changed("api/billing/charge.py"), tier={"review": "code", "reasons": []})["outcome"], "release")   # the judge decides, not the lists

    def test_a_long_list_of_files_is_cut_in_the_reason_and_counted_in_full(self):
        got = decide(*[changed(f"migrations/{i}.sql") for i in range(100)])
        self.assertEqual((len(got["reasons"][0]["files"]), got["reasons"][0]["files_in_all"]), (rg.MAX_FILES_NAMED, 100))

    def test_no_mix_of_facts_releases_what_a_rule_holds_or_what_is_not_known(self):
        rng = random.Random(7)
        pool = ["api/x.py", "api/billing/a.py", "migrations/1.sql", "scripts/release/r.py", "factory.yml", "README.md", "site/a.py", ".github/workflows/deploy.yml"]
        risky = {"api/billing/a.py", "migrations/1.sql", "scripts/release/r.py", "factory.yml", ".github/workflows/deploy.yml"}
        for _ in range(4000):
            picked = rng.sample(pool, rng.randint(0, 5))
            files = [changed(n) if rng.random() < .7 else changed(rng.choice(pool), status="renamed", previous_filename=n) for n in picked]
            over = {k: rng.choice(v) for k, v in (("switched_off", [False, False, False, True, None]), ("last", [LAST, LAST, LAST, None, "x"]),
                                                    ("last_is_ancestor", [True, True, True, False, None]), ("truncated", [False, False, False, True]),
                                                    ("open_actions", [[], [], ["release-failed"], None, ["other"]]))}
            got = decide(*files, **over)
            touched = {n for f in files for n in rg.names(f)}
            known = over["switched_off"] is False and over["last"] == LAST and over["last_is_ancestor"] is True and over["truncated"] is False \
                and over["open_actions"] in ([], ["other"])
            if got["release"]:
                self.assertTrue(known and not (touched & risky), (files, over))
            if known and not (touched & risky):
                self.assertNotEqual(got["outcome"], "hold", (files, over))


if __name__ == "__main__":
    unittest.main()
