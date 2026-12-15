"""THE BUILDER'S TOKEN FROM A TOKEN ADDRESS (docs/BUILDER.md, "A token from a token address"): an optional way for the
builder's record job to get the token it opens pull requests with, each time it runs, instead of a stored secret.

    python3 -m factory.builder_pass --address https://HOST/PATH

What it does, in this order, and nothing else:

1. THE ADDRESS is checked: https, a host, no user or password, no query and no fragment, at most 500 characters. It
   comes from the `token_address` input of the workflow file on the default branch, never from anything a run is
   handed (an issue, a pull request, a manual run's inputs).
2. GITHUB'S IDENTITY TOKEN for this job is asked for, with the address itself as its audience (so a token made for
   one address is of no use at any other), from the runner's own ACTIONS_ID_TOKEN_REQUEST_URL with its
   ACTIONS_ID_TOKEN_REQUEST_TOKEN (the job needs `id-token: write`). It is masked in the log at once.
3. IT IS SENT TO THE ADDRESS and to nowhere else: one POST, the identity token as `Authorization: Bearer`, no body. A
   redirect is never followed.
4. THE ANSWER, 200 and {"token": TOKEN, ...}, must hold a token of plain letters, digits and underscores, 20 to 255 of
   them. It is masked in the log BEFORE anything else is done with it, then written as the step's output `token` (in
   $GITHUB_OUTPUT, for the job's later steps alone).

Anything else (no address, an address of another form, no identity token to be had, the address refusing or not
answering, an answer of another form): a warning that says which, in fixed words, and no output: the job then goes on
exactly as it does with no `builder_token` (the workflow's own token). Neither token is ever printed. The script uses
the standard library alone.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

LONGEST_ADDRESS = 500
TOKEN = re.compile(r"[A-Za-z0-9_]{20,255}")
IDENTITY = re.compile(r"[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+")
TIMEOUT = 20                     # seconds, for each request
LARGEST_ANSWER = 64 * 1024


class PassError(Exception):
    """Why no token: a fixed sentence, never anything from an answer."""


def checked(address) -> str:
    """The address as given, when it is one this takes: https, a host, nothing else but a path."""
    if not isinstance(address, str) or not address or len(address) > LONGEST_ADDRESS or any(c.isspace() for c in address):
        raise PassError("The token address is not set, or not one address.")
    parts = urllib.parse.urlsplit(address)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment or "@" in parts.netloc:
        raise PassError("The token address must be https://HOST/PATH, with no user, query or fragment.")
    return address


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):   # noqa: D102
        raise PassError("The token address answered with a redirect, which is never followed.")


def _open(request):
    opener = urllib.request.build_opener(_NoRedirect)
    return opener.open(request, timeout=TIMEOUT)


def mask(value: str, out=None) -> None:
    """Tell GitHub Actions to hide `value` in the log from here on."""
    print(f"::add-mask::{value}", file=out or sys.stdout, flush=True)


def identity(audience: str, environ=os.environ, opener=_open, out=None) -> str:
    """GitHub's identity token for this job, for `audience`; masked before it is returned."""
    url, bearer = environ.get("ACTIONS_ID_TOKEN_REQUEST_URL") or "", environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN") or ""
    if not url.startswith("https://") or not bearer:
        raise PassError("No identity token can be had in this job: give it `id-token: write`.")
    joined = url + ("&" if "?" in url else "?") + urllib.parse.urlencode({"audience": audience})
    request = urllib.request.Request(joined, headers={"Authorization": "Bearer " + bearer, "Accept": "application/json"}, method="GET")
    try:
        with opener(request) as answer:
            said = json.loads(answer.read(LARGEST_ANSWER).decode("utf-8"))
    except PassError:
        raise
    except Exception:  # noqa: BLE001  nothing of it is repeated
        raise PassError("GitHub gave no identity token for this job.") from None
    value = said.get("value") if isinstance(said, dict) else None
    if not isinstance(value, str) or not IDENTITY.fullmatch(value):
        raise PassError("GitHub gave no identity token for this job.")
    mask(value, out)
    return value


def fetch(address: str, environ=os.environ, opener=_open, out=None) -> str:
    """The builder's token from `address`, masked before it is returned."""
    address = checked(address)
    token = identity(address, environ, opener, out)
    request = urllib.request.Request(address, data=b"", headers={"Authorization": "Bearer " + token, "Accept": "application/json"}, method="POST")
    try:
        with opener(request) as answer:
            status = answer.status
            body = answer.read(LARGEST_ANSWER)
    except PassError:
        raise
    except urllib.error.HTTPError as e:
        raise PassError(f"The token address refused (status {int(e.code)}).") from None
    except Exception:  # noqa: BLE001
        raise PassError("The token address did not answer.") from None
    try:
        said = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        said = None
    given = said.get("token") if status == 200 and isinstance(said, dict) else None
    if not isinstance(given, str) or not TOKEN.fullmatch(given):
        raise PassError("The token address gave no token of the expected form.")
    mask(given, out)
    return given


def main(argv=None, environ=os.environ, opener=_open, out=None) -> int:
    parser = argparse.ArgumentParser(prog="factory.builder_pass")
    parser.add_argument("--address", required=True)
    args = parser.parse_args(argv)
    try:
        token = fetch(args.address, environ, opener, out)
    except PassError as e:
        print(f"::warning::Builder: no token from the token address: {e} The builder goes on with the workflow's own token.", file=out or sys.stdout)
        return 0
    path = environ.get("GITHUB_OUTPUT") or ""
    if not path:
        print("::warning::Builder: no step output to write the token to; going on with the workflow's own token.", file=out or sys.stdout)
        return 0
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"token={token}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
