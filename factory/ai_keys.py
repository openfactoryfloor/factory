"""People's own AI keys: what the floor talks a request over with (docs/REQUESTS.md, "AI keys"). Nobody is given one: each is pasted in by
the person, and is for one owner at one of three LEVELS. The nearest wins:

    project         GitHub's number for the repository
    organisation    GitHub's number for the account it belongs to
    person          GitHub's number for the person asking

Kept in the floor's own table, one item for each, by level and NUMBER (a name can be given up and taken by somebody else):

    ai-key/LEVEL/NUMBER    {"kind", "locked", "last4", "by": {"id", "login"}, "at", "stopped"}

`locked` is the key as AWS KMS locked it, with the one key the floor was given for this (FACTORY_AI_KEYS), for words that say the floor, the
level, the owner's number and the kind: put under any other name, it does not open. The key itself is never kept, logged, put in an error, or
sent to the page again: what is shown is its kind, its last four characters, who put it there and when (`shown`).

`stopped`: the last use of it was refused by whoever it is for, so people are told (`mark`): what kind of refusal, and their own words with
anything like a key taken out (`scrubbed`). A service that is down says nothing about the key, and marks nothing.

WITHOUT AWS: nothing is kept, and no cipher is made up. Whoever runs the floor gives it one key as it starts (FACTORY_AI_KEY, or
FACTORY_AI_KEY_FILE, a file's name), which is everybody's here, and the page says so in place of offering fields.
"""
from __future__ import annotations

import pathlib
import re
import time

from . import kms
from . import store as stores

LEVELS = ("project", "organisation", "person")           # the nearest first
KINDS = {"anthropic": re.compile(r"sk-ant-(?!oat|ort|admin|sid)[A-Za-z0-9_-]{20,250}")}      # {kind: what one looks like}. Another provider, or a subscription's, is one more here
REFUSED, CREDIT = "refused", "credit"                    # why one stopped: invalid, revoked or not allowed; or out of credit, or over its limit
LIKE_A_KEY = re.compile(r"sk-[A-Za-z0-9_*.-]{4,}|[A-Za-z0-9_+/=-]{32,}")
RESTS = 600                                              # seconds a key that stopped is left alone; then it is tried again, and working clears its mark
WORDS = 300                                              # characters of a provider's own words that are kept and shown

NOT_A_KEY = "That is not an Anthropic API key. One begins sk-ant-api."
NOT_KEPT = "The key could not be saved just now, so nothing was changed. Try again shortly."
NOT_READ = "The keys could not be read just now. Try again shortly."


class KeyRefused(Exception):
    """It could not be done. The message is safe to show: nothing of a key is ever in it."""


def kind_of(key) -> str | None:
    return next((kind for kind, looks in KINDS.items() if isinstance(key, str) and looks.fullmatch(key)), None)


def scrubbed(words, key: str = "") -> str:
    """A provider's own words, on one line and not long, with the key and anything else like one taken out."""
    words = " ".join("".join(c if c.isprintable() else " " for c in str(words or "")).split())
    return LIKE_A_KEY.sub("…", words.replace(key, "…") if key else words)[:WORDS]


def shown(held: dict | None) -> dict | None:
    """What anybody is ever told of a key."""
    if held is None:
        return None
    stopped = held.get("stopped")
    return {"kind": held["kind"], "last4": held["last4"], "by": held["by"].get("login"), "at": held["at"],
            "stopped": {"why": stopped["why"], "status": stopped.get("status"), "words": stopped.get("words") or "", "at": stopped["at"]} if stopped else None}


class Keys:
    """The keys of one floor. `store`: the floor's table; `locker`: kms.Key; `server`: the floor's own address."""
    given, model = None, ""                              # `model`: which the engine asks for (talker.py), set as the floor starts

    def __init__(self, store, locker, server: str, clock=time.time):
        self.store, self.locker, self.server, self.clock = store, locker, server, clock

    def __repr__(self) -> str:
        return "<ai keys>"

    @staticmethod
    def _name(level: str, owner: int) -> str:
        if level not in LEVELS or type(owner) is not int or owner <= 0:
            raise KeyRefused(NOT_READ)
        return f"ai-key/{level}/{owner}"

    def _words(self, level: str, owner: int, kind: str) -> dict:
        return {"factory": "ai-key", "server": self.server, "level": level, "owner": str(owner), "kind": kind}

    def _held(self, level: str, owner: int):
        """(the item's version, what it holds), or None where there is none. One that is not as it is written here is none."""
        try:
            item = self.store.get(self._name(level, owner))
        except stores.StoreError as e:
            if getattr(e, "unusable", False):
                return None
            raise KeyRefused(NOT_READ) from None
        value = item.value if item is not None else None
        if not isinstance(value, dict) or value.get("kind") not in KINDS or not all(isinstance(value.get(k), str) for k in ("locked", "last4")) \
                or not isinstance(value.get("by"), dict) or not isinstance(value.get("at"), int):
            return None
        return item.version, value

    def look(self, level: str, owner: int) -> dict | None:
        held = self._held(level, owner)
        return shown(held[1]) if held else None

    def opened(self, level: str, owner: int) -> tuple | None:
        """(the item's version, the key itself), for the one call about to be made; None where there is none worth trying. KeyRefused where it
        cannot be told now."""
        held = self._held(level, owner)
        if held is None or (held[1].get("stopped") and self.clock() - held[1]["stopped"]["at"] < RESTS):
            return None
        try:
            return held[0], self.locker.unlock(held[1]["locked"], self._words(level, owner, held[1]["kind"])).decode("ascii")
        except kms.Refused:
            return None                                  # not what this floor locked for this owner: never used
        except (kms.Unreachable, ValueError):
            raise KeyRefused(NOT_READ) from None

    def put(self, level: str, owner: int, key, me: dict) -> dict:
        """Lock it and keep it, in place of any there was."""
        key = key.strip() if isinstance(key, str) else key
        kind = kind_of(key)
        if kind is None:
            raise KeyRefused(NOT_A_KEY)
        name = self._name(level, owner)
        try:
            locked = self.locker.lock(key.encode("ascii"), self._words(level, owner, kind))
            value = {"kind": kind, "locked": locked, "last4": key[-4:], "by": {"id": me["id"], "login": me["login"]}, "at": int(self.clock()), "stopped": None}
            self.store.put(name, value)
        except (kms.Refused, kms.Unreachable, stores.StoreError):
            raise KeyRefused(NOT_KEPT) from None
        return shown(value)

    def remove(self, level: str, owner: int) -> None:
        try:
            self.store.delete(self._name(level, owner))
        except stores.StoreError:
            raise KeyRefused("The key could not be removed just now. Try again shortly.") from None

    def mark(self, level: str, owner: int, version: str, why: str | None, status: int | None = None, words: str = "") -> None:
        """The key of this `version` was refused just now (`why`), or worked (None: the mark goes). One put in its place since is left as it
        is. It never fails: a mark that cannot be written is written at the next use."""
        try:
            held = self._held(level, owner)
            if held is None or held[0] != version or (why is None and not held[1].get("stopped")):
                return
            stopped = {"why": why, "status": status, "words": scrubbed(words), "at": int(self.clock())} if why else None
            self.store.put_if(self._name(level, owner), {**held[1], "stopped": stopped}, version)
        except (KeyRefused, stores.StoreError):
            pass


class Given:
    """The one key a floor without AWS is given as it starts. Nothing is kept, set or removed here."""

    model = ""

    def __init__(self, key: str):
        kind = kind_of(key)
        if kind is None:
            raise ValueError("does not hold an Anthropic API key (one begins sk-ant-api)")
        self._key, self.given = key, {"kind": kind, "last4": key[-4:]}

    def opened(self, *_) -> tuple:
        return "", self._key

    def mark(self, *_) -> None:
        """Nothing is kept here, so nothing is marked: what went wrong is said where the key was used."""

    def __repr__(self) -> str:
        return "<ai key>"


def given(environ) -> Given | None:
    """FACTORY_AI_KEY (taken out of the environment at once), or what the file FACTORY_AI_KEY_FILE names holds; None where neither is given.
    ValueError, in words safe to show, when it cannot be used."""
    key, file = environ.pop("FACTORY_AI_KEY", "").strip(), environ.get("FACTORY_AI_KEY_FILE", "")
    if not key and not file:
        return None
    if key and file:
        raise ValueError("FACTORY_AI_KEY and FACTORY_AI_KEY_FILE were both given: give one.")
    if file:
        try:
            key = pathlib.Path(file).read_text(encoding="ascii").strip()
        except (OSError, ValueError):
            raise ValueError("The file FACTORY_AI_KEY_FILE names could not be read.") from None
    try:
        return Given(key)
    except ValueError as e:
        raise ValueError(f"{'The file FACTORY_AI_KEY_FILE names' if file else 'FACTORY_AI_KEY'} {e}.") from None
