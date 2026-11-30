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


APART = RULES.replace("          wait_while: previous_watch_running\n",
                      "          wait_while: previous_watch_running\n          not_in_release: [.github/workflows/tests.yml, .github/workflows/site-publish.yml, \".github/actions/lint/**\", .github/actions/setup/action.yml]\n")
DEPLOY = ".github/workflows/deploy.yml"


class NotInRelease(unittest.TestCase):
    """Workflows a repository says take no part in a release: a change to them does not hold."""

    def held(self, *names, rules=APART, workflow=DEPLOY, **more):
        return "changed.workflow" in codes(decide(changed("api/x.py"), *[changed(n, **more) for n in names], rules=rules, workflow=workflow))

    def test_a_named_workflow_or_action_does_not_hold_and_the_others_still_do(self):
        for name in (".github/workflows/tests.yml", ".github/workflows/site-publish.yml", ".github/actions/lint/action.yml", ".github/actions/lint/src/run.js",
                     ".github/actions/setup/action.yml"):
            self.assertFalse(self.held(name), name)
            self.assertTrue(self.held(name, rules=RULES), name)           # without the setting, as before
        for name in (".github/workflows/other.yml", ".github/workflows/tests.yaml", ".github/actions/setup/run.sh", ".github/actions/deploy/action.yml",
                     ".github/workflows/sub/tests.yml", ".github/workflows/site-deploy.yml"):
            self.assertTrue(self.held(name), name)
        self.assertTrue(self.held(".github/workflows/tests.yml", ".github/workflows/other.yml"))
        self.assertEqual(decide(changed("api/x.py"), changed(".github/workflows/tests.yml"), rules=APART, workflow=DEPLOY)["outcome"], rg.RELEASE)

    def test_the_release_workflow_and_the_watch_workflow_always_hold_whatever_is_named(self):
        both = APART.replace("not_in_release: [", "not_in_release: [.github/workflows/deploy.yml, .github/workflows/release-watch.yml, ") \
                    .replace("    feeds: [api/**, migrations/**]\n", "    feeds: [api/**, migrations/**]\n    workflow: deploy.yml\n    watch: release-watch.yml\n")
        self.assertTrue(self.held(DEPLOY, rules=both))
        self.assertTrue(self.held(".github/workflows/release-watch.yml", rules=both))
        self.assertFalse(self.held(".github/workflows/tests.yml", rules=both))

    def test_a_named_workflow_renamed_to_or_from_another_still_holds(self):
        self.assertTrue(self.held(".github/workflows/other.yml", status="renamed", previous_filename=".github/workflows/tests.yml"))
        self.assertTrue(self.held(".github/workflows/tests.yml", status="renamed", previous_filename=DEPLOY))

    def test_only_workflows_and_actions_can_be_named_and_not_all_at_once(self):
        for bad in ("scripts/**", "**", ".github/**", ".github/workflows/**", ".github/actions/**/x", "api/x.py", ".github/workflows/*", ".github/workflows/*.yml",
                    ".github/workflows/*.*", ".github/workflows/?*", ".github/workflows/site-*.yml", ".github/workflows/t?sts.yml", ".github/workflows/*.y*ml",
                    ".github/actions/*/**", ".github/actions/*/*", ".github/actions/**", ".github/actions/lint/*", ".github/actions/lint", ".github/actions/l*/action.yml",
                    ".github/workflows/sub/tests.yml", ".github/workflows/tests", ".github/workflows/../workflows/tests.yml"):
            with self.assertRaises(rg.GateError, msg=bad):
                rg.lines(config.parse(RULES.replace("          wait_while: previous_watch_running\n", f"          not_in_release: [\"{bad}\"]\n")))
        with self.assertRaises(rg.GateError):
            rg.lines(config.parse(RULES.replace("          wait_while: previous_watch_running\n", "          not_in_release: tests.yml\n")))

    def test_the_other_rules_are_untouched(self):
        rules = APART.replace("release_path: [.github/workflows/deploy.yml,", "release_path: [.github/workflows/deploy.yml, .github/workflows/tests.yml,")
        self.assertIn("changed.release_path", codes(decide(changed(".github/workflows/tests.yml"), rules=rules, workflow=DEPLOY)))


class EveryReason(unittest.TestCase):
    def test_an_open_problem_does_not_hide_what_else_would_have_held(self):
        answer = decide(changed("api/x.py"), changed("scripts/release/r.py"), changed("migrations/1.sql"), open_actions=["release-failed"])
        self.assertEqual(answer["outcome"], rg.HOLD)
        self.assertEqual(codes(answer)[0], "action.open")
        self.assertIn("changed.release_path", codes(answer))
        self.assertIn("changed.path", codes(answer))

    def test_an_open_problem_alone_still_holds_and_is_the_only_reason(self):
        answer = decide(changed("api/x.py"), open_actions=["release-failed"])
        self.assertEqual((answer["outcome"], codes(answer)), (rg.HOLD, ["action.open"]))
        nothing = decide(changed("README.md"), open_actions=["release-failed"])       # even with nothing on the line
        self.assertEqual((nothing["outcome"], codes(nothing)), (rg.HOLD, ["action.open"]))

    def test_an_open_problem_with_changes_that_cannot_be_read_gives_both(self):
        answer = decide(open_actions=["release-failed"], files=None)
        self.assertEqual(codes(answer), ["action.open", "changes.unknown"])


class Settings(unittest.TestCase):
    def test_a_line_with_a_gate_is_read_and_one_without_is_left_out(self):
        cfg, line = setup()
        self.assertEqual([(l["id"], l["gate"] is None) for l in rg.lines(cfg)], [("api", False), ("docs-site", True)])
        self.assertEqual(line["gate"], {"unattended": True, "risk": True, "changed": ["migrations/**"], "changed_kept": [], "release_path_holds": True,
                                        "open_actions": ["release-failed"], "release_path": [".github/workflows/deploy.yml", "scripts/release/**"],
                                        "wait_while": "previous_watch_running", "not_in_release": []})
        self.assertEqual(rg.lines(config.parse("spec: factory/0.1\n")), [])

    def test_the_published_example_reads(self):
        example = (pathlib.Path(__file__).parent.parent / "examples" / "factory.yml").read_text()
        self.assertTrue(rg.lines(config.parse(example)))

    def test_settings_that_cannot_be_used_are_refused_not_guessed(self):
        base = "spec: factory/0.1\nlines:\n"
        gate = "  - id: a\n    feeds: [x]\n    stations:\n      - gate:\n          unattended: true\n          hold_when:\n            - changed: [%s]\n"
        for pattern in ("migrations/", "/migrations/**", "./migrations/**", "migrations//**", "../migrations/**", "'migrations\\\\**'", "' migrations/**'", "migrations/**/", "3", "''"):
            with self.assertRaises(rg.GateError, msg=pattern) as caught:
                rg.lines(config.parse(base + gate % pattern))
            self.assertIn("never match", str(caught.exception))
        self.assertTrue(rg.lines(config.parse(base + gate % "migrations/**")))
        for bad, said in (("  nope\n", "must be a list"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - Gate: {unattended: false}\n", "is written `gate`"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gates: {unattended: false}\n", "is written `gate`"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - 'gate ': {unattended: false}\n", "is written `gate`"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - station: gate\n        unattended: false\n", "each station is"),
                          ("  - id: a\n    feeds: [x]\n    gate: {unattended: false}\n", "does not know: gate"),
                          ("  - id: a\n    feeds: [x]\n    station:\n      - gate: {unattended: false}\n", "does not know: station"),
                          ("  - id: a\n    feeds: ['/x']\n", "never match"), ("  - feeds: [a]\n", "needs an `id`"), ("  - id: a b\n    feeds: [a]\n", "needs an `id`"),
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
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - shipping: {unattended: false}\n", "go under `gate`"),
                          ("  - id: a\n    feeds: ['{api,web}/**']\n", "looks like a list"),
                          ("  - id: a\n    feeds: ['!docs/**']\n", "looks like a list"),
                          ("  - id: a\n    feeds: ['[0-9]/**']\n", "looks like a list"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, hold_when: [{changed_release_path: true}]}\n", "needs `release_path`"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true, wait_while: forever}\n", "wait_while must be"),
                          ("  - id: a\n    feeds: [x]\n    stations:\n      - gate: {unattended: true}\n      - gate: {unattended: true}\n", "more than one gate")):
            with self.assertRaises(rg.GateError, msg=bad) as caught:
                rg.lines(config.parse(base + bad))
            self.assertIn(said, str(caught.exception))
        self.assertTrue(issubclass(rg.GateError, config.ConfigError))

    def test_square_brackets_in_a_real_path_can_be_named(self):
        text = RULES.replace("feeds: [api/**, migrations/**]", "feeds: ['app/[id]/**', 'app/[...slug]/**', 'app/[[...all]]/**', api/**]")
        cfg = config.parse(text)
        line = rg.lines(cfg)[0]
        got = rg.decide(line, cfg, facts(changed("app/[id]/page.tsx")))
        self.assertEqual((got["outcome"], got["carries"]), ("release", 1))

    def test_brackets_that_could_only_be_a_set_of_characters_are_refused(self):
        for pattern in ("migrations/[0-9]*.sql", "src/[a-z]/**", "x/[!a]/**", "x/[^a]/**", "app/[[]id]/**", "x/[]]/**", "v[0-9a-f]/**",
                        "migrations/[0-9-]*.sql", "x/[0-9.]/**", "x/[a-z0-9-]/**", "x/[a-zA-Z0-9._-]/**", "x/[[:digit:]]/**", "x/[]a-z]/**", "app/[user-id]/**"):
            with self.assertRaises(rg.GateError, msg=pattern) as caught:
                rg.lines(config.parse(RULES.replace("- changed: [migrations/**]", f"- changed: ['{pattern}']")))
            self.assertIn("set of characters", str(caught.exception))
        for pattern, path in (("app/[id]/**", "app/[id]/page.tsx"), ("app/[...slug]/**", "app/[...slug]/p.tsx"), ("app/[[...all]]/**", "app/[[...all]]/p.tsx"),
                              ("notes/[draft] plan.md", "notes/[draft] plan.md"), ("a/[x_y]/**", "a/[x_y]/z"), ("src/arr[].ts", "src/arr[].ts"),
                              ("app/?user-id?/**", "app/[user-id]/page.tsx")):
            got = decide(changed(path), rules=RULES.replace("- changed: [migrations/**]", f"- changed: ['{pattern}']"))
            self.assertEqual(codes(got), ["changed.path"], pattern)                    # accepted, and holds the path it names
        got = decide(changed("migrations/001_add.sql"), rules=RULES.replace("- changed: [migrations/**]", "- changed: ['migrations/?*.sql']"))
        self.assertEqual(codes(got), ["changed.path"])

    def test_a_standard_the_gate_could_not_match_is_refused(self):
        for standard in ("./docs/REVIEW_STANDARD.md", "/docs/R.md", "docs//R.md", "'docs/R.md '", "[a, b]"):
            text = RULES.replace("standard: docs/REVIEW_STANDARD.md", f"standard: {standard}")
            with self.assertRaises(rg.GateError, msg=standard):
                rg.lines(config.parse(text))
            cfg = config.parse(text)
            line = rg.lines(config.parse(RULES))[0]
            self.assertEqual(codes(rg.decide(line, cfg, facts(changed("api/x.py"), changed("docs/REVIEW_STANDARD.md")))), ["gate.failed"])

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

    def test_a_path_that_holds_unless_its_file_was_only_taken_away(self):
        rules = RULES.replace("- changed: [migrations/**]", "- changed_unless_removed: [migrations/**]")
        gone = {"filename": "migrations/3.sql", "status": "removed"}
        self.assertEqual(decide(gone, changed("api/x.py"), rules=rules)["outcome"], "release")          # the tidy-up after a release
        for file in (changed("migrations/3.sql"), {"filename": "migrations/3.sql", "status": "added"},
                     {"filename": "migrations/4.sql", "status": "renamed", "previous_filename": "migrations/3.sql"},
                     {"filename": "old/3.sql", "status": "renamed", "previous_filename": "migrations/3.sql"}):
            got = decide(file, changed("api/x.py"), rules=rules)
            self.assertEqual((got["outcome"], codes(got)), ("hold", ["changed.path"]), file)
        # The plain rule still holds for a removal, and the new one needs paths.
        self.assertEqual(codes(decide(gone, changed("api/x.py"))), ["changed.path"])
        with self.assertRaises(rg.GateError):
            rg.lines(config.parse(RULES.replace("- changed: [migrations/**]", "- changed_unless_removed: []")))

    def test_the_rules_that_judge_always_hold_whatever_hold_when_says(self):
        bare = RULES.split("          hold_when:")[0] + "      - shipping\n"
        judged = bare.replace("    skip_when_only:", "    judge: {run: ci/judge.py, with: [ci/rules.py]}\n    skip_when_only:")
        for name in ("factory.yml", "docs/REVIEW_STANDARD.md", "ci/judge.py", "ci/rules.py"):
            for form in (changed(name), changed("api/moved.py", status="renamed", previous_filename=name)):
                got = decide(form, changed("api/x.py"), rules=judged, tier={"review": "code", "reasons": []})
                self.assertEqual((got["outcome"], codes(got)), ("hold", ["changed.rules"]), name)
                self.assertEqual(codes(decide(form, changed("api/x.py"), rules=bare.replace("docs/REVIEW_STANDARD.md", name) if name.startswith("docs/") else bare))[:1],
                                 ["changed.rules"] if name in ("factory.yml", "docs/REVIEW_STANDARD.md") else ["rules.passed"], name)       # with no judge named
        self.assertEqual(decide(changed("api/x.py"), tier={"review": "code", "reasons": []}, rules=judged)["outcome"], "release")

    def test_a_line_with_no_gate_holds_everything(self):
        cfg = config.parse(RULES)
        got = rg.decide(rg.lines(cfg)[1], cfg, facts(changed("site/a.py")))
        self.assertEqual((got["outcome"], codes(got)), ("hold", ["gate.none"]))

    def test_a_level_of_risk_that_cannot_be_placed_holds(self):
        f = changed("api/billing/charge.py")
        failed = {"review": "high", "areas": ["judge failed"], "reasons": [{"area": "judge failed", "file": "(pull request)", "rule": "x", "why": "y"}], "code": []}
        for tier, code in ((failed, "risk.high"), ({"review": "high", "reasons": []}, "risk.high"),
                           ({"review": "high", "reasons": [{"area": "auth", "file": ""}]}, "risk.high"),
                           ({"review": "high", "reasons": [{"area": "auth", "file": "./api/billing/charge.py"}]}, "risk.high"),
                           ({"review": "high", "reasons": [{"area": "auth"}]}, "risk.unknown"), ({"review": "high", "reasons": [{"area": "auth", "file": ["a"]}]}, "risk.unknown"),
                           ({"review": "high", "reasons": [{"area": "", "file": "api/x.py"}]}, "risk.unknown"), ({"review": "HIGH", "reasons": []}, "risk.unknown"),
                           ({"reasons": []}, "risk.unknown"), ({"review": "high", "reasons": ["auth"]}, "risk.unknown")):
            got = decide(f, tier=tier)
            self.assertEqual((got["outcome"], codes(got)), ("hold", [code]), tier)

    def test_a_changed_file_whose_name_is_not_a_plain_path_holds(self):
        good = changed("api/x.py")
        for bad in ({"filename": "api/x.py", "status": "renamed"}, {"filename": "api/x.py", "status": "renamed", "previous_filename": ""},
                    {"filename": "api/x.py", "previous_filename": []}, {"filename": "api/x.py", "previous_filename": 7}, {"filename": 3, "previous_filename": "api/x.py"},
                    {"filename": ["api/x.py"]}, changed("api/../migrations/3.sql"), changed("./migrations/3.sql"), changed("/migrations/3.sql"),
                    changed("migrations\\3.sql"), changed("./factory.yml"), changed('"migrations/3.sql"'), changed("migrations/3.sql "), changed("api//x.py"),
                    changed("api/x.py\n"), changed("api/x.py/"), changed(""), None, "api/x.py"):
            got = decide(good, bad)
            self.assertEqual((got["outcome"], codes(got)), ("hold", ["changes.unknown"]), bad)

    def test_a_file_named_like_the_words_for_the_whole_change_cannot_place_a_failed_judge(self):
        from factory import judge
        bare = RULES.split("          hold_when:")[0] + "      - shipping\n"
        failed = {"review": "high", "reasons": [{"area": judge.FAILED_AREA, "file": judge.WHOLE_CHANGE}]}
        cut = "notes/" + "a" * (judge.LIMITS["file"] - 7) + "…"
        self.assertEqual(len(cut), judge.LIMITS["file"])
        for rules in (RULES, bare):
            for extra in (changed(judge.WHOLE_CHANGE, status="added"), changed("notes.txt", status="renamed", previous_filename=judge.WHOLE_CHANGE),
                          changed(judge.WHOLE_CHANGE, status="removed"), changed(cut)):
                got = decide(changed("api/billing/charge.py"), extra, tier=failed, rules=rules)
                self.assertEqual((got["outcome"], codes(got)), ("hold", ["changes.unknown"]), extra)
            self.assertEqual(decide(changed("api/x.py"), changed("docs/(pull request)"), tier={"review": "code", "reasons": []}, rules=rules)["outcome"], "release")
        self.assertEqual(judge.LIMITS["file"], 300)

    def test_with_a_judge_named_the_lists_do_not_stand_in_for_its_answer(self):
        judged = RULES.replace("    skip_when_only:", "    judge: {run: ci/judge.py}\n    skip_when_only:")
        self.assertEqual(codes(decide(changed("api/x.py"), rules=judged)), ["risk.unknown"])
        self.assertEqual(decide(changed("api/x.py"), rules=judged, tier={"review": "code", "reasons": []})["outcome"], "release")
        bare = judged.split("          hold_when:")[0] + "      - shipping\n"
        self.assertEqual(codes(decide(changed("api/x.py"), rules=bare)), ["risk.unknown"])        # on every gate: a failed judge must not go unseen

    def test_a_status_that_is_not_one_of_githubs_holds(self):
        for status in ("Renamed", "RENAMED", "renamed ", "rename", "R100", "moved", ["renamed"], 7, True, None):
            got = decide({"filename": "api/x.py", "status": status})
            self.assertEqual(codes(got), ["changes.unknown"], status)
        self.assertEqual(codes(decide({"filename": "api/x.py"})), ["changes.unknown"])
        for status in rg.STATUSES:
            self.assertEqual(decide({"filename": "api/x.py", "status": status, "previous_filename": "api/w.py"})["outcome"], "release", status)

    def test_a_name_a_judges_reason_could_not_carry_whole_holds(self):
        for name in ("api/" + "a" * 300 + ".py", "api/a\u200b/pay.py", "api/a  b.py", "api/a\u2028b.py", "api/a\x85b.py"):
            self.assertEqual(codes(decide(changed("api/x.py"), changed(name))), ["changes.unknown"], ascii(name))
        self.assertEqual(decide(changed("api/a b/\u00e9t\u00e9 .py"), changed(".github/x"))["outcome"], "release")       # ordinary odd names are fine

    def test_a_failed_judge_holds_a_gate_whose_rules_do_not_mention_risk(self):
        bare = RULES.split("          hold_when:")[0] + "      - shipping\n"
        failed = {"review": "high", "reasons": [{"area": "judge failed", "file": "(pull request)"}]}
        self.assertEqual(codes(decide(changed("api/x.py"), tier=failed, rules=bare)), ["risk.high"])
        self.assertEqual(codes(decide(changed("api/x.py"), tier={"review": "high", "reasons": []}, rules=bare)), ["risk.high"])
        placed = {"review": "high", "reasons": [{"area": "auth", "file": "api/x.py"}]}
        self.assertEqual(decide(changed("api/x.py"), tier=placed, rules=bare)["outcome"], "release")       # placed, and this gate has no risk rule

    def test_things_that_only_claim_to_equal_the_right_value_hold(self):
        class Anything(str):
            def __eq__(self, other):
                return True
            __hash__ = str.__hash__
        f = changed("api/x.py")
        self.assertFalse(decide(f, event=Anything("x"))["release"])
        self.assertFalse(decide(f, last=Anything(LAST))["release"])
        self.assertFalse(decide(f, open_actions=[Anything("x")])["release"])
        self.assertFalse(decide({"filename": Anything("api/x.py"), "status": "modified"})["release"])
        cfg, line = setup()
        self.assertEqual(codes(rg.decide(line, {}, facts(f))), ["gate.failed"])                       # settings not from config.parse

    def test_it_never_raises(self):
        cfg, line = setup()
        for broken in ({}, {"gate": {}}, {"gate": {"unattended": True}, "feeds": None}, None, 3):
            got = rg.decide(broken, cfg, facts(changed("api/x.py")))
            self.assertEqual((got["outcome"], got["release"], codes(got)), ("hold", False, ["gate.failed"]), broken)
        self.assertEqual(codes(rg.decide(line, None, facts(changed("api/x.py")))), ["gate.failed"])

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
        tiers = [None, None, None, {"review": "high", "reasons": []}, {"review": "high", "reasons": [{"area": "x", "file": "(pull request)"}]}, {"reasons": 1}, "high"]
        odd = [{"filename": "api/x.py", "status": "renamed"}, changed("./api/x.py"), {"filename": 3}, changed("api/../migrations/1.sql"),
               {"filename": "api/x.py", "status": "Renamed"}, {"filename": "api/x.py"}, changed("api/x  y.py")]
        for _ in range(4000):
            picked = rng.sample(pool, rng.randint(0, 5))
            files = [changed(n) if rng.random() < .7 else changed(rng.choice(pool), status="renamed", previous_filename=n) for n in picked]
            over = {k: rng.choice(v) for k, v in (("switched_off", [False, False, False, True, None]), ("last", [LAST, LAST, LAST, None, "x"]),
                                                    ("last_is_ancestor", [True, True, True, False, None]), ("truncated", [False, False, False, True]),
                                                    ("open_actions", [[], [], ["release-failed"], None, ["other"]]))}
            tier = rng.choice(tiers)
            strange = rng.random() < .1
            if strange:
                files.append(rng.choice(odd))
            got = decide(*files, tier=tier, **over)
            if tier is not None or strange:
                self.assertFalse(got["release"], (files, over, tier))
                continue
            touched = {n for f in files for n in rg.names(f)}
            known = over["switched_off"] is False and over["last"] == LAST and over["last_is_ancestor"] is True and over["truncated"] is False \
                and over["open_actions"] in ([], ["other"])
            if got["release"]:
                self.assertTrue(known and not (touched & risky), (files, over))
            if known and not (touched & risky):
                self.assertNotEqual(got["outcome"], "hold", (files, over))


if __name__ == "__main__":
    unittest.main()
