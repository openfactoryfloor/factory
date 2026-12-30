"""Signing in with one click (GitHub's web flow), and a sign-in that outlives its token: every way it can be refused."""
import base64
import contextlib
import hashlib
import http.client
import http.server
import io
import json
import os
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock

from factory import app, signin
import made_up_http as httperror

SECRET_MARK = "made-up-client-secret-0123456789abcdef"
TOKEN_MARK = "ghu_MADEUPTOKEN"
REFRESH_MARK = "ghr_MADEUPREFRESH"
NAME = "floor.example.com"
BACK = f"https://{NAME}/signin/callback"


class Resp:
    def __init__(self, body):
        self.body = json.dumps(body).encode() if not isinstance(body, bytes) else body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.body


class GitHub:
    """GitHub's sign-in addresses, made up. What it is asked is written down; what it answers is taken from
    `answers`, in order. With nothing left to answer it says the code is no good."""

    def __init__(self):
        self.asked, self.answers = [], []

    def __call__(self, req, timeout):
        fields = dict(urllib.parse.parse_qsl(req.data.decode()))
        self.asked.append((req.full_url, fields))
        if req.full_url == signin.DEVICE:
            return Resp({"device_code": "dev-1", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device", "interval": 5, "expires_in": 900})
        found = self.answers.pop(0) if self.answers else {"error": "bad_verification_code"}
        if isinstance(found, Exception):
            raise found
        return Resp(found)


def pair(mark="A", lasts=28800, refresh=True):
    return {"access_token": TOKEN_MARK + mark, **({"expires_in": lasts} if lasts else {}),
            **({"refresh_token": REFRESH_MARK + mark, "refresh_token_expires_in": 15897600} if refresh else {})}


class Person:
    """A signed-in person's floors, in place of the real thing: it remembers its token, and is told of a new one."""

    def __init__(self, token):
        self.token, self.deciding, self.renewer, self.told = token, False, None, []

    def renew(self, token):
        self.told.append(token)
        self.token = token

    def names(self):
        return ["example/shop"]

    def login(self):
        return {"login": "person-" + self.token[-1], "name": None}

    def state(self, project):
        return {"as_of": "now", "read_as": self.token[-1]}


def sent_back(url):
    """What GitHub was shown when the browser was sent to it."""
    where, _, query = url.partition("?")
    return where, dict(urllib.parse.parse_qsl(query))


class TheWebFlow(unittest.TestCase):
    def test_the_puzzle_is_a_sha256_of_a_verifier_only_the_server_knows(self):
        verifier, puzzle = signin.challenge()
        self.assertEqual(len(puzzle), 43)
        self.assertRegex(puzzle, r"^[A-Za-z0-9_-]{43}$")
        self.assertEqual(puzzle, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode())
        self.assertNotEqual(signin.challenge()[0], verifier)

    def test_the_browser_is_sent_to_github_with_what_the_server_chose_and_nothing_else(self):
        where, shown = sent_back(signin.authorize_url("Iv1.client", BACK, "the-state", "the-puzzle"))
        self.assertEqual(where, "https://github.com/login/oauth/authorize")
        self.assertEqual(shown, {"client_id": "Iv1.client", "redirect_uri": BACK, "state": "the-state", "code_challenge": "the-puzzle", "code_challenge_method": "S256"})

    def test_the_code_is_swapped_with_the_secret_and_the_verifier(self):
        gh = GitHub()
        gh.answers = [pair("A")]
        got = signin.exchange("Iv1.client", SECRET_MARK, "the-code", BACK, "the-verifier", gh)
        self.assertEqual(gh.asked, [(signin.TOKEN, {"client_id": "Iv1.client", "client_secret": SECRET_MARK, "code": "the-code", "redirect_uri": BACK, "code_verifier": "the-verifier"})])
        self.assertEqual(got, {"token": TOKEN_MARK + "A", "lasts": 28800, "refresh": REFRESH_MARK + "A", "refresh_lasts": 15897600})
        self.assertIsNone(signin.exchange("Iv1.client", SECRET_MARK, "the-code", BACK, "the-verifier", gh))      # GitHub says the code is no good

    def test_a_token_that_came_by_a_code_is_renewed_without_a_secret_and_one_by_one_click_with_it(self):
        gh = GitHub()
        gh.answers = [pair("B"), pair("C"), {"error": "bad_refresh_token"}]
        self.assertEqual(signin.renew("Iv1.client", "ghr_old", None, gh)["token"], TOKEN_MARK + "B")
        self.assertEqual(signin.renew("Iv1.client", "ghr_old", SECRET_MARK, gh)["refresh"], REFRESH_MARK + "C")
        self.assertIsNone(signin.renew("Iv1.client", "ghr_old", SECRET_MARK, gh))
        self.assertEqual([fields for _, fields in gh.asked][:2], [{"client_id": "Iv1.client", "grant_type": "refresh_token", "refresh_token": "ghr_old"},
                                                                  {"client_id": "Iv1.client", "grant_type": "refresh_token", "refresh_token": "ghr_old", "client_secret": SECRET_MARK}])

    def test_what_goes_wrong_is_said_without_the_secret_the_code_or_githubs_answer_in_it(self):
        def refused(req, timeout):
            raise httperror.HTTPError(req.full_url, 401, SECRET_MARK, {}, io.BytesIO((SECRET_MARK + TOKEN_MARK).encode()))

        def down(req, timeout):
            raise urllib.error.URLError(SECRET_MARK)
        for opener in (refused, down, lambda req, timeout: Resp((SECRET_MARK + " is not json").encode()), lambda req, timeout: Resp([SECRET_MARK])):
            for ask in (lambda: signin.exchange("Iv1.client", SECRET_MARK, "the-code", BACK, "the-verifier", opener), lambda: signin.renew("Iv1.client", REFRESH_MARK, SECRET_MARK, opener)):
                with self.assertRaises(signin.SignInError) as said:
                    ask()
                for mark in (SECRET_MARK, TOKEN_MARK, REFRESH_MARK, "the-code", "the-verifier"):
                    self.assertNotIn(mark, str(said.exception))
                    self.assertNotIn(mark, repr(said.exception))
                self.assertIsNone(said.exception.__cause__)                     # nothing of what went wrong rides along
                self.assertTrue(said.exception.__suppress_context__ or said.exception.__context__ is None)


class Elsewhere(http.server.BaseHTTPRequestHandler):
    """A made-up token address that says "ask over there", and the "over there" that would hand out a token."""
    asked = []

    def _answer(self):
        type(self).asked.append((self.command, self.path))
        if self.path == "/login/oauth/access_token" or self.path == "/login/device/code":
            self.send_response(self.server.how)
            self.send_header("Location", f"http://127.0.0.1:{self.server.server_address[1]}/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({**pair("X"), "device_code": "dev-x", "user_code": "XXXX-0000", "verification_uri": "https://github.com/login/device"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = do_POST = _answer

    def log_message(self, *args):
        pass


class NoRedirect(unittest.TestCase):
    """GitHub's sign-in addresses answer for themselves: an answer that sends the asker elsewhere is a failure."""

    def setUp(self):
        Elsewhere.asked = []
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Elsewhere)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        there = f"http://127.0.0.1:{self.server.server_address[1]}"
        for name, path in (("TOKEN", "/login/oauth/access_token"), ("DEVICE", "/login/device/code")):
            patch = mock.patch.object(signin, name, there + path)
            patch.start()
            self.addCleanup(patch.stop)

    def test_a_redirect_from_githubs_addresses_is_followed_nowhere_and_nobody_is_signed_in(self):
        asks = (lambda: signin.exchange("Iv1.client", SECRET_MARK, "the-code", BACK, "the-verifier"), lambda: signin.renew("Iv1.client", REFRESH_MARK, SECRET_MARK),
                lambda: signin.finish("Iv1.client", "dev-1"), lambda: signin.begin("Iv1.client"))
        for how in (301, 302, 303, 307, 308):
            self.server.how = how
            for ask in asks:
                with self.assertRaises(signin.SignInError) as said:
                    ask()
                for mark in (SECRET_MARK, REFRESH_MARK, "the-code", "elsewhere", "127.0.0.1"):
                    self.assertNotIn(mark, str(said.exception))
        self.assertEqual(len(Elsewhere.asked), 20)
        self.assertEqual({path for _, path in Elsewhere.asked}, {"/login/oauth/access_token", "/login/device/code"})      # "over there" was never asked
        self.assertEqual({method for method, _ in Elsewhere.asked}, {"POST"})

    def test_the_ordinary_opener_would_have_taken_the_answer_from_elsewhere_as_githubs(self):
        self.server.how = 302                                                   # what this guards against, shown with the opener that follows
        self.assertEqual(signin.exchange("Iv1.client", SECRET_MARK, "the-code", BACK, "the-verifier", urllib.request.urlopen)["token"], TOKEN_MARK + "X")
        self.assertIn(("GET", "/elsewhere"), Elsewhere.asked)

    def test_every_request_to_github_to_sign_in_goes_by_the_opener_that_follows_none(self):
        import inspect
        for ask in (signin.begin, signin.finish, signin.exchange, signin.renew):
            self.assertIs(inspect.signature(ask).parameters["opener"].default, signin.straight, ask.__name__)
        self.assertIs(app.SignIns("Iv1.client", "example/shop").opener, signin.straight)
        self.assertIs(app.SignIns("Iv1.client", "example/shop", secret=SECRET_MARK, address="https://" + NAME).opener, signin.straight)

    def test_an_opener_that_hands_back_a_redirect_as_an_answer_is_not_believed_either(self):
        class Moved(Resp):
            status = 302
        with self.assertRaises(signin.SignInError):
            signin.exchange("Iv1.client", SECRET_MARK, "the-code", BACK, "the-verifier", lambda req, timeout: Moved(pair("X")))


class OneClick(unittest.TestCase):
    """`SignIns` given the app's secret and its own address: begun (`start`), and the browser come back (`came_back`)."""

    def setUp(self):
        self.now, self.gh, self.standings, self.made = [1000.0], GitHub(), {}, []

        def make(token):
            self.made.append(Person(token))
            return self.made[-1]
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=make, let_in="write",
                                   standing=lambda mine: self.standings.get(mine.token[-1], "write"), secret=SECRET_MARK, address="https://" + NAME)

    def begun(self):
        held, url = self.signins.start()
        return held, sent_back(url)[1]

    def test_a_person_goes_to_github_and_comes_back_signed_in(self):
        held, shown = self.begun()
        self.assertEqual((shown["client_id"], shown["redirect_uri"], shown["code_challenge_method"]), ("Iv1.client", BACK, "S256"))
        self.assertGreaterEqual(len(shown["state"]), 40)
        self.assertEqual(self.gh.asked, [])                                     # beginning asks GitHub nothing
        self.gh.answers = [pair("A")]
        how, sid, _ = self.signins.came_back(held, shown["state"], "the-code")
        self.assertEqual(how, "")
        url, fields = self.gh.asked[0]
        self.assertEqual((url, fields["client_secret"], fields["code"], fields["redirect_uri"]), (signin.TOKEN, SECRET_MARK, "the-code", BACK))
        # the verifier sent with the code is the one the puzzle shown to GitHub was made from
        self.assertEqual(base64.urlsafe_b64encode(hashlib.sha256(fields["code_verifier"].encode()).digest()).rstrip(b"=").decode(), shown["code_challenge"])
        self.assertEqual(self.signins.projects_for(sid).token, TOKEN_MARK + "A")
        self.assertNotEqual(sid, held)                                          # the session is not named as the attempt was
        self.assertIsNone(self.signins.projects_for(held))
        self.assertEqual(self.signins.pending, {})

    def test_a_state_that_is_not_this_sign_ins_is_refused_and_the_attempt_stays_good_for_the_real_way_back(self):
        other, theirs = self.begun()
        for wrong in (theirs["state"], "", None, ["x"], "é"):
            held, shown = self.begun()
            for sent in (wrong, shown["state"][:-1], shown["state"] + "x"):     # any site can send the browser here: with a wrong state, or none
                self.assertEqual(self.signins.came_back(held, sent, "the-code"), ("mismatch", None, None), sent)
                self.assertEqual(self.signins.came_back(held, sent, None, refused=True), ("mismatch", None, None), sent)
                self.assertEqual((self.gh.asked, self.signins.signed, self.made), ([], {}, []))           # GitHub is never asked on a wrong state
                self.signins.pending[held]["wrong"] = 0                         # (well short of the limit, for this test)
            self.assertIn(held, self.signins.pending)
            self.gh.answers = [pair("A")]
            how, sid, _ = self.signins.came_back(held, shown["state"], "the-code")                        # the person's own way back from GitHub still works
            self.assertEqual((how, self.signins.projects_for(sid).token), ("", TOKEN_MARK + "A"))
            self.signins.out(sid)
            self.gh.asked.clear()
            self.made.clear()

    def test_a_few_wrong_states_spend_the_attempt_so_nothing_is_had_by_guessing(self):
        held, shown = self.begun()
        self.assertGreaterEqual(len(shown["state"]), 43)                        # 43 random characters: not to be guessed in a handful of tries, or ever
        self.assertLessEqual(app.WRONG_STATES, 5)
        for n in range(app.WRONG_STATES):
            self.assertIn(held, self.signins.pending, n)
            self.assertEqual(self.signins.came_back(held, f"guess-{n}", "the-code")[0], "mismatch")
        self.assertNotIn(held, self.signins.pending)                            # spent: its place is given up too
        self.gh.answers = [pair("A")]
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code"), ("expired", None, None))
        self.assertEqual(self.signins.came_back(held, "guess", "the-code"), ("expired", None, None))
        self.assertEqual((self.gh.asked, self.signins.signed), ([], {}))

    def test_the_right_state_spends_the_attempt_whatever_comes_of_the_exchange(self):
        for answer, refused, how in (({"error": "bad_verification_code"}, False, "refused"), (urllib.error.URLError("down"), False, "unreachable"), (None, True, "refused_there")):
            held, shown = self.begun()
            self.assertEqual(self.signins.came_back(held, "not-the-state", "the-code")[0], "mismatch")    # one wrong visit first changes nothing
            self.gh.answers = [answer] if answer else []
            self.assertEqual(self.signins.came_back(held, shown["state"], "the-code", refused=refused)[0], how)
            self.gh.answers = [pair("A")]
            self.assertEqual(self.signins.came_back(held, shown["state"], "the-code"), ("expired", None, None), how)
            self.assertNotIn(held, self.signins.pending)
        self.assertEqual(self.signins.signed, {})

    def test_the_state_is_compared_in_constant_time(self):
        held, shown = self.begun()
        with mock.patch.object(app.hmac, "compare_digest", wraps=app.hmac.compare_digest) as compared:
            self.signins.came_back(held, "not-the-state", "the-code")
        compared.assert_called_once_with(b"not-the-state", shown["state"].encode())

    def test_a_callback_played_again_signs_nobody_in(self):
        held, shown = self.begun()
        self.gh.answers = [pair("A"), pair("B")]
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code")[0], "")
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code"), ("expired", None, None))
        self.assertEqual((len(self.gh.asked), len(self.signins.signed)), (1, 1))

    def test_a_callback_that_arrives_twice_at_once_is_answered_once(self):
        held, shown = self.begun()
        second = []

        def opener(req, timeout):                                               # while GitHub is being asked, the same callback comes again
            second.append(self.signins.came_back(held, shown["state"], "the-code"))
            return Resp(pair("A"))
        self.signins.opener = opener
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code")[0], "")
        self.assertEqual((second, len(self.signins.signed)), ([("expired", None, None)], 1))

    def test_an_attempt_lasts_ten_minutes_and_no_longer(self):
        held, shown = self.begun()
        self.now[0] += app.ATTEMPT_SECONDS - 1
        self.gh.answers = [pair("A")]
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code")[0], "")
        held, shown = self.begun()
        self.now[0] += app.ATTEMPT_SECONDS + 1
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code"), ("expired", None, None))
        self.assertEqual(len(self.gh.asked), 1)

    def test_a_browser_that_began_nothing_is_refused(self):
        held, shown = self.begun()
        for nobody in (None, "", "a-guess", held[:-1], 7):
            self.assertEqual(self.signins.came_back(nobody, shown["state"], "the-code"), ("expired", None, None))
        # a sign-in begun with a code (were one ever held here) is not finished this way,
        self.signins.pending["by-a-code"] = {"device_code": "dev-1", "interval": 5, "asked": self.now[0], "began": self.now[0], "until": self.now[0] + 900}
        self.assertEqual(self.signins.came_back("by-a-code", shown["state"], "the-code")[0], "expired")
        self.assertEqual(self.signins.check(held), "expired")                   # nor a one-click one by asking as for a code
        self.assertEqual(self.gh.asked, [])

    def test_a_server_with_the_secret_begins_no_sign_in_by_code_and_asks_github_nothing(self):
        with self.assertRaises(signin.SignInError) as said:
            self.signins.begin()
        self.assertIn("with one click, not with a code", str(said.exception))
        self.assertEqual((self.gh.asked, self.signins.pending, self.signins.signed), ([], {}, {}))
        plain = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=Person)      # without the secret: as it always was
        self.assertEqual(plain.begin()[1]["user_code"], "ABCD-1234")

    def test_githubs_word_that_the_person_did_not_approve_ends_it(self):
        held, shown = self.begun()
        self.assertEqual(self.signins.came_back(held, shown["state"], None, refused=True), ("refused_there", None, None))
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code")[0], "expired")
        held, shown = self.begun()                                              # and with a code beside it, the refusal still stands
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code", refused=True)[0], "refused_there")
        self.assertEqual((self.gh.asked, self.signins.signed, self.signins.pending), ([], {}, {}))

    def test_a_code_github_will_not_swap_and_a_github_that_cannot_be_asked(self):
        held, shown = self.begun()
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code")[0], "refused")          # GitHub: bad_verification_code
        for no_code in (None, "", "has space", "x" * 300, ["x"]):
            held, shown = self.begun()
            asked = len(self.gh.asked)
            self.assertEqual(self.signins.came_back(held, shown["state"], no_code)[0], "refused", no_code)
            self.assertEqual(len(self.gh.asked), asked)                         # nothing that is not a code is sent to GitHub
        for wrong in (urllib.error.URLError("down"), httperror.HTTPError("u", 500, SECRET_MARK, {}, None), RuntimeError(SECRET_MARK)):
            held, shown = self.begun()
            self.gh.answers = [wrong]
            self.assertEqual(self.signins.came_back(held, shown["state"], "the-code"), ("unreachable", None, None))
        self.assertEqual((self.signins.signed, self.signins.pending, self.made), ({}, {}, []))

    def test_the_door_is_asked_and_somebody_not_let_in_is_told_by_name_and_nothing_of_theirs_is_kept(self):
        self.standings.update({"R": "read", "N": "none"})
        for mark in ("R", "N"):
            held, shown = self.begun()
            self.gh.answers = [pair(mark)]
            self.assertEqual(self.signins.came_back(held, shown["state"], "the-code"), ("not_allowed", None, "person-" + mark))
        self.signins.standing = lambda mine: (_ for _ in ()).throw(OSError("GitHub would not say"))
        held, shown = self.begun()
        self.gh.answers = [pair("U")]
        self.assertEqual(self.signins.came_back(held, shown["state"], "the-code"), ("unchecked", None, None))
        self.assertEqual((self.signins.signed, self.signins.pending), ({}, {}))

    def test_the_places_and_the_two_safe_minutes_hold_for_this_way_in_too(self):
        honest, shown = self.begun()                                            # somebody begins, and goes to GitHub
        for _ in range(app.MAX_SESSIONS - 1):                                   # a crowd fills every other place
            self.now[0] += 0.01
            self.signins.start()
        with self.assertRaises(signin.SignInError) as said:                     # and gets no more: nobody young is put out
            self.signins.start()
        self.assertIn("signing in", str(said.exception))
        self.gh.answers = [pair("H")]
        self.assertEqual(self.signins.came_back(honest, shown["state"], "the-code")[0], "")
        self.now[0] += app.SAFE_SECONDS                                         # the crowd's own go stale, and give up their places one by one
        late, _ = self.signins.start()
        self.assertEqual(len(self.signins.pending) + len(self.signins.signed), app.MAX_SESSIONS)
        self.assertIn(late, self.signins.pending)

    def test_a_house_full_of_signed_in_people_turns_a_newcomer_away(self):
        self.signins.signed = {f"session-{n}": {"projects": Person("x"), "until": 10.0 ** 9} for n in range(app.MAX_SESSIONS)}
        with self.assertRaises(signin.SignInError) as said:
            self.signins.start()
        self.assertIn("signed in", str(said.exception))
        self.assertEqual((self.signins.pending, len(self.signins.signed)), ({}, app.MAX_SESSIONS))

    def test_without_the_secret_or_an_address_of_its_own_there_is_no_one_click(self):
        for how in ({}, {"secret": SECRET_MARK}, {"address": "https://" + NAME}):
            plain = app.SignIns("Iv1.client", "example/shop", opener=self.gh, make=Person, **how)
            self.assertFalse(plain.one_click)
            with self.assertRaises(signin.SignInError):
                plain.start()
            self.assertEqual(plain.came_back("anything", "state", "code")[0], "expired")
        self.assertEqual(self.gh.asked, [])

    def test_the_secret_is_not_to_be_found_by_looking_at_what_is_held(self):
        held, shown = self.begun()
        self.gh.answers = [pair("A")]
        self.signins.came_back(held, shown["state"], "the-code")
        self.assertNotIn(SECRET_MARK, repr(self.signins) + repr(vars(self.signins)) + repr(self.made[0]) + repr(vars(self.made[0])))


class Going(unittest.TestCase):
    """A sign-in that goes on past its token's eight hours: renewed with the refresh token, one renewal at a time."""

    def setUp(self):
        self.now, self.gh = [0.0], GitHub()
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=Person, secret=SECRET_MARK, address="https://" + NAME)

    def by_one_click(self, answer):
        held, url = self.signins.start()
        self.gh.answers = [answer]
        how, sid, _ = self.signins.came_back(held, sent_back(url)[1]["state"], "the-code")
        self.assertEqual(how, "")
        return sid

    def by_a_code(self, answer):
        # (on a server without the secret: one with it signs nobody in by a code)
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=Person)
        sid, _ = self.signins.begin()
        self.gh.answers = [answer]
        self.now[0] += 6
        self.assertEqual(self.signins.check(sid), "signed_in")
        return sid

    def renewals(self):
        return [fields for _, fields in self.gh.asked if fields.get("grant_type") == "refresh_token"]

    def test_a_token_is_renewed_shortly_before_it_lapses_and_the_session_goes_on(self):
        sid = self.by_one_click(pair("A"))
        began = self.now[0]
        self.now[0] = began + 28800 - app.RENEW_BEFORE - 1
        mine = self.signins.projects_for(sid)
        self.assertEqual((mine.token, self.renewals()), (TOKEN_MARK + "A", []))                           # not yet
        self.now[0] = began + 28800 - app.RENEW_BEFORE + 1
        self.gh.answers = [pair("B")]
        self.assertIs(self.signins.projects_for(sid), mine)
        self.assertEqual((mine.token, mine.told), (TOKEN_MARK + "B", [TOKEN_MARK + "B"]))                 # the person's floors are told the new token
        self.assertEqual(self.renewals(), [{"client_id": "Iv1.client", "grant_type": "refresh_token", "refresh_token": REFRESH_MARK + "A", "client_secret": SECRET_MARK}])
        self.now[0] = began + 28800 + 3600                                      # past the first token's eight hours, and still signed in
        self.assertIs(self.signins.projects_for(sid), mine)
        self.assertEqual(len(self.renewals()), 1)
        self.now[0] += 28800                                                    # and the next one is bought with the NEW refresh token
        self.gh.answers = [pair("C")]
        self.signins.projects_for(sid)
        self.assertEqual(self.renewals()[1]["refresh_token"], REFRESH_MARK + "B")

    def test_a_session_left_overnight_is_renewed_when_the_person_comes_back(self):
        sid = self.by_one_click(pair("A"))
        self.now[0] += 20 * 3600                                                # the token lapsed twelve hours ago
        self.gh.answers = [pair("B")]
        self.assertEqual(self.signins.projects_for(sid).token, TOKEN_MARK + "B")

    def test_a_token_that_came_by_a_code_is_renewed_without_the_secret(self):
        sid = self.by_a_code(pair("A"))
        self.now[0] += 28800
        self.gh.answers = [pair("B")]
        self.assertEqual(self.signins.projects_for(sid).token, TOKEN_MARK + "B")
        self.assertEqual(self.renewals(), [{"client_id": "Iv1.client", "grant_type": "refresh_token", "refresh_token": REFRESH_MARK + "A"}])
        for _, fields in self.gh.asked:
            self.assertNotIn("client_secret", fields)

    def test_a_renewal_github_refuses_ends_the_session(self):
        sid = self.by_one_click(pair("A"))
        self.now[0] += 28800
        self.gh.answers = [{"error": "bad_refresh_token"}]
        self.assertIsNone(self.signins.projects_for(sid))
        self.assertEqual(self.signins.signed, {})
        self.assertIsNone(self.signins.projects_for(sid))                       # and it is not asked for again
        self.assertEqual(len(self.renewals()), 1)

    def test_a_github_that_cannot_be_asked_to_renew_says_nothing_either_way(self):
        sid = self.by_one_click(pair("A"))
        began = self.now[0]
        self.now[0] = began + 28800 - 60
        self.gh.answers = [urllib.error.URLError("down")]
        mine = self.signins.projects_for(sid)
        self.assertEqual((mine.token, len(self.renewals())), (TOKEN_MARK + "A", 1))                       # the token held may still be good: carried on with
        self.now[0] += app.RENEW_AGAIN - 1
        self.signins.projects_for(sid)
        self.assertEqual(len(self.renewals()), 1)                               # GitHub is not asked again at once
        self.now[0] += 2
        self.gh.answers = [pair("B")]
        self.assertEqual((self.signins.projects_for(sid).token, len(self.renewals())), (TOKEN_MARK + "B", 2))
        self.assertEqual(self.renewals()[1]["refresh_token"], REFRESH_MARK + "A")                         # the refresh token was not spent by the try that failed

    def test_a_renewal_that_hangs_is_waited_for_once_and_not_by_each_request_queued_behind_it(self):
        sid = self.by_one_click(pair("A"))
        self.now[0] += 28800 - 60
        hung = []

        def hangs(req, timeout):                                                # GitHub's token address says nothing for its whole timeout
            hung.append(self.now[0])
            self.now[0] += timeout
            raise TimeoutError("timed out")
        self.signins.opener = hangs
        for _ in range(5):                                                      # five requests, one behind the other, as the lock lets them through
            self.assertEqual(self.signins.projects_for(sid).token, TOKEN_MARK + "A")      # each goes through on the token held
        self.assertEqual(len(hung), 1)                                          # and only the first waited
        self.assertEqual(self.signins.signed[sid]["tried"], hung[0] + 30)       # the mark is from when the try ended
        self.assertIsNone(self.signins._renew(self.signins.signed[sid], TOKEN_MARK + "A"))      # one GitHub has just refused: no token to try again with, and no second wait
        self.assertEqual(len(hung), 1)
        self.now[0] += app.RENEW_AGAIN
        self.signins.opener = self.gh
        self.gh.answers = [pair("B")]
        self.assertEqual(self.signins.projects_for(sid).token, TOKEN_MARK + "B")                 # tried again when the time has passed

    def test_two_renewals_at_once_are_one(self):
        sid = self.by_one_click(pair("A"))
        self.now[0] += 28800
        asking, go, inner = threading.Event(), threading.Event(), self.gh

        def slow(req, timeout):
            asking.set()
            go.wait(5)
            return inner(req, timeout)
        self.signins.opener = slow
        self.gh.answers = [pair("B"), {"error": "bad_refresh_token"}]           # a second use of the refresh token would end the session
        got = []
        first = threading.Thread(target=lambda: got.append(self.signins.projects_for(sid)))
        first.start()
        self.assertTrue(asking.wait(5))
        second = threading.Thread(target=lambda: got.append(self.signins.projects_for(sid)))
        second.start()
        second.join(0.2)
        self.assertTrue(second.is_alive())                                      # the second waits for the first
        go.set()
        first.join(5), second.join(5)
        self.assertEqual((len(self.renewals()), [mine.token for mine in got]), (1, [TOKEN_MARK + "B"] * 2))
        self.assertEqual(len(self.signins.signed), 1)

    def test_a_token_github_refuses_early_is_renewed_then_and_only_once(self):
        sid = self.by_one_click(pair("A"))
        mine = self.signins.projects_for(sid)
        self.gh.answers = [pair("B")]
        self.assertEqual(mine.renewer(TOKEN_MARK + "A"), TOKEN_MARK + "B")      # GitHub said 401 to A, hours before its time
        self.assertEqual(mine.renewer(TOKEN_MARK + "A"), TOKEN_MARK + "B")      # somebody else's 401 for the old one: given the new, GitHub not asked
        self.assertEqual(len(self.renewals()), 1)
        self.gh.answers = [{"error": "bad_refresh_token"}]
        self.assertIsNone(mine.renewer(TOKEN_MARK + "B"))                       # refused: the sign-in is over
        self.assertIsNone(self.signins.projects_for(sid))

    def test_a_reading_refused_for_its_token_is_made_again_with_the_renewed_one(self):
        sent, person = [], Person("old")

        def github(req, timeout=60):
            sent.append(req.get_header("Authorization"))
            if req.get_header("Authorization") != "Bearer new":
                raise httperror.HTTPError(req.full_url, 401, "Bad credentials", {}, None)
            return "the answer"
        ask = lambda: app.Renewing(github, person)(urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer old"}))      # noqa: E731
        with self.assertRaises(urllib.error.HTTPError):                         # nobody to renew it: GitHub's no is the answer
            ask()
        person.renewer = lambda token: None
        with self.assertRaises(urllib.error.HTTPError):                         # renewal refused: the same
            ask()
        person.renewer = lambda token: token
        with self.assertRaises(urllib.error.HTTPError):                         # "renewed" to the same token: not sent again
            ask()
        self.assertEqual(sent, ["Bearer old"] * 3)
        asked = []
        person.renewer = lambda token: asked.append(token) or "new"
        self.assertEqual(ask(), "the answer")
        self.assertEqual((asked, sent[3:]), (["old"], ["Bearer old", "Bearer new"]))

        def failing(req, timeout=60):
            raise httperror.HTTPError(req.full_url, 403, "no", {}, None)
        with self.assertRaises(urllib.error.HTTPError):                         # any other refusal is not a reason to renew
            app.Renewing(failing, person)(urllib.request.Request("https://api.github.com/x", headers={"Authorization": "Bearer old"}))
        self.assertEqual(asked, ["old"])

    def test_every_floor_of_the_person_is_given_the_renewed_token(self):
        class Hub:
            def __init__(self, repo, token):
                self.repo, self.token = repo, token
        mine = app.Floors("old", whoami=lambda: None)
        mine.floors = {name: app.Projects({name: "old"}, hub=Hub) for name in ("example/shop", "example/site")}
        mine.floors["example/shop"].cost_hubs["example/shop"] = Hub("example/shop", "old")
        mine.renew("new")
        self.assertEqual(mine.token, "new")
        for floor in mine.floors.values():
            self.assertEqual([gh.token for gh in [*floor.hubs.values(), *floor.cost_hubs.values()]] + list(floor.tokens.values()), ["new"] * (len(floor.cost_hubs) + 2))

    def test_a_token_with_nothing_to_renew_it_ends_the_session_as_it_always_did(self):
        sid = self.by_a_code(pair("A", lasts=100, refresh=False))
        self.now[0] += 99
        self.assertIsNotNone(self.signins.projects_for(sid))
        self.now[0] += 2
        self.assertIsNone(self.signins.projects_for(sid))
        sid = self.by_a_code(pair("B", lasts=None, refresh=False))              # a token that does not lapse: twelve hours, as before
        self.now[0] += app.SESSION_SECONDS - 10
        self.assertIsNotNone(self.signins.projects_for(sid))
        self.now[0] += 20
        self.assertIsNone(self.signins.projects_for(sid))
        self.assertEqual(self.renewals(), [])

    def test_a_renewed_sign_in_still_ends_after_a_week(self):
        sid = self.by_one_click(pair("A"))
        for _ in range(7 * 3 - 1):
            self.now[0] += 28800 - 300
            self.gh.answers = [pair("N")]
            self.assertIsNotNone(self.signins.projects_for(sid))
        self.now[0] += 28800
        self.assertIsNone(self.signins.projects_for(sid))

    def test_a_session_nobody_has_used_since_its_token_lapsed_gives_its_place_to_a_newcomer(self):
        left = self.by_one_click(pair("L"))                                     # signed in, and the tab closed
        self.now[0] += 28800 + 60
        here = self.by_one_click(pair("H"))                                     # somebody at work now
        for n in range(app.MAX_SESSIONS - 2):
            self.signins.signed[f"session-{n}"] = {"projects": Person("x"), "until": 10.0 ** 9, "token_until": None}
        held, url = self.signins.start()                                        # the house is full of signed-in people: the newcomer still gets a place,
        self.assertNotIn(left, self.signins.signed)                             # the one left idle past its token's life gave it up,
        self.assertIn(here, self.signins.signed)                                # and nobody whose token is good was put out
        with self.assertRaises(signin.SignInError):
            self.signins.start()

    def test_neither_token_is_written_anywhere(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HOME": tmp, "XDG_CACHE_HOME": tmp, "TMPDIR": tmp}):
            sid = self.by_one_click(pair("A"))
            self.now[0] += 28800
            self.gh.answers = [pair("B")]
            self.signins.projects_for(sid)
            for folder, _, files in os.walk(tmp):
                for name in files:
                    text = open(os.path.join(folder, name), errors="replace").read()
                    for mark in (TOKEN_MARK, REFRESH_MARK, SECRET_MARK):
                        self.assertNotIn(mark, text)


class OverTheWire(unittest.TestCase):
    """The real handler, hosted at an https name behind a proxy, given the secret: the two visits of a one-click sign-in."""

    def setUp(self):
        self.gh, self.standings, self.now = GitHub(), {}, [1000.0]
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=Person, let_in="write",
                                   standing=lambda mine: self.standings.get(mine.token[-1], "write"), secret=SECRET_MARK, address="https://" + NAME)
        self.callers = app.Callers(most=4, seconds=600, clock=lambda: 0.0)
        self.serve(self.signins)
        self.seen = []                                   # every answer's status line, headers and body, as text

    def serve(self, signins):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", signins, app.Site("https://" + NAME), self.callers))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, cookies=None, forwarded="203.0.113.9", more=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": NAME, "X-Forwarded-For": forwarded, **({"Cookie": "; ".join(cookies)} if cookies else {}), **(more or {})}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-Factory": "decide", "Origin": "https://" + NAME})
        conn.request(method, path, body="{}" if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw = resp.read().decode()
        conn.close()
        self.seen.append(f"{resp.status} {resp.reason}\n{resp.msg}\n{raw}")
        return resp.status, raw, resp.msg

    @staticmethod
    def cookies(headers):
        return {line.split("=", 1)[0]: line for line in headers.get_all("Set-Cookie") or []}

    def begin(self, **how):
        code, _, headers = self.ask("GET", "/signin/start", **how)
        self.assertEqual(code, 302)
        attempt = self.cookies(headers)["__Host-factory_signin"]
        return attempt.split(";")[0], sent_back(headers["Location"])[1], attempt, headers

    def test_the_page_is_told_there_is_one_click_and_given_nothing_else(self):
        code, raw, _ = self.ask("GET", "/api/v1/me")
        me = json.loads(raw)
        self.assertEqual((code, me["one_click"], me["signed_in"]), (200, True, False))
        self.assertEqual(sorted(me), ["factory_version", "let_in", "login", "may", "one_click", "read_only", "sign_in", "sign_in_lasts", "sign_in_survives_restart", "sign_ins_kept", "signed_in", "where"])

    def test_starting_sends_the_browser_to_github_with_a_cookie_that_ties_it_to_the_attempt(self):
        pair_, shown, attempt, headers = self.begin()
        self.assertTrue(headers["Location"].startswith("https://github.com/login/oauth/authorize?"))
        self.assertEqual(sorted(shown), ["client_id", "code_challenge", "code_challenge_method", "redirect_uri", "state"])
        self.assertEqual((shown["redirect_uri"], shown["client_id"]), (BACK, "Iv1.client"))
        self.assertTrue(attempt.startswith("__Host-factory_signin="))
        for part in ("Path=/", "HttpOnly", "Secure", "SameSite=Lax", f"Max-Age={app.ATTEMPT_SECONDS}"):      # Lax: it must be sent on the way back from github.com
            self.assertIn(part, attempt.split("; "))
        self.assertNotIn("Domain", attempt)
        held = pair_.split("=", 1)[1]
        self.assertNotIn(shown["state"], attempt)                               # the cookie names the attempt; it is not the state
        self.assertNotIn(self.signins.pending[held]["verifier"], headers["Location"])      # the verifier stays here
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(self.gh.asked, [])

    def test_coming_back_signs_the_person_in_with_a_strict_cookie_and_a_page_that_goes_to_the_floor(self):
        pair_, shown, _, _ = self.begin()
        self.gh.answers = [pair("A")]
        code, body, headers = self.ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": shown["state"]}), cookies=[pair_])
        # Not a redirect: this visit was begun by github.com, and a visit a redirect leads to still counts as theirs,
        # so a SameSite=Strict cookie would not be sent on it. The page goes to the floor itself.
        self.assertEqual((code, headers["Location"], headers["Content-Type"]), (200, None, "text/html; charset=utf-8"))
        self.assertIn('<main data-go="/">', body)                              # (0.139.0) its script, a file of the server's, goes there
        self.assertIn(f'<script src="{app.SAID_JS_AT}"></script>', body)
        self.assertIn('<meta http-equiv="refresh" content="0;url=/">', body)
        self.assertIn('href="/"', body)
        self.assertEqual(headers["Referrer-Policy"], "no-referrer")             # the address with the code in it is passed on to nobody
        set_ = self.cookies(headers)
        session = set_["__Host-factory_session"]
        for part in ("Path=/", "HttpOnly", "Secure", "SameSite=Strict"):
            self.assertIn(part, session.split("; "))
        self.assertIn(f"Max-Age={app.RENEWED_SECONDS}", session.split("; "))      # it lasts as long as the session may, and no longer
        self.assertIn("Max-Age=0", set_["__Host-factory_signin"])               # the attempt's cookie is taken away
        self.assertNotIn(pair_.split("=", 1)[1], session)                       # the session is not named as the attempt was
        mine = session.split(";")[0]
        code, raw, _ = self.ask("GET", "/api/v1/projects/example/shop/state", cookies=[mine])
        self.assertEqual((code, json.loads(raw)["read_as"]), (200, "A"))
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookies=[pair_])[0], 401)      # the attempt's cookie opens nothing
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookies=[pair_.replace("factory_signin", "factory_session")])[0], 401)
        code, raw, _ = self.ask("GET", "/api/v1/me", cookies=[mine])
        self.assertEqual((json.loads(raw)["signed_in"], json.loads(raw)["login"]), (True, "person-A"))

    def refusal(self, code, body, headers, status, words, kept=False):
        self.assertEqual(code, status, body)
        self.assertEqual(headers["Content-Type"], "text/html; charset=utf-8")
        self.assertIn(words, body)
        self.assertIn("Nothing was signed in", body)
        self.assertIn('<a class="go" href="/signin/start">Try again</a>', body)      # a way to try again
        self.assertNotIn("location.replace", body)                              # it goes nowhere by itself
        self.assertNotIn("__Host-factory_session=", str(headers.get_all("Set-Cookie")))      # and nobody is signed in
        if kept:                                                                # a wrong state: the browser keeps what ties it to its attempt
            self.assertIsNone(headers.get_all("Set-Cookie"))
        else:
            self.assertIn("Max-Age=0", self.cookies(headers)["__Host-factory_signin"])

    def test_every_refusal_is_said_in_words_on_a_page_with_a_way_to_try_again(self):
        back = lambda **sent: "/signin/callback?" + urllib.parse.urlencode(sent)      # noqa: E731
        # the state does not match
        pair_, shown, _, _ = self.begin()
        self.refusal(*self.ask("GET", back(code="the-code", state="not-the-state"), cookies=[pair_]), 400, "does not match the sign-in this browser began", kept=True)
        # ...and the right state, once it has been used, is too late
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[pair_]), 403, "used already or had run out")
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[pair_]), 400, "it was used already")
        # no cookie: this browser began nothing
        pair_, shown, _, _ = self.begin()
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"])), 400, "This browser did not begin it")
        # somebody else's cookie with this one's state
        other, theirs, _, _ = self.begin(forwarded="203.0.113.10")
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[other]), 400, "does not match", kept=True)
        # GitHub said no there
        pair_, shown, _, _ = self.begin(forwarded="203.0.113.11")
        self.refusal(*self.ask("GET", back(error="access_denied", error_description="The user has denied", state=shown["state"]), cookies=[pair_]), 403, "cancelled or refused on GitHub")
        # GitHub will not swap the code
        pair_, shown, _, _ = self.begin(forwarded="203.0.113.11")
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[pair_]), 403, "used already or had run out")
        # GitHub cannot be reached
        pair_, shown, _, _ = self.begin(forwarded="203.0.113.11")
        self.gh.answers = [urllib.error.URLError("down")]
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[pair_]), 503, "could not be reached")
        # the attempt ran out
        pair_, shown, _, _ = self.begin(forwarded="203.0.113.12")
        self.now[0] += app.ATTEMPT_SECONDS + 1
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[pair_]), 400, "took longer than ten minutes")
        # the person is not let in
        self.standings["R"] = "read"
        pair_, shown, _, _ = self.begin(forwarded="203.0.113.12")
        self.gh.answers = [pair("R")]
        self.refusal(*self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[pair_]), 403, "GitHub knows you as @person-R, but does not say you may work on this project")
        # GitHub would not say whether they are
        self.signins.standing = lambda mine: (_ for _ in ()).throw(OSError("no answer"))
        pair_, shown, _, _ = self.begin(forwarded="203.0.113.13")
        self.gh.answers = [pair("U")]
        code, body, headers = self.ask("GET", back(code="the-code", state=shown["state"]), cookies=[pair_])
        self.assertEqual((code, "would not say whether this factory is open to you, so nothing was signed in" in body), (503, True))
        # a state or a code given twice is not one
        pair_, shown, _, _ = self.begin(forwarded="203.0.113.13")
        self.refusal(*self.ask("GET", f"/signin/callback?code=a&state={shown['state']}&state={shown['state']}", cookies=[pair_]), 400, "does not match", kept=True)
        self.assertEqual(self.signins.signed, {})
        # (what is still held: the one that was only shown a wrong state, and has not yet run out)
        self.assertEqual([wait.get("wrong") for wait in self.signins.pending.values()], [1])

    def test_another_website_cannot_use_up_a_persons_sign_in_by_sending_their_browser_to_the_way_back(self):
        pair_, shown, _, _ = self.begin()
        for sent in ({}, {"code": "x"}, {"code": "x", "state": "a-guess"}, {"error": "access_denied"}):
            code, body, headers = self.ask("GET", "/signin/callback?" + urllib.parse.urlencode(sent), cookies=[pair_], more={"Sec-Fetch-Site": "cross-site"})
            self.assertEqual((code, headers.get_all("Set-Cookie")), (400, None), sent)                    # refused, and the attempt's cookie is left alone
            self.assertIn("does not match the sign-in this browser began", body)
        self.assertEqual(self.gh.asked, [])
        self.gh.answers = [pair("A")]
        code, body, headers = self.ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": shown["state"]}), cookies=[pair_])
        self.assertEqual(code, 200)                                             # the person comes back from GitHub and is signed in all the same
        self.assertIn("__Host-factory_session", self.cookies(headers))
        self.assertIn("Max-Age=0", self.cookies(headers)["__Host-factory_signin"])

    def test_a_server_with_the_secret_refuses_the_code_way_in_words_and_asks_github_nothing(self):
        pair_, shown, _, _ = self.begin()
        self.gh.answers = [pair("A")]
        _, _, headers = self.ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "c", "state": shown["state"]}), cookies=[pair_])
        mine = self.cookies(headers)["__Host-factory_session"].split(";")[0]
        asked = len(self.gh.asked)
        for path in ("/api/v1/sign-in", "/api/v1/sign-in/check", "/api/v1/sign-in/", "/api/v1/sign-in/check?x=1"):
            for cookies in (None, [mine], [pair_]):
                code, raw, headers = self.ask("POST", path, cookies=cookies)
                self.assertEqual((code, headers.get_all("Set-Cookie")), (403, None), path)                # no session is begun or named
                self.assertEqual(json.loads(raw), {"error": 'This server signs people in with one click, not with a code. Use the "Sign in with GitHub" button on its page.'})
        self.assertEqual((len(self.gh.asked), self.signins.pending), (asked, {}))                         # nothing was asked of GitHub, nothing is waiting
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookies=[mine])[0], 200)  # and whoever was signed in still is
        for n in range(8):                                                      # refusing costs the caller nothing of their allowance to begin
            self.ask("POST", "/api/v1/sign-in", forwarded="203.0.113.77")
        self.assertEqual(self.ask("GET", "/signin/start", forwarded="203.0.113.77")[0], 302)
        self.assertEqual(self.ask("POST", "/api/v1/sign-out", cookies=[mine])[0], 200)                    # signing out is as it was
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookies=[mine])[0], 401)

    def test_the_house_being_full_is_said_on_a_page(self):
        self.signins.signed = {f"session-{n}": {"projects": Person("x"), "until": 10.0 ** 9} for n in range(app.MAX_SESSIONS)}
        code, body, headers = self.ask("GET", "/signin/start")
        self.assertEqual((code, headers["Location"]), (503, None))
        self.assertIn("Too many people are signed in to this server at once.", body)
        self.assertIn('href="/"', body)

    def test_a_caller_may_begin_only_so_many_and_another_website_may_begin_none(self):
        for _ in range(4):
            self.assertEqual(self.ask("GET", "/signin/start")[0], 302)
        code, body, headers = self.ask("GET", "/signin/start")
        self.assertEqual((code, headers["Location"], headers.get_all("Set-Cookie")), (429, None, None))
        self.assertIn("Too many sign-ins were begun from where you are.", body)
        self.assertEqual(len(self.signins.pending), 4)
        self.assertEqual(self.ask("POST", "/api/v1/sign-in")[0], 403)           # (the code way is not open here at all)
        self.assertEqual(self.ask("GET", "/signin/start", forwarded="203.0.113.50")[0], 302)
        code, body, headers = self.ask("GET", "/signin/start", forwarded="203.0.113.51", more={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((code, headers["Location"]), (403, None))
        self.assertIn("not from another website", body)
        self.assertEqual(self.ask("GET", "/signin/start", forwarded="203.0.113.51", more={"Sec-Fetch-Site": "same-origin"})[0], 302)

    def test_beginning_again_lets_go_of_what_this_browser_held_before(self):
        first, shown, _, _ = self.begin()
        self.gh.answers = [pair("A")]
        _, _, headers = self.ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "c", "state": shown["state"]}), cookies=[first])
        mine = self.cookies(headers)["__Host-factory_session"].split(";")[0]
        again, _, _, headers = self.begin(cookies=[mine])                       # signed in, and beginning again from the same browser
        self.assertEqual(self.signins.signed, {})                               # the old session is let go, here and in the browser
        self.assertIn("Max-Age=0", self.cookies(headers)["__Host-factory_session"])
        self.begin(cookies=[again])                                             # and an attempt left unfinished gives way to the next
        self.assertEqual(len(self.signins.pending), 1)

    def test_a_visit_that_carries_no_session_takes_no_session_cookie_away(self):
        # A visit another website began carries no SameSite=Strict cookie. It must not be able to sign anybody out.
        code, _, headers = self.ask("GET", "/signin/start")
        self.assertEqual((code, sorted(self.cookies(headers))), (302, ["__Host-factory_signin"]))
        stranger = "__Host-factory_signin=" + "x" * 43
        first, shown, _, _ = self.begin(forwarded="203.0.113.20")
        self.gh.answers = [pair("A")]
        _, _, headers = self.ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "c", "state": shown["state"]}), cookies=[first])
        sid = self.cookies(headers)["__Host-factory_session"].split(";")[0].split("=", 1)[1]
        self.ask("GET", "/signin/start", cookies=["__Host-factory_signin=" + sid], forwarded="203.0.113.21")      # a session's name in the attempt's cookie lets nothing go
        self.ask("GET", "/signin/start", cookies=[stranger], forwarded="203.0.113.22")
        self.assertEqual(list(self.signins.signed), [sid])

    def test_nothing_the_address_carried_is_put_into_a_page_or_says_where_to_go(self):
        nasty = "<script>alert(1)</script>\"'><img src=x onerror=alert(1)>"
        pair_, shown, _, _ = self.begin()
        asks = [f"/signin/callback?{urllib.parse.urlencode(sent)}" for sent in (
            {"code": nasty, "state": nasty, "error": nasty, "error_description": nasty, "error_uri": "https://evil.example/" + nasty},
            {"code": "c", "state": shown["state"], "next": "https://evil.example/", "redirect_uri": "https://evil.example/", "return_to": "//evil.example"})]
        asks.append("/signin/start?" + urllib.parse.urlencode({"redirect_uri": "https://evil.example/", "state": "chosen-by-somebody-else", "client_id": "theirs", "next": nasty}))
        asks.append("/signin/callback?" + "&".join(f"x{n}=1" for n in range(200)))
        asks.append("/signin/callback?%zz=%00&state=%ff")
        self.gh.answers = [pair("A")]
        for path in asks:
            code, body, headers = self.ask("GET", path, cookies=[pair_], forwarded="203.0.113.77")
            for bad in ("<script>alert", "onerror", "evil.example", "<img", "chosen-by-somebody-else", "theirs"):
                self.assertNotIn(bad, body, path)
                self.assertNotIn(bad, str(headers), path)
            if code == 302:                                                     # /signin/start: off to GitHub, with what the server chose alone
                where, sent = sent_back(headers["Location"])
                self.assertEqual((where, sent["redirect_uri"], sent["client_id"]), (signin.AUTHORIZE, BACK, "Iv1.client"))
            else:
                self.assertIsNone(headers["Location"])
        # every page of the sign-in is told what it may load, and may not be shown inside another site's page
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertIn("form-action 'none'", headers["Content-Security-Policy"])

    def test_something_going_wrong_here_is_said_in_words_and_nothing_of_it_is_repeated(self):
        pair_, shown, _, _ = self.begin()
        with mock.patch.object(self.signins, "came_back", side_effect=RuntimeError(SECRET_MARK + " went wrong")):
            code, body, headers = self.ask("GET", "/signin/callback?code=c&state=" + shown["state"], cookies=[pair_])
        self.assertEqual(code, 503)
        self.assertIn("Something went wrong here, so nothing was signed in.", body)
        self.assertNotIn("RuntimeError", body)

    def test_the_secret_the_tokens_and_the_verifier_never_leave_the_server(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            self.ask("GET", "/api/v1/me")
            pair_, shown, _, _ = self.begin()
            held = pair_.split("=", 1)[1]
            verifier = self.signins.pending[held]["verifier"]
            self.gh.answers = [pair("A")]
            _, _, headers = self.ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": shown["state"]}), cookies=[pair_])
            mine = self.cookies(headers)["__Host-factory_session"].split(";")[0]
            for path in ("/api/v1/me", "/api/v1/projects", "/api/v1/projects/example/shop/state", "/signin/callback?code=x&state=y", "/"):
                self.ask("GET", path, cookies=[mine])
            self.now[0] += 28800                                                # a renewal, and then one that GitHub refuses
            self.gh.answers = [pair("B")]
            self.ask("GET", "/api/v1/me", cookies=[mine])
            self.now[0] += 28800
            self.gh.answers = [httperror.HTTPError("u", 500, SECRET_MARK, {}, io.BytesIO(SECRET_MARK.encode()))]
            self.ask("GET", "/api/v1/me", cookies=[mine])
            self.now[0] += app.RENEW_AGAIN + 1
            self.gh.answers = [{"error": "bad_refresh_token", "error_description": SECRET_MARK}]
            self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookies=[mine])[0], 401)      # told to sign in again
            for wrong in (urllib.error.URLError(SECRET_MARK), RuntimeError(SECRET_MARK), {"error": "incorrect_client_credentials", "error_description": SECRET_MARK}):
                pair_, shown, _, _ = self.begin(forwarded="203.0.113.60")
                self.gh.answers = [wrong]
                self.ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": shown["state"]}), cookies=[pair_])
        self.assertTrue(any(fields.get("client_secret") == SECRET_MARK for _, fields in self.gh.asked))      # it WAS used: to GitHub's token address,
        self.assertEqual({url for url, fields in self.gh.asked if "client_secret" in fields}, {signin.TOKEN})      # and to nowhere else
        everything = "\n".join(self.seen) + out.getvalue() + err.getvalue()
        for mark in (SECRET_MARK, TOKEN_MARK, REFRESH_MARK, verifier, "the-code"):
            self.assertNotIn(mark, everything)

    def test_without_the_secret_there_are_no_such_addresses_and_the_code_is_as_it_was(self):
        self.server.shutdown()
        plain = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=Person, let_in="write", standing=lambda mine: "write")
        self.serve(plain)
        self.assertFalse(json.loads(self.ask("GET", "/api/v1/me")[1])["one_click"])
        for path in ("/signin/start", "/signin/callback?code=c&state=s"):
            code, body, headers = self.ask("GET", path)
            self.assertEqual((code, headers["Location"], headers.get_all("Set-Cookie")), (401, None, None), path)
        code, raw, headers = self.ask("POST", "/api/v1/sign-in")
        self.assertEqual((code, json.loads(raw)["user_code"]), (200, "ABCD-1234"))
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])

    def test_on_your_own_machine_the_secret_makes_no_one_click(self):
        self.server.shutdown()
        local = app.SignIns("Iv1.client", "example/shop", opener=self.gh, make=Person, secret=SECRET_MARK, address="https://" + NAME)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", local))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        conn.request("GET", "/signin/start")
        resp = conn.getresponse()
        self.assertEqual((resp.status, resp.getheader("Location")), (401, None))
        resp.read()
        conn.request("GET", "/api/v1/me")
        self.assertFalse(json.loads(conn.getresponse().read())["one_click"])
        conn.close()

    def test_healthz_still_says_ok_and_nothing_else(self):
        code, body, headers = self.ask("GET", "/healthz")
        self.assertEqual((code, body, headers.get_all("Set-Cookie")), (200, "ok\n", None))


class Starting(unittest.TestCase):
    """How the server is started: the secret comes from the environment alone."""

    def run_main(self, *argv, env=None):
        out, err, made = io.StringIO(), io.StringIO(), []

        def signins(*a, **how):
            made.append(how)
            raise OSError("stop here: nothing is listened on in a test")
        with mock.patch.dict(os.environ, env or {}, clear=True), contextlib.redirect_stderr(err), contextlib.redirect_stdout(out), mock.patch.object(app, "SignIns", signins):
            try:
                code = app.main(list(argv))
            except SystemExit as e:
                code = e.code
            left = os.environ.get("FACTORY_SIGN_IN_SECRET")
        return code, out.getvalue() + err.getvalue(), made, left

    HOSTED = ("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--hosted", "https://" + NAME, "--no-open")

    def test_the_secret_is_read_from_the_environment_taken_out_of_it_and_never_printed(self):
        code, said, made, left = self.run_main(*self.HOSTED, env={"FACTORY_SIGN_IN_SECRET": SECRET_MARK})
        self.assertEqual((made[0]["secret"], made[0]["address"], left), (SECRET_MARK, "https://" + NAME, None))
        self.assertNotIn(SECRET_MARK, said)
        code, said, made, _ = self.run_main(*self.HOSTED)
        self.assertEqual(made[0]["secret"], "")                                 # without it: the code, as before

    def test_there_is_no_flag_to_give_the_secret_by(self):
        for flag in ("--sign-in-secret", "--secret", "--client-secret"):
            code, said, made, _ = self.run_main(*self.HOSTED, flag, SECRET_MARK)
            self.assertEqual((code, made), (2, []), flag)
        self.assertNotIn("secret", " ".join(option for action in self.parser_actions() for option in action).replace("FACTORY_SIGN_IN_SECRET", "").replace("No secret is needed", "").replace("client secret", "").lower())

    def parser_actions(self):
        seen = []
        real = app.argparse.ArgumentParser.add_argument

        def add(parser, *names, **how):
            seen.append(names)
            return real(parser, *names, **how)
        with mock.patch.object(app.argparse.ArgumentParser, "add_argument", add):
            self.run_main(*self.HOSTED)
        return seen

    def test_a_secret_of_the_wrong_shape_is_refused_without_being_repeated(self):
        for bad in ("short", "has a space in it, so it is not one", "x" * 300, "line\nbreak-0123456789abcdef"):
            code, said, made, left = self.run_main(*self.HOSTED, env={"FACTORY_SIGN_IN_SECRET": bad})
            self.assertEqual((code, made, left), (2, [], None), bad)
            self.assertIn("FACTORY_SIGN_IN_SECRET does not look like", said)
            self.assertNotIn(bad, said)

    def test_on_your_own_machine_the_secret_is_said_to_be_unused_and_is_not_passed_on(self):
        code, said, made, left = self.run_main("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--no-open", env={"FACTORY_SIGN_IN_SECRET": SECRET_MARK})
        self.assertIn("FACTORY_SIGN_IN_SECRET is for --hosted only", said)
        self.assertEqual((made[0]["secret"], left), ("", None))
        self.assertNotIn(SECRET_MARK, said)


if __name__ == "__main__":
    unittest.main()
