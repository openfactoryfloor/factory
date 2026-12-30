"""The same questions, asked of a server built by the real makers of rooms and floors (nothing of the tests' own put
in their place), with what each one cost: the answer, the questions to GitHub, the readings, and the requests to
the store and the kept place. tests/test_lazy_floors.py compares what this says now with what it said of the
version before rooms and floors were made on demand (v0.94.1).

Not a test file of its own. Run as a script, it prints what it measured as JSON, with whatever `factory` is first
on the path: that is how the earlier version's numbers were taken (see test_lazy_floors.BEFORE)."""
import json
import pathlib
import sys
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import test_on_lambda as lam  # noqa: E402
import test_several_projects as several  # noqa: E402
from factory import app, kept, on_lambda  # noqa: E402
import made_up_http as httperror

SHOP, SITE, TILL, NOTHING = "example/shop", "example/site", "example/till", "example/nothing"
WRITE = {"push": True, "pull": True}
# What the made-up GitHub says of each project, to the one person who signs in: let in to the shop and the site,
# and "no such project" for the till (so served, and never let in).
RIGHTS = {SHOP: WRITE, SITE: WRITE, TILL: "gone"}
# Every question asked, of each kind of server: (project, what). An unknown name, one in other capitals, one served
# and never let in, and two let in.
QUESTIONS = [(NOTHING, "state"), ("Example/Shop", "state"), (TILL, "state"), (TILL, "access"), (TILL, "merge"), (SHOP, "access"), (SHOP, "state"), (SITE, "state"),
             (SHOP, "merge"), (NOTHING, "merge")]


class Quiet(unittest.TestCase):
    def runTest(self):                                   # (only a holder for the worlds' patches, undone by `doCleanups`)
        pass


def made_up_github(asked):
    """A GitHub for the projects themselves, made up, that writes down each question (`asked`: who, which project)."""
    class Hub:
        def __init__(self, repo, token, store=None, opener=None):
            self.repo, self.token, self.counts, self.allowance = repo, token, {"asked": 3, "free": 1, "paid": 2}, None

        def _request(self, method, path, body=None, accept=None):
            return b"version: 1\n"

        def raw_file(self, path, ref):
            return "version: 1\n"

        def get(self, path):
            asked.append((self.token, self.repo))
            right = RIGHTS.get(self.repo, "gone")
            if right == "gone":
                raise httperror.HTTPError("u", 404, "Not Found", {}, None)
            return {"permissions": right}
    return Hub


def shown(said):
    """What is compared of an answer: a 404's whole body (word for word), anything else by its status alone."""
    return [said[0], said[1]] if said[0] == 404 else [said[0]]


def user_github(seen):
    """(0.144.0) GitHub's two /user questions, made up, for the repositories listing: one installation holding the
    four repositories asked about. Each question is written down in `seen`."""
    import io
    import urllib.parse

    class Answer:
        def __init__(self, body):
            self.body, self.headers = body, {"x-ratelimit-limit": "5000", "x-ratelimit-remaining": "4000", "x-ratelimit-reset": "9999999999"}

        def read(self):
            return self.body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout=None):
        url = urllib.parse.urlsplit(req.full_url)
        seen.append(url.path)
        if url.path == "/user/installations":
            body = {"installations": [{"id": 1, "account": {"login": "example"}}] if "page=1" in url.query else []}
        else:
            body = {"repositories": [{"id": n, "full_name": name, "private": False} for n, name in enumerate((SHOP, SITE, TILL, NOTHING), 1)] if "page=1" in url.query else []}
        return Answer(json.dumps(body).encode())
    return opener


def in_process(deciding: bool = True, listing=None, between: bool = False) -> dict:
    """One server holding everything in memory (app.SignIns), with its own makers. -> what each step cost.
    (0.144.0) `listing`: factory.reach handed to the server for the repositories listing; `between`: that listing
    asked for between every step, its cost to the project hubs, the logins and the readings written down apart
    (`between`, in what it gives back: the steps' own counts are as without it), with what it asked under /user."""
    test, asked, logins, seen = Quiet(), [], [], []
    try:
        world = several.World(test)                      # (its made-up readings and sign-in; its own maker is not used)
        for patch in (mock.patch.object(kept, "KeptHub", made_up_github(asked)), mock.patch.object(kept, "Keepalive", lambda: user_github(seen) if between else None),
                      mock.patch.object(app, "github_login", lambda token, opener=None: (logins.append(token), {"login": "person-" + token, "name": None})[1])):
            patch.start()
            test.addCleanup(patch.stop)
        signins = app.SignIns("Iv1.client", [SHOP, SITE, TILL], deciding, opener=world.github, clock=lambda: world.wall[0], let_in="write",
                              **({"listing": listing} if listing is not None else {}))
        out, apart = {}, []

        def ask_between(mine):
            if not between:
                return
            was = len(asked), len(logins), len(world.read)
            said = app.answer(mine, "/api/v1/repositories", {})
            apart.append([said[0], len(asked) - was[0], len(logins) - was[1], len(world.read) - was[2]])
        world.github.who = "A"
        sid, _ = signins.begin()
        world.wall[0] += 6
        out["sign in"] = [signins.check(sid), len(asked), len(logins), len(world.read)]
        mine = signins.projects_for(sid)
        out["deciding"] = mine.deciding
        for project, what in QUESTIONS:
            ask_between(mine)
            was = len(asked), len(logins), len(world.read)
            said = app.act(mine, f"/api/v1/projects/{project}/merge", {}, b'{"change": 1}') if what == "merge" else app.answer(mine, f"/api/v1/projects/{project}/{what}", {})
            out[f"{project} {what}"] = [shown(said), len(asked) - was[0], len(logins) - was[1], len(world.read) - was[2]]
        ask_between(mine)
        was = len(asked)
        out["listing"] = [[one["id"] for one in mine.listing()], len(asked) - was]
        if between:
            out["between"] = [apart, seen, mine.available()]
        return out
    finally:
        test.doCleanups()


def on_lambda_floor() -> dict:
    """Copies of one server on AWS Lambda sharing a store (shared.SignIns), built by the real app.build from the
    function's settings, with its own makers. -> what each step cost, of GitHub, the table and the bucket."""
    test, asked = Quiet(), []
    try:
        world = lam.Function(test, GITHUB_REPOSITORY=None, GITHUB_REPOSITORIES=f"{SHOP},{SITE},{TILL}")
        patch = mock.patch.object(kept, "KeptHub", made_up_github(asked))
        patch.start()
        test.addCleanup(patch.stop)

        def counts():
            return len(asked), len(world.read), [op for op, *_ in world.table.asked], len(world.s3.asked)

        def since(was):
            now = counts()
            return [now[0] - was[0], now[1] - was[1], now[2][len(was[2]):], now[3] - was[3]]
        out, copy = {}, world.copy()
        was = counts()
        copy.ready()
        out["start"] = since(was)
        was = counts()
        mine = world.sign_in(copy)
        out["sign in"] = since(was)
        for project, what in QUESTIONS:
            was = counts()
            if what == "merge":
                said = lam.read(copy(lam.event("POST", f"/api/v1/projects/{project}/merge", headers=lam.OWN, body=b'{"change": 1}', cookies=(mine,))))
            else:
                said = lam.read(copy(lam.event("GET", f"/api/v1/projects/{project}/{what}", cookies=(mine,))))
            out[f"{project} {what}"] = [shown(said)] + since(was)
        # A copy that has never seen them, and has made nothing for anybody: their first question there.
        fresh = world.copy()
        fresh.ready()
        for project in (NOTHING, TILL, SHOP):
            was = counts()
            said = lam.read(fresh(lam.event("GET", f"/api/v1/projects/{project}/state", cookies=(mine,))))
            out[f"fresh copy {project} state"] = [shown(said)] + since(was)
        # The jobs, run by a copy of their own that has made nothing yet: the reading left for the shop is done.
        was = counts()
        jobs = world.copy()
        out["fresh copy jobs"] = [jobs(on_lambda.JOBS)] + since(was)
        return out
    finally:
        test.doCleanups()


def measure() -> dict:
    return {"in process": in_process(), "in process, looking only": {"deciding": in_process(deciding=False)["deciding"]}, "on lambda": on_lambda_floor()}


if __name__ == "__main__":
    print(f"measured with {app.__file__}", file=sys.stderr)
    print(json.dumps(measure(), indent=1, sort_keys=True))
