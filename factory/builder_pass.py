"""THE BUILDER'S TOKEN FROM A TOKEN ADDRESS (docs/BUILDER.md, "A token from a token address"), for the workflow
.github/workflows/builder-with-pass.yml alone (builder.yml never runs it):

    python3 -m factory.builder_pass --address https://HOST/PATH            the record job: be handed the token
    python3 -m factory.builder_pass --check --address https://HOST/PATH    the ask job: will this run be given one?
    python3 -m factory.builder_pass --for merger --address https://HOST/PATH   the merger (merger-with-pass.yml): see THE MERGER

The workflow runs it only from its own commit of this project (its step `own`, written in the workflow file, finds
that commit from the job's identity token before anything else and checks it out; there is no factory_ref there).

What it does, in this order, and nothing else:

1. THE ADDRESS is checked: https, a host, no user or password, no query and no fragment, at most 500 characters. It
   comes from the `token_address` input of the workflow file on the default branch, never from anything a run is
   handed (an issue, a pull request, a manual run's inputs).
2. GITHUB'S IDENTITY TOKEN for this job is asked for, with the address itself as its audience (so a token made for
   one address is of no use at any other), from the runner's own ACTIONS_ID_TOKEN_REQUEST_URL with its
   ACTIONS_ID_TOKEN_REQUEST_TOKEN (the job needs `id-token: write`). It is masked in the log at once.
3. IT IS SENT TO THE ADDRESS and to nowhere else: one POST, the identity token as `Authorization: Bearer`, an empty
   body (or, with --check, exactly `{"check":true}`). A redirect is never followed.
4. THE ANSWER. A token: 200 and {"token": TOKEN, ...}, with a token of GitHub's installation form, `ghs_` and then
   16 to 4092 letters, digits, underscores, dots and dashes (v0.120.1: GitHub's real ones are far longer than 255 and
   hold dots and dashes; see TOKEN), one line with no space, masked in the log WHOLE, as one value, BEFORE anything
   else is done with it, then written as the step's output `token` ($GITHUB_OUTPUT, for the job's later steps alone). A check: 200 and exactly {"ready": true}, and nothing written.

ANYTHING ELSE (no address, an address of another form, no identity token to be had, the address refusing or not
answering, an answer of another form) STOPS THE RUN: one line, `::error::`, in fixed words, and exit 1. It never goes
on as the workflow's own token. Neither token is ever printed. The standard library alone.

THE MERGER (v0.120.6, `--for merger`, .github/workflows/merger-with-pass.yml alone): its run has already looked after
what is set, with the workflow's own token, before it asks. A pass REFUSED with 403 (the owner has not switched the
merger's pass on) or 429 (asked too often) ends its asking quietly: one plain line, no `::error::`, exit 0, no token,
and the step's output `given=no`, so the step that would set new ones does not run. Anything else above, any other
refusal included (v0.122.0: a mistyped address, a rejected token, a malformed request), still stops the run, in the
merger's own words, so that a broken setup never looks like a pass merely switched off. The builder's behaviour is unchanged.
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
# v0.120.1: GitHub's real installation tokens, as a token address hands them on, are `ghs_` and then a long value of
# letters, digits, `_`, `.` and `-` (one was 390 characters on 24 December 2026; the earlier 255-character bound refused
# every one). The bound, 4096 in all, is generous above that and well inside what the answer (LARGEST_ANSWER), a step's
# output and an HTTP Authorization header take; the form is still one unbroken line: no space, no control character.
TOKEN = re.compile(r"ghs_[A-Za-z0-9_.\-]{16,4092}")
IDENTITY = re.compile(r"[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+")
TIMEOUT = 20                     # seconds, for each request
LARGEST_ANSWER = 64 * 1024
CHECK = b'{"check":true}'


class PassError(Exception):
    """Why no token: a fixed sentence, never anything from an answer."""


QUIET = (403, 429)               # v0.122.0: the refusals that mean "not given now" (switched off, or asked too often)


class Refused(PassError):
    """v0.120.6: the address answered, and said no: for the merger, a pass not given, not a fault. v0.122.0: only 403
    (not switched on) and 429 (asked too often); any other answer (a mistyped address, a rejected token, a malformed
    request) is a broken setup, and stays loud."""

    def __init__(self, status: int):
        super().__init__(f"The token address refused (status {status}).")
        self.status = status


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
        raise PassError("No identity token can be had in this job: its caller must grant `id-token: write`.")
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


def _ask(address: str, body: bytes, environ, opener, out):
    address = checked(address)
    token = identity(address, environ, opener, out)
    headers = {"Authorization": "Bearer " + token, "Accept": "application/json", **({"Content-Type": "application/json"} if body else {})}
    request = urllib.request.Request(address, data=body, headers=headers, method="POST")
    try:
        with opener(request) as answer:
            status, raw = answer.status, answer.read(LARGEST_ANSWER)
    except PassError:
        raise
    except urllib.error.HTTPError as e:
        e.close()                                        # its code is all that is read: nothing is left open
        if int(e.code) in QUIET:
            raise Refused(int(e.code)) from None
        raise PassError(f"The token address refused (status {int(e.code)}).") from None
    except Exception:  # noqa: BLE001
        raise PassError("The token address did not answer.") from None
    try:
        said = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, AttributeError):
        said = None
    return status, said


def fetch(address: str, environ=os.environ, opener=_open, out=None) -> str:
    """The builder's token from `address`, masked before it is returned."""
    status, said = _ask(address, b"", environ, opener, out)
    given = said.get("token") if status == 200 and isinstance(said, dict) else None
    if not isinstance(given, str) or not TOKEN.fullmatch(given):
        raise PassError("The token address gave no token of the expected form.")
    mask(given, out)
    return given


def check(address: str, environ=os.environ, opener=_open, out=None) -> None:
    """Will this run be given a pass? Nothing is handed over; anything but exactly {"ready": true} is no."""
    status, said = _ask(address, CHECK, environ, opener, out)
    if status != 200 or said != {"ready": True}:
        raise PassError("The token address says this run would not be given a pass.")


def main(argv=None, environ=os.environ, opener=_open, out=None) -> int:
    parser = argparse.ArgumentParser(prog="factory.builder_pass")
    parser.add_argument("--address", required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--for", dest="whose", choices=("builder", "merger"), default="builder")
    args = parser.parse_args(argv)
    try:
        if args.check:
            check(args.address, environ, opener, out)
            return 0
        token = fetch(args.address, environ, opener, out)
        path = environ.get("GITHUB_OUTPUT") or ""
        if not path:
            raise PassError("There is no step output to hand the token on in.")
    except PassError as e:
        if isinstance(e, Refused) and args.whose == "merger" and not args.check:
            path = environ.get("GITHUB_OUTPUT") or ""
            if path:                                     # (the step that would set new ones then does not run)
                with open(path, "a", encoding="utf-8") as f:
                    f.write("given=no\n")
            print(f"Nothing new is set to merge by itself this run: the merger's pass was not given (refused, status {e.status}). "
                  "What was set already has been looked after.", file=out or sys.stdout)
            return 0
        if args.whose == "merger":
            print(f"::error::Merger: no pass from the token address, so nothing new is set to merge by itself this run. {e}", file=out or sys.stdout)
        else:
            print(f"::error::Builder: no pass from the token address, so nothing is built or recorded this run. {e}", file=out or sys.stdout)
        return 1
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"token={token}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
