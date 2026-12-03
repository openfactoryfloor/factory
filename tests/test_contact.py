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
ENV = {"ORIGIN_SECRET": SECRET, "SITE_DOMAIN": "openfactoryfloor.com", "RECIPIENT": OWNER, "TABLE_NAME": "factory-site-com-contact"}
NOW = 1796313600.0                                       # a made-up moment: 2026-12-03 at 16:00 UTC


class Refusal(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code, "Message": "no"}}


class Table:
    """DynamoDB's UpdateItem, made up: the condition is worked out as DynamoDB would, on one item per window."""

    def __init__(self, fails=False):
        self.items, self.asked, self.fails = {}, [], fails

    def update_item(self, **kw):
        self.asked.append(kw)
        if self.fails:
            raise Refusal("ProvisionedThroughputExceededException")
        key = kw["Key"]["window"]["S"]
        held = self.items.get(key)
        most = int(kw["ExpressionAttributeValues"][":cap"]["N"])
        if held is not None and held["count"] >= most:
            raise Refusal("ConditionalCheckFailedException")
        self.items[key] = {"count": (held or {"count": 0})["count"] + 1, "until": (held or {}).get("until") or int(kw["ExpressionAttributeValues"][":until"]["N"])}
        return {}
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
    headers = {"content-type": "application/json", "origin": "https://openfactoryfloor.com"}
    if secret is not None:
        headers["x-origin-secret"] = secret
    return {"requestContext": {"http": {"method": method}}, "headers": headers, "body": text, "isBase64Encoded": b64}


class Base(unittest.TestCase):
    def setUp(self):
        self.table = Table()

    def run_one(self, ev, ses=None, env=ENV, now=NOW):
        ses = ses or SES()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            got = handler.handle(ev, ses=ses, env=env, db=self.table, now=now)
        return got, ses, out.getvalue()

    def refused(self, ev, status=400):
        got, ses, logged = self.run_one(ev)
        self.assertEqual(got["statusCode"], status, got["body"])
        self.assertEqual(ses.sent, [])
        self.assertEqual(json.loads(logged)["verdict"], "refused")
        return got



class Contact(Base):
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


class Cap(Base):
    """The cap kept in DynamoDB: so many an hour and so many a day, whoever sends."""

    def send(self, n, env=ENV, now=NOW):
        return [self.run_one(event(), env=env, now=now) for _ in range(n)]

    def test_under_the_cap_sends_and_at_it_429_and_nothing_sent(self):
        env = {**ENV, "PER_HOUR": "3", "PER_DAY": "10"}
        for got, ses, _ in self.send(3, env):
            self.assertEqual(got["statusCode"], 200)
            self.assertEqual(len(ses.sent), 1)
        got, ses, logged = self.run_one(event(), env=env)
        self.assertEqual((got["statusCode"], json.loads(got["body"])), (429, {"error": "Too many messages just now. Please try again later."}))
        self.assertEqual(ses.sent, [])
        self.assertIn("hour cap", logged)
        got, ses, _ = self.run_one(event(), env=env, now=NOW + 3600)          # the next hour
        self.assertEqual((got["statusCode"], len(ses.sent)), (200, 1))

    def test_the_day_cap_with_the_hour_cap_not_reached(self):
        env = {**ENV, "PER_HOUR": "5", "PER_DAY": "6"}
        self.send(5, env)
        got, ses, _ = self.run_one(event(), env=env, now=NOW + 3600)
        self.assertEqual(got["statusCode"], 200)
        got, ses, logged = self.run_one(event(), env=env, now=NOW + 7200)
        self.assertEqual((got["statusCode"], ses.sent), (429, []))
        self.assertIn("day cap", logged)

    def test_the_defaults_are_twenty_an_hour_and_a_hundred_a_day(self):
        self.send(20)
        got, ses, _ = self.run_one(event())
        self.assertEqual((got["statusCode"], ses.sent), (429, []))
        update = self.table.asked[0]
        self.assertEqual(update["ConditionExpression"], "attribute_not_exists(#n) OR #n < :cap")
        self.assertEqual(update["TableName"], "factory-site-com-contact")
        caps = {a["Key"]["window"]["S"].split("#")[0]: a["ExpressionAttributeValues"][":cap"]["N"] for a in self.table.asked}
        self.assertEqual(caps, {"hour": "20", "day": "100"})
        self.assertEqual(self.table.items["hour#2026-12-03T16"]["until"], int(NOW) + 7200)        # each window lapses by itself

    def test_dynamodb_failing_fails_closed(self):
        self.table = Table(fails=True)
        got, ses, logged = self.run_one(event())
        self.assertEqual(got["statusCode"], 503)
        self.assertEqual(ses.sent, [])
        self.assertEqual(json.loads(logged)["kind"], "Refusal")
        got, ses, _ = self.run_one(event(), env={k: v for k, v in ENV.items() if k != "TABLE_NAME"})
        self.assertEqual((got["statusCode"], ses.sent), (503, []))

    def test_rubbish_does_not_use_up_the_allowance(self):
        for ev in (event(secret="wrong"), event(method="GET"), event({**GOOD, "website": "x"}), event({**GOOD, "elapsed": 1}),
                   event({**GOOD, "email": "bad"}), event(raw="nope"), event({**GOOD, "name": "a\u202eb"})):
            self.run_one(ev)
        self.assertEqual(self.table.asked, [])

    def test_origin_and_content_type(self):
        ev = event()
        ev["headers"]["origin"] = "https://elsewhere.example"
        got = self.refused(ev, 403)
        ev = event()
        ev["headers"]["origin"] = "https://www.openfactoryfloor.com"
        self.assertEqual(self.run_one(ev)[0]["statusCode"], 200)
        ev = event()
        del ev["headers"]["origin"]                                     # a request with no Origin (not a browser's cross-site one) is let through
        self.assertEqual(self.run_one(ev)[0]["statusCode"], 200)
        for kind in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data; boundary=x"):
            ev = event()
            ev["headers"]["content-type"] = kind
            self.refused(ev, 415)
        ev = event()
        ev["headers"]["content-type"] = "application/json; charset=utf-8"
        self.assertEqual(self.run_one(ev)[0]["statusCode"], 200)

    def test_a_header_that_is_not_text_is_refused(self):
        for value in (["x"], 5, None):
            ev = event()
            ev["headers"]["x-origin-secret"] = value
            self.refused(ev, 403)


if __name__ == "__main__":
    unittest.main()
