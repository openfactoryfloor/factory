"""The "register your interest" form's backend, for openfactoryfloor.com. docs/SITES.md.

One small AWS Lambda function. The page posts to its own site, `POST /api/contact`, and CloudFront passes that one
path on to this function's URL, adding a header only CloudFront knows (`x-origin-secret`). A request without it
came round CloudFront, and is refused.

It checks what was typed, counts it against a cap kept in DynamoDB (so many an hour, so many a day), and sends
it, as ONE plain-text email through Amazon SES, to the address in the setting RECIPIENT, with Reply-To set to
the sender's address. The address is set by the owner (`aws_site.py recipient`),
and is in nothing but that setting. Its answers are small JSON of its own words: nothing that was sent is ever
said back. Its log holds no message and no address: only that a message of N bytes was sent, or why one was not.

Settings: ORIGIN_SECRET (the header CloudFront adds), SITE_DOMAIN (the From address is contact@ that), RECIPIENT,
TABLE_NAME (the counters), PER_HOUR and PER_DAY (the caps; 20 and 100 when not set).

THE CAP. Only a request that came through the site, is well formed and passed the trap and the timer is counted.
It adds one to this hour's counter and then this day's, each on the condition that it is still under its cap;
either refused, the answer is 429 and nothing is sent. If DynamoDB cannot be asked, or no table is set, the
form FAILS CLOSED: 503 and nothing is sent. A message counted and then not sent (SES refused it) stays counted.
Standard library and boto3 only; boto3 is already in Lambda's Python.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
import re
import time
import unicodedata

MOST_BYTES = 20_000                                      # a whole request body, before anything else is looked at
MOST = {"name": 120, "email": 200, "organisation": 200, "message": 5000}      # characters
NEEDED = ("name", "email", "message")
FASTEST = 2500                                           # milliseconds: a person does not fill the form in faster than this
EMAIL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
                   r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")

PER_HOUR, PER_DAY = 20, 100                              # the caps when the settings do not say
TOO_MANY = "Too many messages just now. Please try again later."

_ses = _db = None


class Refused(Exception):
    def __init__(self, status: int, words: str | None, why: str):
        super().__init__(why)
        self.status, self.words, self.why = status, words, why


def answer(status: int, body: dict) -> dict:
    return {"statusCode": status, "headers": {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
            "body": json.dumps(body)}


def log(**what) -> None:
    """One line to the function's log. Only a verdict, a reason and a size are ever given to it."""
    print(json.dumps(what, sort_keys=True))


REFUSED_KINDS = ("Cf", "Cc", "Cs", "Co", "Cn", "Zl", "Zp")      # invisible formatting (direction overrides, zero-width), controls, surrogates, private, unassigned, line and paragraph separators


def one_line(value: str) -> str:
    """A one-line field: line breaks and tabs taken out, so nothing typed can reach an email header. (What is left
    is still checked for every other character that is refused.)"""
    return "".join(ch for ch in value if ch not in "\r\n\t").strip()


def many_lines(value: str) -> str:
    """The message: its line endings made plain newlines, and tabs spaces. Nothing else is changed."""
    return value.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " ").strip()


def clean(name: str, value: str) -> None:
    """Refuse a field holding a character that could make it read as something other than what was typed, or that
    is not text at all: newline is let through in the message and nowhere else."""
    for ch in value:
        if ch == "\n" and name == "message":
            continue
        if unicodedata.category(ch) in REFUSED_KINDS:
            raise Refused(400, "The form holds invalid characters.", f"invalid characters in {name}")


def field(data: dict, name: str) -> str:
    value = data.get(name, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise Refused(400, "Something in the form was not text.", f"{name} is not text")
    value = many_lines(value) if name == "message" else one_line(value)
    clean(name, value)
    if len(value) > MOST[name]:
        raise Refused(400, "Something in the form is too long.", f"{name} too long")
    if name in NEEDED and not value:
        raise Refused(400, "Please fill in your name, your email address and your message.", f"{name} empty")
    return value


def read(event: dict) -> tuple[dict, int]:
    """(the JSON object sent, its size in bytes). Refused, with the reason, otherwise."""
    body = event.get("body") or ""
    if not isinstance(body, str) or len(body) > MOST_BYTES * 2:
        raise Refused(413, "That is too long to send.", "body too large")
    if event.get("isBase64Encoded"):
        try:
            raw = base64.b64decode(body, validate=True)
        except (binascii.Error, ValueError):
            raise Refused(400, "The form could not be read.", "bad base64") from None
    else:
        raw = body.encode("utf-8", "surrogatepass")
    if len(raw) > MOST_BYTES:
        raise Refused(413, "That is too long to send.", "body too large")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused(400, "The form could not be read.", "not valid json") from None
    if not isinstance(data, dict):
        raise Refused(400, "The form could not be read.", "not an object")
    return data, len(raw)


def checked(data: dict) -> dict:
    fields = {name: field(data, name) for name in MOST}
    email = fields["email"]
    if not EMAIL.fullmatch(email) or len(email.split("@")[0]) > 64:
        raise Refused(400, "That email address does not look right.", "email not plausible")
    return fields


def letter(fields: dict, domain: str) -> str:
    return (f"Someone sent the form on {domain}.\n\n"
            f"Name: {fields['name']}\n"
            f"Email: {fields['email']}\n"
            f"Project or organisation: {fields['organisation'] or '(not given)'}\n\n"
            f"Message:\n{fields['message']}\n\n"
            "Reply to this email to answer them: it goes to the address they gave.\n")


class Full(Exception):
    """A cap is reached."""


def cap(env, name: str, default: int) -> int:
    try:
        return max(0, int(env.get(name) or default))
    except ValueError:
        return default


def count(db, table: str, env, now: float) -> None:
    """Add one to this hour's and this day's counters, each only while under its cap. Full when one is at it;
    any other failure is raised as it is (and the caller fails closed)."""
    hour, day = time.strftime("%Y-%m-%dT%H", time.gmtime(now)), time.strftime("%Y-%m-%d", time.gmtime(now))
    for key, most, keep in (("hour#" + hour, cap(env, "PER_HOUR", PER_HOUR), 2 * 3600), ("day#" + day, cap(env, "PER_DAY", PER_DAY), 2 * 86400)):
        try:
            db.update_item(TableName=table, Key={"window": {"S": key}},
                           UpdateExpression="ADD #n :one SET #u = if_not_exists(#u, :until)",
                           ConditionExpression="attribute_not_exists(#n) OR #n < :cap",
                           ExpressionAttributeNames={"#n": "count", "#u": "until"},
                           ExpressionAttributeValues={":one": {"N": "1"}, ":cap": {"N": str(most)}, ":until": {"N": str(int(now) + keep)}})
        except Exception as e:
            if ((getattr(e, "response", None) or {}).get("Error") or {}).get("Code") == "ConditionalCheckFailedException":
                raise Full(key.split("#")[0]) from None
            raise


def handle(event: dict, ses=None, env=None, db=None, now=None) -> dict:
    env = os.environ if env is None else env
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    secret = env.get("ORIGIN_SECRET") or ""
    given = headers.get("x-origin-secret")
    if not isinstance(given, str) or not secret or not hmac.compare_digest(given.encode(), secret.encode()):
        log(verdict="refused", why="not through the site")
        return answer(403, {"error": "Forbidden."})
    method = (((event.get("requestContext") or {}).get("http") or {}).get("method") or "").upper()
    if method != "POST":
        log(verdict="refused", why="not a POST")
        return answer(405, {"error": "This address only takes the form."})
    domain = env.get("SITE_DOMAIN") or ""
    origin = headers.get("origin")
    if origin is not None and (not isinstance(origin, str) or origin.rstrip("/") not in (f"https://{domain}", f"https://www.{domain}")):
        log(verdict="refused", why="from another site")
        return answer(403, {"error": "Forbidden."})
    kind = headers.get("content-type")
    if not isinstance(kind, str) or kind.split(";")[0].strip().lower() != "application/json":
        log(verdict="refused", why="not json")
        return answer(415, {"error": "The form sends JSON."})
    recipient = env.get("RECIPIENT") or ""
    if not recipient or not domain:
        log(verdict="refused", why="the form has no recipient yet" if not recipient else "the form has no domain set")
        return answer(503, {"error": "The form cannot take messages yet."})
    try:
        data, size = read(event)
        trap, elapsed = data.get("website"), data.get("elapsed")
        if trap not in (None, ""):
            raise Refused(200, None, "the hidden field was filled in")
        if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or elapsed != elapsed or elapsed < FASTEST:
            raise Refused(200, None, "sent too quickly, or without the time on the page")
        fields = checked(data)
    except Refused as no:
        log(verdict="refused", why=no.why)
        return answer(no.status, {"ok": True} if no.status == 200 else {"error": no.words})     # a program is told it went, and nothing is sent
    table = env.get("TABLE_NAME") or ""
    try:
        if not table:
            raise LookupError("no table")
        count(db or counters(), table, env, time.time() if now is None else now)
    except Full as full:
        log(verdict="refused", why=f"the {full} cap is reached")
        return answer(429, {"error": TOO_MANY})
    except Exception as e:                               # the cap cannot be checked: nothing is sent
        log(verdict="failed", why="could not count", kind=type(e).__name__)
        return answer(503, {"error": "The form cannot take messages just now. Please try again later."})
    try:
        (ses or client()).send_email(
            FromEmailAddress=f'"{domain} website" <contact@{domain}>',
            Destination={"ToAddresses": [recipient]},
            ReplyToAddresses=[fields["email"]],
            Content={"Simple": {"Subject": {"Data": f"Website enquiry: {fields['name']}", "Charset": "UTF-8"},
                                "Body": {"Text": {"Data": letter(fields, domain), "Charset": "UTF-8"}}}})
    except Exception as e:                               # named by its kind alone: AWS's words may repeat an address
        log(verdict="failed", why="could not send", kind=type(e).__name__)
        return answer(502, {"error": "It could not be sent just now."})
    log(verdict="sent", bytes=size)
    return answer(200, {"ok": True})


def client():
    global _ses
    if _ses is None:
        import boto3                                     # in Lambda's Python already; only needed when a message is sent
        _ses = boto3.client("sesv2")
    return _ses


def counters():
    global _db
    if _db is None:
        import boto3
        _db = boto3.client("dynamodb")
    return _db


def lambda_handler(event, context):
    return handle(event)
