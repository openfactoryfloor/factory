"""The floor's pages are strict (from 0.141.0): no inline script, no inline event handler, no style attribute and
no inline style in any page this server sends; its scripts and styles are files from this server, each named by a
digest of what it holds; and a policy without 'unsafe-inline', as tight on connect, frame, form and base as the
account service's. This file fails if any of that comes back.

Why the server and not the file: the page is written as one file (app_page.html), which the tests read. The server
takes each of its scripts and styles out into a file of its own, in the same place and order (app.as_files), so the
page a browser gets is the strict one, and every test of the page's code still reads the code itself.
"""
import hashlib
import json
import shutil
import subprocess
import http.client
import http.server
import pathlib
import re
import threading
import unittest

from factory import app, on_lambda, themes

ROOT = pathlib.Path(app.__file__).resolve().parent
POLICY = app.STRICT_POLICY


def directives(policy):
    return {d.split()[0]: d.split()[1:] for d in (p.strip() for p in policy.split(";")) if d}


def served_page_is_strict(case, html: str):
    """No inline script, no handler, no style attribute, no <style>, and every script and style a file of ours."""
    case.assertNotRegex(html, r"<script(?![^>]*\bsrc=)[^>]*>", "an inline script")
    case.assertNotRegex(html, r"<script[^>]*\bsrc=\"(?!/page/)", "a script from elsewhere")
    case.assertNotIn("<style", html)
    case.assertNotRegex(html, r"(?i)<[a-z][^>]*\son[a-z]+\s*=", "an inline event handler")
    case.assertNotRegex(html, r"(?i)<[a-z][^>]*\sstyle\s*=", "a style attribute")
    case.assertNotRegex(html, r"(?i)javascript:", "a javascript: address")
    for link in re.findall(r"<link[^>]*>", html):
        case.assertRegex(link, r'^<link rel="stylesheet" href="/page/[^"]+\.css">$')


class Policy(unittest.TestCase):
    def test_the_policy_is_as_strict_as_the_account_services_and_has_no_unsafe_inline(self):
        got = directives(POLICY)
        self.assertEqual(got["default-src"], ["'none'"])
        self.assertEqual(got["script-src"], ["'self'"])
        self.assertEqual(got["style-src"], ["'self'"])
        self.assertEqual(got["connect-src"], ["'self'"])                   # its own server, and nowhere else
        self.assertEqual(got["img-src"], ["data:"])                        # the pictures of a built change, as data
        self.assertEqual(got["font-src"], ["'self'"])
        self.assertEqual(got["base-uri"], ["'none'"])
        self.assertEqual(got["form-action"], ["'none'"])                   # the account service's is 'self' and GitHub: this is tighter
        self.assertEqual(got["frame-ancestors"], ["'none'"])
        self.assertEqual(set(got), {"default-src", "script-src", "style-src", "connect-src", "img-src", "font-src", "base-uri", "form-action", "frame-ancestors"})

    def test_nothing_anywhere_in_the_app_allows_inline_script_or_style(self):
        for path in list(ROOT.glob("*.py")) + [ROOT / "app_page.html"]:
            text = path.read_text(encoding="utf-8")
            for loose in ("unsafe-inline", "unsafe-eval", "unsafe-hashes", "strict-dynamic"):
                self.assertNotIn(loose, text, f"{loose} in {path.name}")

    def test_the_page_never_sets_a_style_attribute_or_an_inline_handler(self):
        page = app.PAGE.read_text(encoding="utf-8")
        self.assertNotRegex(page, r'setAttribute\(\s*"style"')
        self.assertNotRegex(page, r'setAttribute\(\s*"on[a-z]+"')
        self.assertNotIn("innerHTML", page)
        self.assertNotIn("outerHTML", page)
        self.assertNotIn("insertAdjacentHTML", page)
        self.assertNotIn("document.write", page)
        self.assertNotRegex(page, r"\beval\(|new Function\(")
        # The one helper that sets attributes on the drawing gives a style to the element's own style, not as an attribute.
        self.assertIn('if (k === "style") e.style.cssText = attrs[k]; else e.setAttribute(k, attrs[k]);', page)


class Served(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page = themes.page_for(app.PAGE.read_bytes(), "classic")
        cls.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), app.handler(None, cls.page))
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def get(self, path):
        conn = http.client.HTTPConnection(f"127.0.0.1:{self.server.server_address[1]}", timeout=5)
        conn.request("GET", path)
        r = conn.getresponse()
        out = (r.status, dict(r.getheaders()), r.read())
        conn.close()
        return out

    def test_the_page_is_strict_and_runs_the_very_code_it_was_written_with(self):
        code, headers, body = self.get("/")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Content-Security-Policy"], POLICY)
        html = body.decode("utf-8")
        served_page_is_strict(self, html)
        written = [m.group(2) for m in re.finditer(rb"<(script|style)>(.*?)</\1>", self.page, re.S)]
        named = re.findall(r'(?:src|href)="(/page/[^"]+)"', html)
        self.assertEqual(len(named), len(written))                          # every one, in its place and order
        self.assertEqual(len(written), 4)                                   # the themes' styles and script, the page's styles, its script
        for name, inline in zip(named, written):
            code, headers, body = self.get(name)
            self.assertEqual((code, body), (200, inline))
            self.assertEqual(name.rsplit("/", 1)[1].split(".")[0], hashlib.sha256(body).hexdigest()[:24])      # the body is what its name says it is
            self.assertEqual(name, f"/page/{hashlib.sha256(inline).hexdigest()[:24]}.{'js' if name.endswith('.js') else 'css'}")
            self.assertEqual(headers["Content-Type"], app.KINDS[name.rsplit(".", 1)[1]])
            self.assertEqual(headers["Content-Security-Policy"], POLICY)
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["Cache-Control"], "public, max-age=31536000, immutable")
        self.assertIn(b'data-theme="classic"', self.get("/")[2])           # the floor's theme still named where the page names it

    def test_only_its_own_files_are_served(self):
        for wrong in ("/page/", "/page/x.js", "/page/../app.py", "/page/%2e%2e/app.py", "/page/" + "0" * 24 + ".js", "/page//etc/passwd"):
            code, headers, _ = self.get(wrong)
            self.assertEqual(code, 404, wrong)
            self.assertEqual(headers["Content-Security-Policy"], POLICY)

    def test_the_sign_in_pages_are_strict_too(self):
        for page in (app.said_page("Signed in", ["Opening the factory floor…"], go="/", keep_floor=True), app.said_page("Refused", ["No."])):
            served_page_is_strict(self, page.decode("utf-8"))
        moving = app.said_page("Signed in", ["…"], go="/", keep_floor=True).decode()
        self.assertIn('data-go="/" data-keep="1"', moving)
        self.assertIn(f'<script src="{app.SAID_JS_AT}"></script>', moving)
        self.assertIn('<meta http-equiv="refresh" content="0;url=/">', moving)           # it goes on even without its script
        self.assertNotIn("<script", app.said_page("Refused", ["No."]).decode())          # a page that goes nowhere runs nothing
        for name, (body, kind) in app.SAID_FILES.items():
            code, headers, got = self.get(name)
            self.assertEqual((code, got, headers["Content-Type"]), (200, body, kind))
        self.assertIn(app.KEEP_FLOOR, app.SAID_JS)
        self.assertIn('go.charAt(0) !== "/" || go.charAt(1) === "/"', app.SAID_JS)      # only ever this server's own path

    def test_the_languages_own_error_page_is_sent_as_every_answer_is(self):
        for method in ("OPTIONS", "PUT", "DELETE", "PATCH"):
            conn = http.client.HTTPConnection(f"127.0.0.1:{self.server.server_address[1]}", timeout=5)
            conn.request(method, "/")
            r = conn.getresponse()
            headers, body = dict(r.getheaders()), r.read()
            conn.close()
            self.assertEqual(r.status, 501, method)
            self.assertEqual(headers["Content-Security-Policy"], POLICY, method)
            self.assertEqual((headers["X-Content-Type-Options"], headers["Cache-Control"], headers["Content-Type"]), ("nosniff", "no-store", "text/plain; charset=utf-8"), method)
            self.assertNotIn(b"<", body)
        import socket
        # A request whose own HTTP version cannot be read is answered as HTTP/0.9 answers: the words alone, with no
        # status line and no header at all, which no browser shows as a page. Nothing in it is markup.
        for raw_request in (b"GARBAGE\r\n\r\n", b"GET / HTTP/1.1 junk\r\n\r\n", b"GET / HTTP/2.5\r\n\r\n"):
            with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=5) as raw:
                raw.sendall(raw_request)
                got = raw.recv(4096).decode("latin-1")
            self.assertFalse(got.startswith("HTTP/"), got)
            self.assertNotIn("<", got)
            for theirs in ("GARBAGE", "junk", "2.5"):
                self.assertNotIn(theirs, got)                  # nothing of the request is said back

    @unittest.skipUnless(shutil.which("node"), "no node here to run the forward script")
    def test_the_forward_script_goes_only_to_this_servers_own_path(self):
        out = {}
        for go in ("/", "/#x", "//evil.example", "/\\evil.example", "https://evil.example", "/a\\b", ""):
            driver = ("let went = null; const document = {querySelector: () => ({getAttribute: k => k === 'data-go' ? " + json.dumps(go) + " : null})};"
                      "const location = {replace: u => { went = u; }, hash: ''}; const localStorage = {setItem() {}};" + app.SAID_JS + "console.log(JSON.stringify(went));")
            out[go] = json.loads(subprocess.run([shutil.which("node"), "-e", driver], capture_output=True, text=True, timeout=30, check=True).stdout)
        self.assertEqual(out, {"/": "/", "/#x": "/#x", "//evil.example": None, "/\\evil.example": None, "https://evil.example": None, "/a\\b": None, "": None})

    def test_the_page_offline_on_aws_is_strict_and_still_styled(self):
        event = {"requestContext": {"http": {"method": "GET"}}, "rawPath": "/"}
        made = on_lambda.not_now(event)
        self.assertEqual(directives(made["headers"]["Content-Security-Policy"]).get("style-src"), ["'self'"])
        self.assertNotIn("script-src", made["headers"]["Content-Security-Policy"])
        css = on_lambda.not_now({"requestContext": {"http": {"method": "GET"}}, "rawPath": app.SAID_CSS_AT})
        self.assertEqual((css["statusCode"], css["headers"]["Content-Type"]), (200, "text/css; charset=utf-8"))


if __name__ == "__main__":
    unittest.main()
