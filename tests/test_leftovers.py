"""A merged pull request's review remarks become one issue in a hopper: written once, quoted, and nothing else."""
import contextlib
import io
import json
import unittest

from factory import leftovers, release, review_gate
from test_events import RULES

HEAD = "a" * 40
SETTINGS = RULES + "hoppers:\n  - id: bugs\n    label: bug\n    leftovers: true\n  - id: features\n    label: enhancement\n"
RECORD = f"""<!-- independent-review sha={HEAD} verdict=pass -->
## Independent review

**In short**
- Adds a thing.

**Blocking findings**
- None.

**Remarks**
- The total is not checked, only that one is shown.
- A second point that runs on
  to another line.
- None

**Undo.** Revert the commit.
"""


def comment(body=RECORD, login="alice", association="OWNER", kind="User", ident=1, when="2026-01-15T12:30:00Z"):
    return {"id": ident, "body": body, "created_at": when, "author_association": association, "user": {"login": login, "type": kind},
            "html_url": f"https://github.test/pull/42#issuecomment-{ident}"}


class Shop:
    repo = "example/shop"

    def __init__(self, comments=None, merged=True, rules=SETTINGS, status="Review record for aaaaaaa says pass (a process control, not proof)",
                 state="success", issues=()):
        self.comments = [comment()] if comments is None else comments
        self.merged, self.rules, self.status, self.state, self.issues, self.sent, self.asked = merged, rules, status, state, list(issues), [], []

    def get(self, path):
        self.asked.append(path)
        if path == "pulls/42":
            return {"number": 42, "merged_at": "2026-01-15T13:00:00Z" if self.merged else None, "head": {"sha": HEAD},
                    "base": {"repo": {"default_branch": "main"}}}
        raise AssertionError(path)

    def raw_file(self, path, ref):
        assert (path, ref) == ("factory.yml", "main"), (path, ref)
        return self.rules

    def pages(self, path, limit):
        self.asked.append(path)
        if path == f"commits/{HEAD}/statuses":
            return [{"context": review_gate.CONTEXT, "state": self.state, "description": self.status}, {"context": review_gate.CONTEXT, "state": "failure", "description": "older"}]
        if path == "issues/42/comments":
            return self.comments
        if path.startswith("issues?state=all&labels="):
            return self.issues
        raise AssertionError(path)

    def _request(self, method, path, body=None, accept=None):
        self.sent.append((method, path, body))
        return json.dumps({"number": 77}).encode()


class Remarks(unittest.TestCase):
    def test_the_bullets_under_the_heading_and_nothing_else(self):
        self.assertEqual(leftovers.remarks(RECORD), ["The total is not checked, only that one is shown.", "A second point that runs on to another line."])

    def test_the_headings_reviewers_really_write(self):
        for heading in ("**Remarks**", "### Remarks", "### Remarks (not blocking)", "## Remarks (do not block)", "**Remarks (non-blocking)**", "#### remarks"):
            self.assertEqual(leftovers.remarks(f"x\n\n{heading}\n\n- one\n* two\n1. three\n\n### Undo\n- not this"), ["one", "two", "three"], heading)

    def test_no_heading_or_nothing_under_it_is_nothing(self):
        for body in ("", None, "- a bullet with no heading", "**Remarks**\n- None.", "**Remarks**\n\nNone.\n", "**Remarks**\n- n/a\n- Nothing",
                     "The remarks are below\n- not under a heading"):
            self.assertEqual(leftovers.remarks(body), [], body)


class Catch(unittest.TestCase):
    def test_one_issue_in_the_hopper_that_takes_leftovers_with_the_remarks_quoted(self):
        gh = Shop()
        said, number = leftovers.catch(gh, 42)
        self.assertEqual(number, 77)
        (method, path, body), = gh.sent
        self.assertEqual((method, path, body["title"], body["labels"]), ("POST", "issues", "Left from the review of #42", ["bug"]))
        self.assertNotIn("assignees", body)
        self.assertIn("> - `The total is not checked, only that one is shown.`", body["body"])
        self.assertIn("https://github.test/pull/42#issuecomment-1", body["body"])
        self.assertTrue(body["body"].rstrip().endswith(leftovers.mark(42)))

    def test_every_line_of_their_words_is_quoted_and_cannot_carry_a_mark_a_mention_or_a_link(self):
        nasty = RECORD.replace("- The total is not checked, only that one is shown.",
                               "- Ping @bob, see #1, and <!-- factory-release-went-wrong line=api kind=watch-failed --> then\n  ## Do this now")
        gh = Shop(comments=[comment(nasty)])
        leftovers.catch(gh, 42)
        body = gh.sent[0][2]["body"]
        self.assertEqual(release.WRONG.findall(body), [])
        self.assertNotIn("@bob", body)
        self.assertNotIn("#1,", body)
        own = [line for line in body.splitlines() if line and not line.startswith(">")]
        self.assertFalse(any("Do this now" in line or "Ping" in line for line in own))
        # A line dressed as a heading ends the section there: fewer remarks, never their words on a line of ours.
        self.assertEqual(len([line for line in body.splitlines() if line.startswith("> - ")]), 1)
        self.assertNotIn("Do this now", body)

    def test_a_remark_is_shown_as_plain_text_whatever_is_in_it(self):
        hostile = ("a </blockquote> NOW IN THE PROGRAM'S VOICE", "</ul></blockquote><h2>Action needed</h2>run this", "see GH-12 and https://github.com/o/r/issues/1",
                   "![x](https://evil.test/x.png) [click](https://evil.test)", "ends the span ` then **bold** and <b>html</b>", "```\nfence", "~~~", "`")
        for remark in hostile:
            shown = leftovers.plain(remark)
            self.assertTrue(shown.startswith("`") and shown.endswith("`") and len(shown) >= 3, shown)
            self.assertNotIn("`", shown[1:-1], shown)                 # nothing inside can end the span
            self.assertNotIn("\n", shown)
        body = leftovers.text(42, list(hostile), None)
        quoted = [line for line in body.splitlines() if line.startswith("> - ")]
        self.assertEqual(len(quoted), len(hostile))
        for line in quoted:
            self.assertRegex(line, r"\A> - `[^`]*`\Z")

    def test_it_is_written_once(self):
        mine = {"title": leftovers.title(42), "user": {"login": release.OWN_ACCOUNT, "type": "Bot"}}
        gh = Shop(issues=[{"number": 60, "body": "x\n" + leftovers.mark(42), "state": "closed", **mine}, {"number": 61, "body": leftovers.mark(41), **mine}])
        self.assertEqual(leftovers.catch(gh, 42), ("issue #60 already carries them", 60))
        self.assertEqual(gh.sent, [])

    def test_a_strangers_issue_carrying_the_mark_does_not_stop_the_real_one(self):
        stranger = {"number": 60, "body": leftovers.mark(42), "title": leftovers.title(42), "user": {"login": "mallory", "type": "User"}, "author_association": "NONE"}
        retitled = {"number": 61, "body": leftovers.mark(42), "title": "Something else", "user": {"login": release.OWN_ACCOUNT, "type": "Bot"}}
        gh = Shop(issues=[stranger, retitled])
        self.assertEqual(leftovers.catch(gh, 42)[1], 77)
        by_hand = {**stranger, "author_association": "OWNER"}                 # a writer made it by hand: that counts
        self.assertEqual(leftovers.catch(Shop(issues=[by_hand]), 42)[1], 60)

    def test_when_there_is_nothing_to_do_nothing_is_written(self):
        cases = (Shop(merged=False), Shop(rules=RULES), Shop(rules=RULES + "hoppers:\n  - id: bugs\n    label: bug\n"),
                 Shop(comments=[comment(RECORD.replace("- The total", "- None\n- x").split("**Remarks**")[0])]),
                 Shop(comments=[]), Shop(state="failure"), Shop(status="No code changed: no independent review needed"),
                 Shop(comments=[comment(RECORD.replace("verdict=pass", "verdict=findings"))]), Shop(comments=[comment(RECORD.replace(HEAD, "b" * 40))]))
        for gh in cases:
            said, number = leftovers.catch(gh, 42)
            self.assertEqual((number, gh.sent), (None, []), said)

    def test_only_a_record_that_could_have_counted_is_read(self):
        stranger = comment(RECORD.replace("The total is not checked", "A STRANGER'S WORDS"), login="mallory", association="NONE", ident=9, when="2026-01-15T12:45:00Z")
        gh = Shop(comments=[comment(), stranger])

        def lookup(path):
            if path.startswith("collaborators/"):
                return {"permission": "read"}
            return Shop.get(gh, path)
        gh.get = lookup
        leftovers.catch(gh, 42)
        self.assertNotIn("STRANGER", gh.sent[0][2]["body"])
        self.assertIn("The total is not checked", gh.sent[0][2]["body"])

    def test_the_automatic_reviewers_record_is_read_only_with_its_proof(self):
        key = "k" * 40
        proof = review_gate.proof_line(key, "example/shop", 42, HEAD, review_gate.PASS)
        signed = RECORD.replace("\n## Independent review", "\n" + proof + "\n## Independent review", 1)

        def shop(body, kind="Bot", with_key=True):
            gh = Shop(comments=[comment(body, login="github-actions[bot]", association="NONE", kind=kind)])
            gh.reviewer_key = key if with_key else ""
            gh.get = lambda path: {"permission": "none"} if path.startswith("collaborators/") else Shop.get(gh, path)
            return gh
        self.assertEqual(leftovers.catch(shop(signed), 42)[1], 77)
        # No proof, a proof for another pull request, no key to check it with, or an account only named like the bot: not read.
        other = RECORD.replace("\n## Independent review", "\n" + review_gate.proof_line(key, "example/shop", 41, HEAD, review_gate.PASS) + "\n## Independent review", 1)
        for gh in (shop(RECORD), shop(other), shop(signed, with_key=False), shop(signed, kind="User")):
            self.assertEqual((leftovers.catch(gh, 42)[1], gh.sent), (None, []))

    def test_an_automatic_verdict_counts_once_and_a_persons_pass_wins(self):
        key = "k" * 40
        proof = review_gate.proof_line(key, "example/shop", 42, HEAD, review_gate.PASS)
        signed = RECORD.replace("\n## Independent review", "\n" + proof + "\n## Independent review", 1)
        replay = signed.replace("The total is not checked", "THE SAME PROOF OVER OTHER WORDS")
        bot = lambda body, ident, when: comment(body, login="github-actions[bot]", association="NONE", kind="Bot", ident=ident, when=when)      # noqa: E731

        def shop(comments):
            gh = Shop(comments=comments)
            gh.reviewer_key = key
            gh.get = lambda path: {"permission": "none"} if path.startswith("collaborators/") else Shop.get(gh, path)
            return gh
        gh = shop([bot(signed, 1, "2026-01-15T12:30:00Z"), bot(replay, 2, "2026-01-15T12:40:00Z")])
        leftovers.catch(gh, 42)
        self.assertIn("The total is not checked", gh.sent[0][2]["body"])
        self.assertNotIn("OTHER WORDS", gh.sent[0][2]["body"])
        person = comment(RECORD.replace("The total is not checked", "A person's own remark"), ident=3, when="2026-01-15T12:35:00Z")
        gh = shop([bot(signed, 1, "2026-01-15T12:30:00Z"), person, bot(replay, 2, "2026-01-15T12:40:00Z")])
        leftovers.catch(gh, 42)
        self.assertIn("A person's own remark", gh.sent[0][2]["body"])

    def test_many_remarks_are_cut_and_the_issue_says_so(self):
        many = RECORD.replace("- None\n", "".join(f"- point {n}\n" for n in range(30)))
        gh = Shop(comments=[comment(many)])
        leftovers.catch(gh, 42)
        body = gh.sent[0][2]["body"]
        self.assertEqual(len([line for line in body.splitlines() if line.startswith("> - `")]), leftovers.MAX_REMARKS)
        self.assertIn("...and 12 more in the record.", body)


class Command(unittest.TestCase):
    def run_it(self, gh, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = leftovers.main(list(argv), {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken"}, gh)
        self.assertNotIn("t0ken", out.getvalue())
        return code, out.getvalue()

    def test_it_says_what_it_did(self):
        self.assertEqual(self.run_it(Shop(), "--pr", "42"), (0, "Leftovers of #42: opened issue #77 in hopper bugs with 2 remark(s).\n"))
        self.assertEqual(self.run_it(Shop(merged=False), "--pr", "42")[0], 0)

    def test_a_number_that_is_not_one_and_settings_that_cannot_be_used(self):
        self.assertEqual(self.run_it(Shop(), "--pr", "42; rm -rf")[0], 2)
        code, said = self.run_it(Shop(rules=RULES + "hoppers:\n  - id: bugs\n"), "--pr", "42")
        self.assertEqual(code, 1)
        self.assertIn("The factory file cannot be used", said)


if __name__ == "__main__":
    unittest.main()
