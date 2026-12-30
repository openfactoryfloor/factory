"""The floor on AWS Lambda (factory/on_lambda.py) answers exactly as the HTTP server does.

Each case here is a conversation: a list of requests, some made from what earlier answers held (a cookie, a
`state`). It is held three times, each time with a world made afresh in the same way:

    over HTTP        a real client, a real socket, the real server (http.server) running app.handler
    on Lambda        each request written as AWS writes a function URL's event, handed to on_lambda.answer
    on Lambda again  the same, with every body sent as base64 (AWS does that for some kinds of body)
    by a gateway     each request written as an API Gateway HTTP API writes its event (payload format 2.0) for
                     a floor at an address of its own, through the `$default` route of the `$default` stage
    by a gateway again  the same, every body as base64

and the five are compared answer by answer: the status, every header but the three that belong to whoever holds
the connection (Date, Content-Length, Connection), every cookie, and the body byte for byte. What is random in
the server (session ids, states) is made the same each time, so that even those are compared.

`as_event` is this file's account of what AWS does to a request before the function sees it, at either front. It
is written from AWS's documentation; a function URL's has been run against AWS once (3 December 2026), an HTTP
API's not at all."""
import base64
import contextlib
import datetime
import hashlib
import http.client
import http.server
import json
import pathlib
import secrets
import sys
import threading
import types
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_one_click as click  # noqa: E402
import test_shared_rooms as rooms  # noqa: E402
import test_signin as code  # noqa: E402
from factory import app, decide, on_lambda  # noqa: E402

HERE, OWN = "localhost:8787", "http://localhost:8787"
NAME, SERVER = "floor.example.com", "https://floor.example.com"
CALLER = "203.0.113.9"
WAYS = ("http", "lambda", "lambda, packed", "gateway", "gateway, packed")
THEIRS = ("date", "content-length", "connection")
JSON = (("Content-Type", "application/json"), ("X-Factory", "decide"))
PAGE = pathlib.Path(app.PAGE).read_bytes()
SERVED = app.as_files(PAGE)[0]                   # (0.139.0) the page as it is sent: its scripts and styles as files of their own


GATEWAY_ACCOUNT, GATEWAY_API = "123456789012", "a1b2c3d4e5"


def as_event(method, target, headers, body, source, packed, gateway=False, domain=None):
    """A request, as a function URL hands it to the function (payload format 2.0), or (`gateway`) as an API Gateway
    HTTP API does through its `$default` route and stage. `domain`: the address AWS says it was sent to (what the
    request was routed by, not what the caller wrote as Host); by default, the Host header's."""
    path, _, query = target.partition("?")
    joined, cookies = {}, []
    for name, value in headers:
        low = name.lower()
        if low == "cookie":                              # every Cookie header, gathered into a list of its own
            cookies += [one.strip() for one in value.split(";") if one.strip()]
        else:                                            # names in small letters; a header sent twice is one, joined by a comma
            joined[low] = joined[low] + "," + value if low in joined else value
    if body is not None:
        joined["content-length"] = str(len(body))
    # What AWS adds of its own. Whatever the caller wrote as X-Forwarded-For comes first, and AWS's word after it.
    joined["x-forwarded-for"] = (joined["x-forwarded-for"] + ", " if "x-forwarded-for" in joined else "") + source
    joined.update({"x-forwarded-proto": "https", "x-forwarded-port": "443", "x-amzn-trace-id": "Root=1-00000000-made-up"})
    domain = domain if domain is not None else joined.get("host")
    event = {"version": "2.0", "routeKey": "$default", "rawPath": path, "rawQueryString": query, "headers": joined, "isBase64Encoded": False,
             "requestContext": {"accountId": "anonymous", "domainName": domain, "http": {"method": method, "path": path, "protocol": "HTTP/1.1", "sourceIp": source, "userAgent": joined.get("user-agent", "")},
                                "requestId": "made-up", "routeKey": "$default", "stage": "$default"}}
    if gateway:
        # What an HTTP API adds or names otherwise: the account that owns the API, its id, the first part of the
        # address, the time, and the question taken apart (a name asked twice: its values joined by a comma). None
        # of it is read by the function.
        event["requestContext"].update({"accountId": GATEWAY_ACCOUNT, "apiId": GATEWAY_API, "domainPrefix": (domain or "").split(".")[0], "time": "16/Jan/2026:12:00:00 +0000", "timeEpoch": 1768564800000})
        if query:
            asked = {}
            for name, value in urllib.parse.parse_qsl(query, keep_blank_values=True):
                asked[name] = asked[name] + "," + value if name in asked else value
            event["queryStringParameters"] = asked
    if cookies:
        event["cookies"] = cookies
    if body is not None:
        try:
            text = None if packed else body.decode("utf-8")
        except UnicodeDecodeError:
            text = None
        event.update({"body": text} if text is not None else {"body": base64.b64encode(body).decode("ascii"), "isBase64Encoded": True})
    return json.loads(json.dumps(event))                 # it arrives as JSON, and nothing else


def over_http(port, method, target, headers, body):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
    for name, value in headers:
        conn.putheader(name, value)
    if body is not None:
        conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body)
    resp = conn.getresponse()
    raw, got = resp.read(), resp.getheaders()
    conn.close()
    length = [value for name, value in got if name.lower() == "content-length"]
    if method != "HEAD":                                 # the length it states is the length it sent
        assert length == [str(len(raw))], (length, len(raw))
    return (resp.status, sorted((name.lower(), value) for name, value in got if name.lower() not in (*THEIRS, "set-cookie")),
            [value for name, value in got if name.lower() == "set-cookie"], raw)


def on_the_lambda(handler, method, target, headers, body, source, packed, gateway=False, own=None):
    found = on_lambda.answer(handler, as_event(method, target, headers, body, source, packed, gateway, own), own)
    json.dumps(found)                                    # an answer is JSON, and nothing else
    assert sorted(found) == ["body", "cookies", "headers", "isBase64Encoded", "statusCode"] and found["isBase64Encoded"] is True, sorted(found)
    assert not [name for name in found["headers"] if name.lower() in (*THEIRS, "set-cookie")], found["headers"]
    return (found["statusCode"], sorted((name.lower(), value) for name, value in found["headers"].items()), list(found["cookies"]), base64.b64decode(found["body"], validate=True))


class Tokens:
    """What is random in the server, made the same each time a conversation is held."""

    def __init__(self):
        self.n = 0

    def _next(self) -> bytes:
        self.n += 1
        return hashlib.sha256(b"made-up-%d" % self.n).digest()

    def urlsafe(self, nbytes=32):
        return base64.urlsafe_b64encode(self._next()).rstrip(b"=").decode()

    def hex(self, nbytes=16):
        return self._next().hex()[:2 * nbytes]


class Frozen(datetime.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 1, 16, 12, 0, 0, tzinfo=tz)


class Same(unittest.TestCase):
    maxDiff = None

    def held(self, make, talk, hosted=False):
        """Hold the conversation `talk(ask, world)` five ways, each with `make(proxied)` -> (handler, world)
        made afresh, and compare. -> the answers, to look at. A hosted floor is reached at its own address
        (NAME), whatever Host the caller writes: that is the address AWS says each event was sent to."""
        heard = []
        for way in WAYS:
            with contextlib.ExitStack() as stack:
                tokens = Tokens()
                stack.enter_context(mock.patch.object(secrets, "token_urlsafe", tokens.urlsafe))
                stack.enter_context(mock.patch.object(secrets, "token_hex", tokens.hex))
                stack.enter_context(mock.patch.object(app, "datetime", types.SimpleNamespace(datetime=Frozen, timezone=datetime.timezone)))
                self.stack = stack                       # for a world that needs tidying away when its conversation is over
                handler, world = make(way == "http")
                answers, asked = [], []
                if way == "http":
                    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                    stack.callback(server.server_close)
                    stack.callback(server.shutdown)
                else:
                    handler = on_lambda.in_process(handler)

                def ask(method, target, headers=(), body=None, host=SERVER.split("//")[1] if hosted else HERE, caller=CALLER, cookies=()):
                    headers = [("Host", host), *headers, *([("Cookie", "; ".join(cookies))] if cookies else [])]
                    body = (b"" if method == "POST" else None) if body is None else body
                    asked.append(f"{method} {target}")
                    if way == "http":                    # behind our own proxy, which says who is calling; on Lambda, AWS says
                        found = over_http(server.server_address[1], method, target, [*headers, *([("X-Forwarded-For", caller)] if hosted else [])], body)
                    else:
                        found = on_the_lambda(handler, method, target, headers, body, caller, way.endswith("packed"), way.startswith("gateway"), NAME if hosted else None)
                    answers.append(found)
                    return found
                talk(ask, world)
            heard.append((answers, asked))
        (first, asked), others = heard[0], heard[1:]
        self.assertTrue(first)
        for way, (answers, again) in zip(WAYS[1:], others):
            self.assertEqual(asked, again)
            for n, (one, other) in enumerate(zip(first, answers)):
                self.assertEqual(one[0], other[0], f"{asked[n]}: the status, {way}")
                self.assertEqual(one[1], other[1], f"{asked[n]}: the headers, {way}")
                self.assertEqual(one[2], other[2], f"{asked[n]}: the cookies, {way}")
                self.assertEqual(one[3], other[3], f"{asked[n]}: the body, {way}")
        return first, asked

    def statuses(self, first):
        return [status for status, *_ in first]


LONG = "é“–”" * 110_000                                   # 2.6 MB once written out, none of it plain letters


class Floor:
    """Projects, without GitHub: every answer and every refusal app.answer and app.act know."""
    deciding = True

    def __init__(self):
        self.did = []

    def names(self):
        return ["example/shop"]

    def login(self):
        return {"login": "bob", "name": "Bøb “the builder”"}

    def _known(self, project):
        if project.startswith("other/"):
            raise app.NotFound(project)

    def describe(self, project):
        self._known(project)
        return {"project": project, "words": "naïve café — “quoted” ✓"}

    def state(self, project):
        self._known(project)
        if project == "example/down":
            raise app.CannotAnswer("GitHub could not be reached, or its answer could not be read.")
        if project == "example/first":
            raise app.NotYet("This project is being read from GitHub for the first time here.")
        if project == "example/odd":
            raise RuntimeError("something nobody foresaw")
        if project == "example/ended":
            raise app.SignedOut(app.NO_ACCESS)
        return {"open": [{"number": 1, "title": LONG if project == "example/large" else "a change", "events": [1]}], "accepted": [], "closed": [], "as_of": "2026-01-16T12:00:00Z"}

    def history(self, project):
        self._known(project)
        return {"steps": [], "to": "2026-01-16T12:00:00Z"}

    def access(self, project):
        self._known(project)
        return {"project": project, "login": "bob", "standing": "write", "may": ["look", "decide"], "could_decide": True}

    def what_it_cost(self, project):
        self._known(project)
        return {"report": None, "working": True, "failed": None}

    def forget(self, project):
        self.did.append(("forget", project))

    def watch(self, project):
        self.did.append(("watch", project))

    def act(self, project, what, asked):
        self._known(project)
        self.did.append((what, asked))
        if asked.get("how") == "refused":
            raise decide.Refused("This was already asked for from here 3 minute(s) ago.")
        if asked.get("how") == "unsure":
            raise decide.NotKnown("GitHub did not answer, so it is not known whether this was done.")
        if asked.get("how") == "odd":
            raise RuntimeError("something nobody foresaw")
        return {"did": what, "asked": asked, "when": app.datetime.datetime.now(app.datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}


class OnYourOwnMachine(Same):
    def make(self, page=PAGE):
        return lambda proxied: (app.handler(Floor(), page), None)

    def test_every_question_and_every_way_it_can_go_is_answered_the_same(self):
        def talk(ask, world):
            for target in ("/", "/index.html", "/?utm=1&x=%C3%A9", "/api/v1/me", "/api/v1/me/", "/api/v1/me?x=1", "/api/v1/projects", "/api/v1/projects/",
                           "/api/v1/projects/example/shop/describe", "/api/v1/projects/example/shop/state", "/api/v1/projects/example/shop/state?fresh=1",
                           "/api/v1/projects/example/shop/state?watch=1", "/api/v1/projects/example/shop/state?fresh=1&watch=1", "/api/v1/projects/example/shop/history",
                           "/api/v1/projects/example/shop/access", "/api/v1/projects/example/shop/cost", "/api/v1/projects/example/shop/state/",
                           "/api/v1/projects/example/down/state", "/api/v1/projects/example/first/state", "/api/v1/projects/example/odd/state",
                           "/api/v1/projects/example/ended/state", "/api/v1/projects/other/shop/state", "/api/v1/projects/example/shop/nothing",
                           "/api/v1/projects/ex%20ample/shop/state", "/api/v1/projects/example/sh..op/state", "/api/v1/projects/example/state", "/api/v1/nothing",
                           "/nothing", "/healthz", "/signin/start", "/signin/callback?code=x&state=y", "//", "/api/v1/projects/example/shop/state?" + "x" * 5000):
                ask("GET", target)
        first, asked = self.held(self.make(), talk)
        said = dict(zip(asked, self.statuses(first)))
        self.assertEqual([said["GET " + path] for path in ("/", "/api/v1/me", "/api/v1/projects/example/down/state", "/api/v1/projects/example/first/state",
                                                           "/api/v1/projects/example/odd/state", "/api/v1/projects/example/ended/state", "/api/v1/projects/other/shop/state", "/nothing")],
                         [200, 200, 503, 503, 503, 401, 404, 404])
        self.assertEqual(json.loads(first[asked.index("GET /api/v1/projects/example/first/state")][3]), {"error": "This project is being read from GitHub for the first time here.", "reading": True})
        self.assertEqual(first[0][3], SERVED)            # the page itself, 170 kB of it and not all of it plain letters, byte for byte

    def test_another_address_another_method_and_a_request_that_is_not_one_are_refused_the_same(self):
        def talk(ask, world):
            ask("GET", "/", host="floor.example.com")
            ask("GET", "/api/v1/me", host="evil.example:8787")
            ask("GET", "/", host="127.0.0.1:1")
            ask("GET", "/", host="[::1]:8787")
            for method in ("HEAD", "PUT", "DELETE", "OPTIONS", "PATCH", "TRACE"):
                ask(method, "/")
                ask(method, "/api/v1/projects/example/shop/state", body=b"{}" if method in ("PUT", "PATCH") else None)
        first, asked = self.held(self.make(), talk)
        self.assertEqual(self.statuses(first)[:4], [403, 403, 200, 200])
        self.assertEqual(set(self.statuses(first)[4:]), {501})       # this server has no answer to anything but GET and POST, and says so the same way
        self.assertEqual(first[asked.index("HEAD /")][3], b"")

    def test_deciding_and_every_way_it_is_refused_is_answered_the_same(self):
        act = "/api/v1/projects/example/shop/"
        own = (*JSON, ("Origin", OWN))

        def talk(ask, world):
            ask("POST", act + "release", own, b'{"line": "api"}')
            ask("POST", act + "go-ahead/", own, b'{"request": 7}')
            ask("POST", act + "merge?x=1", own, json.dumps({"change": 3, "reason": "naïve — “why”"}).encode("utf-8"))
            ask("POST", act + "send-back", own, json.dumps({"change": 3, "reason": "naïve — “why”"}, ensure_ascii=False).encode("utf-8"))
            ask("POST", act + "bin", own)                # no body at all
            ask("POST", act + "unbin", own, b'{"item": 3, "how": "refused"}')
            ask("POST", act + "release", own, b'{"line": "api", "how": "unsure"}')
            ask("POST", act + "release", own, b'{"line": "api", "how": "odd"}')
            ask("POST", act + "release", own, b"[1, 2]")
            ask("POST", act + "release", own, b"{not json")
            ask("POST", act + "release", own, b"\xff\xfe\x00 not text")
            ask("POST", act + "release", own, b'{"line": "' + b"x" * 4090 + b'"}')       # too long
            ask("POST", act + "release", own, b'{"line": "' + b"x" * 4000 + b'"}')       # nearly
            ask("POST", act + "nothing", own, b"{}")
            ask("POST", "/api/v1/projects/other/shop/release", own, b"{}")
            ask("POST", "/api/v1/sign-in", own, b"{}")   # nobody signs in on a server with access of its own
            ask("POST", "/", own, b"{}")
            ask("POST", act + "release", JSON, b"{}")                                  # no Origin
            ask("POST", act + "release", (*JSON, ("Origin", "https://evil.example")), b"{}")
            ask("POST", act + "release", (*JSON, ("Origin", OWN.upper())), b"{}")
            ask("POST", act + "release", (("Content-Type", "application/json"), ("Origin", OWN)), b"{}")       # not said to be from the page
            ask("POST", act + "release", (("Content-Type", "text/plain"), ("X-Factory", "decide"), ("Origin", OWN)), b"{}")
            ask("POST", act + "release", (("Content-Type", "application/json; charset=utf-8"), ("X-Factory", "decide"), ("Origin", OWN)), b"{}")
            ask("POST", act + "release", own, b"{}", host="evil.example")
        first, asked = self.held(self.make(), talk)
        self.assertEqual(self.statuses(first), [200, 200, 404, 200, 200, 409, 409, 409, 400, 400, 400, 400, 200, 404, 404, 404, 404, 403, 403, 200, 403, 403, 200, 403])
        self.assertEqual(json.loads(first[3][3])["asked"]["reason"], "naïve — “why”")

    def test_a_large_answer_a_page_that_is_not_text_and_an_empty_one_arrive_byte_for_byte(self):
        binary = bytes(range(256)) * 40 + b"\r\n\r\nHTTP/1.0 200 OK\r\n\r\n" + "é".encode("latin-1")
        for page in (binary, b"", b"\n", "﻿<p>naïve — “quoted” ✓</p>".encode("utf-8")):
            first, _ = self.held(self.make(page), lambda ask, world: ask("GET", "/"))
            self.assertEqual(first[0][3], page)
        first, _ = self.held(self.make(), lambda ask, world: ask("GET", "/api/v1/projects/example/large/state"))
        self.assertGreater(len(first[0][3]), 2_000_000)

    def test_headers_this_server_does_not_read_however_many_times_sent_change_nothing(self):
        def talk(ask, world):
            ask("GET", "/api/v1/me", (("Accept", "text/html"), ("Accept", "application/json"), ("X-Odd", "ä"), ("Accept-Language", "en"), ("Accept-Language", "fr"), ("User-Agent", "a browser")))
            ask("GET", "/api/v1/me", [(f"X-Extra-{n}", "v" * 100) for n in range(60)])
            ask("GET", "/api/v1/me", cookies=("a=1", "b=2", "factory_session=nobody", "c=3"))
        first, _ = self.held(self.make(), talk)
        self.assertEqual(self.statuses(first), [200, 200, 200])


class SigningInWithACode(Same):
    def make(self, proxied):
        gh, tick = code.GitHub(), [0.0]

        def clock():
            tick[0] += 60
            return tick[0]
        return app.handler(None, b"<p>the page</p>", app.SignIns("Iv1.client", "example/shop", opener=gh, clock=clock, make=code.People)), gh

    def test_signing_in_with_a_code_and_out_again_is_answered_the_same(self):
        own = (*JSON, ("Origin", OWN))

        def talk(ask, gh):
            ask("GET", "/")
            ask("GET", "/api/v1/me")
            for target in ("/api/v1/projects", "/api/v1/projects/example/shop/state", "/api/v1/projects/example/shop/history", "/nothing"):
                ask("GET", target)
            ask("POST", "/api/v1/projects/example/shop/release", own, b'{"line": "api"}')
            ask("POST", "/api/v1/sign-in", JSON)         # not from this server's own page
            ask("POST", "/api/v1/sign-in/check", own)    # no sign-in was begun
            _, _, cookies, _ = ask("POST", "/api/v1/sign-in", own)
            mine = cookies[0].split(";")[0]
            ask("GET", "/api/v1/projects/example/shop/state", cookies=(mine,))      # begun is not signed in
            ask("POST", "/api/v1/sign-in/check", own, cookies=(mine,))
            gh.answers = [{"access_token": code.TOKEN_MARK + "A"}]
            ask("POST", "/api/v1/sign-in/check", own, cookies=(mine,))
            ask("POST", "/api/v1/sign-in/check", own, cookies=("theme=dark", mine, "other=1"))
            ask("GET", "/api/v1/me", cookies=(mine,))
            ask("GET", "/api/v1/projects", cookies=(mine,))
            ask("GET", "/api/v1/projects/example/shop/state", cookies=("theme=dark", mine))
            ask("POST", "/api/v1/projects/example/shop/release", own, b'{"line": "api"}', cookies=(mine,))
            ask("GET", "/api/v1/projects/example/shop/state", cookies=("factory_session=someone-else",))
            ask("GET", "/api/v1/projects/example/shop/state", cookies=("nonsense",))
            ask("POST", "/api/v1/sign-out", own, cookies=(mine,))
            ask("GET", "/api/v1/projects/example/shop/state", cookies=(mine,))
            ask("POST", "/api/v1/sign-out", own)
        first, asked = self.held(self.make, talk)
        self.assertEqual(self.statuses(first), [200, 200, 401, 401, 401, 401, 401, 403, 200, 200, 401, 200, 200, 200, 200, 200, 200, 200, 401, 401, 200, 401, 200])
        self.assertEqual(json.loads(first[12][3]), {"state": "signed_in"})
        self.assertIn("Max-Age=0", first[20][2][0])


class HostedWithACode(Same):
    def make(self, proxied):
        gh, standings = code.GitHub(), {"A": "write", "B": "read"}
        signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=iter(range(0, 10**6, 60)).__next__, make=code.People, let_in="write", standing=lambda mine: standings[mine.token[-1]])
        return app.handler(None, b"<p>the page</p>", signins, app.Site(SERVER), app.Callers(most=3, seconds=600, clock=lambda: 0.0), proxied=proxied), gh

    def test_a_hosted_floor_its_address_its_health_and_its_limit_on_beginning_sign_ins_are_the_same(self):
        own = (*JSON, ("Origin", SERVER))

        def talk(ask, gh):
            ask("GET", "/healthz")
            ask("GET", "/healthz", host="10.0.0.7:8080")                # asked by number, as a proxy's health check is
            ask("GET", "/healthz/")
            ask("GET", "/", host="10.0.0.7:8080")
            ask("GET", "/", host="evil.example")
            ask("GET", "/", host=NAME.upper())
            ask("GET", "/")
            ask("GET", "/api/v1/me")
            ask("POST", "/api/v1/sign-in", (*JSON, ("Origin", "http://" + NAME)))
            _, _, cookies, _ = ask("POST", "/api/v1/sign-in", own)
            mine = cookies[0].split(";")[0]
            gh.answers = [{"access_token": code.TOKEN_MARK + "A", "expires_in": 28800, "refresh_token": "ghr_MADEUP", "refresh_token_expires_in": 15897600}]
            ask("POST", "/api/v1/sign-in/check", own, cookies=(mine,))
            ask("GET", "/api/v1/me", cookies=(mine,))
            ask("POST", "/api/v1/sign-in", own)
            ask("POST", "/api/v1/sign-in", own)
            ask("POST", "/api/v1/sign-in", own)          # the fourth from one caller in ten minutes
            ask("POST", "/api/v1/sign-in", own, caller="198.51.100.4")
            ask("POST", "/api/v1/sign-in", own, caller="2001:db8:1:2:3:4:5:6")
            _, _, cookies, _ = ask("POST", "/api/v1/sign-in", own, caller="198.51.100.77")
            gh.answers = [{"access_token": code.TOKEN_MARK + "B"}]     # somebody GitHub lets read and no more: not let in
            ask("POST", "/api/v1/sign-in/check", own, cookies=(cookies[0].split(";")[0],))
        first, asked = self.held(self.make, talk, hosted=True)
        self.assertEqual(self.statuses(first), [200, 200, 401, 403, 403, 200, 200, 200, 403, 200, 200, 200, 200, 200, 429, 200, 200, 200, 200])
        self.assertIn(("strict-transport-security", "max-age=31536000"), first[6][1])
        self.assertIn("Max-Age=", first[10][2][0])
        self.assertEqual(json.loads(first[-1][3]), {"state": "not_allowed"})


class HostedWithOneClick(Same):
    def make(self, proxied):
        gh, standings = click.GitHub(), {"B": "read"}
        signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=lambda: 1000.0, make=click.Person, let_in="write", standing=lambda mine: standings.get(mine.token[-1], "write"),
                              secret=click.SECRET_MARK, address=SERVER)
        return app.handler(None, b"<p>the page</p>", signins, app.Site(SERVER), app.Callers(most=6, seconds=600, clock=lambda: 0.0), proxied=proxied), gh

    @staticmethod
    def begun(found):
        _, headers, cookies, _ = found
        return cookies[-1].split(";")[0], dict(urllib.parse.parse_qsl(dict(headers)["location"].partition("?")[2]))["state"]

    def test_the_two_visits_of_a_one_click_sign_in_and_every_way_they_go_wrong_are_the_same(self):
        own = (*JSON, ("Origin", SERVER))
        back = lambda **sent: "/signin/callback?" + urllib.parse.urlencode(sent)      # noqa: E731

        def talk(ask, gh):
            ask("GET", "/api/v1/me")
            ask("GET", "/signin/start", (("Sec-Fetch-Site", "cross-site"),))
            ask("GET", "/signin/callback")               # this browser began nothing
            ask("POST", "/api/v1/sign-in", own)          # the code way is refused whole
            ask("POST", "/api/v1/sign-in/check", own)
            attempt, state = self.begun(ask("GET", "/signin/start", (("Sec-Fetch-Site", "same-origin"),)))
            ask("GET", back(code="the-code", state="not-the-state"), cookies=(attempt,))
            ask("GET", back(code="the-code", state=state))                          # without the browser's own cookie
            ask("GET", back(error="access_denied", state=state), cookies=(attempt,))
            ask("GET", back(code="the-code", state=state), cookies=(attempt,))      # used already
            attempt, state = self.begun(ask("GET", "/signin/start"))
            ask("GET", back(code="the-code", state=state), cookies=(attempt,))      # GitHub would not swap the code
            attempt, state = self.begun(ask("GET", "/signin/start"))
            gh.answers = [OSError("unreachable")]
            ask("GET", back(code="the-code", state=state), cookies=(attempt,))
            attempt, state = self.begun(ask("GET", "/signin/start"))
            gh.answers = [click.pair("B")]
            ask("GET", back(code="the-code", state=state), cookies=(attempt,))      # known to GitHub, and not let in
            attempt, state = self.begun(ask("GET", "/signin/start"))
            gh.answers = [click.pair("A")]
            _, _, cookies, _ = ask("GET", back(code="the-code", state=state) + "&state=twice", cookies=(attempt,))       # a state given twice is no state
            _, _, cookies, _ = ask("GET", back(code="the-code", state=state), cookies=("theme=dark", attempt))
            mine = next(one.split(";")[0] for one in cookies if one.startswith("__Host-factory_session="))
            ask("GET", "/api/v1/me", cookies=(mine,))
            ask("GET", "/api/v1/projects/example/shop/state", cookies=(mine, attempt))
            attempt, state = self.begun(ask("GET", "/signin/start", cookies=(mine,)))      # beginning again signs this browser out
            ask("GET", "/api/v1/me", cookies=(mine,))
            ask("GET", "/signin/start")                  # the seventh from one caller
            ask("GET", "/signin/start", caller="198.51.100.4")
            ask("POST", "/api/v1/sign-out", own, cookies=(mine,))
        first, asked = self.held(self.make, talk, hosted=True)
        self.assertEqual(self.statuses(first), [200, 403, 400, 403, 403, 302, 400, 400, 403, 400, 302, 403, 302, 503, 302, 403, 302, 400, 200, 200, 200, 302, 200, 429, 302, 200])
        signed = first[18]
        self.assertEqual(len(signed[2]), 2)              # two cookies in one answer: the session's is given, the attempt's taken away
        self.assertTrue(signed[2][0].startswith("__Host-factory_session=") and "SameSite=Strict" in signed[2][0] and "Max-Age=" in signed[2][0])
        self.assertTrue(signed[2][1].startswith("__Host-factory_signin=;") and "Max-Age=0" in signed[2][1])
        self.assertIn(("referrer-policy", "no-referrer"), signed[1])
        self.assertTrue(dict(first[5][1])["location"].startswith("https://github.com/login/oauth/authorize?"))


class HostedWithASharedStore(Same):
    def make(self, proxied):
        world = rooms.World(self, copies=1)
        self.stack.callback(self.doCleanups)             # the world's own stand-ins for GitHub are put away before the next is made
        one = world.copies[0]
        return app.handler(None, PAGE, one.signins, app.Site(SERVER), one.callers, proxied=proxied), world

    def test_a_floor_whose_copies_share_a_store_answers_the_same_from_sign_in_to_sign_out(self):
        own = (*JSON, ("Origin", SERVER))
        shop = "/api/v1/projects/example/shop/"

        def talk(ask, world):
            ask("GET", "/")
            ask("GET", "/api/v1/me")
            found = ask("GET", "/signin/start")
            attempt, state = HostedWithOneClick.begun(found)
            _, _, cookies, _ = ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), cookies=(attempt,))
            mine = next(one.split(";")[0] for one in cookies if one.startswith("__Host-factory_session="))
            for what in ("/api/v1/me", "/api/v1/projects", shop + "describe", shop + "access", shop + "state", shop + "history", shop + "state?fresh=1", shop + "cost", shop + "cost",
                         "/api/v1/projects/example/other/state"):
                ask("GET", what, cookies=(mine,))
            ask("POST", shop + "go-ahead", own, b'{"request": 7}', cookies=(mine,))
            ask("POST", shop + "go-ahead", own, b'{"request": 7}', cookies=(mine,))      # asked for already
            ask("POST", shop + "go-ahead", own, b'{"request": 9001}', cookies=(mine,))   # refused before anything is sent
            ask("GET", shop + "state?watch=1", cookies=(mine,))
            ask("GET", shop + "history", cookies=(mine,))
            world.later(400)                             # the reading ages: the old one is handed out, and a newer one made
            ask("GET", shop + "state", cookies=(mine,))
            ask("GET", shop + "state", cookies=(mine,))
            ask("POST", "/api/v1/sign-out", own, cookies=(mine,))
            ask("GET", shop + "state", cookies=(mine,))
            ask("GET", "/api/v1/me", cookies=(mine,))
        first, asked = self.held(self.make, talk, hosted=True)
        self.assertEqual(self.statuses(first), [200, 200, 302, 200, 200, 200, 200, 200, 200, 200, 200, 200, 200, 404, 200, 409, 409, 200, 200, 200, 200, 200, 401, 200])
        self.assertEqual(json.loads(first[14][3])["when"], "2026-01-16T12:00:00Z")
        self.assertTrue(json.loads(first[4][3])["sign_ins_kept"])


class HostedListed(Same):
    """A floor whose projects are records in its store (tests/test_listed.py), with factory.reach handed in as the
    version that switches it on will, and the made-up GitHub of that file."""

    def make(self, proxied):
        import test_listed as listing                    # noqa: PLC0415  (it loads this file: loaded here, once both are)
        from factory import keep, kept, reach, served, shared      # noqa: PLC0415
        world = rooms.World(self, copies=1)
        self.stack.callback(self.doCleanups)
        one, gh = world.copies[0], listing.GitHub()
        sent = lambda gh, cfg, report, number, opener, shown=None: {"did": "go-ahead", "request": number}      # noqa: E731  (nothing is sent anywhere: a floor's decision goes through the person's own opener to GitHub itself)
        who = lambda token, opener=None: {"login": "person-" + token[-5:], "name": None}      # noqa: E731  (who the token is: asked of nobody, as the other worlds do)
        for patch in (mock.patch.object(kept, "KeptHub", gh.hub()), mock.patch.object(kept, "Keepalive", lambda: gh.user_opener), mock.patch.object(app.decide, "go_ahead", sent),
                      mock.patch.object(app, "github_login", who)):
            patch.start()
            self.addCleanup(patch.stop)
        serving = served.Listed(one.store, clock=lambda: world.now[0])
        places = app.OnDemand(lambda entry: (keep.under(one.place, entry.id).under((str(entry.repo),)), "history.json", "cost.json"), serving, most=app.ROOMS_KEPT, kept=True)
        signins = shared.SignIns("Iv1.client", (), one.store, one.signins.key, SERVER, opener=world.gh, clock=lambda: world.now[0], let_in="write",
                                 secret=rooms.signing.SECRET_MARK, places=places, start=lambda work: work(), deciding=True, serving=serving, listed=True, reaching=reach)
        for name, decides in ((listing.SHOP, True), (listing.SITE_ID, False), (listing.TILL, True)):
            one.store.put(served.key(name), served.record(name, gh.repos[name.lower()]["id"], "always", decides))
        world.listed = gh
        return app.handler(None, PAGE, signins, app.Site(SERVER), one.callers, proxied=proxied, not_served=listing.LINK), world

    def test_a_listed_floor_answers_the_same_from_sign_in_to_sign_out(self):
        own = (*JSON, ("Origin", SERVER))
        projects = "/api/v1/projects/"

        def sign_in(ask):
            attempt, state = HostedWithOneClick.begun(ask("GET", "/signin/start"))
            _, _, cookies, _ = ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), cookies=(attempt,))
            return next((one.split(";")[0] for one in cookies if one.startswith("__Host-factory_session=")), None)

        def talk(ask, world):
            ask("GET", "/api/v1/me")
            mine = sign_in(ask)
            for what in ("/api/v1/me", "/api/v1/projects", "example/shop/describe", "example/shop/access", "EXAMPLE/SHOP/access", "example/site/access", "example/shop/state",
                         "example/shop/history", "example/till/state", "example/mine/state", "example/nothing/state", "Example/Nothing/state"):
                ask("GET", what if what.startswith("/") else projects + what, cookies=(mine,))
            ask("POST", projects + "example/site/go-ahead", own, b'{"request": 7}', cookies=(mine,))      # its record does not decide: refused as on a floor that only looks
            ask("POST", projects + "example/shop/go-ahead", own, b'{"request": 7}', cookies=(mine,))
            ask("POST", "/api/v1/sign-out", own, cookies=(mine,))
            ask("GET", "/api/v1/projects", cookies=(mine,))
            world.listed.reachable = ["example/mine"]     # somebody none of whose projects is served here
            sign_in(ask)
        first, asked = self.held(self.make, talk, hosted=True)
        self.assertEqual(self.statuses(first), [200, 302, 200, 200, 200, 200, 200, 200, 200, 200, 200, 404, 404, 404, 404, 409, 200, 200, 401, 302, 403])
        listing = json.loads(first[4][3])
        self.assertEqual(([one["id"] for one in listing["projects"]], listing["more"]), (["example/shop", "Example/Site"], False))
        self.assertEqual(len({first[n][3] for n in (11, 12, 13, 14)}), 1)          # every no, word for word
        self.assertIn(b"How to have a project served here", first[-1][3])


if __name__ == "__main__":
    unittest.main()
