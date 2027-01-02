"""The reader (factory/reader.py), with a made-up office, a made-up GitHub and made-up passes: what it may ask, where its pass goes,
when it stops, what its log says, and that docs/READER.md says the settings there are."""
import ast
import base64
import contextlib
import io
import json
import os
import pathlib
import re
import sys
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "hosting"))

import made_up_aws  # noqa: E402
import made_up_busy as mb  # noqa: E402
import reader_settings as settings  # noqa: E402
import test_batch_start as tbs  # noqa: E402
from test_batch import C1, HEAD, LAST  # noqa: E402
from factory import app, copied, kept, reader, review_gate, store  # noqa: E402

NUMBER = 4242
ONE, TWO = "ghs_" + "a" * 36, "ghs_" + "b" * 36         # made up
SOURCE = (ROOT / "factory" / "reader.py").read_text(encoding="utf-8")
PAGE = (ROOT / "docs" / "READER.md").read_text(encoding="utf-8")
SHA = "a" * 40


class Wire:
    """The made-up GitHub, which notes what each request carried, and may say how much is left, or answer with something else."""
    opened, seconds = 0, 0.0

    def __init__(self, left=None, instead=None, tags_by_pass=False):
        self.github, self.sent, self.left, self.instead, self.tags_by_pass = mb.GitHub(mb.Busy()), [], left, instead, tags_by_pass
        where, self.private, self.number = self.github.busy.where, False, NUMBER
        self.github.busy.where = lambda: {**where(), "id": self.number, "private": self.private}

    def __call__(self, req, timeout):
        self.sent.append((req.get_method(), req.full_url, dict(req.header_items()), req.data, timeout))
        found = self.instead(req) if self.instead is not None else None
        if found is not None:
            raise found
        if self.tags_by_pass and req.get_header("Authorization") != self.sent[0][2]["Authorization"]:
            req.headers.pop("If-none-match", None)       # (a GitHub whose tags are good for the pass they were given to alone)
        try:
            resp = self.github(req, timeout)
        except urllib.error.HTTPError as e:
            self.limits(e.headers)
            raise
        self.limits(resp.headers)
        return resp

    def limits(self, headers):
        if self.left is not None:
            headers["x-ratelimit-remaining"] = str(self.left(len(self.sent)))
        headers["x-ratelimit-reset"] = str(int(time.time()) + 3000)


def passes(*given, name=mb.SHOP):
    left = list(given or (ONE, TWO))

    def pass_for(number):
        pass_for.asked.append(number)
        found = left.pop(0)
        if isinstance(found, Exception):
            raise found
        return reader.Pass(found, int(time.time()) + 3000, name)
    pass_for.asked = []
    return pass_for


class Run:
    """Started three times, by default: now, a minute later, and when the first pass is too old. It goes no further than a start that is not "done"."""

    on = True

    def __init__(self, wire=None, pass_for=None, readings=None, at=(0, 60, 51 * 60), **more):
        self.wire, self.pass_for, self.lines, self.now, self.slept = wire or Wire(), pass_for or passes(), [], mb.NOW.timestamp(), []
        self.table = store.Memory(clock=self.wall)
        self.readings = readings or copied.Readings(self.table, clock=self.wall)
        self.reader = reader.Reader(self.pass_for, self.readings, lambda number: self.on, say=self.lines.append, inner=lambda: self.wire, wall=self.wall, **{"sleep": self.slept.append, **more})
        for seconds in at:
            self.said = self.again(seconds)
            if self.said != "done":
                break

    def wall(self):
        return self.now

    def again(self, seconds=0):
        self.now = mb.NOW.timestamp() + seconds
        return self.reader(NUMBER)

    def numbers(self, what, last=False):
        line = [one for one in self.lines if one.startswith(f"Reader {NUMBER}: questions {what}:")][-1 if last else 0]
        return [int(n) for n in re.findall(r"(\d+) (?:asked|charged|free|failed|not on the list|wanted graphql)", line)]

    def items(self):
        return sorted(name for name in self.table.held if self.table.get(name) is not None or self.table.leased(name))

    def kept(self, of=(mb.SHOP, True)):
        return self.readings.reading(NUMBER, list(of))


READING, COPY, TURN, AGAIN = (f"reader/{kind}/{NUMBER}" for kind in ("reading", "copy", "turn", "again"))


class WhatItKeeps(unittest.TestCase):
    def test_a_reading_and_what_it_was_made_from_and_the_next_asks_only_what_moved(self):
        reports, real = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda *a, **k: reports.append(real(*a, **k)) or reports[-1]):
            run = Run()
        self.assertEqual((run.said, run.pass_for.asked, run.wire.github.wrote, run.wire.github.unknown), ("done", [NUMBER, NUMBER], [], []))
        self.assertEqual(run.items(), [COPY, READING])
        self.assertEqual(run.kept(), json.loads(json.dumps(reports[-1])))      # all of it: nothing the page is drawn from is left out
        asked, charged, free, failed, unlisted, graphql = run.numbers("first")
        self.assertGreater(asked, 100)
        self.assertEqual((asked, free, failed, unlisted, graphql), (charged, 0, 0, 0, 0))
        asked, charged, free, *_ = run.numbers("as a page does")
        self.assertEqual((charged, free), (1, asked - 1))       # (the factory file, which is read afresh)
        self.assertLess(asked, run.numbers("first")[0])
        self.assertEqual(self.item(run)["whole"], mb.NOW.timestamp())      # the third, after a quiet while, asked only what moved; the next asks everything
        run.again(52 * 60)
        self.assertEqual(self.item(run)["whole"], run.now)

    def item(self, run, name=COPY):
        return run.table.get(name).value

    def test_a_part_reading_leaves_when_it_was_last_whole(self):
        run = Run(at=(0, 60))
        said = self.item(run)
        self.assertEqual((said["whole"], said["at"], said["of"]), (mb.NOW.timestamp(), mb.NOW.timestamp() + 60, [mb.SHOP, True]))
        self.assertEqual((self.item(run, READING)["at"], run.kept()["as_of"]), (said["at"], "2026-03-10T12:21:00Z"))

    def test_a_change_made_meanwhile_is_in_the_next(self):
        run = Run(at=(0,))
        pr = run.wire.github.busy.prs[100]
        run.wire.github.busy.prs[100] = {**pr, "title": "Another title", "updated_at": "2026-03-10T12:20:30Z"}
        run.again(60)
        self.assertIn("Another title", [one["title"] for one in run.kept()["open"]])
        self.assertLess(run.numbers("as a page does")[0], run.numbers("first")[0])

    def test_they_end_fourteen_days_after_the_last(self):
        run = Run(at=(0,))
        self.assertEqual({run.table.get(name).until for name in run.items()}, {int(mb.NOW.timestamp()) + 14 * 86_400})

    def test_only_the_parts_in_the_table_of_the_page_and_the_code(self):
        """THE GUARD, D7: docs/READER.md says each part that is kept, and no other is; and every part a reading has today is one of them."""
        said = re.findall(r"`([a-z_]+)`", PAGE[PAGE.index("| Of | Fields |"):PAGE.index("Beside it, GitHub's own answers")])
        self.assertEqual(sorted(said), sorted([*copied.PARTS, *copied.OF_A_CHANGE]))
        secret = {part: "x" for part in (*copied.PARTS, "secret")}
        change = {name: 1 for name in (*copied.OF_A_CHANGE, "secret")}
        kept_ = copied.parts_of({**secret, "open": [change], "accepted": [change], "closed": [change]})
        self.assertEqual((tuple(sorted(kept_)), *(set(kept_[part][0]) for part in ("open", "accepted", "closed"))), (tuple(sorted(copied.PARTS)), *[set(copied.OF_A_CHANGE)] * 3))

    def test_the_answers_kept_are_cut_to_their_fields(self):
        """Nothing of a commit's message but the number of the change it merged, though GitHub gives all of it (D20)."""
        for wire in (Wire(), Batching()):
            run = Run(wire, at=(0,))
            self.assertEqual(run.said, "done", run.lines)
            answers = copied.unpack(self.item(run)["answers"])
            for name, (_, text) in answers.items():
                fields = copied.fields_of(name) or copied.fields_of(name.removeprefix("final "), copied.FINAL)
                self.assertIsNotNone(fields, name)
                self.assertEqual(json.loads(text), copied.pick(json.loads(text), fields), name)

    def test_any_missing_answer_and_nothing_is_kept_and_the_last_stays(self):
        run, failing = Run(at=(0,)), []
        before, real = {name: run.table.get(name) for name in run.items()}, reader.status.gather
        run.wire.instead = lambda req: review_gate.HTTPError(req.full_url, 502, "No", {}, io.BytesIO(b"")) if failing and failing[0] in req.full_url else None

        def asks(*paths):
            def gather(gh, *a, **k):
                for path in paths:
                    with contextlib.suppress(Exception):
                        gh.get(path)
                with contextlib.suppress(ValueError):
                    if not paths:
                        gh.graphql("query", {})
                return real(gh, *a, **k)
            return mock.patch.object(reader.status, "gather", gather)
        failing.append("/pulls/111/commits")
        with mock.patch.object(reader.time, "sleep"), asks("pulls/111/commits?per_page=7"):      # one that a part of a reading goes on without
            self.assertEqual((run.again(60), run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, an answer is missing."))
        failing.clear()
        for missing in (("git/labels",), ()):
            with asks(*missing):
                self.assertEqual((run.again(60), run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, an answer is missing."))
        self.assertEqual({name: run.table.get(name) for name in run.items()}, before)
        with asks("pulls/99999"):                        # "not there" is an answer
            self.assertEqual(run.again(60), "done")

    def test_one_too_large_is_not_kept(self):
        with mock.patch.object(copied, "PACKED", 1000):
            run = Run()
        self.assertEqual((run.said, run.lines[-1], run.items()), ("stopped", f"Reader {NUMBER}: stopped, not kept.", []))


class WhoseItIs(unittest.TestCase):
    """The number, the name and whether it is public are bound to what is kept (D8), by GitHub's own answers."""

    def test_it_is_given_for_that_number_that_name_and_that_audience_alone(self):
        run = Run(at=(0,))
        self.assertIsNotNone(run.kept())
        for of in (("example/other", True), (mb.SHOP, False), (mb.SHOP, None), (mb.SHOP, 0.5)):
            self.assertIsNone(run.kept(of), of)
        self.assertIsNone(run.readings.reading(NUMBER + 1, [mb.SHOP, True]))

    def test_made_private_it_is_known_at_the_next_reading(self):
        run = Run(at=(0,))
        run.wire.private = True
        self.assertEqual(run.again(60), "done")
        self.assertEqual((run.kept(), run.kept((mb.SHOP, False))["repository"]), (None, mb.SHOP))

    def test_another_projects_answers_are_never_kept(self):
        wire = Wire()
        wire.number = NUMBER + 1
        run = Run(wire)
        self.assertEqual((run.said, run.lines[-1], run.items()), ("stopped", f"Reader {NUMBER}: stopped, another project.", []))

    def test_where_github_does_not_say_whose_it_is_nothing_is_kept(self):
        wire = Wire()
        wire.private = None
        run = Run(wire)
        self.assertEqual((run.said, run.lines[-1], run.items()), ("stopped", f"Reader {NUMBER}: stopped, whose it is was not said.", []))

    def test_a_copy_from_before_it_had_another_name_is_not_used(self):
        run = Run(at=(0,))
        for name in (COPY, READING):
            run.table.put(name, {**run.table.get(name).value, "of": ["example/old", True]})
        self.assertEqual((run.again(60), run.numbers("first", last=True)[2]), ("done", 0))
        self.assertIsNotNone(run.kept())


class ItsTurn(unittest.TestCase):
    def test_one_at_a_time_and_the_one_reading_reads_once_more(self):
        said, real = [], reader.status.gather

        def gather(*a, **k):
            if len(said) < 2:                            # two more starts while the first is read, from another copy of the function
                said.append(other(NUMBER))
            return real(*a, **k)
        run = Run(at=())
        other = reader.Reader(passes(), run.readings, lambda number: True, say=run.lines.append, inner=lambda: run.wire, wall=run.wall, sleep=run.slept.append)
        with mock.patch.object(reader.status, "gather", gather):
            self.assertEqual(run.again(), "done")
        self.assertEqual((said, run.lines.count(f"Reader {NUMBER}: busy.")), (["busy", "busy"], 2))
        self.assertEqual(sum(": whole, " in one for one in run.lines), 3)
        self.assertEqual(run.items(), [COPY, READING])   # and the turn is given back

    def test_one_begins_fifteen_seconds_after_the_last_at_the_soonest(self):
        now = [0.0]
        run = Run(at=(0,), clock=lambda: now[0])
        self.assertEqual(run.slept, [2.0, 15.0])

    def test_it_ends_in_time_however_often_it_is_asked(self):
        now, run = [0.0], Run(at=())
        again = reader.Reader(passes(), run.readings, lambda number: True, say=run.lines.append, inner=lambda: run.wire, wall=run.wall, clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
        with mock.patch.object(run.readings, "asked_again", return_value=True):
            self.assertEqual(again(NUMBER), "done")
        self.assertLessEqual(now[0], reader.SECONDS)
        self.assertEqual(sum(": whole, " in one for one in run.lines), 7)
        self.assertLess(reader.SECONDS + reader.REQUEST_SECONDS, reader.TURN)
        self.assertLess(reader.TURN, settings.TIMEOUT)

    def test_it_is_given_back_whatever_goes_wrong(self):
        with mock.patch.object(reader.status, "gather", side_effect=RuntimeError("x")):
            run = Run()
        self.assertEqual((run.said, run.items()), ("stopped", []))

    def test_a_table_that_does_not_answer_is_one_word(self):
        readings = copied.Readings(store.Memory())
        with mock.patch.object(readings.store, "lease", side_effect=store.Unreachable("a secret")):
            run = Run(readings=readings)
        self.assertEqual((run.said, run.lines, run.wire.sent), ("stopped", [f"Reader {NUMBER}: stopped, the table."], []))


class TheSwitch(unittest.TestCase):
    def test_off_nothing_is_asked_even_with_a_pass_in_hand(self):
        run = Run(at=(0,))
        sent, run.on = len(run.wire.sent), False
        self.assertEqual((run.again(60), run.lines[-1], len(run.wire.sent), run.pass_for.asked), ("stopped", f"Reader {NUMBER}: stopped, switched off.", sent, [NUMBER]))
        self.assertFalse(run.reader.passes.has(NUMBER))

    def test_switched_off_while_it_reads_it_does_not_read_again(self):
        run = Run(at=())

        def off(*a, real=reader.status.gather, **k):
            run.on = False
            return real(*a, **k)
        with mock.patch.object(reader.status, "gather", off), mock.patch.object(run.readings, "asked_again", return_value=True):
            self.assertEqual((run.again(), run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, switched off."))
        self.assertEqual(sum(": whole, " in one for one in run.lines), 1)


class ThePassKept(unittest.TestCase):
    def test_for_fifty_minutes_at_most_and_never_into_its_last(self):
        run = Run(at=(0, 60, 49 * 60))
        self.assertEqual(run.pass_for.asked, [NUMBER])
        run.again(50 * 60)
        self.assertEqual(run.pass_for.asked, [NUMBER] * 2)
        now = [0.0]
        short = reader.Passes(lambda number: reader.Pass(ONE, 600, mb.SHOP), wall=lambda: now[0])
        short(1)
        self.assertEqual((short.has(1), short.has(2)), (True, False))
        now[0] = 600 - 2 * reader.SECONDS
        self.assertFalse(short.has(1))
        self.assertEqual(reader.PASS_SECONDS, 3000)

    def test_each_project_has_its_own(self):
        asked = []
        held = reader.Passes(lambda number: asked.append(number) or reader.Pass(ONE, 3600, f"example/p{number}"), wall=lambda: 0.0)
        self.assertEqual([held(n).name for n in (1, 2, 1, 2)], ["example/p1", "example/p2"] * 2)
        self.assertEqual((asked, "ghs_" in repr(held) + repr(vars(held))), ([1, 2], False))

    def test_one_github_no_longer_takes_is_asked_for_afresh_once(self):
        for code in (401, 403, 404):
            run = Run(at=(0,))
            run.wire.instead = lambda req: review_gate.HTTPError(req.full_url, code, "No", {}, io.BytesIO(b"")) if req.get_header("Authorization") == "Bearer " + ONE else None
            with mock.patch.object(reader.time, "sleep"):
                self.assertEqual((run.again(60), run.pass_for.asked), ("done", [NUMBER] * 2), code)
                run.wire.instead = lambda req: review_gate.HTTPError(req.full_url, code, "No", {}, io.BytesIO(b""))
                run.pass_for.asked.clear()
                with mock.patch.object(run.reader.passes, "pass_for", passes(ONE, TWO)) as more:
                    self.assertEqual((run.again(120), more.asked, run.lines[-1]), ("stopped", [NUMBER], f"Reader {NUMBER}: stopped, github said {code}."))
            self.assertEqual(run.items(), [COPY, READING])      # GitHub's "not there" alone takes nothing away


class WhatItForgets(unittest.TestCase):
    def test_at_the_offices_no(self):
        """GitHub's word takes the floor's own copy too; our own list's does not; and nothing else takes anything (D25)."""
        for word in reader.NOES:
            run = Run(at=(0,))
            for number in (NUMBER, NUMBER + 1):
                run.table.put(f"copy/{number}", {"x": 1})
            run.table.put(f"reader/copy/{NUMBER + 1}", {"x": 1})
            others = [f"copy/{NUMBER + 1}", f"reader/copy/{NUMBER + 1}"]
            run.reader.passes.pass_for = passes(reader.NoPass(word))
            run.again(51 * 60)
            self.assertEqual(run.lines[-1], f"Reader {NUMBER}: no pass, {word}.")
            self.assertEqual(run.items(), sorted(others + ([] if word in ("not installed", "suspended") else [f"copy/{NUMBER}"] if word == "not listed" else [f"copy/{NUMBER}", COPY, READING])), word)
            self.assertEqual(f"Reader {NUMBER}: forgotten." in run.lines, word in ("not installed", "suspended", "not listed"))
        self.assertEqual((reader.GONE, reader.UNLISTED), (("not installed", "suspended"), "not listed"))

    def test_a_pass_that_ends_because_the_app_is_gone_is_found_out_at_once(self):
        run = Run(at=(0,))
        run.reader.passes.pass_for = passes(reader.NoPass("not installed"))
        run.wire.instead = lambda req: review_gate.HTTPError(req.full_url, 401, "No", {}, io.BytesIO(b""))
        self.assertEqual((run.again(60), run.items()), ("no pass", []))

    def test_taken_away_as_github_says_all_that_is_kept_goes_and_nobody_elses(self):
        """What hears from GitHub deletes by `wipe`: every name the reader and the floor keep a project under, in requests AWS takes."""
        run, sizes, real = Run(at=(0,)), [], store.Memory.wipe
        for name in (f"copy/{NUMBER}", AGAIN, f"copy/{NUMBER + 99}", f"reader/copy/{NUMBER + 99}"):
            run.table.put(name, {"x": 1})
        run.table.wipe = lambda names: sizes.append(len(names)) or real(run.table, names)
        copied.wipe(run.table, [NUMBER, *range(NUMBER + 1, NUMBER + 12)])      # (six names of each)
        self.assertEqual(run.items(), [f"copy/{NUMBER + 99}", f"reader/copy/{NUMBER + 99}"])
        self.assertEqual((sum(sizes), max(sizes) <= store.WIPED), (72, True))

    def test_taken_off_by_hand_all_of_it_goes(self):
        run = Run(at=(0,))
        run.table.put(f"copy/{NUMBER}", {"x": 1})
        copied.remove(run.table, NUMBER)
        self.assertEqual(run.items(), [])

    def test_taken_off_while_a_reading_is_made_nothing_is_left(self):
        run, real = Run(at=(0,)), reader.status.gather
        for taken in (lambda: copied.remove(run.table, NUMBER), lambda: copied.wipe(run.table, [NUMBER])):      # by hand, and as GitHub says
            with mock.patch.object(reader.status, "gather", lambda *a, **k: (taken(), real(*a, **k))[1]):
                self.assertEqual((run.again(60), run.lines[-1], run.items()), ("stopped", f"Reader {NUMBER}: stopped, not kept.", []))

    def test_a_reading_under_way_when_its_turn_is_taken_from_it_leaves_nothing(self):
        for at in (1, 2):                                # before it is written, and while it is
            run, left, real = Run(at=()), [at], store.Memory.leased
            run.table.leased = lambda key: left.__setitem__(0, left[0] - 1) or (left[0] > 0 and real(run.table, key))
            run.again()
            del run.table.leased
            self.assertEqual((run.lines[-1], run.items()), (f"Reader {NUMBER}: stopped, not kept.", []), at)


class TheAllowance(unittest.TestCase):
    """Half is for the builder and the merger. Whichever says less is left: GitHub's lowest in the hour, or our own count (D24)."""

    def hour(self):
        now = [1000.0]
        return now, reader.Hour(wall=lambda: now[0])

    def said(self, left, resets=4000):
        return {"limit": 100, "remaining": left, "resets": resets}

    def test_githubs_lowest(self):
        now, hour = self.hour()
        self.assertFalse(hour.half())
        hour.note(self.said(51), False)
        self.assertFalse(hour.half())
        hour.note(self.said(50), False)
        hour.note(self.said(90), False)                  # one that arrives late raises nothing
        self.assertTrue(hour.half())
        now[0] = 4000
        self.assertFalse(hour.half())                    # the hour has ended
        hour.note(self.said(99, 7600), True)
        self.assertEqual((hour.half(), hour.lowest, hour.ours), (False, 99, 1))

    def test_our_own_count(self):
        _, hour = self.hour()
        for n in range(50):
            self.assertFalse(hour.half(), n)
            hour.note(self.said(99), True)
            hour.note(self.said(99), False)
        self.assertTrue(hour.half())

    def test_it_is_carried_from_one_reading_to_the_next_for_one_account(self):
        run = Run()
        (owner, hour), = run.reader.hours.items()
        self.assertEqual((owner, hour.ours), ("example", sum(int(re.search(r"(\d+) charged", one).group(1)) for one in run.lines if "charged" in one)))
        sent, hour.lowest = len(run.wire.sent), 2500
        self.assertEqual((run.again(52 * 60), run.lines[-1], len(run.wire.sent)), ("stopped", f"Reader {NUMBER}: stopped, half the allowance.", sent))

    def test_a_question_that_failed_is_counted(self):
        wire = Wire()
        hub = reader.Hub(mb.SHOP, reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), time.monotonic() + 60, time.monotonic, wire))
        with self.assertRaises(urllib.error.HTTPError):
            hub.get("pulls/99999")
        self.assertEqual((hub.hour.ours, hub.lost), (1, 0))


class AsAPageIs(unittest.TestCase):
    def test_they_are_read_as_a_page_is(self):
        """The same call as the page's own reading (shared.Projects._through_the_copy): seven days, events kept."""
        seen, real = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda *a, **k: seen.append((a[2], sorted(k), len(k["remembered"]))) or real(*a, **k)):
            Run()
        self.assertEqual([(days, names) for days, names, _ in seen], [(7, ["keep_events", "now", "remembered"])] * 3)
        self.assertEqual((seen[0][2], seen[1][2] > 1), (0, True))

    def test_a_project_read_in_full_asks_nothing_that_is_not_on_the_list(self):
        """With lessons kept, a release line watched and a builder whose jobs are noted, as the made-up project's own factory file has not."""
        more = mb.RULES.replace("    workflow: deploy.yml\n", "    workflow: deploy.yml\n    watch: smoke.yml\n") + "lessons:\n  file: docs/LESSONS.md\n"
        wire = Wire()
        real = wire.github.busy.answer
        wire.github.busy.answer = lambda path: (more.encode() if path == "contents/factory.yml" else {"type": "file", "path": "docs/LESSONS.md", "encoding": "base64", "size": 11, "content": base64.b64encode(b"- a lesson\n").decode()} if path.startswith("contents/docs/LESSONS") else
                                                [{"commit": {"committer": {"date": mb.at(50)}}}] if path.startswith("commits?path=") else real(path))
        reports, gather = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda *a, **k: reports.append(gather(*a, **k)) or reports[-1]):
            run = Run(wire, at=(0,))
        self.assertEqual(run.said, "done", run.lines[-3:])
        self.assertEqual(run.numbers("first")[4], 0)
        self.assertEqual(run.kept(), json.loads(json.dumps(reports[0])))
        self.assertEqual((run.kept()["lessons"]["count"], "a lesson" in json.dumps(run.kept())), (1, False))
        asked = [url for _, url, *_ in wire.sent]
        for part in ("contents/docs/LESSONS.md", "commits?path=docs/LESSONS.md", "actions/workflows/smoke.yml/runs?status=failure"):
            self.assertTrue(any(part in url for url in asked), part)


class WhatItMayAsk(unittest.TestCase):
    GOOD = {"factory file": "contents/factory.yml", "lessons file": "contents/docs/LESSONS.md", "lessons changed": "commits?path=docs/LESSONS.md&per_page=1",
            "changes": "pulls?state=open&sort=created&direction=desc&per_page=100", "change": "pulls/7", "change commits": "pulls/7/commits?per_page=100&page=1",
            "requests": "issues?state=closed&labels=feature&since=2026-12-25T00%3A00%3A00Z&per_page=100", "request": "issues/7", "comments": "issues/7/comments?per_page=100&page=2",
            "request events": "issues/7/events?per_page=100&page=1", "comment": "issues/comments/7", "statuses": f"commits/{SHA}/statuses?per_page=100&page=1",
            "checks": f"commits/{SHA}/check-runs?filter=latest&per_page=100&page=1", "notices": "check-runs/7/annotations?per_page=50",
            "runs": "actions/runs?created=%3E2026-12-25T00:00:00Z&per_page=100&page=1", "workflow runs": "actions/workflows/deploy.yml/runs?branch=main&per_page=100",
            "jobs": "actions/runs/7/jobs?per_page=100", "compared": f"compare/{SHA}...{SHA}", "commit": f"commits/{SHA}", "author access": "collaborators/alice/permission",
            "batch branch": "branches/release-1.x", "batch factory file": "contents/factory.yml?ref=" + SHA, "requests by one account": "issues?state=open&creator=github-actions%5Bbot%5D&per_page=100&page=1"}

    def test_the_list_whole(self):
        """THE GUARD: every question there is. A new kind is a reviewed change here."""
        self.assertEqual([word for word, _ in reader.QUESTIONS], list(self.GOOD))
        for word, path in self.GOOD.items():
            self.assertEqual(reader.question(path), word)
            self.assertEqual(reader.question(path, reader.RAW), word if word in ("factory file", "batch factory file") else None)
        self.assertEqual(reader.AS_WRITTEN, ("factory file", "batch factory file"))
        self.assertEqual(reader.question("actions/runs/7/jobs?per_page=100&filter=all"), "jobs")

    def test_what_is_never_asked(self):
        for path in ("", "contents/", "contents/src/app.py", "contents/factory.yml?ref=x", "contents/docs/LESSONS.md/x", "contents/docs/../.env", "contents/docs/LESSONSxmd", "contents/factoryxyml", "contents/other.yml", "contents/.github/workflows/ci.yml",
                     "zipball", "tarball/main", "actions/jobs/7/logs", "actions/runs/7/logs", "actions/runs/7/artifacts", "actions/artifacts/7/zip", "actions/secrets", "actions/variables",
                     "git/trees/" + SHA, "git/blobs/" + SHA, "git/ref/heads/main", "pulls/7/files?per_page=100", "pulls/7.diff", "hooks", "keys", "collaborators", "collaborators/alice",
                     "collaborators/alice/../bob/permission", "code-scanning/alerts", "pulls/0", "pulls/7/", "pulls/7\n", "pulls/7?x=1", "pulls/7#x", "issues/7/comments",
                     f"compare/main...{SHA}", "commits/main", f"commits/{SHA}/../../contents/x", "actions/workflows/../../../x/runs?per_page=1", "actions/runs?created=x&per_page=1&page=1&x=1",
                     "issues?state=open&labels=a&since=b&q=c&per_page=1", None, 7,
                     "branches", "branches/", "branches?per_page=100", "branches/main/protection", "branches/main/", "branches/a/b", "branches/a%2Fb", "branches/a..b", "branches/..", "branches/.a", "branches/main?x=1", "branches/main\n",
                     "branches/" + "a" * 101, "rules/branches/main", "contents/factory.yml?ref=main", "contents/factory.yml?ref=" + SHA[1:], "contents/factory.yml?ref=" + SHA.upper(), f"contents/factory.yml?ref={SHA}&x=1",
                     "contents/factory.yml?ref=refs/heads/main", "contents/docs/LESSONS.md?ref=" + SHA, "contents/src/app.py?ref=" + SHA, "contents/factory.yml?x=1&ref=" + SHA, "actions/runs/7/jobs?per_page=100&filter=latest",
                     "actions/runs/7/jobs?filter=all", "actions/runs/7/logs?per_page=1&filter=all", "actions/runs/7/attempts/1/jobs?per_page=100", "issues?state=all&creator=alice&per_page=100", "issues?state=open&creator=a/b&per_page=100",
                     "issues?state=open&creator=*&per_page=100", "issues?state=open&creator=a%2Fb&per_page=100", "issues?state=open&creator=a%5Badmin%5D&per_page=100", "issues?state=open&creator=&per_page=100", "issues?state=open&creator=alice", "issues?state=open&creator=alice&labels=x&per_page=100"):
            self.assertIsNone(reader.question(path), path)
            self.assertIsNone(reader.question(path, reader.RAW), path)
        for accept in ("application/vnd.github.diff", "application/vnd.github.patch", None, "*/*"):
            self.assertIsNone(reader.question("pulls/7", accept))

    def hub(self):
        wire = Wire()
        return wire, reader.Hub(mb.SHOP, reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), time.monotonic() + 60, time.monotonic, wire))

    def test_the_hub_has_no_other_way(self):
        wire, hub = self.hub()
        for path in ("contents/src/app.py", "git/trees/" + SHA):
            for ask in (hub.get, hub.conditional, lambda p: hub._request("GET", p, accept=reader.RAW), lambda p: hub.pages(p, 10)):
                with self.assertRaises(reader.Stop):
                    ask(path)
        for method, body in (("POST", {"a": 1}), ("PUT", None), ("PATCH", {}), ("DELETE", None), ("GET", {})):
            with self.assertRaises(reader.Stop):
                hub._request(method, "pulls/100", body)
        for name in ("redirected", "job_log", "request_once", "set_status", "raw_file"):
            self.assertFalse(hasattr(hub, name), name)
        with self.assertRaises(ValueError):
            hub.graphql("query { viewer { login } }", {})
        self.assertEqual((wire.sent, hub.graphqls), ([], 1))

    def test_what_the_hub_is_made_from_is_known(self):
        """THE GUARD: a new way to ask GitHub, in the classes this is made from, is looked at here."""
        ways = {name for cls in (review_gate.GitHub, kept.KeptHub) for name, one in vars(cls).items() if callable(one) and not name.startswith("__")}
        self.assertEqual(ways, INHERITED)

    def test_the_way_puts_the_pass_on_nothing_but_a_question_about_that_project(self):
        good = {"url": f"https://api.github.com/repos/{mb.SHOP}/pulls/100", "method": "GET", "data": None, "accept": reader.JSON, "who": "Bearer " + reader.STAND_IN}
        for change in ({}, {"url": "https://api.github.com/repos/example/other/pulls/100"}, {"url": "https://api.github.com/repos/example/ship/pulls/100"}, {"url": f"https://api.github.com/repos/{mb.SHOP}x/pulls/100"},
                       {"url": f"https://evil.example/repos/{mb.SHOP}/pulls/100"}, {"url": f"http://api.github.com/repos/{mb.SHOP}/pulls/100"}, {"url": f"https://api.github.com:444/repos/{mb.SHOP}/pulls/100"},
                       {"url": f"https://x@api.github.com/repos/{mb.SHOP}/pulls/100"}, {"url": "https://api.github.com/user"}, {"url": "https://api.github.com/graphql"},
                       {"url": good["url"] + "/merge"}, {"url": good["url"] + "?x=1"}, {"method": "POST"}, {"method": "DELETE"}, {"data": b"{}"}, {"accept": "*/*"}, {"who": "Bearer " + TWO}):
            wire, one = Wire(), {**good, **change}
            way = reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), time.monotonic() + 60, time.monotonic, wire)
            req = urllib.request.Request(one["url"], data=one["data"], method=one["method"], headers={"Accept": one["accept"], "Authorization": one["who"], "If-None-Match": '"x"', "X-More": "y"})
            if change:
                with self.assertRaises(reader.Stop):
                    way(req)
                self.assertEqual(wire.sent, [], change)
                continue
            way(req)
            (method, url, headers, data, timeout), = wire.sent
            self.assertEqual((method, url, data), ("GET", good["url"], None))
            self.assertEqual(headers, {"Accept": reader.JSON, "X-github-api-version": "2022-11-28", "User-agent": "factory-reader", "Authorization": "Bearer " + ONE, "If-none-match": '"x"'})
            self.assertLessEqual(timeout, reader.REQUEST_SECONDS)

    def test_a_redirect_is_never_followed(self):
        class Moved:
            status, reason, headers = 302, "Found", {"Location": "https://evil.example/"}

            def read(self):
                return b""
        way, asked = reader.Straight(), []
        conn = mock.Mock(sock=object(), timeout=3)
        conn.getresponse.return_value = Moved()
        way.local.held, way.local.thaws = {("https", "api.github.com"): conn}, kept.THAWS[0]
        with mock.patch.object(reader.urllib.request, "getproxies", return_value={}), mock.patch.object(reader.urllib.request, "urlopen", side_effect=AssertionError("followed")), \
                mock.patch.object(reader.signin, "straight", side_effect=lambda req, timeout: asked.append(req.full_url) or "straight"):
            self.assertEqual(way(urllib.request.Request("https://api.github.com/x"), timeout=3), "straight")
        self.assertEqual(asked, ["https://api.github.com/x"])      # (the same address again, by the opener that follows nothing)

    def test_a_connection_that_cannot_be_opened_is_said_as_the_network(self):
        way = reader.Straight()
        with mock.patch.object(reader.urllib.request, "getproxies", return_value={}), mock.patch("http.client.HTTPSConnection.connect", side_effect=ConnectionRefusedError("x")):
            with self.assertRaises(urllib.error.URLError):
                way(urllib.request.Request("https://api.github.com/x"), timeout=1)


class WhenItStops(unittest.TestCase):
    def test_at_half_the_allowance(self):
        run = Run(Wire(left=lambda n: 2500 if n >= 30 else 2600))
        self.assertEqual((run.said, run.pass_for.asked), ("stopped", [NUMBER]))
        self.assertEqual(run.lines[-1], f"Reader {NUMBER}: stopped, half the allowance.")
        self.assertLess(len(run.wire.sent), 30 + 20)     # (those already on their way)
        self.assertEqual(Run(Wire(left=lambda n: 2501)).said, "done")

    def test_at_its_time(self):
        now = [0.0]

        def clock():
            now[0] += 2
            return now[0]
        run = Run(clock=clock)
        self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, time."))
        self.assertLess(reader.SECONDS + reader.REQUEST_SECONDS, settings.TIMEOUT)

    def test_a_stop_that_a_part_of_the_reading_goes_on_without_still_stops_it(self):
        real = reader.status.gather

        def gather(gh, *a, **k):
            with mock.patch.object(reader.Hub, "half", return_value=True), contextlib.suppress(Exception):
                gh.get("pulls/100")
            return real(gh, *a, **k)
        with mock.patch.object(reader.status, "gather", gather):
            run = Run()
        self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, half the allowance."))
        self.assertTrue(any("reading first: cut short" in one for one in run.lines))

    def test_no_question_is_waited_for_longer_than_its_limit_or_than_what_is_left(self):
        for left, given, waited in ((100.0, None, reader.REQUEST_SECONDS), (100.0, 60, reader.REQUEST_SECONDS), (100.0, 3, 3), (5.0, 60, 5.0), (5.0, None, 5.0)):
            wire = Wire()
            way = reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), 1000.0 + left, lambda: 1000.0, wire)
            hub = reader.Hub(mb.SHOP, way)
            if given is None:
                hub.get("pulls/100")                     # (as a reading asks: with the hub's own patience, which is longer)
            else:
                way(urllib.request.Request(f"https://api.github.com/repos/{mb.SHOP}/pulls/100", headers={"Accept": reader.JSON, "Authorization": "Bearer " + reader.STAND_IN}), timeout=given)
            self.assertEqual([timeout for *_, timeout in wire.sent], [waited], (left, given))
        self.assertEqual(reader.REQUEST_SECONDS, 20.0)

    def test_at_any_no_from_the_office(self):
        for word in reader.NOES:
            run = Run(pass_for=passes(reader.NoPass(word)))
            self.assertEqual((run.said, run.lines[-1], run.wire.sent), ("no pass", f"Reader {NUMBER}: no pass, {word}.", []))

    def test_at_what_goes_wrong_and_says_it_in_its_own_words(self):
        loud = "ghs_secret example/private a title"
        for error, said in ((urllib.error.URLError(loud), "github not reached"), (review_gate.HTTPError(loud, 401, loud, {}, io.BytesIO(loud.encode())), "github said 401"),
                            (RuntimeError(loud), "a fault"), (KeyError(loud), "a fault")):
            with mock.patch.object(reader.time, "sleep"):
                run = Run(Wire(instead=lambda req, error=error: error))
            self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, {said}."))
            self.assertNotIn("secret", "".join(run.lines))


class WhatIsNotOnTheList(unittest.TestCase):
    """It is never sent, the reading goes on without it, and the log says its shape and nothing of the project's."""

    def asking(self, *paths, accept=reader.JSON, starts=4):
        real = reader.status.gather

        def gather(gh, *a, **k):
            for path in paths:
                with contextlib.suppress(urllib.error.HTTPError):
                    gh._request("GET", path, accept=accept)
            return real(gh, *a, **k)
        with mock.patch.object(reader.status, "gather", gather):
            run = Run()
            for _ in range(starts - 1):                  # (none is kept, so each asks everything)
                run.again()
        return run

    def test_the_rest_is_read_it_is_never_sent_and_nothing_is_kept(self):
        run = self.asking("contents/src/app.py", "git/trees/" + SHA)
        self.assertEqual((run.said, run.lines[-1], run.items()), ("stopped", f"Reader {NUMBER}: stopped, an answer is missing.", []))
        self.assertGreater(run.numbers("first")[0], 100)
        for form in ("contents/*", "git/trees/SHA"):
            self.assertEqual(run.lines.count(f"Reader {NUMBER}: not on the list first: 1 of {form}."), 4)
        self.assertEqual([url for _, url, *_ in run.wire.sent if "app.py" in url or "/git/" in url], [])

    def test_a_lessons_file_kept_elsewhere_is_said_and_nothing_is_kept(self):
        more = mb.RULES + "lessons:\n  file: docs/OTHER.md\n"
        wire = Wire()
        real = wire.github.busy.answer
        wire.github.busy.answer = lambda path: more.encode() if path == "contents/factory.yml" else real(path)
        run = Run(wire)
        self.assertEqual((run.said, run.numbers("first")[4], run.items()), ("stopped", 1, []))
        self.assertIn(f"Reader {NUMBER}: not on the list first: 1 of contents/*.", run.lines)

    def test_each_time_is_counted_and_it_has_our_own_word(self):
        run = self.asking("branches/a", "branches/b", "git/labels")
        self.assertEqual(run.numbers("first")[4], 3)
        self.assertIn(f"Reader {NUMBER}: not on the list first: 2 of branches/*.", run.lines)
        self.assertEqual(reader._why(reader.Unlisted()), "not on the list")

    def test_a_shape_holds_nothing_of_the_projects(self):
        """THE GUARD: GitHub's own words, N, SHA and *, and the names of GitHub's own parameters, whatever is asked."""
        for path, accept, said in (("branches/alice-secret", reader.JSON, "branches/*"), ("branches/a/b?secret=1", reader.JSON, "branches/*?*"), ("contents/docs/SECRET.md?ref=alice", reader.JSON, "contents/*?ref"),
                                   ("contents/factory.yml?ref=" + SHA, reader.RAW, "contents/*?ref as written"), ("pulls/7", "application/vnd.github.diff", "pulls/N in another form"),
                                   ("actions/runs/7/jobs?per_page=100&filter=all", reader.JSON, "actions/runs/N/jobs?per_page&filter"), ("actions/workflows/alice.yml/runs?actor=alice", reader.JSON, "actions/workflows/*/runs?*"),
                                   ("issues?state=open&creator=alice&per_page=100", reader.JSON, "issues?state&creator&per_page"), ("collaborators/alice/permission", reader.RAW, "collaborators/* as written"),
                                   ("compare/alice...bob", reader.JSON, "compare/*"), (f"commits/{SHA}/pulls", reader.JSON, "commits/SHA/pulls"), ("alice/secret/SHOP", reader.JSON, "*"), ("", reader.JSON, "(the repository)"),
                                   ("pulls?alice", reader.JSON, "pulls?*"), (None, reader.JSON, "*"), ("x?" + "&".join(f"secret{n}=1" for n in range(40)), reader.JSON, "*?" + "&".join("*" * 12))):
            self.assertEqual(reader.shape(path, accept), said)
        words = kept.PATH_WORDS | reader.PARAMETERS | {"N", "SHA", "*"}
        self.assertNotIn("secret", words)
        self.assertEqual(reader.PARAMETERS, {"branch", "created", "creator", "direction", "event", "filter", "head", "labels", "page", "path", "per_page", "ref", "sha", "since", "sort", "state", "status"})

    def test_many_shapes_are_said_by_how_many_more(self):
        run = self.asking(*(f"{a}/{b}" for a in ("git", "tags", "rules", "releases") for b in ("labels", "merge", "refs", "heads")), "git/labels", starts=1)
        said = [one.partition(": ")[2] for one in run.lines if "not on the list first" in one]
        self.assertEqual((len(said), said[0], said[-1]), (reader.SHAPES + 1, "not on the list first: 2 of git/labels.", "not on the list first: and 4 more shapes."))

    def test_every_line_with_a_shape_is_a_shape_and_nothing_else(self):
        """THE GUARD, of the lines a run has only where something was not on the list."""
        run = self.asking("contents/src/alice.py", "branches/bob", "issues?creator=carol&state=open")
        said = [one for one in run.lines if ": not on the list " in one]
        self.assertEqual(len(said), 12)
        for one in said:
            self.assertRegex(one, rf"\AReader {NUMBER}: not on the list (?:first|again, same pass|again, another pass|as a page does): \d+ of [A-Za-z_*()/&?,-]+(?: as written| in another form)?\.\Z")
        for never in ("alice", "bob", "carol", "src", "shop"):
            self.assertNotIn(never, "\n".join(run.lines))

    def test_refused_at_the_last_check_it_still_ends_everything(self):
        """Where the pass is put on, a question off the list is a fault of ours, and no reading goes on past it."""
        with mock.patch.object(reader, "question", lambda path, accept=reader.JSON, real=reader.question: None if path.startswith("issues/comments/") and sys._getframe(1).f_code.co_name == "__call__" else real(path, accept)):
            run = Run()
        self.assertEqual((run.said, run.lines[-1]), ("stopped", f"Reader {NUMBER}: stopped, not on the list."))


class Batching(Wire):
    """A project whose line releases in batches: the made-up busy project, and test_batch_start's three merges since the last release."""
    RULES = tbs.LINED + "    batch: {}\n"

    def __init__(self, rules=RULES, branch="main", **more):
        super().__init__(**more)
        self.github.busy = Batched(self.github.busy, rules, branch)


class Batched:
    def __init__(self, busy, rules, branch):
        self.busy, self.rules, self.branch, self.hub = busy, rules, branch, tbs.WaitHub(rules)
        for run in self.hub.runs:
            run["head_branch"] = branch

    def answer(self, path):
        if path in ("contents/factory.yml", f"contents/factory.yml?ref={HEAD}"):
            return self.rules.encode()
        if path == "branches/" + self.branch:
            return {"name": self.branch, "commit": {"sha": HEAD}}
        if path.startswith("branches/") or "?ref=" in path:
            return None
        if path.startswith("actions/workflows/deploy.yml/runs?"):
            return {"workflow_runs": self.hub.runs}
        if path.startswith("actions/runs/77/jobs?"):
            return {"jobs": [{"id": n, "status": "completed", "run_attempt": 1, **job} for n, job in enumerate(self.hub.jobs[77], 1)]}
        if path in self.hub.compares:
            return self.hub.compares[path]
        if path.startswith("issues?state=open&creator="):
            return []
        return self.busy.answer(path)


class HowABatchStands(unittest.TestCase):
    """What the first real run met (1 January 2027): how a batch stands begins at the releasing branch's tip (waiting.report)."""
    def run_it(self, wire):
        reports, real = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda *a, **k: reports.append(real(*a, **k)) or reports[-1]):
            run = Run(wire)
        return run, [next(line for line in one["lines"] if line["line"] == "api")["batch"] for one in reports]

    def test_it_is_read_each_time_and_nothing_is_missing(self):
        run, batches = self.run_it(Batching())
        self.assertEqual((run.said, run.wire.github.unknown, run.wire.github.wrote), ("done", [], []))
        self.assertEqual([(one.get("waiting"), [c["number"] for c in one.get("changes") or []], one.get("error")) for one in batches], [(2, [12, 14], None)] * 3)
        asked = [url.split(mb.SHOP + "/", 1)[1] for _, url, *_ in run.wire.sent]
        self.assertEqual({path for path in asked if "branches/" in path or "?ref=" in path or "creator=" in path},
                         {"branches/main", "contents/factory.yml?ref=" + HEAD, "issues?state=open&creator=github-actions%5Bbot%5D&per_page=100&page=1"})
        self.assertIn(f"compare/{LAST}...{HEAD}", asked)
        self.assertIn(f"compare/{LAST}...{C1}", asked)

    def test_the_branch_is_the_one_the_factory_file_names(self):
        run, batches = self.run_it(Batching(Batching.RULES.replace("branch: main", "branch: release-1.x"), "release-1.x"))
        self.assertEqual((run.said, [one.get("waiting") for one in batches]), ("done", [2] * 3))

    def test_a_branch_with_a_slash_is_not_asked_and_nothing_is_kept(self):
        run, batches = self.run_it(Batching(Batching.RULES.replace("branch: main", "branch: release/one"), "release/one"))
        self.assertEqual((run.said, run.numbers("first")[4], run.items()), ("stopped", 1, []))
        self.assertIn(f"Reader {NUMBER}: not on the list first: 1 of branches/*.", run.lines)
        self.assertEqual([url for _, url, *_ in run.wire.sent if "/branches/" in url], [])
        self.assertTrue(all(one.get("error") for one in batches))

    def hub(self, branch="main"):
        wire = Batching()
        hub = reader.Hub(mb.SHOP, reader.Way(reader.Pass(ONE, int(time.time()) + 3000, mb.SHOP), time.monotonic() + 60, time.monotonic, wire))
        hub.branch = branch
        return wire, hub

    def refused(self, hub, path, accept=reader.JSON):
        with self.assertRaises(reader.Unlisted, msg=path):
            hub._request("GET", path, accept=accept)

    def test_no_other_branch_and_none_before_the_factory_file_is_read(self):
        """THE GUARD: a shape allows any plain branch name; the hub allows one."""
        wire, hub = self.hub(None)
        self.refused(hub, "branches/main")
        self.refused(hub, "branches/None")
        hub.branch = "main"
        for path in ("branches/change-100", "branches/mai", "branches/mainx", "branches/Main"):
            self.refused(hub, path)
        self.assertEqual(wire.sent, [])
        self.assertEqual(hub.get("branches/main")["commit"]["sha"], HEAD)

    def test_the_factory_file_at_a_commit_only_at_the_tip_github_named_in_this_reading(self):
        """THE GUARD: never at a change's own head, though GitHub named that too."""
        wire, hub = self.hub()
        at_tip = "contents/factory.yml?ref=" + HEAD
        self.refused(hub, at_tip, reader.RAW)
        head = hub.get("pulls/100")["head"]["sha"]
        self.refused(hub, "contents/factory.yml?ref=" + head, reader.RAW)
        hub.get("branches/main")
        self.refused(hub, "contents/factory.yml?ref=" + head, reader.RAW)
        self.assertEqual(hub._request("GET", at_tip, accept=reader.RAW).decode(), Batching.RULES)
        self.assertEqual(sum("?ref=" in url for _, url, *_ in wire.sent), 1)
        _, other = self.hub()                            # the next reading has heard of none
        self.refused(other, at_tip, reader.RAW)

    def test_only_the_branchs_own_answer_names_its_tip(self):
        """A change's answer shaped like a branch's names none."""
        wire, hub = self.hub()
        real = wire.github.busy.answer
        wire.github.busy.answer = lambda path: {"commit": {"sha": HEAD}} if path == "pulls/100" else real(path)
        self.assertEqual(hub.get("pulls/100")["commit"]["sha"], HEAD)
        self.refused(hub, "contents/factory.yml?ref=" + HEAD, reader.RAW)

    def test_a_tip_that_is_not_a_commit_lets_nothing_in(self):
        for said in ({"commit": {"sha": "main"}}, {"commit": {"sha": SHA + "\n"}}, {"commit": {"sha": 7}}, {"commit": None}, {"commit": "x"}, [], None, "x"):
            _, hub = self.hub()
            hub._tip(json.dumps(said).encode())
            self.assertEqual(hub.tips, frozenset(), said)
        hub._tip(b"not json")
        self.assertEqual(hub.tips, frozenset())


class TheOffice(unittest.TestCase):
    GOOD = {"read": "given", "token": ONE, "expires": 1_000_000 + 3600, "name": mb.SHOP}

    def ask(self, body, status=200, headers=(), function="factory-hosted-example-reads"):
        sent = []

        def opener(req, timeout):
            sent.append((req, timeout))
            resp = io.BytesIO(body if isinstance(body, bytes) else json.dumps(body).encode())
            found = mock.MagicMock(status=status, headers=dict(headers), read=resp.read)
            found.__enter__.return_value = found
            found.__exit__.return_value = False
            return found
        return reader.Office(function, "eu-west-2", access=lambda: dict(made_up_aws.ACCESS), opener=opener, wall=lambda: 1_000_000), sent

    def test_one_signed_call_with_a_number_and_nothing_else(self):
        office, sent = self.ask(self.GOOD)
        given = office(NUMBER)
        self.assertEqual(tuple(given), (ONE, 1_003_600, mb.SHOP))
        (req, timeout), = sent
        self.assertEqual((req.get_method(), req.full_url, json.loads(req.data), timeout),
                         ("POST", "https://lambda.eu-west-2.amazonaws.com/2015-03-31/functions/factory-hosted-example-reads/invocations", {"read": NUMBER}, reader.OFFICE_SECONDS))
        self.assertEqual(req.get_header("X-amz-invocation-type"), "RequestResponse")
        self.assertIn("/eu-west-2/lambda/aws4_request", req.get_header("Authorization"))
        self.assertIs(reader.Office.__init__.__defaults__[1], reader.signin.straight)
        for shown in (repr(given), str(given), f"{given}", repr(office), repr(reader.Way(given, 0, None, Wire()))):
            self.assertNotIn(ONE, shown)

    def test_a_no_is_its_word_and_anything_else_is_unavailable(self):
        for word in reader.NOES:
            with self.assertRaises(reader.NoPass) as caught:
                self.ask({"read": word})[0](NUMBER)
            self.assertEqual(str(caught.exception), word)
        good = self.GOOD
        bad = [{"read": "a word of its own " + ONE}, {"read": "refused", "why": ONE}, {}, [], None, b"not json " + ONE.encode(), json.dumps(good).encode() + b" " * reader.LARGEST, {**good, "more": 1},
               {**good, "token": "gho_" + "a" * 36}, {**good, "token": ONE + "\r\nX: y"}, {**good, "token": None}, {**good, "expires": "soon"}, {**good, "expires": True}, {**good, "expires": 1_000_000},
               {**good, "expires": 1_000_000 + 7200}, {**good, "name": "example"}, {**good, "name": "example/.."}, {**good, "name": "example/shop/../other"}, {**good, "name": "example/shop?x"},
               {k: v for k, v in good.items() if k != "expires"}]
        for body in bad:
            with self.assertRaises(reader.NoPass) as caught:
                self.ask(body)[0](NUMBER)
            self.assertEqual((str(caught.exception), caught.exception.__cause__), ("unavailable", None))
            self.assertTrue(caught.exception.__suppress_context__ or caught.exception.__context__ is None)
        for more in ({"status": 202}, {"headers": {"X-Amz-Function-Error": "Unhandled"}}):
            with self.assertRaises(reader.NoPass):
                self.ask(good, **more)[0](NUMBER)

    def test_only_a_read_office_is_named(self):
        for name in ("", None, "factory-hosted-example-passes", "factory-hosted-example", "x/../y-reads", "arn:aws:lambda:eu-west-2:0:function:x-reads", "factory-hosted-example-reads\n"):
            with self.assertRaises(ValueError):
                self.ask(self.GOOD, function=name)


class TheHandler(unittest.TestCase):
    @staticmethod
    def named(where, environ, space, real=store.named):
        real(where, environ, space)                      # (what it refuses is refused)
        made = store.Memory()
        made.space = space
        made.put("reader/on", {"projects": [NUMBER]})
        return made

    def call(self, event, **env):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, {"AWS_REGION": "eu-west-2", "FACTORY_READ_OFFICE": "x-example-reads", "FACTORY_COPY": "dynamodb://made-up-copy", "FACTORY_HOSTED": "https://floor.example.com", "FACTORY_GITHUB_NEWS": "dynamodb://made-up-marks", **env}), \
                mock.patch.dict(reader.READY, clear=True), mock.patch.object(copied.stores, "named", self.named), mock.patch.object(reader.time, "sleep"), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            said = reader.handler(event, None)
        return said, out.getvalue() + err.getvalue()

    def test_a_number_and_nothing_else(self):
        with mock.patch.object(reader, "Reader", side_effect=AssertionError("read")):
            for event in (None, {}, [], NUMBER, {"read": str(NUMBER)}, {"read": True}, {"read": 0}, {"read": -1}, {"read": 1.0}, {"read": 10 ** 19}, {"read": None},
                          {"read": NUMBER, "name": "example/shop"}, {"read": NUMBER, "days": 90}, {"Read": NUMBER}, {"detail": {"read": NUMBER}}):
                self.assertEqual(self.call(event), ({"reader": "refused"}, "Reader: refused.\n"), event)

    def test_its_answer_is_a_fixed_word_whatever_happens(self):
        for side in (None, RuntimeError(ONE)):
            with mock.patch.object(reader.Reader, "__call__", return_value="done", side_effect=side):
                self.assertEqual(self.call({"read": NUMBER}), ({"reader": "stopped" if side else "done"}, ""))
        for env in ({"FACTORY_READ_OFFICE": ""}, {"AWS_REGION": "x.example"}, {"FACTORY_COPY": ""}, {"FACTORY_COPY": "factory-copy"}, {"FACTORY_GITHUB_NEWS": ""}, {"FACTORY_HOSTED": ""}, {"FACTORY_HOSTED": "http://floor.example.com"}):
            self.assertEqual(self.call({"read": NUMBER}, **env), ({"reader": "stopped"}, "Reader: stopped, its settings.\n"))

    def test_what_it_calls_prints_nothing_into_the_log(self):
        real = reader.status.gather

        def loud(*a, **k):
            print("a title")
            print("a title", file=sys.stderr)
            return real(*a, **k)
        wire = Wire()
        with mock.patch.object(reader, "Office", return_value=passes()), mock.patch.object(reader, "Straight", lambda: wire), mock.patch.object(reader.status, "gather", loud):
            said, log = self.call({"read": NUMBER})
        self.assertEqual(said, {"reader": "done"})
        self.assertIn(f"Reader {NUMBER}: reading first: whole, ", log)
        self.assertNotIn("title", log)


    def test_what_it_holds_in_memory_stays_while_the_copy_does(self):
        with mock.patch.dict(reader.READY, clear=True), mock.patch.dict(os.environ, {"AWS_REGION": "eu-west-2", "FACTORY_READ_OFFICE": "x-example-reads", "FACTORY_COPY": "dynamodb://made-up-copy", "FACTORY_HOSTED": "https://floor.example.com", "FACTORY_GITHUB_NEWS": "dynamodb://made-up-marks"}), \
                mock.patch.object(reader.Reader, "__call__", autospec=True, side_effect=lambda me, number: str(id(me))):
            self.assertEqual(len({reader.handler({"read": n})["reader"] for n in (1, 2, 1)}), 1)
            (one,) = reader.READY.values()
            self.assertEqual((one.readings.store.space, one.readings.store.table), (app.Site("https://floor.example.com").host, "made-up-copy"))      # as the floor names its own


class TheLog(unittest.TestCase):
    def test_numbers_and_fixed_words(self):
        """THE GUARD: every line of a whole run is one of these shapes, and nothing GitHub said is in any."""
        n, what = r"\d+(?:\.\d+)?", r"(?:first|again, same pass|again, another pass|as a page does)"
        words = "|".join(re.escape(word) for word, _ in reader.QUESTIONS)
        shapes = [r"began", rf"a pass in {n} s", rf"reading {what}: (?:whole|cut short), {n} s, processor {n} s, {n} s to what was held",
                  rf"questions {what}: {n} asked, {n} charged, {n} free, {n} failed, {n} s added up, {n} characters, {n} not on the list, {n} wanted graphql",
                  rf"connections {what}: {n} opened, {n} s added up", rf"kind {what}: (?:{words}) {n} asked, {n} charged, {n} free, {n} failed, {n} s, {n} characters",
                  rf"allowance {what}: {n} of {n} left", r"author access: (?:answered|not understood|nobody to ask about|github said \d+)",
                  rf"the reading: {n} characters, written in {n} s, opened in {n} s", rf"the copy: {n} characters, opened in {n} s", rf"drawn again: {n} s", r"done: nothing was kept"]
        run = Run()
        for line in run.lines:
            self.assertRegex(line, rf"\AReader {NUMBER}: (?:{'|'.join(shapes)})\.\Z")
        text = "\n".join(run.lines)
        for never in ("example", "shop", "alice", "bob", "carol", "ghs_", "http", "Change 1", "deploy", "cafe"):
            self.assertNotIn(never, text)

    def test_it_writes_by_one_way_its_own_items_alone_and_nothing_else(self):
        """THE GUARD (D26): the reader prints in three places, writes through copied.Readings and by no other way, and Readings writes four kinds of item, all its own."""
        tree = ast.parse(SOURCE)
        prints = [ast.unparse(one) for one in ast.walk(tree) if isinstance(one, ast.Call) and getattr(one.func, "id", "") == "print"]
        self.assertEqual(sorted(prints), ["print('Reader: refused.', file=sys.stderr, flush=True)", "print('Reader: stopped, its settings.', file=sys.stderr, flush=True)",
                                          "print(line, file=out, flush=True)"])
        calls = {getattr(one.func, "attr", getattr(one.func, "id", "")) for one in ast.walk(tree) if isinstance(one, ast.Call)}
        self.assertEqual(calls & {"open", "write", "write_text", "put", "put_if", "put_new", "delete", "wipe", "remove", "lease", "release", "named", "Copies", "store_for", "keeper", "system", "Popen", "run", "basicConfig", "getLogger", "print_exc"}, set())
        loaded = {name.name for one in ast.walk(tree) if isinstance(one, (ast.Import, ast.ImportFrom)) for name in one.names}
        self.assertEqual(loaded & {"store", "logging", "traceback", "subprocess", "shared", "app", "decide"}, set())
        self.assertEqual({one.attr for one in ast.walk(tree) if isinstance(one, ast.Attribute) and isinstance(one.value, ast.Attribute) and one.value.attr == "readings"},
                         {"take_turn", "end_turn", "asked_again", "copy", "reading", "keep", "forget"})
        self.assertEqual({one.attr for one in ast.walk(tree) if isinstance(one, ast.Attribute) and isinstance(one.value, ast.Name) and one.value.id == "copied"}, {"Readings", "Reading", "due", "stores"})
        self.assertEqual(SOURCE.count("copied.stores"), SOURCE.count("copied.stores.StoreError"))
        way = next(one for one in ast.walk(ast.parse((ROOT / "factory" / "copied.py").read_text(encoding="utf-8"))) if isinstance(one, ast.ClassDef) and one.name == "Readings")
        self.assertEqual({one.func.attr for one in ast.walk(way) if isinstance(one, ast.Call) and isinstance(one.func, ast.Attribute) and ast.unparse(one.func.value) == "self.store"}, {"get", "put", "delete", "wipe", "lease", "leased", "release"})
        run, asked = Run(at=()), []
        for name in ("put", "delete", "lease", "wipe"):
            setattr(run.table, name, lambda key, *a, real=getattr(run.table, name), name=name, **k: asked.append((name, key)) or real(key, *a, **k))
        run.again()
        run.readings.take_turn(NUMBER, "a", 60)
        run.readings.take_turn(NUMBER, "b", 60)
        run.readings.asked_again(NUMBER)
        run.readings.forget(NUMBER, floors_too=True)
        self.assertEqual({key for name, key in asked if name not in ("delete", "wipe")}, {READING, COPY, TURN, AGAIN})
        self.assertEqual({key for name, key in asked if name == "delete"}, {READING, COPY, TURN, AGAIN, f"copy/{NUMBER}", f"copy/asks/{NUMBER}"})      # (the last by the wipe below, as the store in memory does it)
        self.assertEqual([key for name, key in asked if name == "wipe"], [[f"copy/{NUMBER}", f"copy/asks/{NUMBER}"]])
        self.assertEqual(set(run.table.held), set())


class WhereThePassGoes(unittest.TestCase):
    def test_on_the_wire_and_nowhere_else(self):
        seen, real = [], reader.status.gather
        with mock.patch.object(reader.status, "gather", lambda gh, *a, **k: seen.append(gh) or real(gh, *a, **k)):
            run = Run()
        self.assertEqual({h["Authorization"] for _, _, h, _, _ in run.wire.sent}, {"Bearer " + ONE, "Bearer " + TWO})
        for reading in seen:
            self.assertEqual(reading.hub.token, reader.STAND_IN)
            self.assertNotIn("ghs_", json.dumps([reading.hub.store.kept, reading.next_copy()], default=repr))
        self.assertNotIn("ghs_", "".join(run.lines))
        self.assertNotIn("ghs_", repr(vars(run.reader)))

    def test_the_source_reads_a_pass_in_one_place(self):
        self.assertEqual(len(re.findall(r"\._pass\.token", SOURCE)), 1)

    def test_nothing_else_loads_it(self):
        for path in [*(ROOT / "factory").rglob("*.py"), *(ROOT / "hosting").glob("*.py")]:
            if path.name != "reader.py":
                self.assertNotRegex(path.read_text(encoding="utf-8"), r"import[^\n]*\breader\b|factory\.reader import", path.name)


class ThePage(unittest.TestCase):
    """docs/READER.md, held to hosting/reader_settings.py."""

    def given(self, name):
        found = re.findall(rf"```json {re.escape(name)}\n(.*?)```", PAGE, re.S)
        self.assertEqual(len(found), 1, name)
        return json.loads(found[0])

    def test_its_role_has_the_name_the_read_office_lets_in(self):
        """The office's own policy names this role, whole, and nobody else (its repository has the same test): changed here alone, the reader is refused."""
        self.assertEqual(settings.role_name("FLOOR"), "factory-floor-FLOOR-reader-lambda")
        self.assertEqual(PAGE.count("aws iam create-role --role-name factory-floor-NAME-reader-lambda "), 1)
        self.assertIn("--role arn:aws:iam::ACCOUNT:role/factory-floor-NAME-reader-lambda ", PAGE)

    def test_the_policies_whole(self):
        policies = settings.policies("ACCOUNT", "REGION", "NAME", "OFFICE", "HOST")
        self.assertEqual(list(policies), ["ask-the-read-office", "keep-its-readings", "write-own-log"])
        for name, policy in policies.items():
            self.assertEqual(self.given(name), policy)
            self.assertIn(f"--role-name {settings.role_name('NAME')} --policy-name {name} --policy-document file://{name}.json", PAGE)
            self.assertIn(f"delete-role-policy --role-name {settings.role_name('NAME')} --policy-name {name}\n", PAGE)
        self.assertEqual(PAGE.count("aws iam put-role-policy"), 3 + 1)      # (the one more: from a version that kept nothing)
        self.assertEqual(json.dumps(policies).count("*"), 3)       # the log's own streams, and the projects' numbers
        own, floors, switch = policies["keep-its-readings"]["Statement"]
        self.assertEqual((own["Action"], own["Condition"]["ForAllValues:StringLike"]), (["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], {"dynamodb:LeadingKeys": ["HOST|reader/*"]}))
        self.assertEqual((floors["Action"], floors["Condition"]["ForAllValues:StringLike"]), ("dynamodb:BatchWriteItem", {"dynamodb:LeadingKeys": ["HOST|copy/*"]}))
        self.assertEqual({k: v for k, v in floors["Condition"].items() if k not in ("ForAllValues:StringLike", "Null")},
                         {"ForAllValues:StringEquals": {"dynamodb:Attributes": ["name"]}, "StringEqualsIfExists": {"dynamodb:ReturnConsumedCapacity": "NONE"}})
        self.assertEqual((switch["Action"], switch["Resource"], switch["Condition"]), ("dynamodb:GetItem", "arn:aws:dynamodb:REGION:ACCOUNT:table/factory-floor-NAME-inbox",
                         {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["HOST|reader/on"]}, "Null": {"dynamodb:LeadingKeys": "false"}}))
        for one, more in ((own, {}), (floors, {"dynamodb:Attributes": "false"})):
            self.assertEqual((one["Resource"], one["Condition"]["Null"]), ("arn:aws:dynamodb:REGION:ACCOUNT:table/factory-floor-NAME-copy", {"dynamodb:LeadingKeys": "false", **more}))
        self.assertEqual(self.given("trust")["Statement"], [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}])
        self.assertEqual(self.given("environment"), {"Variables": settings.environment("OFFICE", "NAME", "HOST")})

    def test_the_function(self):
        for said in (f"--function-name {settings.function_name('NAME')} ", f'{{"Command": ["{settings.HANDLER}"]}}', "--architectures arm64 ",
                     f"--memory-size {settings.MEMORY} --timeout {settings.TIMEOUT} ", f"--reserved-concurrent-executions {settings.COPIES}\n",
                     f"--maximum-retry-attempts {settings.RETRIES} --maximum-event-age-in-seconds {settings.EVENT_AGE}\n", f"--retention-in-days {settings.LOG_DAYS}\n"):
            self.assertIn(said, PAGE)
        module, name = settings.HANDLER.rsplit(".", 1)
        self.assertTrue(callable(getattr(sys.modules[module], name)))

    def test_every_word_it_may_stop_with_is_explained(self):
        for word in (*reader.NOES, "half the allowance", "time", "not on the list", "github not reached", "factory file", "an answer is missing", "whose it is was not said", "another project", "not kept", "the table", "switched off", "a fault"):
            self.assertRegex(PAGE, rf"(?:`|stopped, ){re.escape(word)}`")


# Those that ask: `conditional` and `_request` are the reader's own; `get`, `pages`, `_conditional` and `_timed` come through them;
# `graphql`, `redirected`, `job_log`, `request_once`, `set_status` and `raw_file` are not there. The rest ask nothing.
INHERITED = {"_request", "get", "pages", "conditional", "_conditional", "_timed", "graphql", "redirected", "job_log", "request_once", "set_status", "raw_file",
             "_url", "_note", "low", "start_counting"}

if __name__ == "__main__":
    unittest.main()
