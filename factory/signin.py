"""Signing in with GitHub, for an app that has no access of its own. There are two ways, and both end the same:
the app is handed a token that is THAT PERSON'S access, and everything it reads or does is read or done as them.

WITH A CODE (GitHub's device flow). The app shows a short code; the person types it in at github.com and approves.
No secret is involved: the app is known to GitHub by a public client id alone (a GitHub App registered with
"Enable Device Flow"), and there is no address for GitHub to call back, so the same sign-in works on a person's
own machine and on a hosted copy.

    begin(client_id)                 ask GitHub for a code to show: {user_code, verification_uri, interval, ...}
    finish(client_id, device_code)   ask whether the person has approved yet: waiting, slow, expired, refused, or
                                     ok with the token

WITH ONE CLICK (GitHub's web flow), for a hosted copy that has been given the app's client secret. The person's
browser is sent to github.com, they approve there (or GitHub already knows they have), and GitHub sends the
browser back to the app's own address with a short-lived code, which the app swaps for the token. The swap needs
the secret. The browser carries a `state` only this sign-in knows, and the swap carries the other half of a
puzzle set at the start (PKCE), so a code that strays is of no use to anybody else.

    challenge()                                              a new (verifier, challenge) pair
    authorize_url(client_id, redirect_uri, state, challenge) where to send the browser
    exchange(client_id, secret, code, redirect_uri, verifier)  the code for the token; None when GitHub says no

AND TO GO ON. A GitHub App's token lasts eight hours, and comes with a refresh token that buys the next pair
once and once only:

    renew(client_id, refresh_token, secret)   the next pair; None when GitHub says no. A token that came by a code
                                              needs no secret; one that came by one click needs it.

WHAT THE TOKEN CAN REACH. A GitHub App's user token reaches only what both the person and the app may reach: the
app must be installed on the repository, with the permissions it was registered with. A person who signs in for a
project the app is not installed on gets "cannot be read", in words.

THE TOKEN IS THE PERSON'S. It is held in memory by the server for as long as their session lasts, is never written
to disk or to a log, and never reaches the page. The refresh token GitHub sends with it is held the same way, with
one exception that is off unless asked for: a hosted server told to keep people signed in across a restart
(stay.py) keeps the refresh token, and only that, outside its memory, locked by AWS KMS. It is never in a log or on
the page there either. A hosted server whose copies share a store (shared.py) keeps both tokens in that store,
locked by AWS KMS, so that any copy can answer for a session: also off unless asked for.

THE SECRET IS THE APP'S. It is sent to GitHub's one token address and nowhere else. Nothing here ever puts it, a
token, or anything GitHub answered into an error's words.

NO REDIRECT IS FOLLOWED. GitHub's two addresses answer for themselves. If one of them ever answered "go and ask
over there", the answer from over there would not be GitHub's, so nothing is asked there and the sign-in fails
(`straight`).
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request

DEVICE = "https://github.com/login/device/code"
AUTHORIZE = "https://github.com/login/oauth/authorize"
TOKEN = "https://github.com/login/oauth/access_token"
GRANT = "urn:ietf:params:oauth:grant-type:device_code"
CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{8,80}")
SECRET = re.compile(r"[!-~]{16,255}")                    # the shape of a client secret: one unbroken run of plain characters
CODE = re.compile(r"[!-~]{1,255}")                       # ...and of the code GitHub sends the browser back with
WAITING, SLOW, EXPIRED, REFUSED, OK = "waiting", "slow", "expired", "refused", "ok"


class SignInError(Exception):
    """GitHub could not be asked, or its answer made no sense. The message is safe to show."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None                                      # followed nowhere: the redirect is then an HTTPError like any other refusal


_straight = urllib.request.build_opener(_NoRedirect)


def straight(req, timeout: float = 30):
    """Ask one address and take its own answer: a redirect is not followed, it is a failure (HTTPError). Every
    request to GitHub's device-code and token addresses goes through here unless a caller hands in its own."""
    return _straight.open(req, timeout=timeout)


def _post(url: str, fields: dict, opener, doing: str = "start a sign-in") -> dict:
    req = urllib.request.Request(url, method="POST", data=urllib.parse.urlencode(fields).encode(),
                                 headers={"Accept": "application/json", "Content-Type": "application/x-www-form-urlencoded", "User-Agent": "factory"})
    try:
        with opener(req, timeout=30) as resp:
            if not 200 <= (getattr(resp, "status", None) or 200) < 300:      # an opener that hands back a redirect as an answer: not GitHub's answer
                raise SignInError("GitHub could not be reached to sign in. Try again in a moment.")
            found = json.loads(resp.read())
    except urllib.error.HTTPError as e:
        try:
            e.close()                                    # whatever it carried is not read
        except Exception:  # noqa: BLE001
            pass
        raise SignInError(f"GitHub would not {doing} (HTTP {e.code}). The app's client id may be wrong, or its device flow switched off." if doing == "start a sign-in"
                          else f"GitHub would not {doing} (HTTP {e.code}). Try again in a moment.") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise SignInError("GitHub could not be reached to sign in. Try again in a moment.") from None
    if not isinstance(found, dict):
        raise SignInError("GitHub's answer to the sign-in could not be read.")
    return found


def begin(client_id: str, opener=straight) -> dict:
    """A code for the person to type in at GitHub. `device_code` is for the server alone: it is what `finish` asks with."""
    found = _post(DEVICE, {"client_id": client_id}, opener)
    code, user, where = found.get("device_code"), found.get("user_code"), found.get("verification_uri")
    if not (isinstance(code, str) and code and isinstance(user, str) and user and isinstance(where, str) and where.startswith("https://github.com/")):
        raise SignInError("GitHub would not start a sign-in: the app's client id may be wrong, or its device flow switched off.")
    number = lambda v, least, most, otherwise: v if type(v) is int and least <= v <= most else otherwise      # noqa: E731
    return {"device_code": code, "user_code": user[:20], "verification_uri": where,
            "interval": number(found.get("interval"), 1, 60, 5), "expires_in": number(found.get("expires_in"), 60, 3600, 900)}


def _pair(found: dict) -> dict | None:
    """What GitHub's token address handed over: {"token", "lasts", "refresh", "refresh_lasts"}, or None when it
    handed over no token. `lasts` is None for a token that does not lapse; `refresh` is None when there is nothing
    to renew it with."""
    token = found.get("access_token")
    if not (isinstance(token, str) and token):
        return None
    seconds = lambda v: v if type(v) is int and v > 0 else None      # noqa: E731
    refresh = found.get("refresh_token")
    refresh = refresh if isinstance(refresh, str) and refresh else None
    return {"token": token, "lasts": seconds(found.get("expires_in")), "refresh": refresh, "refresh_lasts": seconds(found.get("refresh_token_expires_in")) if refresh else None}


def finish(client_id: str, device_code: str, opener=straight) -> tuple[str, str | None, int | None, dict | None]:
    """(how it stands, the person's token when ok, how many seconds the token lasts when GitHub says, and the
    whole of what was handed over when ok: `_pair`)."""
    found = _post(TOKEN, {"client_id": client_id, "device_code": device_code, "grant_type": GRANT}, opener)
    pair = _pair(found)
    if pair:
        return OK, pair["token"], pair["lasts"], pair
    return {"authorization_pending": WAITING, "slow_down": SLOW, "expired_token": EXPIRED, "access_denied": REFUSED}.get(found.get("error"), EXPIRED), None, None, None


def challenge() -> tuple[str, str]:
    """(a verifier only this server knows, the challenge made from it that GitHub is shown): PKCE, S256."""
    verifier = secrets.token_urlsafe(48)
    return verifier, base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def authorize_url(client_id: str, redirect_uri: str, state: str, code_challenge: str) -> str:
    """Where the person's browser is sent to approve. Made only of what this server chose."""
    return AUTHORIZE + "?" + urllib.parse.urlencode({"client_id": client_id, "redirect_uri": redirect_uri, "state": state,
                                                     "code_challenge": code_challenge, "code_challenge_method": "S256"})


def exchange(client_id: str, secret: str, code: str, redirect_uri: str, verifier: str, opener=straight) -> dict | None:
    """The code GitHub sent the browser back with, swapped for the person's token (`_pair`). None when GitHub
    will not: the code was used already, is too old, or is not this sign-in's."""
    return _pair(_post(TOKEN, {"client_id": client_id, "client_secret": secret, "code": code, "redirect_uri": redirect_uri, "code_verifier": verifier}, opener, "finish the sign-in"))


def renew(client_id: str, refresh_token: str, secret: str | None = None, opener=straight) -> dict | None:
    """The next token and the next refresh token (`_pair`), bought with this one, which is then spent. None when
    GitHub says no: the sign-in is over. SignInError when GitHub could not be asked, which says nothing either way.
    `secret` is for a token that came by one click; one that came by a code is renewed without."""
    fields = {"client_id": client_id, "grant_type": "refresh_token", "refresh_token": refresh_token, **({"client_secret": secret} if secret else {})}
    return _pair(_post(TOKEN, fields, opener, "renew the sign-in"))


def revoke(client_id: str, secret: str, token: str, opener=straight) -> None:
    """End ONE token, for good. Never the person's whole permission for the app (`/grant`), which would sign them out
    everywhere. SignInError when GitHub could not be asked; a token GitHub does not know any more is ended already."""
    known = base64.b64encode(f"{client_id}:{secret}".encode("ascii")).decode("ascii")
    req = urllib.request.Request(f"https://api.github.com/applications/{urllib.parse.quote(client_id, safe='')}/token", method="DELETE",
                                 data=json.dumps({"access_token": token}).encode(),
                                 headers={"Authorization": f"Basic {known}", "Accept": "application/vnd.github+json", "Content-Type": "application/json",
                                          "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "factory"})
    try:
        with opener(req, timeout=10):
            return
    except urllib.error.HTTPError as e:
        code = e.code
        e.close()
        if code in (404, 422):
            return
    except Exception:  # noqa: BLE001  nothing of what was sent is repeated
        pass
    raise SignInError("GitHub could not be asked to end that access just now.") from None
