"""The page opened from what the reader kept (docs/READER.md): who is shown it, when it is not used, what starts the reader
(factory/wake.py), its one switch, and that nothing is decided from it. Made-up projects only."""
import ast
import io
import json
import pathlib
import re
import subprocess
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_busy as mb  # noqa: E402
import test_copied as tc  # noqa: E402
import test_github_events as te  # noqa: E402
import test_listed as tl  # noqa: E402
import test_reader as tr  # noqa: E402
from factory import app, copied, news, reader, shared, store, wake  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
READER = "factory-floor-example-reader"


class Floor(tc.Floor):
    """A floor whose project the reader is switched on for; `starts`: the numbers it was started for."""

    def __init__(self, *a, on=(1,), **k):
        super().__init__(*a, **k)
        self.marks, self.starts = store.Memory(self.clock), []
        self.room.news = news.News(self.marks, clock=self.clock)
        self.switch(on)
        self.room.copies.wake = Started(self)
        self.readings = copied.Readings(self.table, clock=self.clock)

    def switch(self, on):
        self.marks.put(wake.SWITCH, {"on": bool(on)})

    def keeps(self, title="From the reader", number=1, of=(mb.SHOP, True), **more):
        """The reader has just kept a reading."""
        report = {**self.made, "as_of": shared.time.strftime("%Y-%m-%dT%H:%M:%SZ", shared.time.gmtime(self.clock())), **more}
        report["open"] = [{**report["open"][0], "title": title}, *report["open"][1:]]
        self.readings.take_turn(number, "r", 60)
        assert self.readings.keep(number, list(of), report, {}, self.clock(), self.clock())
        self.readings.end_turn(number, "r")
        self.at[0] += 3                                  # (past OPENED)

    made = None

    def shown(self):
        """(the first open change's title, is a newer one being made), as the page is given them."""
        with self.timed():
            state = self.projects.state(mb.SHOP)
        return state["open"][0]["title"], bool(state.get("reading"))


class Started(wake.Wake):
    def __init__(self, floor):
        super().__init__(READER, "eu-west-2", floor.marks, lambda text: None)
        self.floor = floor

    def __call__(self, numbers):
        self.floor.starts += wake.switched_on(self.store, numbers)


def setUpModule():
    floor = tc.Floor()
    Floor.made = floor.reading()[0]


TITLE = "From the reader"


class ThePage(unittest.TestCase):
    def setUp(self):
        self.floor = Floor()

    def keeps(self, **more):
        self.floor.projects._still_let_in(mb.SHOP)
        self.floor.keeps(of=(mb.SHOP, self.floor.projects.repository[1] is True), **more)
        self.floor.wire.asked.clear()

    def own(self):
        """The page is the person's own reading of GitHub."""
        title, _ = self.floor.shown()
        self.assertNotEqual(title, TITLE)
        self.assertTrue(any("pulls" in path for path in self.floor.wire.asked))

    def test_it_opens_from_the_reading_and_github_is_asked_nothing_about_the_project(self):
        self.keeps()
        with mock.patch.object(self.floor.projects, "_for_the_history", return_value=False):
            self.assertEqual(self.floor.shown(), (TITLE, False))
            version = self.floor.projects.version(mb.SHOP)
        self.assertTrue(version["version"])
        self.assertEqual([path for path in self.floor.wire.asked if "pulls" in path or "issues" in path], [])
        self.assertEqual(self.floor.starts, [])

    def test_a_newer_one_moves_the_page(self):
        self.keeps()
        with mock.patch.object(self.floor.projects, "_for_the_history", return_value=False):
            first = self.floor.projects.version(mb.SHOP)["version"]
            self.floor.at[0] += 30
            self.keeps(title="Newer")
            self.assertEqual(self.floor.shown(), ("Newer", False))
            self.assertNotEqual(self.floor.projects.version(mb.SHOP)["version"], first)

    def test_the_door_is_first_and_nothing_is_opened_for_somebody_not_let_in_or_who_may_only_read(self):
        self.keeps()
        opened = []
        with mock.patch.object(self.floor.table, "get", lambda key: opened.append(key)):
            self.floor.busy.repo["permissions"] = {"admin": False, "push": False, "pull": True}
            self.floor.room.allowed = (*self.floor.room.allowed, "read")
            self.floor.projects.kept.clear()
            self.own()
            self.assertEqual(self.floor.projects.standing, "read")
            self.floor.busy.repo = None
            self.floor.projects.kept.clear()
            with self.assertRaises(app.CannotAnswer):
                self.floor.shown()
        self.assertEqual((opened, self.floor.starts), ([], []))

    def test_access_taken_away_is_found_out_at_the_next_change_of_the_page(self):
        self.keeps()
        self.assertEqual(self.floor.shown()[0], TITLE)
        self.floor.busy.repo = None
        self.floor.at[0] += app.KEPT_SECONDS
        for asks in (self.floor.projects.state, self.floor.projects.version, self.floor.projects.history):
            with self.assertRaises(app.CannotAnswer):
                asks(mb.SHOP)

    def test_one_of_another_number_name_or_audience_is_not_used(self):
        self.floor.projects._still_let_in(mb.SHOP)
        public = self.floor.projects.repository[1] is True
        for number, of in ((2, (mb.SHOP, public)), (1, ("example/before", public)), (1, (mb.SHOP, not public))):
            self.floor.keeps(number=number, of=of)
            self.own()
            self.assertEqual(set(self.floor.starts), {1})      # (the number GitHub gave at the door)

    def test_switched_off_the_page_is_the_persons_own_at_once_and_nothing_is_started(self):
        for on in (False, None, "yes"):
            floor = self.floor = Floor()
            self.keeps()
            self.assertEqual(floor.shown()[0], TITLE)
            floor.marks.put(wake.SWITCH, {"on": on})
            floor.projects.kept.pop((mb.SHOP, "report"), None)
            floor.starts.clear()
            with mock.patch.object(copied.Readings, "last", side_effect=AssertionError("opened")):
                self.assertNotEqual(floor.shown()[0], TITLE)
            self.assertEqual(floor.starts, [])

    def test_a_project_never_read_is_begun_when_the_projects_are_listed_and_one_that_was_is_not(self):
        for _ in range(2):
            self.floor.projects.begin(mb.SHOP)
        self.assertEqual(self.floor.starts, [1])
        self.floor = Floor()
        self.keeps()
        self.floor.projects.begin(mb.SHOP)
        self.assertEqual(self.floor.starts, [])

    def test_the_list_of_projects_says_what_waits_in_a_reading_this_copy_never_made(self):
        self.keeps()
        people = app.Floors.__new__(app.Floors)
        people.floors = {mb.SHOP: self.floor.projects}
        self.assertIsNone(app.kept_reading(self.floor.projects))      # nothing in this copy's memory
        listed = app.with_summaries(people, {"projects": [{"id": mb.SHOP}]})
        self.assertEqual(listed["projects"][0]["summary"], app.summary_of(self.floor.readings.reading(1, [mb.SHOP, self.floor.projects.repository[1] is True])))
        self.assertEqual(self.floor.wire.asked, [])

    def test_with_no_reader_the_list_says_it_from_the_kept_history(self):
        self.floor.switch(False)
        self.floor.shown()
        floor = self.floor.projects
        del floor.kept[(mb.SHOP, "report")]
        self.floor.room.newest = None
        self.floor.wire.asked.clear()
        self.assertEqual(app.summary_of(floor.last_reading(mb.SHOP))["merge"], app.summary_of(Floor.made)["merge"])
        self.assertEqual(self.floor.wire.asked, [])

    def test_something_came_since_the_reader_is_started_once_and_the_page_says_so(self):
        self.keeps()
        self.floor.told(changes=[1])
        self.floor.at[0] += 6                            # (past what a floor remembers of the marks, and shared.COPIED_SECONDS)
        for _ in range(5):
            self.assertEqual(self.floor.shown(), (TITLE, True))
            self.floor.at[0] += 3
        self.assertEqual(self.floor.starts, [1])
        self.keeps(title="Newer")
        with mock.patch.object(self.floor.projects, "_for_the_history", return_value=False):
            self.assertEqual(self.floor.shown(), ("Newer", False))

    def test_nothing_checked_for_a_quarter_of_an_hour_it_opens_at_once_and_the_reader_is_started(self):
        self.keeps()
        with mock.patch.object(self.floor.projects, "_for_the_history", return_value=False):
            self.floor.at[0] += shared.READER_QUIET - 10
            self.assertEqual((self.floor.shown(), self.floor.starts), ((TITLE, False), []))
            self.floor.at[0] += 8 * 3600
            self.assertEqual((self.floor.shown(), self.floor.starts), ((TITLE, True), [1]))

    def test_a_reader_that_makes_no_newer_one_is_given_up_on_and_tried_again(self):
        self.keeps()
        self.floor.at[0] += 901
        self.assertEqual(self.floor.shown(), (TITLE, True))
        self.floor.at[0] += shared.READER_WAIT
        self.own()
        self.assertEqual(self.floor.starts, [1, 1])

    def test_after_a_decision_it_is_not_used_until_there_is_a_newer_one(self):
        self.keeps()
        self.assertEqual(self.floor.shown()[0], TITLE)
        self.floor.projects.watch(mb.SHOP)
        self.own()
        self.floor.at[0] += 30
        self.keeps(title="After it")
        self.assertEqual(self.floor.shown()[0], "After it")

    def test_refresh_reads_github_when_nobody_reads_already(self):
        self.keeps()
        with mock.patch.object(self.floor.projects, "_for_the_history", return_value=False):
            self.assertEqual(self.floor.shown(), (TITLE, False))
            self.floor.projects.forget(mb.SHOP)
            self.own()

    def test_what_a_floor_has_opened_is_for_that_name_and_audience_alone(self):
        self.keeps()
        project, copies = self.floor.projects, self.floor.room.copies
        number, of = copies._door(project, mb.SHOP)
        self.assertIsNotNone(copies.behind(project, mb.SHOP)[0])
        with mock.patch.object(copies, "_door", return_value=(number, [of[0], not of[1]])):
            self.assertIsNone(copies.behind(project, mb.SHOP)[0])

    def test_refresh_reads_github_and_the_older_one_does_not_come_back(self):
        self.keeps()
        self.floor.room.wait_for = lambda kind, seconds: None      # (the day's own reading is being made, and nobody here makes it)
        self.assertEqual(self.floor.shown()[0], TITLE)
        self.floor.at[0] += 30
        self.floor.projects.forget(mb.SHOP)
        self.own()
        self.assertNotEqual(self.floor.shown()[0], TITLE)

    def test_there_is_none_yet_or_the_table_does_not_answer(self):
        self.own()
        self.assertEqual(self.floor.starts, [1])
        self.floor = Floor()
        self.keeps()
        with mock.patch.object(self.floor.table, "get", side_effect=store.Unreachable("x")):
            self.own()

    def test_the_history_has_a_reading_of_the_persons_own_once_a_day(self):
        self.keeps()
        kicks = self.floor.room.kick = mock.Mock()
        self.assertEqual(self.floor.shown(), (TITLE, False))
        self.assertEqual((kicks.call_count, list(self.floor.room.look()["jobs"])), (1, ["reading"]))
        with self.floor.timed():
            self.floor.projects.run("reading")
        self.assertTrue(self.floor.room.history.reading["open"])
        kicks.reset_mock()
        self.floor.at[0] += 30
        self.keeps()
        self.assertEqual(self.floor.shown(), (TITLE, False))
        self.assertEqual((kicks.call_count, self.floor.room.look()["jobs"]), (0, {}))


class TheReaderAndTheFloor(unittest.TestCase):
    """The two halves together: what the real reader keeps is what the floor's own door opens."""

    def test_of_a_public_project_and_a_private_one_and_when_that_changes(self):
        for private in (False, True):
            floor, wire = Floor(), tr.Wire()
            wire.number = 1

            def sees(private, where=(floor, wire)):      # what GitHub says to the person at the door, and to the reader
                where[0].busy.repo["private"] = where[1].private = private
                where[0].projects.kept.pop((mb.SHOP, "access"), None)
                where[0].at[0] += 20
            read = reader.Reader(tr.passes(), floor.readings, lambda number: True, say=[].append, inner=lambda wire=wire: wire, wall=floor.clock, sleep=lambda seconds: None)
            for now in (private, not private, private):
                sees(now)
                if now is not private or floor.readings.reading(1, [mb.SHOP, not private]):
                    self.assertIsNone(floor.room.copies.behind(floor.projects, mb.SHOP)[0])      # what was read before it changed is not opened
                self.assertEqual(read(1), "done")
                floor.at[0] += 3
                report, at, _ = floor.room.copies.behind(floor.projects, mb.SHOP)
                self.assertEqual((report["repository"], at > 0), (mb.SHOP, True), now)
                with mock.patch.object(floor.projects, "_for_the_history", return_value=False):
                    self.assertEqual(floor.shown(), (report["open"][0]["title"], False))


class NothingIsDecidedFromIt(tc.NothingIsDecidedFromTheCopy):
    """Every guard on deciding again, on a floor whose page is opened from the reader's reading."""

    @staticmethod
    def copying(tokens, hub, histories, deciding, opener, clock, whoami):
        made = tc.NothingIsDecidedFromTheCopy.copying(tokens, hub, histories, deciding, opener, clock, whoami)
        room, real, wakes = made.room, made._read, mock.Mock(on=lambda number: True)
        room.copies.wake, readings = wakes, copied.Readings(room.copies.store, clock)

        def read(*a, **k):                               # what a person's own reading found, the reader has kept too: what is shown from then on is the reader's
            report = real(*a, **k)
            NothingIsDecidedFromIt.kept += 1
            readings.take_turn(1, "r", 60)
            readings.keep(1, [mb.SHOP, made.repository[1] is True], report, {}, clock(), clock())
            return report
        made._read = read
        return made
    kept = 0

    @classmethod
    def tearDownClass(cls):
        assert cls.kept


class WhatStartsIt(unittest.TestCase):
    def setUp(self):
        self.marks, self.sent, self.said = store.Memory(), [], []
        self.wake = wake.Wake(READER, "eu-west-2", self.marks, self.said.append, access=lambda: {"id": "AKIDEXAMPLE", "secret": "made-up", "token": "", "until": None}, opener=self.answer)

    def answer(self, req, timeout):
        self.sent.append((req.get_method(), req.full_url, json.loads(req.data), req.get_header("X-amz-invocation-type"), timeout))
        return io.BytesIO(b"")

    def test_the_request_to_the_byte_and_once_for_each(self):
        self.wake([7, 7, 8])
        url = f"https://lambda.eu-west-2.amazonaws.com/2015-03-31/functions/{READER}/invocations"
        self.assertEqual(self.sent, [("POST", url, {"read": n}, "Event", wake.TIMEOUT) for n in (7, 8)])

    def test_it_never_raises_and_says_one_line(self):
        self.wake.opener = mock.Mock(side_effect=urllib.error.URLError("a secret"))
        self.wake([7])
        self.assertEqual(self.said, ["reader: 7 could not be started"])

    def test_it_is_on_for_every_project_until_it_is_switched_off_for_them_all(self):
        for held, on in ((None, [7, 8]), ({"projects": [7]}, [7, 8]), ({"on": True}, [7, 8]), ({"on": False}, []), ({"on": "no"}, [])):
            self.marks.put(wake.SWITCH, held) if held is not None else None
            self.assertEqual(wake.switched_on(self.marks, [7, 8, 7]), on, held)
        self.marks.delete(wake.SWITCH)
        self.assertTrue(self.wake.on(7))
        with mock.patch.object(self.marks, "get", side_effect=store.Unreachable("x")):
            self.assertFalse(self.wake.on(7))

    def test_it_is_looked_at_every_time(self):
        self.assertTrue(self.wake.on(7))
        self.marks.put(wake.SWITCH, {"on": False})
        self.assertFalse(self.wake.on(7))

    def test_the_floor_and_what_hears_from_github_can_name_no_office(self):
        """THE GUARD (D4, D26): what they start is a function called a floor's reader, and no read office is called that; and no word of
        an office, its setting or its module is in either, nor in what starts the reader."""
        for name in ("example-reads", "x-example-reads", "factory-floor-example-reads", "factory-floor-example", "factory-floor-example-reader-reads", "arn:aws:lambda:eu-west-2:1:function:" + READER, READER + "\n", ""):
            with self.assertRaises(ValueError, msg=name):
                wake.Wake(name, "eu-west-2", self.marks, print)
            self.assertIsNone(wake.made({"FACTORY_READER": name, "AWS_REGION": "eu-west-2"}, self.marks, self.said.append), name)
        for name in ("wake.py", "app.py", "shared.py", "copied.py", "github_events.py", "on_lambda.py", "served.py"):
            source = (ROOT / "factory" / name).read_text(encoding="utf-8")
            self.assertNotIn("FACTORY_READ_OFFICE", source, name)
            self.assertNotRegex(source, r"\bOffice\(|-reads\b", name)
        tree = ast.parse((ROOT / "factory" / "wake.py").read_text(encoding="utf-8"))
        self.assertEqual(sum(isinstance(one, ast.Call) and ast.unparse(one.func) == "self.opener" for one in ast.walk(tree)), 1)
        named = {path.name for path in (ROOT / "factory").glob("*.py") if re.search(r"FACTORY_READER\b", path.read_text(encoding="utf-8"))}
        self.assertEqual(named, {"wake.py", "app.py", "github_events.py"})


class WhatHearsFromGitHub(unittest.TestCase):
    def setUp(self):
        self.endpoint, self.started = te.Endpoint(), []
        self.endpoint.door.wake = lambda numbers: numbers and self.started.append((list(numbers), sorted(key for key in self.endpoint.marks.held if key.startswith("seen/"))))

    def test_what_happened_starts_it_once_the_delivery_is_kept(self):
        for n, (name, what, _) in enumerate(te.MARKS, 1):
            self.started.clear()
            self.assertEqual(self.endpoint.send(name, what, n=n), 202)
            if what["action"] in te.ge.GONE.get(name, ()):
                self.assertEqual(self.started, [], name)      # (taken away: nothing reads it again)
                continue
            (numbers, seen), = self.started
            self.assertEqual((set(numbers), f"seen/{te.guid(n)}" in seen), ({te.NUMBER}, True), name)

    def test_one_that_is_hidden_from_now_on_is_not_read(self):
        self.endpoint.records.put(te.served.key(te.SHOP), te.served.record(te.SHOP, te.NUMBER, "public", False, None))
        for n, (name, what) in enumerate((("repository", te.event(action="privatized")), ("push", te.event())), 1):
            self.assertEqual((self.endpoint.send(name, what, n=n), self.started), (202, []))

    def test_what_is_dropped_starts_nothing(self):
        self.endpoint.send("push", te.event())
        self.started.clear()
        for name, what, n in (("star", te.event(), 2), ("push", te.event(installation=5), 3), ("push", te.event(repository=("example/other", 99)), 4), ("push", te.event(), 1)):
            self.endpoint.send(name, what, n=n)
        self.assertEqual(self.started, [])


class Settings(unittest.TestCase):
    def test_a_floor_without_it_loads_nothing_of_it(self):
        done = subprocess.run([sys.executable, "-c", "import sys; from factory import app, on_lambda, shared, served; print('factory.wake' in sys.modules)"], cwd=ROOT, capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "False"), done.stderr)

    def test_a_floor_given_one_starts_that_one_and_needs_the_copy_and_the_marks(self):
        both = {**tc.COPY, "FACTORY_GITHUB_NEWS": "dynamodb://factory-floor", "FACTORY_READER": READER}
        for lacking in (None, "FACTORY_COPY", "FACTORY_GITHUB_NEWS"):
            floor = tl.Floor(self, **{name: said for name, said in both.items() if name != lacking})
            floor.about(floor.sign_in()[2], tl.SHOP, "state")
            for room in floor.copy.signins.rooms.values():
                made = room.copies.wake if room.copies is not None else None
                self.assertEqual(made.function if made else None, None if lacking else READER)
                self.assertTrue(made is None or made.store is room.news.store)

    def test_a_receiver_given_one_has_it_and_a_wrong_name_stops_no_delivery(self):
        marks = store.Memory()
        for name, wanted in ((READER, True), ("example-reads", False), ("", False)):
            said = []
            made = wake.made({"FACTORY_READER": name, "AWS_REGION": "eu-west-2"}, marks, said.append)
            self.assertEqual((made is not None, len(said)), (wanted, int(name == "example-reads")))
            self.assertNotIn("reads", "".join(said).replace("reader", ""))


if __name__ == "__main__":
    unittest.main()
