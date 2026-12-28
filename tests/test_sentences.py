"""Plain words for a channel (factory/sentences.py, `as: text` in factory/sinks.py). Offline: made-up GitHub, made-up sinks."""
import datetime
import hashlib
import hmac
import json
import pathlib
import re
import tempfile
import unittest

import test_release_events as rel
from factory import config, events, keep, sentences, sinks
import made_up_http as httperror
from test_events import A, FakeGitHub, commit, pull, record, status as gate_status
from test_sinks import HIDDEN, KEY, MINE, OTHER, InJob, OwnHub, Place, Receiver, own_history

REPO = "example/shop"
TEXT = "https://hooks.example.net/services/T000/B000/made-up-channel"
SAFE_WORDS = re.compile(r"[A-Za-z0-9 .,:;'#()-]+")
SAFE_LINK = re.compile(r"https://github\.com/example/shop/(?:pull/[0-9]+|actions(?:/runs/[0-9]+)?)")
HOSTILE = ("<!channel> *bold* _it_ ~s~ `code` <https://evil.example|click> @here &amp; | > < ‮ "
           "[x](https://evil.example) <@U012AB3CD> <!subteam^S1> **b** __u__")


def safe(sentence: str) -> bool:
    """Only the factory's words, digits and one link to the project's own pages."""
    words, _, where = sentence.rpartition(" https://")
    return bool(SAFE_WORDS.fullmatch(words)) and bool(SAFE_LINK.fullmatch("https://" + where))


def every_event():
    """One event of each kind the factory writes, with every reason it gives, and hostile values wherever an event
    can carry other people's words (an actor, a reason's text, an evidence link, a line's id, a release's id)."""
    base = {"spec": "factory.event/0.1", "factory": HOSTILE, "building": REPO, "time": "2026-01-15T12:00:00Z", "recorded": "2026-01-15T12:01:00Z",
            "actor": {"kind": "person", "id": HOSTILE}, "evidence": "https://evil.example/" + HOSTILE}
    change = {**base, "line": None, "change": {"number": 12, "commit": A}}
    line = {**base, "line": "api", "shipment": "api-212", "carries": [11, 12], "evidence": "https://github.com/example/shop/actions/runs/99"}
    out = []
    for kind in ("change.opened", "change.updated", "change.closed", "change.merged", "action.cleared"):
        out.append({**change, "type": kind})
    out.append({**change, "type": "change.merged", "data": {"factory": {"merge_commit": "f" * 40, "requests": [31, 32]}}})
    out.append({**change, "type": "change.sorted", "lines": ["api"]})
    out.append({**change, "type": "station.entered", "station": "qa"})
    out.append({**change, "type": "action.needed", "station": "qa", "assignees": [], "reason": {"code": "review.person_needed", "text": HOSTILE}})
    out.append({**change, "type": "action.needed", "station": "qa", "assignees": [HOSTILE], "reason": {"code": "something.else", "text": HOSTILE}})
    for outcome, code in (("pass", "review.pass"), ("pass", "review.pass_unattended"), ("pass", "review.status_unrecognised"), ("sent_back", "review.findings"),
                          ("skipped", "review.not_needed"), ("error", "review.error"), ("pass", "checks.pass"), ("failed", "checks.failed")):
        out.append({**change, "type": "station.finished", "station": HOSTILE, "outcome": outcome, "reason": {"code": code, "text": HOSTILE}})
    out.append({**line, "type": "shipment.held", "reason": {"code": "gate.hold", "text": HOSTILE}})
    out.append({**line, "type": "shipment.started", "actor": {"kind": "person", "id": HOSTILE}})
    out.append({**line, "type": "shipment.landed"})
    out.append({**line, "type": "shipment.landed", "data": {"factory": {"requests": [31]}}})
    out.append({**line, "type": "shipment.rolled_back", "reason": {"code": "watch.undone", "text": HOSTILE}})
    for code, outcome in (("release.before-gate", "failed"), ("release.failed", "failed"), ("watch.undo_failed", "failed"), ("watch.not_undone", "failed"),
                          ("watch.superseded", "failed"), ("watch.lost", "error")):
        out.append({**line, "type": "station.finished", "station": HOSTILE, "outcome": outcome, "reason": {"code": code, "text": HOSTILE}})
    return out


class Sentences(unittest.TestCase):
    def test_every_sentence_is_the_factorys_own_words_numbers_and_one_link(self):
        said = []
        for event in every_event():
            sentence = sentences.text(event, REPO)
            if sentence is None:
                continue
            said.append(sentence)
            self.assertTrue(safe(sentence), sentence)
            for bad in ("<", ">", "&", "*", "_", "~", "`", "@", "|", "evil", "‮", "[", "]"):
                self.assertNotIn(bad, sentence.rsplit(" https://", 1)[0], sentence)
        self.assertGreater(len(said), 20)

    def test_a_hostile_line_or_release_id_is_not_shown(self):
        for line, shipment in (("my_line", "my_line-3"), ("<!here>", "x"), ("api" * 30, "api-1"), (None, None)):
            event = {"type": "shipment.landed", "line": line, "shipment": shipment, "evidence": "https://github.com/example/shop/actions/runs/7"}
            sentence = sentences.text(event, REPO)
            self.assertTrue(safe(sentence), sentence)
            self.assertIn("is live on a line.", sentence)
            self.assertNotIn("_", sentence)
            self.assertNotIn("<", sentence)

    def test_the_link_is_built_from_numbers_never_taken_from_the_event(self):
        for evidence in ("https://evil.example/x", "https://github.com/example/shop/actions/runs/7/../../../other", "https://github.com/other/repo/actions/runs/7",
                         "https://github.com/example/shop/actions/runs/7?x=<!here>", None):
            event = {"type": "shipment.held", "line": "api", "carries": [], "evidence": evidence}
            self.assertEqual(sentences.link(event, REPO), "https://github.com/example/shop/actions")
        self.assertEqual(sentences.link({"type": "shipment.held", "evidence": "https://github.com/example/shop/actions/runs/7"}, REPO),
                         "https://github.com/example/shop/actions/runs/7")
        self.assertEqual(sentences.link({"type": "change.merged", "change": {"number": 12}, "evidence": "https://evil.example"}, REPO),
                         "https://github.com/example/shop/pull/12")
        self.assertIsNone(sentences.link({"type": "change.merged", "change": {"number": 12}}, "bad repo/<x>"))
        self.assertEqual(sinks.server_of({"GITHUB_SERVER_URL": "https://evil.example/<x>"}), "https://github.com")

    def test_the_sentences_the_docs_list_are_the_ones_written(self):
        doc = (pathlib.Path(__file__).resolve().parents[1] / "docs/EVENTS.md").read_text(encoding="utf-8")
        for event in every_event():
            said = sentences.words(event)
            if said is not None:
                self.assertIn(said, doc)

    def test_what_a_channel_is_sent_by_default(self):
        sent = {(e["type"], e.get("outcome"), bool(e.get("line"))) for e in every_event() if sentences.for_channel(e) and sentences.words(e)}
        self.assertEqual({t for t, _, _ in sent}, {"action.needed", "shipment.held", "shipment.landed", "shipment.rolled_back", "change.merged", "station.finished"})
        self.assertTrue(all(on_line for t, _, on_line in sent if t == "station.finished"))     # a release or watch gone wrong, never a review


class ClosedRequests(unittest.TestCase):
    """`Fixes #31`: the request's number comes from GitHub's own closing references, and only when GitHub records that
    this pull request, or its merge commit, closed it, in this repository."""

    def hub(self, nodes, merged=True, merge="m" * 40):
        class Hub(FakeGitHub):
            asked_graphql = []

            def graphql(self, query, variables):
                self.asked_graphql.append(variables)
                return {"data": {"repository": {"pullRequest": {"merged": merged, "mergeCommit": {"oid": merge}, "closingIssuesReferences": {"nodes": nodes}}}}}
        return Hub()

    @staticmethod
    def issue(number, repo=REPO, closer=None, closed=True):
        return {"number": number, "closed": closed, "repository": {"nameWithOwner": repo}, "timelineItems": {"nodes": [{"closer": closer}] if closer else []}}

    def test_only_issues_this_merge_closed_in_this_repository(self):
        nodes = [self.issue(31, closer={"__typename": "PullRequest", "number": 12}),
                 self.issue(32, closer={"__typename": "Commit", "oid": "m" * 40}),
                 self.issue(33, closer={"__typename": "PullRequest", "number": 99}),         # named here, closed by another
                 self.issue(34),                                                               # named here, still open
                 self.issue(35, repo="other/repo", closer={"__typename": "PullRequest", "number": 12}),
                 self.issue(36, repo="EXAMPLE/Shop", closer={"__typename": "PullRequest", "number": 12}),
                 self.issue(37, closer={"__typename": "PullRequest", "number": 12}, closed=False)]               # reopened since
        self.assertEqual(events.closed_requests(self.hub(nodes), 12), [31, 32, 36])
        self.assertEqual(events.closed_requests(self.hub(nodes, merged=False), 12), [])
        self.assertEqual(events.closed_requests(FakeGitHub(), 12), [])                         # a client that cannot ask GraphQL

    def test_the_merged_event_carries_them_only_when_asked_and_its_id_does_not_change(self):
        nodes = [self.issue(31, closer={"__typename": "PullRequest", "number": 12})]
        gh = self.hub(nodes)
        gh.prs = {12: pull(12, state="closed", merged_at="2026-01-15T13:00:00Z", closed_at="2026-01-15T13:00:00Z")}
        cfg = config.parse(rel.RULES)
        plain = {e["id"]: e for e in events.export(gh, cfg, recorded="2026-02-01T00:00:00Z")}
        asked = {e["id"]: e for e in events.export(gh, cfg, recorded="2026-02-01T00:00:00Z", requests=True)}
        self.assertEqual(set(plain), set(asked))
        merged = [e for e in asked.values() if e["type"] == "change.merged"][0]
        self.assertEqual(merged["data"]["factory"]["requests"], [31])
        self.assertNotIn("requests", plain[merged["id"]]["data"]["factory"])
        self.assertEqual(events.problems(merged), [])
        self.assertEqual(sentences.words(merged), "Change #12 was merged. It closes request #31, which will be live once it is released.")

    def test_a_release_that_lands_names_the_requests_its_changes_closed(self):
        class Hub(rel.Hub):
            def graphql(self, query, variables):
                n = variables["number"]
                return {"data": {"repository": {"pullRequest": {"merged": True, "mergeCommit": {"oid": "m" * 40}, "closingIssuesReferences": {"nodes": [
                    ClosedRequests.issue(30 + n, closer={"__typename": "PullRequest", "number": n})]}}}}}
        gh = Hub([rel.run(30, rel.A)], {30: [rel.gate(30), rel.go(30)]}, commits={f"commits/{rel.A}": rel.message("Merge pull request #1 from x/y")})
        found = events.export_releases(gh, config.parse(rel.RULES), recorded="2026-02-01T00:00:00Z", requests=True)
        landed = [e for e in found if e["type"] == "shipment.landed"][0]
        self.assertEqual(landed["data"]["factory"]["requests"], [31])
        self.assertEqual(sentences.words(landed), "Release api-30 is live on the api line. Request #31 is live.")
        same = events.export_releases(gh, config.parse(rel.RULES), recorded="2026-02-01T00:00:00Z")
        self.assertEqual([e["id"] for e in same], [e["id"] for e in found])


class TextSinks(unittest.TestCase):
    """A text sink is told at most once: missing one is better than saying it twice."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.place = keep.under(keep.Files(pathlib.Path(self.dir.name)), REPO)
        self.cfg = config.parse(rel.RULES + "events:\n  - sink_secret: FACTORY_SINK_TEXT\n    as: text\n    sign_with: FACTORY_SINK_TEXT_KEY\n"
                                f"  - sink: {HIDDEN}\n")
        self.env = {"FACTORY_EVENTS": f"FACTORY_SINK_TEXT={TEXT}\nFACTORY_SINK_TEXT_KEY={KEY}\n"}

    def held(self, runs_ok=None):
        class Hub(rel.Hub):
            def get(self, path):
                if path.startswith("actions/workflows/factory-events.yml/runs"):
                    if runs_ok is None:
                        raise httperror.HTTPError("u", 403, "no", {}, rel.io.BytesIO(b""))
                    return {"workflow_runs": runs_ok}
                return super().get(path)
        return Hub([rel.run(30, rel.A)], {30: [rel.gate(30)]})

    def run_at(self, gh, got, minutes, **kw):
        now = datetime.datetime(2026, 1, 15, 12, 30, tzinfo=datetime.timezone.utc) + datetime.timedelta(minutes=minutes)
        return sinks.run(gh, self.cfg, self.place, self.env, now=now, post=got, sleep=lambda s: None, **kw)

    def name_the_sink(self):
        # The sink was named before the release: one run with nothing to send writes down when.
        sinks.run(rel.Hub([], {}), self.cfg, self.place, self.env, now=datetime.datetime(2026, 1, 15, 12, 0, tzinfo=datetime.timezone.utc),
                  post=Receiver(), sleep=lambda s: None)

    def test_a_held_release_is_one_sentence_once(self):
        self.name_the_sink()
        got = Receiver()
        self.run_at(self.held(), got, 5)
        bodies = [json.loads(b) for a, b, _, _ in got.got if a == TEXT]
        self.assertEqual(bodies, [{"text": "A release on the api line is waiting for a person to release it. https://github.com/example/shop/actions"}])
        (address, body, headers, _), = [g for g in got.got if g[0] == TEXT]
        self.assertEqual(headers["X-Factory-Signature-256"], "sha256=" + hmac.new(KEY.encode(), body, hashlib.sha256).hexdigest())
        self.run_at(self.held(), got, 60)
        self.assertEqual(len([g for g in got.got if g[0] == TEXT]), 1)                          # run again: not said a second time

    def test_a_new_text_sink_is_not_told_the_past(self):
        got = Receiver()
        self.run_at(self.held(), got, 5)                         # named only now: the hold before it is not said
        self.assertEqual([g for g in got.got if g[0] == TEXT], [])
        self.assertTrue([g for g in got.got if g[0] == HIDDEN])  # a JSON sink is sent the look-back as before

    def test_with_no_memory_nothing_before_the_last_good_run_is_said(self):
        self.name_the_sink()
        path = pathlib.Path(self.dir.name) / "example" / "shop" / sinks.EVENTS_SENT
        for runs, said in (([{"id": 9, "updated_at": "2026-01-15T12:10:00Z"}], True),               # the hold (12:30:10) came after it ended
                           ([{"id": 9, "updated_at": "2026-01-15T12:40:00Z"}], False),              # that run could have said it
                           ([{"id": 9, "updated_at": "2026-01-15T12:30:20Z"}], False),              # ended after the hold: it may have said it
                           ([{"id": 9, "updated_at": "2026-01-15T12:30:05Z"}], True),               # ended just before the hold
                           (None, False)):                                                         # cannot tell: nothing before now
            with self.subTest(runs=runs):
                path.unlink(missing_ok=True)
                got = Receiver()
                _, lines = self.run_at(self.held(runs), got, 50, )
                self.assertEqual(bool([g for g in got.got if g[0] == TEXT]), said)
                self.assertTrue(any("Channels (text sinks) were sent nothing dated before" in line for line in lines))

    def test_a_send_that_may_have_arrived_is_not_tried_again(self):
        self.name_the_sink()
        for answer, again in ((TimeoutError, False), (ConnectionResetError, False), (500, True), (ConnectionRefusedError, True), (404, True)):
            with self.subTest(answer=answer):
                self.setUp()
                self.name_the_sink()
                got = Receiver({TEXT: answer})
                self.run_at(self.held(), got, 5)
                tries = len([g for g in got.got if g[0] == TEXT])
                self.assertEqual(tries, sinks.TRIES if answer in (500, ConnectionRefusedError) else 1)
                got.answers = {}
                self.run_at(self.held(), got, 60)
                self.assertEqual(len([g for g in got.got if g[0] == TEXT]) > tries, again)

    def test_a_text_sink_with_no_only_is_not_sent_every_status(self):
        cfg = config.parse(rel.RULES.replace("intake:\n  - station: qa", "intake:\n  - station: qa") + "events:\n  - sink: " + TEXT + "\n    as: text\n")
        sink, = sinks.read_sinks(cfg, {})
        for event in every_event():
            self.assertEqual(sink.wants(event), sentences.for_channel(event) and sentences.words(event) is not None, event["type"])
        named, = sinks.read_sinks(config.parse(rel.RULES + f"events:\n  - sink: {TEXT}\n    as: text\n    only: [change.updated, change.opened]\n"), {})
        self.assertEqual([e["type"] for e in every_event() if named.wants(e)], ["change.opened"])     # a silent type stays silent


class JobBase(Place):
    """InJob's helpers, without its tests."""
    ENV = InJob.ENV

    def setUp(self):
        super().setUp()
        self.set_file = pathlib.Path(self.dir.name) / "set.jsonl"
        self.set_file.write_text(json.dumps({"prs": [12]}) + "\n")
        self.cfg = config.parse(__import__("test_events").RULES + "events:\n  - sink_secret: FACTORY_SINK_OPS\n    as: text\n    only: [station.finished]\n"
                                "  - sink: https://events.example.com/json\n")

    own = InJob.own


class InJobAndSweep(JobBase):
    """The job and the sweep never both tell a text sink the same thing."""

    STEP = [{"name": sinks.SEND_STEP, "conclusion": "success"}]       # the job's send step ran
    SINCE = "2026-01-01T00:00:00Z"                                     # when the sinks were named

    def sweep(self, notes):
        steps = self.STEP

        class Annotated(OwnHub):
            def get(self, path):
                if path == "actions/runs/777/jobs?filter=all&per_page=50":
                    return {"jobs": [{"id": 40, "steps": steps}]}
                if path == "check-runs/40/annotations?per_page=50":
                    return notes
                if path == "actions/runs/555/jobs?filter=all&per_page=50":
                    return {"jobs": []}
                if path.startswith("actions/workflows/"):
                    return {"workflow_runs": []}
                return super().get(path)
        history = own_history()
        got = Receiver()
        memory = sinks.Memory(self.place)                 # both sinks named before the change
        for key in ("secret:FACTORY_SINK_OPS", "address:" + hashlib.sha256(b"https://events.example.com/json").hexdigest()[:32]):
            memory.sink(key, self.SINCE)
        memory.save()
        _, self.lines = sinks.run(Annotated(prs=list(history.prs.values()), statuses=history.statuses, comments=history.comments), self.cfg, self.place,
                                  {**self.ENV, "GITHUB_ACTIONS": "true"}, now=datetime.datetime(2026, 2, 1, tzinfo=datetime.timezone.utc), post=got, sleep=lambda s: None)
        return got

    def own_said(self):
        printed, got = [], Receiver()
        _, said = self.own(own_history(), got, say=printed.append)
        return printed, said, got

    def test_the_job_says_what_it_will_say_before_it_says_it(self):
        order = []
        got = Receiver()

        def post(*a):
            order.append("send")
            return got(*a)
        self.own(own_history(), post, say=lambda line: order.append(line.split("::")[1]))
        self.assertEqual(order[0], "notice title=factory-events-sending")
        self.assertIn("send", order)
        text = [json.loads(b)["text"] for a, b, _, _ in got.got if a == HIDDEN]
        self.assertEqual(text, ["Change #12 passed review. https://github.com/example/shop/pull/12"])

    def test_what_the_job_said_the_sweep_does_not_say(self):
        printed, said, got = self.own_said()
        notes = [{"title": line.split("::")[1].split("title=")[1], "message": line.split("::", 2)[2]} for line in printed + said if line.startswith("::notice")]
        swept = self.sweep(notes)
        self.assertEqual([g for g in swept.got if g[0] == HIDDEN], [])
        self.assertTrue([g for g in swept.got if g[0] != HIDDEN])                # the JSON sink is sent what the job did not confirm

    def test_with_no_notice_from_the_run_the_sweep_says_nothing_of_its_events(self):
        swept = self.sweep([])                                                   # the step may have sent and then been cut off
        self.assertEqual([g for g in swept.got if g[0] == HIDDEN], [])

    def test_a_run_that_said_it_would_say_nothing_leaves_it_to_the_sweep(self):
        key = sinks.notice_key(self.ENV)
        said = "run=777"
        swept = self.sweep([{"title": "factory-events-sending", "message": f"{said} sig={sinks.notice_signature(sinks.kind_key(key, 'factory-events-sending'), said)}"}])
        texts = [json.loads(b)["text"] for a, b, _, _ in swept.got if a == HIDDEN]
        self.assertEqual(texts, ["Change #12 passed review. https://github.com/example/shop/pull/12"])

    def test_a_forged_intent_never_stops_a_json_send_and_never_frees_a_text_one(self):
        said = "run=777"
        swept = self.sweep([{"title": "factory-events-sending", "message": f"{said} sig={'0' * 64}"}])
        self.assertEqual([g for g in swept.got if g[0] == HIDDEN], [])            # unsigned: as if no notice, nothing said to the channel
        self.assertTrue([g for g in swept.got if g[0] != HIDDEN])


class JobThenTwoSweeps(InJobAndSweep):
    """Whatever the channel answers the job, the sentence is said once at most, and said by the sweep when it surely
    did not arrive."""

    def notes_of(self, lines):
        return [{"title": line.split("::")[1].split("title=")[1], "message": line.split("::", 2)[2]} for line in lines if line.startswith("::notice")]

    def told(self, answer, drop_unsent=False):
        printed, got = [], Receiver({HIDDEN: answer})
        _, said = self.own(own_history(), got, say=printed.append)
        notes = [n for n in self.notes_of(printed + said) if not (drop_unsent and n["title"] == "factory-events-unsent")]
        by_job = len([g for g in got.got if g[0] == HIDDEN])
        first = len([g for g in self.sweep(notes).got if g[0] == HIDDEN])
        second = len([g for g in self.sweep(notes).got if g[0] == HIDDEN])
        return by_job, first, second, notes

    def test_each_kind_of_answer_through_a_job_and_two_sweeps(self):
        for answer, expected in ((200, (1, 0, 0)), (500, (1, 1, 0)), (429, (1, 1, 0)), (404, (1, 1, 0)), (ConnectionRefusedError, (1, 1, 0)),
                                 (TimeoutError, (1, 0, 0)), (ConnectionResetError, (1, 0, 0))):
            with self.subTest(answer=answer):
                self.setUp()
                by_job, first, second, notes = self.told(answer)
                self.assertEqual((by_job, first, second), expected)
                self.assertEqual(any(n["title"] == "factory-events-unsent" for n in notes), expected[1] == 1)

    def test_without_the_second_notice_nothing_is_freed(self):
        self.assertEqual(self.told(500, drop_unsent=True)[:3], (1, 0, 0))

    def test_a_forged_or_unbound_unsent_notice_frees_nothing(self):
        printed, got = [], Receiver({HIDDEN: TimeoutError})       # doubtful: must never be freed
        _, said = self.own(own_history(), got, say=printed.append)
        notes = self.notes_of(printed + said)
        intent = [n for n in notes if n["title"] == "factory-events-sending"][0]["message"]
        ids = intent.split("=", 2)[2].split(" sig=")[0]
        key = sinks.notice_key(self.ENV)
        for message in (f"run=777 secret:FACTORY_SINK_OPS={ids} sig={'0' * 64}",
                        f"run=555 secret:FACTORY_SINK_OPS={ids} sig={sinks.notice_signature(sinks.kind_key(key, 'factory-events-unsent'), f'run=555 secret:FACTORY_SINK_OPS={ids}')}"):
            self.setUp()
            got = self.sweep(notes + [{"title": "factory-events-unsent", "message": message}])
            self.assertEqual([g for g in got.got if g[0] == HIDDEN], [])

    def test_a_signed_line_of_one_kind_copied_under_another_title_is_not_believed(self):
        printed, got = [], Receiver()                         # the job said it: nothing may free it
        _, said = self.own(own_history(), got, say=printed.append)
        notes = self.notes_of(printed + said)
        intent = [n for n in notes if n["title"] == "factory-events-sending"][0]
        self.assertTrue([g for g in got.got if g[0] == HIDDEN])
        key = sinks.notice_key(self.ENV)
        text_ids = intent["message"].split(" sig=")[0]
        sent_line = f"{text_ids} sig={sinks.notice_signature(key, text_ids)}"                # signed as a "sent" notice
        for forged in ({"title": "factory-events-unsent", "message": intent["message"]},       # an intent replayed as unsent
                       {"title": "factory-events-unsent", "message": sent_line},              # a sent line as unsent
                       {"title": "factory-events-sending", "message": sent_line}):            # a sent line as an intent
            with self.subTest(forged=forged["title"]):
                self.setUp()
                swept = self.sweep([intent, forged] if forged["title"] == "factory-events-unsent" else [forged])
                self.assertEqual([g for g in swept.got if g[0] == HIDDEN], [])
        self.assertNotEqual(sinks.kind_key(key, "factory-events-sending"), sinks.kind_key(key, "factory-events-unsent"))
        self.assertNotEqual(sinks.kind_key(key, "factory-events-sending"), key)

    def test_an_unsent_notice_frees_only_what_its_intent_named(self):
        key = sinks.notice_key(self.ENV)
        made = {}
        found = events.export(own_history(), self.cfg, recorded="2026-02-01T00:00:00Z", made_by=made)
        mine = [e["id"] for e in found if made.get(e["id"]) == MINE]
        intent = "run=777"
        unsent = f"run=777 secret:FACTORY_SINK_OPS={mine[0]}"
        notes = [{"title": "factory-events-sending", "message": f"{intent} sig={sinks.notice_signature(sinks.kind_key(key, 'factory-events-sending'), intent)}"},
                 {"title": "factory-events-unsent", "message": f"{unsent} sig={sinks.notice_signature(sinks.kind_key(key, 'factory-events-unsent'), unsent)}"}]
        swept = self.sweep(notes)                             # an empty intent: the sweep may say it anyway; the unsent notice changes nothing
        self.assertEqual(len([g for g in swept.got if g[0] == HIDDEN]), 1)

    def test_a_project_that_does_not_give_its_review_jobs_the_secret_is_told(self):
        self.sweep([])
        self.assertTrue(any("No review job has told a channel anything yet" in line and "If you expect it to" in line for line in self.lines))
        notice = [line for line in self.lines if "no-intent=" in line]
        self.assertEqual(len(notice), 1)
        found = sinks.reported(type("A", (), {"get": staticmethod(lambda path: {"workflow_runs": [{"id": 5, "conclusion": "success", "updated_at": "2026-02-01T00:02:00Z"}]}
                                                                  if path.startswith("actions/workflows/") else {"jobs": [{"id": 9}]} if "/jobs" in path
                                                                  else [{"title": "factory-events", "message": notice[0].split("::", 2)[2]}])})())
        self.assertEqual(found["no_intent"], 1)                                   # run 777 only: run 555 has no send step
        from factory import status
        self.assertIn("No review job has told a channel anything yet", " ".join(status.sending_lines(found)))
        self.setUp()
        printed, said, _ = self.own_said()
        self.sweep(self.notes_of(printed + said))
        self.assertFalse(any("no-intent=" in line for line in self.lines))

    def test_no_warning_for_the_gates_timed_runs_or_the_first_sweep_or_with_no_text_sink(self):
        self.STEP = [{"name": sinks.SEND_STEP, "conclusion": "skipped"}]   # a timed run: its send step is skipped
        self.sweep([])
        self.assertFalse(any("no-intent=" in line for line in self.lines))
        self.setUp()
        self.STEP = JobThenTwoSweeps.STEP
        self.SINCE = "2026-01-31T00:00:00Z"                                # the text sink was named after the run
        self.sweep([])
        self.assertFalse(any("no-intent=" in line for line in self.lines))
        self.setUp()
        self.SINCE = JobThenTwoSweeps.SINCE
        self.cfg = config.parse(__import__("test_events").RULES + "events:\n  - sink: https://events.example.com/json\n")
        self.sweep([])
        self.assertFalse(any("no-intent=" in line for line in self.lines))

    def test_a_review_job_pinned_before_the_send_step_is_named(self):
        self.STEP = []                                                     # an older version: no such step at all
        self.sweep([])
        self.assertFalse(any("no-intent=" in line for line in self.lines))
        notice = [line for line in self.lines if "no-send-step=" in line]
        self.assertEqual(len(notice), 1)
        self.assertTrue(any("may be pinned to a version of Open Factory Floor from before 0.111.0" in line for line in self.lines))
        found = sinks.reported(type("A", (), {"get": staticmethod(lambda path: {"workflow_runs": [{"id": 5, "conclusion": "success", "updated_at": "2026-02-01T00:02:00Z"}]}
                                                                  if path.startswith("actions/workflows/") else {"jobs": [{"id": 9}]} if "/jobs" in path
                                                                  else [{"title": "factory-events", "message": notice[0].split("::", 2)[2]}])})())
        from factory import status
        self.assertIn("may be pinned to a version", " ".join(status.sending_lines(found)))

    def test_an_unsent_notice_without_its_intent_frees_nothing(self):
        printed, got = [], Receiver({HIDDEN: 500})
        _, said = self.own(own_history(), got, say=printed.append)
        unsent = [n for n in self.notes_of(printed + said) if n["title"] == "factory-events-unsent"]
        self.assertTrue(unsent)
        swept = self.sweep(unsent)                                          # the sending notice is not there
        self.assertEqual([g for g in swept.got if g[0] == HIDDEN], [])


class Uncaught(unittest.TestCase):
    def test_the_server_address_is_used_only_when_plain(self):
        self.assertEqual(sinks.server_of({"GITHUB_SERVER_URL": "https://github.example.com"}), "https://github.example.com")
        self.assertEqual(sentences.link({"change": {"number": 3}}, REPO, "https://github.example.com"), "https://github.example.com/example/shop/pull/3")
        for bad in ("http://github.example.com", "https://github.example.com/", "https://GITHUB.example.com", "https://a b", ""):
            self.assertEqual(sinks.server_of({"GITHUB_SERVER_URL": bad}), "https://github.com", bad)
            self.assertIsNone(sentences.link({"change": {"number": 3}}, REPO, bad), bad)

    def test_at_most_ten_numbers_are_named(self):
        event = {"type": "shipment.held", "line": "api", "carries": list(range(1, 13))}
        self.assertEqual(sentences.words(event), "A release on the api line is waiting for a person to release it: it carries changes #1, #2, #3, #4, #5, #6, #7, #8, #9, #10 and 2 more.")
        self.assertEqual(sentences.words({**event, "carries": [7]}), "A release on the api line is waiting for a person to release it: it carries change #7.")

    def test_a_failed_requests_read_gives_none(self):
        import urllib.error

        class Down(FakeGitHub):
            def graphql(self, query, variables):
                raise urllib.error.URLError("down")
        gh = Down(prs=[pull(12, state="closed", merged_at="2026-01-15T13:00:00Z", closed_at="2026-01-15T13:00:00Z")])
        self.assertEqual(events.closed_requests(gh, 12), [])
        merged = [e for e in events.export(gh, config.parse(rel.RULES), recorded="2026-02-01T00:00:00Z", requests=True) if e["type"] == "change.merged"][0]
        self.assertNotIn("requests", merged["data"]["factory"])


class InJobMatchesExport(JobBase):
    """F151C: the job's events are the record's, for more histories; and the doubtful ones are held back."""

    def compare(self, history, **pr):
        if pr:
            history.prs[12] = {**history.prs[12], **pr}
        made = {}
        mine_only = {e["id"]: e for e in sinks.read_own(history, self.cfg, 12, datetime.datetime(2026, 2, 1, tzinfo=datetime.timezone.utc), made)[0]}
        record_ = {e["id"]: e for e in events.export(history, self.cfg, [12], recorded="2026-02-01T00:00:00Z")}
        for ident, event in mine_only.items():
            self.assertEqual(event, record_[ident])
        return mine_only

    def test_closed_opened_late_and_the_automatic_reviewer(self):
        self.assertTrue(self.compare(own_history(), state="closed", merged_at="2026-01-15T13:00:00Z", closed_at="2026-01-15T13:00:00Z"))
        self.assertTrue(self.compare(own_history(), created_at="2026-01-15T12:20:00Z"))      # a status from before it was opened is not read
        history = own_history()
        bot = record(A, "pass", "2026-01-15T12:09:00Z", login="github-actions[bot]", kind="Bot", ident=8)
        history.comments = {12: [bot]}
        found = self.compare(history)
        self.assertEqual([e["actor"] for e in found.values() if e.get("outcome") == "pass"], [{"kind": "agent", "id": "github-actions[bot]"}])

    def test_a_send_back_whose_record_is_not_listed_is_held_back(self):
        history = OwnHub(prs=[pull(12, updated="2026-01-15T13:00:00Z")],
                         statuses={A: [{**gate_status("2026-01-15T12:10:00Z", "failure", f"Review of {A[:7]} by @carol recorded blocking findings", ident=2),
                                        "target_url": MINE}]}, comments={12: []})
        got = Receiver()
        self.own(history, got)
        self.assertEqual(got.got, [])

    def test_two_records_of_one_verdict_on_one_commit_are_left_to_the_sweep(self):
        history = own_history()
        history.comments = {12: [record(A, "pass", "2026-01-15T12:08:00Z", login="dave", ident=6),
                                 record(A, "pass", "2026-01-15T12:09:00Z", login="carol", ident=7)]}
        got = Receiver()
        self.own(history, got)
        self.assertEqual(got.got, [])

    def test_a_request_is_bounded_whole_not_each_wait(self):
        import time

        class Drip:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self, *a):
                time.sleep(3)                          # a server answering a byte at a time
                return b"{}"
        gh = sinks.Once(REPO, "made-up", time.monotonic() + 10, opener=lambda req, timeout: Drip())
        began = time.monotonic()
        with mock_bound(0.3):
            with self.assertRaises(TimeoutError):
                gh.get("pulls/12")
        self.assertLess(time.monotonic() - began, 1.5)


def mock_bound(seconds):
    from unittest import mock
    return mock.patch.object(sinks, "OWN_READ_TIMEOUT", seconds)


if __name__ == "__main__":
    unittest.main()
