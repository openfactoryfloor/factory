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
    why: builds and releases everything else
    paths: [.github/workflows/**]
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
            (shape(TESTS + REVIEW + AUTOMATIC, STARTER_RISK), "name-what-needs-extra-care"),  # the starter's example areas are not your own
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

    def test_each_step_is_one_sentence_with_one_link_to_a_section_of_the_guide_that_is_there(self):
        self.assertIn('const GUIDE = "https://openfactoryfloor.org/guides/app/#";', STEPS)
        guide = (ROOT / "docs" / "APP.md").read_text(encoding="utf-8")
        anchors = {markup.slug(h) for h in re.findall(r"^#{2,3} (.+)$", guide, re.M)}
        found = re.findall(r'\[s => .*?, "([a-z-]+)", "([^"]+)", "([^"]+)"\],', STEPS)
        self.assertEqual([f[0] for f in found], ["name-your-tests", "turn-on-the-automatic-reviewer", "name-what-needs-extra-care", "name-a-release-line"])
        for anchor, words, after in found:
            self.assertIn(anchor, anchors)
            sentence = "Next step: " + words + after
            self.assertEqual(sentence.count("."), 1, sentence)
            self.assertTrue(sentence.endswith("."), sentence)
            self.assertNotIn("the floor", sentence)
            self.assertLessEqual(len(sentence), 100, sentence)

    def test_the_starter_areas_the_page_knows_are_the_starter_files(self):
        starter = config.parse((ROOT / "starter" / "factory.yml").read_text(encoding="utf-8"))
        known = json.loads(re.search(r"const STARTER_RISK = (\[[^\]]*\]);", STEPS).group(1))
        self.assertEqual(known, [a["area"] for a in starter["risk"]])


class SignsInOnlyWhenAsked(unittest.TestCase):
    """The shipped page never sends the browser to a sign-in address by itself: the one place it goes there is the
    "Sign in with GitHub" button, pressed. (Asked for in the review of 0.103.1: the sign-in-off test compares the
    page with the page the current code serves, so this holds the page's own part.)"""

    def test_the_page_goes_to_sign_in_only_from_the_button(self):
        self.assertEqual(len(re.findall(r"signin/", PAGE)), 1, re.findall(r".{60}signin/.{20}", PAGE))
        handler = PAGE[PAGE.index('document.getElementById("signin-go").addEventListener("click", async () => {'):]
        handler = handler[:handler.index("\n});\n")]
        self.assertIn('if (oneClick) { location.assign("/signin/start"); return; }', handler)
        for going in ("location.href =", "location.href=", "location.replace(", "window.open(", "http-equiv", "<form", ".submit()", "github.com/login"):
            self.assertNotIn(going, PAGE, going)
        self.assertEqual(PAGE.count("location.assign("), 1)


if __name__ == "__main__":
    unittest.main()
