"""Signing in with GitHub, for an app that has no access of its own: GitHub's device flow.

The app shows a short code; the person types it in at github.com and approves; the app is then handed a token that
is THAT PERSON'S access, and everything it reads or does is read or done as them. No secret is involved: the app is
known to GitHub by a public client id alone (a GitHub App registered with "Enable Device Flow"), and there is no
address for GitHub to call back, so the same sign-in works on a person's own machine and on a hosted copy.

    begin(client_id)                 ask GitHub for a code to show: {user_code, verification_uri, interval, ...}
    finish(client_id, device_code)   ask whether the person has approved yet: waiting, slow, expired, refused, or
                                     ok with the token

WHAT THE TOKEN CAN REACH. A GitHub App's user token reaches only what both the person and the app may reach: the
app must be installed on the repository, with the permissions it was registered with. A person who signs in for a
project the app is not installed on gets "cannot be read", in words.

THE TOKEN IS THE PERSON'S. It is held in memory by the server for as long as their session lasts, is never written
to disk or to a log, and never reaches the page. The refresh token GitHub may send with it is not kept: when the
token lapses (GitHub's choice, a few hours) the person signs in again.
"""
from __future__ import annotations

import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request

DEVICE = "https://github.com/login/device/code"
TOKEN = "https://github.com/login/oauth/access_token"
GRANT = "urn:ietf:params:oauth:grant-type:device_code"
CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{8,80}")
WAITING, SLOW, EXPIRED, REFUSED, OK = "waiting", "slow", "expired", "refused", "ok"


class SignInError(Exception):
    """GitHub could not be asked, or its answer made no sense. The message is safe to show."""


def _post(url: str, fields: dict, opener) -> dict:
    req = urllib.request.Request(url, method="POST", data=urllib.parse.urlencode(fields).encode(),
                                 headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "factory"})
    try:
        with opener(req, timeout=30) as resp:
            found = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        raise SignInError(f"GitHub would not start a sign-in (HTTP {e.code}). The app's client id may be wrong, or its device flow switched off.") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise SignInError("GitHub could not be reached to sign in. Try again in a moment.") from None
    if not isinstance(found, dict):
        raise SignInError("GitHub's answer to the sign-in could not be read.")
    return found


def begin(client_id: str, opener=urllib.request.urlopen) -> dict:
    """A code for the person to type in at GitHub. `device_code` is for the server alone: it is what `finish` asks with."""
    found = _post(DEVICE, {"client_id": client_id}, opener)
    code, user, where = found.get("device_code"), found.get("user_code"), found.get("verification_uri")
    if not (isinstance(code, str) and code and isinstance(user, str) and user and isinstance(where, str) and where.startswith("https://github.com/")):
        raise SignInError("GitHub would not start a sign-in: the app's client id may be wrong, or its device flow switched off.")
    number = lambda v, least, most, otherwise: v if type(v) is int and least <= v <= most else otherwise      # noqa: E731
    return {"device_code": code, "user_code": user[:20], "verification_uri": where,
            "interval": number(found.get("interval"), 1, 60, 5), "expires_in": number(found.get("expires_in"), 60, 3600, 900)}


def finish(client_id: str, device_code: str, opener=urllib.request.urlopen) -> tuple[str, str | None, int | None]:
    """(how it stands, the person's token when ok, how many seconds the token lasts when GitHub says)."""
    found = _post(TOKEN, {"client_id": client_id, "device_code": device_code, "grant_type": GRANT}, opener)
    token = found.get("access_token")
    if isinstance(token, str) and token:
        lasts = found.get("expires_in")
        return OK, token, lasts if type(lasts) is int and lasts > 0 else None
    return {"authorization_pending": WAITING, "slow_down": SLOW, "expired_token": EXPIRED, "access_denied": REFUSED}.get(found.get("error"), EXPIRED), None, None
