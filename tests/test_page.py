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
import made_up_http as httperror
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
            raise httperror.HTTPError("u", 404, "gone", {}, io.BytesIO(b""))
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
        gone.get = lambda path: (_ for _ in ()).throw(httperror.HTTPError("u", 404, "gone", {}, io.BytesIO(b""))) \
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
        self.assertEqual(page.TEMPLATE.read_text(encoding="utf-8").count(".href = "), 3)
        self.assertEqual(page.TEMPLATE.read_text(encoding="utf-8").count("if (web("), 3)


    def test_a_status_link_is_never_a_link_unless_https_nor_taken_for_a_review(self):
        for link, kept in (("javascript:alert(1)", False), ("http://x.test/", False), ("//x.test", False), ("HTTPS://x.test", False),
                           ("https://ci.test/run#issuecomment-77", True)):
            said = {**gate_status("2026-01-15T12:20:00Z", "success", f"Review record for {A[:7]} says pass (a process control, not proof)"), "target_url": link}
            other = {**record(A, "pass", "2026-01-15T12:00:00Z", ident=77), "body": "an unrelated comment"}
            data, reviews = gather(Hub([pull()], statuses={A: [said]}, comments={13: [other]}))
            for forged in ("https://evil.test/pull/12#issuecomment-77", "https://github.test/pull/12#issuecomment-77",
                           "https://github.test/pull/13#issuecomment-77"):          # the last is the other record's true address
                # ...even when the link is written to look like a comment on this pull request, and even when the
                # comment it names is a real review record of another one.
                real = {**record(A, "findings", "2026-01-15T12:00:00Z", ident=77), "html_url": "https://github.test/pull/13#issuecomment-77"}
                again, texts = gather(Hub([pull()], statuses={A: [{**said, "target_url": forged}]}, comments={13: [real]}))
                step2 = [s for s in again["changes"][0]["steps"] if s["k"] == "passed"][0]
                self.assertEqual(("rid" in step2, texts), (False, {}), forged)
            odd = gather(Hub([pull()], statuses={A: [{**said, "target_url": "https://x.test/#issuecomment-\u0669\u0660"}]}))
            self.assertEqual(odd[1], {})
            step = [s for s in data["changes"][0]["steps"] if s["k"] == "passed"][0]
            self.assertEqual(("link" in step, "rid" in step, reviews), (kept, False, {}), link)

    def test_a_record_is_shown_only_for_its_own_commit_and_verdict_and_in_any_spacing_the_gate_reads(self):
        loose = f"<!--independent-review  sha={A.upper()}\tverdict=findings-->\n**In short**\n- Loose spacing."
        data, reviews = gather(sent_back(loose))
        self.assertEqual(data["changes"][0]["steps"][1].get("why"), ["Loose spacing."])
        for body in (f"<!-- independent-review sha={'b' * 40} verdict=findings -->\nfor another commit",
                     f"<!-- independent-review sha={A} verdict=pass -->\nthe other verdict", "no marker at all"):
            gh = sent_back()
            gh.get = lambda path, gh=gh, body=body: {**gh.comments[12][0], "body": body} if path.startswith("issues/comments/") else FakeGitHub.get(gh, path)
            data, reviews = gather(gh)
            self.assertEqual(("rid" in data["changes"][0]["steps"][1], reviews), (False, {}), body)
        self.assertNotIn("_sha", json.dumps(gather(sent_back())[0]))

    def test_a_hand_set_wait_is_not_folded_into_the_one_before(self):
        gh = Hub([pull()], statuses={A: [gate_status("2026-01-15T12:06:00Z", "failure", f"No independent review recorded for {A[:7]}"),
                                         gate_status("2026-01-15T12:08:00Z", "failure", "Somebody's own words", ident=2)]})
        kinds = [(s["k"], s.get("odd", False)) for s in gather(gh)[0]["changes"][0]["steps"]]
        self.assertEqual(len([k for k in kinds if k[1]]), 1, kinds)


class Render(unittest.TestCase):
    def test_half_a_character_pair_does_not_stop_the_page_being_written(self):
        data, reviews = gather(sent_back(f"<!-- independent-review sha={A} verdict=findings -->\nlone \ud800 half"))
        page.render(data, reviews).encode("utf-8")

    def test_the_sentence_follows_the_order_things_happened(self):
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        template = page.TEMPLATE.read_text(encoding="utf-8")
        script = template[template.index("function span("):template.index("function show(p) {")]
        step = lambda k, t: {"k": k, "t": f"2026-01-15T{t}:00Z"}                      # noqa: E731
        cases = [({"state": "open", "steps": [step("opened", "12:00"), step("passed", "12:10"), step("sent_back", "12:20")]}, "Passed review earlier, sent back once, still open: sent back and not yet answered."),
                 ({"state": "merged", "steps": [step("opened", "12:00"), step("sent_back", "12:10"), step("passed", "12:20"), step("merged", "13:00")]}, "Sent back once, then passed, accepted after 1 hour."),
                 ({"state": "open", "steps": [step("opened", "12:00"), step("passed", "12:10"), step("updated", "12:20")]}, "Passed review earlier, still open: a new version is waiting for review."),
                 ({"state": "merged", "steps": [step("opened", "12:00"), step("waiting", "12:01"), step("passed", "12:10"), step("updated", "12:20"), step("waiting", "12:21"), step("merged", "12:35")]},
                  "Passed review earlier, accepted after 35 min without a pass recorded on its last version."),
                 ({"state": "merged", "steps": [step("opened", "12:00"), step("no_review", "12:01"), step("updated", "12:20"), step("waiting", "12:21"), step("merged", "12:28")]},
                  "Accepted after 28 min without a pass recorded on its last version."),
                 ({"state": "merged", "steps": [step("opened", "12:00"), step("passed", "12:10"), step("error", "12:15"), step("merged", "12:21")]},
                  "Passed review earlier, accepted after 21 min without a pass recorded on its last version."),
                 ({"state": "merged", "steps": [step("opened", "12:00"), step("merged", "12:05")]}, "Accepted after 5 min with no review recorded."),
                 ({"state": "merged", "steps": [step("opened", "12:00"), step("no_review", "12:01"), step("merged", "12:05")]}, "No review needed, accepted after 5 min."),
                 ({"state": "merged", "steps": []}, "Nothing recorded yet.")]
        done = subprocess.run(["node", "-e", script + "\nconsole.log(JSON.stringify(" + json.dumps([c for c, _ in cases]) + ".map(sentence)))"],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(json.loads(done.stdout or "null"), [want for _, want in cases], done.stderr[:300])

    def test_what_people_wrote_cannot_leave_the_data(self):
        data, reviews = gather(sent_back(f"<!-- independent-review sha={A} verdict=findings -->\n**In short**\n- {NASTY}\n{NASTY}", title=NASTY))
        text = page.render(data, reviews)
        template = page.TEMPLATE.read_text(encoding="utf-8")
        self.assertEqual(text.count("</script>"), template.count("</script>"))
        self.assertEqual(text.count("<script"), template.count("<script"))
        self.assertTrue(text[text.index("const DATA"):text.index("const WORDS")].isascii())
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
            self.assertIn("Open Factory Floor record", target.read_text(encoding="utf-8"))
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
