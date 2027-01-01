"""The one next step the page shows an admin of a project (docs/APP.md, "Your next step").

The page decides it from the factory's shape alone (what /describe makes of the project's factory file): the first
of four things the file does not have yet, in order, and nothing once it has them all. It is shown only to a person
GitHub says is an admin of the project, from the access the page already asks for, and it asks GitHub nothing more.
Each step is one sentence with one link, to a section of the public guide that is there.

Run under Node, the page's own step list is given shapes made from real factory files, through the app's own
parser and describer, so that what is tested is what the page sees."""
import json
import pathlib
import re
import shutil
import subprocess
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "site"))

from factory import app, config, describe  # noqa: E402
import markup  # noqa: E402

PAGE = app.PAGE.read_text(encoding="utf-8")
NODE = shutil.which("node")
STEPS = PAGE[PAGE.index("const GUIDE = "):PAGE.index("function nextStep()")]

REVIEW = """
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
"""
TESTS = """
  - station: testing
    uses: checks
    require: [tests]
"""
AUTOMATIC = """    automatic:
      account: github-actions[bot]
"""
STARTER_RISK = """
risk:
  - area: release tooling
    why: CHANGE builds and releases everything else, with credentials that can write to production
    paths: [.github/workflows/**]
"""
GUIDE_RISK = """
risk:
  - area: sign-in
    why: decides who is let in; a mistake lets the wrong person into an account
    paths: [src/auth/**]
"""
OWN_RISK = """  - area: Money
    why: moves money; a mistake charges real people
    paths: [billing/**]
"""
LINE = """
lines:
  - id: app
    feeds: [src/**]
    workflow: release.yml
    stations:
      - gate:
          unattended: false
"""


def shape(intake: str, rest: str = "") -> dict:
    text = "spec: factory/0.1\nfactory: example\nbuilding: example/shop\nbranch: main\nintake:" + intake + rest
    return describe.describe(config.parse(text), "example/shop")


def which(shapes: list[dict]) -> list:
    """The anchor of the step the page's own list picks for each shape, or None."""
    driver = ("const given = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n" + STEPS +
              "process.stdout.write(JSON.stringify(given.map(s => { const step = NEXT_STEPS.find(([missing]) => missing(s)); return step ? step[1] : null; })));")
    done = subprocess.run([NODE, "-e", driver], input=json.dumps(shapes), capture_output=True, text=True, timeout=60)
    if done.returncode:
        raise AssertionError(done.stderr[-2000:])
    return json.loads(done.stdout)


@unittest.skipUnless(NODE, "no node here to run the page's own functions")
class Decided(unittest.TestCase):
    def test_the_first_step_that_applies_in_order_and_none_once_all_are_there(self):
        cases = [
            (shape(REVIEW), "name-your-tests"),                                              # set up with a review station and nothing else
            (shape(TESTS + REVIEW), "turn-on-the-automatic-reviewer"),
            (shape(TESTS + REVIEW + AUTOMATIC), "name-what-needs-extra-care"),
            (shape(TESTS + REVIEW + AUTOMATIC, STARTER_RISK), "name-what-needs-extra-care"),  # the starter's example areas, not filled in, are not your own
            (shape(TESTS + REVIEW + AUTOMATIC, GUIDE_RISK), "name-a-release-line"),           # the guide's example, copied, clears the step
            (shape(TESTS + REVIEW + AUTOMATIC, STARTER_RISK + OWN_RISK), "name-a-release-line"),
            (shape(TESTS + REVIEW + AUTOMATIC, STARTER_RISK + OWN_RISK + LINE), None),       # all four: nothing at all
            (shape(REVIEW + AUTOMATIC, STARTER_RISK + OWN_RISK + LINE), "name-your-tests"),   # always the first missing, whatever else is there
            (shape(TESTS + REVIEW, LINE), "turn-on-the-automatic-reviewer"),
        ]
        self.assertEqual(which([c[0] for c in cases]), [c[1] for c in cases])

    def test_lines_that_could_not_be_read_are_not_called_missing(self):
        unread = dict(shape(TESTS + REVIEW + AUTOMATIC, "\nrisk:\n" + OWN_RISK), lines=[], lines_error="the lines could not be read")
        self.assertEqual(which([unread]), [None])


class Shown(unittest.TestCase):
    def test_only_to_an_admin_of_a_project_that_is_not_archived_and_from_what_is_already_asked(self):
        body = PAGE[PAGE.index("function nextStep()"):PAGE.index("\n}\n", PAGE.index("function nextStep()"))]
        self.assertIn('access && access.standing === "admin" && !access.archived', body)
        self.assertNotIn("api(", body)                                    # nothing more is asked
        self.assertNotIn("fetch(", body)
        self.assertNotIn("innerHTML", body)                               # words are set as text
        self.assertIn('box.replaceChildren(); box.hidden = true; return;', body)
        self.assertIn('<p id="next" class="next" hidden></p>', PAGE)
        self.assertIn('nextStep();\n}', PAGE)                             # decided once the access is known

    def test_each_step_is_one_short_link_to_a_section_of_the_guide_that_is_there(self):
        self.assertIn('const GUIDE = "https://openfactoryfloor.org/guides/app/#";', STEPS)
        guide = (ROOT / "docs" / "APP.md").read_text(encoding="utf-8")
        anchors = {markup.slug(h) for h in re.findall(r"^#{2,3} (.+)$", guide, re.M)}
        found = re.findall(r'\[s => .*?, "([a-z-]+)", "([^"]+)"\],', STEPS)
        self.assertEqual([f[0] for f in found], ["name-your-tests", "turn-on-the-automatic-reviewer", "name-what-needs-extra-care", "name-a-release-line"])
        for anchor, words in found:
            self.assertIn(anchor, anchors)
            sentence = "Next step: " + words                                # (0.150.0) the link alone
            self.assertNotIn("the floor", sentence)
            self.assertLessEqual(len(sentence), 45, sentence)

    @unittest.skipUnless(NODE, "no node here to run the page's own functions")
    def test_the_starter_files_areas_as_shipped_are_not_counted_and_the_guides_example_is(self):
        starter = describe.describe(config.parse((ROOT / "starter" / "factory.yml").read_text(encoding="utf-8")), "example/shop")
        self.assertTrue(starter["risk_areas"])
        self.assertTrue(all(a["why"].startswith("CHANGE ") for a in starter["risk_areas"]))
        self.assertEqual(which([dict(starter, front_door=[{"kind": "checks"}, {"kind": "review", "automatic_reviewer": True}])]), ["name-what-needs-extra-care"])
        guide = (ROOT / "docs" / "APP.md").read_text(encoding="utf-8")
        example = guide[guide.index("### Name what needs extra care"):guide.index("### Name a release line")]
        example = example[example.index("```yaml\n") + 8:example.index("```", example.index("```yaml\n") + 8)]
        self.assertEqual(which([shape(TESTS + REVIEW + AUTOMATIC, "\n" + example)]), ["name-a-release-line"])


class SignsInOnlyWhenAsked(unittest.TestCase):
    """The shipped page never sends the browser to a sign-in address by itself: the one place it goes to sign in is the
    "Sign in with GitHub" button, pressed. One other press goes to an address beside it: "Connect an agent", to
    /signin/agent, straight after the server took the press (`agents/start`). It signs nobody in, and does nothing
    without that press. Allowed by the owner on 31 December 2026, for that one use in that one place. Asked for in the review of 0.103.1 (the sign-in-off test compares the page
    with the page the current code serves, so this holds the page's own part), and tightened in the review of 0.104.0.

    It is a check of the page's text, and a check of text cannot be complete: a script can always reach the same thing
    by a way written that no list foresees (a name built from pieces, a property looked up by a computed key). What it
    holds: every mention of `location` in the page is one of the exact uses listed here (reading the address, reloading
    the page, the one `location.assign("/signin/start")` inside the button's click handler, and the one
    `location.assign("/signin/agent")` inside the Connect button's), so no assignment to
    `location` or to any part of it, and no `window.location` or `document.location`, can be added unseen; the page
    calls `.click(` nowhere and dispatches a synthetic click only in the two places it does today (opening a machine's
    window in the drawing); the button's id appears only in its markup, the line that shows it, its one listener and
    that listener's own lookup of it; and the page has no eval, no Function and no form. What it does not hold: what a
    future way of navigating, written around these, would do. The sign-in-off test still holds every answer the server
    gives."""

    LOCATION = {                                                    # every use of `location` the page has, exactly
        "location.hash.slice(1)": 1,
        "location.pathname + location.search": 2,                    # read, to put the address back without its #name
        'location.search || ""': 1,                                 # (0.160.22) read: back from adding a factory, ?added=
        "location.pathname + location.hash": 1,                      # read, to take that off the address
        "location.reload()": 6,
        'location.assign("/signin/start")': 1,
        'location.assign("/signin/agent")': 1,                       # "Connect an agent", pressed: CONNECT, below, to the letter
    }
    BUTTON = {
        '<button id="signin-go" type="button">': 1,
        'document.getElementById("signin-go").hidden = false;': 1,
        'document.getElementById("signin-go").addEventListener("click", async () => {': 1,
        'const go = document.getElementById("signin-go")': 1,
    }

    CONNECT = ('  pressed(go, async () => { await send("agents/start", {label: name.value.trim() || name.placeholder, all: true}); '
               'location.assign("/signin/agent"); }, said);\n')       # the whole of that button's press: the server's yes first, then there, and nothing between
    PRESSED = ('function pressed(b, does, said) {\n  b.type = "button";\n'      # and what runs it: a click on the button, and nothing else
               '  b.addEventListener("click", async () => { b.disabled = true; said.textContent = ""; try { await does(); } catch (e) { said.textContent = String(e.message || e); } b.disabled = false; });\n'
               '  return b;\n}\n')

    def test_the_page_goes_to_sign_in_only_from_the_button(self):
        self.assertEqual(len(re.findall(r"signin/", PAGE)), 2, re.findall(r".{60}signin/.{20}", PAGE))
        handler = PAGE[PAGE.index('document.getElementById("signin-go").addEventListener("click", async () => {'):]
        handler = handler[:handler.index("\n});\n")]
        self.assertIn('if (oneClick) { location.assign("/signin/start"); return; }', handler)

    def test_the_one_other_address_beside_it_is_the_connect_buttons_after_the_servers_yes(self):
        self.assertEqual((PAGE.count(self.CONNECT), PAGE.count(self.PRESSED), PAGE.count("function pressed(")), (1, 1, 1))
        drawn = PAGE[PAGE.index("function drawAgents("):]
        drawn = drawn[:drawn.index("\n}\n")]
        self.assertIn(self.CONNECT, drawn)
        self.assertIn(' go = el("button", "go", "Connect an agent");', drawn)
        self.assertEqual(len(re.findall(r"\bgo\b(?!\")", drawn)), 3, "made, given its press, and put on the page: no more")

    def test_every_use_of_location_is_one_of_the_known_ones(self):
        rest = PAGE
        for use, times in self.LOCATION.items():
            self.assertEqual(rest.count(use), times, use)
            rest = rest.replace(use, "")
        self.assertEqual(re.findall(r".{0,40}\blocation\b.{0,40}", rest), [])      # nothing else: no assignment to it or a part of it
        for never in ("window.location", "document.location", "self.location", "top.location", "parent.location", "globalThis",
                      "location.href", "location.replace(", "window.open(", "http-equiv", "<form", ".submit()", "requestSubmit", "github.com/login"):
            self.assertNotIn(never, PAGE, never)
        self.assertEqual(re.findall(r"\beval\s*\(|\bFunction\s*\(", PAGE), [])

    def test_no_button_is_pressed_by_the_page_itself(self):
        self.assertEqual(re.findall(r"\.click\s*\(", PAGE), [])
        self.assertEqual(PAGE.count('if (m) m.dispatchEvent(new MouseEvent("click"));'), 2)      # a machine's window in the drawing, opened from its key
        self.assertEqual(len(re.findall(r"dispatchEvent\s*\(", PAGE)), 2)
        for use, times in self.BUTTON.items():
            self.assertEqual(PAGE.count(use), times, use)
        self.assertEqual(PAGE.count("signin-go"), sum(self.BUTTON.values()))        # the button's id is used nowhere else


if __name__ == "__main__":
    unittest.main()
