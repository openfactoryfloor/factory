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
            raise urllib.error.HTTPError(req.full_url, 404, "x", {}, io.BytesIO(TOKEN_MARK.encode()))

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

    def test_a_full_house_is_not_asked_of_github(self):
        gh = GitHub()
        signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=lambda: 0.0, make=People)
        for _ in range(app.MAX_SESSIONS):
            signins.begin()
        asked = len(gh.asked)
        with self.assertRaises(signin.SignInError):
            signins.begin()
        self.assertEqual(len(gh.asked), asked)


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
