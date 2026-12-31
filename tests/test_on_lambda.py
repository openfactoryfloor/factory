"""The floor on AWS Lambda (factory/on_lambda.py): one copy built once from the function's settings and handed
one event at a time; who is calling; what is left to be done later, and how Lambda is asked to do it; what a copy
does when it cannot be built. AWS (DynamoDB, S3, KMS, Secrets Manager, Lambda's own API) and GitHub are made up.
That it answers as the HTTP server does is tests/test_on_lambda_same.py."""
import base64
import contextlib
import io
import json
import os
import pathlib
import sys
import time
import types
import unittest
import urllib.error
import urllib.parse
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import made_up_aws  # noqa: E402
import test_on_lambda_same as same  # noqa: E402
import test_shared_sign_ins as signing  # noqa: E402
import test_signin as code  # noqa: E402
import test_stay_signed_in as before  # noqa: E402
from factory import app, keep, kept, on_lambda, shared, signin  # noqa: E402
import made_up_http as httperror

HOST = "abc123made0up.lambda-url.eu-west-2.on.aws"
ADDRESS = "https://" + HOST
SHOP = "example/shop"
SECRET_MARK = "made-up-client-secret-0123456789abcdef"
SETTINGS = {"AWS_LAMBDA_FUNCTION_NAME": "factory-floor-shop", "AWS_REGION": "eu-west-2", "AWS_ACCESS_KEY_ID": made_up_aws.ACCESS["id"], "AWS_SECRET_ACCESS_KEY": made_up_aws.ACCESS["secret"],
            "AWS_SESSION_TOKEN": made_up_aws.ACCESS["token"], "FACTORY_HOSTED": ADDRESS, "FACTORY_SIGN_IN": "Iv1.0123456789abcdef", "GITHUB_REPOSITORY": SHOP,
            "FACTORY_KEEP": "s3://factory-kept/shop", "FACTORY_SESSIONS_KEY": before.KEY, "FACTORY_STORE": "dynamodb://factory-floor", "FACTORY_SIGN_IN_SECRET_FROM": "floor/sign-in",
            "FACTORY_DECIDE": "1"}
OWN = (("Content-Type", "application/json"), ("X-Factory", "decide"), ("Origin", ADDRESS))


def event(method, target, headers=(), body=None, source="203.0.113.9", cookies=()):
    """A request to the function's URL, as AWS hands it over."""
    headers = [("Host", HOST), *headers, *([("Cookie", "; ".join(cookies))] if cookies else [])]
    return same.as_event(method, target, headers, (b"" if method == "POST" else None) if body is None else body, source, False)


def read(answer):
    """(status, body as JSON or bytes, cookies, headers) of what the function answered."""
    raw = base64.b64decode(answer["body"])
    try:
        raw = json.loads(raw)
    except ValueError:
        pass
    return answer["statusCode"], raw, answer["cookies"], answer["headers"]


class Died(BaseException):
    """A copy cut off in the middle of its work: nothing after this line of it happens."""


class Function:
    """A function on Lambda, made up, with everything it reaches. Copies of it are made by the real `app.build`,
    from the function's settings, exactly as on_lambda makes them."""

    def __init__(self, test, **settings):
        self.table, self.s3, self.kms, self.gh = made_up_aws.Table(), made_up_aws.Bucket(), before.Kms(), signing.GitHub()
        self.secrets, self.api = made_up_aws.Secrets({"floor/sign-in": SECRET_MARK}), made_up_aws.Functions()
        self.read, self.costed, self.sent, self.read_how, self.said, self.wall = [], [], [], None, [], [None]
        self.writers, self.telling = None, None          # the tokens of the only people GitHub lets write (None: everybody); what the reading under way was given to say how far it has got with
        world, real_keeper = self, keep.keeper

        def route(req, timeout=30):                      # everything the app asks of AWS and of GitHub's sign-in, by where it is sent
            host = urllib.parse.urlsplit(req.full_url).netloc
            for part, made_up in (("dynamodb.", self.table), ("kms.", self.kms), ("secretsmanager.", self.secrets), ("lambda.", self.api), ("github.com", self.gh)):
                if host.startswith(part):
                    return made_up(req, timeout)
            raise AssertionError("asked somewhere that is not made up: " + host)

        def keeper(where, environ):
            found = real_keeper(where, environ)
            return keep.Bucket(found.bucket, found.prefix, found.region, opener=self.s3)

        class Hub:
            def __init__(self, repo, token, store=None, opener=None):
                self.repo, self.token, self.counts, self.allowance = repo, token, {"asked": 3, "free": 1, "paid": 2}, None

            def _request(self, method, path, body=None, accept=None):
                return b"version: 1\n"

            def raw_file(self, path, ref):
                return "version: 1\n"

            def get(self, path):
                return {"permissions": {"push": world.writers is None or self.token in world.writers, "pull": True}}

        def gather(gh, cfg, days, keep_events=True, remembered=None, progress=None):
            world.telling = progress                     # what the reading was given to say how far it has got with
            if world.read_how is not None:
                world.read_how(gh)
            world.read.append(gh.token)
            return {"days": 7, "rules": "r", "open": [], "accepted": [], "closed": [], "lines": None, "repository": gh.repo, "as_of": f"2026-01-16T12:00:{len(world.read):02d}Z"}

        def cost_gather(gh, cfg, days, prices, exact):
            world.costed.append(gh.token)
            return {"made": len(world.costed), "days": days}

        def go_ahead(gh, cfg, report, number, opener, shown=None):
            world.sent.append((gh.token, number))
            return {"did": "go-ahead", "request": number}
        for patch in (mock.patch.dict(os.environ, {**SETTINGS, **{k: v for k, v in settings.items() if v is not None}}, clear=True),
                      mock.patch.object(signin, "_straight", types.SimpleNamespace(open=route)), mock.patch.object(keep, "keeper", keeper), mock.patch.object(kept, "KeptHub", Hub),
                      mock.patch.object(app, "github_login", lambda token, opener=None: {"login": "person-" + token[-5:], "name": None}),
                      mock.patch.object(app.status, "gather", gather), mock.patch.object(app.config, "parse", lambda text: {}), mock.patch.object(app.cost, "gather", cost_gather),
                      mock.patch.object(app.decide, "go_ahead", go_ahead), mock.patch.object(shared, "BEAT", 3600)):
            patch.start()
            test.addCleanup(patch.stop)
        for name in settings:
            if settings[name] is None:
                os.environ.pop(name, None)
        self.out = io.StringIO()                         # everything a copy prints: its log
        for stream in (contextlib.redirect_stdout(self.out), contextlib.redirect_stderr(self.out)):
            stream.__enter__()
            test.addCleanup(stream.__exit__, None, None, None)

    def copy(self):
        return on_lambda.Copy(clock=lambda: self.wall[0] if self.wall[0] is not None else time.time())

    def log(self):
        return self.out.getvalue()

    def room(self):
        return json.loads(self.table.items[f"{HOST}|room/{SHOP}"]["value"]["S"])

    def sign_in(self, copy, source="203.0.113.9"):
        """Sign somebody in with one click, through the function. -> their session's cookie."""
        _, _, cookies, headers = read(copy(event("GET", "/signin/start", source=source)))
        attempt = cookies[-1].split(";")[0]
        state = dict(urllib.parse.parse_qsl(headers["Location"].partition("?")[2]))["state"]
        status, _, cookies, _ = read(copy(event("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), cookies=(attempt,), source=source)))
        assert status == 200, status
        return next(one.split(";")[0] for one in cookies if one.startswith("__Host-factory_session="))

    def everything_said(self):
        """Everything that left a copy or was kept: its log, the table, the bucket."""
        return self.log() + self.table.texts() + self.s3.texts()


class OnLambda(unittest.TestCase):
    def setUp(self):
        self.world = Function(self)
        self.copy = self.world.copy()

    def get(self, what, mine, copy=None):
        return read((copy or self.copy)(event("GET", f"/api/v1/projects/{SHOP}/{what}", cookies=(mine,))))

    def later(self, seconds, *copies):
        """Move the wall's clock on, for the rooms and for what each copy remembers by itself."""
        self.wall = getattr(self, "wall", None) or [time.time()]
        self.wall[0] += seconds
        for copy in copies or (self.copy,):
            copy.ready()
            copy.signins.own_clock.clock = lambda: self.wall[0]
            for room in copy.signins.rooms.values():
                room.clock = lambda: self.wall[0]


class BuiltOnce(OnLambda):
    def test_a_copy_is_built_from_the_functions_settings_and_answers_as_the_floor_does(self):
        status, page, _, headers = read(self.copy(event("GET", "/")))
        self.assertEqual((status, page, headers["Content-Type"]), (200, app.as_files(pathlib.Path(app.PAGE).read_bytes())[0], "text/html; charset=utf-8"))      # (0.139.0) as served: its scripts and styles as files
        status, me, _, _ = read(self.copy(event("GET", "/api/v1/me")))
        self.assertEqual((status, me["signed_in"], me["one_click"], me["sign_ins_kept"], me["sign_in_survives_restart"]), (200, False, True, True, True))
        self.assertEqual(read(self.copy(event("GET", "/", headers=())))[0], 200)
        self.assertEqual(read(self.copy(same.as_event("GET", "/", [("Host", "floor.example.com")], None, "203.0.113.9", False)))[0], 403)      # its own address only
        self.assertIn(f"The factory floor for {SHOP} answers at {ADDRESS}/ on AWS Lambda. People sign in with GitHub (one click)", self.world.log())

    def test_a_copy_is_built_once_however_many_requests_it_answers(self):
        built = []
        real = app.build
        with mock.patch.object(app, "build", lambda *a, **how: built.append(how) or real(*a, **how)):
            copy = on_lambda.Copy(build=lambda *a, **how: app.build(*a, **how))
            for _ in range(5):
                self.assertEqual(read(copy(event("GET", "/api/v1/me")))[0], 200)
        self.assertEqual(len(built), 1)
        self.assertEqual((built[0]["proxied"], built[0]["sharing"]["later"], type(built[0]["sharing"]["own_clock"])), (False, True, on_lambda.Steady))
        self.assertEqual(len(self.world.secrets.asked), 1)                    # the secret was read once, as the copy was built, and never again

    def test_signing_in_deciding_and_signing_out_all_go_through_the_function(self):
        mine = self.world.sign_in(self.copy)
        status, me, _, _ = read(self.copy(event("GET", "/api/v1/me", cookies=(mine,))))
        self.assertEqual((status, me["signed_in"]), (200, True))
        self.assertEqual(read(self.copy(event("GET", "/api/v1/projects", cookies=(mine,))))[1]["projects"][0]["id"], SHOP)
        self.assertEqual(self.get("state", mine)[0], 503)
        self.copy(on_lambda.JOBS)
        status, done, _, _ = read(self.copy(event("POST", f"/api/v1/projects/{SHOP}/go-ahead", OWN, b'{"request": 7}', cookies=(mine,))))
        self.assertEqual((status, done["did"], len(self.world.sent)), (200, "go-ahead", 1))
        self.assertEqual(read(self.copy(event("POST", f"/api/v1/projects/{SHOP}/go-ahead", OWN, b'{"request": 7}', cookies=(mine,))))[0], 409)
        self.assertEqual(read(self.copy(event("POST", "/api/v1/sign-out", OWN, cookies=(mine,))))[0], 200)
        self.assertEqual(self.get("state", mine)[0], 401)
        for secret in (*self.world.gh.issued, SECRET_MARK, mine.split("=", 1)[1], made_up_aws.ACCESS["secret"], made_up_aws.ACCESS["token"]):
            self.assertNotIn(secret, self.world.everything_said())


class AColdStart(OnLambda):
    def test_loading_the_module_asks_nobody_anything_and_the_copy_is_built_at_its_first_event(self):
        source = pathlib.Path(on_lambda.__file__).read_text()
        self.assertNotIn(".ready()", source.split("COPY = None")[1])          # nothing is built as the module loads: Lambda allows that ten seconds
        made = on_lambda.Copy()
        self.assertEqual((self.world.secrets.asked, self.world.table.asked, self.world.s3.asked, self.world.kms.asked, self.world.gh.asked), ([], [], [], [], []))
        self.assertEqual(read(made(event("GET", "/healthz")))[0], 200)
        # Built: the secret was read, the table asked once whether it is there, and that is all. Not the bucket.
        self.assertEqual(self.world.secrets.asked, [("floor/sign-in", 5)])
        self.assertEqual([(op, name.split("|")[1]) for op, name, *_ in self.world.table.asked], [("GetItem", "usual")])
        self.assertEqual((self.world.s3.asked, self.world.kms.asked, self.world.gh.asked), ([], [], []))

    def test_a_projects_history_is_fetched_when_the_project_is_first_asked_about(self):
        mine = self.world.sign_in(self.copy)
        read(self.copy(event("GET", "/api/v1/me", cookies=(mine,))))
        read(self.copy(event("GET", "/api/v1/projects", cookies=(mine,))))
        self.assertEqual(self.world.s3.asked, [])        # signing in and listing the projects wanted nothing of the bucket
        self.get("state", mine)
        self.assertEqual([(method, path) for method, path, _ in self.world.s3.asked], [("GET", "/shop/example__shop.history.json")])

    def test_a_bucket_that_cannot_be_reached_does_not_stop_a_copy_starting_or_answering(self):
        self.world.s3.how = "down"
        made = self.world.copy()
        self.assertEqual(read(made(event("GET", "/api/v1/me")))[0], 200)
        mine = self.world.sign_in(made)
        self.assertEqual(self.get("state", mine, copy=made)[:2], (503, {"error": shared.FIRST, "reading": True}))      # said as it is: no reading yet, and one left to be made
        self.world.s3.how = None
        made(on_lambda.JOBS)
        self.assertEqual(self.get("state", mine, copy=made)[0], 200)

    def test_tidying_up_after_an_earlier_way_of_running_waits_for_a_run_of_the_jobs(self):
        self.world.s3.held["/shop/sign-ins.json"] = '{"format": 1, "server": "x", "sessions": [{"session": "x"}]}'      # kept by a floor that ran without a store
        made = self.world.copy()
        read(made(event("GET", "/")))
        self.assertEqual(self.world.s3.asked, [])        # not before anybody is answered
        made(on_lambda.JOBS)
        self.assertEqual(self.world.s3.held["/shop/sign-ins.json"], '{"format": 1, "sessions": []}')
        asked = len(self.world.s3.asked)
        made(on_lambda.JOBS)
        self.assertEqual(len(self.world.s3.asked), asked)                     # once for a copy


class WhoIsCalling(OnLambda):
    def begin(self, source, forwarded=None):
        return read(self.copy(event("GET", "/signin/start", (("X-Forwarded-For", forwarded),) if forwarded else (), source=source)))[0]

    def test_the_caller_is_who_aws_says_whatever_a_header_says(self):
        # Five sign-ins may be begun by one caller in ten minutes. Each of these names another caller in a header.
        said = [self.begin("203.0.113.9", forwarded=f"198.51.100.{n}") for n in range(7)]
        self.assertEqual(said, [302] * 5 + [429] * 2)
        counted = [name for name in self.world.table.items if "|caller/" in name]
        self.assertEqual(counted, [f"{HOST}|caller/{shared.name_of('203.0.113.9')}"])       # one caller was counted: the one AWS named
        self.assertEqual(self.begin("198.51.100.4", forwarded="203.0.113.9"), 302)          # and nobody is counted as somebody else by naming them

    def test_a_header_is_not_believed_even_where_a_proxy_of_ours_would_be(self):
        # app.caller believes X-Forwarded-For when the connection comes from a private address: where a proxy is.
        # Nothing on Lambda is ever such a proxy, so even then it is not believed.
        for source in ("10.0.0.7", "127.0.0.1", "100.64.0.1", "169.254.1.1"):
            said = [self.begin(source, forwarded=f"198.51.100.{n}") for n in range(6)]
            self.assertEqual(said, [302] * 5 + [429], source)

    def test_an_address_that_cannot_be_read_counts_as_one_caller_and_a_v6_caller_by_its_network(self):
        events = []
        for n in range(6):
            one = event("GET", "/signin/start", (("X-Forwarded-For", f"198.51.100.{n}"),))
            one["requestContext"]["http"].pop("sourceIp") if n % 2 else one["requestContext"]["http"].update(sourceIp="not an address")
            events.append(one)
        self.assertEqual([read(self.copy(one))[0] for one in events], [302] * 5 + [429])
        self.assertEqual([self.begin(f"2001:db8:1:2:{n}::1") for n in range(6)], [302] * 5 + [429])
        self.assertEqual(self.begin("2001:db8:1:3::1"), 302)

    def test_the_handler_built_for_lambda_never_reads_the_header(self):
        gh = code.GitHub()
        signins = app.SignIns("Iv1.client", SHOP, opener=gh, clock=iter(range(0, 10**6, 60)).__next__, make=code.People, let_in="write", standing=lambda mine: "write")
        seen = []

        class Callers:
            def allow(self, caller):
                seen.append(caller)
                return True
        handler = on_lambda.in_process(app.handler(None, b"", signins, app.Site(ADDRESS), Callers(), proxied=False))
        for source, forwarded in (("203.0.113.9", "198.51.100.1"), ("10.0.0.7", "198.51.100.2"), ("", "198.51.100.3")):
            on_lambda.answer(handler, event("POST", "/api/v1/sign-in", (*OWN, ("X-Forwarded-For", forwarded)), source=source))
        self.assertEqual(seen, ["203.0.113.9", "10.0.0.7", "unknown"])


class Jobs(OnLambda):
    def setUp(self):
        super().setUp()
        self.mine = self.world.sign_in(self.copy)

    def test_the_first_reading_is_left_to_be_done_and_the_page_is_told_it_is_being_made(self):
        status, said, _, _ = self.get("state", self.mine)
        self.assertEqual((status, said), (503, {"error": shared.FIRST, "reading": True}))
        self.assertEqual(self.world.read, [])                                 # nothing was read from GitHub inside the request
        self.assertEqual(list(self.world.room()["jobs"]), ["reading"])
        self.assertEqual(self.world.api.invoked, [("factory-floor-shop", {"factory": "jobs", "project": SHOP}, on_lambda.INVOKE_TIMEOUT)])      # Lambda was asked once, for this function and this project, before the answer went
        self.assertEqual(self.get("history", self.mine)[:2], (503, {"error": shared.FIRST, "reading": True}))
        self.assertEqual(self.copy(on_lambda.JOBS), {"factory": "jobs", "done": 1})
        self.assertEqual(len(self.world.read), 1)
        asked = len(self.world.api.invoked)
        status, said, _, _ = self.get("state", self.mine)
        self.assertEqual((status, said["as_of"], said.get("reading")), (200, "2026-01-16T12:00:01Z", None))
        self.assertEqual(self.get("history", self.mine)[0], 200)
        self.assertEqual(len(self.world.api.invoked), asked)                  # nothing is left to be done, so Lambda is not asked again
        self.assertEqual(self.world.room().get("jobs"), {})

    def test_read_again_is_left_to_be_done_too_and_says_so_until_it_is(self):
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        asked = len(self.world.api.invoked)
        status, said, _, _ = read(self.copy(event("GET", f"/api/v1/projects/{SHOP}/state?fresh=1", cookies=(self.mine,))))
        self.assertEqual((status, said["as_of"], said["reading"], said["reading_failed"]), (200, "2026-01-16T12:00:01Z", True, None))
        self.assertEqual((len(self.world.read), len(self.world.api.invoked)), (1, asked + 1))
        status, said, _, _ = self.get("state", self.mine)                     # the page asks again: the reading everybody has is young, and a newer one is still being made
        self.assertEqual((said["as_of"], said["reading"]), ("2026-01-16T12:00:01Z", True))
        self.assertEqual(self.copy(on_lambda.JOBS), {"factory": "jobs", "done": 1})
        status, said, _, _ = self.get("state", self.mine)
        self.assertEqual((len(self.world.read), said["as_of"], said.get("reading")), (2, "2026-01-16T12:00:02Z", None))

    def test_a_reading_that_could_not_be_made_is_said_to_whoever_asked_and_not_tried_again_at_once(self):
        def fails(gh):
            raise httperror.HTTPError("https://api.github.com/x", 502, "no", {}, io.BytesIO(b""))
        self.world.read_how = fails
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        asked = len(self.world.api.invoked)
        self.assertEqual(self.get("state", self.mine)[:2], (503, {"error": "GitHub failed on a request (HTTP 502); try again shortly."}))
        self.assertEqual((len(self.world.api.invoked), self.world.room().get("jobs")), (asked, {}))
        self.world.read_how = None
        status, said, _, _ = read(self.copy(event("GET", f"/api/v1/projects/{SHOP}/state?fresh=1", cookies=(self.mine,))))      # "Read again": they asked
        self.assertEqual((status, said), (503, {"error": shared.FIRST, "reading": True}))
        self.copy(on_lambda.JOBS)
        self.assertEqual(self.get("state", self.mine)[0], 200)

    def test_a_newer_reading_that_failed_is_said_beside_the_one_that_is_shown(self):
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)

        def fails(gh):
            raise OSError("unreachable")
        self.world.read_how = fails
        read(self.copy(event("GET", f"/api/v1/projects/{SHOP}/state?fresh=1", cookies=(self.mine,))))
        self.copy(on_lambda.JOBS)
        status, said, _, _ = self.get("state", self.mine)
        self.assertEqual((status, said["as_of"], said["reading"], said["reading_failed"]), (200, "2026-01-16T12:00:01Z", False, "GitHub could not be reached, or its answer could not be read."))

    def test_the_cost_is_never_waited_for_inside_a_request(self):
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        asked, began = len(self.world.api.invoked), time.monotonic()
        status, said, _, _ = self.get("cost", self.mine)
        self.assertEqual((status, said["report"], said["working"]), (200, None, True))
        self.assertLess(time.monotonic() - began, app.COST_WAIT / 4)           # a long-lived copy waits twenty seconds here for its own thread
        self.assertEqual((self.world.costed, len(self.world.api.invoked)), ([], asked + 1))
        self.assertEqual(self.copy(on_lambda.JOBS), {"factory": "jobs", "done": 1})
        status, said, _, _ = self.get("cost", self.mine)
        self.assertEqual((said["report"], said["working"]), ({"made": 1, "days": 7}, False))

    def test_the_watch_after_a_decision_reads_at_once_and_then_at_growing_intervals(self):
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        shop, wall = f"/api/v1/projects/{SHOP}/", [time.time()]
        for room in self.copy.signins.rooms.values():
            room.clock = lambda: wall[0]

        def watch(after):
            """The page's ask `after` seconds on, and the run it may have left. -> was a new reading made?"""
            wall[0] += after
            before_ = len(self.world.read)
            status, said, _, _ = read(self.copy(event("GET", shop + "state?watch=1", cookies=(self.mine,))))
            self.assertEqual(status, 200)
            self.copy(on_lambda.JOBS)
            return len(self.world.read) > before_
        self.assertEqual(read(self.copy(event("POST", shop + "go-ahead", OWN, b'{"request": 7}', cookies=(self.mine,))))[0], 200)
        # The page asks 20 seconds after the decision, then every half minute, for twelve minutes: 24 asks.
        made = [watch(20), *[watch(30) for _ in range(23)]]
        self.assertEqual([n for n, new in enumerate(made) if new], [0, 2, 6, 14, 22])      # at 20 s, then 60, 120, 240 and 240 s after the one before: five readings where there were twenty-four
        self.assertEqual(self.get("state", self.mine)[1].get("reading"), None)       # an ask that came too soon was given the reading there is, as it is
        # Another decision begins again: its first watch reads at once.
        self.assertEqual(read(self.copy(event("POST", shop + "go-ahead", OWN, b'{"request": 8}', cookies=(self.mine,))))[0], 200)
        self.assertEqual([watch(20), watch(30)], [True, False])

    def test_a_run_with_nothing_to_do_asks_the_store_twice_and_nobody_else(self):
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        before_, gh, kms, api = len(self.world.table.asked), len(self.world.read), len(self.world.kms.asked), self.world.api.asked
        self.assertEqual(self.copy(on_lambda.JOBS), {"factory": "jobs", "done": 0})
        asked = self.world.table.asked[before_:]
        self.assertEqual([op for op, *_ in asked], ["GetItem", "GetItem"])    # is anything left to be done? Asked for each kind of job, and that is all
        self.assertEqual((len(self.world.read), len(self.world.kms.asked), self.world.api.asked), (gh, kms, api))

    def test_a_run_of_the_jobs_never_asks_for_another_run(self):
        self.get("state", self.mine)
        self.get("cost", self.mine)
        asked = self.world.api.asked
        self.assertEqual(self.copy(on_lambda.JOBS), {"factory": "jobs", "done": 2})
        self.copy(on_lambda.JOBS)
        self.assertEqual(self.world.api.asked, asked)

    def test_a_job_is_done_by_whichever_copy_is_run_as_the_person_who_asked_and_by_one_copy_only(self):
        other, third = self.world.copy(), self.world.copy()
        self.get("state", self.mine)
        owner = "somebody-else"
        self.assertTrue(self.copy.signins.store.lease(f"job/reading/{SHOP}", owner, 60))      # a copy is at work on it
        self.assertEqual(other(on_lambda.JOBS), {"factory": "jobs", "done": 0})
        self.assertEqual(self.world.read, [])
        self.copy.signins.store.release(f"job/reading/{SHOP}", owner)
        self.assertEqual(other(on_lambda.JOBS), {"factory": "jobs", "done": 1})           # a copy that had never seen this person: it asked the door afresh, and read as them
        self.assertEqual(self.world.read, [self.world.gh.issued[0]])
        self.assertEqual(third(on_lambda.JOBS), {"factory": "jobs", "done": 0})
        self.assertEqual(self.get("state", self.mine, copy=third)[1]["as_of"], "2026-01-16T12:00:01Z")

    def test_a_job_whose_asker_has_signed_out_is_dropped_and_nothing_is_read(self):
        self.get("state", self.mine)
        read(self.copy(event("POST", "/api/v1/sign-out", OWN, cookies=(self.mine,))))
        self.assertEqual(self.world.copy()(on_lambda.JOBS), {"factory": "jobs", "done": 0})
        self.assertEqual((self.world.read, self.world.room().get("jobs")), ([], {}))

    def test_a_job_cut_off_is_begun_again_and_one_begun_three_times_is_said_to_have_failed(self):
        def cut_off(gh):
            raise Died()
        self.world.read_how = cut_off
        self.get("state", self.mine)
        for _ in range(shared.JOB_TRIES):
            with self.assertRaises(Died):                # Lambda stops the copy: its lease lapses (here it is given back), and the job is still there
                self.world.copy()(on_lambda.JOBS)
            self.assertEqual(list(self.world.room()["jobs"]), ["reading"])
        self.world.read_how = None
        self.assertEqual(self.world.copy()(on_lambda.JOBS), {"factory": "jobs", "done": 0})
        self.assertEqual((self.world.read, self.world.room()["jobs"]), ([], {}))          # not begun a fourth time
        status, said, _, _ = self.get("state", self.mine)
        self.assertEqual(status, 503)
        self.assertIn("begun several times and could not be finished", said["error"])
        self.assertNotIn("reading", said)
        read(self.copy(event("GET", f"/api/v1/projects/{SHOP}/state?fresh=1", cookies=(self.mine,))))      # asked for again by a person, it is a new job
        self.assertEqual(self.world.copy()(on_lambda.JOBS), {"factory": "jobs", "done": 1})

    def test_a_request_is_answered_all_the_same_when_lambda_cannot_be_asked(self):
        self.world.api.how = 403
        self.assertEqual(self.get("state", self.mine)[:2], (503, {"error": shared.FIRST, "reading": True}))      # the request that left the job asked, and was refused
        self.assertEqual((self.world.api.asked, len(self.world.api.invoked)), (1, 0))
        self.assertIn("The jobs could not be started (HTTP 403). What was left to be done is still in the store", self.world.log())
        self.world.api.how = None
        for _ in range(3):                               # the page asks again at once and again: the job has not waited long, and Lambda is not asked for it
            self.assertEqual(self.get("state", self.mine)[0], 503)
        self.assertEqual(self.world.api.asked, 1)
        self.later(shared.JOB_START + 1)                 # it has waited longer than a run takes to begin, and no copy is at work on it: asked for again
        self.assertEqual(self.get("state", self.mine)[0], 503)
        self.assertEqual(len(self.world.api.invoked), 1)
        self.copy(on_lambda.JOBS)
        self.assertEqual(self.get("state", self.mine)[0], 200)
        for secret in (made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"]):
            self.assertNotIn(secret, self.world.log())

    def test_asks_while_a_copy_is_at_work_on_a_job_start_no_more_runs_however_long_it_takes(self):
        self.get("state", self.mine)
        self.assertEqual(self.world.api.asked, 1)
        owner = "a-copy-at-work"
        self.assertTrue(self.copy.signins.store.lease(f"job/reading/{SHOP}", owner, 3600))
        for _ in range(8):                               # the page asks every few seconds for a minute and more
            self.later(8)
            self.assertEqual(self.get("state", self.mine)[0], 503)
            self.assertEqual(self.get("history", self.mine)[0], 503)
        self.assertEqual(self.world.api.asked, 1)        # one run was asked for: by the request that left the job
        self.copy.signins.store.release(f"job/reading/{SHOP}", owner)      # the copy died, and its lease has gone
        self.get("state", self.mine)
        self.assertEqual(self.world.api.asked, 2)

    def test_the_same_holds_for_read_again_and_for_the_cost(self):
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        asked = self.world.api.asked
        for what in ("state?fresh=1", "state", "state", "cost", "cost", "cost", "history"):
            read(self.copy(event("GET", f"/api/v1/projects/{SHOP}/{what}", cookies=(self.mine,))))
        self.assertEqual(self.world.api.asked - asked, 2)                    # one for the reading, one for the cost: each by the request that left it

    def test_lambda_that_does_not_answer_holds_a_request_up_for_two_seconds_and_is_not_asked_twice(self):
        waited = []

        def silent(req, timeout):
            waited.append(timeout)
            raise TimeoutError("timed out")
        self.world.api.__class__ = type("Silent", (made_up_aws.Functions,), {"__call__": lambda self_, req, timeout: silent(req, timeout)})
        self.assertEqual(self.get("state", self.mine)[0], 503)
        self.assertEqual(waited, [2])
        self.assertIn("The jobs could not be started (TimeoutError)", self.world.log())

    def test_the_first_try_that_never_reached_lambda_is_made_once_more(self):
        self.world.api.how, self.world.api.times = "down", 1
        self.get("state", self.mine)
        self.assertEqual((self.world.api.asked, len(self.world.api.invoked)), (2, 1))
        self.assertNotIn("could not be started", self.world.log())


class HowFarAReadingHasGot(OnLambda):
    """While a reading is being made by a run of its own, the answer that says so says how far it has got."""

    def setUp(self):
        super().setUp()
        self.mine = self.world.sign_in(self.copy)
        self.other = self.world.copy()                   # the copy the page's asks reach while the first is at work

    def progress_writes(self):
        return [body for op, name, body, *_ in self.world.table.asked if op == "PutItem" and "|progress/" in name]

    def midway(self, *told, then=None):
        """Have the reading, part-way through, say each of `told`, and then be asked how it stands through another copy."""
        seen = []

        def how(gh):
            for said in told:
                self.world.telling(*said)
            seen.append(self.get("state", self.mine, copy=self.other))
            if then is not None:
                then()
        self.world.read_how = how
        return seen

    def test_a_first_reading_under_way_says_how_many_changes_it_has_read_of_how_many(self):
        seen = self.midway(("changes", 0, 31))
        self.assertEqual(self.get("state", self.mine)[:2], (503, {"error": shared.FIRST, "reading": True}))      # left to be done, and not begun: nothing to say yet
        self.copy(on_lambda.JOBS)
        self.assertEqual(seen[0][:2], (503, {"error": shared.FIRST, "reading": True, "progress": {"stage": "changes", "done": 0, "total": 31, "age": 0, "stale_after": shared.PROGRESS_STALE}}))
        status, said, _, _ = self.get("state", self.mine)
        self.assertEqual((status, "progress" in said, said.get("reading")), (200, False, None))      # and nothing of it once the reading is there

    def test_how_far_it_has_got_is_written_a_handful_of_times_and_not_once_for_each_change(self):
        self.midway(("changes", 0, 31), *[("changes", n, 31) for n in range(1, 32)], ("lines", None, None), ("hoppers", None, None))
        before = len(self.world.table.asked)
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        writes = self.progress_writes()
        self.assertEqual(len(writes), 3)                 # one as each stage began: the thirty-one changes were read within five seconds of the first
        self.assertEqual([json.loads(w["Item"]["value"]["S"])["stage"] for w in writes], ["changes", "lines", "hoppers"])
        for write in writes:                             # each a few hundred bytes: one write unit
            self.assertLess(len(json.dumps(write["Item"])), 600)
        self.assertGreater(len(self.world.table.asked), before)

    def test_while_one_stage_goes_on_it_is_written_again_every_five_seconds_and_the_count_never_goes_back(self):
        clock = [1000.0]
        with mock.patch.object(shared.time, "monotonic", lambda: clock[0]):
            said = []

            def how(gh):
                tell = self.world.telling
                tell("changes", 0, 31)
                tell("changes", 5, 31)                   # at once: not written
                clock[0] += shared.PROGRESS_EVERY
                tell("changes", 12, 31)                  # five seconds on: written
                tell("changes", 11, 31)                  # counted out of order, by a change that ended a moment earlier: not said
                said.append(self.get("state", self.mine, copy=self.other)[1]["progress"])
            self.world.read_how = how
            self.get("state", self.mine)
            self.copy(on_lambda.JOBS)
        self.assertEqual((said[0]["done"], said[0]["total"], len(self.progress_writes())), (12, 31, 2))

    def test_a_kept_reading_being_made_again_says_how_far_the_new_one_has_got_beside_the_old(self):
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        seen = self.midway(("changes", 0, 4), ("lines", None, None))
        read(self.copy(event("GET", f"/api/v1/projects/{SHOP}/state?fresh=1", cookies=(self.mine,))))
        self.copy(on_lambda.JOBS)
        status, said, _, _ = seen[0]
        self.assertEqual((status, said["as_of"], said["reading"], said["progress"]), (200, "2026-01-16T12:00:01Z", True, {"stage": "lines", "done": None, "total": None, "age": 0, "stale_after": shared.PROGRESS_STALE}))

    def test_a_reading_whose_copy_died_does_not_go_on_saying_twelve_of_thirty_one(self):
        def dies():
            raise Died()
        seen = self.midway(("changes", 12, 31), then=dies)
        self.get("state", self.mine)
        with self.assertRaises(Died):
            self.copy(on_lambda.JOBS)
        self.assertEqual(seen[0][1]["progress"]["done"], 12)                  # said while the copy was alive
        self.world.read_how = None
        self.later(shared.PROGRESS_STALE - 10, self.copy, self.other)
        status, said, _, _ = self.get("state", self.mine, copy=self.other)
        self.assertEqual((status, said["progress"]["done"], said["progress"]["age"]), (503, 12, shared.PROGRESS_STALE - 10))      # how old it is goes with it, for the page to count on from
        self.later(11, self.copy, self.other)
        status, said, _, _ = self.get("state", self.mine, copy=self.other)
        self.assertEqual((status, said), (503, {"error": shared.FIRST, "reading": True}))      # past that, nothing is said of how far: only that it is being read

    def test_progress_left_from_an_earlier_reading_is_never_said_of_a_later_one(self):
        seen = self.midway(("changes", 3, 4))
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)
        self.world.read_how = None
        status, said, _, _ = read(self.other(event("GET", f"/api/v1/projects/{SHOP}/state?fresh=1", cookies=(self.mine,))))      # "Read again": a new job, which no copy has begun
        self.assertEqual((status, said["reading"], "progress" in said), (200, True, False))
        self.assertEqual(len(seen), 1)

    def test_what_is_found_in_the_store_is_never_repeated_only_a_known_stage_and_whole_numbers(self):
        self.get("state", self.mine)
        job, name = self.world.room()["jobs"]["reading"], f"{HOST}|progress/{SHOP}"
        for planted, shown in (({"stage": "<b>anything</b>", "done": 1, "total": 2}, None), ({"stage": "changes", "done": "<i>12</i>", "total": -4}, {"stage": "changes", "done": None, "total": None}),
                               ({"stage": "changes", "done": 2, "total": 9, "words": "somebody's own words"}, {"stage": "changes", "done": 2, "total": 9}),
                               ({"stage": "changes", "done": 2, "total": 9, "at": "now"}, None), ({"stage": "changes", "done": 2, "total": 9, "job": 1.5}, None)):
            value = {"by": job["by"], "shared": True, "job": job["asked"], "at": time.time(), **planted}
            self.world.table.items[name] = {"name": {"S": name}, "value": {"S": json.dumps(value)}, "version": {"S": "v"}, "until": {"N": str(int(time.time()) + 600)}}
            status, said, _, _ = self.get("state", self.mine)
            self.assertEqual(status, 503)
            self.assertEqual(said.get("progress"), {**shown, "age": 0, "stale_after": shared.PROGRESS_STALE} if shown else None, planted)


class LookingOnly(OnLambda):
    """A floor that lets readers in. Somebody who may only look has readings of their own, and how far one has got is theirs too."""

    def setUp(self):
        self.world = Function(self, FACTORY_LET_IN="read", FACTORY_DECIDE=None)
        self.copy, self.other = self.world.copy(), self.world.copy()
        self.writer = self.world.sign_in(self.copy)
        self.world.writers = {self.world.gh.issued[0]}   # GitHub lets the first person write, and anybody after them read and no more
        self.reader = self.world.sign_in(self.copy)

    def test_how_far_a_readers_own_reading_has_got_is_said_to_them_and_to_nobody_else(self):
        seen = []

        def how(gh):
            self.world.telling("changes", 2, 9)
            seen.extend(self.get("state", who, copy=self.other) for who in (self.reader, self.writer))
        self.world.read_how = how
        self.assertEqual(self.get("state", self.reader)[0], 503)              # the reader's ask leaves the job: it is done as them
        self.copy(on_lambda.JOBS)
        self.assertEqual(self.world.read, [self.world.gh.issued[2]])
        theirs, writers = seen
        self.assertEqual(theirs[1]["progress"], {"stage": "changes", "done": 2, "total": 9, "age": 0, "stale_after": shared.PROGRESS_STALE})
        self.assertEqual(writers[:2], (503, {"error": shared.FIRST, "reading": True}))      # the writer is told a reading is being made, and nothing of how far the reader's has got

    def test_how_far_a_writers_reading_has_got_is_said_to_everybody_let_in_as_the_reading_will_be(self):
        seen = []

        def how(gh):
            self.world.telling("changes", 2, 9)
            seen.append(self.get("state", self.reader, copy=self.other))
        self.world.read_how = how
        self.get("state", self.writer)
        self.copy(on_lambda.JOBS)
        self.assertEqual(seen[0][1]["progress"]["done"], 2)

    def test_nobody_who_is_not_let_in_is_told_anything_of_a_reading(self):
        seen = []

        def how(gh):
            self.world.telling("changes", 2, 9)
            seen.append(read(self.other(event("GET", f"/api/v1/projects/{SHOP}/state"))))                               # not signed in
            seen.append(read(self.other(event("GET", f"/api/v1/projects/{SHOP}/state", cookies=("__Host-factory_session=not-a-session-anybody-has",)))))
        self.world.read_how = how
        self.get("state", self.writer)
        self.copy(on_lambda.JOBS)
        for status, said, _, _ in seen:
            self.assertEqual((status, "progress" in said, "reading" in said), (401, False, False))


class AReturningVisit(OnLambda):
    """Somebody comes back to a floor that has a kept reading: shown it at once, and a fresh one is left to be made."""

    def setUp(self):
        super().setUp()
        self.mine = self.world.sign_in(self.copy)
        self.get("state", self.mine)
        self.copy(on_lambda.JOBS)                        # the reading that is kept
        self.first = self.get("state", self.mine)[1]["as_of"]

    def come_back(self, seconds):
        """The copies that served them are gone. They come back later, to a copy that has never seen them."""
        copy = self.world.copy()
        self.later(seconds, copy)
        return copy

    def run_jobs(self):
        """The run Lambda was asked for: a copy of its own, at the same time of day."""
        copy = self.world.copy()
        self.later(0, copy)
        return copy(on_lambda.JOBS)

    def test_the_kept_reading_is_shown_at_once_with_its_age_and_a_fresh_one_is_left_to_be_made(self):
        copy, asked = self.come_back(3600), self.world.api.asked
        status, said, _, _ = self.get("state", self.mine, copy=copy)
        self.assertEqual((status, said["as_of"], said["reading"], said["reading_failed"]), (200, self.first, True, None))      # the reading that was kept, when it was made, and that a newer one is coming
        self.assertEqual((len(self.world.read), self.world.api.asked - asked, list(self.world.room()["jobs"])), (1, 1, ["reading"]))      # GitHub was not read inside the request; one run was asked for
        status, kept, _, _ = self.get("history", self.mine, copy=copy)
        self.assertEqual((status, kept["reading"], kept["kept"]), (200, True, True))
        for _ in range(4):                               # the page asks again while the run is at work: no more runs, and the same reading
            self.assertEqual(self.get("state", self.mine, copy=copy)[1]["as_of"], self.first)
        self.assertEqual(self.world.api.asked - asked, 1)

    def test_the_fresh_reading_is_there_at_the_next_ask_after_the_run_with_nothing_pressed(self):
        copy = self.come_back(3600)
        self.get("state", self.mine, copy=copy)
        self.assertEqual(self.run_jobs(), {"factory": "jobs", "done": 1})
        status, said, _, _ = self.get("state", self.mine, copy=copy)
        self.assertEqual((status, said["as_of"] > self.first, said.get("reading"), len(self.world.read)), (200, True, None, 2))
        self.assertEqual(self.get("history", self.mine, copy=copy)[1]["reading"], False)
        self.assertEqual(self.world.room().get("jobs"), {})

    def test_a_reading_still_young_is_shown_as_it_is_and_nothing_is_left_to_be_made(self):
        copy, asked = self.come_back(120), self.world.api.asked
        status, said, _, _ = self.get("state", self.mine, copy=copy)
        self.assertEqual((status, said["as_of"], said.get("reading"), self.world.api.asked - asked, len(self.world.read)), (200, self.first, None, 0, 1))

    def test_what_the_returning_visit_asks_of_the_table(self):
        copy = self.come_back(3600)
        read(copy(event("GET", "/api/v1/me", cookies=(self.mine,))))          # (the copy meets them: the door is asked, once)
        before = len(self.world.table.asked)
        self.get("state", self.mine, copy=copy)
        first = [op for op, *_ in self.world.table.asked[before:]]
        before = len(self.world.table.asked)
        self.get("state", self.mine, copy=copy)                               # each ask the page makes while it waits
        again = [op for op, *_ in self.world.table.asked[before:]]
        self.assertEqual((first.count("GetItem"), len(first) - first.count("GetItem")), (5, 1), first)      # the session; the room, three times (as it stands, to leave the job, and after); how far it has got
        self.assertEqual((again.count("GetItem"), len(again) - again.count("GetItem")), (3, 0), again)      # the session, the room, and how far it has got: one read more than before this was said


class ThePage(unittest.TestCase):
    def test_the_page_asks_again_by_itself_while_a_first_reading_is_being_made_and_not_for_ever(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertIn("no.reading = body.reading === true;", page)
        loop = page[page.index("let fresh = null;"):page.index("state = fresh; at = null; build();")]
        self.assertIn('(again && !i ? "?fresh=1" : "")', loop)                # "Read again" is asked for once, not at every try
        self.assertIn("if (!e.reading) throw e;", loop)                      # anything else that goes wrong is said at once;
        self.assertIn('if (Date.now() - began > WAIT_LIMIT) throw new Error("No reading has come from GitHub in four minutes of asking. Press “Refresh” to ask once more.");', loop)      # this, after four minutes, in words true then (not the server's "ask again shortly")
        self.assertIn("sayFar(e.progress); await sleep(waitFor(i)); began += await front();", loop)   # how far the reading has got, a wait that grows, and none while the tab is not in front
        self.assertIn("const WAIT_LIMIT = 4 * 60 * 1000;", page)


    def run_in_node(self, script):
        import shutil
        import subprocess
        if not shutil.which("node"):
            self.skipTest("node is not installed")
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        own = page[page.index("const WAIT_LIMIT ="):page.index("let farTimer = null;")]
        done = subprocess.run(["node", "-e", 'const plural = (n, one, many) => n + " " + (n === 1 ? one : many || one + "s");\n' + own + "\nconsole.log(JSON.stringify(" + script + "))"], capture_output=True, text=True, timeout=30)
        return json.loads(done.stdout or "null")

    def test_how_far_a_reading_has_got_is_said_in_the_pages_own_words_from_a_stage_and_whole_numbers(self):
        cases = [{"stage": "changes", "done": 12, "total": 31}, {"stage": "changes", "done": 0, "total": 1}, {"stage": "changes", "done": 40, "total": 31}, {"stage": "changes", "done": None, "total": None},
                 {"stage": "lines"}, {"stage": "hoppers", "done": 3, "total": 4}, {"stage": "<b>anything</b>", "done": 1, "total": 2}, {"stage": "changes", "done": "<i>12</i>", "total": "31"},
                 {"words": "read everything"}, None, "read 12 of 31", 7]
        self.assertEqual(self.run_in_node(json.dumps(cases) + ".map(howFar)"),
                         ["read 12 of 31 changes", "read 0 of 1 change", "read 31 of 31 changes", "reading the changes", "reading the release lines", "reading the hoppers", "", "reading the changes", "", "", "", ""])

    def test_the_page_asks_at_a_growing_interval_and_some_thirty_times_at_most_in_its_four_minutes(self):
        asks = self.run_in_node("(() => { const at = []; let t = 0; for (let i = 0; t <= WAIT_LIMIT; i++) { t += waitFor(i); at.push(t / 1000); } return at; })()")
        self.assertEqual(asks[:8], [2, 4, 7, 10, 14, 18, 23, 28])            # a reading of 25 seconds is had at the eighth ask, three seconds after it lands
        self.assertEqual((asks[16] - asks[15], asks[-1] - asks[-2], len(asks)), (10, 10, 32))      # ten seconds apart from a minute and a half on; thirty-odd asks in all, and then no more

    def test_a_kept_reading_is_shown_with_its_age_and_the_newer_one_is_taken_up_by_the_page_itself_without_a_jump(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        stamp = page[page.index("function stamp() {"):page.index("async function read(again) {")]
        self.assertIn('when = updatedWords(state.as_of, Date.now())', stamp)                 # (0.142.0) plain words: when it was updated
        self.assertIn('const again = " · updating…", gaveUp = " · no newer reading came · Refresh to try again"', stamp)
        self.assertIn('when + (state.reading ? again : state.gaveUp ? gaveUp : used)), state.reading ? el("span", "far") : null);', stamp)
        look = page[page.index("async function lookForNewer() {"):page.index("// The line is laid out to the width there is")]
        self.assertIn("if (Date.now() - lookBegan > WAIT_LIMIT) {", look)     # it stops asking, and says so
        self.assertIn("if (fresh.reading) { sayFar(fresh.progress); newer = setTimeout(lookForNewer, waitFor(++tries)); return; }", look)
        self.assertIn("takeUp(fresh, again, failed, !!failed);", look)        # taken up with nothing pressed,
        self.assertIn("waitingFloor = {state: fresh, past: again};", look)    # but never swapped under somebody watching the history
        take = page[page.index("function takeUp(fresh, again, words, stopTone) {"):page.index("function stamp() {")]
        self.assertIn('keeping(() => svg ? partY("main") : 0,', take)         # the floor stays where it is on the screen,
        self.assertIn("setAt(crateFor(c), was.x, was.y); where.set(c.id, was);", take)      # each crate is set down where it stood,
        self.assertIn("snap(same);", take)                                    # and rides from there to where the new reading has it
        self.assertNotIn("innerHTML", page[page.index("const WAIT_LIMIT ="):page.index("function stamp() {")])      # as text, never as markup
        self.assertNotIn("min-width: 29ch", page)                              # no room kept on one line: at phone width it ran past the window

    def test_words_that_change_while_a_reading_is_made_keep_their_room_and_wrap_within_the_window(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        self.assertIn(".room { display: grid; } .room > * { grid-area: 1 / 1; min-width: 0; } .room > .ghost { visibility: hidden;", page)      # laid over hidden copies, in one cell
        far = page[page.index(".far, .far-g {"):page.index("/* The drawing. */")]
        self.assertNotIn("nowrap", far)                                       # it wraps like any words: nothing reaches past the window
        self.assertIn('copy.setAttribute("aria-hidden", "true");', page)     # the copies are not read out
        self.assertEqual(self.run_in_node('[{stage: "changes", done: 8888, total: 8888}, {stage: "changes"}, {stage: "lines"}, {stage: "hoppers"}].map(p => " · " + howFar(p))'),
                         [" · read 8888 of 8888 changes", " · reading the changes", " · reading the release lines", " · reading the hoppers"])      # every wording sayFar may say
        self.assertIn('function farWords() { return [{stage: "changes", done: 8888, total: 8888}, {stage: "changes"}, {stage: "lines"}, {stage: "hoppers"}].map(p => " · " + howFar(p)); }', page)
        stamp = page[page.index("function stamp() {"):page.index("async function read(again) {")]
        self.assertIn("if (state.reading) roomKept = roomKept || new Set();", stamp)      # from the first reading made behind the floor, the line keeps its room
        self.assertIn("[[when + gaveUp, \"\"]], farWords().map(f => [when + again, f])", stamp)      # for every wording, the landed one and giving up among them
        self.assertIn('else { asof.classList.remove("room"); asof.replaceChildren(shown); }', stamp)      # a floor never read behind: nothing is added
        note = page[page.index("function notice(text, stopTone, far) {"):page.index("function inRoom(")]
        self.assertIn("farWords().map(f => [text, f])", note)                # the notice of a first reading keeps its room too

    def test_what_says_a_newer_reading_has_come_moves_no_floor_and_goes_when_it_is_shown(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        look = page[page.index("async function lookForNewer() {"):page.index("// The line is laid out to the width there is")]
        self.assertIn('keeping(() => svg ? partY("main") : 0, () => { stamp(); const said = notice(failed || "A newer reading has come. “Back to now” shows it.", !!failed); saidNewer = failed ? null : said; });', look)
        live = page[page.index('document.getElementById("live").addEventListener("click"'):page.index("function writeLog() {")]
        self.assertIn("if (saidNewer && saidNewer.isConnected) notice(\"\"); saidNewer = null;", live)      # "Back to now" has shown it: the words go
        self.assertIn('keeping(() => svg ? partY("main") : 0,', live)

    def test_a_tab_that_is_not_in_front_asks_nothing_and_asks_once_when_it_comes_back(self):
        page = pathlib.Path(app.PAGE).read_text(encoding="utf-8")
        front = page[page.index("const front = () =>"):page.index("async function lookForNewer() {")]
        self.assertIn('document.addEventListener("visibilitychange", back);', front)
        self.assertIn('if (document.hidden) return; document.removeEventListener("visibilitychange", back); done(Date.now() - left);', front)
        look = page[page.index("async function lookForNewer() {"):page.index("// The line is laid out to the width there is")]
        self.assertLess(look.index("lookBegan += await front();"), look.index('await api("projects/" + project + "/state")'))      # waited for before any ask; the time away not counted against four minutes
        watch = page[page.index("async function watchOn() {"):page.index("async function lookForNewer() {")]
        self.assertIn("watching.until += away;", watch)
        self.assertIn("await sleep(6000); const away = await front();", watch)


class TheSecret(unittest.TestCase):
    def test_the_secret_is_read_from_secrets_manager_once_as_the_copy_is_built_and_never_said(self):
        world = Function(self)
        copy = world.copy()
        self.assertEqual(read(copy(event("GET", "/api/v1/me")))[1]["one_click"], True)
        self.assertEqual(world.secrets.asked, [("floor/sign-in", 5)])
        world.sign_in(copy)                              # and it is the secret GitHub is then sent, to its token address alone
        self.assertEqual([fields["client_secret"] for url, fields in world.gh.asked if url == signin.TOKEN], [SECRET_MARK])
        self.assertNotIn(SECRET_MARK, world.everything_said())
        self.assertNotIn(SECRET_MARK, json.dumps(dict(os.environ)))

    def test_a_copy_whose_secret_cannot_be_read_offers_no_way_of_signing_in_at_all(self):
        for how in ("AccessDeniedException", "ResourceNotFoundException", "down", "InternalServiceError"):
            world = Function(self)
            world.secrets.how, world.wall[0] = how, 1000.0
            copy = world.copy()
            for one in (event("GET", "/api/v1/me"), event("POST", "/api/v1/sign-in", OWN), event("GET", "/healthz")):      # asked for by a page's script, or by a health check
                status, said, cookies, headers = read(copy(one))
                self.assertEqual((status, said, cookies, headers["Retry-After"]), (503, {"error": "This factory floor cannot answer just now. Whoever runs it will find why in its log."}, [], "15"), how)
            for one in (event("GET", "/"), event("GET", "/signin/start")):      # gone to by a browser itself: shown a page in words
                status, said, cookies, headers = read(copy(one))
                self.assertEqual((status, cookies, headers["Retry-After"], headers["Content-Type"]), (503, [], "15", "text/html; charset=utf-8"), how)
                self.assertIn(b"This factory floor cannot answer just now", said)
            self.assertEqual(copy(on_lambda.JOBS), {"factory": "jobs", "done": 0, "ready": False})
            self.assertEqual(world.gh.asked, [])         # no code was begun in the click's place, and nothing else was asked of GitHub
            self.assertEqual(len(world.secrets.asked), 2 if how in ("down", "InternalServiceError") else 1, how)      # built once, not at every request
            self.assertIn("FACTORY_SIGN_IN_SECRET_FROM: Secrets Manager", world.log())
            self.assertIn("people sign in here with one click or not at all", world.log())
            for secret in (SECRET_MARK, made_up_aws.AWS_WORDS, made_up_aws.ACCESS["secret"]):
                self.assertNotIn(secret, world.log())
            # A quarter of a minute on, with Secrets Manager answering, the next request builds the copy.
            world.secrets.how, world.wall[0] = None, 1014.0
            self.assertEqual(read(copy(event("GET", "/api/v1/me")))[0], 503)
            world.wall[0] = 1016.0
            status, me, _, _ = read(copy(event("GET", "/api/v1/me")))
            self.assertEqual((status, me["one_click"]), (200, True), how)
            for patch in list(self._cleanups):           # (this world's stand-ins are put away before the next is made)
                pass
            self.doCleanups()

    def test_what_is_kept_under_the_name_must_be_text_and_shaped_like_a_secret(self):
        for held, why in ((b"bytes", "is not text"), ("two words", "does not look like a GitHub App's client secret"), ("", "is not text")):
            world = Function(self)
            world.secrets.held["floor/sign-in"] = held
            self.assertEqual(read(world.copy()(event("GET", "/api/v1/me")))[0], 503)
            self.assertIn(why, world.log())
            self.assertNotIn("two words", world.log())
            self.doCleanups()

    def test_the_secret_in_the_environment_still_works_and_both_together_are_refused(self):
        world = Function(self, FACTORY_SIGN_IN_SECRET_FROM=None, FACTORY_SIGN_IN_SECRET=SECRET_MARK)
        copy = world.copy()
        self.assertEqual(read(copy(event("GET", "/api/v1/me")))[1]["one_click"], True)
        self.assertEqual(world.secrets.asked, [])
        self.assertNotIn("FACTORY_SIGN_IN_SECRET", os.environ)                # taken out of the environment as it always was
        self.doCleanups()
        world = Function(self, FACTORY_SIGN_IN_SECRET=SECRET_MARK)
        self.assertEqual(read(world.copy()(event("GET", "/api/v1/me")))[0], 503)
        self.assertIn("were both given: give one", world.log())
        self.assertEqual(world.secrets.asked, [])
        self.doCleanups()
        world = Function(self, FACTORY_SIGN_IN_SECRET_FROM=None)             # neither: people sign in with a code, as they always could
        status, me, _, _ = read(world.copy()(event("GET", "/api/v1/me")))
        self.assertEqual((status, me["one_click"]), (200, False))

    def test_a_copy_that_must_be_built_again_is_built_with_the_same_secret(self):
        world = Function(self, FACTORY_SIGN_IN_SECRET_FROM=None, FACTORY_SIGN_IN_SECRET=SECRET_MARK)
        world.table.how, world.wall[0] = "AccessDeniedException", 1000.0      # the first build is refused by the table, after the secret was taken out of the environment
        copy = world.copy()
        self.assertEqual(read(copy(event("GET", "/api/v1/me")))[0], 503)
        world.table.how, world.wall[0] = None, 1020.0
        status, me, _, _ = read(copy(event("GET", "/api/v1/me")))
        self.assertEqual((status, me["one_click"]), (200, True))             # not a copy that signs people in with a code instead
        self.assertNotIn(SECRET_MARK, world.everything_said())


NAME = "floor.example.com"
OWN_ADDRESS = "https://" + NAME
AT_OWN = (("Content-Type", "application/json"), ("X-Factory", "decide"), ("Origin", OWN_ADDRESS))


def through_gateway(method, target, headers=(), body=None, source="203.0.113.9", cookies=(), host=NAME, domain=NAME, stage="$default", route="$default", packed=False):
    """A request to a floor at an address of its own, as an API Gateway HTTP API hands it over (payload format 2.0):
    sent to `domain` (what AWS routed it by), with `host` as the Host header the caller wrote."""
    headers = [("Host", host), *headers, *([("Cookie", "; ".join(cookies))] if cookies else [])]
    found = same.as_event(method, target, headers, (b"" if method == "POST" else None) if body is None else body, source, packed, gateway=True, domain=domain)
    if stage != "$default":                              # a named stage puts its own name in front of the path
        found["rawPath"] = found["requestContext"]["http"]["path"] = f"/{stage}{found['rawPath']}"
    found["requestContext"]["stage"], found["routeKey"], found["requestContext"]["routeKey"] = stage, route, route
    return found


class AnAddressOfItsOwn(unittest.TestCase):
    """A floor reached through an API Gateway HTTP API at an address of its own, with no function URL at all. Its
    role may use the key only for words that name that address, as hosting/aws_serverless.py writes it."""

    def setUp(self):
        self.world = Function(self, FACTORY_HOSTED=OWN_ADDRESS)
        self.role = before.HeldTo(self.world.kms, OWN_ADDRESS)
        self.world.kms = self.role                       # every request to KMS goes through the role's leave
        self.copy = self.world.copy()

    def sign_in(self, start=None, back=None, source="203.0.113.9"):
        """One click, through the gateway: off to GitHub on one copy, and back on another (or the same). -> (what
        the start answered, what the way back answered)."""
        start, back = start or self.copy, back or start or self.copy
        begun = read(start(through_gateway("GET", "/signin/start", source=source)))
        attempt = begun[2][-1].split(";")[0]
        state = dict(urllib.parse.parse_qsl(begun[3]["Location"].partition("?")[2]))["state"]
        return begun, read(back(through_gateway("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), cookies=(attempt,), source=source)))

    def test_the_floor_answers_at_its_own_address_through_the_gateway_as_it_does_anywhere(self):
        status, page, _, headers = read(self.copy(through_gateway("GET", "/")))
        self.assertEqual((status, page, headers["Content-Type"], headers["Strict-Transport-Security"]), (200, app.as_files(pathlib.Path(app.PAGE).read_bytes())[0], "text/html; charset=utf-8", "max-age=31536000"))
        status, me, _, _ = read(self.copy(through_gateway("GET", "/api/v1/me", packed=True)))
        self.assertEqual((status, me["signed_in"], me["one_click"]), (200, False, True))
        self.assertEqual(read(self.copy(through_gateway("GET", "/healthz")))[0], 200)
        self.assertIn(f"The factory floor for {SHOP} answers at {OWN_ADDRESS}/ on AWS Lambda. People sign in with GitHub (one click)", self.world.log())
        self.sign_in()
        asked = {name for _, name, *_ in self.world.table.asked}
        self.assertTrue(asked and all(name.startswith(NAME + "|") for name in asked), asked)      # everything it keeps is under its own address

    def test_the_version_question_has_a_route_of_its_own_and_every_neighbour_of_it_is_still_shut_out(self):
        """(0.147.0, the owner's decision) One route beside `$default`: a GET of /api/v1/projects/OWNER/REPO/version, to
        the letter and asking nothing more. Another route, or anything more by this one, is a decision of its own."""
        mine = next(c for c in self.sign_in()[1][2] if c.startswith("__Host-factory_session=")).split(";")[0]
        path, route = f"/api/v1/projects/{SHOP}/version", "GET /api/v1/projects/{owner}/{repo}/version"
        self.assertEqual(on_lambda.VERSION_ROUTE, route)

        def ask(method="GET", target=path, by=route, stage="$default"):
            return read(self.copy(through_gateway(method, target, cookies=(mine,), route=by, stage=stage)))
        plain = ask(by="$default")
        self.assertEqual(plain[0], 200)
        self.assertEqual(ask()[:3], plain[:3])                                           # the same question, the same answer
        for name in ("A-b_9/c.d_e-f", "a" * 39 + "/" + "b" * 100):                       # GitHub's names, whether or not one is served here: the app's own answer
            self.assertEqual(ask(target=f"/api/v1/projects/{name}/version")[:2], (404, {"error": "This server does not answer for that project."}), name)
        asked = len(self.world.table.asked)
        shut = (404, {"error": "There is nothing at that address."}, [])
        with mock.patch.object(on_lambda, "through", side_effect=AssertionError("it reached the app")):
            for method in ("POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "get"):
                self.assertEqual(ask(method)[:3], shut, method)
            for target in (path + "/", path + "/x", path + "//", "/" + path, path.replace("/version", "//version"), path.replace("/version", "/Version"), path.replace("/api", "/API"),
                           path.replace("/v1", "/v2"), path + "s", path + ";x", path + "%20", path + "%0a", path + ".", path + "#x", path.replace("example/shop", "example%2Fshop"),
                           path.replace("example/shop", "example%2fshop"), path.replace("/version", "%2Fversion"), path.replace("version", "%76ersion"), path.replace("example/shop", "example"),
                           path.replace("example/shop", "example/shop/more"), path.replace("example/shop", "../projects"), path.replace("example/shop", "example/.."), path.replace("example/shop", "example/."),
                           path.replace("example/shop", "./shop"), path.replace("example/shop", "example/%2e%2e"), path.replace("example/shop", "exam.ple/shop"), path.replace("example/shop", "a" * 40 + "/shop"),
                           path.replace("example/shop", "example/" + "b" * 101), path.replace("example/shop", "/shop"), path.replace("example/shop", "example/"),
                           path + "?fresh=1", path + "?watch=1", path + "?x",
                           *(f"/api/v1/projects/{SHOP}/{what}" for what in ("state", "history", "describe", "access", "cost", "my-requests", "release", "merge")),
                           "/api/v1/projects", "/api/v1/me", "/api/v1/repositories", "/api/v1/github/events", "/", "/signin/start", "/healthz"):
                self.assertEqual(ask(target=target)[:3], shut, target)
            for by in ("GET " + path, "ANY /{proxy+}", "GET /api/v1/projects/{proxy+}", "ANY /api/v1/projects/{owner}/{repo}/version", "POST /api/v1/projects/{owner}/{repo}/version",
                       route + " ", route.lower(), "GET /api/v1/projects/{owner}/{repo}/state", "GET /api/v1/projects/{a}/{b}/version", "", None):
                self.assertEqual(ask(by=by)[:3], shut, by)
            self.assertEqual(ask(stage="prod")[:3], shut)
            staged = through_gateway("GET", path, cookies=(mine,), route=route)
            staged["requestContext"]["stage"] = "prod"                                   # (another stage, whatever its path looks like)
            self.assertEqual(read(self.copy(staged))[:3], shut)
            twice = through_gateway("GET", path, cookies=(mine,), route=route)            # (AWS says the route twice, and the two must agree)
            twice["requestContext"]["routeKey"] = "$default"
            self.assertEqual(read(self.copy(twice))[:3], shut)
            for beside in ("GET /api/v1/projects/{owner}/{repo}/state", "", None):       # (nor is the one inside enough alone)
                twice = through_gateway("GET", path, cookies=(mine,), route=route)
                twice["routeKey"] = beside
                self.assertEqual(read(self.copy(twice))[:3], shut, beside)
            del twice["routeKey"]
            self.assertEqual(read(self.copy(twice))[:3], shut)
        self.assertEqual(len(self.world.table.asked), asked)
        elsewhere = read(self.copy(through_gateway("GET", path, cookies=(mine,), route=route, domain="other.example.com")))
        self.assertEqual(elsewhere[0], 403)                                              # and at the floor's own address only

    def test_the_route_is_not_one_a_function_url_has(self):
        found = event("GET", f"/api/v1/projects/{SHOP}/version")
        found["routeKey"] = found["requestContext"]["routeKey"] = on_lambda.VERSION_ROUTE
        self.assertEqual(on_lambda.front(found, None), (404, "There is nothing at that address."))

    def test_a_request_sent_to_any_other_address_is_refused_before_the_app_sees_it_whatever_its_host_header_says(self):
        read(self.copy(through_gateway("GET", "/")))
        asked = len(self.world.table.asked)
        for domain in (HOST, "a1b2c3d4e5.execute-api.eu-west-2.amazonaws.com", "other.example.com", "floor.example.com.evil.example", ""):
            for host in (NAME, domain):
                found = read(self.copy(through_gateway("GET", "/api/v1/me", host=host, domain=domain)))
                self.assertEqual(found[0], 400 if not domain else 403, (domain, host))
        self.assertEqual(read(self.copy(event("GET", "/api/v1/me")))[0], 403)            # an event from a function URL: this floor has none, and it is not its address
        self.assertEqual(len(self.world.table.asked), asked)                             # none of them reached the app
        self.assertIn("A request was refused before the app saw it", self.world.log())
        self.assertEqual(read(self.copy(through_gateway("GET", "/api/v1/me", domain=NAME.upper())))[0], 200)       # (names are the same in either case)

    def test_the_host_the_caller_writes_is_still_checked_against_the_floors_own(self):
        for host in ("evil.example", HOST, "floor.example.com:8443"):
            self.assertEqual(read(self.copy(through_gateway("GET", "/", host=host)))[0], 403, host)

    def test_a_request_by_a_named_stage_or_another_route_is_refused_and_never_guessed_at(self):
        for stage, route in (("prod", "$default"), ("$default", "ANY /{proxy+}"), ("prod", "GET /api/v1/me"), ("$default", None)):
            found = read(self.copy(through_gateway("GET", "/api/v1/me", stage=stage, route=route)))
            self.assertEqual(found[:2], (404, {"error": "There is nothing at that address."}), (stage, route))
        self.assertEqual(read(self.copy(through_gateway("GET", "/api/v1/me")))[0], 200)

    def test_one_click_goes_off_to_github_and_back_through_the_gateway_with_the_floors_own_address_throughout(self):
        begun, back = self.sign_in()
        status, _, cookies, headers = begun
        sent = dict(urllib.parse.parse_qsl(headers["Location"].partition("?")[2]))
        self.assertEqual((status, sent["redirect_uri"]), (302, OWN_ADDRESS + "/signin/callback"))       # GitHub sends the browser back to the address of its own
        self.assertEqual(len(cookies), 1)
        self.assertRegex(cookies[0], r"^__Host-factory_signin=[^;]+; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=600$")      # out through the list of cookies, whole
        self.assertNotIn("Set-Cookie", headers)
        status, page, cookies, headers = back
        self.assertEqual((status, headers["Content-Type"], headers["Referrer-Policy"]), (200, "text/html; charset=utf-8", "no-referrer"))
        self.assertIn(b"Opening the factory floor", page)
        self.assertEqual(len(cookies), 2)
        self.assertRegex(cookies[0], r"^__Host-factory_session=[^;]+; Path=/; HttpOnly; SameSite=Strict; Secure; Max-Age=\d+$")
        self.assertRegex(cookies[1], r"^__Host-factory_signin=; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=0$")
        self.assertEqual([fields["redirect_uri"] for url, fields in self.world.gh.asked if url == signin.TOKEN], [OWN_ADDRESS + "/signin/callback"])      # and the same address when the code is swapped
        mine = cookies[0].split(";")[0]
        status, me, _, _ = read(self.copy(through_gateway("GET", "/api/v1/me", cookies=("theme=dark", mine))))
        self.assertEqual((status, me["signed_in"]), (200, True))
        # Every word KMS was sent named the address of its own, and the role's leave held to it refused nothing.
        self.assertEqual((self.role.refused, {body["EncryptionContext"]["server"] for body in self.role.sent}), ([], {OWN_ADDRESS}))
        status, _, cookies, _ = read(self.copy(through_gateway("POST", "/api/v1/sign-out", AT_OWN, cookies=(mine,))))
        self.assertEqual((status, read(self.copy(through_gateway("GET", "/api/v1/me", cookies=(mine,))))[1]["signed_in"]), (200, False))
        for secret in (*self.world.gh.issued, SECRET_MARK, mine.split("=", 1)[1]):
            self.assertNotIn(secret, self.world.everything_said())

    def test_the_way_back_may_land_on_a_copy_that_was_cold_and_has_never_seen_the_sign_in(self):
        later = self.world.copy()                        # built at its first event, which is GitHub's way back
        _, back = self.sign_in(start=self.copy, back=later)
        self.assertEqual(back[0], 200)
        self.assertEqual(len(self.world.secrets.asked), 2)                    # each copy read the secret once, as it was built
        mine = back[2][0].split(";")[0]
        self.assertTrue(read(self.copy(through_gateway("GET", "/api/v1/me", cookies=(mine,))))[1]["signed_in"])       # and the first copy knows the session too

    def test_a_secret_that_cannot_be_read_as_the_way_back_lands_is_said_in_a_page_and_loading_it_again_later_finishes(self):
        later = self.world.copy()
        begun = read(self.copy(through_gateway("GET", "/signin/start")))
        attempt = begun[2][-1].split(";")[0]
        state = dict(urllib.parse.parse_qsl(begun[3]["Location"].partition("?")[2]))["state"]
        back = through_gateway("GET", "/signin/callback?" + urllib.parse.urlencode({"code": "the-code", "state": state}), cookies=(attempt,))
        self.world.secrets.how, self.world.wall[0] = "AccessDeniedException", 1000.0
        status, page, cookies, headers = read(later(back))
        self.assertEqual((status, cookies, headers["Content-Type"], headers["Retry-After"], headers["Referrer-Policy"]), (503, [], "text/html; charset=utf-8", "15", "no-referrer"))
        self.assertIn(b"wait a quarter of a minute and load this page again", page)
        self.assertNotIn(b"the-code", page)
        self.assertNotIn(state.encode(), page)
        self.assertEqual([url for url, _ in self.world.gh.asked if url == signin.TOKEN], [])      # GitHub's code was not spent
        self.world.secrets.how, self.world.wall[0] = None, 1016.0
        status, _, cookies, _ = read(later(back))        # loaded again, a quarter of a minute on
        self.assertEqual((status, cookies[0].startswith("__Host-factory_session=")), (200, True))
        self.assertNotIn(SECRET_MARK, self.world.everything_said())


class Stub:
    """A copy with a build of the test's own, to look at the entry alone."""

    def __init__(self, test, built="ok", env=None):
        self.builds, self.said, self.api, self.handled, self.ran, self.wall, self.how = [], [], made_up_aws.Functions(), [], [], [1000.0], built
        stub = self

        class Handler(app.handler(same.Floor(), b"<p>the page</p>", None, app.Site(ADDRESS))):
            def do_GET(self):                            # noqa: N802
                stub.handled.append(self.path)
                if self.path == "/boom":
                    raise RuntimeError("words nobody should repeat")
                if self.path == "/leave":
                    stub.left()
                if self.path == "/huge":
                    return self._send(200, "text/plain", b"x" * (on_lambda.LARGEST + 1))
                return super().do_GET()

        class SignIns:
            def run_jobs(self):
                stub.ran.append("jobs")
                stub.left()                              # even a job that leaves another to be done
                if stub.how == "jobs fail":
                    raise RuntimeError("words nobody should repeat")
                return 1

        def build(argv, sharing=None, proxied=True):
            self.builds.append((list(argv), sharing, proxied, os.environ.get("FACTORY_SIGN_IN_SECRET")))
            os.environ.pop("FACTORY_SIGN_IN_SECRET", None)       # as app.build does
            self.left = lambda: sharing["start"](lambda: None)
            if self.how == "refused":
                return 2
            if self.how == "leaves":
                raise SystemExit(2)
            return app.Built(None, app.Site(ADDRESS if self.how != "not hosted" else ""), [SHOP], False, self.how != "no store", lambda: (Handler, SignIns()))
        patch = mock.patch.dict(os.environ, {**SETTINGS, **(env or {})} if env is not None else SETTINGS, clear=True)
        patch.start()
        test.addCleanup(patch.stop)
        if env is not None:
            for name in [name for name in SETTINGS if name not in env and name.startswith("FACTORY_")]:
                os.environ.pop(name, None)
        self.copy = on_lambda.Copy(build=build, opener=self.api, access=lambda: made_up_aws.ACCESS, clock=lambda: self.wall[0],
                                   say=lambda text: None if text.startswith("The factory floor for") else self.said.append(text))


class TheEntry(unittest.TestCase):
    def test_an_event_that_is_neither_a_request_nor_the_jobs_is_refused_and_nothing_is_done(self):
        stub = Stub(self)
        url = event("GET", "/")
        for one in ({}, None, "jobs", 7, [], {"factory": "jobs", "more": 1}, {"factory": "JOBS"}, {"factory": ["jobs"]}, {"Records": [{"eventSource": "aws:sqs", "body": "{}"}]},
                    {"source": "aws.events", "detail-type": "Scheduled Event"}, {**url, "version": "1.0"}, {k: v for k, v in url.items() if k != "rawPath"},
                    {**url, "requestContext": {"elb": {}}}, {**url, "requestContext": "http"}, {**url, "requestContext": {"http": {"sourceIp": "203.0.113.9"}}}):
            self.assertEqual(stub.copy(one), {"factory": "refused"}, one)
        self.assertEqual((stub.handled, stub.ran, stub.api.asked, stub.builds), ([], [], 0, []))
        self.assertEqual(set(stub.said), {"An event that is neither a request nor this function's own jobs event was refused."})

    def test_nothing_a_caller_sends_can_become_a_line_they_did_not_send(self):
        stub = Stub(self)
        good = event("POST", "/api/v1/projects/example/shop/release", OWN, b"{}")
        bad = []
        for change in ({"rawPath": "/a b"}, {"rawPath": "/a\r\nX-Factory: decide"}, {"rawPath": "a"}, {"rawPath": ""}, {"rawPath": "/é"}, {"rawQueryString": "a=1\r\nHost: evil.example"},
                       {"rawQueryString": "a b"}, {"rawQueryString": 7}, {"headers": {**good["headers"], "x-odd": "a\r\nHost: evil.example"}}, {"headers": {**good["headers"], "x-odd": "a\nb"}},
                       {"headers": {**good["headers"], "x-odd": "a\x00b"}}, {"headers": {**good["headers"], "x odd": "a"}}, {"headers": {**good["headers"], "x-odd:": "a"}},
                       {"headers": {**good["headers"], "x-odd": ["a"]}}, {"headers": ["host"]}, {"cookies": ["a=b\r\nHost: evil.example"]}, {"cookies": "a=b"}, {"cookies": [7]},
                       {"body": "not base64 !", "isBase64Encoded": True}, {"body": 7}, {"body": ["x"]}):
            bad.append({**good, **change})
        for method in ("GET /x", "get", "", "G\r\nT", "X" * 17):
            bad.append({**good, "requestContext": {**good["requestContext"], "http": {**good["requestContext"]["http"], "method": method}}})
        for one in bad:
            status, said, cookies, _ = read(stub.copy(one))
            self.assertEqual((status, cookies), (400, []), one)
            self.assertIn(said["error"], ("That is not a request this server can read.", "That request's body could not be read."))
        self.assertEqual(stub.handled, [])               # none of them reached the handler

    def test_the_bodys_length_is_stated_from_the_body_and_cookies_come_from_awss_list(self):
        one = event("POST", "/api/v1/projects/example/shop/release", (("Content-Type", "application/json"), ("X-Factory", "decide"), ("Origin", "http://localhost:8787")), b'{"line": "api"}')
        one["headers"].update({"host": "localhost:8787", "content-length": "3", "transfer-encoding": "chunked", "cookie": "from=a-header"})
        one["cookies"] = ["a=1", "b=2"]
        request, address = on_lambda.as_request(one)
        head, _, body = request.partition(b"\r\n\r\n")
        lines = head.decode().split("\r\n")
        self.assertEqual((lines[0], body, address), ("POST /api/v1/projects/example/shop/release HTTP/1.1", b'{"line": "api"}', "203.0.113.9"))
        self.assertEqual([line for line in lines if line.lower().startswith(("content-length", "transfer-encoding", "cookie"))], ["cookie: a=1; b=2", "content-length: 15"])
        del one["cookies"]                               # no list of AWS's: the header is what there is
        self.assertIn(b"cookie: from=a-header", on_lambda.as_request(one)[0])

    def test_a_header_this_server_checks_sent_twice_matches_nothing_so_the_request_is_refused(self):
        # AWS joins a header sent twice into one, with a comma; the HTTP server reads the first of the two. For the
        # headers that say a request is this server's own page's, the joined one is neither value: refused.
        handler = on_lambda.in_process(app.handler(same.Floor(), b"", None, app.Site(ADDRESS)))
        act = lambda *headers: on_lambda.answer(handler, same.as_event("POST", "/api/v1/projects/example/shop/release", [("Host", HOST), ("Content-Type", "application/json"), *headers],      # noqa: E731
                                                                         b"{}", "203.0.113.9", False))["statusCode"]
        self.assertEqual(act(("X-Factory", "decide"), ("Origin", ADDRESS)), 200)
        self.assertEqual(act(("X-Factory", "decide"), ("X-Factory", "decide"), ("Origin", ADDRESS)), 403)
        self.assertEqual(act(("X-Factory", "decide"), ("Origin", ADDRESS), ("Origin", "https://evil.example")), 403)
        self.assertEqual(act(("X-Factory", "decide"), ("Origin", "https://evil.example"), ("Origin", ADDRESS)), 403)

    def test_what_the_handler_did_not_foresee_is_answered_in_words_and_only_its_kind_is_logged(self):
        stub = Stub(self)
        status, said, _, headers = read(stub.copy(event("GET", "/boom")))
        self.assertEqual((status, said, headers["Cache-Control"]), (500, {"error": "Something went wrong here."}, "no-store"))
        self.assertEqual(stub.said, ["A request could not be answered (RuntimeError)."])
        self.assertEqual(read(stub.copy(event("GET", "/")))[0], 200)          # and the copy goes on answering

    def test_an_answer_too_large_for_lambda_is_said_in_words(self):
        stub = Stub(self)
        status, said, _, _ = read(stub.copy(event("GET", "/huge")))
        self.assertEqual(status, 503)
        self.assertIn("too large to send from here", said["error"])
        self.assertLess(len(json.dumps(stub.copy(event("GET", "/huge")))), 6_000_000)

    def test_lambda_is_asked_once_for_a_request_that_leaves_work_and_not_for_one_that_does_not(self):
        stub = Stub(self)
        stub.copy(event("GET", "/"))
        self.assertEqual(stub.api.asked, 0)
        stub.copy(event("GET", "/leave"))
        self.assertEqual(stub.api.invoked, [("factory-floor-shop", {"factory": "jobs"}, 2)])
        stub.copy(event("GET", "/"))                     # what one request left is not asked for again by the next
        self.assertEqual(stub.api.asked, 1)

    def test_a_run_of_the_jobs_that_leaves_more_to_do_does_not_ask_lambda_and_nor_does_the_next_request(self):
        stub = Stub(self)
        self.assertEqual(stub.copy(on_lambda.JOBS), {"factory": "jobs", "done": 1})
        stub.copy(event("GET", "/"))
        self.assertEqual((stub.ran, stub.api.asked), (["jobs"], 0))
        stub.how = "jobs fail"
        self.assertEqual(stub.copy(on_lambda.JOBS), {"factory": "jobs", "done": 0})
        self.assertEqual((stub.said, stub.api.asked), (["The jobs could not be run (RuntimeError)."], 0))

    def test_a_function_that_does_not_know_its_own_name_asks_lambda_nothing(self):
        for env in ({"AWS_LAMBDA_FUNCTION_NAME": "a/b"}, {"AWS_LAMBDA_FUNCTION_NAME": ""}, {"AWS_REGION": "nowhere"}):
            stub = Stub(self, env={**SETTINGS, **env})
            self.assertEqual(read(stub.copy(event("GET", "/leave")))[0], 404)         # answered as it would have been
            self.assertEqual((stub.api.asked, stub.said), (0, ["The jobs could not be started: this function does not know its own name and region."]))
            self.doCleanups()

    def test_a_function_not_yet_told_its_address_or_its_store_answers_nothing_and_builds_nothing(self):
        for missing in ("FACTORY_HOSTED", "FACTORY_STORE"):
            stub = Stub(self, env={k: v for k, v in SETTINGS.items() if k != missing})
            for one in (event("GET", "/"), event("GET", "/api/v1/me"), event("GET", "/healthz"), event("POST", "/api/v1/sign-in", OWN)):
                self.assertEqual(read(stub.copy(one))[0], 503)
            self.assertEqual((stub.builds, stub.handled, len(stub.said)), ([], [], 1))
            self.assertIn("has not been told its address (FACTORY_HOSTED) and its store (FACTORY_STORE) yet", stub.said[0])
            self.doCleanups()

    def test_a_copy_that_could_not_be_built_answers_nothing_and_tries_again_a_quarter_of_a_minute_later(self):
        for how in ("refused", "leaves", "not hosted", "no store"):
            stub = Stub(self, built=how)
            for _ in range(3):
                self.assertEqual(read(stub.copy(event("GET", "/")))[0], 503)
            self.assertEqual((len(stub.builds), stub.handled, len(stub.said)), (1, [], 1), how)
            stub.wall[0] += 14
            stub.copy(event("GET", "/"))
            self.assertEqual(len(stub.builds), 1)
            stub.wall[0] += 2
            stub.how = "ok"
            self.assertEqual(read(stub.copy(event("GET", "/")))[0], 200)
            self.assertEqual(len(stub.builds), 2)
            self.doCleanups()

    def test_a_clock_that_went_back_does_not_stop_a_copy_trying_again(self):
        stub = Stub(self, built="refused")
        stub.copy(event("GET", "/"))
        stub.wall[0], stub.how = 5.0, "ok"               # the wall's clock was set right, a long way back
        self.assertEqual(read(stub.copy(event("GET", "/")))[0], 200)

    def test_every_event_says_that_the_copy_may_have_been_frozen_since_the_last(self):
        stub, before_ = Stub(self), kept.THAWS[0]
        stub.copy(event("GET", "/"))
        stub.copy(on_lambda.JOBS)
        stub.copy({})
        self.assertEqual(kept.THAWS[0], before_ + 3)

    def test_what_lambda_calls_makes_one_copy_and_keeps_it(self):
        made = []
        with mock.patch.object(on_lambda, "COPY", None), mock.patch.object(on_lambda, "Copy", lambda: made.append(1) or (lambda event, context: {"answered": event})):
            self.assertEqual([on_lambda.handler(n, None) for n in range(3)], [{"answered": 0}, {"answered": 1}, {"answered": 2}])
        self.assertEqual(made, [1])


class AcrossAFreeze(unittest.TestCase):
    def test_a_connection_opened_before_a_freeze_is_closed_and_not_used_again(self):
        made = []

        class Connection:
            def __init__(self, host, timeout=None):
                self.host, self.closed, self.asked = host, False, []
                made.append(self)

            def request(self, method, path, headers=None):
                assert not self.closed
                self.asked.append(path)

            def getresponse(self):
                return types.SimpleNamespace(status=200, reason="OK", headers={}, read=lambda: b"{}")

            def close(self):
                self.closed = True
        ask = lambda opener, host, path: opener(__import__("urllib.request").request.Request(f"https://{host}{path}"), timeout=5)      # noqa: E731
        with mock.patch.object(kept.http.client, "HTTPSConnection", Connection), mock.patch.object(kept.urllib.request, "getproxies", lambda: {}):
            opener = kept.Keepalive()
            for path in ("/a", "/b"):
                ask(opener, "api.github.com", path)
            ask(opener, "uploads.github.com", "/c")
            self.assertEqual([(one.host, one.asked, one.closed) for one in made], [("api.github.com", ["/a", "/b"], False), ("uploads.github.com", ["/c"], False)])
            kept.thawed()
            ask(opener, "api.github.com", "/d")
            ask(opener, "api.github.com", "/e")
            self.assertEqual([(one.host, one.asked, one.closed) for one in made],
                             [("api.github.com", ["/a", "/b"], True), ("uploads.github.com", ["/c"], True), ("api.github.com", ["/d", "/e"], False)])

    def test_the_clock_a_copy_remembers_by_is_the_walls_and_never_goes_back(self):
        wall = [100.0]
        clock = on_lambda.Steady(lambda: wall[0])
        self.assertEqual(clock(), 100.0)
        wall[0] = 4000.0                                 # an hour frozen is an hour gone
        self.assertEqual(clock(), 4000.0)
        wall[0] = 3990.0
        self.assertEqual(clock(), 4000.0)

    def test_a_reading_a_copy_remembers_is_old_after_a_freeze_however_little_the_copy_ran(self):
        world = Function(self)
        copy = world.copy()
        mine = world.sign_in(copy)
        read(copy(event("GET", f"/api/v1/projects/{SHOP}/state", cookies=(mine,))))
        copy(on_lambda.JOBS)
        self.assertEqual(read(copy(event("GET", f"/api/v1/projects/{SHOP}/state", cookies=(mine,))))[1].get("reading"), None)
        floor = copy.signins.projects_for(mine.split("=", 1)[1]).floors[SHOP]
        self.assertIsInstance(floor.clock, on_lambda.Steady)                  # not a clock that counts only while the process runs
        self.assertIs(copy.signins.rooms[SHOP].own_clock, floor.clock)
        with mock.patch.object(time, "monotonic", lambda: 1.0):               # such a clock, stopped; the wall's goes on
            floor.clock.last += app.KEPT_SECONDS + 1
            for room in copy.signins.rooms.values():
                room.clock = lambda: time.time() + app.KEPT_SECONDS + 1
            status, said, _, _ = read(copy(event("GET", f"/api/v1/projects/{SHOP}/state", cookies=(mine,))))
        self.assertEqual((status, said["reading"]), (200, True))             # aged: handed out as the older one it is, and a newer one left to be made

    def test_a_reading_that_cannot_even_be_left_to_be_done_is_said_and_still_not_made_inside_the_request(self):
        world = Function(self)
        copy = world.copy()
        mine = world.sign_in(copy)
        read(copy(event("GET", f"/api/v1/projects/{SHOP}/state", cookies=(mine,))))
        copy(on_lambda.JOBS)
        floor = copy.signins.projects_for(mine.split("=", 1)[1]).floors[SHOP]
        floor.clock.last += app.KEPT_SECONDS + 1          # the reading has aged
        for room in copy.signins.rooms.values():
            room.clock = lambda: time.time() + app.KEPT_SECONDS + 1
        world.table.how, world.table.only = "ThrottlingException", lambda target, name: target == "PutItem" and "|room/" in name      # the table will not take the job
        asked = world.api.asked
        status, said, _, _ = read(copy(event("GET", f"/api/v1/projects/{SHOP}/state", cookies=(mine,))))
        self.assertEqual((status, said["as_of"], said["reading"], said["reading_failed"]), (200, "2026-01-16T12:00:01Z", False, "A newer reading could not be asked for just now. Try again in a moment."))
        self.assertEqual((len(world.read), world.api.asked), (1, asked))      # a long-lived copy would have read GitHub there and then


class Themed(unittest.TestCase):
    def test_a_function_serves_its_floors_theme_and_refuses_one_the_app_does_not_ship(self):
        world = Function(self, FACTORY_THEME="control-room")
        status, page, _, _ = read(world.copy()(event("GET", "/")))
        self.assertEqual((status, page), (200, app.as_files(app.themes.page_for(pathlib.Path(app.PAGE).read_bytes(), "control-room"))[0]))
        world = Function(self, FACTORY_THEME="nosuch")
        self.assertEqual(read(world.copy()(event("GET", "/")))[0], 503)
        self.assertIn("There is no theme called 'nosuch'", world.log())


if __name__ == "__main__":
    unittest.main()
