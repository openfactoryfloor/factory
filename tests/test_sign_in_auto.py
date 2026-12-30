"""Signing in by itself (FACTORY_SIGN_IN_AUTO=on, `--sign-in-auto on`: docs/APP.md, "Signing in by itself").

On a hosted floor that signs people in with one click, a person's own visit to the floor's page, from a browser that
brings no cookie of the sign-in's, begins that sign-in by itself: "/" sends it to "/signin/auto" with the cookie
`__Host-factory_auto=try`, and "/signin/auto" sends it to GitHub exactly as "/signin/start" does. Here: which visits
do that and which do not (1), that it never loops and that signing out is out (2), what another website can and
cannot do by sending a visitor's window there (3), what a person who is refused or cancels is told (4), the project
a link asked for (5), the same on the always-on server and on Lambda, with copies sharing a store and on a floor
serving the records in its store (6), and what is written and said (7). tests/test_sign_in_auto_off.py shows that
with the setting off nothing at all has changed."""
import contextlib
import http.client
import http.cookies
import http.server
import io
import json
import os
import pathlib
import re
import sys
import threading
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_on_lambda_same as same  # noqa: E402
import test_one_click as click  # noqa: E402
import test_shared_rooms as rooms  # noqa: E402
from factory import app, on_lambda, shared, signin  # noqa: E402

NAME = click.NAME
PAGE = b"<p>the page</p>"
MARK = "__Host-factory_auto"
ATTEMPT = "__Host-factory_signin"
SESSION = "__Host-factory_session"
TYPED = (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "none"), ("Sec-Fetch-User", "?1"))
LINKED = (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "cross-site"), ("Sec-Fetch-User", "?1"))
SENT = (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "cross-site"))
OWN = (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "same-origin"))
NOT_VISITS = {
    "no Sec-Fetch headers (a robot, a link previewer, an older browser)": (),
    "a prefetch": (*TYPED, ("Sec-Purpose", "prefetch")),
    "a prerender": (*TYPED, ("Sec-Purpose", "prefetch;prerender")),
    "Purpose: prefetch": (*TYPED, ("Purpose", "prefetch")),
    "X-Purpose: preview": (*TYPED, ("X-Purpose", "preview")),
    "X-Moz: prefetch": (*TYPED, ("X-Moz", "prefetch")),
    "a frame": (("Sec-Fetch-Dest", "iframe"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "cross-site")),
    "a script's fetch": (("Sec-Fetch-Dest", "empty"), ("Sec-Fetch-Mode", "cors"), ("Sec-Fetch-Site", "same-origin")),
    "a fetch that says it is a document": (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "cors"), ("Sec-Fetch-Site", "same-origin")),
    "an image": (("Sec-Fetch-Dest", "image"), ("Sec-Fetch-Mode", "no-cors"), ("Sec-Fetch-Site", "cross-site")),
    "Sec-Fetch-Dest twice": (*TYPED, ("Sec-Fetch-Dest", "document")),
    "Sec-Fetch-Mode twice": (*TYPED, ("Sec-Fetch-Mode", "navigate")),
    "Sec-Fetch-Dest in one header twice over": (("Sec-Fetch-Dest", "document, document"), ("Sec-Fetch-Mode", "navigate")),
    "only Sec-Fetch-Dest": (("Sec-Fetch-Dest", "document"),),
    "only Sec-Fetch-Mode": (("Sec-Fetch-Mode", "navigate"),),
}


def jar_of(headers):
    """{cookie name: the whole Set-Cookie line} of one answer."""
    return {line.split("=", 1)[0]: line for line in headers.get_all("Set-Cookie") or []}


def attributes(line):
    return line.split("; ")[1:]


class Wire(unittest.TestCase):
    """The real handler, hosted at an https name behind a proxy of ours, signing people in with one click, and
    told to begin that by itself."""

    auto = True

    def setUp(self):
        self.gh, self.standings, self.now = click.GitHub(), {}, [1000.0]
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: self.now[0], make=click.Person, let_in="write",
                                   standing=lambda mine: self.standings.get(mine.token[-1], "write"), secret=click.SECRET_MARK, address="https://" + NAME)
        self.callers = app.Callers(most=5, seconds=600, clock=lambda: 0.0)
        self.auto_callers = app.Callers(most=app.AUTO_MOST, seconds=600, clock=lambda: 0.0)
        self.serve()
        self.seen = []

    def serve(self, **more):
        how = {"auto": True, "auto_callers": self.auto_callers} if self.auto else {}
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, PAGE, self.signins, app.Site("https://" + NAME), self.callers, **how, **more))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.port = self.server.server_address[1]
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, headers=(), cookies=(), caller="203.0.113.9"):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for name, value in (("Host", NAME), ("X-Forwarded-For", caller), *headers, *((("Cookie", "; ".join(cookies)),) if cookies else ())):
            conn.putheader(name, value)
        if method == "POST":
            for name, value in (("Content-Type", "application/json"), ("X-Factory", "decide"), ("Origin", "https://" + NAME), ("Content-Length", "2")):
                conn.putheader(name, value)
        conn.endheaders(b"{}" if method == "POST" else None)
        resp = conn.getresponse()
        raw = resp.read()
        conn.close()
        self.seen.append(f"{resp.status}\n{resp.msg}\n{raw.decode('utf-8', 'replace')}")
        return resp.status, raw, resp.msg


class Browser:
    """A browser's cookies for the floor, kept as a browser keeps them: set by Set-Cookie, gone at Max-Age=0. It
    follows a redirect to the floor's own addresses, and stops at one to anywhere else (GitHub), saying where."""

    def __init__(self, wire, caller="203.0.113.9", keeps=True):
        self.wire, self.caller, self.keeps, self.jar, self.redirects = wire, caller, keeps, {}, 0

    def take(self, headers):
        if not self.keeps:
            return
        for line in headers.get_all("Set-Cookie") or []:
            name, _, rest = line.partition("=")
            value = rest.split(";", 1)[0]
            if "Max-Age=0" in attributes(line):
                self.jar.pop(name, None)
            else:
                self.jar[name] = value

    def go(self, path, headers=TYPED, most=5):
        """A visit, and the visits its redirects lead to on the floor. -> (status, body, headers, where it stopped)."""
        while True:
            code, body, got = self.wire.ask("GET", path, headers, [f"{k}={v}" for k, v in self.jar.items()], caller=self.caller)
            self.take(got)
            where = got["Location"]
            if code != 302 or not where.startswith("/"):
                return code, body, got, where
            self.redirects += 1
            if self.redirects > most:
                raise AssertionError("a redirect storm")
            path = where

    def back(self, state, headers=LINKED, **sent):
        """GitHub sends the browser back."""
        code, body, got = self.wire.ask("GET", "/signin/callback?" + urllib.parse.urlencode({**sent, "state": state}), headers, [f"{k}={v}" for k, v in self.jar.items()], caller=self.caller)
        self.take(got)
        return code, body, got

    def post(self, path):
        code, body, got = self.wire.ask("POST", path, (), [f"{k}={v}" for k, v in self.jar.items()], caller=self.caller)
        self.take(got)
        return code, body, got


def state_of(location):
    return dict(urllib.parse.parse_qsl(location.partition("?")[2]))["state"]


class WhichVisits(Wire):
    """1. Only a person's own visit to the floor's page begins it."""

    def test_a_persons_own_visit_to_the_page_is_sent_on_with_the_one_fixed_word_try(self):
        for kind, headers in (("typed in", TYPED), ("a link from elsewhere", LINKED), ("sent by another website", SENT), ("from the floor's own page", OWN)):
            code, body, got = self.ask("GET", "/", headers, caller=f"203.0.113.{len(kind)}")
            self.assertEqual((code, got["Location"], body), (302, "/signin/auto", b""), kind)
            self.assertEqual(list(jar_of(got)), [MARK], kind)
            line = jar_of(got)[MARK]
            self.assertTrue(line.startswith(MARK + "=try;"), line)
            self.assertEqual(attributes(line), ["Path=/", "HttpOnly", "Secure", "SameSite=Lax", f"Max-Age={app.AUTO_TRY}"])
            self.assertEqual((got["Cache-Control"], got["Referrer-Policy"]), ("no-store", "no-referrer"))
        self.assertEqual(self.signins.pending, {})       # the page's address begins nothing: it only says "try"
        self.assertEqual(self.gh.asked, [])

    def test_the_question_after_the_page_is_not_looked_at_and_changes_nothing(self):
        code, _, got = self.ask("GET", "/?next=https://evil.example/&utm_source=chat", TYPED)
        self.assertEqual((code, got["Location"]), (302, "/signin/auto"))

    def test_every_other_visit_to_the_page_gets_the_page_as_it_always_did_with_nothing_written(self):
        for kind, headers in NOT_VISITS.items():
            for path in ("/", "/?x=1"):
                code, body, got = self.ask("GET", path, headers)
                self.assertEqual((code, body, got.get_all("Set-Cookie"), got["Location"]), (200, PAGE, None, None), kind)
        for path in ("/index.html", "/index.html?x=1"):  # the page's other address never begins anything
            code, body, got = self.ask("GET", path, TYPED)
            self.assertEqual((code, body, got.get_all("Set-Cookie")), (200, PAGE, None))
        self.assertEqual((self.signins.pending, self.gh.asked), ({}, []))

    def test_a_browser_that_brings_any_cookie_of_the_sign_ins_gets_the_page(self):
        for cookies in ([f"{SESSION}=somebody"], [f"{SESSION}="], [f"{ATTEMPT}=" + "x" * 43], *([f"{MARK}={word}"] for word in ("try", "rest", "in", "out", "", "nonsense")),
                        ["theme=dark", f"{MARK}=rest"], [f'odd="unreadable; {SESSION}=x']):
            code, body, got = self.ask("GET", "/", TYPED, cookies)
            self.assertEqual((code, body, got.get_all("Set-Cookie")), (200, PAGE, None), cookies)
        code, _, got = self.ask("GET", "/", TYPED, ["theme=dark", "factory_session=on-another-floor-of-this-machine"])
        self.assertEqual(code, 302)                      # (somebody else's cookies are nothing to it)

    def test_nothing_else_is_touched_the_api_the_fonts_health_and_the_two_old_addresses(self):
        for path in ("/healthz", "/fonts/InterVariable.woff2", "/api/v1/me", "/api/v1/projects", "/nothing"):
            plain = self.ask("GET", path)
            visited = self.ask("GET", path, TYPED)
            self.assertEqual((plain[0], plain[1]), (visited[0], visited[1]), path)
            self.assertNotIn(MARK, str(visited[2].get_all("Set-Cookie")), path)
        self.assertEqual(self.signins.pending, {})

    def test_the_next_step_begins_the_sign_in_exactly_as_the_button_does(self):
        browser = Browser(self)
        code, _, got, where = browser.go("/")
        self.assertEqual((code, browser.redirects), (302, 1))
        by_itself = urllib.parse.urlsplit(where)
        pressed = urllib.parse.urlsplit(self.ask("GET", "/signin/start", OWN, caller="203.0.113.99")[2]["Location"])
        self.assertEqual((by_itself.scheme, by_itself.netloc, by_itself.path), (pressed.scheme, pressed.netloc, pressed.path))
        self.assertEqual(where.split("?")[0], signin.AUTHORIZE)
        mine, theirs = dict(urllib.parse.parse_qsl(by_itself.query)), dict(urllib.parse.parse_qsl(pressed.query))
        self.assertEqual(sorted(mine), sorted(theirs))
        self.assertEqual({k: mine[k] for k in ("client_id", "redirect_uri", "code_challenge_method")}, {k: theirs[k] for k in ("client_id", "redirect_uri", "code_challenge_method")})
        attempt = jar_of(got)[ATTEMPT]
        self.assertEqual(attributes(attempt), ["Path=/", "HttpOnly", "Secure", "SameSite=Lax", f"Max-Age={app.ATTEMPT_SECONDS}"])
        self.assertEqual(attributes(jar_of(got)[MARK]), ["Path=/", "HttpOnly", "Secure", "SameSite=Lax", f"Max-Age={app.AUTO_REST}"])
        self.assertTrue(jar_of(got)[MARK].startswith(MARK + "=rest;"))
        self.assertEqual(len(self.signins.pending), 2)
        self.assertEqual(self.gh.asked, [])              # GitHub is asked nothing until the browser comes back

    def test_the_next_step_does_nothing_but_for_the_floors_own_step(self):
        for cookies in ((), (f"{MARK}=rest",), (f"{MARK}=in",), (f"{MARK}=out",), (f"{MARK}=nonsense",)):
            for headers in (TYPED, LINKED, ()):
                code, body, got = self.ask("GET", "/signin/auto", headers, cookies)
                self.assertEqual((code, body, got.get_all("Set-Cookie"), got["Location"]), (200, PAGE, None, None), (cookies, headers))
        for kind, headers in NOT_VISITS.items():         # "try", but not a person's own visit: the page, and "rest"
            code, body, got = self.ask("GET", "/signin/auto", headers, (f"{MARK}=try",))
            self.assertEqual((code, body, list(jar_of(got))), (200, PAGE, [MARK]), kind)
            self.assertTrue(jar_of(got)[MARK].startswith(MARK + "=rest;"))
        self.assertEqual(self.signins.pending, {})

    def test_from_another_website_too_since_that_is_how_people_arrive(self):
        browser = Browser(self)
        code, _, got, where = browser.go("/", LINKED)
        self.assertEqual(code, 302)
        self.assertTrue(where.startswith(signin.AUTHORIZE + "?"))


class NeverALoop(Wire):
    """2. After a refusal, a failure, a sign-out, or an attempt that never came back: the page with its button."""

    def assert_page(self, browser, headers=TYPED):
        code, body, got, where = browser.go("/", headers)
        self.assertEqual((code, body, where), (200, PAGE, None))
        return got

    def auto(self, browser, headers=LINKED):
        code, _, got, where = browser.go("/", headers)
        self.assertEqual(code, 302, "it should have begun by itself")
        self.assertTrue(where.startswith(signin.AUTHORIZE))
        return state_of(where)

    def test_signed_in_by_itself_the_browser_is_told_in_for_as_long_as_the_session(self):
        browser = Browser(self)
        state = self.auto(browser)
        self.gh.answers = [click.pair("A")]
        code, body, got = browser.back(state, code="the-code")
        self.assertEqual(code, 200)
        self.assertIn(b"Signed in", body)
        line = jar_of(got)[MARK]
        self.assertTrue(line.startswith(MARK + "=in;"))
        session = jar_of(got)[SESSION]
        self.assertIn(f"Max-Age={app.RENEWED_SECONDS}", attributes(line))
        self.assertEqual([a for a in attributes(session) if a.startswith("Max-Age")], [a for a in attributes(line) if a.startswith("Max-Age")])
        self.assert_page(browser, LINKED)                # a link from elsewhere brings no Strict session cookie; "in" (Lax) says not to begin again
        self.assertEqual(len(self.signins.signed), 1)

    def test_signing_out_is_out_and_the_button_still_signs_in_at_once(self):
        browser = Browser(self)
        state = self.auto(browser)
        self.gh.answers = [click.pair("A")]
        browser.back(state, code="the-code")
        code, _, got = browser.post("/api/v1/sign-out")
        self.assertEqual(code, 200)
        out = jar_of(got)[MARK]
        self.assertEqual((out.split(";")[0], attributes(out)), (MARK + "=out", ["Path=/", "HttpOnly", "Secure", "SameSite=Lax", f"Max-Age={app.AUTO_OUT}"]))
        self.assertNotIn(SESSION, browser.jar)
        for _ in range(3):
            self.assert_page(browser)
            self.assert_page(browser, LINKED)
        code, _, got, where = browser.go("/signin/start", OWN)      # the button
        self.assertEqual(code, 302)
        self.gh.answers = [click.pair("B")]
        code, _, got = browser.back(state_of(where), code="the-code")
        self.assertEqual(code, 200)
        self.assertEqual(browser.jar[MARK], "in")

    def refused(self, how, answers=(), status=403, **sent):
        self.callers_used = getattr(self, "callers_used", 0) + 1
        browser = Browser(self, caller=f"198.51.100.{self.callers_used}")      # (a fresh caller each time: the allowance is tested apart)
        state = self.auto(browser)
        self.gh.answers = list(answers)
        code, body, got = browser.back(state if how != "mismatch" else "not-the-state", **sent)
        self.assertEqual(code, status, body)
        self.assertEqual(browser.jar.get(MARK), "rest", how)
        self.assertIn(html_of(app.AUTO_SAID), body.decode(), how)
        self.assertIn(b'href="/signin/start">Try again</a>', body)
        for _ in range(3):                               # and the next visits are the page, by any way of arriving
            self.assert_page(browser)
            self.assert_page(browser, LINKED)
            self.assert_page(browser, SENT)
        return browser, body

    def test_after_every_way_a_sign_in_can_come_back_refused_or_failed_the_next_visit_is_the_page(self):
        self.refused("cancelled on GitHub", error="access_denied")
        self.refused("GitHub would not swap the code", code="the-code")
        self.refused("GitHub could not be asked", [OSError("unreachable")], 503, code="the-code")
        self.standings["R"] = "read"
        _, body = self.refused("not open to you", [click.pair("R")], code="the-code")
        self.assertIn(b"GitHub knows you as @person-R, but does not say you may work on this project", body)
        self.refused("mismatch", status=400, code="the-code")
        self.signins.standing = lambda mine: (_ for _ in ()).throw(OSError("no answer"))
        self.refused("GitHub would not say", [click.pair("U")], 503, code="the-code")

    def test_an_attempt_that_never_came_back_and_a_browser_with_no_way_back_get_the_page(self):
        browser = Browser(self)
        self.auto(browser)
        self.assertEqual(set(browser.jar), {MARK, ATTEMPT})
        self.assert_page(browser)
        self.now[0] += app.ATTEMPT_SECONDS + 1           # the attempt has long gone: the mark still says to rest
        del browser.jar[ATTEMPT]                         # (as the browser lets go of it after ten minutes)
        self.assert_page(browser)
        code, body, got = browser.back("whatever", code="c")      # coming back with nothing begun: the page in words, and "rest"
        self.assertEqual((code, browser.jar.get(MARK)), (400, "rest"))
        self.assertIn(html_of(app.AUTO_SAID), body.decode())

    def test_the_house_full_too_many_sign_ins_and_a_fault_at_the_button_each_say_rest(self):
        self.signins.signed = {f"session-{n}": {"projects": click.Person("x"), "until": 10.0 ** 9} for n in range(app.MAX_SESSIONS)}
        code, body, got = self.ask("GET", "/signin/start", OWN)
        self.assertEqual(code, 503)
        self.assertTrue(jar_of(got)[MARK].startswith(MARK + "=rest;"))
        self.signins.signed = {}
        for n in range(5):
            self.ask("GET", "/signin/start", OWN, caller="203.0.113.200")
        code, _, got = self.ask("GET", "/signin/start", OWN, caller="203.0.113.200")
        self.assertEqual(code, 429)
        self.assertTrue(jar_of(got)[MARK].startswith(MARK + "=rest;"))
        with mock.patch.object(self.signins, "start", side_effect=RuntimeError("went wrong")):
            code, _, got = self.ask("GET", "/signin/start", OWN, caller="203.0.113.201")
        self.assertEqual(code, 503)
        self.assertTrue(jar_of(got)[MARK].startswith(MARK + "=rest;"))
        code, _, got = self.ask("GET", "/signin/start", LINKED, caller="203.0.113.202")      # refused for coming from another website: nothing said about waiting
        self.assertEqual((code, got.get_all("Set-Cookie")), (403, None))

    def test_a_browser_that_keeps_no_cookies_gets_the_page_after_one_step_and_never_a_storm(self):
        browser = Browser(self, keeps=False)
        for _ in range(5):
            browser.redirects = 0
            code, body, got, where = browser.go("/", most=1)
            self.assertEqual((code, body, where, browser.redirects), (200, PAGE, None, 1))
        self.assertEqual((self.signins.pending, self.gh.asked), ({}, []))

    def test_the_button_always_still_signs_in_whatever_the_mark_says(self):
        for word in ("try", "rest", "in", "out"):
            browser = Browser(self, caller=f"198.51.100.{len(word)}")
            browser.jar[MARK] = word
            code, _, got, where = browser.go("/signin/start", OWN)
            self.assertEqual(code, 302, word)
            self.gh.answers = [click.pair(word[0].upper())]
            self.assertEqual(browser.back(state_of(where), code="the-code")[0], 200, word)
            self.assertIn(SESSION, browser.jar)


def html_of(words):
    import html                                          # noqa: PLC0415
    return html.escape(words, quote=True)


class ForcedVisits(Wire):
    """3. Any website can send a visitor's window here. What that can and cannot do."""

    def test_nobody_is_signed_in_as_somebody_else_the_state_and_the_puzzle_are_as_ever(self):
        victim, attacker = Browser(self, caller="203.0.113.10"), Browser(self, caller="198.51.100.66")
        code, _, _, where = victim.go("/", SENT)
        theirs = attacker.go("/", TYPED)[3]
        self.gh.answers = [click.pair("X")]
        code, body, got = victim.back(state_of(theirs), code="the-attackers-code")      # the attacker's state, with the victim's browser
        self.assertEqual((code, got.get_all("Set-Cookie")), (400, [f"{MARK}=rest; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age={app.AUTO_REST}"]))
        self.assertEqual((self.signins.signed, self.gh.asked), ({}, []))      # nothing swapped, nobody signed in
        held = victim.jar[ATTEMPT]
        self.assertNotIn(state_of(where), held)                               # the cookie names the attempt, never its state
        self.assertNotIn(self.signins.pending[held]["verifier"], where)        # the verifier stays here
        self.assertEqual(code, 400)

    def test_a_live_session_is_never_ended_by_a_visit(self):
        browser = Browser(self)
        code, _, _, where = browser.go("/signin/start", OWN)
        self.gh.answers = [click.pair("A")]
        browser.back(state_of(where), code="the-code")
        sid = browser.jar[SESSION]
        kept = dict(self.signins.signed)
        visits = [("/", h) for h in (TYPED, LINKED, SENT, OWN)] + [("/signin/auto", h) for h in (TYPED, LINKED, SENT)]
        for path, headers in visits:
            for cookies in ([f"{SESSION}={sid}"], [f"{SESSION}={sid}", f"{MARK}=try"], [f"{MARK}=in"], [f"{MARK}=try", f"{SESSION}={sid}", f"{MARK}=in"]):
                code, body, got = self.ask("GET", path, headers, cookies)
                self.assertEqual((code, body), (200, PAGE), (path, cookies))
                self.assertNotIn(SESSION, jar_of(got))                    # never taken away
        self.assertEqual(self.signins.signed, kept)
        self.assertEqual(self.ask("GET", "/api/v1/projects/example/shop/state", (), [f"{SESSION}={sid}"])[0], 200)

    def test_an_attempt_under_way_in_another_tab_is_not_clobbered(self):
        browser = Browser(self)
        code, _, _, where = browser.go("/", TYPED)
        held, state = browser.jar[ATTEMPT], state_of(where)
        for headers in (TYPED, LINKED, SENT, OWN):       # another tab, another visit, another website's
            self.assertEqual(browser.go("/", headers)[0], 200)
            code, body, got = self.ask("GET", "/signin/auto", headers, [f"{MARK}=try", f"{ATTEMPT}={held}"])
            self.assertEqual((code, ATTEMPT in jar_of(got)), (200, False))
        self.assertEqual(list(self.signins.pending), [held])
        self.gh.answers = [click.pair("A")]
        self.assertEqual(browser.back(state, code="the-code")[0], 200)     # the first tab comes back, signed in

    def test_one_caller_has_its_own_small_allowance_and_then_the_page_not_a_refusal(self):
        begun = 0
        for n in range(6):                               # fresh browsers (cookies cleared) from one address
            code, body, got, where = Browser(self).go("/", SENT)
            begun += code == 302
            if code != 302:
                self.assertEqual((code, body), (200, PAGE))
        self.assertEqual(begun, app.AUTO_MOST)
        self.assertEqual(len(self.signins.pending), app.AUTO_MOST)
        # ...counted within the caller's allowance for every sign-in begun: five, of which two are gone
        presses = [self.ask("GET", "/signin/start", OWN)[0] for _ in range(5)]
        self.assertEqual(presses, [302, 302, 302, 429, 429])

    def test_a_caller_that_has_used_its_allowance_by_the_button_gets_the_page(self):
        for _ in range(5):
            self.ask("GET", "/signin/start", OWN)
        code, body, got, where = Browser(self).go("/", TYPED)
        self.assertEqual((code, body), (200, PAGE))
        self.assertEqual(len(self.signins.pending), 5)

    def test_a_crowd_of_forced_visits_cannot_fill_the_house_or_put_anybody_out(self):
        self.signins.pending = {f"old-{n}": {"web": True, "began": 0.0, "until": 10.0 ** 9, "state": "s", "verifier": "v"} for n in range(app.AUTO_HOUSE - 1)}
        many = app.Callers(most=10 ** 6, seconds=600, clock=lambda: 0.0)
        self.callers.allow = many.allow
        self.auto_callers.allow = many.allow
        codes = [Browser(self, caller=f"10.9.{n // 250}.{n % 250}").go("/", SENT)[0] for n in range(5)]
        self.assertEqual(codes, [302, 200, 200, 200, 200])
        self.assertEqual(len(self.signins.pending), app.AUTO_HOUSE)      # every stale attempt is still there: none was put out for these
        self.assertTrue(all(name in self.signins.pending for name in (f"old-{n}" for n in range(app.AUTO_HOUSE - 1))))
        self.assertEqual(self.ask("GET", "/signin/start", OWN)[0], 302)   # the button still has its places (and puts a stale one out when it must)


class ThePageSays(Wire):
    """4 and 5. What the pages say, and the project a link asked for."""

    def test_the_page_that_says_signed_in_keeps_the_asked_for_project_by_the_floors_own_rule(self):
        page = pathlib.Path(app.PAGE).read_text()
        floor = re.search(r"const FLOOR = /(.*)/;", page).group(1)
        kept = re.search(r"if \(/(.*)/\.test\(asked\)\)", app.KEEP_FLOOR).group(1)
        self.assertEqual(kept, floor)                    # the very rule the floor's page has for its address
        self.assertEqual(floor.replace("\\/", "/"), "^" + app.PROJECT.pattern + "$")
        self.assertIn('localStorage.setItem("factory.floor", asked)', app.KEEP_FLOOR)
        self.assertIn('const recall = () => { try { return localStorage.getItem("factory.floor")', page)      # what the floor's page opens when the address names none
        browser = Browser(self)
        code, _, _, where = browser.go("/", LINKED)
        self.gh.answers = [click.pair("A")]
        code, body, got = browser.back(state_of(where), code="the-code")
        text = body.decode()
        # (0.139.0) its script is a file of the server's: it keeps the project first, then goes where the page says.
        self.assertIn('<main data-go="/" data-keep="1">', text)
        self.assertIn(f'<script src="{app.SAID_JS_AT}"></script>', text)
        self.assertIn("{ " + app.KEEP_FLOOR + "} location.replace(go);", app.SAID_JS)
        self.assertIn('<meta http-equiv="refresh" content="0;url=/">', text)      # where it goes is "/", and only "/"
        self.assertEqual(app.SAID_JS.count("location.replace("), 1)
        self.assertNotIn("location.replace(", text)

    def test_a_refusal_goes_nowhere_by_itself_and_keeps_nothing(self):
        browser = Browser(self)
        code, _, _, where = browser.go("/", LINKED)
        code, body, got = browser.back(state_of(where), error="access_denied")
        self.assertNotIn(b"<script", body)
        self.assertNotIn(b"localStorage", body)
        self.assertIn(b"The sign-in was cancelled or refused on GitHub.", body)
        self.assertIn(html_of(app.AUTO_SAID).encode(), body)

    def test_what_comes_back_from_the_address_is_never_put_in_a_page_or_a_header(self):
        nasty = "<script>alert(1)</script>\"'><img src=x onerror=alert(1)>"
        for path in (f"/?{urllib.parse.urlencode({'x': nasty})}", f"/signin/auto?{urllib.parse.urlencode({'next': 'https://evil.example/' + nasty})}"):
            for cookies in ((), (f"{MARK}=try",)):
                code, body, got = self.ask("GET", path, TYPED, cookies)
                for bad in ("<script>alert", "onerror", "evil.example"):
                    self.assertNotIn(bad, body.decode() + str(got))
                if code == 302 and path.startswith("/?"):
                    self.assertEqual(got["Location"], "/signin/auto")
                if code == 302 and path.startswith("/signin/auto"):
                    self.assertTrue(got["Location"].startswith(signin.AUTHORIZE + "?client_id=Iv1.client&redirect_uri=https%3A%2F%2F" + NAME + "%2Fsignin%2Fcallback&state="))

    def test_headers_are_the_floors_own_on_every_new_answer(self):
        csp = self.ask("GET", "/index.html")[2]["Content-Security-Policy"]
        for answer in (self.ask("GET", "/", TYPED), self.ask("GET", "/signin/auto", TYPED, [f"{MARK}=try"]), self.ask("GET", "/signin/auto", TYPED)):
            code, _, got = answer
            self.assertEqual((got["Content-Security-Policy"], got["Cache-Control"], got["X-Content-Type-Options"], got["Strict-Transport-Security"]),
                             (csp, "no-store", "nosniff", "max-age=31536000"))

    def test_nothing_is_printed_and_no_secret_leaves(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            browser = Browser(self)
            code, _, _, where = browser.go("/", LINKED)
            self.gh.answers = [click.pair("A")]
            browser.back(state_of(where), code="the-code")
            browser.post("/api/v1/sign-out")
            browser.go("/")
            Browser(self, caller="198.51.100.1").go("/signin/auto")
        self.assertEqual(out.getvalue() + err.getvalue(), "")
        everything = "\n".join(self.seen)
        for mark in (click.SECRET_MARK, click.TOKEN_MARK, click.REFRESH_MARK, "the-code"):
            self.assertNotIn(mark, everything)


class SignedInBefore(Wire):
    """A sign-in made before the setting was on has no "in": the first /me tells the browser."""

    def test_me_tells_a_browser_signed_in_that_it_is_in_once(self):
        self.server.shutdown()
        self.auto = False
        self.serve()
        browser = Browser(self)
        code, _, _, where = browser.go("/signin/start", OWN)
        self.gh.answers = [click.pair("A")]
        browser.back(state_of(where), code="the-code")
        self.assertNotIn(MARK, browser.jar)
        self.server.shutdown()
        self.auto = True
        self.serve()
        code, _, got = browser.wire.ask("GET", "/api/v1/me", (), [f"{k}={v}" for k, v in browser.jar.items()])
        browser.take(got)
        self.assertEqual((code, browser.jar.get(MARK)), (200, "in"))
        self.assertIn(f"Max-Age={app.RENEWED_SECONDS}", attributes(jar_of(got)[MARK]))
        code, _, got = browser.wire.ask("GET", "/api/v1/me", (), [f"{k}={v}" for k, v in browser.jar.items()])
        self.assertIsNone(got.get_all("Set-Cookie"))     # told once
        code, _, got = self.ask("GET", "/api/v1/me")     # nobody signed in: nothing said
        self.assertIsNone(got.get_all("Set-Cookie"))


class OnlyOnOneClick(unittest.TestCase):
    def test_the_handler_refuses_it_where_there_is_no_one_click(self):
        signins = app.SignIns("Iv1.client", "example/shop", make=click.Person, let_in="write", standing=lambda mine: "write")
        with self.assertRaises(ValueError):
            app.handler(None, PAGE, signins, app.Site("https://" + NAME), auto=True)
        clicking = app.SignIns("Iv1.client", "example/shop", make=click.Person, secret=click.SECRET_MARK, address="https://" + NAME)
        with self.assertRaises(ValueError):
            app.handler(None, PAGE, clicking, app.Site(), auto=True)      # on your own machine
        with self.assertRaises(ValueError):
            app.handler(None, PAGE, None, auto=True)


class Starting(unittest.TestCase):
    """The setting, as the server is started: on, off, or refused in words."""

    HOSTED = click.Starting.HOSTED

    def run_main(self, *argv, env=None):
        return click.Starting.run_main(self, *argv, env=env)

    def test_on_is_taken_only_with_one_click_hosted(self):
        code, said, made, _ = self.run_main(*self.HOSTED, env={"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK, "FACTORY_SIGN_IN_AUTO": "on"})
        self.assertEqual(len(made), 1)                   # it got as far as making the sign-ins
        code, said, made, _ = self.run_main(*self.HOSTED, "--sign-in-auto", "on", env={"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK})
        self.assertEqual(len(made), 1)
        for env, argv in (({}, self.HOSTED), ({"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK}, ("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--no-open")),
                          ({}, ("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--no-open")), ({}, ("--repo", "example/shop", "--no-open"))):
            code, said, made, _ = self.run_main(*argv, env={**env, "FACTORY_SIGN_IN_AUTO": "on"})
            self.assertEqual((code, made), (2, []), argv)
            self.assertIn("is only for a hosted floor that signs people in with one click", said)
            self.assertIn("Nothing was started.", said)
            self.assertNotIn(click.SECRET_MARK, said)

    def test_anything_but_on_or_off_is_refused_and_off_is_as_without(self):
        for bad in ("yes", "1", "ON", "true", " on"):
            code, said, made, _ = self.run_main(*self.HOSTED, env={"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK, "FACTORY_SIGN_IN_AUTO": bad})
            self.assertEqual((code, made), (2, []), bad)
            self.assertIn("--sign-in-auto (or FACTORY_SIGN_IN_AUTO) is `on` or `off`. Nothing was started.", said)
        for env in ({"FACTORY_SIGN_IN_AUTO": "off"}, {"FACTORY_SIGN_IN_AUTO": ""}, {}):
            code, said, made, _ = self.run_main("--repo", "example/shop", "--sign-in", "Iv1.abcdef0123456789", "--no-open", env=env)
            self.assertEqual(len(made), 1, env)          # off is no setting at all: a floor of any kind starts as before

    def built(self, env):
        with mock.patch.dict(os.environ, env, clear=True):
            return app.build(list(self.HOSTED))

    def test_the_handler_is_made_with_it_on_and_exactly_as_before_without(self):
        seen = []
        real = app.handler

        def handler(*a, **k):
            seen.append(k)
            return real(*a, **k)
        with mock.patch.object(app, "handler", handler):
            on = self.built({"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK, "FACTORY_SIGN_IN_AUTO": "on"})
            on.handler()
            off = self.built({"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK, "FACTORY_SIGN_IN_AUTO": "off"})
            off.handler()
            plain = self.built({"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK})
            plain.handler()
        self.assertEqual((on.auto, off.auto, plain.auto), (True, False, False))
        self.assertEqual(seen[0], {"auto": True})
        self.assertEqual(seen[1], {})                    # not even auto=False: made exactly as 0.102.0 made it
        self.assertEqual(seen[2], {})

    def test_the_start_says_so(self):
        class Server:
            def __init__(self, *a):
                pass

            def serve_forever(self):
                raise KeyboardInterrupt

            def server_close(self):
                pass
        for env, words in (({"FACTORY_SIGN_IN_AUTO": "on"}, True), ({}, False)):
            said = io.StringIO()
            made = self.built({"FACTORY_SIGN_IN_SECRET": click.SECRET_MARK, **env})
            with mock.patch.object(app, "build", lambda argv=None: made), mock.patch.object(app.http.server, "ThreadingHTTPServer", Server), \
                    mock.patch.object(app.signal, "signal", lambda *a: None), contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
                app.main([])
            self.assertEqual("is taken to GitHub to sign in by itself (--sign-in-auto on)" in said.getvalue(), words)
            self.assertNotIn(click.SECRET_MARK, said.getvalue())


class SameOnLambda(same.Same):
    """6. The same answers on the always-on server and on Lambda (five ways: tests/test_on_lambda_same.py), with
    the setting on: one click in memory, copies sharing a store, and a floor serving the records in its store."""

    def memory(self, proxied):
        gh, standings = click.GitHub(), {"B": "read"}
        signins = app.SignIns("Iv1.client", "example/shop", opener=gh, clock=lambda: 1000.0, make=click.Person, let_in="write", standing=lambda mine: standings.get(mine.token[-1], "write"),
                              secret=click.SECRET_MARK, address=same.SERVER)
        return app.handler(None, PAGE, signins, app.Site(same.SERVER), app.Callers(most=6, seconds=600, clock=lambda: 0.0), proxied=proxied, auto=True), gh

    @staticmethod
    def follow(ask, path, headers, jar):
        found = ask("GET", path, headers, cookies=tuple(f"{k}={v}" for k, v in jar.items()))
        for line in found[2]:
            name, _, rest = line.partition("=")
            if "Max-Age=0" in line.split("; "):
                jar.pop(name, None)
            else:
                jar[name] = rest.split(";", 1)[0]
        return found

    def conversation(self, ask, world, answer=None):
        own = (*same.JSON, ("Origin", same.SERVER))
        jar = {}
        ask("GET", "/", ())                              # no Sec-Fetch headers: the page
        ask("GET", "/", (*TYPED, ("Sec-Purpose", "prefetch")))
        self.follow(ask, "/", LINKED, jar)               # sent on, "try"
        found = self.follow(ask, "/signin/auto", LINKED, jar)      # off to GitHub, "rest"
        state = dict(urllib.parse.parse_qsl(dict(found[1])["location"].partition("?")[2]))["state"]
        self.follow(ask, "/", LINKED, jar)               # the page: an attempt is under way, and the mark says rest
        if answer:
            answer(world)
        found = self.follow(ask, "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), LINKED, jar)
        self.follow(ask, "/", LINKED, jar)               # the page: signed in ("in"), or refused ("rest")
        self.follow(ask, "/", TYPED, jar)
        if any(name.endswith("factory_session") for name in jar):
            self.follow(ask, "/api/v1/me", (), jar)
            ask("POST", "/api/v1/sign-out", own, cookies=tuple(f"{k}={v}" for k, v in jar.items()))
        ask("GET", "/signin/auto", TYPED)                # no "try": the page
        jar.clear()
        self.follow(ask, "/", SENT, jar)
        return jar

    def test_one_click_in_memory(self):
        first, asked = self.held(self.memory, lambda ask, gh: self.conversation(ask, gh, lambda gh: setattr(gh, "answers", [click.pair("A")])), hosted=True)
        self.assertEqual(self.statuses(first), [200, 200, 302, 302, 200, 200, 200, 200, 200, 200, 200, 302])
        self.assertIn(f"{MARK}=in", " ".join(first[5][2]))

    def shared_world(self, proxied):
        world = rooms.World(self, copies=1)
        self.stack.callback(self.doCleanups)
        one = world.copies[0]
        return app.handler(None, PAGE, one.signins, app.Site(same.SERVER), one.callers, proxied=proxied, auto=True,
                           auto_callers=shared.Callers(one.store, most=app.AUTO_MOST, kind="auto-caller/")), world

    def test_copies_sharing_a_store(self):
        first, asked = self.held(self.shared_world, lambda ask, world: self.conversation(ask, world), hosted=True)
        self.assertEqual(self.statuses(first), [200, 200, 302, 302, 200, 200, 200, 200, 200, 200, 200, 302])

    def test_a_listed_floor_and_somebody_none_of_whose_projects_is_served(self):
        def make(proxied):
            made = {}
            real = app.handler

            def told(*a, **k):
                return real(*a, **k, auto=True)
            with mock.patch.object(app, "handler", told):
                handler, world = same.HostedListed.make(self, proxied)
            world.listed.reachable = ["example/mine"]     # none of theirs is served here
            return handler, world
        first, asked = self.held(make, lambda ask, world: self.conversation(ask, world), hosted=True)
        statuses = self.statuses(first)
        self.assertEqual(statuses, [200, 200, 302, 302, 200, 403, 200, 200, 200, 302])
        self.assertIn(b"None of the projects you can reach on GitHub is served by this floor, so it is not open to you.", first[5][3])
        self.assertIn(html_of(app.AUTO_SAID).encode(), first[5][3])
        self.assertTrue(any(line.startswith(f"{MARK}=rest;") for line in first[5][2]))
        self.assertEqual((first[6][3], first[7][3]), (same.SERVED, same.SERVED))       # and then NOT bounced again: the page, by a link and typed in


class SeveralCopies(unittest.TestCase):
    """6. Copies sharing a store: begun on one, back on another; the allowance counted once for all."""

    def setUp(self):
        self.world = rooms.World(self, copies=2)
        self.servers = []
        for one in self.world.copies:
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, PAGE, one.signins, app.Site(same.SERVER), one.callers, auto=True,
                                                                                    auto_callers=shared.Callers(one.store, most=app.AUTO_MOST, clock=lambda: self.world.now[0], kind="auto-caller/")))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            self.servers.append(server.server_address[1])

    def ask(self, copy, path, headers=TYPED, cookies=(), caller="203.0.113.9"):
        conn = http.client.HTTPConnection("127.0.0.1", self.servers[copy], timeout=5)
        conn.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
        for name, value in (("Host", NAME), ("X-Forwarded-For", caller), *headers, *((("Cookie", "; ".join(cookies)),) if cookies else ())):
            conn.putheader(name, value)
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, body, resp.msg

    def test_begun_on_one_copy_finished_on_the_other_and_counted_once(self):
        code, _, got = self.ask(0, "/")
        code, _, got = self.ask(1, "/signin/auto", cookies=(f"{MARK}=try",))
        self.assertEqual(code, 302)
        attempt = jar_of(got)[ATTEMPT].split(";")[0]
        state = state_of(got["Location"])
        code, body, got = self.ask(0, "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), LINKED, (attempt, f"{MARK}=rest"))
        self.assertEqual(code, 200, body)
        self.assertTrue(jar_of(got)[MARK].startswith(MARK + "=in;"))
        self.assertEqual(self.ask(1, "/signin/auto", cookies=(f"{MARK}=try",))[0], 302)      # the second of two for this caller, on the other copy
        self.assertEqual(self.ask(0, "/signin/auto", cookies=(f"{MARK}=try",))[0], 200)      # and no third, on either
        self.assertEqual(self.ask(1, "/signin/auto", cookies=(f"{MARK}=try",))[0], 200)
        self.assertEqual(self.ask(1, "/signin/auto", cookies=(f"{MARK}=try",), caller="198.51.100.7")[0], 302)

    def test_the_house_is_counted_once_too_and_nobody_is_put_out(self):
        store = self.world.copies[0].store
        house = {"p": {f"old{n}": [0, 10 ** 10] for n in range(app.AUTO_HOUSE)}, "s": {}}
        store.put("house", house)
        self.assertEqual(self.ask(1, "/signin/auto", cookies=(f"{MARK}=try",))[0], 200)
        self.assertEqual(len(json.loads(json.dumps(store.get("house").value))["p"]), app.AUTO_HOUSE)
        self.assertEqual(self.ask(0, "/signin/start", (("Sec-Fetch-Site", "same-origin"),))[0], 302)      # the button still has its places


class LambdaSays(unittest.TestCase):
    def test_a_copy_on_lambda_says_it_begins_the_sign_in_by_itself(self):
        said = []
        copy = on_lambda.Copy(environ={}, say=said.append)
        made = type("Made", (app.Built,), {})
        built = made(None, app.Site(same.SERVER), ["example/shop"], True, True, lambda: (object, None), auto=True)
        copy.environ, copy.build = {"FACTORY_HOSTED": same.SERVER, "FACTORY_STORE": "dynamodb://t"}, lambda *a, **k: built
        with mock.patch.object(on_lambda, "in_process", lambda handler: handler):
            self.assertTrue(copy.ready())
        self.assertIn("(one click, begun by itself when somebody arrives with no sign-in)", said[-1])


if __name__ == "__main__":
    unittest.main()
