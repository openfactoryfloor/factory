"""ASKING FOR AN UPDATE (v0.121.0; docs/MERGING.md, "Asking for updates"), for the workflow
.github/workflows/merger-with-pass.yml alone, in its hourly sweep:

    python3 -m factory.update_ask --address https://HOST/PATH

Somebody who hosts a factory for you may give you an update address. Once an hour, the sweep asks it whether an update
of your factory's own files is waiting. If one is, the address itself opens it as an ordinary pull request in your
repository, which your own review and tests then judge, and which merges, or not, by your own rules. Nothing here ever
writes anything.

What it does, in this order, and nothing else:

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
import sys
import urllib.request

from factory import builder_pass

TIMEOUT = 30                     # seconds: the address may open a pull request before it answers
LARGEST_ANSWER = 4 * 1024
OPENED = {"update": "opened"}
SAID = "An update of the factory's own files is waiting: it is open as a pull request, for your review and tests to judge."


def ask(address: str, environ=os.environ, opener=None, out=None) -> bool:
    """True when the address says it opened an update; False for anything else. Never raises."""
    try:
        address = builder_pass.checked(address)
        opener = opener or builder_pass._open                 # noqa: SLF001  (no redirect is ever followed)
        token = builder_pass.identity(address, environ, opener, out)
        request = urllib.request.Request(address, data=b"", headers={"Authorization": "Bearer " + token, "Accept": "application/json"}, method="POST")
        token = None
        with opener(request) as answer:
            status, raw = answer.status, answer.read(LARGEST_ANSWER)
        return status == 200 and json.loads(raw.decode("utf-8")) == OPENED
    except BaseException:  # noqa: BLE001  never fails the run, and nothing of it is repeated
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
