"""Which projects a hosted floor serves (factory/served.py): the record kept in the store, the rules a later version
applies with it, the fixed list a floor is given today, and the command that keeps the records. Everything fails
closed. DynamoDB is made up (made_up_aws.py)."""
import contextlib
import io
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
from factory import app, served, store  # noqa: E402

T0 = 1_800_000_000.0
GOOD = {"format": 1, "id": "Example/Shop", "repo": 123456, "show": "always", "decide": False}
# Every family of names the floor already keeps in its store (shared.py; docs/SERVERLESS.md), and the two plain names.
FAMILIES = ("attempt/", "wrong/", "session/", "refused/", "caller/", "room/", "asked/", "turns/", "asking/", "renewing/", "acting/", "job/", "made/", "begun/", "progress/")
PLAIN = ("house", "usual")


class Clocked(unittest.TestCase):
    def setUp(self):
        self.now = [T0]
        self.store = store.Memory(clock=lambda: self.now[0])
        self.listed = served.Listed(self.store, clock=lambda: self.now[0])

    def later(self, seconds):
        self.now[0] += seconds


class TheKey(unittest.TestCase):
    def test_a_project_is_kept_under_project_and_its_name_in_small_letters(self):
        self.assertEqual(served.key("Example/Shop"), "project/example/shop")
        self.assertEqual(served.key("example/shop"), served.key("EXAMPLE/SHOP"))
        for name in ("a.b/c-d", "a_b/c.d.e", "-x/_y", "0/9", "own.er/re-po_.git"):
            self.assertEqual(served.key(name), "project/" + name.lower())
            self.assertTrue(store.KEY.fullmatch(served.key(name)), name)       # the store's own rule, unloosened

    def test_the_longest_names_fit_the_store(self):
        longest = "O" + "w" * 99 + "/" + "R" + "e" * 99
        self.assertTrue(app.PROJECT.fullmatch(longest))
        self.assertTrue(store.KEY.fullmatch(served.key(longest)))
        self.assertTrue(store.KEY.fullmatch("floor.example.com|" + served.key(longest)))
        self.assertIsNone(served.key(longest + "e"))

    def test_what_is_not_a_project_has_no_key(self):
        for bad in ("", "shop", "a/b/c", "../x", "./x", "a/.b", ".a/b", "a /b", "a/b ", "a/b\n", "a|b/c", "a/b|c", "é/x", "a/b?c", "a/*", None, 7, "a" * 101 + "/b"):
            self.assertIsNone(served.key(bad), repr(bad))

    def test_two_projects_github_tells_apart_never_share_a_key(self):
        names = ["a/b", "a/b.c", "a.b/c", "ab/c", "a/bc", "a-b/c", "a_b/c", "a/b-c", "a/b_c", "a.b.c/d", "a/b.c.d", "a-/b", "a/-b", "x/y", "x/y.", "x./y"]
        keys = [served.key(n) for n in names]
        self.assertEqual(len(set(keys)), len(names))

    def test_no_key_can_be_read_as_one_of_another_family(self):
        for name in ("room/x", "session/x", "house/usual", "project/x", "asked/a", "job/a", "begun/a"):
            found = served.key(name)
            self.assertEqual(found.count("/"), 2)
            self.assertTrue(found.startswith("project/"))
            for family in FAMILIES:
                self.assertFalse(found.startswith(family), (name, family))
            self.assertNotIn(found, PLAIN)
        self.assertFalse(any(f.startswith("project") for f in FAMILIES + PLAIN))
        # and the names the floor knows of are the ones written in its guide, where this family is now listed too
        table = (pathlib.Path(__file__).resolve().parent.parent / "docs" / "SERVERLESS.md").read_text(encoding="utf-8")
        for family in FAMILIES:
            self.assertIn(f"`{family}", table)
        self.assertIn("`project/OWNER/REPO`", table)

    def test_the_pattern_is_the_apps_own(self):
        self.assertEqual(served.PROJECT.pattern, app.PROJECT.pattern)
        self.assertEqual(served.PROJECT.flags, app.PROJECT.flags)


class TheRecord(Clocked):
    def put(self, value, until=None, project="example/shop"):
        self.store.put(served.key(project), value, until=until)

    def test_what_is_put_is_what_is_read(self):
        self.put(served.record("Example/Shop", 123456, "public", True))
        self.assertEqual(self.listed.has("example/shop"), served.Entry("Example/Shop", 123456, "public", True, None))
        self.assertEqual(self.listed.has("EXAMPLE/shop"), served.Entry("Example/Shop", 123456, "public", True, None))
        self.assertIsNone(self.listed.has("example/till"))

    def test_a_lease_is_the_stores_own_ending_and_lapses_by_the_clock(self):
        until = int(T0) + 60
        self.put(served.record("Example/Shop", 1, "always", False, until), until=until)
        self.assertEqual(self.listed.has("example/shop").until, until)
        self.later(59)
        self.assertTrue(self.listed.has("example/shop"))
        self.later(1)
        self.assertIsNone(self.listed.has("example/shop"))
        self.assertIsNone(self.store.get(served.key("example/shop")))

    def test_an_ending_only_in_the_store_is_kept(self):
        self.put(GOOD, until=T0 + 30)
        self.assertEqual(self.listed.has("example/shop").until, T0 + 30)
        self.later(30)
        self.assertIsNone(self.listed.has("example/shop"))

    def test_an_ending_in_the_value_that_is_not_the_stores_is_not_used(self):
        for value, until in (({**GOOD, "until": int(T0) + 999}, int(T0) + 60), ({**GOOD, "until": int(T0) + 60}, None), ({**GOOD, "until": "soon"}, int(T0) + 60),
                             ({**GOOD, "until": True}, int(T0) + 60), ({**GOOD, "until": float(T0) + 60}, int(T0) + 60)):
            found, why = served.entry("example/shop", store.Item(value, "v", until))
            self.assertIsNone(found, (value, until))
            self.assertTrue(why)

    def test_every_record_that_is_not_quite_right_is_no_record(self):
        bad = [
            {},
            {**GOOD, "format": 2}, {**GOOD, "format": "1"}, {**GOOD, "format": True}, {**GOOD, "format": 1.0}, {**GOOD, "format": None},
            {k: v for k, v in GOOD.items() if k != "format"}, {k: v for k, v in GOOD.items() if k != "id"},
            {k: v for k, v in GOOD.items() if k != "repo"}, {k: v for k, v in GOOD.items() if k != "show"}, {k: v for k, v in GOOD.items() if k != "decide"},
            {**GOOD, "id": "example/till"}, {**GOOD, "id": "example/shop/x"}, {**GOOD, "id": "shop"}, {**GOOD, "id": 7}, {**GOOD, "id": None}, {**GOOD, "id": ["example/shop"]},
            {**GOOD, "id": "example/shop "}, {**GOOD, "id": "example/shopx"},
            {**GOOD, "repo": 0}, {**GOOD, "repo": -1}, {**GOOD, "repo": "123456"}, {**GOOD, "repo": 123456.0}, {**GOOD, "repo": True}, {**GOOD, "repo": None},
            {**GOOD, "repo": 2 ** 63},
            {**GOOD, "show": "everybody"}, {**GOOD, "show": "Always"}, {**GOOD, "show": ""}, {**GOOD, "show": None}, {**GOOD, "show": ["always"]}, {**GOOD, "show": True},
            {**GOOD, "decide": "yes"}, {**GOOD, "decide": 1}, {**GOOD, "decide": 0}, {**GOOD, "decide": None}, {**GOOD, "decide": "true"},
            {**GOOD, "extra": 1}, {**GOOD, "reveal": True}, {**GOOD, "Show": "always"}, {**GOOD, "owner": "someone"},
        ]
        for value in bad:
            self.store.held.clear()
            self.listed.held.clear()
            self.put(value)
            self.assertIsNone(self.listed.has("example/shop"), value)
            found, why = served.entry("example/shop", self.store.get(served.key("example/shop")))
            self.assertIsNone(found, value)
            self.assertTrue(why, value)
        self.store.held.clear()
        self.listed.held.clear()
        self.put(GOOD)
        self.assertTrue(self.listed.has("example/shop"))      # and the right one is a yes

    def test_a_record_that_is_not_an_object_is_no_record(self):
        for value in (None, [], "x", 1):
            self.assertIsNone(served.entry("example/shop", store.Item(value, "v", None))[0])

    def test_a_record_is_only_read_for_the_project_it_is_kept_under(self):
        self.store.put(served.key("example/till"), GOOD)       # an id that is another project's
        self.assertIsNone(self.listed.has("example/till"))
        self.assertIsNone(self.listed.has("example/shop"))

    def test_what_is_not_a_projects_name_is_never_asked_of_the_store(self):
        class Asked(store.Memory):
            def get(inner, key):
                raise AssertionError("asked")
        listed = served.Listed(Asked())
        for bad in ("", "../x", "a/b/c", None, "room/x/y"):
            self.assertIsNone(listed.has(bad))

    def test_the_value_put_is_checked_before_it_is_written(self):
        for args in (("shop", 1, "always", False), ("a/b", 0, "always", False), ("a/b", "1", "always", False), ("a/b", True, "always", False),
                     ("a/b", 1, "anybody", False), ("a/b", 1, "always", "yes"), ("a/b", 1, "always", False, 0), ("a/b", 1, "always", False, 1.5)):
            with self.assertRaises(ValueError, msg=args):
                served.record(*args)
        self.assertEqual(served.record("A/B", 9, "public", True, 100), {"format": 1, "id": "A/B", "repo": 9, "show": "public", "decide": True, "until": 100})


class AStoreThatCannotBeAsked(Clocked):
    def test_no_answer_and_a_refusal_are_neither_a_yes_nor_a_no(self):
        for kind in (store.Unreachable, store.Refused, store.Missing):
            class Failing:
                def get(self, key, kind=kind):
                    raise kind("no")
            with self.assertRaises(served.Unavailable):
                served.Listed(Failing()).has("example/shop")

    def test_a_failure_is_not_remembered(self):
        flaky = {"down": True}

        class Flaky(store.Memory):
            def get(inner, key):
                if flaky["down"]:
                    raise store.Unreachable("down")
                return super().get(key)
        held = Flaky(clock=lambda: self.now[0])
        held.put(served.key("example/shop"), GOOD)
        listed = served.Listed(held, clock=lambda: self.now[0])
        with self.assertRaises(served.Unavailable):
            listed.has("example/shop")
        flaky["down"] = False
        self.assertTrue(listed.has("example/shop"))

    def test_with_dynamodb_every_kind_of_failure_is_unavailable_and_says_nothing_of_aws(self):
        table = made_up_aws.Table()
        dynamo = store.Dynamo(table.name, table.region, "floor.example.com", access=lambda: made_up_aws.ACCESS, opener=table, clock=lambda: self.now[0])
        for how in ("AccessDeniedException", "ResourceNotFoundException", "ThrottlingException", "InternalServerError", "SomethingNew", "down"):
            table.how = how
            with self.assertRaises(served.Unavailable) as said:
                served.Listed(dynamo, clock=lambda: self.now[0]).has("example/shop")
            for secret in (made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"], made_up_aws.ACCESS["token"], made_up_aws.ACCESS["id"], "SomethingNew"):
                self.assertNotIn(secret, str(said.exception))


class InDynamoDB(Clocked):
    def setUp(self):
        super().setUp()
        self.table = made_up_aws.Table()
        self.store = store.Dynamo(self.table.name, self.table.region, "floor.example.com", access=lambda: made_up_aws.ACCESS, opener=self.table, clock=lambda: self.now[0])
        self.listed = served.Listed(self.store, clock=lambda: self.now[0])

    def test_the_record_is_one_item_under_the_floors_address_and_read_consistently(self):
        until = int(T0) + 86_400
        self.store.put(served.key("Example/Shop"), served.record("Example/Shop", 42, "public", False, until), until=until)
        self.assertEqual(self.listed.has("example/SHOP"), served.Entry("Example/Shop", 42, "public", False, until))
        asked = [(op, body) for op, _, body, _ in self.table.asked]
        self.assertEqual(asked[0][0], "PutItem")
        item = asked[0][1]["Item"]
        self.assertEqual(item["name"], {"S": "floor.example.com|project/example/shop"})
        self.assertEqual(item["until"], {"N": str(until)})
        self.assertEqual(json.loads(item["value"]["S"]), {"format": 1, "id": "Example/Shop", "repo": 42, "show": "public", "decide": False, "until": until})
        self.assertEqual(asked[1], ("GetItem", {"TableName": "factory-floor", "Key": {"name": {"S": "floor.example.com|project/example/shop"}}, "ConsistentRead": True}))

    def test_a_lapsed_record_dynamodb_has_not_removed_yet_is_not_served(self):
        until = int(T0) + 60
        self.store.put(served.key("example/shop"), served.record("example/shop", 1, "always", True, until), until=until)
        self.later(61)
        self.assertEqual(len(self.table.items), 1)
        self.assertIsNone(self.listed.has("example/shop"))

    def test_another_floor_sharing_the_table_never_reads_this_ones_records(self):
        self.store.put(served.key("example/shop"), GOOD)
        other = store.Dynamo(self.table.name, self.table.region, "other.example.com", access=lambda: made_up_aws.ACCESS, opener=self.table, clock=lambda: self.now[0])
        self.assertIsNone(served.Listed(other, clock=lambda: self.now[0]).has("example/shop"))


class TheShortMemory(Clocked):
    def test_a_removal_is_seen_within_the_stated_time(self):
        self.assertEqual(served.CACHE_SECONDS, 5)
        self.store.put(served.key("example/shop"), GOOD)
        self.assertTrue(self.listed.has("example/shop"))
        self.store.delete(served.key("example/shop"))
        self.later(served.CACHE_SECONDS - 0.01)
        self.assertTrue(self.listed.has("example/shop"))       # remembered, for no longer than it says
        self.later(0.01)
        self.assertIsNone(self.listed.has("example/shop"))

    def test_an_addition_is_seen_within_the_stated_time(self):
        self.assertIsNone(self.listed.has("example/shop"))
        self.store.put(served.key("example/shop"), GOOD)
        self.later(served.CACHE_SECONDS)
        self.assertTrue(self.listed.has("example/shop"))

    def test_a_remembered_yes_never_outlasts_the_records_own_ending(self):
        until = int(T0) + 2
        self.store.put(served.key("example/shop"), {**GOOD, "until": until}, until=until)
        self.assertTrue(self.listed.has("example/shop"))
        self.later(2)
        self.assertIsNone(self.listed.has("example/shop"))

    def test_it_asks_the_store_once_in_that_time(self):
        asked = []

        class Counting(store.Memory):
            def get(inner, key):
                asked.append(key)
                return super().get(key)
        held = Counting(clock=lambda: self.now[0])
        held.put(served.key("example/shop"), GOOD)
        listed = served.Listed(held, clock=lambda: self.now[0])
        for _ in range(10):
            listed.has("example/shop")
            listed.has("Example/Shop")
        self.assertEqual(asked, ["project/example/shop"])

    def test_a_clock_that_goes_back_does_not_stretch_it(self):
        self.store.put(served.key("example/shop"), GOOD)
        self.assertTrue(self.listed.has("example/shop"))
        self.store.delete(served.key("example/shop"))
        self.later(-100)
        self.assertIsNone(self.listed.has("example/shop"))

    def test_its_room_is_bounded(self):
        listed = served.Listed(self.store, clock=lambda: self.now[0], room=10)
        for n in range(50):
            listed.has(f"example/p{n}")
        self.assertLessEqual(len(listed.held), 10)


class TheRules(unittest.TestCase):
    ENTRY = served.Entry("Example/Shop", 123456, "public", True, None)

    def test_the_repository_must_be_the_one_the_record_was_put_for(self):
        self.assertTrue(served.matches(self.ENTRY, 123456))
        for other in (123457, 0, -123456, "123456", 123456.0, True, None):
            self.assertFalse(served.matches(self.ENTRY, other), other)
        self.assertFalse(served.matches(None, 123456))

    def test_public_is_only_what_github_says_is_public(self):
        self.assertTrue(served.public({"id": 1, "private": False, "visibility": "public"}))
        self.assertTrue(served.public({"id": 1, "private": False}))
        for repository in ({"private": True, "visibility": "private"}, {"private": False, "visibility": "internal"}, {"private": False, "visibility": "private"},
                           {"visibility": "public"}, {"private": None}, {"private": "false"}, {"private": 0}, {}, None, []):
            self.assertFalse(served.public(repository), repository)

    def test_show_always_is_whatever_the_visibility_and_public_only_while_public(self):
        always = self.ENTRY._replace(show="always")
        self.assertTrue(served.shown(always, True))
        self.assertTrue(served.shown(always, False))
        self.assertTrue(served.shown(self.ENTRY, True))
        for unsure in (False, None, 1, "true"):
            self.assertFalse(served.shown(self.ENTRY, unsure))
        self.assertFalse(served.shown(None, True))
        self.assertFalse(served.shown(self.ENTRY._replace(show="other"), True))

    def test_serves_is_both_rules(self):
        public, private = {"id": 123456, "private": False, "visibility": "public"}, {"id": 123456, "private": True, "visibility": "private"}
        self.assertTrue(served.serves(self.ENTRY, public))
        self.assertFalse(served.serves(self.ENTRY, private))                          # let in while public: it turned private
        self.assertTrue(served.serves(self.ENTRY._replace(show="always"), private))
        self.assertFalse(served.serves(self.ENTRY, {**public, "id": 999}))             # a newcomer at the old name
        self.assertFalse(served.serves(None, public))
        self.assertFalse(served.serves(self.ENTRY, None))

    def test_deciding_is_only_where_the_record_says_so(self):
        self.assertTrue(served.may_decide(self.ENTRY))
        self.assertFalse(served.may_decide(self.ENTRY._replace(decide=False)))
        self.assertFalse(served.may_decide(None))


class TheFixedList(unittest.TestCase):
    def test_it_is_todays_floor_the_names_as_given(self):
        fixed = served.Fixed(["example/shop", "Example/Site"])
        self.assertEqual(fixed.names, ("example/shop", "Example/Site"))
        self.assertEqual(fixed.has("example/shop"), served.Entry("example/shop", None, "always", True, None))
        self.assertTrue(fixed.has("Example/Site"))
        for other in ("Example/Shop", "example/site", "example/till", "", None, "example/shop/"):
            self.assertIsNone(fixed.has(other), other)            # today a floor matches a name exactly as it was given

    def test_each_is_shown_always_may_be_decided_on_and_has_no_number_to_compare(self):
        found = served.Fixed(["example/shop"]).has("example/shop")
        self.assertTrue(served.shown(found, False))
        self.assertTrue(served.may_decide(found))
        self.assertTrue(served.matches(found, 1))
        self.assertTrue(served.serves(found, {"id": 77, "private": True}))
        self.assertFalse(served.matches(found, None))

    def test_only_projects_names(self):
        for bad in (["shop"], ["a/b", "a/b/c"], [None]):
            with self.assertRaises(ValueError):
                served.Fixed(bad)


class TheCommand(unittest.TestCase):
    ENV = {"FACTORY_STORE": "dynamodb://factory-floor", "FACTORY_HOSTED": "https://floor.example.com", "AWS_REGION": "eu-west-2"}

    def setUp(self):
        self.now = [T0]
        self.store = store.Memory(clock=lambda: self.now[0])
        self.made = []

    def make(self, where, environ, space=""):
        store.named(where, environ, space)                    # refused in the same words as for the floor
        self.made.append((where, space))
        return self.store

    def run_it(self, *argv, env=None):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = served.main(list(argv), environ=self.ENV if env is None else env, make=self.make, clock=lambda: self.now[0])
            except SystemExit as e:
                code = e.code
        return code, out.getvalue(), err.getvalue()

    def held(self, project="example/shop"):
        return self.store.get(served.key(project))

    def test_put_show_and_remove(self):
        code, out, err = self.run_it("put", "Example/Shop", "--repo", "42", "--show", "public")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("A floor started with FACTORY_PROJECTS=store reads it", out)
        self.assertEqual(self.made, [("dynamodb://factory-floor", "floor.example.com")])   # under the floor's own address, as the floor names it
        self.assertEqual(self.held(), store.Item({"format": 1, "id": "Example/Shop", "repo": 42, "show": "public", "decide": False}, self.held().version, None))
        code, out, _ = self.run_it("show", "example/shop")
        self.assertEqual(code, 0)
        self.assertIn("Example/Shop (GitHub's repository number 42) is served only while GitHub says it is public, with no deciding buttons, until it is removed.", out)
        code, out, _ = self.run_it("remove", "EXAMPLE/SHOP")
        self.assertEqual((code, out.strip()), (0, "Removed the record for EXAMPLE/SHOP."))
        self.assertIsNone(self.held())
        code, out, _ = self.run_it("remove", "example/shop")
        self.assertEqual((code, out.strip()), (0, "There was no record for example/shop: nothing to remove."))
        code, out, _ = self.run_it("show", "example/shop")
        self.assertEqual((code, out.strip()), (3, "There is no record for example/shop: it is not served."))

    def test_the_safe_defaults(self):
        code, _, err = self.run_it("put", "example/shop", "--repo", "42")
        self.assertEqual(code, 2)                             # --show must be said
        self.assertIn("--show", err)
        self.assertIsNone(self.held())
        self.run_it("put", "example/shop", "--repo", "42", "--show", "always")
        self.assertIs(self.held().value["decide"], False)     # deciding is off unless asked for
        self.assertIsNone(self.held().until)
        self.run_it("put", "example/shop", "--repo", "42", "--show", "always", "--decide")
        self.assertIs(self.held().value["decide"], True)
        self.run_it("put", "example/shop", "--repo", "42", "--show", "always", "--no-decide")
        self.assertIs(self.held().value["decide"], False)

    def test_a_lease_in_days_or_to_a_date(self):
        self.run_it("put", "example/shop", "--repo", "1", "--show", "always", "--days", "30")
        self.assertEqual(self.held().until, int(T0) + 30 * 86_400)
        self.assertEqual(self.held().value["until"], self.held().until)
        self.assertTrue(served.Listed(self.store, clock=lambda: self.now[0]).has("example/shop"))
        code, out, _ = self.run_it("show", "example/shop")
        self.assertIn("until 2027-02-14 08:00 UTC, unless it is put again before then.", out)
        self.run_it("put", "example/shop", "--repo", "1", "--show", "always", "--until", "2027-03-01")
        self.assertEqual(self.held().until, 1_803_859_200)
        self.run_it("put", "example/shop", "--repo", "1", "--show", "always", "--until", "2027-03-01T12:00:00Z")
        self.assertEqual(self.held().until, 1_803_859_200 + 43_200)
        self.run_it("put", "example/shop", "--repo", "1", "--show", "always", "--until", "2027-03-01T13:00:00+01:00")
        self.assertEqual(self.held().until, 1_803_859_200 + 43_200)
        self.now[0] = 1_803_859_200 + 43_200
        code, out, _ = self.run_it("show", "example/shop")
        self.assertIn("There is no record", out)

    def test_bad_arguments_change_nothing(self):
        for argv in (("put", "shop", "--repo", "1", "--show", "always"), ("put", "a/b/c", "--repo", "1", "--show", "always"),
                     ("put", "example/shop", "--repo", "0", "--show", "always"), ("put", "example/shop", "--repo", "-3", "--show", "always"),
                     ("put", "example/shop", "--repo", "x", "--show", "always"), ("put", "example/shop", "--show", "always"),
                     ("put", "example/shop", "--repo", "1", "--show", "everybody"),
                     ("put", "example/shop", "--repo", "1", "--show", "always", "--days", "0"), ("put", "example/shop", "--repo", "1", "--show", "always", "--days", "9999"),
                     ("put", "example/shop", "--repo", "1", "--show", "always", "--days", "1", "--until", "2027-03-01"),
                     ("put", "example/shop", "--repo", "1", "--show", "always", "--until", "2020-01-01"),
                     ("put", "example/shop", "--repo", "1", "--show", "always", "--until", "2027-03-01T12:00:00"),
                     ("put", "example/shop", "--repo", "1", "--show", "always", "--until", "soon"),
                     ("put", "example/shop", "--repo", "1", "--show", "always", "--decide", "--no-decide", "--frob"),
                     ("remove",), ("show", "../x"), ("list",), ()):
            code, out, err = self.run_it(*argv)
            self.assertEqual(code, 2, argv)
            self.assertTrue(err.strip(), argv)
            self.assertEqual(self.store.held, {}, argv)

    def test_the_floor_and_its_store_must_be_named(self):
        for env in ({**self.ENV, "FACTORY_HOSTED": ""}, {**self.ENV, "FACTORY_HOSTED": "http://floor.example.com"}, {**self.ENV, "FACTORY_HOSTED": "https://floor.example.com/x"},
                    {**self.ENV, "FACTORY_STORE": ""}, {**self.ENV, "FACTORY_STORE": "s3://bucket"}, {k: v for k, v in self.ENV.items() if k != "AWS_REGION"}):
            code, _, err = self.run_it("put", "example/shop", "--repo", "1", "--show", "always", env=env)
            self.assertEqual(code, 2, env)
            self.assertTrue(err.strip())
        self.assertEqual(self.store.held, {})
        code, _, _ = self.run_it("--store", "dynamodb://other-table", "--hosted", "https://Floor.Example.com", "show", "example/shop", env={"AWS_REGION": "eu-west-2"})
        self.assertEqual(code, 2)                             # the floor's own rule for its address: small letters
        self.run_it("--store", "dynamodb://other-table", "--hosted", "https://floor.example.com:8443/", "show", "example/shop", env={"AWS_REGION": "eu-west-2"})
        self.assertEqual(self.made[-1], ("dynamodb://other-table", "floor.example.com:8443"))
        self.assertEqual(self.made[-1][1], app.Site("https://floor.example.com:8443/").host)

    def test_a_record_that_cannot_be_used_is_said_to_be_so(self):
        self.store.put(served.key("example/shop"), {**GOOD, "format": 2})
        code, out, _ = self.run_it("show", "example/shop")
        self.assertEqual(code, 3)
        self.assertIn("There is a record for example/shop, but it cannot be used, so it is not served: the record is of a format this version does not know.", out)

    def test_show_ends_with_0_only_for_a_record_that_is_used_and_3_for_none(self):
        self.assertEqual(self.run_it("show", "example/shop")[0], 3)                          # none
        self.run_it("put", "example/shop", "--repo", "1", "--show", "always", "--days", "1")
        self.assertEqual(self.run_it("show", "example/shop")[0], 0)                          # used
        self.now[0] += 86_400
        code, out, _ = self.run_it("show", "example/shop")
        self.assertEqual(code, 3)                                                             # lapsed
        self.store.put(served.key("example/shop"), {**GOOD, "show": "everybody"})
        self.assertEqual(self.run_it("show", "example/shop")[0], 3)                          # there, and cannot be used
        self.assertEqual(self.run_it("show", "example/shop/x")[0], 2)                        # not a project's name: as before

    def test_what_it_says_of_a_record_reads_as_a_sentence_with_deciding_on_or_off(self):
        found = served.Entry("example/till", 7, "always", True, None)
        self.assertEqual(served.said(found), "example/till (GitHub's repository number 7) is served whatever its visibility, with the deciding buttons offered "
                                             "where the floor itself allows deciding, until it is removed.")
        self.assertEqual(served.said(found._replace(decide=False, show="public")), "example/till (GitHub's repository number 7) is served only while GitHub says it is "
                                                                                    "public, with no deciding buttons, until it is removed.")

    def test_the_repositorys_number_is_plain_digits_only(self):
        for bad in (" 12 ", "12 ", " 12", "\uff11\uff12", "\u0661\u0662", "+12", "-12", "012", "00", "0", "1_000", "1e3", "12.0", "0x10", "", "9" * 19, "9" * 400):
            code, out, err = self.run_it("put", "example/shop", "--repo", bad, "--show", "always")
            self.assertEqual((code, out), (2, ""), repr(bad))
            self.assertIn("--repo", err, repr(bad))
            self.assertEqual(self.store.held, {}, repr(bad))
        for good, number in (("12", 12), ("1", 1), (str(2 ** 63 - 1), 2 ** 63 - 1)):
            self.assertEqual(self.run_it("put", "example/shop", "--repo", good, "--show", "always")[0], 0, good)
            self.assertEqual(self.held().value["repo"], number)

    def test_a_store_that_cannot_be_asked_is_said_in_plain_words_without_aws(self):
        table = made_up_aws.Table()
        table.how = "AccessDeniedException"
        dynamo = store.Dynamo(table.name, table.region, "floor.example.com", access=lambda: made_up_aws.ACCESS, opener=table)
        for argv in (("put", "example/shop", "--repo", "1", "--show", "always"), ("remove", "example/shop"), ("show", "example/shop")):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = served.main(list(argv), environ=self.ENV, make=lambda *a, **k: dynamo)
            self.assertEqual(code, 1, argv)
            self.assertIn("The store: The store refused (AccessDeniedException).", err.getvalue())
            for secret in (made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"], made_up_aws.ACCESS["token"], made_up_aws.ACCESS["id"]):
                self.assertNotIn(secret, out.getvalue() + err.getvalue())

    def test_what_it_writes_the_floor_would_read(self):
        self.run_it("put", "Example/Shop", "--repo", "42", "--show", "always", "--decide", "--days", "7")
        found = served.Listed(self.store, clock=lambda: self.now[0]).has("example/shop")
        self.assertEqual(found, served.Entry("Example/Shop", 42, "always", True, int(T0) + 7 * 86_400))


if __name__ == "__main__":
    unittest.main()
