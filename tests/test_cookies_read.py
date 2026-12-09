"""Cookies are read strictly, by one reader (app.cookies_sent), on every floor and through every front.

Every cookie the server reads (the session's, a one-click attempt's, and `__Host-factory_auto`) is read by
`cookies_sent` and nowhere else: on the always-on server from every Cookie header, and on AWS Lambda from the list
AWS hands over, joined into one header (on_lambda.as_request). Split exactly at `;`, each part at its first `=`,
spaces and tabs around trimmed, names matched exactly, nothing inside a value looked at as a name, a name sent more
than once taken as not sent, and a value that is not a cookie's value taken as not sent.

From 0.103.0 this holds with or without FACTORY_SIGN_IN_AUTO. Where it answers otherwise than 0.102.0 did (which
read the first Cookie header only, with the standard library's parser), the differences are deliberate, listed in
docs/API.md ("How cookies are read"), and each is held below (`WithTheSettingOff`)."""
import base64
import http.client
import http.server
import json
import pathlib
import sys
import threading
import unittest
import urllib.parse

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_on_lambda_same as same  # noqa: E402
import test_one_click as click  # noqa: E402
from factory import app, on_lambda  # noqa: E402

S, A, M = "__Host-factory_session", "__Host-factory_signin", "__Host-factory_auto"


class TheReader(unittest.TestCase):
    def read(self, *lines):
        return app.cookies_sent(list(lines))

    def test_nothing_sent(self):
        for lines in ((), ("",), (" ",), (";",), (";;; ;",)):
            self.assertEqual(self.read(*lines), {}, lines)
        self.assertEqual(app.cookies_sent(None), {})

    def test_split_at_semicolons_and_at_the_first_equals_sign(self):
        self.assertEqual(self.read("a=1;b=2; c=3"), {"a": "1", "b": "2", "c": "3"})
        self.assertEqual(self.read("a=x=y=z"), {"a": "x=y=z"})                  # the first `=` only
        self.assertEqual(self.read("a=1,b=2"), {})                              # a comma is not a separator, and not in a value
        self.assertEqual(self.read("a=;b=2"), {"a": "", "b": "2"})              # an empty value is a value

    def test_a_part_with_no_equals_sign_or_no_name_is_skipped_and_nothing_else(self):
        self.assertEqual(self.read(f"nonsense; {S}=abc"), {S: "abc"})
        self.assertEqual(self.read(f"=abc; {S}=abc; =; {S}"), {S: "abc"})       # (a bare name is no second one)

    def test_spaces_and_tabs_around_are_trimmed_and_none_inside(self):
        self.assertEqual(self.read(f"  {S}  =  abc  ;\tb\t=\t2\t"), {S: "abc", "b": "2"})
        self.assertEqual(self.read(f"{S}=a b; c=1"), {"c": "1"})                # a space inside a value: not a cookie's value
        self.assertEqual(self.read(f"{S} x=abc"), {f"{S} x": "abc"})            # nor is that this name

    def test_names_are_matched_exactly(self):
        self.assertEqual(self.read(f"{S.lower()}=a; {S.upper()}=b"), {S.lower(): "a", S.upper(): "b"})
        self.assertNotIn(S, self.read(f"{S.lower()}=a"))
        self.assertNotIn(S, self.read(f"x{S}=a; {S}x=b"))

    def test_nothing_inside_a_value_is_read_as_a_name(self):
        for line in (f"x={S}=evil", f"x={S}=evil; y={A}=evil", f'x="{S}=evil"', f"x={M}=rest"):
            self.assertFalse({S, A, M} & set(self.read(line)), line)
        self.assertEqual(self.read(f"x={S}=evil"), {"x": f"{S}=evil"})

    def test_a_quoted_value_is_kept_as_sent(self):
        self.assertEqual(self.read(f'{S}="abc"'), {S: '"abc"'})
        self.assertEqual(self.read('a=""'), {"a": '""'})
        for bad in ('a="abc', 'a=abc"', 'a="a"b"', 'a="a b"', 'a="a\\"b"'):
            self.assertEqual(self.read(bad), {}, bad)

    def test_a_value_that_is_not_a_cookies_value_is_not_sent(self):
        for bad in ("a b", "a\\b", "a\"b", "é", "a\x7fb", "a\x01b"):
            self.assertEqual(self.read(f"{S}={bad}; c=1"), {"c": "1"}, repr(bad))
        self.assertEqual(self.read(f"{S}=Aa0-_.~!#$%&'()*+/:<=>?@[]^`{{|}}"), {S: "Aa0-_.~!#$%&'()*+/:<=>?@[]^`{|}"})

    def test_a_name_sent_more_than_once_is_not_sent_at_all(self):
        for lines in ((f"{S}=a; {S}=b",), (f"{S}=a; {S}=a",), (f"{S}=a", f"{S}=b"), (f"{S}=a; x=1", f"{S}=a"), (f"{S}=; {S}=b",), (f"{S}=a b; {S}=c",)):
            found = self.read(*lines)
            self.assertNotIn(S, found, lines)
        self.assertEqual(self.read(f"{M}=rest; {M}=rest; {A}=x"), {A: "x"})

    def test_several_header_lines_are_read_as_one(self):
        self.assertEqual(self.read("a=1", "b=2; c=3"), {"a": "1", "b": "2", "c": "3"})

    def test_the_lambda_list_form_reads_the_same(self):
        """AWS hands the cookies over as a list; as_request joins it into one header, read by the same reader."""
        for listed in ([f"{S}=a", "b=2"], [f"{S}=a", f"{S}=b"], [f"x={S}=evil"], [f'{S}="q"'], ["nonsense", f"{S}=a"], [f" {S} = a "]):
            event = same.as_event("GET", "/", [("Host", same.NAME)], None, "203.0.113.9", False)
            event["cookies"] = listed
            request, _ = on_lambda.as_request(event)
            head = request.decode("latin-1").split("\r\n\r\n")[0].split("\r\n")
            lines = [line.split(": ", 1)[1] for line in head if line.lower().startswith("cookie:")]
            self.assertEqual(app.cookies_sent(lines), app.cookies_sent(["; ".join(listed)]), listed)
            self.assertEqual(app.cookies_sent(lines), app.cookies_sent(listed), listed)      # one header, or one line each: the same


class OneReaderEverywhere(unittest.TestCase):
    def test_no_other_way_of_reading_a_cookie_is_left_in_the_app(self):
        root = pathlib.Path(__file__).resolve().parent.parent
        for path in [*(root / "factory").glob("*.py"), *(root / "hosting").glob("*.py")]:
            text = path.read_text()
            self.assertNotIn("SimpleCookie", text, path.name)
            self.assertNotIn("http.cookies", text, path.name)
            for line in text.splitlines():
                if '"Cookie"' in line:                   # the only place a Cookie header is looked at
                    self.assertIn('cookies_sent(self.headers.get_all("Cookie"))', line, path.name)
        app_text = (root / "factory" / "app.py").read_text()
        self.assertEqual(app_text.count('cookies_sent(self.headers.get_all("Cookie"))'), 2)      # `_held` and `_carries`


class WithTheSettingOff(unittest.TestCase):
    """The deliberate differences from 0.102.0, on a floor without the setting (and so on every floor)."""

    def setUp(self):
        self.gh = click.GitHub()
        self.signins = app.SignIns("Iv1.client", "example/shop", opener=self.gh, clock=lambda: 1000.0, make=click.Person, let_in="write", standing=lambda mine: "write",
                                   secret=click.SECRET_MARK, address="https://" + click.NAME)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, b"<p>the page</p>", self.signins, app.Site("https://" + click.NAME), app.Callers(most=50, clock=lambda: 0.0)))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]

    def ask(self, path, *cookie_lines):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", click.NAME)
        for line in cookie_lines:
            conn.putheader("Cookie", line)
        conn.endheaders()
        resp = conn.getresponse()
        body = resp.read()
        conn.close()
        return resp.status, body

    def signed_in(self):
        code = self.ask("/signin/start")
        attempt, state = self.begin()
        self.gh.answers = [click.pair("A")]
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "c", "state": state}), headers={"Host": click.NAME, "Cookie": attempt})
        resp = conn.getresponse()
        resp.read()
        sid = next(line.split(";")[0].split("=", 1)[1] for line in resp.msg.get_all("Set-Cookie") if line.startswith(S + "="))
        conn.close()
        self.assertIsNotNone(code)
        return sid

    def begin(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("GET", "/signin/start", headers={"Host": click.NAME})
        resp = conn.getresponse()
        resp.read()
        attempt = next(line.split(";")[0] for line in resp.msg.get_all("Set-Cookie") if line.startswith(A + "="))
        state = dict(urllib.parse.parse_qsl(resp.getheader("Location").partition("?")[2]))["state"]
        conn.close()
        return attempt, state

    def me(self, *lines):
        code, body = self.ask("/api/v1/me", *lines)
        return json.loads(body)["signed_in"]

    def test_the_session_cookie_once_is_signed_in_as_ever(self):
        sid = self.signed_in()
        self.assertTrue(self.me(f"{S}={sid}"))
        self.assertTrue(self.me(f"theme=dark; {S}={sid}; x=1"))
        self.assertTrue(self.me(f"  {S} =\t{sid} "))                            # (0.102.0 read this too)

    def test_1_a_session_cookie_sent_twice_is_signed_out_even_when_both_are_the_same(self):
        sid = self.signed_in()
        self.assertFalse(self.me(f"{S}={sid}; {S}={sid}"))                      # 0.102.0: signed in (it took the last)
        self.assertFalse(self.me(f"{S}=nobody; {S}={sid}"))
        self.assertFalse(self.me(f"{S}={sid}", f"{S}={sid}"))

    def test_2_every_cookie_header_line_is_read(self):
        sid = self.signed_in()
        self.assertTrue(self.me("theme=dark", f"{S}={sid}"))                    # 0.102.0: signed out (it read the first line only)

    def test_3_a_quoted_value_is_not_unquoted(self):
        sid = self.signed_in()
        self.assertFalse(self.me(f'{S}="{sid}"'))                               # 0.102.0: signed in (it took the quotes away)

    def test_4_a_part_the_standard_parser_could_not_read_no_longer_hides_the_rest(self):
        sid = self.signed_in()
        for other in ("nonsense", "x=a b", 'x=a"b', "x=é"):
            self.assertTrue(self.me(f"{other}; {S}={sid}"), other)              # 0.102.0: signed out (it read nothing at all)

    def test_a_doubled_attempt_cookie_finishes_no_sign_in(self):
        attempt, state = self.begin()
        self.gh.answers = [click.pair("A")]
        code, body = self.ask("/signin/callback?" + urllib.parse.urlencode({"code": "c", "state": state}), f"{attempt}; {attempt}")
        self.assertEqual(code, 400)
        self.assertIn(b"This browser did not begin it", body)
        self.assertEqual(self.gh.asked, [])

    def test_the_same_on_lambda_by_either_front(self):
        sid = self.signed_in()
        handler = on_lambda.in_process(self.server_handler())
        for gateway in (False, True):
            for cookies, signed in (([f"{S}={sid}"], True), ([f"{S}={sid}", f"{S}={sid}"], False), (["theme=dark", f"{S}={sid}"], True), ([f'{S}="{sid}"'], False),
                                    (["nonsense", f"{S}={sid}"], True), ([f"x={S}={sid}"], False)):
                event = same.as_event("GET", "/api/v1/me", [("Host", click.NAME)], None, "203.0.113.9", False, gateway)
                event["cookies"] = cookies
                found = on_lambda.answer(handler, event, click.NAME)
                self.assertEqual(json.loads(base64.b64decode(found["body"]))["signed_in"], signed, (gateway, cookies))

    def server_handler(self):
        return app.handler(None, b"<p>the page</p>", self.signins, app.Site("https://" + click.NAME), app.Callers(most=50, clock=lambda: 0.0), proxied=False)


if __name__ == "__main__":
    unittest.main()
