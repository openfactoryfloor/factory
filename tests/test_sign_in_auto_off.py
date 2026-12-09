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
words (`auto=False`)."""
import hashlib
import json
import pathlib
import sys
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_on_lambda_same as same  # noqa: E402
import test_one_click as click  # noqa: E402
from factory import __version__, app  # noqa: E402

KEPT = pathlib.Path(__file__).with_name("fixtures") / "sign_in_auto_off.json"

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
        found = {}
        worlds = {
            "one click": (same.HostedWithOneClick.make, lambda ask, gh: one_click(ask, gh, click_sign_in), True),
            "shared store": (same.HostedWithASharedStore.make, lambda ask, world: one_click(ask, world, store_sign_in), True),
            "listed": (same.HostedListed.make, lambda ask, world: one_click(ask, world, store_sign_in), True),
            "code": (same.HostedWithACode.make, lambda ask, gh: (probes(ask), ask("POST", "/api/v1/sign-out", (*same.JSON, ("Origin", same.SERVER))), probes(ask, ("__Host-factory_session=nobody",))), True),
            "own machine": (lambda self, proxied: (app.handler(same.Floor(), same.PAGE), None), lambda ask, world: probes(ask), False),
        }
        for name, (make, talk, hosted) in worlds.items():
            first, asked = self.held(self._told(lambda proxied, make=make: make(self, proxied)), talk, hosted=hosted)
            found[name] = {"asked": asked, "statuses": self.statuses(first), "answers": [digest(one) for one in first]}
        return found


class Off(Worlds):
    def test_without_the_setting_every_answer_is_what_0_102_0_gave_byte_for_byte(self):
        kept = json.loads(KEPT.read_text())
        found = self.conversations()
        self.assertEqual(sorted(found), sorted(kept))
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
