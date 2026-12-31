"""What role a signed-in person holds in an organisation, on a hosted floor that has an account service: asked of the
service's ROLE OFFICE, a function of its own, and only for an organisation that uses roles.

LOADED IN app.build ALONE, and only by a floor given FACTORY_ROLES (tests/test_roles.py). A floor without it loads
nothing here, asks nobody, and is exactly as it was.

IT IS SHOWN, AND NOTHING OBEYS IT YET. The one use is the person's own role on "People and roles" (app.Floors.role).
Who may use the floor is still GitHub's answer and nothing else. When roles are obeyed, A ROLE ONLY NARROWS: no answer
here, `owner` included, will allow anything GitHub does not.

FACTORY_ROLES names the office's function, NAME-roles. The service's own table is then NAME. In this order:

    1. THE MARK, read here, always the newest copy: is there an item `roleson/ACCOUNT_NUMBER` in the service's table?
       It says that the account uses roles, and holds nothing about any person.
         not there         OFF. The office is not called, so its faults never touch an organisation without roles
         there             whatever it holds: 2
         cannot be read    UNKNOWN
    2. THE OFFICE, asked with the person's own GitHub access token: a direct call that waits for its answer.
         owner, manager, member, none    that
         anything else at all            UNKNOWN: no answer, a failure, another shape, and `off`, which a mark that is
                                         there contradicts (a record that is missing is the office's own `unknown`)

UNKNOWN IS CLOSED: it is never taken as "off", nor as any role.

THE ACCOUNT is its GitHub number, never its name alone: a name can be given up and taken by somebody else.

THE TOKEN: only a GitHub App's access token is sent (`ghu_`; never `ghr_`, the refresh token), only to the office, in
the body of a request AWS signs for. It is never kept, logged, or put in an error. What went wrong is a fixed word and
the account's number, in the log. NOTHING IS SENT TWICE: a call that failed is not made again by itself.
"""
from __future__ import annotations

import hashlib
import json
import re
import urllib.request

from . import keep, signin

OFF, OWNER, MANAGER, MEMBER, NONE, UNKNOWN = "off", "owner", "manager", "member", "none", "unknown"
HELD = (OWNER, MANAGER, MEMBER, NONE)                    # what the office may say of a person where roles are on
KEPT_SECONDS = 300               # how long an answer is shown again without asking (app.Floors.role), in one copy's memory
UNKNOWN_SECONDS = 5              # ... and UNKNOWN: a fault that passes is not remembered for minutes
TIMEOUT = 9                      # seconds the office is waited for: it answers within five of its own, and is stopped at eight
LARGEST = 1000                   # bytes of its answer: it is one word
FUNCTION = re.compile(r"([A-Za-z0-9_-]{3,58})-roles")
SPACE = "signup"                 # every name in the service's table begins with this (its own setting, the same for every one)
TOKEN = re.compile(r"ghu_[A-Za-z0-9_.\-]{16,4092}")
LOGIN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}")      # an account's name, by the floor's own rule (reach.ACCOUNT; tests/test_roles.py holds them equal)


def table_of(function: str) -> str:
    """The service's own table, by the office's function (above). ValueError when that is not such a name."""
    found = FUNCTION.fullmatch(function or "")
    if not found:
        raise ValueError("not a role office's name")
    return found.group(1)


def number(value) -> bool:
    return type(value) is int and 0 < value < 10 ** 19


class Roles:
    """The two questions above, for one floor. `store`: the service's table (store.Dynamo, under SPACE), of which only
    the marks are read. It keeps nothing of any answer: that is each person's own (app.Floors.role)."""

    def __init__(self, function: str, store, region: str, access=keep.container_access, opener=signin.straight, say=None):
        table_of(function)
        self.function, self.store, self.region, self.opener = function, store, region, opener
        self.access, self.say = keep.Access(access), say or (lambda text: None)

    def __repr__(self) -> str:
        return "<roles>"

    def _unknown(self, account, word: str) -> str:
        self.say(f"roles.{word} {account if number(account) else '-'}")
        return UNKNOWN

    def ask(self, account: int, login: str, token: str) -> str:
        """What the holder of `token` is in the account `account` (its GitHub number; `login`, its name now): OFF,
        OWNER, MANAGER, MEMBER, NONE, or UNKNOWN. It never raises."""
        if not number(account) or not isinstance(login, str) or not LOGIN.fullmatch(login):
            return self._unknown(account, "account")
        try:
            if not self.store.there(f"roleson/{account}"):
                return OFF
        except Exception:  # noqa: BLE001  whatever went wrong, it is not "off", and nothing of it is repeated
            return self._unknown(account, "mark")
        if not isinstance(token, str) or not TOKEN.fullmatch(token):
            return self._unknown(account, "token")
        try:
            said = self._office({"who": {"account": account, "login": login, "token": token}})
        except Exception:  # noqa: BLE001  as above: what was sent may be in it
            return self._unknown(account, "office")
        if type(said) is not dict or set(said) != {"who"} or type(said["who"]) is not str or said["who"] not in HELD:
            return self._unknown(account, "answer")
        return said["who"]

    def _office(self, question: dict):
        """THE REQUEST, whole: one signed call of the office's function that waits for its answer (the Lambda API
        Reference: Invoke, invocation type RequestResponse). `X-Amz-Function-Error` marks an answer that is a
        failure's description: that is never read.

            POST https://lambda.REGION.amazonaws.com/2015-03-31/functions/FUNCTION/invocations"""
        sent = json.dumps(question).encode()
        host, path = f"lambda.{self.region}.amazonaws.com", f"/2015-03-31/functions/{self.function}/invocations"
        headers = keep.sign("POST", host, path, {"content-type": "application/json", "x-amz-invocation-type": "RequestResponse"}, hashlib.sha256(sent).hexdigest(),
                            self.region, self.access(), self.access.clock(), service="lambda")
        with self.opener(urllib.request.Request(f"https://{host}{path}", data=sent, method="POST", headers=headers), timeout=TIMEOUT) as resp:
            if getattr(resp, "status", None) != 200 or resp.headers.get("X-Amz-Function-Error"):
                raise OSError("no answer")
            body = resp.read(LARGEST + 1)
        if len(body) > LARGEST:
            raise OSError("too large")
        return json.loads(body)
