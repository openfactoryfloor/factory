"""The engine of "Talking it over first" (docs/REQUESTS.md): one reply of the conversation, written by Anthropic's Messages API with a key that
people put in themselves (ai_keys.py). The nearest key that works is used: the project's, its organisation's, the person's own.

ONE ADDRESS is asked, `ADDRESS`, and no redirect is followed. The shape of the request, of the stream it answers with and of its errors is
Anthropic's own documentation's (Messages API: Streaming messages; Errors), at the API version named here.

WHAT LEAVES: the conversation itself (the person's words and the factory's answers), and the key, in its own header. Nothing else of the project.

THE KEY is unlocked as the call is made and let go when it ends. It is never in an error, a log or an answer. What the service says went wrong is
shown to the person with anything like a key taken out (`ai_keys.scrubbed`), and is one of three things:

    refused     the key is invalid, revoked or may not be used      the key is marked as stopped, and the next one is tried
    credit      it has no credit left, or is over its limit         the same, in those words
    down        anything else: the service is busy, broken or slow  nothing is marked: it says nothing of the key
"""
from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request

from . import ai_keys, signin

ADDRESS, VERSION = "https://api.anthropic.com/v1/messages", "2026-10-21"
MODEL = "claude-sonnet-5-6"                              # FACTORY_AI_MODEL names another
MODELS = re.compile(r"claude-[a-z0-9][a-z0-9.-]{0,60}")
LONGEST = 16000                                          # tokens of one reply, its thinking among them
QUIET, WHOLE = 60, 200                                   # seconds with nothing heard, and for a whole reply
EVERY, PIECE = 0.5, 1500                                 # a piece is kept every half second, or this many characters
ANSWER = 64 * 1024                                       # the most of an error that is read

OPEN, CLOSE = "<request>", "</request>"
BRIEF = f"""You talk a software change over with the person who is asking for it, before anything is built. The person may not be technical. When they agree, a coding agent builds exactly the version you wrote: it sees that text and the project's code, and not this conversation.

You cannot see the project's code. Where something depends on it, say what you assume.

In each answer:
1. Say in two or three short sentences what you understand they want.
2. Ask only what would change what gets built, three questions at most. If nothing would, ask nothing.
3. Then write the whole request as it stands now, between {OPEN} and {CLOSE}, as the last thing in your answer: a title line, what should change, how to tell that it works, and anything agreed to leave alone. Where you asked something, use your best guess and say that it is one. Write it every time, in full.

Use plain words, no jargon and no emojis. Keep it short."""

WORK = """You answer a person about a software change they asked for, which a coding agent is building or has built. First you are given the request and what was said of it since; then come the person's messages. Each message is already on the request, where the coding agent reads it before its next version.

You cannot see the project's code, and you cannot change, start or stop anything. Answer what they ask from what you were given, and say so where it does not tell you. Where they ask for something different, say back in one sentence what you take it to mean, and ask one question at most, only if it would change what gets built. Never say that something has been done.

Use plain words, no jargon and no emojis. Three short sentences at most."""

SAID = {ai_keys.REFUSED: "{key} was refused.", ai_keys.CREDIT: "{key} has no credit left, or is over its limit.", "down": "The AI service isn't answering right now.",
        "declined": "The AI would not answer that.", "none": "You need to add an AI key that works."}
WHOSE = {"project": "This project's AI key", "organisation": "The organisation's AI key", "person": "Your AI key", None: "This floor's AI key"}


class Failed(Exception):
    """The service did not answer. `why`: REFUSED, CREDIT, "down" or "declined"; `status` and `words`: its own (not yet scrubbed)."""

    def __init__(self, why: str, status: int | None = None, words: str = ""):
        super().__init__(why)
        self.why, self.status, self.words = why, status, words


def _error(body: bytes) -> tuple[str, str, str]:
    """(type, error code, message) of one of its errors, each "" where it is not there."""
    try:
        said = json.loads(body).get("error")
        more = said.get("details") if isinstance(said.get("details"), dict) else {}
        return tuple(one if isinstance(one, str) else "" for one in (said.get("type"), more.get("error_code"), said.get("message")))
    except (ValueError, AttributeError, UnicodeDecodeError):
        return "", "", ""


def _why(status: int | None, kind: str, code: str, words: str) -> str:
    if status == 401 or status == 403 or kind in ("authentication_error", "permission_error"):
        return ai_keys.REFUSED
    # (A spending limit, and a balance that ran out, can come as a plain 400 with no code: then only its words tell. A wrong guess costs a wrong sentence.)
    if status in (402, 429) or kind in ("billing_error", "rate_limit_error") or "spend_limit" in code or status == 400 and re.search(r"credit balance|usage limits", words, re.I):
        return ai_keys.CREDIT
    return "down"


def ask(key: str, model: str, history: list[dict], opener=signin.straight, clock=time.monotonic, brief: str = BRIEF):
    """The reply's words, as they come. Failed where there are none to be had, or they stop part-way."""
    turns = [{"role": "user" if one["who"] == "person" else "assistant", "content": one["text"]} for one in history if one["text"].strip()]
    body = {"model": model, "max_tokens": LONGEST, "stream": True, "output_config": {"effort": "low"}, "system": brief, "messages": turns}
    req = urllib.request.Request(ADDRESS, method="POST", data=json.dumps(body).encode("utf-8"),
                                 headers={"content-type": "application/json", "x-api-key": key, "anthropic-version": VERSION, "User-Agent": "factory"})
    until, ended = clock() + WHOLE, False
    try:
        with opener(req, timeout=QUIET) as came:
            for line in came:
                if clock() > until:
                    raise Failed("down", None, "It took too long.")
                if not line.startswith(b"data:"):
                    continue
                said = json.loads(line[5:])
                what = said.get("type")
                if what == "content_block_delta" and (said.get("delta") or {}).get("type") == "text_delta":
                    yield said["delta"]["text"]
                elif what == "message_delta" and (said.get("delta") or {}).get("stop_reason") == "refusal":
                    raise Failed("declined")
                elif what == "error":
                    kind, code, words = _error(line[5:])
                    raise Failed(_why(None, kind, code, words), None, words)
                elif what == "message_stop":
                    ended = True
                    break
    except urllib.error.HTTPError as e:
        try:
            kind, code, words = _error(e.read(ANSWER))
        except (OSError, http.client.HTTPException):
            kind, code, words = "", "", ""
        finally:
            e.close()
        raise Failed(_why(e.code, kind, code, words), e.code, words) from None
    except (OSError, http.client.HTTPException, ValueError, AttributeError, KeyError, TypeError) as e:
        raise Failed("down", None, "It did not answer in time." if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError) else "") from None
    if not ended:
        raise Failed("down", None, "It stopped part-way.")


class Apart:
    """The words as they come, parted: what is said to the person, and the request written between the two marks."""

    def __init__(self):
        self.held, self.inside, self.request = "", False, ""

    def more(self, text: str) -> str:
        """Some more of them. -> what of it is the person's to read now (a mark half come is held back)."""
        self.held += text
        if self.inside:
            return ""
        at = self.held.find(OPEN)
        if at >= 0:
            out, self.held, self.inside = self.held[:at], self.held[at + len(OPEN):], True
            return out
        keep = next((n for n in range(min(len(OPEN) - 1, len(self.held)), 0, -1) if OPEN.startswith(self.held[-n:])), 0)
        out, self.held = self.held[:len(self.held) - keep], self.held[len(self.held) - keep:]
        return out

    def end(self) -> tuple[str, str | None]:
        """(what was still held back, the request or None)."""
        if not self.inside:
            return self.held, None
        whole, mark, _ = self.held.partition(CLOSE)
        return "", (whole.strip() or None) if mark else None       # (one cut short is none: it would build half of what was agreed)


def write(reply, keys, owners: list, opener=signin.straight, clock=time.monotonic) -> None:
    """One reply, whole: with the first key of `owners` ([level, number], the nearest first) that works. It always ends the reply."""
    passed, brief = None, next((one["text"] for one in reply.history if one["who"] == "person"), None) if len(reply.history) == 1 and not reply.work else None
    for level, number in (owners if not keys.given else [(None, None)]):
        try:
            found = keys.opened(level, number)
        except ai_keys.KeyRefused as e:
            return _end(reply, brief, {"said": str(e)})
        if found is None:
            continue
        version, key = found
        apart, waiting, kept, said = Apart(), "", clock(), False
        try:
            for text in ask(key, keys.model, reply.history, opener, clock, WORK if reply.work else BRIEF):
                waiting += apart.more(text)
                while waiting and (len(waiting) > PIECE or clock() - kept >= EVERY):
                    if not reply.piece(waiting[:PIECE]):
                        return _end(reply, brief, None)          # (sealed meanwhile, or as long as one may be)
                    waiting, kept, said = waiting[PIECE:], clock(), True
            rest, request = apart.end()
            waiting += rest
            while waiting:
                reply.piece(waiting[:PIECE])
                waiting = waiting[PIECE:]
            keys.mark(level, number, version, None)
            reply.done(request, passed)
            return None
        except Failed as e:
            words = {"said": SAID[e.why].format(key=WHOSE[level]), "status": e.status, "words": ai_keys.scrubbed(e.words, key)}
            if e.why not in (ai_keys.REFUSED, ai_keys.CREDIT):
                return _end(reply, brief, words)
            keys.mark(level, number, version, e.why, e.status, ai_keys.scrubbed(e.words, key))
            passed = passed or words
            if said:
                return _end(reply, brief, words)
        finally:
            key = found = None
    return _end(reply, brief, passed or {"said": SAID["none"]})


def _end(reply, brief: str | None, why: dict | None) -> None:
    """It could not be answered: said, with why. Where it was the first thing asked, the request as the person wrote it is the version to go
    ahead with, so that nothing waits for the service to mend."""
    reply.failed(why, brief)
