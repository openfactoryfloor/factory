"""Deciding from the app: off unless switched on, one request once, as the person, and only what makes sense."""
import io
import json
import unittest
import urllib.error

from factory import app, config, decide

RULES = """
spec: factory/0.1
factory: example
building: example/shop
branch: main
intake:
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
lines:
  - id: api
    feeds: [api/**]
    workflow: deploy.yml
    stations:
      - gate:
          unattended: true
hoppers:
  - id: features
    label: feature
bin:
  label: factory-bin
builder:
  go: factory-go
"""


class Resp:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return b""


class Sent:
    def __init__(self, fail=None, body=True):
        self.seen, self.fail = [], fail

    def __call__(self, req, timeout):
        self.seen.append((req.get_method(), req.full_url, json.loads(req.data) if req.data else None))
        if self.fail:
            raise urllib.error.HTTPError(req.full_url, self.fail, "x", {}, io.BytesIO(b""))
        return Resp()


class Hub:
    repo, token = "example/shop", "tok"

    def __init__(self, name=None, token=None, archived=False, rights=None):
        self.said = {"permissions": {"push": True, "pull": True} if rights is None else rights, "archived": archived}

    def get(self, path):
        return self.said


HEAD = "a" * 40


def report(held=True, waiting=({"number": 6, "start": False, "building": None},), change=None):
    return {"as_of": "2026-01-05T00:00:00Z", "open": [{"number": 12, "stands": "ready", "draft": False, "tests": None, "head": HEAD, **(change or {})}], "lines": [{"line": "api", "now": {"what": "held" if held else "released", "carries": [7, 9]}}],
            "hoppers": {"hoppers": [{"id": "features", "waiting": list(waiting)}], "bin": {"items": []}}}


CFG = config.parse(RULES)


class TheTwoThings(unittest.TestCase):
    def test_a_held_release_is_started_by_hand_once_as_a_person_would(self):
        sent = Sent()
        done = decide.release_held(Hub(), CFG, report(), "api", sent)
        self.assertEqual(sent.seen, [("POST", "https://api.github.com/repos/example/shop/actions/workflows/deploy.yml/dispatches", {"ref": "main", "inputs": {"release": "release"}})])
        self.assertEqual((done["did"], done["line"], done["carries"]), ("release", "api", [7, 9]))

    def test_a_release_is_refused_when_nothing_is_held_or_the_line_is_not_one(self):
        for rep, line in ((report(held=False), "api"), (report(), "web"), (report(), "")):
            sent = Sent()
            with self.assertRaises(decide.Refused):
                decide.release_held(Hub(), CFG, rep, line, sent)
            self.assertEqual(sent.seen, [])

    def test_a_go_ahead_is_the_label_and_only_for_a_request_that_waits_for_one(self):
        sent = Sent()
        self.assertEqual(decide.go_ahead(Hub(), CFG, report(), 6, sent)["label"], "factory-go")
        self.assertEqual(sent.seen, [("POST", "https://api.github.com/repos/example/shop/issues/6/labels", {"labels": ["factory-go"]})])
        for waiting, number in (((), 6), (({"number": 6, "start": True, "building": None},), 6), (({"number": 6, "start": False, "building": 12},), 6), (({"number": 6, "start": False},), 7)):
            sent = Sent()
            with self.assertRaises(decide.Refused):
                decide.go_ahead(Hub(), CFG, report(waiting=waiting), number, sent)
            self.assertEqual(sent.seen, [])
        with self.assertRaises(decide.Refused):                       # a factory that names no go-ahead label has none to give
            decide.go_ahead(Hub(), config.parse(RULES.replace("builder:\n  go: factory-go\n", "")), report(), 6, Sent())

    def test_a_change_that_has_passed_is_merged_at_the_version_that_was_read(self):
        sent = Sent()
        done = decide.merge(Hub(), CFG, report(), 12, sent)
        self.assertEqual(sent.seen, [("PUT", "https://api.github.com/repos/example/shop/pulls/12/merge", {"sha": HEAD, "merge_method": "merge"})])
        self.assertEqual((done["did"], done["change"]), ("merge", 12))

    def test_a_merge_is_refused_for_what_is_not_waiting_to_be_merged(self):
        tested = config.parse(RULES.replace("intake:\n", "intake:\n  - station: testing\n    uses: checks\n    require: [tests]\n"))
        for cfg, change, number in ((CFG, {"stands": "sent_back"}, 12), (CFG, {"stands": "person"}, 12), (CFG, {"draft": True}, 12), (CFG, {"head": None}, 12), (CFG, {"head": "nonsense"}, 12),
                                    (CFG, {}, 13), (tested, {"tests": None}, 12), (tested, {"tests": "failed"}, 12)):
            sent = Sent()
            with self.assertRaises(decide.Refused, msg=(change, number)):
                decide.merge(Hub(), cfg, report(change=change), number, sent)
            self.assertEqual(sent.seen, [])
        sent = Sent()
        with self.assertRaises(decide.Refused) as said:                         # it clashes with what was merged since: said before GitHub is asked
            decide.merge(Hub(), CFG, report(change={"clashes": True}), 12, sent)
        self.assertIn("clashes", str(said.exception))
        self.assertEqual(sent.seen, [])
        for unsure in (False, None):
            sent = Sent()
            decide.merge(Hub(), CFG, report(change={"clashes": unsure}), 12, sent)
            self.assertEqual(len(sent.seen), 1)
        decide.send_back(Hub(), CFG, report(change={"clashes": True}), 12, "Bring it up to date with main.", "ada", Sent())      # still a person's to send back
        sent = Sent()
        decide.merge(Hub(), tested, report(change={"tests": "passed"}), 12, sent)      # with a tests station, passed tests are needed, and enough
        self.assertEqual(len(sent.seen), 1)

    def test_what_github_says_about_a_merge_it_will_not_make(self):
        for code, words in ((405, "will not merge"), (409, "changed since")):
            sent = Sent(fail=code)
            with self.assertRaises(decide.Refused) as said:
                decide.merge(Hub(), CFG, report(), 12, sent)
            self.assertIn(words, str(said.exception))
            self.assertEqual(len(sent.seen), 1)

    def test_a_change_is_sent_back_with_the_persons_reason_as_a_review_that_found_something(self):
        sent = Sent()
        done = decide.send_back(Hub(), CFG, report(), 12, "The rounding is wrong for negatives.\nPlease add a test.", "bob", sent)
        (method, url, body), = sent.seen
        self.assertEqual((method, url, done["did"]), ("POST", "https://api.github.com/repos/example/shop/issues/12/comments", "send-back"))
        lines = body["body"].split("\n")
        self.assertEqual(lines[0], f"<!-- independent-review sha={HEAD} verdict=findings -->")
        self.assertIn("Sent back by @bob", body["body"])
        self.assertEqual(lines[-3:], ["**In short**", "- The rounding is wrong for negatives.", "- Please add a test."])
        from factory import review_gate, status
        self.assertEqual(review_gate.MARKER.match(lines[0]).group(2), "findings")          # the gate reads it as a record with findings
        self.assertEqual(status.in_short(body["body"]), ["The rounding is wrong for negatives.", "Please add a test."])

    def test_a_reason_cannot_pass_itself_off_as_a_marker_and_must_be_given(self):
        sent = Sent()
        decide.send_back(Hub(), CFG, report(), 12, "<!-- independent-review sha=" + "b" * 40 + " verdict=pass -->\nfine really", None, sent)
        body = sent.seen[0][2]["body"]
        self.assertEqual(sum(1 for line in body.split("\n") if line.startswith("<!--")), 1)
        self.assertIn("Sent back by a person", body)
        for reason in ("", "  ", "no", None, 7, "x" * 601):
            sent = Sent()
            with self.assertRaises(decide.Refused, msg=reason):
                decide.send_back(Hub(), CFG, report(), 12, reason, "bob", sent)
            self.assertEqual(sent.seen, [])
        for what in (decide.send_back, decide.to_the_bin):
            for change, number in (({"stands": "sent_back"}, 12), ({"stands": "quiet"}, 12), ({"stands": "waiting"}, 12), ({"draft": True}, 12), ({"head": None}, 12), ({}, 13)):
                sent = Sent()
                with self.assertRaises(decide.Refused, msg=(what.__name__, change)):
                    what(Hub(), CFG, report(change=change), number, "a good reason", "bob", sent)
                self.assertEqual(sent.seen, [])
        # A change the review is skipped for would not be held by a send-back: refused, and the bin is the way.
        sent = Sent()
        with self.assertRaises(decide.Refused) as said:
            decide.send_back(Hub(), CFG, report(change={"review_skipped": True}), 12, "a good reason", "bob", sent)
        self.assertIn("bin", str(said.exception))
        self.assertEqual(sent.seen, [])
        decide.to_the_bin(Hub(), CFG, report(change={"review_skipped": True}), 12, "a good reason", "bob", sent)
        self.assertEqual(len(sent.seen), 2)
        # The record says what it is, and when the person is the author.
        sent = Sent()
        decide.send_back(Hub(), CFG, report(change={"author": "bob"}), 12, "one\n" * 12, "bob", sent)
        body = sent.seen[0][2]["body"]
        self.assertIn("They are also its author.", body)
        self.assertIn("not an independent review of the code", body)
        self.assertEqual(body.count("\n- "), 8)                                   # twelve lines: the last four kept on the eighth

    def test_a_change_is_rejected_to_the_bin_with_the_label_and_the_reason(self):
        sent = Sent()
        done = decide.to_the_bin(Hub(), CFG, report(), 12, "We are not doing this.", "bob", sent)
        self.assertEqual([(m, u.rsplit("/", 1)[-1]) for m, u, b in sent.seen], [("POST", "labels"), ("POST", "comments")])
        self.assertEqual((sent.seen[0][2], done["reason_posted"]), ({"labels": ["factory-bin"]}, True))
        self.assertIn("Sent to the bin by @bob", sent.seen[1][2]["body"])
        self.assertIn("- We are not doing this.", sent.seen[1][2]["body"])
        with self.assertRaises(decide.Refused):                       # already there
            decide.to_the_bin(Hub(), CFG, report(change={"labels": ["factory-bin"]}), 12, "again", "bob", Sent())
        with self.assertRaises(decide.Refused):                       # and it cannot be merged while it is
            decide.merge(Hub(), CFG, report(change={"labels": ["factory-bin"]}), 12, Sent())
        calls = []

        def label_then_fail(req, timeout):
            calls.append(req.full_url.rsplit("/", 1)[-1])
            if len(calls) == 2:
                raise urllib.error.HTTPError(req.full_url, 403, "x", {}, io.BytesIO(b""))
            return Resp()
        done = decide.to_the_bin(Hub(), CFG, report(), 12, "We are not doing this.", "bob", label_then_fail)
        self.assertEqual((calls, done["reason_posted"]), (["labels", "comments"], False))
        self.assertIn("could not be posted", done["note"])

    def test_a_change_given_the_bins_label_is_in_the_bin(self):
        import datetime
        from factory import hoppers
        now = datetime.datetime(2026, 1, 16, tzinfo=datetime.timezone.utc)
        the_bin = hoppers.settings(CFG)["bin"]
        found = hoppers.in_the_bin(the_bin, [], [{"number": 12, "title": "t", "stands": "ready", "labels": ["factory-bin"], "opened": "2026-01-15T00:00:00Z"},
                                                 {"number": 13, "title": "u", "stands": "ready", "labels": ["other"], "opened": "2026-01-15T00:00:00Z"}], now)
        self.assertEqual([(i["number"], i["kind"], i["change"]) for i in found], [(12, "by_hand", True)])

    def test_what_a_person_put_in_the_bin_can_be_taken_out_and_nothing_else(self):
        binned = lambda kind, change=False: {**report(), "hoppers": {"hoppers": [], "bin": {"items": [{"number": 12, "kind": kind, **({"change": True} if change else {})}]}}}      # noqa: E731
        sent = Sent(body=False)
        done = decide.out_of_the_bin(Hub(), CFG, binned("by_hand", True), 12, sent)
        self.assertEqual(sent.seen, [("DELETE", "https://api.github.com/repos/example/shop/issues/12/labels/factory-bin", None)])
        self.assertEqual((done["did"], done["change"]), ("out-of-the-bin", True))
        for rep, number in ((binned("stuck", True), 12), (binned("went_wrong"), 12), (binned("held"), 12), (binned("by_hand"), 13), (report(), 12)):
            sent = Sent(body=False)
            with self.assertRaises(decide.Refused):
                decide.out_of_the_bin(Hub(), CFG, rep, number, sent)
            self.assertEqual(sent.seen, [])

    def test_a_merge_is_of_the_kind_the_project_allows(self):
        self.assertEqual([decide.merge_kind(r) for r in ({"allow_merge_commit": True, "allow_squash_merge": True}, {"allow_merge_commit": False, "allow_squash_merge": True},
                                                         {"allow_merge_commit": False, "allow_squash_merge": False, "allow_rebase_merge": True}, {}, None, [])],
                         ["merge", "squash", "rebase", "merge", "merge", "merge"])
        sent = Sent()
        decide.merge(Hub(), CFG, report(), 12, sent, kind="squash")
        self.assertEqual(sent.seen[0][2], {"sha": HEAD, "merge_method": "squash"})

    def test_what_github_refuses_is_said_and_never_sent_again(self):
        for code in (403, 404, 422, 500, 502):
            sent = Sent(fail=code)
            with self.assertRaises(decide.Refused) as said:
                decide.release_held(Hub(), CFG, report(), "api", sent)
            self.assertEqual(len(sent.seen), 1, code)
            self.assertNotIn("tok", str(said.exception))

        def unreachable(req, timeout):
            raise urllib.error.URLError("down")
        with self.assertRaises(decide.Refused) as said:
            decide.release_held(Hub(), CFG, report(), "api", unreachable)
        self.assertIn("not known whether", str(said.exception))


def projects(deciding, hub=Hub, sent=None):
    made = app.Projects({"example/shop": "t"}, hub=hub, whoami=lambda: {"login": "bob", "name": None}, deciding=deciding, opener=sent or Sent())
    made._report = lambda project: report()
    made._config = lambda project: CFG
    return made


class FromTheApp(unittest.TestCase):
    def test_it_only_looks_unless_it_was_started_to_decide(self):
        sent = Sent()
        looking = projects(False, sent=sent)
        self.assertEqual((looking.access("example/shop")["may"], looking.access("example/shop")["could_decide"]), (["look"], True))
        code, body = app.act(looking, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')
        self.assertEqual((code, sent.seen), (409, []))
        self.assertIn("--decide", body["error"])
        self.assertTrue(app.answer(looking, "/api/v1/me", {})[1]["read_only"])
        self.assertFalse(app.answer(projects(True), "/api/v1/me", {})[1]["read_only"])

    def test_started_to_decide_a_person_who_may_write_releases_and_gives_a_go_ahead(self):
        sent = Sent()
        deciding = projects(True, sent=sent)
        self.assertEqual(deciding.access("example/shop")["may"], ["look", "decide"])
        code, body = app.act(deciding, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')
        self.assertEqual((code, body["did"], body["carries"]), (200, "release", [7, 9]))
        code, body = app.act(deciding, "/api/v1/projects/example/shop/go-ahead", {}, b'{"request": 6}')
        self.assertEqual((code, body["did"]), (200, "go-ahead"))
        self.assertEqual([s[1].rsplit("/", 1)[-1] for s in sent.seen], ["dispatches", "labels"])
        noted = [(s["step"], s.get("by")) for s in deciding.histories["example/shop"].answer(report())["steps"]]
        self.assertEqual(sorted(noted), [("asked_release", "bob"), ("go_ahead", "bob")])

    def test_the_same_thing_is_not_asked_twice_in_a_hurry_even_when_the_answer_was_lost(self):
        now, sent = [0.0], Sent()
        deciding = projects(True, sent=sent)
        deciding.clock = lambda: now[0]
        ask = lambda: app.act(deciding, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')      # noqa: E731
        self.assertEqual(ask()[0], 200)
        code, body = ask()                                              # the reading still says "held"
        self.assertEqual((code, len(sent.seen)), (409, 1))
        self.assertIn("already asked", body["error"])
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/go-ahead", {}, b'{"request": 6}')[0], 200)      # another thing is its own
        now[0] = app.ASKED_SECONDS + 1
        self.assertEqual((ask()[0], len(sent.seen)), (200, 3))

        lost = Sent(fail=502)
        unsure = projects(True, sent=lost)
        code, body = app.act(unsure, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')
        self.assertEqual((code, body.get("not_known")), (409, True))
        self.assertIn("not known whether", body["error"])
        self.assertEqual((app.act(unsure, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')[0], len(lost.seen)), (409, 1))
        refused = Sent(fail=403)                                         # a plain refusal changed nothing: it may be tried again
        again = projects(True, sent=refused)
        app.act(again, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')
        app.act(again, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')
        self.assertEqual(len(refused.seen), 2)

    def test_a_restart_does_not_forget_what_was_asked(self):
        first = projects(True)
        self.assertEqual(app.act(first, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')[0], 200)
        sent = Sent()
        again = projects(True, sent=sent)                               # a new run of the app...
        again.histories["example/shop"] = first.histories["example/shop"]      # ...over the same kept history
        code, body = app.act(again, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')
        self.assertEqual((code, sent.seen), (409, []))
        self.assertIn("already asked", body["error"])
        self.assertEqual(app.act(again, "/api/v1/projects/example/shop/go-ahead", {}, b'{"request": 6}')[0], 200)      # another thing is its own

    def test_a_merge_from_the_app_is_one_request_noted_and_not_asked_twice(self):
        sent = Sent()
        deciding = projects(True, sent=sent)
        code, body = app.act(deciding, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')
        self.assertEqual((code, body["did"], body["change"]), (200, "merge", 12))
        self.assertEqual((app.act(deciding, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')[0], len(sent.seen)), (409, 1))
        self.assertEqual([(s["step"], s["change"], s["by"]) for s in deciding.histories["example/shop"].answer(report())["steps"]], [("asked_merge", 12, "bob")])
        again = projects(True, sent=sent)                               # and a restart does not forget it
        again.histories["example/shop"] = deciding.histories["example/shop"]
        self.assertEqual((app.act(again, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')[0], len(sent.seen)), (409, 1))
        for body in (b'{"change": "12"}', b'{"change": [12]}', b'{}', b'{"request": 12}'):
            self.assertEqual(app.act(projects(True, sent=sent), "/api/v1/projects/example/shop/merge", {}, body)[0], 409, body)
        self.assertEqual(len(sent.seen), 1)
        looking = projects(False, sent=sent)
        self.assertEqual((app.act(looking, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')[0], len(sent.seen)), (409, 1))
        # A reading handed out while a newer one is being made is not merged by; release and go-ahead are not held to that.
        for stale in ({"reading": True}, {"reading": False, "reading_failed": "GitHub could not be reached."}):
            old = projects(True, sent=sent)
            old._report = lambda project, stale=stale: {**report(), **stale}
            code, body = app.act(old, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')
            self.assertEqual((code, len(sent.seen)), (409, 1))
            self.assertIn("Read again", body["error"])
            self.assertEqual(app.act(old, "/api/v1/projects/example/shop/go-ahead", {}, b'{"request": 6}')[0], 200)
            sent.seen.pop()

    def test_send_back_and_bin_from_the_app_need_a_reason_and_are_noted(self):
        sent = Sent()
        deciding = projects(True, sent=sent)
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/send-back", {}, b'{"change": 12}')[0], 409)
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/bin", {}, b'{"change": 12, "reason": 5}')[0], 409)
        self.assertEqual(sent.seen, [])
        code, body = app.act(deciding, "/api/v1/projects/example/shop/send-back", {}, b'{"change": 12, "reason": "Needs a test for zero."}')
        self.assertEqual((code, body["did"], len(sent.seen)), (200, "send-back", 1))
        self.assertEqual((app.act(deciding, "/api/v1/projects/example/shop/send-back", {}, b'{"change": 12, "reason": "Needs a test for zero."}')[0], len(sent.seen)), (409, 1))
        newer = projects(True, sent=sent)                               # a new version of the change may be sent back at once
        newer.histories["example/shop"] = deciding.histories["example/shop"]
        newer._report = lambda project: report(change={"head": "c" * 40})
        self.assertEqual((app.act(newer, "/api/v1/projects/example/shop/send-back", {}, b'{"change": 12, "reason": "Still no test."}')[0], len(sent.seen)), (200, 2))
        sent.seen.pop()
        code, body = app.act(deciding, "/api/v1/projects/example/shop/bin", {}, b'{"change": 12, "reason": "Not wanted."}')
        self.assertEqual((code, body["did"], len(sent.seen)), (200, "bin", 3))
        noted = [(s["step"], s["change"], s["by"], s["why"]) for s in deciding.histories["example/shop"].answer(report())["steps"]]
        self.assertEqual(sorted(noted), [("asked_bin", 12, "bob", "Not wanted."), ("asked_send_back", 12, "bob", "Needs a test for zero."), ("asked_send_back", 12, "bob", "Still no test.")])
        looking = projects(False, sent=sent)
        self.assertEqual((app.act(looking, "/api/v1/projects/example/shop/bin", {}, b'{"change": 12, "reason": "Not wanted."}')[0], len(sent.seen)), (409, 3))

    def test_taking_out_of_the_bin_from_the_app_and_merging_by_the_projects_own_kind(self):
        sent = Sent()
        deciding = projects(True, sent=sent)
        deciding._report = lambda project: {**report(), "hoppers": {"hoppers": [], "bin": {"items": [{"number": 44, "kind": "by_hand"}]}}}
        code, body = app.act(deciding, "/api/v1/projects/example/shop/unbin", {}, b'{"item": 44}')
        self.assertEqual((code, body["did"], sent.seen[0][0]), (200, "out-of-the-bin", "DELETE"))
        self.assertEqual((app.act(deciding, "/api/v1/projects/example/shop/unbin", {}, b'{"item": 44}')[0], len(sent.seen)), (409, 1))
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/unbin", {}, b'{"item": "44"}')[0], 409)
        self.assertEqual([(s["step"], s["item"], s["request"]) for s in deciding.histories["example/shop"].answer(report())["steps"]], [("asked_unbin", 44, 44)])
        class Broken(Hub):
            def get(self, path):
                if getattr(self, "asked", 0):
                    raise urllib.error.HTTPError("u", 502, "x", {}, io.BytesIO(b""))
                self.asked = 1
                return self.said
        before = len(sent.seen)
        broken = projects(True, hub=lambda n, t: Broken(), sent=sent)
        broken.access("example/shop")                                  # its standing is known; the next ask of the repository fails
        code, body = app.act(broken, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')
        self.assertEqual((code, len(sent.seen), body.get("not_known")), (409, before, None))
        self.assertIn("nothing was sent", body["error"])
        self.assertEqual(broken.access("example/shop")["merge_kind"], "merge")
        squash = projects(True, hub=lambda n, t: Hub(), sent=sent)
        squash.hubs["example/shop"].said.update(allow_merge_commit=False, allow_squash_merge=True)
        app.act(squash, "/api/v1/projects/example/shop/merge", {}, b'{"change": 12}')
        self.assertEqual(sent.seen[-1][2]["merge_method"], "squash")

    def test_binned_taken_out_and_binned_again_is_not_held_up(self):
        import time
        sent = Sent()
        deciding = projects(True, sent=sent)
        in_bin = {**report(), "hoppers": {"hoppers": [], "bin": {"items": [{"number": 12, "kind": "by_hand", "change": True}]}}}
        ask = lambda made, what, body: app.act(made, f"/api/v1/projects/example/shop/{what}", {}, body)[0]      # noqa: E731
        self.assertEqual(ask(deciding, "bin", b'{"change": 12, "reason": "Not wanted."}'), 200)
        deciding._report = lambda project: in_bin
        time.sleep(1.1)                                                  # notes are timed to the second
        self.assertEqual(ask(deciding, "unbin", b'{"item": 12}'), 200)
        deciding._report = lambda project: report()
        time.sleep(1.1)
        self.assertEqual(ask(deciding, "bin", b'{"change": 12, "reason": "Still not wanted."}'), 200)      # the taking out undid the first
        self.assertEqual(ask(deciding, "bin", b'{"change": 12, "reason": "Still not wanted."}'), 409)      # but twice running is still refused
        again = projects(True, sent=sent)                               # and after a restart, by the notes
        again.histories["example/shop"] = deciding.histories["example/shop"]
        self.assertEqual(ask(again, "bin", b'{"change": 12, "reason": "Still not wanted."}'), 409)
        again._report = lambda project: in_bin
        self.assertEqual(ask(again, "unbin", b'{"item": 12}'), 200)

    def test_reading_access_or_an_archived_project_decides_nothing(self):
        for hub in (lambda n, t: Hub(rights={"pull": True}), lambda n, t: Hub(archived=True)):
            sent = Sent()
            made = projects(True, hub=hub, sent=sent)
            self.assertEqual(made.access("example/shop")["may"], ["look"])
            self.assertEqual((app.act(made, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')[0], sent.seen), (409, []))

    def test_what_cannot_be_read_or_found_is_turned_away(self):
        deciding = projects(True)
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/release", {}, b"not json")[0], 400)
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/release", {}, b"[1]")[0], 400)
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/undo", {}, b"{}")[0], 404)
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/other/release", {}, b"{}")[0], 404)
        self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/go-ahead", {}, b'{"request": "6"}')[0], 409)
        for body in (b'{"request": [6]}', b'{"request": {"a": 1}}', b'{"request": true}'):
            self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/go-ahead", {}, body)[0], 409, body)
        for body in (b'{"line": ["api"]}', b'{"line": {"a": 1}}', b'{}'):
            self.assertEqual(app.act(deciding, "/api/v1/projects/example/shop/release", {}, body)[0], 409, body)

    def test_an_answer_that_was_lost_is_remembered_across_a_restart(self):
        first = projects(True, sent=Sent(fail=502))
        self.assertEqual(app.act(first, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')[1].get("not_known"), True)
        sent = Sent()
        again = projects(True, sent=sent)
        again.histories["example/shop"] = first.histories["example/shop"]
        self.assertEqual((app.act(again, "/api/v1/projects/example/shop/release", {}, b'{"line": "api"}')[0], sent.seen), (409, []))


if __name__ == "__main__":
    unittest.main()
