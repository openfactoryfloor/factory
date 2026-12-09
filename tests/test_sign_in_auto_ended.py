"""Signing in by itself: a sign-in that has ended (docs/APP.md, "Signing in by itself").

`__Host-factory_auto=in` says "signed in here", for as long as the session may last. A session can end sooner: the
floor forgot it (a restart of a floor that keeps no sign-ins), or GitHub no longer lets the person in. Then:

  - `/api/v1/me`, from a browser whose session cookie certainly names no session, takes that cookie away and turns
    "in" into "rest" (twelve hours); the request that ends a session (401, `ended`) does the same. So the person is
    signed in by itself again after at most twelve hours, not after up to a week.
  - Nothing is changed when it cannot be told (what is kept could not be looked at, the store could not be asked).
  - Never a loop: however a sign-in ends or fails, two trips to GitHub made by the floor itself, from one browser,
    are at least AUTO_REST apart. `Bound` drives a browser that keeps cookies as a browser does (each lapses at its
    Max-Age) through two days of visits for each way a sign-in can go wrong, and counts the trips."""
import pathlib
import sys
import unittest
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_one_click as click  # noqa: E402
import test_sign_in_auto as auto  # noqa: E402
from factory import app, signin  # noqa: E402

MARK, SESSION = auto.MARK, auto.SESSION


class Person(click.Person):
    """A signed-in person whose access GitHub may take away (`ended`)."""
    ended = False

    def state(self, project):
        if Person.ended:
            raise app.SignedOut(app.NO_ACCESS)
        return super().state(project)


class Aging(auto.Browser):
    """A browser whose cookies lapse at their Max-Age, by the test's clock."""

    def __init__(self, wire, **how):
        super().__init__(wire, **how)
        self.until = {}

    def take(self, headers):
        for line in headers.get_all("Set-Cookie") or []:
            name, _, rest = line.partition("=")
            ages = [a for a in auto.attributes(line) if a.startswith("Max-Age=")]
            seconds = int(ages[0].split("=")[1]) if ages else None
            if seconds == 0:
                self.jar.pop(name, None)
                self.until.pop(name, None)
            else:
                self.jar[name] = rest.split(";", 1)[0]
                self.until[name] = self.wire.now[0] + seconds if seconds else None

    def lapse(self):
        for name, until in list(self.until.items()):
            if until is not None and self.wire.now[0] >= until:
                self.jar.pop(name, None)
                del self.until[name]


class Ended(auto.Wire):
    def setUp(self):
        super().setUp()
        Person.ended = False
        self.signins.make = Person
        clock = lambda: self.now[0]      # noqa: E731
        self.callers.clock = self.auto_callers.clock = clock

    def signed_in(self, browser):
        code, _, _, where = browser.go("/", auto.LINKED)
        self.assertEqual(code, 302)
        self.gh.answers = [click.pair("A")]
        self.assertEqual(browser.back(auto.state_of(where), code="the-code")[0], 200)
        self.assertEqual(browser.jar[MARK], "in")

    def me(self, browser):
        code, body, got = self.ask("GET", "/api/v1/me", (), [f"{k}={v}" for k, v in browser.jar.items()])
        browser.take(got)
        return got

    def test_a_session_the_floor_has_forgotten_takes_its_cookie_away_and_rests(self):
        browser = Aging(self)
        self.signed_in(browser)
        self.signins.signed.clear()                      # as a restart of a floor that keeps no sign-ins leaves it
        got = self.me(browser)
        self.assertIn("Max-Age=0", auto.jar_of(got)[SESSION])
        self.assertEqual(auto.attributes(auto.jar_of(got)[MARK]), ["Path=/", "HttpOnly", "Secure", "SameSite=Lax", f"Max-Age={app.AUTO_REST}"])
        self.assertEqual((browser.jar.get(MARK), SESSION in browser.jar), ("rest", False))
        self.assertEqual(browser.go("/", auto.LINKED)[0], 200)      # the button, for now
        self.now[0] += app.AUTO_REST
        browser.lapse()
        self.assertEqual(browser.go("/", auto.LINKED)[0], 302)      # and then signed in by itself again: not a week on

    def test_a_session_github_ends_does_the_same(self):
        browser = Aging(self)
        self.signed_in(browser)
        Person.ended = True
        code, _, got = self.ask("GET", "/api/v1/projects/example/shop/state", (), [f"{k}={v}" for k, v in browser.jar.items()])
        browser.take(got)
        self.assertEqual(code, 401)
        self.assertEqual((browser.jar.get(MARK), SESSION in browser.jar), ("rest", False))

    def test_nothing_is_changed_when_it_cannot_be_told_or_for_another_word(self):
        browser = Aging(self)
        self.signed_in(browser)
        self.signins.signed.clear()
        with mock.patch.object(self.signins, "gone", return_value=False):
            got = self.me(browser)
        self.assertIsNone(got.get_all("Set-Cookie"))
        self.assertEqual(browser.jar[MARK], "in")
        for word in ("out", "rest"):
            browser.jar[MARK] = word
            got = self.me(browser)
            self.assertEqual(list(auto.jar_of(got)), [SESSION], word)      # the dead cookie goes; the word stays
            browser.jar[SESSION] = "x" * 43
        self.assertIsNone(self.me(auto.Browser(self)).get_all("Set-Cookie"))      # nobody signed in, no cookie: nothing

    def test_kept_sign_ins_that_cannot_be_looked_at_say_nothing(self):
        class Unreadable:
            def find(self, name):
                raise OSError("cannot be asked")

            def sweep(self):
                pass
        self.signins.staying = Unreadable()
        self.assertFalse(self.signins.gone("x" * 43))
        self.signins.staying = None
        self.assertTrue(self.signins.gone("x" * 43))
        self.assertFalse(self.signins.gone(None))

    def test_without_the_setting_a_forgotten_session_is_answered_as_before(self):
        self.server.shutdown()
        self.auto = False
        self.serve()
        browser = auto.Browser(self)
        code, _, _, where = browser.go("/signin/start", auto.OWN)
        self.gh.answers = [click.pair("A")]
        browser.back(auto.state_of(where), code="the-code")
        self.signins.signed.clear()
        self.assertIsNone(self.me(browser).get_all("Set-Cookie"))


class Bound(Ended):
    """However the sign-in goes wrong, the floor's own trips to GitHub from one browser are AUTO_REST apart."""

    def trips(self, after_github):
        browser, trips = Aging(self), []
        for _ in range(2 * 24 * 6):                      # two days, a visit every ten minutes, by a link from elsewhere
            browser.lapse()
            browser.redirects = 0
            code, _, _, where = browser.go("/", auto.LINKED)
            if code == 302:
                trips.append(self.now[0])
                after_github(browser, auto.state_of(where))
            self.me(browser)                             # the page's first question
            self.now[0] += 600
        gaps = [b - a for a, b in zip(trips, trips[1:])]
        self.assertTrue(trips)
        self.assertTrue(all(gap >= app.AUTO_REST for gap in gaps), gaps)
        return trips

    def test_cancelled_every_time(self):
        self.assertEqual(len(self.trips(lambda browser, state: browser.back(state, error="access_denied"))), 4)

    def test_never_coming_back(self):
        self.assertEqual(len(self.trips(lambda browser, state: None)), 4)

    def test_signed_in_and_forgotten_at_once_every_time(self):
        def forgotten(browser, state):
            self.gh.answers = [click.pair("A")]
            browser.back(state, code="the-code")
            self.signins.signed.clear()
        self.assertEqual(len(self.trips(forgotten)), 4)

    def test_signed_in_and_ended_by_github_at_once_every_time(self):
        def ended(browser, state):
            self.gh.answers = [click.pair("A")]
            browser.back(state, code="the-code")
            Person.ended = True
            code, _, got = self.ask("GET", "/api/v1/projects/example/shop/state", (), [f"{k}={v}" for k, v in browser.jar.items()])
            browser.take(got)
            Person.ended = False
        self.assertEqual(len(self.trips(ended)), 4)

    def test_not_let_in_every_time(self):
        self.standings["N"] = "read"

        def refused(browser, state):
            self.gh.answers = [click.pair("N")]
            browser.back(state, code="the-code")
        self.assertEqual(len(self.trips(refused)), 4)

    def test_signed_in_and_staying_signed_in_makes_one_trip(self):
        def signed(browser, state):
            self.gh.answers = [click.pair("A")] * 50     # the sign-in, and GitHub renewing it every eight hours
            browser.back(state, code="the-code")
        self.assertEqual(len(self.trips(signed)), 1)


class GoneFromTheStore(unittest.TestCase):
    """shared.SignIns.gone: certain only when the store says there is no such session."""

    def test_the_store_decides_and_a_store_that_cannot_be_asked_says_nothing(self):
        import test_shared_rooms as rooms                # noqa: PLC0415
        world = rooms.World(self, copies=1)
        one = world.copies[0].signins
        sid = world.sign_in()
        self.assertFalse(one.gone(sid))
        self.assertTrue(one.gone("y" * 43))
        self.assertTrue(one.gone("short"))               # never a session's name
        self.assertFalse(one.gone(None))
        with mock.patch.object(one.store, "get", side_effect=OSError("cannot be asked")):
            self.assertFalse(one.gone("y" * 43))
        one.out(sid)
        self.assertTrue(one.gone(sid))


if __name__ == "__main__":
    unittest.main()
