"""Signing in with GitHub's device flow: no secret, each person their own access, nothing of theirs to anyone else."""
import http.client
import http.server
import io
import json
import threading
import unittest
import urllib.error
import urllib.parse

from factory import app, signin
import made_up_http as httperror

TOKEN_MARK = "ghu_SECRETMARK"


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
    """GitHub's two sign-in addresses. `approve` makes the next asks of the token address answer with a token."""

    def __init__(self, begin=None):
        self.asked, self.answers, self.begin = [], [], begin if begin is not None else {"device_code": "dev-1", "user_code": "ABCD-1234", "verification_uri": "https://github.com/login/device", "interval": 5, "expires_in": 900}

    def __call__(self, req, timeout):
        fields = dict(urllib.parse.parse_qsl(req.data.decode()))
        self.asked.append((req.full_url, fields))
        if req.full_url == signin.DEVICE:
            return Resp(self.begin)
        return Resp(self.answers.pop(0) if self.answers else {"error": "authorization_pending"})


class DeviceFlow(unittest.TestCase):
    def test_begin_asks_with_the_client_id_alone_and_gives_what_to_show(self):
        gh = GitHub()
        got = signin.begin("Iv1.client", gh)
        self.assertEqual(gh.asked, [(signin.DEVICE, {"client_id": "Iv1.client"})])                # no secret is sent, because there is none
        self.assertEqual((got["user_code"], got["verification_uri"], got["interval"], got["expires_in"]), ("ABCD-1234", "https://github.com/login/device", 5, 900))

    def test_an_answer_that_is_not_githubs_is_refused(self):
        for bad in ({"error": "device_flow_disabled"}, {"device_code": "d", "user_code": "U", "verification_uri": "https://evil.example/x"}, [], {"device_code": "", "user_code": "U", "verification_uri": "https://github.com/login/device"}):
            with self.assertRaises(signin.SignInError):
                signin.begin("Iv1.client", GitHub(begin=bad))
        odd = signin.begin("Iv1.client", GitHub(begin={"device_code": "d", "user_code": "U", "verification_uri": "https://github.com/login/device", "interval": 0, "expires_in": "soon"}))
        self.assertEqual((odd["interval"], odd["expires_in"]), (5, 900))

    def test_finish_says_how_it_stands(self):
        gh = GitHub()
        gh.answers = [{"error": "authorization_pending"}, {"error": "slow_down"}, {"error": "expired_token"}, {"error": "access_denied"}, {"error": "something_new"},
                      {"access_token": TOKEN_MARK, "expires_in": 28800, "refresh_token": "ghr_x"}, {"access_token": TOKEN_MARK}]
        got = [signin.finish("Iv1.client", "dev-1", gh) for _ in range(7)]
        self.assertEqual([g[0] for g in got], ["waiting", "slow", "expired", "refused", "expired", "ok", "ok"])
        self.assertEqual((got[5][1], got[5][2], got[6][2]), (TOKEN_MARK, 28800, None))
        self.assertEqual(gh.asked[0], (signin.TOKEN, {"client_id": "Iv1.client", "device_code": "dev-1", "grant_type": signin.GRANT}))

    def test_what_goes_wrong_is_said_without_the_answer_in_it(self):
        def refused(req, timeout):
            raise httperror.HTTPError(req.full_url, 404, "x", {}, io.BytesIO(TOKEN_MARK.encode()))

        def down(req, timeout):
            raise urllib.error.URLError("down")
        for opener in (refused, down, lambda req, timeout: Resp(b"not json")):
            with self.assertRaises(signin.SignInError) as said:
                signin.begin("Iv1.client", opener)
            self.assertNotIn(TOKEN_MARK, str(said.exception))


class People:
    """What a signed-in person's `Projects` is made of, in place of the real thing: it remembers whose token made it."""

    def __init__(self, token):
        self.token, self.deciding = token, False

    def names(self):
        return ["example/shop"]

    def login(self):
        return {"login": "person-of-" + self.token[-1], "name": None}

    def state(self, project):
        return {"as_of": "now", "read_as": self.token[-1]}

    def act(self, project, what, asked):
        return {"did": what, "as": self.token[-1]}


class Sessions(unittest.TestCase):
    def setUp(self):
        self.now, self.gh = [0.0], GitHub()
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=People)

    def test_a_person_signs_in_and_github_is_asked_no_more_often_than_it_said(self):
        sid, show = self.signins.begin()
        self.assertEqual(sorted(show), ["expires_in", "interval", "user_code", "verification_uri"])      # never the device code
        self.assertEqual(self.signins.check(sid), "waiting")
        self.assertEqual(len(self.gh.asked), 1)                               # within the interval: GitHub not asked
        self.now[0] = 6
        self.assertEqual(self.signins.check(sid), "waiting")
        self.gh.answers = [{"access_token": TOKEN_MARK + "A", "expires_in": 28800}]
        self.now[0] = 12
        self.assertEqual(self.signins.check(sid), "signed_in")
        self.assertEqual(self.signins.projects_for(sid).token, TOKEN_MARK + "A")
        self.assertEqual(self.signins.check(sid), "signed_in")
        self.assertEqual(len(self.gh.asked), 3)

    def test_each_person_has_their_own_and_a_stranger_has_none(self):
        a, _ = self.signins.begin()
        b, _ = self.signins.begin()
        self.gh.answers = [{"access_token": TOKEN_MARK + "A"}, {"access_token": TOKEN_MARK + "B"}]
        self.now[0] = 6
        self.signins.check(a), self.signins.check(b)
        self.assertEqual((self.signins.projects_for(a).token[-1], self.signins.projects_for(b).token[-1]), ("A", "B"))
        self.assertNotEqual(a, b)
        self.assertGreaterEqual(len(a), 40)
        for nobody in (None, "", "guess", a[:-1]):
            self.assertIsNone(self.signins.projects_for(nobody))
            self.assertEqual(self.signins.check(nobody), "expired")

    def test_a_sign_in_ends_when_the_token_does_when_refused_and_when_signed_out(self):
        sid, _ = self.signins.begin()
        self.gh.answers = [{"access_token": TOKEN_MARK + "A", "expires_in": 100}]
        self.now[0] = 6
        self.signins.check(sid)
        self.now[0] = 105
        self.assertIsNotNone(self.signins.projects_for(sid))
        self.now[0] = 107
        self.assertIsNone(self.signins.projects_for(sid))                      # the token's life ended it
        for answer, said in (({"error": "access_denied"}, "refused"), ({"error": "expired_token"}, "expired")):
            sid, _ = self.signins.begin()
            self.gh.answers = [answer]
            self.now[0] += 6
            self.assertEqual(self.signins.check(sid), said)
            self.assertEqual(self.signins.check(sid), "expired")
        sid, _ = self.signins.begin()
        self.now[0] += 1000                                                    # the code ran out before it was approved
        self.assertEqual(self.signins.check(sid), "expired")
        sid, _ = self.signins.begin()
        self.gh.answers = [{"access_token": TOKEN_MARK + "A"}]
        self.now[0] += 6
        self.signins.check(sid)
        self.signins.out(sid)
        self.assertIsNone(self.signins.projects_for(sid))


class LetGo(unittest.TestCase):
    def test_a_sign_out_while_github_is_being_asked_is_not_undone(self):
        now, made = [0.0], []
        gh = GitHub()
        signins = None

        def opener(req, timeout):
            if req.full_url == signin.TOKEN:
                signins.out(sid)                                           # the person signs out while the check is in flight
                return Resp({"access_token": TOKEN_MARK + "A"})
            return gh(req, timeout)
        signins = app.SignIns("Iv1.client", "example/shop", opener=opener, clock=lambda: now[0], make=lambda token: made.append(token) or People(token))
        sid, _ = signins.begin()
        now[0] = 6
        self.assertEqual(signins.check(sid), "expired")
        self.assertEqual((made, signins.projects_for(sid), signins.signed), ([], None, {}))

    def test_a_house_full_of_signed_in_people_is_not_asked_of_github(self):
        gh = GitHub()
        signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=lambda: 0.0, make=People)
        signins.signed = {f"session-{n}": {"projects": People("x"), "until": 10.0} for n in range(app.MAX_SESSIONS)}
        with self.assertRaises(signin.SignInError) as said:
            signins.begin()
        self.assertIn("signed in", str(said.exception))
        self.assertEqual((gh.asked, signins.pending, len(signins.signed)), ([], {}, app.MAX_SESSIONS))      # nobody signed in is put out for a newcomer

    def test_codes_nobody_typed_in_cannot_keep_people_out(self):
        now, gh = [0.0], GitHub()
        signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=lambda: now[0], make=People)
        here, _ = signins.begin()                                          # somebody signs in, and stays
        gh.answers = [{"access_token": TOKEN_MARK + "A"}]
        now[0] = 6
        self.assertEqual(signins.check(here), "signed_in")
        begun = []
        for _ in range(app.MAX_SESSIONS - 1):                              # then sign-ins are begun and left, until the house is full
            now[0] += 0.5
            begun.append(signins.begin()[0])
        self.assertEqual(len(signins.pending) + len(signins.signed), app.MAX_SESSIONS)
        now[0] = 6.5 + app.SAFE_SECONDS                                    # the first of them has had its two minutes
        new, _ = signins.begin()                                           # a newcomer is not turned away:
        self.assertEqual(signins.check(begun[0]), "expired")               # the oldest one left unfinished gave up its place,
        self.assertEqual(signins.check(begun[1]), "waiting")               # and only that one;
        self.assertIsNotNone(signins.projects_for(here))                   # whoever is signed in is not touched
        self.assertEqual(len(signins.pending) + len(signins.signed), app.MAX_SESSIONS)
        gh.answers = [{"access_token": TOKEN_MARK + "B"}]
        now[0] += 6
        self.assertEqual((signins.check(new), signins.projects_for(new).token[-1]), ("signed_in", "B"))

    def test_a_sign_in_is_safe_from_being_put_out_for_its_first_two_minutes(self):
        now, gh = [0.0], GitHub()
        signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=lambda: now[0], make=People)
        honest, _ = signins.begin()                                        # an honest newcomer begins, and goes to type the code
        for _ in range(app.MAX_SESSIONS - 1):                              # a crowd fills every other place at once
            now[0] += 0.01
            signins.begin()
        asked = len(gh.asked)
        for later in (10, 60, app.SAFE_SECONDS - 0.01):                    # and keeps beginning more: none of them gets a place,
            now[0] = later
            with self.assertRaises(signin.SignInError) as said:
                signins.begin()
            self.assertIn("signing in", str(said.exception))
        self.assertEqual((len(gh.asked), len(signins.pending)), (asked, app.MAX_SESSIONS))      # GitHub is not asked for them,
        gh.answers = [{"access_token": TOKEN_MARK + "H"}]
        self.assertEqual((signins.check(honest), signins.projects_for(honest).token[-1]), ("signed_in", "H"))      # and the newcomer finishes
        # Once the crowd's own are stale they are reclaimed, the oldest first, one for each newcomer; a young one never is.
        now[0] = app.SAFE_SECONDS + 0.015                                  # the crowd's first is stale, its second is not yet
        late, _ = signins.begin()
        self.assertEqual(len(signins.pending) + len(signins.signed), app.MAX_SESSIONS)
        with self.assertRaises(signin.SignInError):
            signins.begin()
        self.assertEqual(signins.check(late), "waiting")

    def test_a_house_that_filled_while_github_was_being_asked_turns_the_newcomer_away(self):
        now, gh, signins = [0.0], GitHub(), None

        def opener(req, timeout):
            if req.full_url == signin.DEVICE and not filling:              # while GitHub is asked for this one's code, the last place goes
                filling.append(1)
                signins.begin()
            return gh(req, timeout)
        filling = [1]
        signins = app.SignIns("Iv1.client", "example/shop", opener=opener, clock=lambda: now[0], make=People)
        for _ in range(app.MAX_SESSIONS - 1):
            signins.begin()
        filling.clear()                                                    # one place is left when this one begins
        asked = len(gh.asked)
        with self.assertRaises(signin.SignInError):
            signins.begin()
        self.assertEqual((len(signins.pending), len(gh.asked)), (app.MAX_SESSIONS, asked + 2))      # nobody young was put out for it, and it holds no place

    def test_a_sign_in_that_lost_its_place_while_github_was_being_asked_lets_the_token_go(self):
        now, made, gh = [0.0], [], GitHub()
        signins = None

        def opener(req, timeout):
            if req.full_url == signin.TOKEN:                               # while this one's check is in flight, the house fills
                for _ in range(app.MAX_SESSIONS):
                    now[0] += 0.01
                    signins.begin()
                return Resp({"access_token": TOKEN_MARK + "A"})
            return gh(req, timeout)
        signins = app.SignIns("Iv1.client", "example/shop", opener=opener, clock=lambda: now[0], make=lambda token: made.append(token) or People(token))
        sid, _ = signins.begin()
        now[0] = app.SAFE_SECONDS + 6                                      # left long enough to be reclaimed
        self.assertEqual(signins.check(sid), "expired")
        self.assertEqual((made, signins.projects_for(sid), signins.signed), ([], None, {}))


class OverTheWire(unittest.TestCase):
    """The real handler on a port of its own, with made-up GitHub and made-up people."""

    def setUp(self):
        self.gh, self.tick = GitHub(), [0.0]

        def clock():                                     # every look at the clock is a minute later
            self.tick[0] += 60
            return self.tick[0]
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=clock, make=People)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", self.signins))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.host = f"127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def ask(self, method, path, cookie=None, body=None, origin=True):
        conn = http.client.HTTPConnection(self.host, timeout=5)
        headers = {"Cookie": f"{app.COOKIE}={cookie}"} if cookie else {}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-Factory": "decide", **({"Origin": "http://" + self.host} if origin else {})})
        conn.request(method, path, body=json.dumps(body if body is not None else {}) if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw, set_cookie = resp.read(), resp.getheader("Set-Cookie")
        conn.close()
        return resp.status, (json.loads(raw) if raw.startswith(b"{") else raw), set_cookie

    def test_nothing_is_shown_until_a_person_has_signed_in_and_then_only_theirs(self):
        self.assertEqual(self.ask("GET", "/")[0], 200)                         # the page itself is not a secret
        code, me, _ = self.ask("GET", "/api/v1/me")
        self.assertEqual((code, me["sign_in"], me["signed_in"], me["may"]), (200, True, False, []))
        for path in ("/api/v1/projects", "/api/v1/projects/example/shop/state", "/api/v1/projects/example/shop/history"):
            self.assertEqual(self.ask("GET", path)[0], 401, path)
        self.assertEqual(self.ask("POST", "/api/v1/projects/example/shop/release", body={"line": "api"})[0], 401)
        self.assertEqual(self.ask("POST", "/api/v1/sign-in", origin=False)[0], 403)      # not from this server's own page

        code, show, cookie = self.ask("POST", "/api/v1/sign-in")
        self.assertEqual((code, show["user_code"]), (200, "ABCD-1234"))
        self.assertNotIn("device_code", show)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        sid = cookie.split(";")[0].split("=", 1)[1]
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookie=sid)[0], 401)      # begun is not signed in
        self.gh.answers = [{"access_token": TOKEN_MARK + "A"}]
        self.assertEqual(self.ask("POST", "/api/v1/sign-in/check", cookie=sid)[1], {"state": "signed_in"})
        code, state, _ = self.ask("GET", "/api/v1/projects/example/shop/state", cookie=sid)
        self.assertEqual((code, state["read_as"]), (200, "A"))
        self.assertEqual(self.ask("POST", "/api/v1/projects/example/shop/release", cookie=sid, body={"line": "api"})[1]["as"], "A")
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookie="someone-else")[0], 401)

        code, said, cookie = self.ask("POST", "/api/v1/sign-out", cookie=sid)
        self.assertEqual((code, said), (200, {"signed_in": False}))
        self.assertIn("Max-Age=0", cookie)
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookie=sid)[0], 401)

    def test_no_token_or_device_code_ever_leaves_the_server(self):
        _, show, cookie = self.ask("POST", "/api/v1/sign-in")
        sid = cookie.split(";")[0].split("=", 1)[1]
        self.gh.answers = [{"access_token": TOKEN_MARK + "A"}]
        seen = [json.dumps(show), cookie, json.dumps(self.ask("POST", "/api/v1/sign-in/check", cookie=sid)[1]), json.dumps(self.ask("GET", "/api/v1/me", cookie=sid)[1]),
                json.dumps(self.ask("GET", "/api/v1/projects/example/shop/state", cookie=sid)[1])]
        for text in seen:
            self.assertNotIn(TOKEN_MARK, text)
            self.assertNotIn("dev-1", text)


class Starting(unittest.TestCase):
    def test_sign_in_takes_a_client_id_and_nothing_that_looks_like_a_secret_is_needed(self):
        self.assertTrue(signin.CLIENT_ID.fullmatch("Iv23liWDIFAb2D5pfOsE"))
        for bad in ("", "short", "has space in it", "x" * 81, "a/b/c/d/e/f"):
            self.assertFalse(signin.CLIENT_ID.fullmatch(bad), bad)


if __name__ == "__main__":
    unittest.main()


class Hosted(unittest.TestCase):
    """The same handler told it is hosted at an https address, behind a proxy."""

    NAME = "floor.example.com"

    def setUp(self):
        self.gh, self.standings = GitHub(), {}
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=iter(range(0, 10**6, 60)).__next__, make=People, let_in="write",
                                   standing=lambda mine: self.standings[mine.token[-1]])
        self.callers = app.Callers(most=3, seconds=600, clock=lambda: 0.0)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", self.signins, app.Site("https://" + self.NAME), self.callers))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def ask(self, method, path, cookie=None, host=NAME, origin="https://" + NAME, forwarded="203.0.113.9"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host, **({"Cookie": cookie} if cookie else {}), **({"X-Forwarded-For": forwarded} if forwarded else {})}
        if method == "POST":
            headers.update({"Content-Type": "application/json", "X-Factory": "decide", **({"Origin": origin} if origin else {})})
        conn.request(method, path, body="{}" if method == "POST" else None, headers=headers)
        resp = conn.getresponse()
        raw, set_cookie, hsts = resp.read(), resp.getheader("Set-Cookie"), resp.getheader("Strict-Transport-Security")
        conn.close()
        return resp.status, (json.loads(raw) if raw.startswith(b"{") else raw), set_cookie, hsts

    def sign_in(self, who, **how):
        code, _, cookie, _ = self.ask("POST", "/api/v1/sign-in", **how)
        self.assertEqual(code, 200)
        pair = cookie.split(";")[0]
        self.gh.answers = [{"access_token": TOKEN_MARK + who}]
        return pair, self.ask("POST", "/api/v1/sign-in/check", cookie=pair)[1]["state"]

    def test_it_answers_at_its_own_address_only_and_its_page_is_the_https_one(self):
        code, _, _, hsts = self.ask("GET", "/")
        self.assertEqual((code, hsts), (200, "max-age=31536000"))
        for other in (f"127.0.0.1:{self.port}", "localhost", "evil.example.com", self.NAME + ".evil.example.com", self.NAME + ":8443"):
            self.assertEqual(self.ask("GET", "/", host=other)[0], 403, other)
            self.assertEqual(self.ask("GET", "/api/v1/me", host=other)[0], 403, other)
        self.assertEqual(self.ask("GET", "/healthz", host="10.0.0.7")[:2], (200, b"ok\n"))       # the proxy asks by number: told it is up, nothing more
        self.assertEqual(self.ask("GET", "/healthz?x", host="10.0.0.7")[0], 403)
        self.assertEqual(self.ask("GET", "/api/v1/me")[1]["let_in"], "write")
        for origin in ("http://" + self.NAME, "https://evil.example.com", f"http://127.0.0.1:{self.port}", "null", ""):
            self.assertEqual(self.ask("POST", "/api/v1/sign-in", origin=origin)[0], 403, origin)
        self.assertEqual(self.ask("POST", "/api/v1/sign-in", host="evil.example.com", origin="https://evil.example.com")[0], 403)

    def test_the_session_cookie_is_for_https_and_this_name_only(self):
        self.standings["A"] = "write"
        pair, state = self.sign_in("A")
        self.assertEqual(state, "signed_in")
        cookie = self.ask("POST", "/api/v1/sign-in", forwarded="203.0.113.10")[2]
        self.assertTrue(cookie.startswith("__Host-factory_session="), cookie)
        for part in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(part, cookie.split("; "))
        self.assertNotIn("Domain", cookie)
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookie=pair)[0], 200)
        # the name a local copy uses is not this server's: a cookie under it opens nothing
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookie=pair.replace("__Host-", ""))[0], 401)

    def test_only_those_github_lets_write_come_in(self):
        self.standings.update({"A": "admin", "B": "write", "C": "read", "D": "none"})
        for n, (who, state) in enumerate((("A", "signed_in"), ("B", "signed_in"), ("C", "not_allowed"), ("D", "not_allowed"), ("E", "unchecked"))):     # nobody knows E's standing
            pair, said = self.sign_in(who, forwarded=f"203.0.113.{n}")
            self.assertEqual(said, state, who)
            self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", cookie=pair)[0], 200 if state == "signed_in" else 401, who)
        self.assertEqual(len(self.signins.signed), 2)
        self.assertEqual(self.signins.pending, {})                             # nothing of the three turned away is kept

    def test_a_caller_may_begin_only_so_many_sign_ins(self):
        for _ in range(3):
            self.assertEqual(self.ask("POST", "/api/v1/sign-in")[0], 200)
        asked = len(self.gh.asked) if hasattr(self.gh, "asked") else None
        code, said, cookie, _ = self.ask("POST", "/api/v1/sign-in")
        self.assertEqual((code, cookie), (429, None))
        self.assertIn("Too many", said["error"])
        if asked is not None:
            self.assertEqual(len(self.gh.asked), asked)                        # GitHub is not asked for a caller over the limit
        # a made-up address in front of the proxy's own does not make a new caller; another real caller is not held up
        self.assertEqual(self.ask("POST", "/api/v1/sign-in", forwarded="198.51.100.77, 203.0.113.9")[0], 429)
        self.assertEqual(self.ask("POST", "/api/v1/sign-in", forwarded="203.0.113.50")[0], 200)


class WhoIsCalling(unittest.TestCase):
    def test_the_proxys_word_is_taken_and_a_network_is_one_caller(self):
        self.assertEqual(app.caller("198.51.100.1, 203.0.113.9", "10.0.0.1"), "203.0.113.9")
        self.assertEqual(app.caller(None, "10.0.0.1"), "10.0.0.1")
        self.assertEqual(app.caller("", "::ffff:192.0.2.4"), "192.0.2.4")
        self.assertEqual(app.caller("2001:db8:1:2:aaaa::1", "x"), app.caller("2001:db8:1:2:bbbb::2", "x"))
        self.assertNotEqual(app.caller("2001:db8:1:2::1", "x"), app.caller("2001:db8:1:3::1", "x"))
        self.assertEqual(app.caller("not an address", "10.0.0.1"), "10.0.0.1")
        self.assertEqual(app.caller("not an address", "nor this"), "unknown")
        self.assertEqual(app.caller("203.0.113.9:5678", "10.0.0.1"), "203.0.113.9")           # a proxy that writes the port too
        self.assertEqual(app.caller("[2001:db8:1:2::1]:443", "10.0.0.1"), "2001:db8:1:2::/64")
        # reached straight from the internet, a caller is counted by their own address, whatever they wrote
        self.assertEqual(app.caller("203.0.113.9", "93.184.216.34"), "93.184.216.34")
        self.assertEqual(app.caller("203.0.113.9", "::ffff:93.184.216.34"), "93.184.216.34")
        self.assertEqual(app.caller("203.0.113.9", "127.0.0.1"), "203.0.113.9")
        self.assertEqual(app.caller("203.0.113.9", "100.64.0.9"), "203.0.113.9")             # a platform's own load balancer
        self.assertEqual(app.caller("203.0.113.9", "100.128.0.9"), "100.128.0.9")

    def test_the_count_lapses_and_the_list_of_callers_cannot_grow_without_end(self):
        now = [0.0]
        few = app.Callers(most=2, seconds=600, clock=lambda: now[0], room=3)
        self.assertEqual([few.allow("a"), few.allow("a"), few.allow("a")], [True, True, False])
        now[0] = 601
        self.assertTrue(few.allow("a"))
        self.assertEqual([few.allow("b"), few.allow("c"), few.allow("d")], [True, True, False])      # full: nobody new until some have aged out
        now[0] = 1300
        self.assertTrue(few.allow("d"))
        self.assertLessEqual(len(few.seen), 3)


class HostedStarting(unittest.TestCase):
    def run_main(self, *argv, env=None):
        import contextlib, io, os
        from unittest import mock
        err = io.StringIO()
        with mock.patch.dict(os.environ, env or {}, clear=True), contextlib.redirect_stderr(err):
            return app.main(list(argv)), err.getvalue()

    def test_hosted_takes_an_https_name_and_needs_sign_in(self):
        for bad in ("http://floor.example.com", "https://floor.example.com/path", "https://10.0.0.1", "https://localhost", "floor.example.com", "https://a.example.com@evil.example.com"):
            code, said = self.run_main("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--hosted", bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("https address", said)
        code, said = self.run_main("--repo", "example/shop", "--hosted", "https://floor.example.com", env={"GITHUB_TOKEN": "x" * 20})
        self.assertEqual(code, 2)
        self.assertIn("needs --sign-in", said)

    def test_bind_goes_only_with_hosted(self):
        for more in ((), ("--decide",), ("--sign-in", "Iv1.abcdef0123456789")):
            code, said = self.run_main("--repo", "example/shop", "--bind", "0.0.0.0", "--no-open", *more, env={"GITHUB_TOKEN": "x" * 20})
            self.assertEqual(code, 2, more)
            self.assertIn("--bind goes with --hosted", said)

    def test_a_project_github_says_is_not_there_for_them_is_not_open_to_them(self):
        import urllib.error

        class Hidden(People):
            def access(self, project):
                try:
                    raise httperror.HTTPError("u", self.code, "no", {}, None)
                except urllib.error.HTTPError as e:
                    raise app.CannotAnswer("cannot be read") from e
        for code, state in ((404, "not_allowed"), (502, "unchecked")):
            gh = GitHub()
            Hidden.code = code
            signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=iter(range(0, 10**6, 60)).__next__, make=Hidden, let_in="write")
            sid, _ = signins.begin()
            gh.answers = [{"access_token": TOKEN_MARK + "A"}]
            self.assertEqual(signins.check(sid), state, code)
            self.assertEqual((signins.signed, signins.pending), ({}, {}))

    def test_a_site_knows_its_own_page(self):
        here, there = app.Site(), app.Site("https://Floor.Example.com/".lower())
        self.assertTrue(here.own_page("127.0.0.1:8787", "http://127.0.0.1:8787"))
        self.assertFalse(here.own_page("127.0.0.1:8787", "https://127.0.0.1:8787"))
        self.assertFalse(here.own_page("floor.example.com", "http://floor.example.com"))
        self.assertTrue(there.own_page("floor.example.com", "https://floor.example.com"))
        self.assertFalse(there.own_page("floor.example.com", "http://floor.example.com"))
        self.assertFalse(there.own_page("127.0.0.1:8787", "http://127.0.0.1:8787"))


class SharedReading(unittest.TestCase):
    """Behind a door, the people let in share one history and the newest reading: only one of them asks GitHub."""

    REPORT = {"repository": "example/shop", "days": 7, "rules": "r", "open": [], "accepted": [], "closed": [], "lines": None}

    def people(self, room, now, read):
        from unittest import mock

        class Quiet:
            def __init__(self, repo, token):
                self.repo, self.token = repo, token

            def _request(self, method, path, body=None, accept=None):
                return b"version: 1\n"

            def get(self, path):                         # the repository itself: what this person may do there
                if rights.get(self.token) == "down":
                    raise OSError("unreachable")
                if rights.get(self.token) == "gone":
                    raise httperror.HTTPError("u", 404, "gone", {}, None)
                return {"permissions": rights.get(self.token, {"push": True, "pull": True})}

        rights = self.rights = {}

        def gather(gh, cfg, days, keep_events=True, remembered=None):
            read.append((gh.token, sorted(k for k in (remembered or {}) if isinstance(k, int))))
            short = {"hoppers": None} if rights.get(gh.token) == {"pull": True} and getattr(self, "short", False) else {}      # GitHub tells a reader nothing of other people's standing
            return {**self.REPORT, **getattr(self, "more", {}), **short, "as_of": f"2026-01-16T12:{len(read):02d}:00Z",
                    "accepted": [{"number": 9, "title": "Done", "url": "u", "item": None, "updated": "2026-01-16T10:30:00Z", "ended": "2026-01-16T10:30:00Z", "events": []}]}      # (ended a while ago: a reading is kept the five minutes these were written for, app.kept_for)
        self.patches = [mock.patch.object(app.status, "gather", gather), mock.patch.object(app.config, "parse", lambda text: {})]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        return [app.Projects({"example/shop": t}, clock=lambda: now[0], hub=Quiet, start=lambda work: work(), room=room) for t in ("A", "B")]

    def test_the_second_person_is_given_the_first_ones_reading_and_github_is_not_asked(self):
        now, read = [0.0], []
        a, b = self.people(app.Room(), now, read)
        first = a.state("example/shop")
        now[0] = 60
        second = b.state("example/shop")
        self.assertEqual([who for who, _ in read], ["A"])
        self.assertEqual(second["as_of"], first["as_of"])
        self.assertNotIn("github", second)                                   # what it cost the reader is the reader's own
        self.assertEqual(len(b.history("example/shop")["steps"]), len(a.history("example/shop")["steps"]))

    def test_when_it_has_aged_whoever_asks_reads_and_is_not_asked_about_what_has_ended(self):
        now, read = [0.0], []
        a, b = self.people(app.Room(), now, read)
        a.state("example/shop")
        now[0] = app.KEPT_SECONDS + 1
        b.state("example/shop")
        self.assertEqual(read, [("A", []), ("B", [9])])                      # B's first reading already knows #9 has ended
        now[0] += 30
        a.state("example/shop")                                              # and now A is given B's
        self.assertEqual(len(read), 2)

    def test_read_again_and_a_decision_are_not_answered_from_what_is_shared(self):
        now, read = [0.0], []
        a, b = self.people(app.Room(), now, read)
        a.state("example/shop")
        now[0] = 10
        b.forget("example/shop")                                             # "Read again": the person asked
        b.state("example/shop")
        self.assertEqual([who for who, _ in read], ["A", "B"])
        now[0] = 20
        a.state("example/shop")
        a.watch("example/shop")                                              # A has just decided something
        a.state("example/shop")
        self.assertEqual([who for who, _ in read], ["A", "B", "A"])

    def test_a_decision_by_someone_who_never_read_for_themselves_brings_a_new_reading(self):
        now, read = [0.0], []
        a, b = self.people(app.Room(), now, read)
        a.state("example/shop")
        now[0] = 10
        first = b.state("example/shop")                                      # B is given A's
        b.watch("example/shop")                                              # B has just decided something
        now[0] = 30
        after = b.state("example/shop")
        self.assertEqual([who for who, _ in read], ["A", "B"])
        self.assertNotEqual(after["as_of"], first["as_of"])
        now[0] = 40
        self.assertEqual(a.state("example/shop")["as_of"], after["as_of"])   # and A is shown it too, young as A's own was
        self.assertEqual(len(read), 2)

    def test_a_reading_begun_before_a_decision_is_not_handed_round_as_the_newest(self):
        now, read = [0.0], []
        room = app.Room()
        a, b = self.people(room, now, read)
        a.state("example/shop")
        now[0] = app.KEPT_SECONDS + 1
        real = app.status.gather

        def slow(gh, cfg, days, keep_events=True, remembered=None):
            if gh.token == "B":                                              # while B's reading is under way, A decides something
                now[0] += 5
                a.watch("example/shop")
                now[0] += 5
            return real(gh, cfg, days, keep_events=keep_events, remembered=remembered)
        from unittest import mock
        with mock.patch.object(app.status, "gather", slow):
            b.state("example/shop")
        self.assertIsNone(room.newest)                                       # B's picture may be from before the decision
        now[0] += 1
        a.state("example/shop")                                              # the reading the decision asked for
        self.assertIsNotNone(room.newest)

    def test_a_decision_made_while_the_deciders_own_reading_is_under_way_is_still_noted(self):
        now, read = [0.0], []
        room = app.Room()
        a, b = self.people(room, now, read)
        a.state("example/shop")
        self.assertIsNotNone(room.newest)
        now[0] = 40.0
        a.behind["example/shop"] = (30.0, None, True)                        # A's own reading behind the scenes began at 30, and is going
        a.watch("example/shop")                                              # A decides something at 40
        self.assertEqual((room.newest, room.decided), (None, 40.0))          # a reading begun before 40 is not everybody's newest
        self.assertEqual(a.behind["example/shop"], (30.0, None, True))       # and the reading under way is left to finish

    def test_access_taken_away_on_github_ends_what_is_shown(self):
        now, read = [0.0], []
        a, b = self.people(app.Room(), now, read)
        a.state("example/shop")
        b.state("example/shop")
        self.rights["B"] = {"pull": True}                                    # B may now only read; the door lets in those who write
        now[0] = app.KEPT_SECONDS + 1
        for ask in (b.state, b.history):
            with self.assertRaises(app.CannotAnswer) as said:
                ask("example/shop")
            self.assertIn("no longer", str(said.exception))
        self.assertEqual(a.state("example/shop")["repository"], "example/shop")
        self.assertEqual([who for who, _ in read], ["A", "A"])               # B read nothing, and was handed nothing

    def test_github_not_answering_is_not_github_saying_no(self):
        now, read = [0.0], []
        a, b = self.people(app.Room(), now, read)
        a.state("example/shop")
        b.state("example/shop")
        self.rights["B"] = "down"                                            # GitHub cannot be reached for B
        now[0] = app.KEPT_SECONDS + 1
        self.assertEqual(b.state("example/shop")["repository"], "example/shop")      # let in a short while ago: still shown
        now[0] = 3 * app.KEPT_SECONDS + 2
        with self.assertRaises(app.CannotAnswer):                            # but not for ever
            b.state("example/shop")
        self.rights["B"] = {"push": True, "pull": True}
        self.assertEqual(b.state("example/shop")["repository"], "example/shop")
        self.rights["B"] = "gone"                                            # GitHub says there is no such project for B: at once
        now[0] += app.KEPT_SECONDS + 1
        with self.assertRaises(app.CannotAnswer):
            b.state("example/shop")
        c = self.people(app.Room(), now, read)[0]
        self.rights["A"] = "down"                                            # somebody never let in is not shown anything on a guess
        with self.assertRaises(app.CannotAnswer):
            c.state("example/shop")

    def test_a_no_from_github_is_not_forgotten_when_github_then_stops_answering(self):
        for refusal in ({"pull": True}, "gone"):                             # cut to read on a write door; or the project gone for them
            now, read = [0.0], []
            a, b = self.people(app.Room(), now, read)
            a.state("example/shop")
            b.state("example/shop")
            self.rights.update({"B": refusal})
            now[0] = app.KEPT_SECONDS + 1
            with self.assertRaises(app.CannotAnswer):
                b.state("example/shop")
            self.rights["B"] = "down"                                        # and now GitHub cannot be reached
            for later in (2, 2.5, 3):
                now[0] = later * app.KEPT_SECONDS + 5
                with self.assertRaises(app.CannotAnswer, msg=(refusal, later)):
                    b.state("example/shop")

    def test_someone_who_may_only_look_is_not_told_what_came_of_a_writers_standing(self):
        bug = {"number": 5, "title": "It falls over", "url": "u", "since": "2026-01-10T00:00:00Z", "building": None}
        wish = {"number": 6, "title": "A new thing", "url": "u", "since": "2026-01-11T00:00:00Z", "building": None, "start": False, "why": "its hopper waits for a person"}
        self.more = {"hoppers": {"hoppers": [{"id": "bugs", "label": "bug", "pick_up": "agent", "waiting": [{**bug, "start": True, "why": "its hopper lets an agent start"}], "done": 0, "dropped": 0},
                                             {"id": "features", "label": "feature", "pick_up": "person", "waiting": [wish], "done": 0, "dropped": 0}],
                                 "bin": None, "cut_short": False, "builder": {"at_once": 1, "in_progress": [], "next": 5, "used": True}}}
        now, read = [0.0], []
        a, b = self.people(app.Room(app.LET_IN["read"]), now, read)        # the door lets readers in
        self.rights["B"] = {"pull": True}                                  # B may only read
        writer = a.state("example/shop")
        now[0] = 60
        reader = b.state("example/shop")
        self.assertEqual([who for who, _ in read], ["A"])                  # B is shown A's reading, and GitHub is not asked
        bugs, features = reader["hoppers"]["hoppers"]
        self.assertEqual(bugs["waiting"], [bug])                           # that it waits, and no word on whether work may start
        self.assertEqual(features["waiting"], [wish])                      # a person's hopper says only what the file and a label say
        self.assertEqual(reader["hoppers"]["builder"], {"at_once": 1, "in_progress": [], "used": True})
        self.assertEqual(len(b.history("example/shop")["steps"]), len(a.history("example/shop")["steps"]))
        # The writer is shown it all, before and after: nothing was taken out of the reading itself.
        for seen in (writer, a.state("example/shop")):
            self.assertEqual((seen["hoppers"]["hoppers"][0]["waiting"][0]["start"], seen["hoppers"]["builder"]["next"]), (True, 5))
        # The same when the reader's own reading comes round, and when the kept one is handed out while GitHub is read.
        now[0] = app.KEPT_SECONDS + 100
        for seen in (b.state("example/shop"), b.state("example/shop")):
            self.assertNotIn("start", seen["hoppers"]["hoppers"][0]["waiting"][0])
            self.assertNotIn("next", seen["hoppers"]["builder"])
        # Made a writer on GitHub, they are shown it once GitHub has said so; a standing nobody has stated shows nothing.
        self.rights["B"] = {"push": True, "pull": True}
        now[0] += app.KEPT_SECONDS + 1
        self.assertTrue(b.state("example/shop")["hoppers"]["hoppers"][0]["waiting"][0]["start"])
        b.standing = None
        self.assertNotIn("start", app.for_a_reader(self.more)["hoppers"]["hoppers"][0]["waiting"][0])
        unsure = app.for_a_reader({"hoppers": {"hoppers": [{"id": "x", "waiting": [{"number": 1, "start": True, "why": "w"}]}], "builder": {"next": 1}}})
        self.assertEqual(unsure["hoppers"], {"hoppers": [{"id": "x", "waiting": [{"number": 1}]}], "builder": {}})      # a hopper that does not say whose it is
        for nothing in ({}, {"hoppers": None}, {"hoppers": {"error": "x"}}, {"hoppers": {}}):
            self.assertEqual(app.for_a_reader(nothing), nothing)

    def test_a_readers_own_reading_is_theirs_alone_and_is_never_handed_to_people_who_may_write(self):
        bug = {"number": 5, "title": "It falls over", "url": "u", "since": "2026-01-10T00:00:00Z", "building": None, "start": True, "why": "its hopper lets an agent start"}
        self.more = {"hoppers": {"hoppers": [{"id": "bugs", "label": "bug", "pick_up": "agent", "waiting": [bug], "done": 0, "dropped": 0}], "bin": None, "cut_short": False,
                                 "builder": {"at_once": 1, "in_progress": [], "next": 5, "used": True}}}
        now, read, self.short = [0.0], [], True
        room = app.Room(app.LET_IN["read"])
        a, b = self.people(room, now, read)
        self.rights["B"] = {"pull": True}                                  # B may only read: GitHub gives their reading no hoppers
        self.assertIsNone(b.state("example/shop")["hoppers"])              # the reader is first in, and reads for themselves
        self.assertEqual((room.newest, room.history.reading), (None, None))      # it is not the room's newest, nor the reading kept for everybody
        now[0] = 60
        self.assertEqual(a.state("example/shop")["hoppers"]["builder"]["next"], 5)      # so the writer reads too, and sees the hoppers
        self.assertEqual([who for who, _ in read], ["B", "A"])
        now[0] = 120
        self.assertEqual(len(b.state("example/shop")["hoppers"]["hoppers"]), 1)         # the writer's reading is the reader's too (less what is a writer's to know)
        # Later the reader reads again ("Read again"). Their newer reading does not take the place of the writer's.
        now[0] = 200
        b.forget("example/shop")
        self.assertIsNone(b.state("example/shop")["hoppers"])
        self.assertEqual([who for who, _ in read], ["B", "A", "B"])
        now[0] = 210
        self.assertEqual(a.state("example/shop")["hoppers"]["builder"]["next"], 5)
        self.assertEqual(room.history.reading["hoppers"]["builder"]["next"], 5)         # what a restart, or a writer with no reading yet, is shown
        self.assertEqual(room.newest[1]["as_of"], "2026-01-16T12:02:00Z")
        # A standing GitHub has not stated is nobody's licence to publish: only a known writer's reading is everybody's.
        now[0] = 2 * app.KEPT_SECONDS
        a.standing = None
        a._still_let_in = lambda project: None
        a.state("example/shop")
        self.assertEqual((read[-1][0], room.newest[1]["as_of"]), ("A", "2026-01-16T12:02:00Z"))
        # What the reader's reading saw happen is still added to the history everybody shares.
        self.assertEqual(len(b.history("example/shop")["steps"]), len(a.history("example/shop")["steps"]))

    def test_without_a_door_nothing_is_shared(self):
        now, read = [0.0], []
        a, b = self.people(None, now, read)
        a.state("example/shop")
        b.state("example/shop")
        self.assertEqual(read, [("A", []), ("B", [])])
        self.assertIsNone(app.SignIns("Iv1.client", "example/shop").room)
        self.assertIsNotNone(app.SignIns("Iv1.client", "example/shop", let_in="write").room)
