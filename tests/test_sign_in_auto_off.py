"""With the setting off, nothing changes: every answer on every route is byte for byte what version 0.102.0 gave.

FACTORY_SIGN_IN_AUTO (docs/APP.md, "Signing in by itself") is off unless an operator turns it on. This file holds
conversations that touch every route the setting touches (and its neighbours), with every kind of visit it looks
at (a person's own visit, another website's, a prefetch, a script's fetch, none of the browser's Sec-Fetch headers)
and every cookie it reads or writes, on each kind of floor: one click in one copy's memory, one click with a store
the copies share, a floor serving the records in its store, a hosted floor that signs people in by code, and the
app on your own machine. Each is held the five ways tests/test_on_lambda_same.py holds a conversation (so the
Lambda copy is compared too), and each answer (its status, every header but the three that belong to whoever holds
the connection, every cookie, and the body) is compared with what 0.102.0 answered, kept as a SHA-256 for each in
tests/fixtures/sign_in_auto_off.json. That file was made by running these very conversations against 0.102.0. (The
version `/me` says, the one thing every release changes, is set aside: `digest`.)

Held twice: with the handler as every floor without the setting makes it, and with the setting said `off` in
words (`auto=False`).

NARROWED on 10 Dec 2026, on Edd Dawson's word ("Yes, change the test"), for 0.103.1, which changed the page itself
(Transit the default look, and its wording). For `GET /` and `GET /index.html` (any query string), and for those
alone, an answer whose body is exactly the page the current code serves with the setting off (`same.PAGE`, which is
`themes.page_for(app.PAGE, themes.DEFAULT)`) has that body set aside, and 0.102.0's page put in its place
(tests/fixtures/app_page_0_102_0.html, the page of 0.102.0 byte for byte, its SHA-256 pinned below) before the
answer is digested. So the page's body is compared with the current page, not with 0.102.0's; everything else of
those answers (status, every header, every cookie) is still compared with the fixture, and every other answer,
body included, is still compared with the fixture byte for byte, exactly as before. Separately, every 200 answer
to those two routes must be the page its world was given, byte for byte (the current page, or the stand-in some
worlds are made with, whose answers stay pinned whole): with the setting off nothing is added to it. The fixture
was not made again and no case was dropped: the number of answers whose page was set aside is pinned (PAGE_ANSWERS).

NARROWED AGAIN on 30 Dec 2026, on Edd Dawson's word ("If you think you need to do it, you need to do it"), for
0.141.0, which makes every page strict (tests/test_strict_pages.py): no inline script or style, and a policy without
'unsafe-inline'. Exactly three things are allowed, and nothing else:
(a) a Content-Security-Policy header equal to the strict policy written out here (STRICT_WRITTEN: not the app's
    constant, so that weakening the constant fails here) is digested as 0.102.0's own policy (THEN_POLICY), and every
    other header is still compared;
(b) the page set aside on the page routes is looked for as it is now served (app.as_files of the page, its scripts and
    styles as files), and PAGE_ANSWERS stays 616;
(c) the body of a sign-in page that is exactly what app.said_page makes now, for its title, words, ways and where it
    goes, is digested as what 0.102.0's said_page made for the same (THEN_SAID_PAGE and then_said, kept here, copied
    from 0.102.0), and the number of answers so set aside is pinned (SAID_ANSWERS, 15). So that (c) cannot let the
    sign-in page's own fixed parts change unseen, the present template, its style file, its script and the function that
    puts them together (said_page) are pinned by their digests (SAID_PINNED): a change to any of them fails here until somebody has looked at it and pinned it again.
Every status, every cookie, every other header and every other body is still compared byte for byte with the
fixture, which was not made again."""
import html as html_text
import hashlib
import inspect
import json
import pathlib
import re
import sys
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_on_lambda_same as same  # noqa: E402
import test_one_click as click  # noqa: E402
from factory import __version__, app, themes  # noqa: E402

KEPT = pathlib.Path(__file__).with_name("fixtures") / "sign_in_auto_off.json"
THEN_PAGE = KEPT.with_name("app_page_0_102_0.html")             # the page 0.102.0 served, byte for byte (narrowed 10 Dec 2026: see above)
THEN_PAGE_SHA256 = "31537cbc1c76c2ac642c7685fe2d21b02f5b4b3fe90fffa9efc7711e4dcd21b7"
PAGE_ROUTES = ("/", "/index.html")
SERVED = app.as_files(same.PAGE)[0]                             # (30 Dec 2026, (b)) the page as it is now served: its scripts and styles as files
STAND_IN = b"<p>the page</p>"                                   # the page some worlds are made with (tests/test_on_lambda_same.py): never set aside
PAGE_ANSWERS = 616                                               # answers, of every conversation together, whose body is the page
SAID_ANSWERS = 15                                                # (30 Dec 2026, (c)) answers whose body is a sign-in page, set aside
STRICT_WRITTEN = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src data:; font-src 'self'; "
                  "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")      # (30 Dec 2026, (a)) the strict policy, as Edd was told it
SAID_PINNED = {"said_page": "30094d28407a9a649faf7fc62f537fd9f3550f77694b71a5ffe145835edfb323", "SAID_PAGE": "de99cbbca54d1504f53282596d4f2549710b01ab89f45a3a0e6f45be6aab68a3", "SAID_CSS": "59a376fb1d6c3849fd425f214ccdb4acdf0191deba0228b7e1bff3442dac7125", "SAID_JS": "93c62f8f19410f3f79c0359cc99533ed569b231776af850eddceb3f8e1eee1d0"}      # (30 Dec 2026, (c)) the sign-in page's template, style and script now
THEN_POLICY = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src data:; font-src 'self'; "
               "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")          # (30 Dec 2026, (a)) 0.102.0's policy, as it sent it
# (30 Dec 2026, (c)) 0.102.0's sign-in page, as it made it: its template and its function, copied from factory/app.py of 0.102.0.
THEN_SAID_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">{go}
<title>{title}</title>
<style>
  :root {{ --floor: #efece3; --card: #fffdf8; --ink: #23211d; --soft: #6a655a; --rule: #d6d0c0; --accent: #1f4e79; color-scheme: light; }}
  @media (prefers-color-scheme: dark) {{ :root {{ --floor: #17181c; --card: #1f2127; --ink: #ecebe6; --soft: #a19f97; --rule: #353842; --accent: #8fbce6; color-scheme: dark; }} }}
  body {{ margin: 0; background: var(--floor); color: var(--ink); font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }}
  main {{ max-width: 560px; margin: 64px auto; padding: 24px 28px; background: var(--card); border: 1px solid var(--rule); border-radius: 12px; }}
  h1 {{ font-size: 19px; margin: 0 0 10px; }} p {{ margin: 0 0 12px; }} a {{ color: var(--accent); }}
  a.go {{ display: inline-block; margin-right: 14px; padding: 8px 16px; border: 1px solid var(--rule); border-radius: 6px; color: var(--ink); text-decoration: none; }}
  a.go:hover {{ border-color: var(--soft); }}
</style></head>
<body><main><h1>{title}</h1>
{words}
<p>{ways}</p>
</main>{script}</body></html>
"""


def then_said(title, words, ways, go=""):
    """0.102.0's said_page, for the same title, words, ways and where it goes (0.102.0 had no keep_floor)."""
    text = lambda t: html_text.escape(str(t), quote=True)      # noqa: E731
    return THEN_SAID_PAGE.format(title=text(title), words="\n".join(f"<p>{text(w)}</p>" for w in words),
                                 ways=" ".join(f'<a class="go" href="{text(to)}">{text(label)}</a>' for to, label in ways),
                                 go=f'\n<meta http-equiv="refresh" content="0;url={text(go)}">' if go else "",
                                 script=f"<script>location.replace({json.dumps(go)});</script>" if go else "").encode("utf-8")


def said_now(body: bytes):
    """(title, words, ways, go) where `body` is exactly what app.said_page makes now for them (with no keep_floor,
    which a floor without the setting never asks for), and None for any other body."""
    try:
        page = body.decode("utf-8")
    except UnicodeDecodeError:
        return None
    found = re.fullmatch(r'(?s)<!doctype html>\n<html lang="en"><head>.*?<title>(.*?)</title>.*?<main(?: data-go="([^"]*)")?><h1>.*?</h1>\n(.*)\n<p>((?:(?!</p>).)*)</p>\n</main>.*', page)
    if not found:
        return None
    title, go, words, ways = found.groups()
    words = [html_text.unescape(w) for w in re.findall(r"<p>(.*?)</p>", words)]
    ways = tuple((html_text.unescape(to), html_text.unescape(label)) for to, label in re.findall(r'<a class="go" href="([^"]*)">(.*?)</a>', ways))
    told = (html_text.unescape(title), words, ways, html_text.unescape(go or ""))
    return told if app.said_page(told[0], told[1], told[2], told[3]) == body else None

NAV = (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "none"), ("Sec-Fetch-User", "?1"))
VISITS = {
    "none": (),                                                      # a robot, a link previewer, an old browser: no Sec-Fetch headers
    "typed": NAV,                                                    # a person's own visit, typed in
    "linked": (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "cross-site"), ("Sec-Fetch-User", "?1")),
    "sent": (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "cross-site")),      # another website's script
    "own": (("Sec-Fetch-Dest", "document"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "same-origin")),
    "prefetch": (*NAV, ("Sec-Purpose", "prefetch")),
    "prerender": (*NAV, ("Sec-Purpose", "prefetch;prerender")),
    "purpose": (*NAV, ("Purpose", "prefetch")),
    "framed": (("Sec-Fetch-Dest", "iframe"), ("Sec-Fetch-Mode", "navigate"), ("Sec-Fetch-Site", "cross-site")),
    "fetched": (("Sec-Fetch-Dest", "empty"), ("Sec-Fetch-Mode", "cors"), ("Sec-Fetch-Site", "cross-site")),
    "twice": (*NAV, ("Sec-Fetch-Dest", "document")),
}
MARKS = ((), ("__Host-factory_auto=try",), ("__Host-factory_auto=rest",), ("__Host-factory_auto=in",), ("__Host-factory_auto=out",), ("__Host-factory_signin=" + "x" * 43,))
PATHS = ("/", "/index.html", "/?utm_source=chat", "/signin/auto", "/signin/auto?next=%2F%2Fevil.example", "/healthz", "/fonts/InterVariable.woff2", "/nothing", "/api/v1/me")


def digest(found) -> str:
    """A SHA-256 of one answer whole, but for the one thing every release changes: the version `/me` says."""
    status, headers, cookies, body = found
    body = body.replace(json.dumps({"factory_version": __version__})[1:-1].encode(), b'"factory_version": "VERSION"')
    return hashlib.sha256(json.dumps([status, headers, cookies, body.hex()]).encode()).hexdigest()


def page_route(asked: str) -> bool:
    """`GET /` or `GET /index.html`, with any query string: the only answers whose body is not compared with 0.102.0's."""
    method, target = asked.split(" ", 1)
    return method == "GET" and urllib.parse.urlsplit(target).path in PAGE_ROUTES


def as_kept(found, asked: str, then_page: bytes):
    """-> (the answer to digest, what was set aside: "page", "said" or None). Only on a page route, and only when the
    body is the current page as it is served byte for byte, is it replaced by 0.102.0's page; a sign-in page that is
    exactly what said_page makes now, by what 0.102.0's made of the same; a policy that is the strict one, by 0.102.0's.
    Everything else of the answer is left as it was (narrowed on 30 Dec 2026: see above)."""
    status, headers, cookies, body = found
    headers = [(name, THEN_POLICY if name == "content-security-policy" and value == STRICT_WRITTEN else value) for name, value in headers]
    if page_route(asked) and body == SERVED:
        return (status, headers, cookies, then_page), "page"
    told = said_now(body) if not page_route(asked) else None
    if told is not None:
        return (status, headers, cookies, then_said(*told)), "said"
    return (status, headers, cookies, body), None


def probes(ask, cookies=()):
    """Every page address the setting looks at, by every kind of visit, with each of its cookies or none."""
    for path in PATHS:
        for kind, headers in VISITS.items():
            for mark in MARKS if path in ("/", "/signin/auto") else ((),):
                ask("GET", path, headers, cookies=(*cookies, *mark))


def one_click(ask, world, sign_in):
    """A floor that signs people in with one click: the probes, a sign-in by the button, the probes signed in, the
    ways back that fail, a sign-out, and the probes after it."""
    own = (*same.JSON, ("Origin", same.SERVER))
    probes(ask)
    mine = sign_in(ask, world)
    ask("GET", "/api/v1/me", cookies=(mine,))
    ask("GET", "/api/v1/me", cookies=(mine, "__Host-factory_auto=in"))
    probes(ask, (mine,))
    found = ask("GET", "/signin/start", VISITS["own"])
    attempt, state = same.HostedWithOneClick.begun(found)
    ask("GET", "/signin/callback?" + urllib.parse.urlencode({"error": "access_denied", "state": state}), VISITS["linked"], cookies=(attempt, "__Host-factory_auto=rest"))
    ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "c", "state": "wrong"}), VISITS["linked"], cookies=(attempt,))
    ask("GET", "/signin/callback", VISITS["linked"])
    ask("GET", "/signin/start", VISITS["linked"])
    ask("POST", "/api/v1/sign-out", own, cookies=(mine,))
    ask("POST", "/api/v1/sign-out", own)
    probes(ask, (mine,))


def click_sign_in(ask, gh):
    attempt, state = same.HostedWithOneClick.begun(ask("GET", "/signin/start", VISITS["typed"]))
    gh.answers = [click.pair("A")]
    _, _, cookies, _ = ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), VISITS["linked"], cookies=(attempt,))
    return next(one.split(";")[0] for one in cookies if one.startswith("__Host-factory_session="))


def store_sign_in(ask, world):
    attempt, state = same.HostedWithOneClick.begun(ask("GET", "/signin/start", VISITS["typed"]))
    _, _, cookies, _ = ask("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), VISITS["linked"], cookies=(attempt,))
    return next(one.split(";")[0] for one in cookies if one.startswith("__Host-factory_session="))


class Worlds(same.Same):
    """The five kinds of floor, each made exactly as tests/test_on_lambda_same.py makes it, and its conversation.
    `off`: how the handler is told about the setting: not at all (None), or `auto=False`."""

    off = None

    def _told(self, made):
        """Make the handler again, as `made` made it, told the setting is off in words when `off` says to."""
        if self.off is None:
            return made
        original = app.handler

        def told(*a, **k):
            return original(*a, **k, auto=False)

        def making(proxied):
            app.handler = told
            try:
                return made(proxied)
            finally:
                app.handler = original
        return making

    def conversations(self) -> dict:
        found, then_page = {}, THEN_PAGE.read_bytes()
        worlds = {
            "one click": (same.HostedWithOneClick.make, lambda ask, gh: one_click(ask, gh, click_sign_in), True),
            "shared store": (same.HostedWithASharedStore.make, lambda ask, world: one_click(ask, world, store_sign_in), True),
            "listed": (same.HostedListed.make, lambda ask, world: one_click(ask, world, store_sign_in), True),
            "code": (same.HostedWithACode.make, lambda ask, gh: (probes(ask), ask("POST", "/api/v1/sign-out", (*same.JSON, ("Origin", same.SERVER))), probes(ask, ("__Host-factory_session=nobody",))), True),
            "own machine": (lambda self, proxied: (app.handler(same.Floor(), same.PAGE), None), lambda ask, world: probes(ask), False),
        }
        for name, (make, talk, hosted) in worlds.items():
            first, asked = self.held(self._told(lambda proxied, make=make: make(self, proxied)), talk, hosted=hosted)
            kept = [as_kept(one, asked[n], then_page) for n, one in enumerate(first)]
            found[name] = {"asked": asked, "statuses": self.statuses(first), "answers": [digest(one) for one, _ in kept], "pages": sum(aside == "page" for _, aside in kept),
                           "said": sum(aside == "said" for _, aside in kept),
                           "served": [(asked[n], one[0], one[3]) for n, one in enumerate(first) if page_route(asked[n])]}
        return found


class Off(Worlds):
    def test_without_the_setting_every_answer_is_what_0_102_0_gave_byte_for_byte(self):
        kept = json.loads(KEPT.read_text())
        self.assertEqual(hashlib.sha256(THEN_PAGE.read_bytes()).hexdigest(), THEN_PAGE_SHA256)
        # (30 Dec 2026, (c)) the sign-in page's fixed parts are the ones looked at when this was narrowed: a change fails here
        made = lambda name: inspect.getsource(app.said_page) if name == "said_page" else getattr(app, name)      # noqa: E731  the function's own words, and the template, style and script
        self.assertEqual({name: hashlib.sha256(made(name).encode()).hexdigest() for name in SAID_PINNED}, SAID_PINNED)
        self.assertEqual(same.PAGE, themes.page_for(app.PAGE.read_bytes(), themes.DEFAULT))      # the page the current code serves with no theme set
        found = self.conversations()
        self.assertEqual(sorted(found), sorted(kept))
        for name in found:                                           # with the setting off, nothing is added to the page
            for asked, status, body in found[name]["served"]:
                if status == 200:                                    # the page, or the stand-in some worlds are given (whose answers stay pinned whole)
                    self.assertIn(body, (SERVED, STAND_IN), f"{name}: {asked}")
        self.assertEqual(sum(one["pages"] for one in found.values()), PAGE_ANSWERS)
        self.assertEqual(sum(one["said"] for one in found.values()), SAID_ANSWERS)
        for name in kept:
            self.assertEqual(found[name]["asked"], kept[name]["asked"], name)
            self.assertEqual(found[name]["statuses"], kept[name]["statuses"], name)
            for n, (now, then) in enumerate(zip(found[name]["answers"], kept[name]["answers"])):
                self.assertEqual(now, then, f"{name}: {found[name]['asked'][n]}")
        self.assertGreater(sum(len(one["answers"]) for one in kept.values()), 2500)


class OffInWords(Off):
    off = False


if __name__ == "__main__":
    unittest.main()
