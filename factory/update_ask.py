"""ASKING FOR AN UPDATE (v0.123.0; docs/MERGING.md, "Asking for updates"), for the workflow
.github/workflows/merger-with-pass.yml alone, in its scheduled sweep (daily in the starter):

    python3 -m factory.update_ask --address https://HOST/PATH

Somebody who hosts a factory for you may give you an update address. At each scheduled sweep (once a day in the starter), it asks whether an update
of your factory's own files is waiting. If one is, the address itself opens it as an ordinary pull request in your
repository, which your own review and tests then judge, and which merges, or not, by your own rules. Nothing here ever
writes anything.

What it does, in this order, and nothing else:

0. WHO MERGES, first: the factory file on the default branch is read with the workflow's own token
   (GITHUB_TOKEN, contents: read) and only `merge_by_itself: everything` goes on. Anything else, or a file that cannot
   be read, asks nothing at all: an update is offered only where every change merges by itself once reviewed.
1. THE ADDRESS is checked as a token address is (factory/builder_pass.py, `checked`). It comes from the
   `update_address` input written in the workflow file on the default branch, never from anything a run is handed.
2. GITHUB'S IDENTITY TOKEN for this job is asked for, with the address itself as its audience, and masked at once.
3. IT IS SENT TO THE ADDRESS and to nowhere else: one POST, the identity token as `Authorization: Bearer`, an empty
   body. A redirect is never followed.
4. THE ANSWER is read for exactly {"update": "opened"}, and then one line says so. Anything else, a refusal, no
   answer, or an answer of any other form, is "nothing to do": nothing is printed.

IT NEVER FAILS THE RUN: whatever happens, it exits 0, and the merger's own work is done before it runs. It is given
no token of anybody's but the job's own identity token, and nothing from the answer is ever used for anything but that
one line. The standard library alone.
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

from factory import builder_pass, config

LARGEST_ANSWER = 4 * 1024
OPENED = {"update": "opened"}
SAID = "An update of the factory's own files is waiting: it is open as a pull request, for your review and tests to judge."


LARGEST_FILE = 256 * 1024
_REPOSITORY = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}")


def merges_everything(environ, opener) -> bool:
    """Does the factory file on the default branch say `merge_by_itself: everything`? Read with the workflow's own
    token; anything that cannot be read for sure is no."""
    token, repository = environ.get("GITHUB_TOKEN") or "", environ.get("GITHUB_REPOSITORY") or ""
    api = (environ.get("GITHUB_API_URL") or "https://api.github.com").rstrip("/")
    if not token or not _REPOSITORY.fullmatch(repository) or not api.startswith("https://"):
        return False
    request = urllib.request.Request(f"{api}/repos/{repository}/contents/{urllib.parse.quote(config.FILE)}",
                                     headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github.raw+json"}, method="GET")
    with opener(request) as answer:
        status, raw = answer.status, answer.read(LARGEST_FILE + 1)
    if status != 200 or len(raw) > LARGEST_FILE:
        return False
    return config.merge_by_itself(config.parse(raw.decode("utf-8"))) == "everything"


def ask(address: str, environ=os.environ, opener=None, out=None) -> bool:
    """True when the address says it opened an update; False for anything else. Never raises."""
    try:
        address = builder_pass.checked(address)
        opener = opener or builder_pass._open                 # noqa: SLF001  (no redirect is ever followed; builder_pass.TIMEOUT a request)
        if not merges_everything(environ, opener):
            return False
        token = builder_pass.identity(address, environ, opener, out)
        request = urllib.request.Request(address, data=b"", headers={"Authorization": "Bearer " + token, "Accept": "application/json"}, method="POST")
        token = None
        with opener(request) as answer:
            status, raw = answer.status, answer.read(LARGEST_ANSWER)
        return status == 200 and json.loads(raw.decode("utf-8")) == OPENED
    except BaseException as e:  # noqa: BLE001  never fails the run, and nothing of it is repeated
        if isinstance(e, urllib.error.HTTPError):
            e.close()                                    # nothing of it is read: nothing is left open
        return False


def main(argv=None, environ=os.environ, opener=None, out=None) -> int:
    try:
        parser = argparse.ArgumentParser(prog="factory.update_ask")
        parser.add_argument("--address", default="")
        args, _ = parser.parse_known_args(argv)
        if args.address and ask(args.address, environ, opener, out):
            print(f"::notice::{SAID}", file=out or sys.stdout, flush=True)
    except BaseException:  # noqa: BLE001
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
