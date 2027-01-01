"""What starts the reader (reader.py, docs/READER.md), and the one switch for it. The floor and what hears from GitHub start it by this;
the reader looks at the switch itself. It asks for no pass and can name no read office: only a function called a floor's reader.

IT IS ON FOR EVERY PROJECT THE FLOOR SERVES, with nothing to set for each: the floor starts it for a project only past its own door, and
what hears from GitHub only for one with a record here. So a project added has it, and one taken off loses it.

THE SWITCH is for the whole floor: one item, `reader/on`, in the table of marks (news.py), which all three may read. {"on": false} is off.
Not there, it is on; not to be read, off."""
from __future__ import annotations

import hashlib
import json
import re
import urllib.request

from . import keep, signin
from . import store as stores

SWITCH = "reader/on"
FUNCTION = re.compile(r"factory-floor-[a-z0-9-]{1,40}-reader")
TIMEOUT = 5


def switched_on(store, numbers) -> list:
    """Of these projects, those it is on for: all, or none."""
    try:
        found = store.get(SWITCH) if numbers else None
        on = found is None or found.value.get("on", True) is True      # (until 0.160.22 the item named projects: that says nothing now)
    except Exception:  # noqa: BLE001
        return []
    return [n for n in dict.fromkeys(numbers) if type(n) is int] if on else []


def switch(environ, space: str):
    """number -> is it on? For the reader. ValueError without the table of marks."""
    store = stores.named(environ.get("FACTORY_GITHUB_NEWS", ""), environ, space=space)
    return lambda number: bool(switched_on(store, [number]))


def made(environ, store, say):
    """What starts the reader FACTORY_READER names, for a floor or a receiver whose table of marks is `store`. None, and everything is as
    it was, without one or with a name that is not a reader's."""
    if not environ.get("FACTORY_READER"):
        return None
    try:
        return Wake(environ["FACTORY_READER"], environ.get("AWS_REGION", ""), store, say)
    except ValueError:
        say("reader: off: FACTORY_READER is not the name of a floor's reader")
        return None


class Wake:
    def __init__(self, function: str, region: str, store, say, access=keep.container_access, opener=signin.straight):
        if not FUNCTION.fullmatch(function) or not keep.REGION.fullmatch(region):
            raise ValueError("FACTORY_READER")
        self.function, self.region, self.store, self.say, self.access, self.opener = function, region, store, say, keep.Access(access), opener

    def on(self, number: int) -> bool:
        return bool(switched_on(self.store, [number]))

    def __call__(self, numbers) -> None:
        """Start it for each of these, unless it is switched off, and wait for none. It never raises: whoever calls goes on as if there were no reader.

            POST https://lambda.REGION.amazonaws.com/2015-03-31/functions/FUNCTION/invocations        X-Amz-Invocation-Type: Event        {"read": NUMBER}"""
        for number in switched_on(self.store, numbers):
            try:
                sent, host, path = json.dumps({"read": number}).encode(), f"lambda.{self.region}.amazonaws.com", f"/2015-03-31/functions/{self.function}/invocations"
                headers = keep.sign("POST", host, path, {"content-type": "application/json", "x-amz-invocation-type": "Event"}, hashlib.sha256(sent).hexdigest(),
                                    self.region, self.access(), self.access.clock(), service="lambda")
                with self.opener(urllib.request.Request(f"https://{host}{path}", data=sent, method="POST", headers=headers), timeout=TIMEOUT) as resp:
                    resp.read(4096)
            except Exception:  # noqa: BLE001  nothing of it is repeated
                self.say(f"reader: {number} could not be started")
