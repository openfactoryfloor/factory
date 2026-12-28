"""The shared store (factory/store.py): what its few operations promise, kept the same way by a process's own
memory and by a DynamoDB table; and the requests the table is sent. DynamoDB and S3 are made up (made_up_aws.py)."""
import datetime
import json
import pathlib
import sys
import threading
import unittest
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
from factory import keep, signin, store  # noqa: E402
import made_up_http as httperror

T0 = 1_800_000_000.0


class Promises:
    """What every store promises. Run against each of them, below."""

    def setUp(self):
        self.now = [T0]
        self.store = self.make()

    def later(self, seconds):
        self.now[0] += seconds

    def together(self, work, copies=8):
        """Run `work(n)` in several threads that all set off at the same instant. -> what each answered."""
        barrier, answers = threading.Barrier(copies), [None] * copies

        def one(n):
            barrier.wait(5)
            answers[n] = work(n)
        threads = [threading.Thread(target=one, args=(n,)) for n in range(copies)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        return answers

    def test_what_is_put_is_what_is_got_with_a_version_that_changes_with_every_write(self):
        self.assertIsNone(self.store.get("a/thing"))
        first = self.store.put("a/thing", {"n": 1, "words": "plain"})
        self.assertEqual(self.store.get("a/thing"), store.Item({"n": 1, "words": "plain"}, first, None))
        second = self.store.put("a/thing", {"n": 2})
        self.assertNotEqual(first, second)
        self.assertEqual(self.store.get("a/thing").value, {"n": 2})

    def test_put_new_keeps_only_when_nothing_is_there(self):
        self.assertTrue(self.store.put_new("a/thing", {"n": 1}))
        self.assertIsNone(self.store.put_new("a/thing", {"n": 2}))
        self.assertEqual(self.store.get("a/thing").value, {"n": 1})

    def test_put_if_keeps_only_over_the_version_that_was_read(self):
        first = self.store.put("a/thing", {"n": 1})
        second = self.store.put_if("a/thing", {"n": 2}, first)
        self.assertTrue(second)
        self.assertIsNone(self.store.put_if("a/thing", {"n": 3}, first))       # the version read is no longer the one there
        self.assertIsNone(self.store.put_if("no/thing", {"n": 3}, first))      # and nothing is made where nothing was
        self.assertEqual(self.store.get("a/thing"), store.Item({"n": 2}, second, None))

    def test_delete_removes_and_with_a_version_only_that_one(self):
        first = self.store.put("a/thing", {"n": 1})
        second = self.store.put("a/thing", {"n": 2})
        self.assertFalse(self.store.delete("a/thing", first))
        self.assertTrue(self.store.get("a/thing"))
        self.assertTrue(self.store.delete("a/thing", second))
        self.assertIsNone(self.store.get("a/thing"))
        self.assertTrue(self.store.delete("a/thing"))                        # nothing there is no failure

    def test_what_has_lapsed_is_not_there_for_any_operation(self):
        version = self.store.put("a/thing", {"n": 1}, until=T0 + 60)
        self.assertEqual(self.store.get("a/thing").until, T0 + 60)
        self.later(59)
        self.assertTrue(self.store.get("a/thing"))
        self.later(1)
        self.assertIsNone(self.store.get("a/thing"))
        self.assertIsNone(self.store.put_if("a/thing", {"n": 2}, version))    # not over something that has lapsed
        self.assertTrue(self.store.put_new("a/thing", {"n": 3}))              # and its place can be taken
        self.assertEqual(self.store.get("a/thing").value, {"n": 3})

    def test_a_counter_counts_in_one_step_and_begins_again_when_it_has_lapsed(self):
        self.assertEqual(self.store.count("c/one", 0), 0)
        self.assertEqual([self.store.count("c/one"), self.store.count("c/one"), self.store.count("c/one", 5)], [1, 2, 7])
        self.assertEqual(self.store.count("c/one", 0), 7)
        self.assertEqual(self.store.count("c/never", 0), 0)
        self.assertTrue(self.store.put_new("c/never", {}))                    # asking what a counter is makes nothing
        self.assertEqual([self.store.count("c/two", 1, until=T0 + 60), self.store.count("c/two", 1, until=T0 + 6000)], [1, 2])
        self.later(60)                                   # the first to count said when it lapses; the second did not move that
        self.assertEqual(self.store.count("c/two", 0), 0)
        self.assertEqual(self.store.count("c/two", 1, until=T0 + 600), 1)

    def test_many_counting_at_the_same_instant_lose_nothing(self):
        for _ in range(5):
            self.together(lambda n: self.store.count("c/many"))
        self.assertEqual(self.store.count("c/many", 0), 40)

    def test_of_many_who_put_new_at_the_same_instant_exactly_one_does(self):
        for round_ in range(10):
            answers = self.together(lambda n: self.store.put_new(f"race/{round_}", {"by": n}))
            won = [n for n, version in enumerate(answers) if version]
            self.assertEqual(len(won), 1, answers)
            self.assertEqual(self.store.get(f"race/{round_}").value, {"by": won[0]})

    def test_of_many_who_put_if_over_one_version_exactly_one_does(self):
        for round_ in range(10):
            was = self.store.put("cas/thing", {"round": round_})
            answers = self.together(lambda n: self.store.put_if("cas/thing", {"by": n}, was))
            self.assertEqual(len([v for v in answers if v]), 1, answers)

    def test_a_lease_is_one_owners_until_it_is_given_back_or_lapses(self):
        self.assertTrue(self.store.lease("l/one", "me", 30))
        self.assertFalse(self.store.lease("l/one", "you", 30))
        self.assertTrue(self.store.lease("l/one", "me", 30))                 # its owner may take it again, for longer
        self.assertFalse(self.store.release("l/one", "you"))                 # nobody gives back another's
        self.assertFalse(self.store.lease("l/one", "you", 30))
        self.assertTrue(self.store.release("l/one", "me"))
        self.assertTrue(self.store.lease("l/one", "you", 30))
        self.later(29)
        self.assertFalse(self.store.lease("l/one", "me", 30))
        self.later(1)                                    # its holder died, or was frozen: it lapses, and another takes it
        self.assertTrue(self.store.lease("l/one", "me", 30))

    def test_a_lease_that_lapsed_and_nobody_took_is_still_its_owners_to_give_back(self):
        self.assertTrue(self.store.lease("l/one", "me", 30))
        self.later(31)
        self.assertTrue(self.store.release("l/one", "me"))
        self.assertTrue(self.store.lease("l/two", "me", 30))
        self.later(31)
        self.assertTrue(self.store.lease("l/two", "you", 30))
        self.assertFalse(self.store.release("l/two", "me"))                  # ...but not one somebody else has taken since

    def test_a_counter_begun_without_an_ending_is_given_one_by_the_first_count_that_names_one(self):
        self.assertEqual([self.store.count("c/open"), self.store.count("c/open", 1, until=T0 + 60), self.store.count("c/open", 1, until=T0 + 6000)], [1, 2, 3])
        self.later(60)
        self.assertEqual(self.store.count("c/open", 0), 0)

    def test_of_many_who_reach_for_a_lease_at_the_same_instant_exactly_one_has_it(self):
        for round_ in range(10):
            answers = self.together(lambda n: self.store.lease(f"l/{round_}", f"owner-{n}", 30))
            self.assertEqual(answers.count(True), 1, answers)

    def test_a_value_a_counter_and_a_lease_are_not_read_as_each_other(self):
        self.store.count("c/one")
        self.store.lease("l/one", "me", 30)
        self.assertIsNone(self.store.get("c/one"))
        self.assertIsNone(self.store.get("l/one"))

    def test_what_is_not_a_name_or_not_a_small_object_is_refused_before_anything_is_asked(self):
        for key, value in (("has a space", {}), ("", {}), ("fine", ["a", "list"]), ("fine", {"big": "x" * 400_000})):
            with self.assertRaises(store.Refused):
                self.store.put(key, value)


class InMemory(Promises, unittest.TestCase):
    def make(self):
        return store.Memory(clock=lambda: self.now[0])


class InDynamoDB(Promises, unittest.TestCase):
    def make(self):
        self.table = made_up_aws.Table()
        return store.Dynamo(self.table.name, self.table.region, "floor.example.com", access=lambda: made_up_aws.ACCESS, opener=self.table, clock=lambda: self.now[0])

    def test_what_has_lapsed_is_not_there_although_dynamodb_has_not_removed_it_yet(self):
        self.store.put("a/thing", {"n": 1}, until=T0 + 60)
        self.store.lease("l/one", "me", 60)
        self.later(61)
        self.assertEqual(len(self.table.items), 2)       # DynamoDB removes what has lapsed when it likes, up to days late
        self.assertIsNone(self.store.get("a/thing"))
        self.assertTrue(self.store.lease("l/one", "you", 60))
        self.table.remove_what_has_lapsed(self.now[0])   # and when it does, nothing changes
        self.assertIsNone(self.store.get("a/thing"))
        self.assertTrue(self.store.put_new("a/thing", {"n": 2}))

    def test_the_requests_are_the_ones_aws_describes(self):
        self.store.put_new("a/thing", {"n": 1}, until=T0 + 60.2)
        version = self.store.get("a/thing").version
        self.store.put_if("a/thing", {"n": 2}, version)
        self.store.count("c/one", 2, until=T0 + 60)
        self.store.lease("l/one", "me", 30)
        self.store.release("l/one", "me")
        self.store.delete("a/thing")
        name = "floor.example.com|a/thing"               # this server's address goes before every name
        asked = [(op, body) for op, _, body, _ in self.table.asked]
        self.assertEqual(asked[0][0], "PutItem")
        self.assertEqual({k: v for k, v in asked[0][1].items() if k != "Item"},
                         {"TableName": "factory-floor", "ConditionExpression": "attribute_not_exists(#name) OR #until <= :now",
                          "ExpressionAttributeNames": {"#name": "name", "#until": "until"}, "ExpressionAttributeValues": {":now": {"N": "1800000000"}}})
        self.assertEqual({k: v for k, v in asked[0][1]["Item"].items() if k != "version"}, {"name": {"S": name}, "value": {"S": '{"n":1}'}, "until": {"N": "1800000061"}})
        self.assertEqual(asked[1], ("GetItem", {"TableName": "factory-floor", "Key": {"name": {"S": name}}, "ConsistentRead": True}))
        self.assertEqual((asked[2][1]["ConditionExpression"], asked[2][1]["ExpressionAttributeValues"]),
                         ("#version = :was AND (attribute_not_exists(#until) OR #until > :now)", {":was": {"S": version}, ":now": {"N": "1800000000"}}))
        self.assertEqual(asked[3], ("UpdateItem", {"TableName": "factory-floor", "Key": {"name": {"S": "floor.example.com|c/one"}},
                                                   "UpdateExpression": "ADD #count :by SET #until = if_not_exists(#until, :until)",
                                                   "ConditionExpression": "attribute_not_exists(#until) OR #until > :now",
                                                   "ExpressionAttributeNames": {"#count": "count", "#until": "until"},
                                                   "ExpressionAttributeValues": {":by": {"N": "2"}, ":now": {"N": "1800000000"}, ":until": {"N": "1800000060"}}, "ReturnValues": "UPDATED_NEW"}))
        self.assertEqual(asked[4], ("PutItem", {"TableName": "factory-floor", "Item": {"name": {"S": "floor.example.com|l/one"}, "owner": {"S": "me"}, "until": {"N": "1800000030"}},
                                                "ConditionExpression": "attribute_not_exists(#name) OR #until <= :now OR #owner = :me",
                                                "ExpressionAttributeNames": {"#name": "name", "#until": "until", "#owner": "owner"},
                                                "ExpressionAttributeValues": {":now": {"N": "1800000000"}, ":me": {"S": "me"}}}))
        self.assertEqual(asked[5], ("DeleteItem", {"TableName": "factory-floor", "Key": {"name": {"S": "floor.example.com|l/one"}}, "ConditionExpression": "#owner = :me",
                                                   "ExpressionAttributeNames": {"#owner": "owner"}, "ExpressionAttributeValues": {":me": {"S": "me"}}}))
        self.assertEqual(asked[6], ("DeleteItem", {"TableName": "factory-floor", "Key": {"name": {"S": name}}}))
        self.assertTrue(all(timeout == store.TIMEOUT for *_, timeout in self.table.asked))      # nobody waits long on the store

    def test_two_servers_sharing_one_table_never_read_each_others(self):
        other = store.Dynamo(self.table.name, self.table.region, "other.example.com", access=lambda: made_up_aws.ACCESS, opener=self.table, clock=lambda: self.now[0])
        self.store.put("a/thing", {"n": 1})
        self.assertIsNone(other.get("a/thing"))
        self.assertTrue(other.put_new("a/thing", {"n": 2}))
        self.assertEqual(self.store.get("a/thing").value, {"n": 1})

    def every_operation(self):
        return (("get", lambda: self.store.get("a/thing")), ("put", lambda: self.store.put("a/thing", {})), ("put_new", lambda: self.store.put_new("a/thing", {})),
                ("put_if", lambda: self.store.put_if("a/thing", {}, "v")), ("delete", lambda: self.store.delete("a/thing")), ("count", lambda: self.store.count("c/one")),
                ("lease", lambda: self.store.lease("l/one", "me", 30)), ("release", lambda: self.store.release("l/one", "me")))

    def test_a_no_a_missing_table_and_no_answer_are_told_apart_at_every_operation(self):
        for how, kind in (("AccessDeniedException", store.Refused), ("ValidationException", store.Refused), ("ResourceNotFoundException", store.Missing),
                          ("ThrottlingException", store.Unreachable), ("ProvisionedThroughputExceededException", store.Unreachable), ("InternalServerError", store.Unreachable),
                          ("SomethingNew", store.Unreachable), ("down", store.Unreachable)):
            self.table.how = how
            for name, work in self.every_operation():
                with self.assertRaises(kind, msg=f"{how} at {name}") as said:
                    work()
                self.assertIs(type(said.exception), kind, f"{how} at {name}")
                self.assertEqual(getattr(said.exception, "throttled", False), how in ("ThrottlingException", "ProvisionedThroughputExceededException"))
                for secret in (made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"], made_up_aws.ACCESS["token"], made_up_aws.ACCESS["id"], "SomethingNew"):
                    self.assertNotIn(secret, str(said.exception))             # nothing of AWS's own words, or of the access, is repeated

    def test_a_store_that_does_not_answer_is_given_up_on_after_a_short_time(self):
        quick = store.Dynamo(self.table.name, self.table.region, access=lambda: made_up_aws.ACCESS, opener=self.table, timeout=0.05)
        self.table.how = "hang"
        with self.assertRaises(store.Unreachable):
            quick.get("a/thing")
        self.assertEqual(self.table.asked[-1][3], 0.05)

    def test_a_redirect_from_the_store_is_followed_nowhere(self):
        self.assertIs(store.Dynamo("factory-floor", "eu-west-2").opener, signin.straight)

        def elsewhere(req, timeout):
            raise httperror.HTTPError(req.full_url, 307, "go there", {"Location": "https://elsewhere.example.com/"}, None)
        with self.assertRaises(store.Unreachable):
            store.Dynamo("factory-floor", "eu-west-2", access=lambda: made_up_aws.ACCESS, opener=elsewhere).get("a/thing")

    def test_access_that_cannot_be_had_is_said_without_any_of_it(self):
        def none():
            raise keep.KeepError("no access, and " + made_up_aws.ACCESS["secret"])
        with self.assertRaises(store.Unreachable) as said:
            store.Dynamo("factory-floor", "eu-west-2", access=none, opener=self.table).get("a/thing")
        self.assertNotIn(made_up_aws.ACCESS["secret"], str(said.exception))
        self.assertEqual(self.table.asked, [])

    def test_an_answer_that_is_not_the_stores_is_not_taken_for_one(self):
        for body in (b"[]", b"not json", json.dumps({"Item": {"name": {"S": "x"}, "value": {"S": "[1]"}, "version": {"S": "v"}}}).encode(),
                     json.dumps({"Item": {"name": {"S": "x"}, "value": {"N": "1"}}}).encode()):
            dynamo = store.Dynamo("factory-floor", "eu-west-2", access=lambda: made_up_aws.ACCESS, opener=lambda req, timeout: made_up_aws.Resp(body))
            try:
                self.assertIsNone(dynamo.get("a/thing"), body)
            except store.Unreachable:
                pass

    def test_the_table_is_named_as_dynamodb_colon_slash_slash_and_needs_a_region(self):
        found = store.named("dynamodb://factory-floor", {"AWS_REGION": "eu-west-2"}, space="floor.example.com")
        self.assertEqual((found.table, found.region, found.space), ("factory-floor", "eu-west-2", "floor.example.com"))
        for bad, environ in (("factory-floor", {"AWS_REGION": "eu-west-2"}), ("dynamodb://", {"AWS_REGION": "eu-west-2"}), ("dynamodb://a/b", {"AWS_REGION": "eu-west-2"}),
                             ("s3://bucket", {"AWS_REGION": "eu-west-2"}), ("dynamodb://factory-floor", {})):
            with self.assertRaises(ValueError, msg=bad):
                store.named(bad, environ)


class TheMadeUpTable(unittest.TestCase):
    """The made-up DynamoDB is strict where the real one is, so that a request it takes is one AWS would take."""

    def setUp(self):
        self.table = made_up_aws.Table()
        self.dynamo = store.Dynamo(self.table.name, self.table.region, access=lambda: made_up_aws.ACCESS, opener=self.table)

    def test_a_stand_in_that_is_given_and_not_used_or_used_and_not_given_is_refused(self):
        for names, values in (({"#name": "name", "#until": "until", "#spare": "spare"}, {":now": {"N": "1"}}), ({"#name": "name"}, {":now": {"N": "1"}}),
                              ({"#name": "name", "#until": "until"}, {":now": {"N": "1"}, ":spare": {"S": "x"}})):
            with self.assertRaises(store.Refused):
                self.dynamo._ask("PutItem", store.put_item("factory-floor", "x", {}, None, store.NOTHING_THERE, names, values))

    def test_a_table_of_another_name_is_not_there(self):
        with self.assertRaises(store.Missing):
            store.Dynamo("another-table", self.table.region, access=lambda: made_up_aws.ACCESS, opener=self.table).get("a/thing")


class TheKeptPlaceOnACondition(unittest.TestCase):
    """S3 read and written on a condition (keep.Bucket.fetch, keep.Bucket.store), against a made-up S3."""

    def setUp(self):
        self.s3 = made_up_aws.Bucket()
        self.bucket = keep.Bucket(self.s3.name, "floors/shop", self.s3.region, access=lambda: made_up_aws.ACCESS, opener=self.s3,
                                  clock=lambda: datetime.datetime.fromtimestamp(T0, datetime.timezone.utc))

    def test_a_thing_is_written_new_only_when_nothing_is_there_and_over_only_what_was_read(self):
        self.assertEqual(self.bucket.fetch("history.json"), (None, None))
        first = self.bucket.store("history.json", "one")
        with self.assertRaises(keep.Clash):
            self.bucket.store("history.json", "another's")                    # something is there now
        self.assertEqual(self.bucket.fetch("history.json"), ("one", first))
        second = self.bucket.store("history.json", "two", first)
        with self.assertRaises(keep.Clash):
            self.bucket.store("history.json", "late", first)                  # it is no longer what this writer read
        self.assertEqual(self.bucket.fetch("history.json"), ("two", second))
        self.assertEqual([(method, path, sent) for method, path, sent in self.s3.asked if method == "PUT"][:3],
                         [("PUT", "/floors/shop/history.json", {"if-none-match": "*"}), ("PUT", "/floors/shop/history.json", {"if-none-match": "*"}),
                          ("PUT", "/floors/shop/history.json", {"if-match": first})])

    def test_what_has_not_changed_is_not_sent_again(self):
        tag = self.bucket.store("history.json", "one")
        self.assertEqual(self.bucket.fetch("history.json", tag), (keep.SAME, tag))
        self.assertEqual(self.s3.asked[-1], ("GET", "/floors/shop/history.json", {"if-none-match": tag}))

    def test_writing_over_something_that_is_no_longer_there_at_all_is_a_clash_and_not_a_refusal(self):
        tag = self.bucket.store("history.json", "one")
        del self.s3.held["/floors/shop/history.json"]
        with self.assertRaises(keep.Clash):
            self.bucket.store("history.json", "two", tag)                     # S3 answers 404 to `If-Match` on nothing
        self.assertTrue(self.bucket.store("history.json", "two"))

    def test_another_write_of_the_same_thing_under_way_is_a_clash_too(self):
        self.s3.how, self.s3.only = 409, ("PUT",)
        with self.assertRaises(keep.Clash):
            self.bucket.store("history.json", "one")

    def test_a_refusal_or_no_answer_is_said_without_s3s_words_or_the_access(self):
        for how in (403, 500, "down"):
            self.s3.how = how
            for work in (lambda: self.bucket.fetch("history.json"), lambda: self.bucket.store("history.json", "one")):
                with self.assertRaises(keep.KeepError) as said:
                    work()
                self.assertNotIsInstance(said.exception, keep.Clash)
                for secret in (made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"]):
                    self.assertNotIn(secret, str(said.exception))

    def test_of_many_who_write_over_one_version_at_the_same_instant_exactly_one_does(self):
        for round_ in range(10):
            text, tag = self.bucket.fetch("history.json")
            barrier, won = threading.Barrier(6), []

            def one(n):
                barrier.wait(5)
                try:
                    self.bucket.store("history.json", f"round {round_} by {n}", tag)
                    won.append(n)
                except keep.Clash:
                    pass
            threads = [threading.Thread(target=one, args=(n,)) for n in range(6)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(10)
            self.assertEqual(len(won), 1)


class AnItemThatIsNotAValue(unittest.TestCase):
    """`unusable`: the store answered, and what it holds under the name is not a value it keeps. It is the same
    Unreachable, in the same words, marked, so every caller that does not read the mark does what it always did;
    and only `get` marks it: the other reads are as they were."""

    def setUp(self):
        self.table = made_up_aws.Table()
        self.dynamo = store.Dynamo(self.table.name, self.table.region, access=lambda: made_up_aws.ACCESS, opener=self.table, clock=lambda: T0)

    def test_get_says_unusable_for_each_and_it_is_the_unreachable_it_always_was(self):
        for item in ({"value": {"S": "{}"}}, {"value": {"N": "1"}, "version": {"S": "v"}}, {"value": {"S": "{"}, "version": {"S": "v"}},
                     {"value": {"S": "[" * 100_000}, "version": {"S": "v"}}, {"value": {"S": "{}"}, "version": {"S": "v"}, "until": {"N": "soon"}},
                     {"value": {"S": "{}"}, "version": {"S": "v"}, "until": {"S": "1"}}, {"value": {"S": "{}"}, "version": {"S": "v"}, "until": {"N": "9" * 100_000}}):
            self.table.items["a/thing"] = {"name": {"S": "a/thing"}, **item}
            with self.assertRaises(store.Unreachable) as said:
                self.dynamo.get("a/thing")
            self.assertIs(type(said.exception), store.Unreachable)                    # the very type, and words, it always was
            self.assertEqual((str(said.exception), said.exception.throttled, said.exception.unusable), ("The store's answer could not be read.", False, True))

    def test_not_being_asked_is_never_unusable(self):
        for how in ("AccessDeniedException", "ResourceNotFoundException", "ThrottlingException", "InternalServerError", "SomethingNew", "down", "hang"):
            self.table.how = how
            quick = store.Dynamo(self.table.name, self.table.region, access=lambda: made_up_aws.ACCESS, opener=self.table, timeout=0.05)
            with self.assertRaises(store.StoreError) as said:
                quick.get("a/thing")
            self.assertFalse(getattr(said.exception, "unusable", False), how)

    def test_the_other_reads_are_as_they_were(self):
        self.table.items["a/count"] = {"name": {"S": "a/count"}, "count": {"S": "x"}}
        self.table.items["a/lease"] = {"name": {"S": "a/lease"}, "owner": {"S": "me"}, "until": {"S": "x"}}
        for work in (lambda: self.dynamo.count("a/count", 0), lambda: self.dynamo.leased("a/lease")):
            with self.assertRaises(store.Unreachable) as said:
                work()
            self.assertEqual((type(said.exception), said.exception.unusable), (store.Unreachable, False))

    def test_in_memory_only_what_was_written_round_it(self):
        held = store.Memory(clock=lambda: T0)
        held.put("a/thing", {"a": 1})
        self.assertEqual(held.get("a/thing").value, {"a": 1})
        held.held["a/thing"]["value"] = "[" * 100_000
        with self.assertRaises(store.Unreachable) as said:
            held.get("a/thing")
        self.assertTrue(said.exception.unusable)


if __name__ == "__main__":
    unittest.main()
