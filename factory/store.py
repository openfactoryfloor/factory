"""One store for everything a hosted server must remember beyond one request, so that several copies of the
server sharing it behave as one (docs/SERVERLESS.md). Off unless the server is given a table (`--store`).

A hosted server kept a great deal in its own memory: who is signed in, sign-ins part-way through, what was already
asked of GitHub, whose turn it is to decide. That ties it to one process that is always on. Run "only when used"
(AWS Lambda), a process is frozen between requests, several copies run at once, any of them may answer any
request, and any of them may vanish. Whatever must be the same for every copy is therefore kept here, behind a few
operations chosen so that a key-value database with conditional writes and expiry can do them:

    get(key)                              what is kept under a name: Item(value, version, until), or None
    there(key)                            is anything at all under a name, lapsed or not a value? For what must never be
                                          taken as "nothing" by mistake (roles.py)           -> yes or no
    put(key, value, until)                keep it, whatever was there                          -> its new version
    put_new(key, value, until)            keep it only if nothing is there                     -> version, or None
    put_if(key, value, version, until)    keep it only if what is there is the version read    -> version, or None
    delete(key, version)                  remove it (only that version, when one is given)     -> was it done?
    count(key, by, until)                 add to a counter, in one step, and say what it is now (by 0: only say)
    lease(key, owner, seconds)            a lock with an owner that lapses by itself           -> is it mine?
    leased(key)                           is that lock anybody's now? It only looks            -> yes or no
    release(key, owner)                   give a lease back, if it is still mine

A VALUE is a small JSON object. A VERSION is a random word written with every change: `put_if` is compare-and-set.
UNTIL is a time (seconds since 1970) after which the thing is no longer there. It is enforced here, by the code,
on every read and every condition: the database's own removal of what has lapsed runs late, and is only tidying.
A LEASE that is not given back (its holder died, or was frozen) can be taken by another copy once it has lapsed.

Two stores keep these promises:

    Memory     one process's own memory. For one copy, and for the tests: it is the meaning of the operations.
    Dynamo     one DynamoDB table, spoken to directly over https (below).

WHAT IS NEVER PUT HERE IN THE CLEAR: anything that is, or could become, access. The callers lock every token with
AWS KMS before it reaches a store (shared.py); this module never sees one and would not know one.

DYNAMODB is spoken to as S3 and KMS are (keep.py, kms.py): one https request, signed with the same signer and the
access the container itself was given, no AWS library. THE REQUESTS are made in one place, `Dynamo._ask`, and
their bodies in the few functions under THE REQUESTS, so that they can be compared with AWS's own description
(the DynamoDB API Reference: GetItem, PutItem, UpdateItem, DeleteItem):

    POST https://dynamodb.REGION.amazonaws.com/
    Content-Type: application/x-amz-json-1.0
    X-Amz-Target: DynamoDB_20120810.GetItem          (or PutItem, UpdateItem, DeleteItem)

THE TABLE has a partition key `name` (a string) and nothing else in its key. Turn on its time-to-live for the
attribute `until` (a number: seconds since 1970). Each item is one of three kinds, told apart by the caller's own
naming and never mixed under one name:

    a value     name, value (JSON, as text), version (a random word), until (when it has one)
    a counter   name, count (a number), until (when it has one)
    a lease     name, owner (a random word), until

WHAT GOES WRONG is one of four things, as in kms.py:

    Refused       DynamoDB said no and asking again will not help: the role may not, or the request is not one it takes.
    Missing       There is no such table.
    Unreachable   Everything else, which may mend itself: it could not be asked, did not answer in time, said to ask
                  again later (throttled), failed on its own side, or said something this code does not know.
    (a condition that did not hold is not an error: `put_new`, `put_if`, `lease` and the rest answer None or False.)

One Unreachable is told apart, by a mark and nothing else (`unusable`): `get`'s, when the store ANSWERED, and what it
holds under that name is not a value this store keeps (an attribute missing or of the wrong type, text that is not
JSON or is nested beyond reading). It is the same Unreachable, in the same words, as before it was marked, so every
caller goes on doing what it did; only the list of projects a floor serves (served.Listed) reads the mark, and takes
it as "no record", since a record that cannot be read is not one.

None of them ever carries what was sent, what came back, or the container's access in its words.
"""
from __future__ import annotations

import collections
import hashlib
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request

from . import keep, signin

TIMEOUT = 3                      # seconds: DynamoDB answers in a few hundredths of one. Nobody waits long on it
LARGEST = 300_000                # bytes of one value: DynamoDB takes 400,000 for a whole item. Larger things go to the kept place
TABLE = re.compile(r"[A-Za-z0-9_.-]{3,255}")
NAMED = re.compile(r"dynamodb://([A-Za-z0-9_.-]{3,255})/?")
KEY = re.compile(r"[!-~]{1,900}")                        # a name: one unbroken run of plain characters
# The refusals asking again cannot mend, in AWS's words.
NEVER = ("AccessDeniedException", "ValidationException", "UnrecognizedClientException", "InvalidSignatureException", "MissingAuthenticationTokenException",
         "IncompleteSignatureException", "SerializationException", "ItemCollectionSizeLimitExceededException")
KNOWN = (*NEVER, "ResourceNotFoundException", "ConditionalCheckFailedException", "ProvisionedThroughputExceededException", "ThrottlingException",
         "RequestLimitExceeded", "InternalServerError", "ServiceUnavailable", "ExpiredTokenException", "TransactionConflictException")      # the names that are said: AWS's own, none holding anything of the request

Item = collections.namedtuple("Item", "value version until")


class StoreError(Exception):
    """The store could not do it. The message is safe to show: it never holds what was sent or what came back."""


class Refused(StoreError):
    """The store said no, and asking again will not help."""


class Missing(Refused):
    """There is no such table."""


class Unreachable(StoreError):
    """The store could not be asked, or its no may mend itself (`throttled`: it said to ask again later). `unusable`:
    the store answered, and what it holds under that name is not a value this store keeps (`unusable()`)."""
    throttled = False
    unusable = False


def unusable() -> Unreachable:
    """`get`'s Unreachable for an item that is there and is not a value: the same type and words as ever, marked."""
    no = Unreachable("The store's answer could not be read.")
    no.unusable = True
    return no


class _Clash(Exception):
    """A condition did not hold. Never leaves this module: the operations answer None or False."""


def _fair(key: str, value=None) -> str | None:
    if not isinstance(key, str) or not KEY.fullmatch(key):
        raise Refused("That is not a name this app keeps things under.")
    if value is None:
        return None
    if not isinstance(value, dict):
        raise Refused("That is not something this app keeps in its store.")
    text = json.dumps(value, separators=(",", ":"))
    if len(text.encode("utf-8")) > LARGEST:
        raise Refused("That is too large for the store: large things are kept in the kept place.")
    return text


def _ends(until) -> int | None:
    """When something lapses, in whole seconds, rounded up: never sooner than was asked."""
    return None if until is None else int(math.ceil(until))


class Memory:
    """The store in one process's memory. What the operations mean, in a few lines each."""

    def __init__(self, clock=time.time):
        self.clock, self.lock, self.held = clock, threading.Lock(), {}      # name: {"value" | "count" | "owner", "version", "until"}

    def __str__(self):
        return "this server's own memory"

    def _there(self, key: str) -> dict | None:
        """(With the lock held.) What is under this name now; what has lapsed is not there."""
        one = self.held.get(key)
        if one is not None and one["until"] is not None and one["until"] <= self.clock():
            del self.held[key]
            return None
        return one

    def get(self, key: str) -> Item | None:
        _fair(key)
        with self.lock:
            one = self._there(key)
            if one is None or "value" not in one:
                return None
            try:
                value = json.loads(one["value"])
            except (TypeError, ValueError, RecursionError):      # (only ever what was written here, unless somebody wrote round it)
                raise unusable() from None
            return Item(value, one["version"], one["until"])

    def there(self, key: str) -> bool:
        _fair(key)
        with self.lock:
            return key in self.held                      # (whatever it holds, lapsed or not)

    def _write(self, key: str, text: str, until) -> str:
        version = secrets.token_hex(8)
        self.held[key] = {"value": text, "version": version, "until": _ends(until)}
        return version

    def put(self, key: str, value: dict, until=None) -> str:
        text = _fair(key, value)
        with self.lock:
            return self._write(key, text, until)

    def put_new(self, key: str, value: dict, until=None) -> str | None:
        text = _fair(key, value)
        with self.lock:
            return None if self._there(key) is not None else self._write(key, text, until)

    def put_if(self, key: str, value: dict, version: str, until=None) -> str | None:
        text = _fair(key, value)
        with self.lock:
            one = self._there(key)
            return self._write(key, text, until) if one is not None and one.get("version") == version else None

    def delete(self, key: str, version: str | None = None) -> bool:
        _fair(key)
        with self.lock:
            one = self._there(key)
            if version is not None and (one is None or one.get("version") != version):
                return False
            self.held.pop(key, None)
            return True

    def wipe(self, keys: list) -> None:
        for key in keys:
            self.delete(key)

    def count(self, key: str, by: int = 1, until=None) -> int:
        _fair(key)
        with self.lock:
            one = self._there(key)
            if not by:                                   # only asked what it is: nothing is made
                return one["count"] if one is not None and "count" in one else 0
            if one is None:
                one = self.held[key] = {"count": 0, "until": None}
            if one["until"] is None:                     # the first count that names an ending sets it; nobody after moves it
                one["until"] = _ends(until)
            one["count"] += int(by)
            return one["count"]

    def lease(self, key: str, owner: str, seconds: float) -> bool:
        _fair(key)
        with self.lock:
            one = self._there(key)
            if one is not None and one.get("owner") != owner:
                return False
            self.held[key] = {"owner": owner, "until": _ends(self.clock() + seconds)}
            return True

    def leased(self, key: str) -> bool:
        _fair(key)
        with self.lock:
            one = self._there(key)
            return one is not None and "owner" in one

    def release(self, key: str, owner: str) -> bool:
        _fair(key)
        with self.lock:
            one = self.held.get(key)                     # (its own lease that has lapsed and nobody took is still its own to give back)
            if one is None or one.get("owner") != owner:
                return False
            del self.held[key]
            return True


# THE REQUESTS. Each function is one request's body, whole. Attribute names are never written into an expression:
# each is given a stand-in (#name, #until, ...) and listed in ExpressionAttributeNames, since several of them are
# words DynamoDB reserves. Only the stand-ins an expression uses are listed: DynamoDB refuses one that is not used.

def _s(text: str) -> dict:
    return {"S": text}


def _n(number) -> dict:
    return {"N": str(int(number))}


def get_item(table: str, name: str) -> dict:
    """GetItem: one item by its name, read consistently (what was just written is what is read)."""
    return {"TableName": table, "Key": {"name": _s(name)}, "ConsistentRead": True}


def put_item(table: str, name: str, attributes: dict, until, condition: str = "", names: dict | None = None, values: dict | None = None) -> dict:
    """PutItem: the whole item, in place of whatever was there; only if `condition` holds, when one is given."""
    body = {"TableName": table, "Item": {"name": _s(name), **attributes, **({"until": _n(until)} if until is not None else {})}}
    if condition:
        body.update({"ConditionExpression": condition, "ExpressionAttributeNames": names or {}, "ExpressionAttributeValues": values or {}})
    return body


def delete_item(table: str, name: str, condition: str = "", names: dict | None = None, values: dict | None = None) -> dict:
    """DeleteItem: gone; only if `condition` holds, when one is given."""
    body = {"TableName": table, "Key": {"name": _s(name)}}
    if condition:
        body.update({"ConditionExpression": condition, "ExpressionAttributeNames": names or {}, "ExpressionAttributeValues": values or {}})
    return body


def wipe_items(table: str, names: list) -> dict:
    """BatchWriteItem, for deleting alone: gone, whatever was there. AWS takes no condition with it and answers with nothing of
    what it deleted, so it can neither say nor be asked what an item held. (DeleteItem can: one whose condition fails may be
    answered with the item whole, `ReturnValuesOnConditionCheckFailure`, and no policy can refuse that.)"""
    return {"RequestItems": {table: [{"DeleteRequest": {"Key": {"name": _s(name)}}} for name in names]}}


def add_to_count(table: str, name: str, by: int, until, now: int) -> dict:
    """UpdateItem: add `by` to the counter in one step and answer what it is now. It makes the counter when there
    is none. `until` is set by the first count that names one, and never moved after. Refused (the condition) when the counter has lapsed:
    it is then begun again (`begin_count`)."""
    return {"TableName": table, "Key": {"name": _s(name)},
            "UpdateExpression": "ADD #count :by" + (" SET #until = if_not_exists(#until, :until)" if until is not None else ""),
            "ConditionExpression": "attribute_not_exists(#until) OR #until > :now",
            "ExpressionAttributeNames": {"#count": "count", "#until": "until"},
            "ExpressionAttributeValues": {":by": _n(by), ":now": _n(now), **({":until": _n(until)} if until is not None else {})},
            "ReturnValues": "UPDATED_NEW"}


def begin_count(table: str, name: str, by: int, until, now: int) -> dict:
    """PutItem: a lapsed counter begun again at `by`, only if it is still the lapsed one."""
    return put_item(table, name, {"count": _n(by)}, until, "#until <= :now", {"#until": "until"}, {":now": _n(now)})


# The conditions, in one place.
NOTHING_THERE = "attribute_not_exists(#name) OR #until <= :now"                                   # put_new
THAT_VERSION = "#version = :was AND (attribute_not_exists(#until) OR #until > :now)"              # put_if, and a delete of one version
FREE_OR_MINE = "attribute_not_exists(#name) OR #until <= :now OR #owner = :me"                    # lease
MINE = "#owner = :me"                                                                             # release

WIPED = 25                       # items one BatchWriteItem may name, as AWS has it


class Dynamo:
    """The store in one DynamoDB table. `space` is put before every name, so that several servers can share one
    table and never read each other's: it is this server's own address."""

    def __init__(self, table: str, region: str, space: str = "", access=keep.container_access, opener=signin.straight, clock=time.time, timeout: float = TIMEOUT):
        if not TABLE.fullmatch(table or ""):
            raise ValueError("That is not a DynamoDB table's name.")
        # The opener follows no redirect (signin.straight): DynamoDB answers for itself or not at all.
        self.table, self.region, self.space, self.opener, self.clock, self.timeout = table, region, space, opener, clock, timeout
        self.access = keep.Access(access)

    def __str__(self):
        return "the DynamoDB table this server was given"

    def _ask(self, target: str, body: dict) -> dict:
        """THE REQUEST, whole: one signed POST to DynamoDB in the table's region. `target` is GetItem, PutItem,
        UpdateItem, DeleteItem or BatchWriteItem. _Clash when DynamoDB says the condition did not hold."""
        host, sent = f"dynamodb.{self.region}.amazonaws.com", json.dumps(body).encode("utf-8")
        try:
            headers = keep.sign("POST", host, "/", {"content-type": "application/x-amz-json-1.0", "x-amz-target": "DynamoDB_20120810." + target},
                                hashlib.sha256(sent).hexdigest(), self.region, self.access(), self.access.clock(), service="dynamodb")
        except Exception as e:  # noqa: BLE001  the container's access could not be had: nothing of it is repeated
            raise Unreachable(f"The container's AWS access could not be read ({type(e).__name__}).") from None
        try:
            with self.opener(urllib.request.Request(f"https://{host}/", data=sent, method="POST", headers=headers), timeout=self.timeout) as resp:
                if not 200 <= (getattr(resp, "status", None) or 200) < 300:
                    raise Unreachable("The store did not answer for itself.")
                found = json.loads(resp.read(1_000_000))
        except urllib.error.HTTPError as e:
            # DynamoDB says which refusal it is in `__type`. That one word is read, checked against the words AWS
            # is known to use, and nothing else of the answer is looked at or repeated.
            kind = ""
            try:
                said = json.loads(e.read(4096))
                kind = str(said.get("__type") or "").rsplit("#", 1)[-1] if isinstance(said, dict) else ""
            except Exception:  # noqa: BLE001
                kind = ""
            finally:
                try:
                    e.close()
                except Exception:  # noqa: BLE001
                    pass
            if kind == "ConditionalCheckFailedException":
                raise _Clash from None
            if kind == "ResourceNotFoundException":
                raise Missing("The store's table is not there (ResourceNotFoundException).") from None
            if kind in NEVER and 400 <= e.code < 500:
                raise Refused(f"The store refused ({kind}).") from None
            no = Unreachable(f"The store will not just now ({kind if kind in KNOWN else 'HTTP ' + str(e.code)}).")
            no.throttled = kind in ("ProvisionedThroughputExceededException", "ThrottlingException", "RequestLimitExceeded")
            raise no from None
        except (StoreError, _Clash):
            raise
        except Exception as e:  # noqa: BLE001  out of reach, too slow, or an answer that is not DynamoDB's
            raise Unreachable(f"The store could not be reached ({type(e).__name__}).") from None
        if not isinstance(found, dict):
            raise Unreachable("The store's answer could not be read.")
        return found

    def _name(self, key: str) -> str:
        return (self.space + "|" if self.space else "") + key

    def _now(self) -> int:
        return int(self.clock())                         # whole seconds, rounded down: `until` is rounded up, so nothing lapses early

    def get(self, key: str) -> Item | None:
        _fair(key)
        one = self._ask("GetItem", get_item(self.table, self._name(key))).get("Item")
        try:
            if not isinstance(one, dict) or "value" not in one:
                return None
            until = int(one["until"]["N"]) if "until" in one else None
            if until is not None and until <= self.clock():      # lapsed: not there, whether or not DynamoDB has removed it yet
                return None
            value = json.loads(one["value"]["S"])
            return Item(value, str(one["version"]["S"]), until) if isinstance(value, dict) else None
        except (KeyError, TypeError, ValueError, RecursionError):
            # DynamoDB answered, with an item that is not one this store wrote: an attribute missing or of another
            # type, text that is not JSON, or JSON nested deeper than can be read (Python stops that at once, at its
            # recursion limit: it never takes long, and an item is 400 KB at most).
            raise unusable() from None

    def there(self, key: str) -> bool:
        """False only when DynamoDB answered that nothing is under that name: its whole answer is then `{}`. Unreachable
        for an answer that is neither that nor an item."""
        _fair(key)
        found = self._ask("GetItem", get_item(self.table, self._name(key)))
        if "Item" not in found and found != {}:
            raise Unreachable("The store's answer could not be read.")
        return "Item" in found

    def _put(self, key: str, value: dict, until, condition: str = "", names: dict | None = None, values: dict | None = None) -> str | None:
        text, version = _fair(key, value), secrets.token_hex(8)
        try:
            self._ask("PutItem", put_item(self.table, self._name(key), {"value": _s(text), "version": _s(version)}, _ends(until), condition, names, values))
        except _Clash:
            return None
        return version

    def put(self, key: str, value: dict, until=None) -> str:
        return self._put(key, value, until)

    def put_new(self, key: str, value: dict, until=None) -> str | None:
        return self._put(key, value, until, NOTHING_THERE, {"#name": "name", "#until": "until"}, {":now": _n(self._now())})

    def put_if(self, key: str, value: dict, version: str, until=None) -> str | None:
        return self._put(key, value, until, THAT_VERSION, {"#version": "version", "#until": "until"}, {":was": _s(str(version)), ":now": _n(self._now())})

    def delete(self, key: str, version: str | None = None) -> bool:
        _fair(key)
        try:
            if version is None:
                self._ask("DeleteItem", delete_item(self.table, self._name(key)))
            else:
                self._ask("DeleteItem", delete_item(self.table, self._name(key), THAT_VERSION, {"#version": "version", "#until": "until"},
                                                    {":was": _s(str(version)), ":now": _n(self._now())}))
        except _Clash:
            return False
        return True

    def wipe(self, keys: list) -> None:
        """Delete these (WIPED at most, each once), for a role that may do no more than that (`wipe_items`)."""
        for key in keys:
            _fair(key)
        left = self._ask("BatchWriteItem", wipe_items(self.table, [self._name(key) for key in keys])).get("UnprocessedItems")
        if left:                                         # AWS leaves some for another time when it is busy: whoever asked asks again
            raise Unreachable("The store did not delete all it was asked to.")

    def count(self, key: str, by: int = 1, until=None) -> int:
        _fair(key)
        name, until = self._name(key), _ends(until)
        if not by:                                       # only asked what it is: a read, and nothing is made
            one = self._ask("GetItem", get_item(self.table, name)).get("Item")
            try:
                lapsed = isinstance(one, dict) and "until" in one and int(one["until"]["N"]) <= self.clock()
                return int(one["count"]["N"]) if isinstance(one, dict) and "count" in one and not lapsed else 0
            except (KeyError, TypeError, ValueError):
                raise Unreachable("The store's answer could not be read.") from None
        for _ in range(4):
            try:
                found = self._ask("UpdateItem", add_to_count(self.table, name, by, until, self._now()))
                return int(found["Attributes"]["count"]["N"])
            except _Clash:
                pass                                     # the counter there has lapsed: begun again, unless somebody else just did
            except (KeyError, TypeError, ValueError):
                raise Unreachable("The store's answer could not be read.") from None
            try:
                self._ask("PutItem", begin_count(self.table, name, by, until, self._now()))
                return int(by)
            except _Clash:
                pass
        raise Unreachable("The store could not count just now.")

    def lease(self, key: str, owner: str, seconds: float) -> bool:
        _fair(key)
        try:
            self._ask("PutItem", put_item(self.table, self._name(key), {"owner": _s(str(owner))}, _ends(self.clock() + seconds), FREE_OR_MINE,
                                          {"#name": "name", "#until": "until", "#owner": "owner"}, {":now": _n(self._now()), ":me": _s(str(owner))}))
        except _Clash:
            return False
        return True

    def leased(self, key: str) -> bool:
        _fair(key)
        one = self._ask("GetItem", get_item(self.table, self._name(key))).get("Item")
        try:
            return isinstance(one, dict) and "owner" in one and int(one["until"]["N"]) > self.clock()      # (a lease always has an ending)
        except (KeyError, TypeError, ValueError):
            raise Unreachable("The store's answer could not be read.") from None

    def release(self, key: str, owner: str) -> bool:
        _fair(key)
        try:
            self._ask("DeleteItem", delete_item(self.table, self._name(key), MINE, {"#owner": "owner"}, {":me": _s(str(owner))}))
        except _Clash:
            return False
        return True


def named(where: str, environ=os.environ, space: str = "", access=keep.container_access) -> Dynamo:
    """`--store dynamodb://TABLE`. The region is AWS_REGION's, the container's own. ValueError, with words safe to
    show, when it cannot be used. `access`: where the AWS access comes from (the container's own, unless the records
    command, served.py, hands it another)."""
    found = NAMED.fullmatch(where or "")
    if not found:
        raise ValueError("--store takes dynamodb://TABLE: the name of a DynamoDB table.")
    region = environ.get("AWS_REGION") or environ.get("AWS_DEFAULT_REGION") or ""
    if not keep.REGION.fullmatch(region):
        raise ValueError("--store needs AWS_REGION to say which region the table is in.")
    return Dynamo(found.group(1), region, space, access=access)
