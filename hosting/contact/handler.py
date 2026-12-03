"""The "register your interest" form's backend, for openfactoryfloor.com. docs/SITES.md.

One small AWS Lambda function. The page posts to its own site, `POST /api/contact`, and CloudFront passes that one
path on to this function's URL, adding a header only CloudFront knows (`x-origin-secret`). A request without it
came round CloudFront, and is refused.

It checks what was typed and sends it, as ONE plain-text email through Amazon SES, to the address in the setting
RECIPIENT, with Reply-To set to the sender's address. The address is set by the owner (`aws_site.py recipient`),
and is in nothing but that setting. Its answers are small JSON of its own words: nothing that was sent is ever
said back. Its log holds no message and no address: only that a message of N bytes was sent, or why one was not.

Settings: ORIGIN_SECRET (the header CloudFront adds), SITE_DOMAIN (the From address is contact@ that), RECIPIENT.
Standard library and boto3 only; boto3 is already in Lambda's Python.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import json
import os
import re
import unicodedata

MOST_BYTES = 20_000                                      # a whole request body, before anything else is looked at
MOST = {"name": 120, "email": 200, "organisation": 200, "message": 5000}      # characters
NEEDED = ("name", "email", "message")
FASTEST = 2500                                           # milliseconds: a person does not fill the form in faster than this
EMAIL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
                   r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")

_ses = None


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


def handle(event: dict, ses=None, env=None) -> dict:
    env = os.environ if env is None else env
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    secret = env.get("ORIGIN_SECRET") or ""
    given = headers.get("x-origin-secret") or ""
    if not secret or not hmac.compare_digest(given.encode(), secret.encode()):
        log(verdict="refused", why="not through the site")
        return answer(403, {"error": "Forbidden."})
    method = (((event.get("requestContext") or {}).get("http") or {}).get("method") or "").upper()
    if method != "POST":
        log(verdict="refused", why="not a POST")
        return answer(405, {"error": "This address only takes the form."})
    recipient, domain = env.get("RECIPIENT") or "", env.get("SITE_DOMAIN") or ""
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


def lambda_handler(event, context):
    return handle(event)
