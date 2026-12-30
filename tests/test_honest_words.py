"""What a built change's pull request and Request page row say about it, after a real run on the trial project
(theaiengineers/factory-trial#126), and its review: nothing that depends on a check outlives the version it was
about, a mended change is described whole with the mend set apart, and the factory's word is never mistaken for the
model's."""
import pathlib
import subprocess
import unittest

from factory import builder, intake
from test_builder import ENV, NOW, BUG, Site, model, repo
from test_check_job import CFG, word

ROOT = pathlib.Path(__file__).resolve().parent.parent
RESULT = {"action": "build", "item": 125, "title": "Add feet_to_inches", "summary": ["Added feet_to_inches to units/length.py."],
          "untested": "I could not run the test suite, so I have not confirmed that the failing test now passes.", "patch": "p"}


def block(verdict):
    return builder.check_words(CFG, None if verdict == "not run" else builder.verdict(word(verdict, "p", "boom"), "p"))


class Body:
    """A pull request whose description is replaced as new_check_block replaces it."""

    def __init__(self, body):
        self.body = body

    def get(self, path):
        return {"body": self.body}

    def _request(self, method, path, body=None):
        self.body = body["body"]
        return b"{}"


class NothingStale(unittest.TestCase):
    def test_the_opening_words_never_contradict_a_check(self):
        for verdict in ("passed", "failed", "not run"):
            body = builder.describe(RESULT, check=block(verdict))
            self.assertNotIn("It could not run the tests or the code", body)
            self.assertIn("The model itself ran no command: where the factory ran the project's own check on its work, that is said below, "
                          "for the version there now.", body)

    def test_every_history_of_versions_reads_true_of_the_version_there_now(self):
        for first, then in (("passed", "failed"), ("passed", "not run"), ("failed", "passed")):
            pr = Body(builder.describe(RESULT, check=block(first)))
            builder.new_check_block(pr, 126, block(then))
            said = pr.body
            self.assertEqual(said.count("<!-- factory-check "), 1, (first, then))
            self.assertEqual(builder.CHECKED_AFTER in said, then == "passed", (first, then))
            self.assertEqual("Its own check passed" in said, then == "passed", (first, then))
            self.assertEqual(intake.built_words(said)["check"]["verdict"], then, (first, then))
            self.assertEqual(intake.built_words(said)["unchecked"], RESULT["untested"])


class TheWholeChange(unittest.TestCase):
    def mended(self, first_summary, mend_summary):
        gh, work = Site(issues=[BUG]), repo()
        first = builder.build(gh, ENV, work, CFG, now=NOW, call=model())
        first = {**first, "summary": first_summary}
        plan = builder.check_plan(gh, CFG, first, work)
        subprocess.run(["git", "-C", work, "reset", "-q", "--hard"], check=True)
        mend = model({"built": True, "title": "Refuse text", "summary": mend_summary, "untested": "I could not run the tests."},
                     edit=lambda w: (pathlib.Path(w) / "till.py").write_text("total = 3\n"))
        return first, builder.again_after_check(gh, ENV, work, CFG, None, builder.check_result(first), plan,
                                                word("failed", first["patch"], "TypeError not raised"), 2, call=mend)

    def test_the_first_attempt_is_kept_and_the_mend_set_apart(self):
        first, found = self.mended(["Added feet_to_inches to units/length.py."], ["feet_to_inches now raises a TypeError when it is given text."])
        self.assertEqual((found["summary"], found["mended"], found["title"]), (first["summary"], ["feet_to_inches now raises a TypeError when it is given text."], first["title"]))
        body = builder.describe(builder.check_result(found), check=block("passed"))
        self.assertLess(body.index("Added feet_to_inches"), body.index(builder.MENDED_SAID))
        self.assertLess(body.index(builder.MENDED_SAID), body.index("now raises a TypeError"))
        seen = intake.built_words(body)
        self.assertEqual((seen["did"], seen["mended"]), (first["summary"], ["feet_to_inches now raises a TypeError when it is given text."]))

    def test_when_the_cap_bites_the_mends_sentences_are_kept(self):
        _, found = self.mended([f"Earlier {n}." for n in range(10)], [f"Mend {n}." for n in range(4)])
        self.assertEqual(found["mended"], [f"Mend {n}." for n in range(4)])
        self.assertEqual(found["summary"], [f"Earlier {n}." for n in range(6)])


class OnThePage(unittest.TestCase):
    def test_the_factorys_word_is_a_line_of_its_own(self):
        page = (ROOT / "factory/app_page.html").read_text(encoding="utf-8")
        self.assertIn('add(row, el("p", "said", "The factory\'s own check of this version passed."))', page)
        self.assertNotIn('"It says it could not check: " + r.built.unchecked\n        +', page)


if __name__ == "__main__":
    unittest.main()
