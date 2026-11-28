import contextlib
import io
import json
import os
import pathlib
import tempfile
import unittest
import urllib.error
from unittest import mock

from factory import config, page
from test_events import A, RECORDED, RULES, FakeGitHub, pull, record
from test_events import status as gate_status

LINK = "https://github.test/example/shop/pull/12#issuecomment-77"
FINDINGS = f"Review of {A[:7]} has open findings: fix or answer them, then review again"
NASTY = '</script><script>alert(1)</script><!-- <img src=x onerror=alert(2)>   /*DATA*/ /*REVIEWS*/'


class Hub(FakeGitHub):
    def get(self, path):
        if path.startswith("issues/comments/"):
            self.asked.append(path)
            ident = int(path.rsplit("/", 1)[1])
            for comments in self.comments.values():
                for c in comments:
                    if c["id"] == ident:
                        return c
            raise urllib.error.HTTPError("u", 404, "gone", {}, io.BytesIO(b""))
        return super().get(path)


def sent_back(body=None, title="Add a thing"):
    comment = {**record(A, "findings", "2026-01-15T12:19:00Z", ident=77), "html_url": LINK}
    if body is not None:
        comment["body"] = body
    return Hub([pull(title=title)], statuses={A: [gate_status("2026-01-15T12:20:00Z", "failure", FINDINGS)]}, comments={12: [comment]})


def gather(gh):
    return page.gather(gh, config.parse(RULES), recorded=RECORDED)


def carried(text, name):
    start = text.index(f"const {name} = ") + len(f"const {name} = ")
    return json.JSONDecoder().raw_decode(text, start)[0]


class Gather(unittest.TestCase):
    def test_a_change_is_a_row_of_steps_with_the_reviews_own_summary(self):
        body = f"<!-- independent-review sha={A} verdict=findings -->\n**In short**\n- A customer could be charged twice.\n\n## Review\nwords"
        data, reviews = gather(sent_back(body))
        change = data["changes"][0]
        self.assertEqual((data["repo"], change["number"], change["title"], change["state"]), ("example/shop", 12, "Add a thing", "open"))
        self.assertEqual([s["k"] for s in change["steps"]], ["opened", "sent_back"])
        back = change["steps"][1]
        self.assertEqual((back["why"], back["rid"], back["link"], back["who"]), (["A customer could be charged twice."], "77", LINK, "alice"))
        self.assertEqual(reviews, {"77": body})

    def test_a_review_without_the_block_has_no_summary_and_a_deleted_one_no_text(self):
        data, reviews = gather(sent_back())
        self.assertEqual((data["changes"][0]["steps"][1]["why"], list(reviews)), ([], ["77"]))
        gone = sent_back()
        gone.get = lambda path: (_ for _ in ()).throw(urllib.error.HTTPError("u", 404, "gone", {}, io.BytesIO(b""))) \
            if path.startswith("issues/comments/") else FakeGitHub.get(gone, path)
        data, reviews = gather(gone)
        self.assertEqual((reviews, "rid" in data["changes"][0]["steps"][1]), ({}, False))

    def test_a_long_review_is_cut_and_says_so(self):
        data, reviews = gather(sent_back(f"<!-- independent-review sha={A} verdict=findings -->\n" + "x" * (page.MAX_REVIEW + 50)))
        self.assertTrue(reviews["77"].endswith("(The rest is on GitHub.)"))
        self.assertLess(len(reviews["77"]), page.MAX_REVIEW + 40)

    def test_a_link_that_is_not_https_is_left_off(self):
        gh = sent_back()
        gh.comments[12][0]["html_url"] = "javascript:alert(1)#issuecomment-77"
        gh.prs[12]["html_url"] = "javascript:alert(1)"
        data, _ = gather(gh)
        self.assertEqual((data["changes"][0]["url"], "link" in data["changes"][0]["steps"][1]), ("", False))
        gone = sent_back()                                   # ...also when the review itself has been deleted since
        gone.comments[12][0]["html_url"] = "javascript:alert(1)#issuecomment-77"
        events_only = page.steps(__import__("factory.events", fromlist=["x"]).export(gone, config.parse(RULES), recorded=RECORDED))
        self.assertNotIn("link", events_only[12]["steps"][1])
        self.assertEqual(page.TEMPLATE.read_text(encoding="utf-8").count(".href = "), 2)
        self.assertEqual(page.TEMPLATE.read_text(encoding="utf-8").count("if (web("), 2)


class Render(unittest.TestCase):
    def test_what_people_wrote_cannot_leave_the_data(self):
        data, reviews = gather(sent_back(f"<!-- independent-review sha={A} verdict=findings -->\n**In short**\n- {NASTY}\n{NASTY}", title=NASTY))
        text = page.render(data, reviews)
        template = page.TEMPLATE.read_text(encoding="utf-8")
        self.assertEqual(text.count("</script>"), template.count("</script>"))
        self.assertEqual(text.count("<script"), template.count("<script"))
        self.assertNotIn(" ", text)
        self.assertNotIn("<img", text)
        back = carried(text, "DATA")
        self.assertEqual(back[0]["changes"][0]["title"], " ".join(NASTY.split()))            # and it comes back whole
        self.assertIn(NASTY, carried(text, "reviews")["77"])

    def test_a_whole_document_or_a_fragment(self):
        data, reviews = gather(sent_back())
        whole, part = page.render(data, reviews), page.render(data, reviews, fragment=True)
        self.assertTrue(whole.startswith("<!doctype html>") and whole.rstrip().endswith("</html>"))
        self.assertIn(part, whole)
        self.assertFalse(part.startswith("<!doctype"))

    def test_the_template_sets_text_and_never_markup(self):
        template = page.TEMPLATE.read_text(encoding="utf-8")
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            self.assertNotIn(banned, template)
        self.assertEqual((template.count("/*DATA*/"), template.count("/*REVIEWS*/")), (1, 1))


class Main(unittest.TestCase):
    def run_main(self, gh, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        env = {"GITHUB_REPOSITORY": "example/shop", "GITHUB_TOKEN": "t0ken"} if env is None else env
        gh._request = lambda method, path, accept=None: RULES.encode()
        with mock.patch.dict(os.environ, env, clear=True), mock.patch("factory.review_gate.GitHub", return_value=gh), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = page.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_it_writes_the_file_and_says_what_is_in_it(self):
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "record.html"
            code, out, _ = self.run_main(sent_back(), "--out", str(target))
            self.assertEqual(code, 0)
            self.assertIn("1 changes, 1 reviews", out)
            self.assertIn("Factory Record", target.read_text(encoding="utf-8"))
            code, _, err = self.run_main(sent_back(), "--out", str(pathlib.Path(folder) / "no" / "such" / "x.html"))
            self.assertEqual(code, 1)
            self.assertIn("could not be written", err)

    def test_without_a_repository_or_token_it_says_what_to_set(self):
        code, _, err = self.run_main(sent_back(), "--out", "x.html", env={})
        self.assertEqual(code, 2)
        self.assertIn("GITHUB_REPOSITORY", err)
        self.assertNotIn("t0ken", err)


if __name__ == "__main__":
    unittest.main()
