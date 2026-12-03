"""hosting/contact/handler.py: the interest form's backend. SNS is made up here: nothing is sent anywhere."""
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

SITE = "https://openfactoryfloor.com"
TOPIC = "arn:aws:sns:eu-west-2:123456789012:factory-site-com-contact"
ENV = {"TOPIC_ARN": TOPIC, "ALLOWED_ORIGINS": f"{SITE}, https://www.openfactoryfloor.com"}
GOOD = {"name": "Ada Lovelace", "email": "ada@example.org", "organisation": "Analytical Engines", "message": "We would like a floor\nfor our team.", "website": "", "seconds": 12}


class SNS:
    def __init__(self, fails=False):
        self.sent, self.fails = [], fails

    def publish(self, **kw):
        if self.fails:
            raise RuntimeError(f"AWS said something about {kw.get('Message')}")
        self.sent.append(kw)
        return {"MessageId": "1"}


def event(body=None, method="POST", origin=SITE, kind="application/json", raw=None, b64=False):
    text = raw if raw is not None else json.dumps(body if body is not None else GOOD)
    if b64:
        text = base64.b64encode(text.encode()).decode()
    headers = {"content-type": kind}
    if origin is not None:
        headers["origin"] = origin
    return {"requestContext": {"http": {"method": method}}, "headers": headers, "body": text, "isBase64Encoded": b64}


class Contact(unittest.TestCase):
    def run_one(self, ev, sns=None, env=ENV):
        sns = sns or SNS()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            got = handler.handle(ev, sns=sns, env=env)
        return got, sns, out.getvalue()

    def body(self, got):
        return json.loads(got["body"]) if got["body"] else None

    def test_a_good_message_is_passed_on_as_plain_text(self):
        got, sns, logged = self.run_one(event())
        self.assertEqual(got["statusCode"], 200)
        self.assertEqual(self.body(got), {"ok": True})
        self.assertEqual(len(sns.sent), 1)
        sent = sns.sent[0]
        self.assertEqual(sent["TopicArn"], TOPIC)
        self.assertEqual(sent["Subject"], handler.SUBJECT)
        self.assertIn("Name: Ada Lovelace\nEmail: ada@example.org\n", sent["Message"])
        self.assertIn("We would like a floor\nfor our team.", sent["Message"])
        self.assertEqual(got["headers"]["Access-Control-Allow-Origin"], SITE)
        self.assertEqual(got["headers"]["Cache-Control"], "no-store")

    def test_the_log_never_holds_what_was_typed(self):
        for ev in (event(), event({**GOOD, "email": "bad"}), event({**GOOD, "website": "x"})):
            _, _, logged = self.run_one(ev)
            for words in ("Ada", "Lovelace", "ada@example.org", "Analytical", "floor", "bad"):
                self.assertNotIn(words, logged)
        _, _, logged = self.run_one(event())
        self.assertEqual(json.loads(logged), {"verdict": "accepted", "bytes": len(json.dumps(GOOD).encode())})

    def test_a_failure_to_publish_says_nothing_of_the_message(self):
        got, _, logged = self.run_one(event(), sns=SNS(fails=True))
        self.assertEqual(got["statusCode"], 502)
        self.assertNotIn("Ada", logged + got["body"])
        self.assertEqual(json.loads(logged)["kind"], "RuntimeError")

    def test_nothing_sent_is_said_back(self):
        nasty = "<script>alert(1)</script>"
        for field in ("name", "organisation", "message", "email"):
            got, _, _ = self.run_one(event({**GOOD, field: nasty * 200}))
            self.assertNotIn("script", got["body"])
            self.assertEqual(got["headers"]["Content-Type"], "application/json; charset=utf-8")

    def refused(self, ev, status=400, env=ENV):
        got, sns, logged = self.run_one(ev, env=env)
        self.assertEqual(got["statusCode"], status, got["body"])
        self.assertEqual(sns.sent, [])
        self.assertEqual(json.loads(logged.splitlines()[0])["verdict"], "refused")
        return got

    def test_only_its_own_site(self):
        got = self.refused(event(origin="https://elsewhere.example"), 403)
        self.assertNotIn("Access-Control-Allow-Origin", got["headers"])
        self.refused(event(origin=None), 403)
        self.refused(event(origin="https://openfactoryfloor.com.evil.example"), 403)
        got, _, _ = self.run_one(event(origin="https://www.openfactoryfloor.com"))
        self.assertEqual(got["statusCode"], 200)

    def test_the_browsers_question_first(self):
        got, sns, _ = self.run_one(event(method="OPTIONS"))
        self.assertEqual(got["statusCode"], 204)
        self.assertEqual(got["headers"]["Access-Control-Allow-Methods"], "POST, OPTIONS")
        self.assertEqual(got["headers"]["Access-Control-Allow-Origin"], SITE)
        self.assertEqual(sns.sent, [])
        self.refused(event(method="OPTIONS", origin="https://elsewhere.example"), 403)

    def test_only_post(self):
        for method in ("GET", "PUT", "DELETE", "PATCH", ""):
            self.refused(event(method=method), 405)

    def test_only_json_and_not_too_much(self):
        self.refused(event(kind="text/plain"), 415)
        self.refused(event(kind="application/x-www-form-urlencoded"), 415)
        self.refused(event(raw="{" + " " * 9000 + "}"), 413)
        self.refused(event(raw="x" * 40000), 413)
        self.refused(event(raw="not json"))
        self.refused(event(raw="[1, 2]"))
        self.refused(event(raw="abc", b64=False, kind="application/json"))
        got, _, _ = self.run_one(event(b64=True))
        self.assertEqual(got["statusCode"], 200)
        bad = event()
        bad.update(isBase64Encoded=True, body="***")
        self.refused(bad)

    def test_fields_must_be_text_of_a_sensible_length(self):
        self.refused(event({**GOOD, "name": 5}))
        self.refused(event({**GOOD, "message": ["a"]}))
        self.refused(event({**GOOD, "name": "x" * 101}))
        self.refused(event({**GOOD, "message": "x" * 2001}))
        self.refused(event({**GOOD, "organisation": "x" * 151}))
        self.refused(event({**GOOD, "name": "   "}))
        self.refused(event({k: v for k, v in GOOD.items() if k != "message"}))
        self.refused(event({**GOOD, "extra": "x"}))
        got, _, _ = self.run_one(event({k: v for k, v in GOOD.items() if k != "organisation"}))
        self.assertEqual(got["statusCode"], 200)

    def test_no_header_injection_and_no_control_characters(self):
        for field in ("name", "email", "organisation"):
            for bad in ("a\nBcc: x@example.org", "a\rb", "a b", "a\x00b", "a‮b", "a\x1bb"):
                self.refused(event({**GOOD, field: bad if field != "email" else "ada@example.org" + bad}))
        for bad in ("a\x00b", "a\x07b", "a b", "a‮b"):
            self.refused(event({**GOOD, "message": bad}))
        got, sns, _ = self.run_one(event({**GOOD, "message": "line one\r\nline two\tend"}))
        self.assertEqual(got["statusCode"], 200)
        self.assertIn("line one\nline two\tend", sns.sent[0]["Message"])

    def test_the_email_must_look_like_one(self):
        for bad in ("ada", "ada@", "@example.org", "ada@example", "ada@@example.org", "ada@exa mple.org", "a" * 65 + "@example.org", "ada@-example.org", "ada.@example.org"):
            self.refused(event({**GOOD, "email": bad}))
        for good in ("ada@example.org", "a.b+c@mail.example.co.uk"):
            got, _, _ = self.run_one(event({**GOOD, "email": good}))
            self.assertEqual(got["statusCode"], 200, good)

    def test_the_trap_and_the_clock(self):
        got, sns, logged = self.run_one(event({**GOOD, "website": "http://spam.example"}))
        self.assertEqual(got["statusCode"], 200)                 # a program is told it went...
        self.assertEqual(sns.sent, [])                           # ...and nothing is passed on
        self.assertIn("hidden field", logged)
        self.refused(event({**GOOD, "seconds": 1}))
        self.refused(event({**GOOD, "seconds": True}))
        self.refused(event({**GOOD, "seconds": "20"}))
        self.refused(event({k: v for k, v in GOOD.items() if k != "seconds"}))
        self.refused(event({**GOOD, "seconds": 10 ** 9}))

    def test_without_a_topic_the_form_is_closed(self):
        self.refused(event(), 503, env={"ALLOWED_ORIGINS": SITE})

    def test_no_address_of_anybody_in_the_code(self):
        code = (ROOT / "hosting" / "contact" / "handler.py").read_text()
        self.assertNotRegex(code, r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+\.[A-Za-z]{2,}")
        self.assertNotIn("print(event", code)


if __name__ == "__main__":
    unittest.main()
