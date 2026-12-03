"""The "register your interest" form's backend, for openfactoryfloor.com. docs/SITES.md.

One small AWS Lambda function behind a function URL. The page sends what was typed as JSON; this checks it
strictly and passes it on, as plain text, to one SNS topic. Whoever should read it subscribes their own email
address to that topic (`aws sns subscribe …`): the address is in the subscription, and nowhere in this code, the
function's settings or the site.

It answers only POST (and the browser's OPTIONS before it) from the site's own address(es) (ALLOWED_ORIGINS),
in small JSON answers of its own words: nothing that was sent is ever said back. Its log says only that a message
of N bytes was passed on, or why one was refused: never what was typed, nor who typed it.

Settings: TOPIC_ARN (the topic), ALLOWED_ORIGINS (comma-separated, such as https://openfactoryfloor.com).
Standard library and boto3 only; boto3 is already in Lambda's Python.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import unicodedata

MOST_BYTES = 8 * 1024                                    # a whole request body, before anything else is looked at
MOST = {"name": 100, "email": 200, "organisation": 150, "message": 2000}      # characters, after spaces at the ends are taken off
NEEDED = ("name", "email", "message")
KNOWN = set(MOST) | {"website", "seconds"}               # `website`: the trap a person never sees; `seconds`: how long the page was open
FASTEST = 3                                              # seconds: a person does not fill the form in faster than this
SLOWEST = 7 * 24 * 3600
EMAIL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
                   r"@(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")
BIDI = {chr(c) for c in (*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x200E, 0x200F, 0x061C)}
SUBJECT = "Open Factory Floor: someone registered their interest"      # fixed: nothing typed ever reaches a header

_sns = None


class Refused(Exception):
    def __init__(self, status: int, words: str, why: str):
        super().__init__(why)
        self.status, self.words, self.why = status, words, why


def origins(env) -> list[str]:
    return [o.strip().rstrip("/") for o in (env.get("ALLOWED_ORIGINS") or "").split(",") if o.strip()]


def answer(status: int, body: dict | None, origin: str | None = None, extra: dict | None = None) -> dict:
    headers = {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Vary": "Origin"}
    if origin:
        headers["Access-Control-Allow-Origin"] = origin
    headers.update(extra or {})
    return {"statusCode": status, "headers": headers, "body": json.dumps(body) if body is not None else ""}


def log(**what) -> None:
    """One line to the function's log. Only a verdict, a reason and a size are ever given to it."""
    print(json.dumps(what, sort_keys=True))


def text(data: dict, name: str, one_line: bool) -> str:
    value = data.get(name, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise Refused(400, "Something in the form was not text.", f"{name} is not text")
    value = value.replace("\r\n", "\n").strip()
    if len(value) > MOST[name]:
        raise Refused(400, "Something in the form is too long.", f"{name} too long")
    if name in NEEDED and not value:
        raise Refused(400, "Please fill in your name, your email address and your message.", f"{name} empty")
    for ch in value:
        if ch in BIDI:
            raise Refused(400, "The form holds characters it cannot take.", f"{name} has a direction control")
        kind = unicodedata.category(ch)
        if one_line and (kind in ("Cc", "Zl", "Zp") or ch in "\n\r"):
            raise Refused(400, "The form holds characters it cannot take.", f"{name} has a line break or control character")
        if not one_line and kind in ("Cc", "Zl", "Zp") and ch not in "\n\t":
            raise Refused(400, "The form holds characters it cannot take.", f"{name} has a control character")
    return value


def checked(event: dict, allowed: list[str]) -> tuple[dict, int]:
    """(what was typed, as the four fields; the size of the body). Refused, with the reason, otherwise."""
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    kind = (headers.get("content-type") or "").split(";")[0].strip().lower()
    if kind != "application/json":
        raise Refused(415, "The form sends JSON.", "not json")
    body = event.get("body") or ""
    if not isinstance(body, str):
        raise Refused(400, "The form could not be read.", "body is not text")
    if len(body) > MOST_BYTES * 2:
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
    if set(data) - KNOWN:
        raise Refused(400, "The form sent something it does not have.", "unknown field")
    trap = data.get("website", "")
    if trap not in ("", None):
        raise Refused(200, None, "the hidden field was filled in")      # a program, not a person: told it went, and nothing is passed on
    seconds = data.get("seconds")
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or seconds != seconds:
        raise Refused(400, "The form could not be read.", "no time on the page")
    if seconds < FASTEST:
        raise Refused(400, "That was sent very quickly. Please wait a moment, then send it again.", "sent too quickly")
    if seconds > SLOWEST:
        raise Refused(400, "The page has been open a long time. Please reload it and send again.", "page open too long")
    fields = {"name": text(data, "name", True), "email": text(data, "email", True), "organisation": text(data, "organisation", True), "message": text(data, "message", False)}
    if not EMAIL.fullmatch(fields["email"]) or len(fields["email"].split("@")[0]) > 64:
        raise Refused(400, "That email address does not look right.", "email not plausible")
    return fields, len(raw)


def letter(fields: dict) -> str:
    return ("Someone registered their interest in hosted floors on openfactoryfloor.com.\n\n"
            f"Name: {fields['name']}\n"
            f"Email: {fields['email']}\n"
            f"Project or organisation: {fields['organisation'] or '(not given)'}\n\n"
            f"What they would use a hosted floor for:\n{fields['message']}\n\n"
            "Sent by the interest form's function. To answer, write to the email address above: not to this message.\n")


def handle(event: dict, sns=None, env=None) -> dict:
    env = os.environ if env is None else env
    allowed = origins(env)
    http = (event.get("requestContext") or {}).get("http") or {}
    method = (http.get("method") or "").upper()
    headers = {str(k).lower(): v for k, v in (event.get("headers") or {}).items()}
    origin = (headers.get("origin") or "").rstrip("/")
    ours = origin in allowed
    if method == "OPTIONS":
        if not ours:
            log(verdict="refused", why="preflight from another site")
            return answer(403, {"error": "This form takes messages from its own site only."})
        return answer(204, None, origin, {"Access-Control-Allow-Methods": "POST, OPTIONS", "Access-Control-Allow-Headers": "content-type", "Access-Control-Max-Age": "600"})
    if method != "POST":
        log(verdict="refused", why="not a POST")
        return answer(405, {"error": "This address only takes the form."}, origin if ours else None, {"Allow": "POST, OPTIONS"})
    if not ours:
        log(verdict="refused", why="from another site")
        return answer(403, {"error": "This form takes messages from its own site only."})
    topic = env.get("TOPIC_ARN") or ""
    if not topic:
        log(verdict="refused", why="no topic set")
        return answer(503, {"error": "The form is not open yet."}, origin)
    try:
        fields, size = checked(event, allowed)
    except Refused as no:
        log(verdict="refused", why=no.why)
        return answer(no.status, {"ok": True} if no.status == 200 else {"error": no.words}, origin)
    try:
        (sns or client()).publish(TopicArn=topic, Subject=SUBJECT, Message=letter(fields))
    except Exception as e:                               # what went wrong is named by its kind alone: AWS's words may repeat what was sent
        log(verdict="failed", why="could not publish", kind=type(e).__name__)
        return answer(502, {"error": "It could not be passed on just now."}, origin)
    log(verdict="accepted", bytes=size)
    return answer(200, {"ok": True}, origin)


def client():
    global _sns
    if _sns is None:
        import boto3                                     # in Lambda's Python already; only needed when a message is passed on
        _sns = boto3.client("sns")
    return _sns


def lambda_handler(event, context):
    return handle(event)
