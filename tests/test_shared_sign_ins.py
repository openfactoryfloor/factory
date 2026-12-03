"""Several copies of a hosted server sharing one store (factory/shared.py): signing in, staying signed in, renewing
and the limits, with requests going to whichever copy. The rule under test: two copies sharing a store cannot be
told from one. DynamoDB, KMS and GitHub are all made up; every token is a made-up string."""
import datetime
import hashlib
import http.client
import http.server
import json
import pathlib
import random
import sys
import threading
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
import test_stay_signed_in as before  # noqa: E402  (its made-up KMS and its stand-in for a person's floors)
from factory import app, kms, shared, signin, store  # noqa: E402

NAME = "floor.example.com"
SERVER = "https://" + NAME
T0 = 1_800_000_000.0
HOURS = 28800
SECRET_MARK = "made-up-client-secret-0123456789abcdef"


class Died(BaseException):
    """A copy of the server that is gone: whatever it was doing stops there, and none of its tidying up happens."""


class Wire:
    """One copy's own line to the made-up DynamoDB. A copy that has died (`dead`) sends nothing more."""

    def __init__(self, table):
        self.table, self.dead = table, False

    def __call__(self, req, timeout):
        if self.dead:
            raise Died()
        return self.table(req, timeout)


class GitHub:
    """GitHub's sign-in addresses, made up, and strict about the one thing that matters here: a refresh token
    works ONCE. Every token, refresh token and device code it ever issued is written down (`issued`), and so is
    every time it was shown a refresh token that was spent or never was (`refused`)."""

    def __init__(self):
        self.lock, self.n, self.good, self.issued, self.asked, self.refused = threading.Lock(), 0, set(), [], [], []
        self.lasts, self.approved, self.how, self.renewals, self.gate, self.asking, self.after_renewal = HOURS, True, None, 0, None, threading.Event(), None

    def pair(self):
        self.n += 1
        token, refresh = f"ghu_MADEUPTOKEN{self.n:05d}", f"ghr_MADEUPREFRESH{self.n:05d}"
        self.issued += [token, refresh]
        if not self.lasts:
            return {"access_token": token}
        self.good.add(refresh)
        return {"access_token": token, "expires_in": self.lasts, "refresh_token": refresh, "refresh_token_expires_in": 15897600}

    def __call__(self, req, timeout):
        fields = dict(urllib.parse.parse_qsl(req.data.decode()))
        self.asked.append((req.full_url, fields))
        if req.full_url == signin.DEVICE:
            with self.lock:
                self.n += 1
                code = f"device-code-MADEUP{self.n:05d}"
                self.issued.append(code)
            return before.Resp({"device_code": code, "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device", "interval": 5, "expires_in": 900})
        if fields.get("grant_type") == "refresh_token":
            if self.gate is not None:
                self.asking.set()
                self.gate.wait(5)
            if self.how == "down":
                raise urllib.error.URLError("unreachable")
            with self.lock:
                self.renewals += 1
                if self.how == "no" or fields["refresh_token"] not in self.good:
                    self.refused.append(fields["refresh_token"])
                    found = {"error": "bad_refresh_token"}
                else:
                    self.good.discard(fields["refresh_token"])      # spent: it never works again
                    found = self.pair()
            if self.after_renewal is not None:
                self.after_renewal()
            return before.Resp(found)
        if "device_code" in fields and not self.approved:
            return before.Resp({"error": "authorization_pending"})
        if self.how == "down":
            raise urllib.error.URLError("unreachable")
        with self.lock:
            return before.Resp(self.pair())


class Copy:
    """One copy of the server. Its memory is its own; the store, KMS and GitHub are everybody's."""

    def __init__(self, world, letter, name=NAME, held_to=None):
        self.world, self.letter, self.wire, self.made, self.said, self.fast = world, letter, Wire(world.table), [], [], 0      # fast: how many seconds this copy's clock is ahead
        clock = self.clock = lambda: world.now[0] + self.fast
        self.store = store.Dynamo(world.table.name, world.table.region, name, access=lambda: made_up_aws.ACCESS, opener=self.wire, clock=clock, timeout=world.timeout)
        # `held_to`: the copy's role may use the key only for words that name this address (before.HeldTo), as a floor's is.
        self.role = before.HeldTo(world.kms, held_to) if held_to else None
        key = self.key = kms.Key(before.KEY, "eu-west-2", access=lambda: made_up_aws.ACCESS, opener=self.role or world.kms, clock=lambda: datetime.datetime.fromtimestamp(world.now[0], datetime.timezone.utc))

        def make(token):
            self.made.append(before.Person(token, world.who_is.get(token, "octocat")))
            return self.made[-1]

        def standing(mine):
            world.door.append((letter, mine.token))
            found = world.standings.get(mine.token, world.standing)
            if found == "down":
                raise OSError("GitHub would not say")
            return found
        self.signins = shared.SignIns("Iv1.client", "example/shop", self.store, key, "https://" + name, opener=world.gh, clock=clock, make=make, let_in="write",
                                      standing=standing, secret=SECRET_MARK if world.one_click else "", say=self.said.append)
        self.callers = shared.Callers(self.store, clock=clock)

    def signed_in(self, sid):
        return self.signins.projects_for(sid) is not None

    def token(self, sid):
        mine = self.signins.projects_for(sid)
        return mine.token if mine is not None else None


class World:
    def __init__(self, copies=2, one_click=True, timeout=store.TIMEOUT):
        self.now, self.table, self.kms, self.gh, self.one_click, self.timeout = [T0], made_up_aws.Table(), before.Kms(), GitHub(), one_click, timeout
        self.standing, self.standings, self.who_is, self.door, self.cookies = "write", {}, {}, [], []
        self.copies = [Copy(self, letter) for letter in "ABCDEFGH"[:copies]]

    def another(self):
        self.copies.append(Copy(self, "ABCDEFGH"[len(self.copies)]))
        return self.copies[-1]

    def sign_in(self, begin=None, finish=None):
        """Sign somebody in: begun on one copy, finished on another. -> the session's id (the cookie's value)."""
        begin, finish = begin or self.copies[0], finish or self.copies[-1]
        if self.one_click:
            held, url = begin.signins.start()
            self.cookies.append(held)
            how, sid, _ = finish.signins.came_back(held, self.state(url), "the-code")
            assert how == "", how
        else:
            sid, _ = begin.signins.begin()
            self.now[0] += 6
            how = finish.signins.check(sid)
            assert how == "signed_in", how
        self.cookies.append(sid)
        return sid

    @staticmethod
    def state(url):
        return dict(urllib.parse.parse_qsl(url.partition("?")[2]))["state"]

    def secrets(self):
        """Everything that is, or could become, access: what GitHub issued, what browsers hold, and the rest."""
        opened = [value for locked in self.kms.held if self.kms.opened(locked) != kms.TEST_VALUE.decode()      # (a copy's own test value is no secret, and no record)
                  for value in json.loads(self.kms.opened(locked)).values() if isinstance(value, str)]
        return {*self.gh.issued, *self.cookies, *opened, SECRET_MARK, made_up_aws.ACCESS["secret"], made_up_aws.ACCESS["token"]}


def together(*works):
    """Run each of `works` in a thread of its own, all setting off at the same instant. -> what each answered."""
    barrier, answers = threading.Barrier(len(works)), [None] * len(works)

    def one(n):
        barrier.wait(5)
        try:
            answers[n] = works[n]()
        except BaseException as e:  # noqa: BLE001
            answers[n] = e
    threads = [threading.Thread(target=one, args=(n,)) for n in range(len(works))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    return answers


class Shared(unittest.TestCase):
    """Every test here ends by looking for anything secret where it must never be: the table, and the log."""
    copies, one_click = 2, True

    def setUp(self):
        self.world = World(self.copies, self.one_click)
        self.a, self.b = self.world.copies[0], self.world.copies[1]
        self.gh, self.table = self.world.gh, self.world.table
        self.addCleanup(self.nothing_secret_is_in_the_table_or_the_log)

    def nothing_secret_is_in_the_table_or_the_log(self):
        self.table.gate.set()
        kept, said = self.table.texts(), "\n".join(line for one in self.world.copies for line in one.said)
        for secret in self.world.secrets():
            self.assertNotIn(secret, kept)
            self.assertNotIn(secret, said)
        for locked in self.world.kms.held:               # nor is anything KMS locked ever said
            self.assertNotIn(locked, said)

    def later(self, seconds):
        self.world.now[0] += seconds


class SignedInOnEveryCopy(Shared):
    def test_somebody_who_signs_in_through_one_copy_is_signed_in_on_every_other(self):
        sid = self.world.sign_in(self.a, self.a)
        third = self.world.another()
        for one in (self.b, third, self.a):
            self.assertTrue(one.signed_in(sid), one.letter)
        self.assertEqual({one.token(sid) for one in self.world.copies}, {self.gh.issued[0]})      # the same token, unlocked by each for itself
        self.assertEqual(self.gh.renewals, 0)

    def test_a_copy_that_has_not_seen_somebody_asks_the_door_afresh_before_it_shows_them_anything(self):
        sid = self.world.sign_in(self.a, self.a)
        self.assertEqual([letter for letter, _ in self.world.door], ["A"])
        self.assertTrue(self.b.signed_in(sid))
        self.assertTrue(self.b.signed_in(sid))
        self.assertEqual([letter for letter, _ in self.world.door], ["A", "B"])                # once for each copy, with the person's own token
        self.world.standing = "read"                     # GitHub no longer lets them write: a copy that has not seen them does not let them in
        third = self.world.another()
        self.assertFalse(third.signed_in(sid))
        self.assertIsNone(self.table.items.get(f"{NAME}|session/{shared.name_of(sid)}"))        # and that no ends the session, for every copy
        self.assertFalse(self.a.signed_in(sid))
        self.assertFalse(self.b.signed_in(sid))

    def test_when_github_will_not_say_at_the_door_a_copy_lets_nobody_in_on_a_guess_and_the_session_stays(self):
        sid = self.world.sign_in(self.a, self.a)
        self.world.standing = "down"
        self.assertFalse(self.b.signed_in(sid))
        self.assertTrue(self.a.signed_in(sid))           # the copy that asked the door when it could goes on
        self.world.standing = "write"
        self.assertFalse(self.b.signed_in(sid))          # not asked again at once
        self.later(app.RENEW_AGAIN)
        self.assertTrue(self.b.signed_in(sid))

    def test_signing_out_on_one_copy_is_honoured_by_the_very_next_request_to_any_other(self):
        sid = self.world.sign_in()
        for one in self.world.copies:
            self.assertTrue(one.signed_in(sid))          # every copy has seen them, and remembers their token
        self.a.signins.out(sid)
        for one in self.world.copies:
            self.assertFalse(one.signed_in(sid), one.letter)
        self.assertNotIn(shared.name_of(sid), json.loads(self.table.items[NAME + "|house"]["value"]["S"])["s"])      # and their place is given up

    def test_a_request_from_somebody_a_copy_remembers_costs_one_read_of_the_store_and_nothing_else(self):
        sid = self.world.sign_in()
        self.assertTrue(self.b.signed_in(sid))
        asked, unlocked = len(self.table.asked), len(self.world.kms.did("Decrypt"))
        self.assertTrue(self.b.signed_in(sid))
        self.assertEqual([op for op, *_ in self.table.asked[asked:]], ["GetItem"])
        self.assertEqual(len(self.world.kms.did("Decrypt")), unlocked)

    def test_a_cookie_that_matches_nothing_costs_one_read_and_asks_nobody_else(self):
        for one in self.world.copies:
            self.assertFalse(one.signed_in("no-such-session-0123456789abcdefghij"))
        self.assertEqual([op for op, *_ in self.table.asked], ["GetItem", "GetItem"])
        self.assertEqual((self.world.kms.asked, self.gh.asked), ([], []))
        for nothing in (None, "", "short", "x" * 300, 7):                       # and what is not the shape of a cookie costs nothing at all
            self.assertFalse(self.a.signed_in(nothing))
        self.assertEqual(len(self.table.asked), 2)

    def test_a_session_ends_when_it_must_on_every_copy_whatever_a_copy_remembers(self):
        sid = self.world.sign_in()
        self.assertTrue(self.a.signed_in(sid) and self.b.signed_in(sid))
        self.gh.how = "down"                             # (so that nothing but the week itself can end it)
        self.later(app.RENEWED_SECONDS - 10)
        self.gh.how = None
        self.later(10)
        self.assertFalse(self.a.signed_in(sid))
        self.assertFalse(self.b.signed_in(sid))
        self.assertEqual(self.gh.refused, [])

    def test_what_is_kept_of_a_session_is_a_hash_a_name_some_times_and_its_tokens_locked_and_nothing_else(self):
        sid = self.world.sign_in()
        kept = json.loads(self.table.items[f"{NAME}|session/{hashlib.sha256(sid.encode()).hexdigest()}"]["value"]["S"])
        self.assertEqual(sorted(kept), ["began", "how", "locked", "login", "renewable", "token_until", "until"])
        self.assertEqual((kept["login"], kept["how"], kept["began"], kept["until"], kept["renewable"]), ("octocat", "click", int(T0), int(T0) + app.RENEWED_SECONDS, True))
        self.assertEqual(json.loads(self.world.kms.opened(kept["locked"])), {"token": self.gh.issued[0], "refresh": self.gh.issued[1], "token_until": T0 + HOURS, "early": app.RENEW_BEFORE})
        words = self.world.kms.held[kept["locked"]][1]
        self.assertEqual(words, {"factory": "session", "server": SERVER, "session": shared.name_of(sid), "how": "click", "began": str(int(T0)), "until": str(int(T0) + app.RENEWED_SECONDS)})

    def test_locked_tokens_moved_under_another_sessions_record_do_not_open_and_the_record_goes(self):
        mine, theirs = self.world.sign_in(self.a, self.a), self.world.sign_in(self.a, self.a)
        at = lambda sid: f"{NAME}|session/{shared.name_of(sid)}"      # noqa: E731
        forged = json.loads(self.table.items[at(mine)]["value"]["S"])
        forged["locked"] = json.loads(self.table.items[at(theirs)]["value"]["S"])["locked"]
        self.table.items[at(mine)]["value"]["S"] = json.dumps(forged)
        self.table.items[at(mine)]["version"]["S"] = "somebody-elses-doing"
        self.assertFalse(self.b.signed_in(mine))         # a copy that must unlock it is told no by KMS
        self.assertNotIn(at(mine), self.table.items)
        self.assertTrue(self.b.signed_in(theirs))
        self.assertEqual(self.b.token(theirs), self.gh.issued[2])

    def at(self, sid):
        return f"{NAME}|session/{shared.name_of(sid)}"

    def test_a_session_ends_when_the_ending_it_was_locked_for_comes_whatever_a_table_writer_makes_the_record_say(self):
        sid = self.world.sign_in(self.a, self.a)
        self.assertTrue(self.a.signed_in(sid))
        item = self.table.items[self.at(sid)]
        item["until"]["N"] = str(int(T0) + 400 * 86400)                        # somebody who can write the table moves the record's own ending on a year,
        said = json.loads(item["value"]["S"])
        said["token_until"] = None                                             # and says the token never lapses
        item["value"]["S"] = json.dumps(said)
        forged = json.loads(json.dumps(item))
        self.gh.how = "down"                             # (so that nothing but the ending itself can end it)
        self.later(app.RENEWED_SECONDS - 5)
        self.assertTrue(self.a.signed_in(sid))
        self.later(5)
        self.assertFalse(self.b.signed_in(sid))          # a copy that must unlock it: past the ending KMS unlocked it for
        self.assertNotIn(self.at(sid), self.table.items)                       # and the record is removed
        self.table.items[self.at(sid)] = forged          # put back, as it was
        self.assertFalse(self.a.signed_in(sid))          # a copy that remembers it: refused all the same
        self.assertNotIn(self.at(sid), self.table.items)
        self.later(30 * 86400)
        self.table.items[self.at(sid)] = json.loads(json.dumps(forged))
        for one in (self.a, self.b, self.world.another()):
            self.assertFalse(one.signed_in(sid), one.letter)

    def test_what_a_copy_acts_on_is_what_was_locked_and_not_what_the_record_says_beside_it(self):
        sid = self.world.sign_in(self.a, self.a)
        item = self.table.items[self.at(sid)]
        said = json.loads(item["value"]["S"])
        said.update(token_until=T0 + 10 ** 9, renewable=False, early=0)        # "this token is good for thirty years, and cannot be renewed"
        item["value"]["S"] = json.dumps(said)
        self.assertTrue(self.b.signed_in(sid))
        self.later(HOURS - 60)
        self.assertEqual(self.b.token(sid), self.gh.issued[2])                 # renewed when the locked time said, all the same
        for field, value in (("until", int(T0) + 400 * 86400), ("began", int(T0) + 86400), ("how", "code"), ("until", "never"), ("locked", "AAAAAAAAAAAAAAAAAAAAAAAA")):
            sid = self.world.sign_in(self.a, self.a)
            item = self.table.items[self.at(sid)]
            item["value"]["S"] = json.dumps({**json.loads(item["value"]["S"]), field: value})
            item["version"]["S"] = "a-writers-own"
            for one in (self.b, self.a):                 # a copy that must unlock it, and one that remembers another version of it
                self.assertFalse(one.signed_in(sid), field)
            self.assertNotIn(self.at(sid), self.table.items, field)

    def test_a_name_the_record_gives_that_is_not_githubs_name_for_the_token_lets_nobody_in(self):
        sid = self.world.sign_in(self.a, self.a)
        item = self.table.items[self.at(sid)]
        item["value"]["S"] = json.dumps({**json.loads(item["value"]["S"]), "login": "somebody-else"})
        self.assertFalse(self.b.signed_in(sid))
        self.assertNotIn(self.at(sid), self.table.items)

    def test_a_sign_in_whose_token_does_not_lapse_is_kept_too_with_its_token_locked(self):
        self.gh.lasts = None
        sid = self.world.sign_in()
        self.assertTrue(self.a.signed_in(sid) and self.b.signed_in(sid))
        self.assertEqual(self.a.signins.left(sid), app.SESSION_SECONDS)
        self.later(app.SESSION_SECONDS)
        self.assertFalse(self.b.signed_in(sid))

    def test_every_copy_says_how_long_a_sign_in_lasts_and_that_a_restart_does_not_end_it(self):
        self.assertEqual(self.b.signins.lasting(None), (app.RENEWED_SECONDS, True))
        self.gh.lasts = None
        sid = self.world.sign_in(self.a, self.a)
        self.assertEqual(self.a.signins.lasting(sid), (app.SESSION_SECONDS, True))
        self.assertEqual(self.world.another().signins.lasting(None), (app.SESSION_SECONDS, True))      # what the last session made on any copy was to last
        self.assertEqual(self.b.signins.left(sid), app.SESSION_SECONDS)


class OneClickAcrossCopies(Shared):
    def test_a_sign_in_begun_on_one_copy_comes_back_on_another_once_and_a_replay_on_either_is_refused(self):
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        how, sid, _ = self.b.signins.came_back(held, self.world.state(url), "the-code")
        self.world.cookies.append(sid)
        self.assertEqual(how, "")
        self.assertTrue(self.a.signed_in(sid))
        asked = len(self.gh.asked)
        for one in (self.a, self.b):
            self.assertEqual(one.signins.came_back(held, self.world.state(url), "the-code"), ("expired", None, None))
        self.assertEqual(len(self.gh.asked), asked)      # and GitHub is asked nothing by a replay

    def test_the_same_way_back_arriving_at_two_copies_at_the_same_instant_signs_in_once(self):
        for _ in range(15):
            held, url = self.a.signins.start()
            self.world.cookies.append(held)
            asked = len(self.gh.asked)
            answers = together(*(lambda one=one: one.signins.came_back(held, self.world.state(url), "the-code") for one in (self.a, self.b)))
            self.world.cookies += [sid for _, sid, _ in answers if sid]
            self.assertEqual(sorted(how for how, _, _ in answers), ["", "expired"], answers)
            self.assertEqual(len(self.gh.asked) - asked, 1)      # the code was swapped once

    def test_wrong_states_are_counted_once_for_all_copies_and_the_fifth_spends_the_attempt_wherever_it_arrives(self):
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        for n in range(app.WRONG_STATES):
            one = self.world.copies[n % 2]
            self.assertEqual(one.signins.came_back(held, "not-the-state", "the-code"), ("mismatch", None, None))
        self.assertEqual(self.b.signins.came_back(held, self.world.state(url), "the-code"), ("expired", None, None))
        self.assertEqual(self.gh.asked, [])

    def test_four_wrong_states_spread_over_two_copies_leave_the_real_way_back_good(self):
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        for n in range(app.WRONG_STATES - 1):
            self.world.copies[n % 2].signins.came_back(held, "not-the-state", "the-code")
        how, sid, _ = self.a.signins.came_back(held, self.world.state(url), "the-code")
        self.world.cookies.append(sid)
        self.assertEqual(how, "")

    def test_an_attempt_runs_out_after_ten_minutes_on_every_copy(self):
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        self.later(app.ATTEMPT_SECONDS)
        self.assertEqual(self.b.signins.came_back(held, self.world.state(url), "the-code"), ("expired", None, None))

    def test_what_is_kept_of_an_attempt_is_a_hash_of_its_state_and_its_verifier_locked(self):
        held, url = self.a.signins.start()
        self.world.cookies += [held, self.world.state(url)]
        kept = json.loads(self.table.items[f"{NAME}|attempt/{shared.name_of(held)}"]["value"]["S"])
        self.assertEqual(sorted(kept), ["began", "locked", "state", "until", "used", "web"])
        self.assertEqual(kept["state"], hashlib.sha256(self.world.state(url).encode()).hexdigest())
        self.assertEqual(list(json.loads(self.world.kms.opened(kept["locked"]))), ["verifier"])

    def test_a_sign_in_github_refuses_or_the_door_refuses_keeps_nothing_and_gives_up_its_place(self):
        self.world.standing = "read"
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        self.assertEqual(self.b.signins.came_back(held, self.world.state(url), "the-code"), ("not_allowed", None, "octocat"))
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        self.assertEqual(self.b.signins.came_back(held, self.world.state(url), "the-code", refused=True)[0], "refused_there")
        self.assertEqual(json.loads(self.table.items[NAME + "|house"]["value"]["S"]), {"p": {}, "s": {}})
        self.assertEqual([name for name in self.table.items if "session/" in name or "attempt/" in name], [])

    def test_a_copy_started_with_one_click_refuses_the_code_way_and_asks_nobody(self):
        with self.assertRaises(signin.SignInError):
            self.a.signins.begin()
        self.assertEqual((self.gh.asked, self.table.asked), ([], []))


class ACodeAcrossCopies(Shared):
    one_click = False

    def test_a_code_begun_on_one_copy_is_checked_on_another(self):
        self.gh.approved = False
        sid, show = self.a.signins.begin()
        self.world.cookies.append(sid)
        self.assertEqual(show["user_code"], "ABCD-1234")
        self.later(6)
        self.assertEqual(self.b.signins.check(sid), "waiting")
        self.gh.approved = True
        self.later(6)
        self.assertEqual(self.a.signins.check(sid), "signed_in")
        self.assertEqual(self.b.signins.check(sid), "signed_in")
        self.assertTrue(self.b.signed_in(sid))

    def test_github_is_asked_no_more_often_than_it_said_however_many_copies_are_asked(self):
        self.gh.approved = False
        sid, _ = self.a.signins.begin()
        self.world.cookies.append(sid)
        asked = lambda: len([1 for url, fields in self.gh.asked if "device_code" in fields])      # noqa: E731
        for one in (self.a, self.b, self.a, self.b):
            self.assertEqual(one.signins.check(sid), "waiting")
        self.assertEqual(asked(), 0)                     # five seconds have not passed since it was begun
        self.later(5)
        for one in (self.b, self.a, self.b):
            self.assertEqual(one.signins.check(sid), "waiting")
        self.assertEqual(asked(), 1)

    def test_the_same_check_arriving_at_two_copies_at_the_same_instant_asks_github_once_and_signs_in_once(self):
        for _ in range(10):
            sid, _ = self.a.signins.begin()
            self.world.cookies.append(sid)
            self.later(6)
            asked = len(self.gh.asked)
            answers = together(lambda: self.a.signins.check(sid), lambda: self.b.signins.check(sid))
            self.assertIn(sorted(answers), (["signed_in", "waiting"], ["signed_in", "signed_in"]), answers)
            self.assertEqual(len(self.gh.asked) - asked, 1)

    def test_the_device_code_is_kept_locked(self):
        sid, _ = self.a.signins.begin()
        self.world.cookies.append(sid)
        kept = json.loads(self.table.items[f"{NAME}|attempt/{shared.name_of(sid)}"]["value"]["S"])
        self.assertEqual(json.loads(self.world.kms.opened(kept["locked"])), {"device_code": self.gh.issued[0]})

    def test_a_code_that_was_refused_or_ran_out_is_over_on_every_copy(self):
        sid, _ = self.a.signins.begin()
        self.world.cookies.append(sid)
        self.later(900)
        self.assertEqual(self.b.signins.check(sid), "expired")
        self.assertEqual(self.a.signins.check(None), "expired")

    def test_signing_out_part_way_through_on_one_copy_ends_the_sign_in_on_the_other(self):
        sid, _ = self.a.signins.begin()
        self.world.cookies.append(sid)
        self.b.signins.out(sid)
        self.later(6)
        self.assertEqual(self.a.signins.check(sid), "expired")


class Renewal(Shared):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(shared, "RENEW_WAIT", 0.3)
        patch.start()
        self.addCleanup(patch.stop)

    def due(self):
        self.later(HOURS - app.RENEW_BEFORE + 1)

    def test_a_token_renewed_by_one_copy_is_taken_up_by_the_others_and_github_is_asked_once(self):
        sid = self.world.sign_in()
        self.assertEqual(self.a.token(sid), self.gh.issued[0])
        self.assertEqual(self.b.token(sid), self.gh.issued[0])
        self.due()
        self.assertEqual(self.a.token(sid), self.gh.issued[2])
        self.assertEqual(self.b.token(sid), self.gh.issued[2])
        self.assertEqual(self.b.made[-1].told, [self.gh.issued[2]])            # its floors were told of the new token
        self.assertEqual((self.gh.renewals, self.gh.refused), (1, []))

    def test_two_copies_asked_at_the_same_instant_never_both_spend_the_refresh_token(self):
        sid = self.world.sign_in()
        third = self.world.another()
        for round_ in range(12):
            for one in self.world.copies:
                one.signed_in(sid)
            self.due()
            before_ = self.gh.renewals
            answers = together(*(lambda one=one: one.token(sid) for one in (self.a, self.b, third)))
            self.assertEqual(self.gh.renewals - before_, 1, round_)
            self.assertEqual(self.gh.refused, [])
            self.assertEqual({one.token(sid) for one in self.world.copies}, {self.gh.issued[-2]})      # and all of them go on with the new one
            self.assertTrue(all(isinstance(token, str) for token in answers), answers)

    def test_a_copy_that_finds_another_renewing_waits_a_little_and_is_given_what_it_saved(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.gate = threading.Event()
        first = threading.Thread(target=lambda: self.a.token(sid))
        first.start()
        self.assertTrue(self.gh.asking.wait(5))          # A holds the lease and is asking GitHub
        self.assertEqual(self.b.token(sid), self.gh.issued[0])        # B waited a little, and carries on with the token held, which is still good
        self.gh.gate.set()
        first.join(5)
        self.assertEqual(self.b.token(sid), self.gh.issued[2])
        self.assertEqual((self.gh.renewals, self.gh.refused), (1, []))

    def test_a_token_github_refuses_early_is_renewed_once_whichever_copies_notice(self):
        sid = self.world.sign_in()
        mine_a, mine_b, was = self.a.signins.projects_for(sid), self.b.signins.projects_for(sid), self.gh.issued[0]
        self.assertEqual(mine_a.renewer(was), self.gh.issued[2])               # GitHub said 401 to a reading on A (app.Renewing)
        self.assertEqual(mine_b.renewer(was), self.gh.issued[2])               # and to one on B, which finds it renewed already
        self.assertEqual((self.gh.renewals, self.gh.refused), (1, []))

    def test_a_renewal_github_refuses_ends_the_session_on_every_copy_once_no_copy_can_be_holding_a_new_pair(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.how = "no"
        self.assertIsNone(self.a.token(sid))             # the record has not moved: for a while nothing is removed, and nothing is opened by it either
        self.assertIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)
        for _ in range(5):                               # however often they ask, on whichever copy, GitHub is not offered the refused token again
            self.later(app.RENEW_AGAIN / 3)
            self.assertEqual((self.a.token(sid), self.b.token(sid)), (None, None))
        self.assertEqual(len(self.gh.refused), 1)
        self.later(shared.RENEW_GRACE)
        self.assertFalse(self.b.signed_in(sid))          # still refused, still unchanged, by whichever copy: the sign-in is over
        self.assertFalse(self.a.signed_in(sid))
        self.assertNotIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)
        self.assertNotIn(shared.name_of(sid), json.loads(self.table.items[NAME + "|house"]["value"]["S"])["s"])

    def test_removing_the_note_of_a_refusal_restarts_no_wait_and_shows_nothing(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.how = "no"
        note = f"{NAME}|refused/{shared.name_of(sid)}"
        self.assertIsNone(self.a.token(sid))
        self.assertIn(note, self.table.items)
        for _ in range(4):                               # somebody who can write the table takes the note away, again and again
            self.later(shared.RENEW_GRACE / 4 - 1)
            self.table.items.pop(note, None)
            self.assertIsNone(self.a.token(sid))         # A remembers when GitHub first said no: it asks nobody, and opens nothing
            self.assertNotIn(note, self.table.items)     # (and does not write the note again for it)
        self.assertEqual(len(self.gh.refused), 1)
        self.later(5)
        self.assertIsNone(self.a.token(sid))             # the wait A began is over when it was always going to be: the session is ended
        self.assertNotIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)
        self.assertEqual(len(self.gh.refused), 1)

    def test_a_copy_that_had_not_met_the_refusal_is_bought_one_ask_and_one_wait_by_a_removed_note_and_shows_nothing_in_it(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.how = "no"
        note = f"{NAME}|refused/{shared.name_of(sid)}"
        self.assertIsNone(self.a.token(sid))
        self.later(shared.RENEW_GRACE - 5)
        self.assertIsNone(self.b.token(sid))             # B reads the note: GitHub is not asked, and B waits from A's first no
        self.assertEqual(len(self.gh.refused), 1)
        third = self.world.another()
        del self.table.items[note]                       # the note is taken away before a copy that knows nothing of it is asked
        self.assertIsNone(third.token(sid))              # it asks GitHub once, is refused, and begins a wait of its own: opening nothing
        self.assertEqual(len(self.gh.refused), 2)
        self.later(10)
        self.assertIsNone(self.a.token(sid))             # A and B end the session when their wait was always going to end, whatever the third copy thinks
        self.assertNotIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)

    def test_a_note_that_says_the_refusal_is_yet_to_come_does_not_make_the_wait_longer(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.how = "no"
        self.assertIsNone(self.a.token(sid))
        name = shared.name_of(sid)
        self.a.store.put("refused/" + name, {"at": self.world.now[0] + 10**6, "version": self.a.signins.local[name].version})
        self.assertIsNone(self.b.token(sid))             # B takes the note for GitHub's answer, and counts from now, not from the time written in it
        self.later(shared.RENEW_GRACE)
        self.assertIsNone(self.b.token(sid))
        self.assertNotIn(f"{NAME}|session/{name}", self.table.items)

    def test_when_github_cannot_be_asked_to_renew_nothing_is_decided_and_it_is_tried_again_later(self):
        sid = self.world.sign_in()
        self.due()
        self.gh.how = "down"
        self.assertEqual(self.a.token(sid), self.gh.issued[0])
        self.assertEqual(self.b.token(sid), self.gh.issued[0])
        self.gh.how = None
        self.assertEqual(self.a.token(sid), self.gh.issued[0])                 # not asked again within half a minute
        self.later(app.RENEW_AGAIN)
        self.assertEqual(self.a.token(sid), self.gh.issued[2])
        self.assertEqual(self.gh.refused, [])

    def test_a_copy_that_dies_before_github_is_asked_strands_nobody_for_longer_than_the_lease(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.how = "down"

        def dies():
            self.a.wire.dead = True                      # A has the lease, has asked GitHub in vain, and is gone
        self.gh.after_renewal = None
        with mock.patch.object(signin, "renew", side_effect=lambda *a, **k: (dies(), (_ for _ in ()).throw(Died()))[1]):
            with self.assertRaises(Died):
                self.a.token(sid)
        self.gh.how = None
        self.assertEqual(self.b.token(sid), self.gh.issued[0])                 # within the lease: B goes on with the token held
        self.assertEqual(self.gh.renewals, 0)
        self.later(shared.RENEW_LEASE + 1)
        self.assertEqual(self.b.token(sid), self.gh.issued[2])                 # the lease has lapsed: B renews
        self.assertEqual(self.gh.refused, [])

    def test_a_copy_that_dies_between_githubs_answer_and_the_save_costs_a_sign_in_and_nothing_worse(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.after_renewal = lambda: setattr(self.a.wire, "dead", True)     # GitHub has spent the old refresh token, and A is gone
        with self.assertRaises(Died):
            self.a.token(sid)
        self.gh.after_renewal = None
        self.assertEqual(self.b.token(sid), self.gh.issued[0])                 # within the lease nobody else spends anything
        self.assertEqual(self.gh.renewals, 1)
        self.later(shared.RENEW_LEASE + 1)
        self.assertIsNone(self.b.token(sid))             # GitHub refuses the spent token; A might yet save, for all B knows: nothing is removed, and nothing opened
        self.assertIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)
        self.later(shared.RENEW_GRACE)
        self.assertIsNone(self.b.token(sid))             # nobody did: the session ends, and they sign in again
        self.assertEqual(len(self.gh.refused), 1)        # and GitHub was offered the spent token once, not again at the end of the wait
        self.assertNotIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)
        self.assertTrue(self.b.signed_in(self.world.sign_in(self.b, self.b)))

    def test_a_new_pair_that_could_not_be_saved_is_held_and_saved_at_the_next_request(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.after_renewal = lambda: setattr(self.table, "how", "ThrottlingException")
        self.assertEqual(self.a.signins.local[shared.name_of(sid)].token, self.gh.issued[0])
        mine = self.a.signins.local[shared.name_of(sid)]
        self.assertEqual(self.a.signins._renew(shared.name_of(sid), mine), self.gh.issued[2])      # GitHub renewed; the store would not take the new pair
        self.assertTrue(mine.unsaved)
        self.table.how = self.gh.after_renewal = None
        self.assertEqual(self.a.token(sid), self.gh.issued[2])
        self.assertFalse(mine.unsaved)
        self.assertEqual(self.b.token(sid), self.gh.issued[2])
        self.assertEqual((self.gh.renewals, self.gh.refused), (1, []))

    def stalled(self, sid, where):
        """A begins a renewal and stalls, `where`: "before" asking GitHub, or "after" its answer. -> (A's thread, what lets it go on, where A's answer lands)"""
        go, there, got, real = threading.Event(), threading.Event(), [], signin.renew

        def renew(*a, **k):
            if threading.current_thread() is first and where == "before":
                there.set()
                go.wait(10)
            pair = real(*a, **k)
            if threading.current_thread() is first and where == "after":
                there.set()
                go.wait(10)
            return pair
        patch = mock.patch.object(signin, "renew", renew)
        patch.start()
        self.addCleanup(patch.stop)
        first = threading.Thread(target=lambda: got.append(self.a.token(sid)))
        first.start()
        self.assertTrue(there.wait(5))
        return first, go, got

    def test_a_copy_that_stalls_past_its_lease_before_asking_github_signs_nobody_out(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        first, go, got = self.stalled(sid, "before")
        self.later(shared.RENEW_LEASE + 5)
        self.assertEqual(self.b.token(sid), self.gh.issued[2])                 # B took the lapsed lease, renewed and saved
        go.set()
        first.join(10)
        self.assertEqual(got, [self.gh.issued[2]])       # A woke, was refused the spent token, found the record moved on, and took B's pair up
        self.assertEqual(len(self.gh.refused), 1)
        self.assertEqual({one.token(sid) for one in self.world.copies}, {self.gh.issued[2]})      # nobody is signed out, and nothing was removed

    def test_a_copy_that_stalls_past_its_lease_after_githubs_answer_still_saves_and_signs_nobody_out(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        first, go, got = self.stalled(sid, "after")
        self.later(shared.RENEW_LEASE + 5)
        self.assertIsNone(self.b.token(sid))             # B is refused the spent token, and leaves the record alone: A may hold the new pair. Meanwhile B opens nothing
        self.assertIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)
        go.set()
        first.join(10)
        self.assertEqual(got, [self.gh.issued[2]])       # A woke and saved it
        self.assertEqual(self.b.token(sid), self.gh.issued[2])                 # and B's very next request takes it up: no half minute's wait, and nobody signs in again
        self.assertEqual((self.gh.renewals, len(self.gh.refused)), (2, 1))

    def test_copies_whose_clocks_are_a_hundred_seconds_apart_sign_nobody_out_at_any_renewal(self):
        self.b.fast = 100                                # a lease taken by one is, to the other, lapsed already or good for too long
        third = self.world.another()
        third.fast = -60
        sid = self.world.sign_in(self.a, self.b)
        for round_ in range(8):
            for one in self.world.copies:
                self.assertIsNotNone(one.token(sid), round_)
            self.later(HOURS - app.RENEW_BEFORE - 50)
            answers = together(*(lambda one=one: one.token(sid) for one in self.world.copies))
            self.assertTrue(all(isinstance(token, str) for token in answers), (round_, answers))
            self.later(app.RENEW_AGAIN + 200)            # (past anybody's half-minute, and into everybody's time to renew)
            self.assertEqual(len({one.token(sid) for one in self.world.copies}), 1, round_)      # they agree, on a token that is good
            self.assertIn(self.world.copies[0].token(sid), self.gh.issued[-2:], round_)
        self.assertIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)

    def test_a_pair_no_copy_could_save_is_saved_by_the_copy_that_holds_it_before_anybody_ends_the_session(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.after_renewal = lambda: setattr(self.table, "how", "ThrottlingException")
        with mock.patch.object(shared, "SAVE_PAUSES", (0, 0.01, 0.01)):
            mine = self.a.signins.local[shared.name_of(sid)]
            self.assertEqual(self.a.signins._renew(shared.name_of(sid), mine), self.gh.issued[2])
        self.assertGreaterEqual(len([1 for op, name, *_ in self.table.asked if op == "PutItem" and "|session/" in name]), 4)      # tried again within the request
        self.table.how = self.gh.after_renewal = None
        self.later(shared.RENEW_LEASE + 1)               # the request went elsewhere, and A's lease has lapsed
        self.assertIsNone(self.b.token(sid))             # B is refused the spent token, removes nothing, and opens nothing
        self.assertEqual(self.a.token(sid), self.gh.issued[2])                 # A, asked again, saves what it held
        self.assertEqual(self.b.token(sid), self.gh.issued[2])                 # and B takes it up at its next request
        self.assertEqual(len(self.gh.refused), 1)

    def test_a_pair_that_is_never_saved_ends_the_session_for_every_copy_alike(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.after_renewal = lambda: setattr(self.table, "how", "ThrottlingException")
        with mock.patch.object(shared, "SAVE_PAUSES", (0, 0.01)):
            mine = self.a.signins.local[shared.name_of(sid)]
            self.a.signins._renew(shared.name_of(sid), mine)
        self.table.how = self.gh.after_renewal = None
        self.later(shared.RENEW_LEASE + 1)
        self.b.token(sid)
        self.later(shared.RENEW_GRACE)
        self.assertIsNone(self.b.token(sid))             # A was never asked again: B ends it
        self.assertIsNone(self.a.token(sid))             # and A, holding a pair nobody else knows, does not go on alone
        self.assertFalse(self.a.signed_in(sid) or self.b.signed_in(sid))

    def test_a_save_that_was_done_and_whose_answer_was_lost_costs_nothing(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        real, lost = self.a.wire.table, []

        def answer_lost(req, timeout):
            found = real(req, timeout)
            if b'"PutItem"' not in req.data and "PutItem" in dict(req.header_items()).get("X-amz-target", "") and b"|session/" in req.data and not lost:
                lost.append(1)
                raise TimeoutError("the answer was lost")
            return found
        self.a.wire.table = answer_lost
        self.assertEqual(self.a.token(sid), self.gh.issued[2])                 # written, the answer lost, tried again, found to be its own
        self.assertEqual(lost, [1])
        self.assertEqual(self.b.token(sid), self.gh.issued[2])
        self.assertEqual((self.gh.renewals, self.gh.refused), (1, []))

    def test_every_renewal_locks_the_new_pair_for_the_sessions_first_beginning_and_ending(self):
        sid = self.world.sign_in()
        first = dict(self.world.kms.held[json.loads(self.table.items[f"{NAME}|session/{shared.name_of(sid)}"]["value"]["S"])["locked"]][1])
        for _ in range(3):
            self.later(HOURS - 300)
            self.assertTrue(self.world.copies[_ % 2].signed_in(sid))
        kept = json.loads(self.table.items[f"{NAME}|session/{shared.name_of(sid)}"]["value"]["S"])
        self.assertEqual(self.world.kms.held[kept["locked"]][1], first)        # the week does not grow by being renewed
        self.assertEqual((kept["began"], kept["until"]), (int(T0), int(T0) + app.RENEWED_SECONDS))
        self.assertEqual(self.gh.renewals, 3)

    def test_signing_out_on_another_copy_while_a_renewal_is_under_way_brings_nothing_back(self):
        sid = self.world.sign_in()
        self.a.signed_in(sid), self.b.signed_in(sid)
        self.due()
        self.gh.gate = threading.Event()
        got = []
        first = threading.Thread(target=lambda: got.append(self.a.token(sid)))
        first.start()
        self.assertTrue(self.gh.asking.wait(5))
        self.b.signins.out(sid)
        self.gh.gate.set()
        first.join(5)
        self.assertEqual(got, [None])
        self.assertFalse(self.a.signed_in(sid) or self.b.signed_in(sid))
        self.assertNotIn(f"{NAME}|session/{shared.name_of(sid)}", self.table.items)


class TheLimits(Shared):
    def test_beginning_sign_ins_is_counted_once_for_all_copies_and_not_once_for_each(self):
        allowed = [self.world.copies[n % 2].callers.allow("203.0.113.9") for n in range(8)]
        self.assertEqual(allowed, [True] * 5 + [False] * 3)
        self.assertTrue(self.b.callers.allow("203.0.113.10"))                  # another caller is another count
        self.later(600)
        self.assertTrue(self.a.callers.allow("203.0.113.9"))                   # and the ten minutes pass for every copy alike

    def test_a_caller_beginning_through_many_copies_at_the_same_instant_gets_five_and_no_more(self):
        third = self.world.another()
        answers = together(*(lambda one=one: one.callers.allow("203.0.113.9") for one in (self.a, self.b, third) * 4))
        self.assertEqual(answers.count(True), 5, answers)

    def test_sixty_at_once_from_one_address_over_three_copies_begin_five_and_no_more(self):
        third = self.world.another()
        for round_ in range(4):
            caller = f"203.0.113.{round_}"
            answers = together(*(lambda one=one: one.callers.allow(caller) for one in (self.a, self.b, third) * 20))
            self.assertEqual((answers.count(True), answers.count(False)), (5, 55), round_)
            self.assertFalse(self.a.callers.allow(caller))

    def test_a_request_with_an_earlier_clock_reading_does_not_uncount_one_written_after_it_was_read(self):
        clock = [T0]
        callers = shared.Callers(self.a.store, clock=lambda: clock[0])
        allowed = []
        for n in range(12):                              # each reads its clock a millisecond "before" the last one did
            clock[0] = T0 - n / 1000
            allowed.append(callers.allow("203.0.113.9"))
        self.assertEqual(allowed, [True] * 5 + [False] * 7)

    def test_copies_whose_clocks_differ_by_some_seconds_still_count_five_between_them(self):
        third = self.world.another()
        self.b.fast, third.fast = 2, -1
        allowed = [self.world.copies[n % 3].callers.allow("203.0.113.9") for n in range(30)]
        self.assertEqual(allowed.count(True), 5, allowed)
        self.b.fast, third.fast = 45, -45
        self.assertEqual([self.world.copies[n % 3].callers.allow("203.0.113.77") for n in range(30)].count(True), 5)
        self.later(600 - 46)                             # ...and none begins again before every copy's ten minutes are up, give or take the difference
        self.assertFalse(third.callers.allow("203.0.113.77"))
        self.later(100)
        self.assertTrue(third.callers.allow("203.0.113.77"))

    def test_the_callers_address_is_kept_as_a_hash(self):
        self.a.callers.allow("203.0.113.9")
        self.assertNotIn("203.0.113.9", self.table.texts())

    def test_the_places_are_counted_once_for_all_copies(self):
        with mock.patch.object(app, "MAX_SESSIONS", 4):
            for n in range(4):
                held, _ = self.world.copies[n % 2].signins.start()
                self.world.cookies.append(held)
            for one in self.world.copies:                # four are signing in, through two copies: the house is full for both
                with self.assertRaises(signin.SignInError) as said:
                    one.signins.start()
                self.assertIn("signing in to this server at once", str(said.exception))
            self.assertEqual(self.gh.asked, [])

    def test_a_sign_in_is_safe_for_its_first_two_minutes_whichever_copy_the_crowd_comes_through(self):
        with mock.patch.object(app, "MAX_SESSIONS", 3):
            mine, url = self.a.signins.start()
            self.world.cookies.append(mine)
            self.later(app.SAFE_SECONDS - 1)
            for n in range(2):
                self.world.cookies.append(self.world.copies[n % 2].signins.start()[0])
            with self.assertRaises(signin.SignInError):
                self.b.signins.start()                   # nobody is stale yet: the newcomer is turned away, and mine is not put out
            self.later(1)
            newcomer, _ = self.b.signins.start()         # now mine is two minutes old and never finished: it gives up its place
            self.world.cookies.append(newcomer)
            self.assertEqual(self.a.signins.came_back(mine, self.world.state(url), "the-code"), ("expired", None, None))

    def test_nobody_signed_in_with_a_good_token_is_put_out_for_a_newcomer_on_any_copy(self):
        with mock.patch.object(app, "MAX_SESSIONS", 2):
            first, second = self.world.sign_in(self.a, self.b), self.world.sign_in(self.b, self.a)
            for one in self.world.copies:
                with self.assertRaises(signin.SignInError) as said:
                    one.signins.start()
                self.assertIn("signed in to this server at once", str(said.exception))
            self.assertTrue(self.a.signed_in(first) and self.b.signed_in(second))

    def test_a_session_nobody_has_used_since_its_token_lapsed_gives_up_its_place_and_one_renewed_meanwhile_does_not(self):
        with mock.patch.object(app, "MAX_SESSIONS", 2):
            idle, used = self.world.sign_in(self.a, self.a), self.world.sign_in(self.b, self.b)
            self.later(HOURS - 60)
            self.assertTrue(self.b.signed_in(used))      # renewed, eight more hours
            house = self.table.items[NAME + "|house"]
            said = json.loads(house["value"]["S"])
            said["s"][shared.name_of(used)][0] = T0 + HOURS      # ...but suppose the house was never told
            house["value"]["S"] = json.dumps(said)
            self.later(120)
            newcomer = self.world.sign_in(self.a, self.b)
            self.assertTrue(self.a.signed_in(used))      # the one whose token is good kept its place
            self.assertFalse(self.b.signed_in(idle))     # the one nobody had used gave up its own
            self.assertTrue(self.b.signed_in(newcomer))


class PlacesHeldByNobody(Shared):
    def dies_writing_the_session(self, one):
        """Somebody signs in through `one`, which dies after their place is taken and before their session is written."""
        held, url = one.signins.start()
        self.world.cookies.append(held)

        def dies(op, name):
            if op == "PutItem" and "|session/" in name:
                self.table.before = None
                raise Died()
        self.table.before = dies
        with self.assertRaises(Died):
            one.signins.came_back(held, self.world.state(url), "the-code")

    def test_places_taken_by_copies_that_died_before_writing_the_session_are_nobodys_within_minutes(self):
        with mock.patch.object(app, "MAX_SESSIONS", 3):
            for n in range(3):
                self.dies_writing_the_session(self.world.copies[n % 2])
            self.assertEqual(len(json.loads(self.table.items[NAME + "|house"]["value"]["S"])["s"]), 3)      # the house is full, of nobody
            with self.assertRaises(signin.SignInError):
                self.a.signins.start()                   # for the moment they might be sessions being written
            self.later(shared.GHOST_SECONDS)
            sid = self.world.sign_in(self.a, self.b)     # two minutes on, not eight hours, a newcomer comes in
            self.assertTrue(self.b.signed_in(sid))

    def test_a_real_sessions_place_is_never_taken_for_a_ghosts(self):
        with mock.patch.object(app, "MAX_SESSIONS", 2):
            first, second = self.world.sign_in(self.a, self.b), self.world.sign_in(self.b, self.a)
            self.later(shared.GHOST_SECONDS + 60)
            with self.assertRaises(signin.SignInError):
                self.a.signins.start()
            self.assertTrue(self.a.signed_in(first) and self.b.signed_in(second))

    def test_a_sign_out_while_the_house_cannot_be_written_is_a_sign_out_and_its_place_is_found_to_be_nobodys(self):
        with mock.patch.object(app, "MAX_SESSIONS", 2):
            first, second = self.world.sign_in(self.a, self.a), self.world.sign_in(self.b, self.b)
            self.table.how, self.table.only = "InternalServerError", lambda op, name: name.endswith("|house") and op != "GetItem"
            self.a.signins.out(first)                    # no failure is said: they are signed out
            self.table.how = None
            self.assertFalse(self.b.signed_in(first))
            self.assertIn(shared.name_of(first), json.loads(self.table.items[NAME + "|house"]["value"]["S"])["s"])      # the house still counts them
            self.later(shared.GHOST_SECONDS + 1)
            newcomer = self.world.sign_in(self.b, self.a)                      # a full house looks before it turns anybody away
            self.assertTrue(self.a.signed_in(newcomer) and self.b.signed_in(second))

    def test_a_session_whose_write_failed_leaves_no_record_behind(self):
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        self.table.how, self.table.only = "InternalServerError", lambda op, name: op == "PutItem" and "|session/" in name
        with self.assertRaises(store.StoreError):
            self.b.signins.came_back(held, self.world.state(url), "the-code")
        self.table.how = None
        self.assertEqual(json.loads(self.table.items[NAME + "|house"]["value"]["S"]), {"p": {}, "s": {}})
        self.assertEqual([name for name in self.table.items if "|session/" in name], [])


class ACodeThatCouldNotBeKept(Shared):
    one_click = False

    def test_a_code_github_took_whose_session_could_not_be_kept_tells_the_page_so_and_does_not_leave_it_waiting(self):
        sid, _ = self.a.signins.begin()
        self.world.cookies.append(sid)
        self.later(6)
        self.table.how, self.table.only = "InternalServerError", lambda op, name: op == "PutItem" and "|session/" in name
        with self.assertRaises(signin.SignInError) as said:
            self.b.signins.check(sid)
        self.assertIn("could not be kept here", str(said.exception))
        self.table.how = None
        self.later(6)
        self.assertEqual(self.a.signins.check(sid), "expired")                 # not "waiting", on a code that is spent
        self.assertFalse(self.a.signed_in(sid))


class WhenTheStoreWillNot(Shared):
    HOWS = ("AccessDeniedException", "ThrottlingException", "InternalServerError", "ResourceNotFoundException", "down")

    def test_nobody_is_taken_to_be_signed_in_when_the_store_cannot_say_and_they_are_back_when_it_can(self):
        sid = self.world.sign_in()
        self.assertTrue(self.a.signed_in(sid))
        for how in self.HOWS:
            self.table.how = how
            self.assertFalse(self.a.signed_in(sid), how)                       # though this copy remembers them
            self.assertFalse(self.b.signed_in(sid), how)
            self.assertIsNone(self.a.signins.left(sid))
        self.table.how = None
        self.assertTrue(self.a.signed_in(sid) and self.b.signed_in(sid))

    def test_no_sign_in_is_begun_or_finished_and_the_failure_says_nothing_secret(self):
        held, url = self.a.signins.start()
        self.world.cookies.append(held)
        for how in self.HOWS:
            self.table.how = how
            for work in (self.a.signins.start, lambda: self.b.signins.came_back(held, self.world.state(url), "the-code"), lambda: self.a.callers.allow("203.0.113.9")):
                with self.assertRaises(store.StoreError) as said:
                    work()
                for secret in (made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"]):
                    self.assertNotIn(secret, str(said.exception))
        self.assertEqual(self.gh.asked, [])              # and GitHub was asked nothing meanwhile
        self.table.how = None
        how, sid, _ = self.b.signins.came_back(held, self.world.state(url), "the-code")      # the attempt was not spent by any of it
        self.world.cookies.append(sid)
        self.assertEqual(how, "")

    def test_a_sign_out_that_could_not_be_done_is_not_said_to_have_been(self):
        sid = self.world.sign_in()
        self.table.how = "ThrottlingException"
        with self.assertRaises(store.StoreError):
            self.a.signins.out(sid)
        self.table.how = None
        self.assertTrue(self.b.signed_in(sid))
        self.a.signins.out(sid)
        self.assertFalse(self.b.signed_in(sid))

    def test_a_store_that_fails_at_any_one_step_of_signing_in_signs_nobody_in_by_halves(self):
        """Each request the store is sent while somebody signs in is made to fail, one run for each. Whatever
        happens, the person is either signed in on every copy or on none, and nothing secret is left in the clear."""
        n, steps = 0, None
        while steps is None or n < steps:
            world = World()
            a, b = world.copies
            count = [0]

            def fail_one(op, name, count=count, n=n):
                count[0] += 1
                return count[0] == n + 1
            world.table.how, world.table.only = "InternalServerError", fail_one
            sid = None
            try:
                held, url = a.signins.start()
                world.cookies.append(held)
                how, sid, _ = b.signins.came_back(held, world.state(url), "the-code")
                world.cookies.append(sid)
            except store.StoreError:
                pass
            world.table.how = None
            steps = steps if steps is not None else None
            if count[0] <= n:                            # the sign-in was done before the nth request: every step has been tried
                steps = n
            self.assertEqual(a.signed_in(sid), b.signed_in(sid), n)
            for secret in world.secrets():
                self.assertNotIn(secret, world.table.texts(), n)
            n += 1
        self.assertGreater(steps, 8)

    def test_one_persons_store_that_hangs_holds_up_nobody_else_and_them_only_for_a_short_time(self):
        world = World(timeout=0.3)
        a, b = world.copies
        slow, quick = world.sign_in(a, a), world.sign_in(a, a)
        world.table.how, world.table.only = "hang", lambda op, name: shared.name_of(slow) in name
        done = []
        waiting = threading.Thread(target=lambda: done.append(a.signed_in(slow)))
        waiting.start()
        self.assertTrue(world.table.hung.wait(5))
        self.assertTrue(a.signed_in(quick))              # while the other's request hangs
        self.assertTrue(b.signed_in(quick))
        waiting.join(5)
        self.assertEqual(done, [False])                  # given up on after the short timeout, and not taken to be signed in
        self.table = world.table                         # (for the look for secrets at the end)
        self.world = world

    def test_a_key_that_cannot_be_used_costs_nobody_their_sign_in_and_is_asked_once_in_half_a_minute_by_a_copy(self):
        first, second = self.world.sign_in(self.a, self.a), self.world.sign_in(self.a, self.a)
        self.world.kms.how, was = "DisabledException", len(self.world.kms.did("Decrypt"))
        self.assertFalse(self.b.signed_in(first))
        self.assertFalse(self.b.signed_in(second))
        self.assertFalse(self.b.signed_in(first))
        self.assertEqual(len(self.world.kms.did("Decrypt")) - was, 1)                # the no was about the key, not about any one session
        self.assertEqual(len(self.b.said), 1)
        self.assertTrue(self.a.signed_in(first))         # a copy that remembers them needs no key
        self.world.kms.how = None
        self.later(31)
        self.assertTrue(self.b.signed_in(first) and self.b.signed_in(second))
        self.assertEqual(self.gh.refused, [])


OTHER = "other.example.com"


class OneKeyForManyFloors(unittest.TestCase):
    """Two floors, each with a table and an address of its own, sharing ONE KMS key. Each floor's role may use the
    key only for words that name its own address (before.HeldTo: the condition hosting/aws_serverless.py puts on
    the role's leave, enforced as AWS documents it)."""

    def setUp(self):
        self.world = World(0)
        self.here = [Copy(self.world, letter, NAME, SERVER) for letter in "AB"]
        self.there = [Copy(self.world, "X", OTHER, "https://" + OTHER)]
        self.world.copies = [*self.here, *self.there]
        self.a, self.b, self.x = *self.here, *self.there
        self.addCleanup(self.nothing_secret_is_in_the_table_or_the_log)

    def nothing_secret_is_in_the_table_or_the_log(self):
        kept, said = self.world.table.texts(), "\n".join(line for one in self.world.copies for line in one.said)
        for secret in (*self.world.secrets(), *self.world.kms.held):
            self.assertNotIn(secret, said)
        for secret in self.world.secrets():
            self.assertNotIn(secret, kept)

    def record(self, name, sid):
        return self.world.table.items[f"{name}|session/{shared.name_of(sid)}"]

    def test_every_lock_and_unlock_a_floor_asks_for_names_its_own_address_whichever_way_people_sign_in(self):
        for one_click in (True, False):
            world = self.world = World(0, one_click=one_click)
            a, b = world.copies = [Copy(world, letter, NAME, SERVER) for letter in "AB"]
            sid = world.sign_in(a, b)                    # an attempt locked on one copy and unlocked on the other, and a session locked
            self.assertTrue(a.signed_in(sid))            # a copy that has not seen the session unlocks it
            world.now[0] += HOURS - 60                   # the token is due: renewed, and the new pair locked
            self.assertTrue(b.signed_in(sid))
            self.assertTrue(a.signed_in(sid))            # and taken up by the other copy
            sent = [*a.role.sent, *b.role.sent]
            self.assertEqual(sorted({(("Decrypt" if "CiphertextBlob" in body else "Encrypt"), body["EncryptionContext"]["factory"]) for body in sent}),
                             [("Decrypt", "session"), ("Decrypt", "sign-in"), ("Encrypt", "session"), ("Encrypt", "sign-in")])
            for body in sent:
                self.assertEqual((body["EncryptionContext"]["server"], body["KeyId"]), (SERVER, before.KEY))
                self.assertLessEqual(set(body["EncryptionContext"]), {"factory", "server", "session", "began", "until", "how"})
            self.assertEqual((a.role.refused, b.role.refused, world.gh.refused), ([], [], []))

    def test_the_address_in_the_words_is_the_copys_own_setting_and_never_anything_a_record_says(self):
        sid = self.world.sign_in(self.a, self.a)
        item = self.record(NAME, sid)
        said = json.loads(item["value"]["S"])
        item["value"]["S"] = json.dumps({**said, "server": "https://" + OTHER, "address": "https://" + OTHER, "hosted": "https://" + OTHER})      # somebody who can write the table adds what they like
        self.assertTrue(self.b.signed_in(sid))
        self.assertEqual({body["EncryptionContext"]["server"] for body in self.b.role.sent}, {SERVER})

    def test_another_floors_record_put_in_this_floors_table_is_dropped_and_nobody_else_waits(self):
        mine, theirs = self.world.sign_in(self.a, self.a), self.world.sign_in(self.x, self.x)
        self.world.table.items[f"{NAME}|session/{shared.name_of(theirs)}"] = dict(self.record(OTHER, theirs))      # the other floor's session, whole, under this floor's name
        was = len(self.world.kms.asked)
        self.assertFalse(self.b.signed_in(theirs))       # the other floor's cookie opens nothing here
        self.assertEqual(self.b.role.refused, [])        # this floor sent its OWN address: IAM let it through, and KMS said the bytes were not locked for those words
        self.assertEqual(len(self.world.kms.asked) - was, 1)
        self.assertNotIn(f"{NAME}|session/{shared.name_of(theirs)}", self.world.table.items)      # the record is gone,
        self.assertTrue(self.b.signed_in(mine))          # nobody else waited on it,
        self.assertEqual(self.b.said, [])                # and nothing is said of the key, which is in good order
        self.assertTrue(self.x.signed_in(theirs))        # on its own floor the session is as it was

    def test_a_floors_role_cannot_have_kms_unlock_or_lock_anything_for_another_floors_address(self):
        theirs = self.world.sign_in(self.x, self.x)
        said = json.loads(self.record(OTHER, theirs)["value"]["S"])
        words = self.x.signins._words("session", shared.name_of(theirs), said["began"], said["until"], said["how"])
        self.assertEqual(self.x.signins._unlock(said["locked"], words)["token"], self.world.gh.issued[0])      # the other floor's own role opens it for these very words,
        for ask in (lambda: self.a.key.unlock(said["locked"], words),                                         # and this floor's role is refused for them by IAM,
                    lambda: self.a.key.unlock(said["locked"], {k: v for k, v in words.items() if k != "server"}),      # for words that name no address,
                    lambda: self.a.key.lock(b"something this floor would have the other accept", words)):     # and may lock nothing the other floor would open
            with self.assertRaises(kms.Unreachable) as no:
                ask()
            self.assertEqual((str(no.exception), no.exception.about_the_key), ("KMS will not just now (AccessDeniedException).", True))
        with self.assertRaises(kms.Refused):             # and with its own address in the words, the bytes are not locked for them
            self.a.key.unlock(said["locked"], {**words, "server": SERVER})
        self.assertEqual(len(self.a.role.refused), 3)

    def test_one_record_that_draws_access_denied_from_a_key_in_good_order_holds_nobody_else_out(self):
        planted, other = self.world.sign_in(self.a, self.a), self.world.sign_in(self.a, self.a)
        self.world.kms.denies = {json.loads(self.record(NAME, planted)["value"]["S"])["locked"]}      # KMS says "access denied" of this one record: not as AWS documents, and survived all the same
        self.assertFalse(self.b.signed_in(planted))
        self.assertEqual([("Decrypt" if "CiphertextBlob" in body else "Encrypt", body["EncryptionContext"]["factory"]) for body in self.b.role.sent],
                         [("Decrypt", "session"), ("Encrypt", "test"), ("Decrypt", "test")])      # the no was put to the test with the copy's own value, which opened
        self.assertTrue(self.b.signed_in(other))         # so the other person is let in at once, on the same copy
        asked = len(self.world.kms.asked)
        for _ in range(5):
            self.assertFalse(self.b.signed_in(planted))  # presented again and again: KMS is not asked about it within the half minute
        self.assertEqual(len(self.world.kms.asked), asked)
        self.assertIn(f"{NAME}|session/{shared.name_of(planted)}", self.world.table.items)      # and the record stays: a no about leave says nothing about the record
        self.assertEqual(self.b.said, [])
        self.assertTrue(self.a.signed_in(planted))       # (the copy that remembers them needs no key)
        self.world.kms.denies = set()
        self.world.now[0] += 31
        self.assertTrue(self.b.signed_in(planted))

    def test_many_such_records_cost_one_test_between_them_and_still_hold_nobody_else_out(self):
        sids = [self.world.sign_in(self.a, self.a) for _ in range(6)]
        self.world.kms.denies = {json.loads(self.record(NAME, sid)["value"]["S"])["locked"] for sid in sids[:5]}
        for sid in sids[:5]:
            self.assertFalse(self.b.signed_in(sid))
        self.assertEqual(len([body for body in self.b.role.sent if body["EncryptionContext"]["factory"] == "test"]), 2)      # one lock and one unlock of the test value, not five
        self.assertTrue(self.b.signed_in(sids[5]))

    def test_a_floor_whose_leave_names_another_address_shows_everybody_the_sign_in_card_and_drops_nobody(self):
        first, second = self.world.sign_in(self.a, self.a), self.world.sign_in(self.a, self.a)
        moved = Copy(self.world, "M", NAME, "https://an-address-it-had-before.example.com")      # the floor's address changed, and its role's leave has not been rewritten yet
        self.world.copies.append(moved)
        for _ in range(3):
            self.assertFalse(moved.signed_in(first))
            self.assertFalse(moved.signed_in(second))
        self.assertEqual([("Decrypt" if "CiphertextBlob" in body else "Encrypt", body["EncryptionContext"]["factory"]) for body in moved.role.sent],
                         [("Decrypt", "session"), ("Encrypt", "test")])      # the copy's own test value is refused too: the no is about the key, and everybody waits on it together
        self.assertEqual(len(moved.said), 1)
        self.assertIn("Sign-ins cannot be opened just now: KMS will not just now (AccessDeniedException).", moved.said[0])
        for sid in (first, second):                      # nobody's record is dropped, and they are back once the leave is right
            self.assertIn(f"{NAME}|session/{shared.name_of(sid)}", self.world.table.items)
        moved.role.server = SERVER
        self.world.now[0] += 31
        self.assertTrue(moved.signed_in(first) and moved.signed_in(second))


class AtRandom(unittest.TestCase):
    def test_three_copies_asked_at_random_agree_with_one_account_of_who_is_signed_in(self):
        """People sign in, ask, sign out and let hours pass, each request going to a copy picked at random. What
        any copy says must be what one server would say; GitHub must never be shown a refresh token twice; and
        nothing secret must ever be in the table in the clear."""
        for seed in range(6):
            rng, world = random.Random(seed), World(copies=3)
            signed = set()
            with mock.patch.object(shared, "RENEW_WAIT", 0.2):
                for step in range(120):
                    pick, what = lambda: rng.choice(world.copies), rng.random()      # noqa: E731
                    if what < 0.2 or not signed:
                        signed.add(world.sign_in(pick(), pick()))
                    elif what < 0.3:
                        gone = rng.choice(sorted(signed))
                        pick().signins.out(gone)
                        signed.discard(gone)
                        self.assertFalse(pick().signed_in(gone), (seed, step))
                    elif what < 0.4:
                        world.now[0] += rng.choice((60, 3600, HOURS - 500, HOURS))
                        if world.now[0] - T0 >= app.RENEWED_SECONDS - HOURS:      # (nobody's week runs out in this test: that has a test of its own)
                            world.now[0] = T0
                            break
                    else:
                        sid = rng.choice(sorted(signed))
                        self.assertTrue(pick().signed_in(sid), (seed, step))
                for sid in signed:
                    self.assertEqual(len({one.token(sid) for one in world.copies}), 1, seed)      # every copy uses the same token for a person
                self.assertEqual(world.gh.refused, [], seed)
                kept = world.table.texts()
                for secret in world.secrets():
                    self.assertNotIn(secret, kept, seed)


class OverTheWire(unittest.TestCase):
    """Two real servers (the real handler), one store between them, and a browser whose requests go to either."""

    def setUp(self):
        self.world, self.ports, self.seen = World(), [], []
        for one in self.world.copies:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", one.signins, app.Site(SERVER), one.callers))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.ports.append(server.server_address[1])
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)

    def ask(self, copy, method, path, cookies=()):
        conn = http.client.HTTPConnection("127.0.0.1", self.ports[copy], timeout=10)
        headers = {"Host": NAME, "X-Forwarded-For": "203.0.113.9", **({"Cookie": "; ".join(cookies)} if cookies else {})}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-Factory": "decide", "Origin": SERVER})
        conn.request(method, path, body="{}" if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode()
        conn.close()
        self.seen.append(f"{resp.status}\n{resp.msg}\n{raw}")
        return resp.status, raw, resp.msg

    @staticmethod
    def cookie(headers, name):
        return next((line.split(";")[0] for line in headers.get_all("Set-Cookie") or [] if line.startswith(name + "=")), None)

    def sign_in(self, begin=0, finish=1):
        code, _, headers = self.ask(begin, "GET", "/signin/start")
        self.assertEqual(code, 302)
        attempt = self.cookie(headers, "__Host-factory_signin")
        state = dict(urllib.parse.parse_qsl(headers["Location"].partition("?")[2]))["state"]
        code, _, headers = self.ask(finish, "GET", f"/signin/callback?code=the-code&state={state}", [attempt])
        self.assertEqual(code, 200)
        self.world.cookies += [attempt.split("=", 1)[1], state]
        return self.cookie(headers, "__Host-factory_session"), attempt, state

    def me(self, copy, session):
        code, raw, _ = self.ask(copy, "GET", "/api/v1/me", [session] if session else [])
        return json.loads(raw)

    def test_signed_in_through_one_server_and_out_through_the_other_with_every_request_going_to_either(self):
        session, attempt, state = self.sign_in(begin=0, finish=1)
        self.world.cookies.append(session.split("=", 1)[1])
        for copy in (0, 1, 0):
            said = self.me(copy, session)
            self.assertEqual((said["signed_in"], said["login"], said["sign_ins_kept"], said["sign_in_survives_restart"]), (True, "octocat", True, True), copy)
        for copy in (0, 1):                              # the way back is good once, on both
            self.assertEqual(self.ask(copy, "GET", f"/signin/callback?code=the-code&state={state}", [attempt])[0], 400)
        code, _, headers = self.ask(1, "POST", "/api/v1/sign-out", [session])
        self.assertEqual(code, 200)
        for copy in (0, 1):
            self.assertFalse(self.me(copy, session)["signed_in"])
            self.assertEqual(self.ask(copy, "GET", "/api/v1/projects", [session])[0], 401)

    def test_the_sixth_sign_in_begun_from_one_caller_is_turned_away_whichever_server_it_reaches(self):
        codes = [self.ask(n % 2, "GET", "/signin/start")[0] for n in range(7)]
        self.assertEqual(codes, [302] * 5 + [429] * 2)

    def test_when_the_store_cannot_be_asked_every_answer_is_a_refusal_in_words_and_nothing_secret(self):
        session, attempt, state = self.sign_in()
        self.world.cookies.append(session.split("=", 1)[1])
        for how in ("ThrottlingException", "AccessDeniedException", "down"):
            self.world.table.how = how
            self.assertFalse(self.me(0, session)["signed_in"])
            self.assertEqual(self.ask(1, "GET", "/api/v1/projects", [session])[0], 401)
            self.assertEqual(self.ask(0, "GET", "/signin/start")[0], 503)
            code, raw, _ = self.ask(1, "POST", "/api/v1/sign-out", [session])
            self.assertEqual((code, "The sign-out could not be done" in raw, "sign-in" in raw), (503, True, False))
        self.world.table.how = None
        self.assertTrue(self.me(1, session)["signed_in"])                      # the same cookie, once the store answers
        said = "\n".join(self.seen)
        for secret in (*self.world.gh.issued, SECRET_MARK, made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"], *self.world.kms.held):
            self.assertNotIn(secret, said)


if __name__ == "__main__":
    unittest.main()
