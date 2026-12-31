"""What a hosted floor says in its log of what its own work takes, only while readings are measured (factory/measure.py):
on the made-up Lambda floor, with the real reading of the made-up busy project, with the stored copy and without."""
import os
import pathlib
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from factory import app, config, copied, kept, measure, on_lambda, review_gate, shared, status, store  # noqa: E402
REAL_HUB, REAL_GATHER, REAL_PARSE, REAL_COST, REAL_NAMED = kept.KeptHub, status.gather, config.parse, app.Projects.cost, store.named      # (before a fixture replaces them)
import made_up_busy as mb  # noqa: E402
import test_listed as tl  # noqa: E402
import test_on_lambda as lam  # noqa: E402

SHOP = tl.SHOP
COPY = {"FACTORY_COPY": "dynamodb://factory-floor"}
NUMBER = r"\d+(?:\.\d+)?"


class Floor(tl.Floor):
    def __init__(self, test, **settings):
        super().__init__(test, **settings)
        self.busy = mb.Busy()
        self.busy.repo.update(id=tl.REPOS[SHOP][0], private=False, visibility="public")
        self.wire = mb.GitHub(self.busy)

        def named(*a, **k):
            found = REAL_NAMED(*a, **k)
            found.clock = lambda: self.wall[0]
            return found
        now = lambda: mb.datetime.datetime.fromtimestamp(self.wall[0], mb.datetime.timezone.utc)      # noqa: E731
        for patch in (mock.patch.object(store, "named", named), mock.patch.object(app.config, "parse", REAL_PARSE), mock.patch.object(app.Projects, "cost", REAL_COST),
                      mock.patch.object(kept, "KeptHub", lambda name, token, held=None, opener=None: REAL_HUB(name, token, held or kept.Store(), opener=self.wire)),
                      mock.patch.object(app.status, "gather", lambda *a, **k: REAL_GATHER(*a, **{**k, "now": now()}))):
            patch.start()
            test.addCleanup(patch.stop)
        self.wall[0] = mb.NOW.timestamp()
        self.copy = self.new_copy()
        self.mine = self.sign_in()[2]

    def reading(self, later=1):
        """A reading asked for by a page and made by a run of the jobs. -> the lines it left in the log."""
        self.later(later)
        for room in self.copy.signins.rooms.values():
            room.clock = lambda: self.wall[0]
        before = len(self.world.log())
        self.about(self.mine, SHOP, "state")
        self.copy(tl.named(SHOP))
        return [line for line in self.world.log()[before:].splitlines() if line.startswith("Measured")]


def of(lines, what):
    return [line for line in lines if line.startswith(f"Measured {what}")]


class WhatIsSaid(unittest.TestCase):
    def test_a_reading_its_questions_by_kind_a_draw_and_the_copy(self):
        floor = Floor(self, FACTORY_MEASURE_READINGS="1", **COPY)
        for later in (1, 900):             # (the first pays for everything, which holds the next back 820 seconds)
            floor.wire.counted()
            lines = floor.reading(later)
            paid, free = floor.wire.counted()
            (reading,), (draw,), (copy,) = of(lines, "reading of"), of(lines, "draw of"), of(lines, "copy of")
            found = re.fullmatch(rf"Measured reading of {SHOP}: {NUMBER} s, processor {NUMBER} s; (\d+) asked, (\d+) charged, (\d+) free, 0 failed, {NUMBER} s of them added up", reading)
            self.assertIsNotNone(found, reading)
            # (the door asks about the repository itself as well, before the reading begins)
            self.assertLessEqual(paid + free - 3, int(found[1]))
            self.assertLessEqual(int(found[1]), paid + free)
            self.assertEqual(int(found[1]), int(found[2]) + int(found[3]))
            self.assertRegex(draw, rf"^Measured draw of {SHOP}: {NUMBER} s, processor {NUMBER} s; [1-9]\d+ answers held, 0 not held$")
            held = REAL_NAMED("dynamodb://factory-floor", os.environ, space=lam.HOST).get(copied.key(tl.REPOS[SHOP][0]))
            self.assertRegex(copy, rf"^Measured copy of {SHOP}: \d+ characters packed, \d+ answers, opened in {NUMBER} s$")
            if held is not None:
                self.assertIn(f" {len(held.value['answers'])} characters", copy)
            by_kind = "; ".join(line.partition(": ")[2] for line in of(lines, "questions of")).split("; ")
            sums = [0, 0, 0, 0]
            for one in by_kind:
                said = re.fullmatch(rf"([a-zA-Z/*()\- ]+?) (\d+) asked (\d+) charged (\d+) free (\d+) failed {NUMBER} s", one)
                self.assertIsNotNone(said, one)
                self.assertTrue(set(re.split("[/]", said[1])) <= kept.PATH_WORDS | {"N", "SHA", "*", "graphql", "(the repository)"}, one)
                sums = [a + int(b) for a, b in zip(sums, said.groups()[1:])]
            self.assertEqual(sums, [int(found[1]), int(found[2]), int(found[3]), 0])
            self.assertLessEqual(max(map(len, lines)), app.LOG_MOST)

    def test_a_floor_without_the_copy_says_the_rest(self):
        floor = Floor(self, FACTORY_MEASURE_READINGS="1")
        lines = floor.reading()
        self.assertEqual((len(of(lines, "reading of")), len(of(lines, "draw of")), of(lines, "copy of")), (1, 1, []))
        self.assertIn(", 0 not held", of(lines, "draw of")[0])

    def test_nothing_of_the_project_but_its_name(self):
        floor = Floor(self, FACTORY_MEASURE_READINGS="1", **COPY)
        said = "\n".join(floor.reading())
        for private in ("Change ", "Request ", "alice", "bob", "carol", "change-1", "deploy.yml", "feature", mb.sha(100, 3), *floor.world.gh.issued):
            self.assertNotIn(private, said)

    def test_the_draw_is_of_the_same_page_and_asks_nobody(self):
        floor, drawn = Floor(self, FACTORY_MEASURE_READINGS="1", **COPY), []
        real = app.status.gather
        with mock.patch.object(app.status, "gather", lambda *a, **k: drawn.append((real(*a, **k), len(floor.wire.asked))) or drawn[-1][0]):
            floor.reading()
        (first, asked), (again, after) = drawn
        self.assertEqual((again, after), (first, asked))

    def test_it_is_drawn_after_another_reading_may_begin_and_a_draw_that_fails_changes_nothing(self):
        floor, seen = Floor(self, FACTORY_MEASURE_READINGS="1", **COPY), []

        def reading(*a):
            seen.append((floor.jobs(SHOP), floor.copy.signins.store.leased(f"job/reading/{tl.kept_as(SHOP, tl.REPOS[SHOP][0])}")))
            raise RuntimeError("words of its own")
        with mock.patch.object(measure, "reading", reading):
            self.assertEqual(floor.reading(), [])
        self.assertEqual(seen, [([], False)])
        self.assertEqual(len(floor.about(floor.mine, SHOP, "state")[1]["open"]), 12)

    def test_graphql_and_what_fails_are_counted_too(self):
        with mock.patch.dict(os.environ, {kept.MEASURE: "1"}):
            hub = REAL_HUB(SHOP, "t", kept.Store(), opener=mb.GitHub(mb.Busy()))
        with mock.patch.object(review_gate.GitHub, "graphql", lambda *a: {"data": 1}):
            self.assertEqual(hub.graphql("q", {}), {"data": 1})
        with self.assertRaises(kept.urllib.error.HTTPError):
            hub.get("issues/999")
        self.assertEqual({kind: (sent, failed) for kind, (sent, _, failed) in hub.spent.items()}, {"graphql": (1, 0), "issues/N": (1, 1)})
        self.assertRegex(measure.questions(hub.kinds, hub.spent)[0], r"^2 asked, 0 charged, 0 free, 1 failed, ")

    def test_long_ones_go_on_as_many_lines_as_they_need(self):
        parts = [f"{n} " + "x" * 90 for n in range(20)]
        found = measure.lines("Head: ", parts)
        self.assertLessEqual(max(map(len, found)), app.LOG_MOST)
        self.assertEqual("; ".join(line[len("Head: "):] for line in found).split("; "), parts)


class ACopyOnLambda(unittest.TestCase):
    def test_its_start_and_then_a_line_for_every_fifty_events(self):
        floor = tl.Floor(self, FACTORY_MEASURE_READINGS="1")
        copy = floor.world.copy()                        # one that has just started
        before = len(floor.world.log())
        mine = floor.sign_in(copy)[2]
        self.assertRegex(floor.world.log()[before:], rf"Measured start: loaded in {NUMBER} s, built in {NUMBER} s, first answered in {NUMBER} s \(other\)\n")
        before = len(floor.world.log())
        floor.about(mine, SHOP, "state", copy)
        copy(tl.named(SHOP))
        for _ in range(measure.EVENTS):
            floor.about(mine, SHOP, "version", copy)
        lines = of(floor.world.log()[before:].splitlines(), "")
        self.assertEqual(len(of(lines, "start")), 0)
        (events,) = of(lines, "events")
        each = rf", {NUMBER} s on average, {NUMBER} s at the longest"
        self.assertRegex(events, rf"^Measured events: jobs 1{each}; other 1{each}; state 1{each}; version 47{each}$")


class OffItIsNotThere(unittest.TestCase):
    def test_no_line_no_draw_and_nothing_more_counted(self):
        for value in (None, "0", "true"):
            floor, drawn = Floor(self, **COPY, **({"FACTORY_MEASURE_READINGS": value} if value else {})), []
            real = app.status.gather
            with mock.patch.object(app.status, "gather", lambda *a, **k: drawn.append(1) or real(*a, **k)):
                self.assertEqual(floor.reading(), [])
            self.assertEqual(len(drawn), 1)
            self.assertNotIn("Measured", floor.world.log())
            self.assertIsNone(kept.KeptHub(SHOP, "t").spent)

    def test_the_module_is_loaded_only_when_it_is_wanted(self):
        done = subprocess.run([sys.executable, "-c", "import sys; from factory import app, on_lambda, shared; print('factory.measure' in sys.modules)"], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "False"), done.stderr)
        self.assertGreater(on_lambda.LOADED, 0)
        self.assertFalse(hasattr(shared, "measure"))


if __name__ == "__main__":
    unittest.main()
