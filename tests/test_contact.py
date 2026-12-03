"""hosting/contact/handler.py: the interest form's backend. SES is made up here: nothing is sent anywhere."""
import base64
import contextlib
import importlib.util
import io
import json
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("contact_handler", ROOT / "hosting" / "contact" / "handler.py")
handler = importlib.util.module_from_spec(spec)
spec.loader.exec_module(handler)

SECRET = "made-up-origin-secret-" + "x" * 40
OWNER = "owner@example.net"
ENV = {"ORIGIN_SECRET": SECRET, "SITE_DOMAIN": "openfactoryfloor.com", "RECIPIENT": OWNER}
GOOD = {"name": "Ada Lovelace", "email": "ada@example.org", "organisation": "Analytical Engines", "message": "We would like a floor\nfor our team.", "website": "", "elapsed": 12000}


class SES:
    def __init__(self, fails=False):
        self.sent, self.fails = [], fails

    def send_email(self, **kw):
        if self.fails:
            raise RuntimeError(f"AWS said something about {kw['Destination']} and {kw['ReplyToAddresses']}")
        self.sent.append(kw)
        return {"MessageId": "1"}


def event(body=None, method="POST", secret=SECRET, raw=None, b64=False):
    text = raw if raw is not None else json.dumps(body if body is not None else GOOD)
    if b64:
        text = base64.b64encode(text.encode()).decode()
    headers = {"content-type": "application/json"}
    if secret is not None:
        headers["x-origin-secret"] = secret
    return {"requestContext": {"http": {"method": method}}, "headers": headers, "body": text, "isBase64Encoded": b64}


class Contact(unittest.TestCase):
    def run_one(self, ev, ses=None, env=ENV):
        ses = ses or SES()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            got = handler.handle(ev, ses=ses, env=env)
        return got, ses, out.getvalue()

    def test_a_good_message_is_one_plain_text_email(self):
        got, ses, _ = self.run_one(event())
        self.assertEqual((got["statusCode"], json.loads(got["body"])), (200, {"ok": True}))
        (sent,) = ses.sent
        self.assertEqual(sent["FromEmailAddress"], '"openfactoryfloor.com website" <contact@openfactoryfloor.com>')
        self.assertEqual(sent["Destination"], {"ToAddresses": [OWNER]})
        self.assertEqual(sent["ReplyToAddresses"], ["ada@example.org"])
        simple = sent["Content"]["Simple"]
        self.assertEqual(simple["Subject"]["Data"], "Website enquiry: Ada Lovelace")
        self.assertEqual(set(simple["Body"]), {"Text"})
        self.assertIn("Email: ada@example.org\n", simple["Body"]["Text"]["Data"])
        self.assertIn("We would like a floor\nfor our team.", simple["Body"]["Text"]["Data"])
        self.assertEqual(got["headers"]["Cache-Control"], "no-store")
        self.assertNotIn("Access-Control-Allow-Origin", got["headers"])

    def test_only_through_cloudfront(self):
        for secret in (None, "", "wrong", SECRET + "x", SECRET[:-1]):
            got, ses, logged = self.run_one(event(secret=secret))
            self.assertEqual(got["statusCode"], 403)
            self.assertEqual(ses.sent, [])
            self.assertNotIn(SECRET, got["body"] + logged)
        got, _, _ = self.run_one(event(), env={**ENV, "ORIGIN_SECRET": ""})
        self.assertEqual(got["statusCode"], 403)                 # no secret set: nothing is let through

    def test_the_secret_is_compared_in_constant_time(self):
        code = (ROOT / "hosting" / "contact" / "handler.py").read_text()
        self.assertIn("hmac.compare_digest", code)

    def test_the_log_never_holds_a_message_or_an_address(self):
        for ev in (event(), event({**GOOD, "email": "bad"}), event({**GOOD, "website": "x"})):
            _, _, logged = self.run_one(ev)
            for words in ("Ada", "Lovelace", "ada@example.org", "Analytical", "floor", "bad", OWNER):
                self.assertNotIn(words, logged)
        _, _, logged = self.run_one(event())
        self.assertEqual(json.loads(logged), {"verdict": "sent", "bytes": len(json.dumps(GOOD).encode())})
        got, _, logged = self.run_one(event(), ses=SES(fails=True))
        self.assertEqual(got["statusCode"], 502)
        self.assertNotIn("ada@", logged + got["body"])
        self.assertNotIn(OWNER, logged + got["body"])

    def test_without_a_recipient_the_form_says_so(self):
        got, ses, logged = self.run_one(event(), env={k: v for k, v in ENV.items() if k != "RECIPIENT"})
        self.assertEqual(got["statusCode"], 503)
        self.assertIn("no recipient yet", logged)
        self.assertEqual(ses.sent, [])

    def test_nothing_sent_is_said_back(self):
        for name in ("name", "organisation", "message", "email"):
            got, _, _ = self.run_one(event({**GOOD, name: "<script>" * 1000}))
            self.assertNotIn("script", got["body"])

    def refused(self, ev, status=400):
        got, ses, logged = self.run_one(ev)
        self.assertEqual(got["statusCode"], status, got["body"])
        self.assertEqual(ses.sent, [])
        self.assertEqual(json.loads(logged)["verdict"], "refused")
        return got

    def test_only_post(self):
        for method in ("GET", "PUT", "OPTIONS", "DELETE", ""):
            self.refused(event(method=method), 405)

    def test_only_a_json_object_and_not_too_much(self):
        self.refused(event(raw=json.dumps({**GOOD, "message": "x" * 4990, "organisation": "y" * 15000})), 413)
        self.refused(event(raw="x" * 50000), 413)
        self.refused(event(raw="not json"))
        self.refused(event(raw="[1, 2]"))
        got, _, _ = self.run_one(event(b64=True))
        self.assertEqual(got["statusCode"], 200)
        bad = event()
        bad.update(isBase64Encoded=True, body="***")
        self.refused(bad)

    def test_fields(self):
        self.refused(event({**GOOD, "name": 5}))
        self.refused(event({**GOOD, "name": "x" * 121}))
        self.refused(event({**GOOD, "message": "x" * 5001}))
        self.refused(event({**GOOD, "organisation": "x" * 201}))
        self.refused(event({**GOOD, "email": "x" * 190 + "@example.org"}))
        self.refused(event({**GOOD, "name": "  \t "}))
        self.refused(event({k: v for k, v in GOOD.items() if k != "message"}))
        got, _, _ = self.run_one(event({k: v for k, v in GOOD.items() if k != "organisation"}))
        self.assertEqual(got["statusCode"], 200)

    def test_line_breaks_never_reach_a_header(self):
        got, ses, _ = self.run_one(event({**GOOD, "name": "Ada\r\nBcc: x@example.org", "organisation": "A\tB\nC"}))
        self.assertEqual(got["statusCode"], 200)
        subject = ses.sent[0]["Content"]["Simple"]["Subject"]["Data"]
        self.assertEqual(subject, "Website enquiry: AdaBcc: x@example.org")
        self.assertNotRegex(subject, r"[\r\n\t]")
        self.assertIn("Project or organisation: ABC\n", ses.sent[0]["Content"]["Simple"]["Body"]["Text"]["Data"])
        self.refused(event({**GOOD, "email": "ada@example.org\nBcc: x@example.org"}))
        got, ses, _ = self.run_one(event({**GOOD, "message": "one\r\ntwo\tend"}))
        self.assertIn("one\ntwo end\n", ses.sent[0]["Content"]["Simple"]["Body"]["Text"]["Data"])

    def test_invisible_and_non_text_characters_are_refused_not_stripped(self):
        cases = [("name", "Ada \u202eecalevol"),            # a right-to-left override in the name
                 ("email", "ada\u200b@example.org"),        # a zero-width space in the email
                 ("message", "one\u2028two"),               # a line separator in the message
                 ("organisation", "A\u2066B"), ("name", "\ufeffAda"), ("message", "bell\x07"), ("message", "nul\x00"),
                 ("name", "private\ue000"), ("organisation", "unassigned\U000e0080"), ("message", "para\u2029graph"), ("email", "ada@exa\u00admple.org")]
        for name, value in cases:
            got = self.refused(event({**GOOD, name: value}))
            self.assertEqual(json.loads(got["body"]), {"error": "The form holds invalid characters."}, (name, value))

    def test_the_email_must_look_like_one(self):
        for bad in ("ada", "ada@", "@example.org", "ada@example", "ada@@example.org", "ada@exa mple.org", "a" * 65 + "@example.org", "ada.@example.org"):
            self.refused(event({**GOOD, "email": bad}))

    def test_the_trap_and_the_clock_send_nothing_and_say_ok(self):
        for body in ({**GOOD, "website": "http://spam.example"}, {**GOOD, "elapsed": 2499}, {**GOOD, "elapsed": True}, {**GOOD, "elapsed": "9000"},
                     {k: v for k, v in GOOD.items() if k != "elapsed"}):
            got, ses, logged = self.run_one(event(body))
            self.assertEqual((got["statusCode"], json.loads(got["body"])), (200, {"ok": True}))
            self.assertEqual(ses.sent, [])
            self.assertEqual(json.loads(logged)["verdict"], "refused")
        got, ses, _ = self.run_one(event({**GOOD, "elapsed": 2500}))
        self.assertEqual(len(ses.sent), 1)

    def test_no_address_in_the_code(self):
        code = (ROOT / "hosting" / "contact" / "handler.py").read_text()
        self.assertNotRegex(code, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")


if __name__ == "__main__":
    unittest.main()
