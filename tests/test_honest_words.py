"""What a built change's pull request and Request page row say about it, after a real run on the trial project
(theaiengineers/factory-trial#126): the fixed words must not contradict a check that ran, a mended change is described
whole, and "I could not confirm the test passes" does not stand alone beside a check that passed."""
import hashlib
import pathlib
import subprocess
import unittest

from factory import builder, config, intake
from test_builder import ENV, NOW, BUG, Site, model, repo
from test_check_job import CHECKED, CFG, word

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULT = {"action": "build", "item": 125, "title": "Add feet_to_inches", "summary": ["Added feet_to_inches to units/length.py."],
          "untested": "I could not run the test suite, so I have not confirmed that the failing test now passes.", "patch": "p"}


def passed():
    return builder.check_words(CFG, builder.verdict(word("passed", "p"), "p"))


class TheFixedWords(unittest.TestCase):
    def test_a_check_that_ran_is_not_contradicted(self):
        for check in (passed(), builder.check_words(CFG, builder.verdict(word("failed", "p", "boom"), "p"))):
            body = builder.describe(RESULT, check=check)
            self.assertNotIn("It could not run the tests or the code", body)
            self.assertIn("The model itself ran nothing: the factory ran the project's own check on its work, and the result is below.", body)

    def test_where_no_check_ran_they_stay_as_they_were(self):
        for check in (None, builder.check_words(CFG, None), builder.check_words(config.parse(CHECKED.split("  check:")[0]), None)):
            self.assertIn("It could not run the tests or the code", builder.describe(RESULT, check=check))


class CouldNotCheck(unittest.TestCase):
    def test_followed_by_the_checks_result_in_the_same_breath(self):
        body = builder.describe(RESULT, check=passed())
        at = body.index("I have not confirmed that the failing test now passes.")
        self.assertTrue(body[at:].split("\n", 1)[1].startswith(builder.CHECKED_AFTER))
        self.assertEqual(intake.built_words(body)["unchecked"], RESULT["untested"])       # the page reads the model's words, and the check beside them
        failing = builder.describe(RESULT, check=builder.check_words(CFG, builder.verdict(word("failed", "p", "boom"), "p")))
        self.assertNotIn(builder.CHECKED_AFTER, failing)

    def test_the_request_page_says_it_too(self):
        page = (ROOT / "factory/app_page.html").read_text(encoding="utf-8")
        self.assertIn('r.built.check && r.built.check.verdict === "passed" ? " (The factory then ran the project\'s own check on this version, and it passed.)"', page)


class TheWholeChange(unittest.TestCase):
    def test_a_mended_change_keeps_what_the_first_attempt_did_and_adds_the_mend(self):
        gh, work = Site(issues=[BUG]), repo()
        first = builder.build(gh, ENV, work, CFG, now=NOW, call=model())
        plan = builder.check_plan(gh, CFG, first, work)
        subprocess.run(["git", "-C", work, "reset", "-q", "--hard"], check=True)
        mend = model({"built": True, "title": "Refuse text", "summary": ["feet_to_inches now raises a TypeError when it is given text."],
                      "untested": "I could not run the tests."}, edit=lambda w: (pathlib.Path(w) / "till.py").write_text("total = 3\n"))
        found = builder.again_after_check(gh, ENV, work, CFG, None, builder.check_result(first), plan,
                                          word("failed", first["patch"], "TypeError not raised"), 2, call=mend)
        self.assertEqual(found["summary"], [*first["summary"], "feet_to_inches now raises a TypeError when it is given text."])
        self.assertEqual(found["title"], first["title"])
        self.assertEqual(found["untested"], "I could not run the tests.")


if __name__ == "__main__":
    unittest.main()
