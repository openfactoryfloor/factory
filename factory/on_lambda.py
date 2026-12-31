"""The hosted factory floor on AWS Lambda: it runs while somebody is asking, and costs nothing while nobody is.
docs/SERVERLESS.md says what that takes; hosting/aws_serverless.py sets one up.

    handler(event, context)          what Lambda calls. Name it as the function's handler: factory.on_lambda.handler

A copy of the server on Lambda is the same server (app.py), built the same way from the same settings (the
function's environment variables, as a container's are), with a shared store (`FACTORY_STORE`: store.py,
shared.py). Three things differ, and they are all here:

NOTHING LISTENS. Lambda hands the function one event for each request, and takes one answer back. A request
reaches it by one of two fronts, which hand over the same kind of event (payload format 2.0) and take the same
kind of answer: the function's own FUNCTION URL (`https://ID.lambda-url.REGION.on.aws`), or an API Gateway HTTP
API with an address of its own (`https://floor.example.com`), when the function has no URL at all (`front`). The event is written out as the request it stands for and handed to app.py's own request handler, in this
process: the very class the HTTP server runs, reading from a buffer where it would read from a connection, and
writing to one. What it wrote is then read back and handed to Lambda. No server runs here, and there is no second
copy of any route, check or header to keep in step with the first (`as_request`, `through`, `as_result`).

WHO IS CALLING is what AWS says (`requestContext.http.sourceIp`), and nothing else. A container behind a proxy
of ours believes the proxy's X-Forwarded-For; here anything in a header was, or could have been, written by the
caller, so the handler is built never to look at one (app.handler, `proxied=False`).

NOTHING HAPPENS BETWEEN REQUESTS. Lambda freezes the process when the answer has gone, for minutes or hours, and
may run several copies at once. So:

  - Everything is built once for each copy and kept (`Copy.ready`): at its first event, not as the module is
    loaded. Lambda allows ten seconds for loading, and a copy that overran them would be started again and
    again; an event has the function's whole timeout. Building asks AWS for as little as it can (the secret,
    when one is named, and one read of the table). Each project's history is fetched from the bucket when that
    project is first asked about, and tidying up after an earlier way of running is left for a run of the jobs.
  - What is left to be done later (a reading of GitHub, a cost report: shared.py's JOBS) is never done inside a
    request, not even the first reading of a project. When a request leaves a job, this copy asks Lambda, before
    it answers, to run THIS function once more without waiting for it (`Copy._invoke`), with a small event of our
    own that names the project the job is for, {"factory": "jobs", "project": "OWNER/REPO"} (`jobs_asked`). That
    run does that project's jobs (`SignIns.run_jobs(project)`) and ends. It never asks for another
    run, so nothing loops. A run that finds nothing to do, or finds another copy doing it (each job has a lease),
    ends at once. If Lambda could not be asked, the request is answered all the same: the job stays in the store
    and the page's next ask tries again. The event as copies before 0.97.0 sent it, {"factory": "jobs"}, naming
    no project, is still taken: it walks every project served (only a fixed list can be walked). A floor whose
    projects are records in its store (app.listed) refuses it, out loud, and leaves every job where it is; and
    when it cannot read its list just then, the named project's jobs stay where they are too.
  - No connection is trusted across a freeze (kept.thawed), and no clock but the wall's (`Steady`).

AN EVENT THAT IS NEITHER a request (from either front) nor our own jobs event is refused and does nothing. A
request is answered only when AWS says it came to this floor's own address (`requestContext.domainName`: for an
HTTP API AWS says it should be the incoming Host header, and the gateway picks the API by that very name, so a
request naming another reaches some other API or none; the app checks Host itself as well), by the one plain way in: the `$default` route of the `$default` stage, where the
path arrives as the browser sent it. A request that names another address, or came by a named stage (whose name
AWS puts in front of the path), is refused and never reaches the handler (`front`).

A COPY THAT COULD NOT BE BUILT (a setting that cannot be, a secret that could not be read, a table that is not
there) answers every request 503, in words, and nothing else: it never comes up half made. It says why in its log
once, and tries to build itself again at a request a quarter of a minute later.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import time

LOADING = time.perf_counter()    # (how long this module and all it needs take to load: `loaded`)

import json
import os
import re
import sys
import urllib.error
import urllib.request

from . import app, keep, kept, served, signin

JOBS = {"factory": "jobs"}       # our own event: do what was left to be done, and end. With "project" as well, for that project alone
AGAIN_SECONDS = 15               # a copy that could not be built tries again no sooner than this
INVOKE_TIMEOUT = 2               # seconds to ask Lambda to run the jobs. It answers in a few hundredths of one, and a request waits no longer on it:
                                 # an ask that is lost only delays the job, which is still in the store
LARGEST = 4_400_000              # bytes of one answer's body. Lambda takes 6 MB for a whole answer, and the body is sent as base64 (a third larger).
                                 # (An HTTP API would carry 10 MB, but what it carries is Lambda's answer, so Lambda's 6 MB is the limit on both fronts)
METHOD = re.compile(r"[A-Z]{1,16}")
TARGET = re.compile(r"/[!-~]{0,8000}")                   # a path and its question: plain characters, no space, nothing that could end a line
NAME = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,200}")  # a header's name, as HTTP has it
FUNCTION = re.compile(r"[A-Za-z0-9_-]{1,64}")
URL_FRONT = re.compile(r"[a-z0-9]{1,64}\.lambda-url\.[a-z]{2}(?:-[a-z]+)+-\d\.on\.aws")     # a function URL's own address, as AWS names it
DEFAULT = "$default"             # the route and the one stage a floor is reached by: the path then arrives as it was sent
# (0.147.0, the owner's decision) THE ONE OTHER ROUTE, on an HTTP API: "has this project changed?", which open pages ask
# every few seconds, so that AWS can hold it to a limit of its own. The route by exactly this name, for exactly these paths.
VERSION_ROUTE = "GET /api/v1/projects/{owner}/{repo}/version"
VERSION_PATH = re.compile(r"/api/v1/projects/[A-Za-z0-9_-]{1,39}/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,99}/version")      # GitHub's names: an account's has no dot
# THE TWO WAYS IN FOR A PERSON'S OWN AGENTS (agents.py, docs/YOUR_AGENTS.md), on a floor that lets them in and on no other: the
# one address MCP is asked at, and the looks by address. Each a route of its own, so that AWS can hold each to a limit.
AGENT_ROUTES = {"POST /mcp": ("POST", re.compile(r"/mcp")), "GET /agent/{proxy+}": ("GET", re.compile(r"/agent/[A-Za-z0-9._/-]{1,250}"))}
THEIRS = ("date", "content-length", "connection")       # of an answer, what belongs to whoever holds the connection: here that is AWS, which writes its own
PLAIN = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "Content-Type": "application/json; charset=utf-8"}


class Bad(Exception):
    """The event is not a request that could have been sent over HTTP. The message is safe to show."""


class Steady:
    """The wall's clock, never going back. For what a copy remembers by itself (how old a reading is, when GitHub
    last said yes to somebody): a clock that counts only while the process runs is not known to count the time a
    frozen copy was frozen, and an answer five minutes old must not look young for hours."""

    def __init__(self, clock=time.time):
        self.clock, self.last = clock, float("-inf")

    def __call__(self) -> float:
        self.last = max(self.last, self.clock())
        return self.last


def is_request(event) -> bool:
    """Is this a request's event (payload format 2.0), from a function URL or an API Gateway HTTP API? Only AWS's
    own fronts make one of this shape: what a caller sends is inside it, under `body`, and cannot change its shape."""
    http = event.get("requestContext", {}).get("http") if isinstance(event, dict) and isinstance(event.get("requestContext"), dict) else None
    return isinstance(http, dict) and event.get("version") == "2.0" and isinstance(event.get("rawPath"), str) and isinstance(http.get("method"), str)


def asks_the_version(event: dict) -> bool:
    """Did this come by VERSION_ROUTE, as only that one question does: a GET, of its path to the letter, asking nothing
    more? AWS matches a route by the shape of a path alone, so everything is looked at again here. It lets nobody in to
    anything: the same question by `$default` is answered the same, by the same sign-in and the same door."""
    context = event["requestContext"]
    return (context.get("stage") == DEFAULT and event.get("routeKey") == context.get("routeKey") == VERSION_ROUTE and context["http"]["method"] == "GET"
            and VERSION_PATH.fullmatch(event["rawPath"]) is not None and event.get("rawQueryString") in (None, ""))


def asks_as_an_agent(event: dict) -> bool:
    """Did this come by one of AGENT_ROUTES, to that route's own address to the letter? Looked at again here, as the version's is."""
    context = event["requestContext"]
    method, path = AGENT_ROUTES.get(event.get("routeKey") if isinstance(event.get("routeKey"), str) else "", (None, None))
    return (method is not None and context.get("stage") == DEFAULT and context.get("routeKey") == event["routeKey"] and context["http"]["method"] == method
            and path.fullmatch(event["rawPath"]) is not None and (method == "GET" or event.get("rawQueryString") in (None, "")))


def front(event: dict, own: str | None, agents: bool = False) -> tuple[int, str] | None:
    """Did this request come to this floor's own address, by the plain way in or by VERSION_ROUTE? None when it did; otherwise
    (the status to answer, why, in words safe to show). `agents`: the floor lets agents in (`--agents on`), so AGENT_ROUTES are
    ways in too, and the only ways to those addresses: asked for by `$default`, which has no limit of their own, they are not there.

    The two fronts hand over events of the same shape, and differ in what is checked here:

      requestContext.domainName  The address the request was sent to, as AWS states it: a function URL's own
                                 (ID.lambda-url.REGION.on.aws), or the HTTP API's custom domain (floor.example.com),
                                 or the API's own (ID.execute-api.REGION.amazonaws.com, which the tool switches off).
                                 It must be this floor's own address (`own`). For an HTTP API, AWS says it "should
                                 be the same as the incoming Host header": it is not a second witness beside Host.
                                 It fails closed all the same: the gateway chooses the custom domain, and so the
                                 API, by that name, so a request that names another never reaches this function
                                 through this API; and the app checks Host against its own address too.
      stage, routeKey            A function URL has one of each, both `$default`. An HTTP API's `$default` stage
                                 hands the path over as it was sent; any other stage puts its own name in front of
                                 it (`/prod/api/v1/me`), and this is not guessed at: such a request is refused. So is
                                 one that came by a route other than `$default`, but for the one question an API may
                                 have a route for (`asks_the_version`).
    Everything else of the two (the path, the question, the headers, the cookies, the body, who is calling) is
    read the same way, by `as_request`."""
    context = event["requestContext"]
    domain = context.get("domainName")
    if not isinstance(domain, str) or not domain:
        return 400, "That is not a request this server can read."
    gateway = not URL_FRONT.fullmatch(domain.lower())
    stage, route = context.get("stage"), event.get("routeKey", context.get("routeKey"))
    plain = (stage, route) == (DEFAULT, DEFAULT) or asks_the_version(event) or (agents and asks_as_an_agent(event)) if gateway else stage in (None, DEFAULT) and route in (None, DEFAULT)
    if not plain:
        return 404, "There is nothing at that address."
    if own is not None and domain.lower() != own.lower():
        return 403, "This server answers at its own address only."
    if agents and (event["rawPath"] == "/mcp" or event["rawPath"].startswith("/agent/")) and not (gateway and asks_as_an_agent(event)):
        return (405, "Send questions here with POST.") if event["rawPath"] == "/mcp" and context["http"]["method"] != "POST" else (404, "There is nothing at that address.")
    return None


def as_request(event: dict) -> tuple[bytes, str]:
    """(the request this event stands for, as it would have come over HTTP; the caller's address as AWS states it).

    AWS has already taken the request apart: header names in small letters, a header sent twice joined by a
    comma, the cookies in a list of their own, the body perhaps as base64. It is put back together plainly.
    Nothing in it may hold what would end a line and begin another (Bad), so nothing a caller sent can become a
    header they did not send. The length of the body is stated from the body itself, never from a header."""
    http = event["requestContext"]["http"]
    method, path, query = http["method"], event["rawPath"], event.get("rawQueryString") or ""
    target = path + ("?" + query if query else "") if isinstance(query, str) else None
    if not METHOD.fullmatch(method) or not isinstance(target, str) or not TARGET.fullmatch(target):
        raise Bad("That is not a request this server can read.")
    body = event.get("body")
    try:
        body = b"" if body is None else base64.b64decode(body, validate=True) if event.get("isBase64Encoded") else body.encode("utf-8")
    except (binascii.Error, ValueError, AttributeError, TypeError):
        raise Bad("That request's body could not be read.") from None
    headers, cookies = event.get("headers") or {}, event.get("cookies")
    if not isinstance(headers, dict) or not (cookies is None or isinstance(cookies, list)):
        raise Bad("That is not a request this server can read.")
    sent = []
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str) or not NAME.fullmatch(name) or re.search(r"[\x00\r\n]", value):
            raise Bad("That is not a request this server can read.")
        # Stated afresh below from what is really here: how long the body is, and that it is whole. The cookies
        # are AWS's list when it gave one (a browser may send them as several headers, and AWS gathers them).
        if name.lower() in ("content-length", "transfer-encoding") or (name.lower() == "cookie" and cookies is not None):
            continue
        sent.append((name, value))
    if cookies:
        if not all(isinstance(one, str) and not re.search(r"[\x00\r\n]", one) for one in cookies):
            raise Bad("That is not a request this server can read.")
        sent.append(("cookie", "; ".join(cookies)))
    if body or method not in ("GET", "HEAD"):
        sent.append(("content-length", str(len(body))))

    def plain(text: str) -> bytes:
        try:
            return text.encode("latin-1")                # as HTTP has a header: one byte for each character
        except UnicodeEncodeError:
            return text.encode("utf-8")
    lines = [f"{method} {target} HTTP/1.1".encode("ascii"), *(name.encode("ascii") + b": " + plain(value) for name, value in sent)]
    address = http.get("sourceIp")
    return b"\r\n".join(lines) + b"\r\n\r\n" + body, address if isinstance(address, str) else ""


def in_process(handler):
    """app.py's request handler, made to read a request from a buffer and write its answer to one. Everything else
    about it is the class the HTTP server runs: every route, every check, every header."""
    class InProcess(handler):
        def setup(self):
            self.connection, self.rfile, self.wfile = None, io.BytesIO(self.request), io.BytesIO()

        def finish(self):                                # nothing to close: what was written is read by `through`
            pass
    return InProcess


def through(handler, request: bytes, address: str) -> bytes:
    """Hand one request to the handler, as from this address, and take what it wrote."""
    return handler(request, (address, 0), None).wfile.getvalue()


def said(code: int, words: str, **more) -> dict:
    """An answer of this module's own, in the app's own shape for one: {"error": words}."""
    return {"statusCode": code, "headers": {**PLAIN, **more}, "cookies": [], "body": base64.b64encode(json.dumps({"error": words}).encode()).decode("ascii"), "isBase64Encoded": True}


PAGES = ("/", "/index.html", "/signin/start", "/signin/callback")      # what a browser goes to as a page, and is shown, rather than asking for from a page's script


def not_now(event: dict) -> dict:
    """The answer of a copy that could not be built (`Copy.ready`): 503, and when to try again. To a page's own
    script, in its shape for an error; to a browser that went to a page itself, a small page in words, since a
    browser shows the answer as it is. The way back from GitHub (`/signin/callback`) is such a page: the attempt
    is in the store and GitHub's code is still unused, so loading that very address again a quarter of a minute on
    finishes the sign-in, and the page says so. Nothing of the request is repeated in it."""
    again = {"Retry-After": str(AGAIN_SECONDS)}
    if event["requestContext"]["http"].get("method") == "GET" and event.get("rawPath") in app.SAID_FILES:
        # (v0.139.0) the small page's own style, which needs no copy of the app: so the page below is styled.
        body, kind = app.SAID_FILES[event["rawPath"]]
        return {"statusCode": 200, "headers": {**PLAIN, "Content-Type": kind, "Cache-Control": "public, max-age=31536000, immutable",
                                               "Content-Security-Policy": app.STRICT_POLICY},
                "cookies": [], "body": base64.b64encode(body).decode("ascii"), "isBase64Encoded": True}
    if event["requestContext"]["http"].get("method") != "GET" or event.get("rawPath") not in PAGES:
        return said(503, "This factory floor cannot answer just now. Whoever runs it will find why in its log.", **again)
    back = event.get("rawPath") == "/signin/callback"
    page = app.said_page("This factory floor cannot answer just now", [
        "It is starting, or could not start. Whoever runs it will find why in its log.",
        "If you were signing in: wait a quarter of a minute and load this page again (it carries on from where it was), or begin again." if back else "Try again in a quarter of a minute."],
        ways=((("/signin/start", "Begin again"),) if back else ()) + (("/", "Back to the factory"),))
    return {"statusCode": 503, "headers": {**PLAIN, "Content-Type": "text/html; charset=utf-8", "Referrer-Policy": "no-referrer", **again,
                                           "Content-Security-Policy": "default-src 'none'; style-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"},
            "cookies": [], "body": base64.b64encode(page).decode("ascii"), "isBase64Encoded": True}


def as_result(wrote: bytes) -> dict:
    """What the handler wrote, as Lambda takes an answer for either front (a function URL and an HTTP API's payload
    format 2.0 take the same): the status, the headers, each
    Set-Cookie as one of `cookies`, and the body as base64 (so that it arrives byte for byte, whatever it holds).
    The three headers that belong to whoever holds the connection are left to AWS (THEIRS)."""
    head, found, body = wrote.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = re.fullmatch(r"HTTP/1\.[01] (\d{3})(?: .*)?", lines[0])
    if not found or not status:
        raise ValueError("not an answer")
    headers, cookies = {}, []
    for line in lines[1:]:
        name, colon, value = line.partition(":")
        if not colon:
            raise ValueError("not an answer")
        value = value[1:] if value.startswith(" ") else value      # as it was written, to the last space
        if name.lower() == "set-cookie":
            cookies.append(value)
        elif name.lower() not in THEIRS:
            headers[name] = headers[name] + ", " + value if name in headers else value
    if len(body) > LARGEST:
        return said(503, f"The answer is too large to send from here ({len(body) // 1_000_000} MB). Whoever runs this floor will find that in its log.")
    return {"statusCode": int(status.group(1)), "headers": headers, "cookies": cookies, "body": base64.b64encode(body).decode("ascii"), "isBase64Encoded": True}


def answer(handler, event: dict, own: str | None = None, agents: bool = False) -> dict:
    """One request's event, from either front, answered by the handler (one made by `in_process`). `own`: this
    floor's own address (its name), which the event must say it was sent to (`front`)."""
    wrong = front(event, own, agents)
    if wrong:
        return said(*wrong)
    try:
        request, address = as_request(event)
    except Bad as e:
        return said(400, str(e))
    return as_result(through(handler, request, address))


def jobs_asked(event) -> tuple[bool, str | None]:
    """Is this our own jobs event, and for which project? -> (True, "OWNER/REPO") for one that names its project;
    (True, None) for one that names none, which is A WALK of every project served (as copies before 0.97.0 sent
    it, and still taken: on a list that cannot be walked it fails out loud, in `run_jobs`); (False, None) for
    anything else, which is refused as any event that is not ours is. Only the function should send it, but anybody
    let invoke the function could send anything, so it is read as a stranger's: exactly these keys, and a project
    that is a project's name and nothing else. What the name may do is no more than say where to look: a job is
    done only where one was left, and only as the person who left it, if they are still let in (shared.py)."""
    if type(event) is not dict or event.get("factory") != "jobs" or type(event.get("factory")) is not str:
        return False, None
    if event.keys() == {"factory"}:
        return True, None
    project = event.get("project")
    if event.keys() == {"factory", "project"} and type(project) is str and app.PROJECT.fullmatch(project):
        return True, project
    return False, None


def invoke(function: str, region: str, access: dict, now, opener=signin.straight, project: str | None = None) -> None:
    """THE REQUEST, whole: ask Lambda to run `function` once with our jobs event, without waiting for it (the
    Lambda API Reference: Invoke, invocation type Event, which answers 202 when it has taken the event).

        POST https://lambda.REGION.amazonaws.com/2015-03-31/functions/FUNCTION/invocations
        X-Amz-Invocation-Type: Event
        {"factory": "jobs", "project": "OWNER/REPO"}

    naming the project whose jobs it is to do (without `project`, {"factory": "jobs"}: every project served).
    The role needs `lambda:InvokeFunction` on this one function, its own, and no other."""
    sent = json.dumps({**JOBS, "project": project} if project is not None else JOBS).encode()
    host, path = f"lambda.{region}.amazonaws.com", f"/2015-03-31/functions/{function}/invocations"
    headers = keep.sign("POST", host, path, {"content-type": "application/json", "x-amz-invocation-type": "Event"}, hashlib.sha256(sent).hexdigest(), region, access, now, service="lambda")
    with opener(urllib.request.Request(f"https://{host}{path}", data=sent, method="POST", headers=headers), timeout=INVOKE_TIMEOUT) as resp:
        if (getattr(resp, "status", None) or 0) != 202:
            raise OSError("not taken")
        resp.read(4096)


class Copy:
    """One copy of the server on Lambda: built once, then handed one event at a time."""

    def __init__(self, environ=os.environ, build=app.build, opener=signin.straight, access=keep.container_access, clock=time.time, say=None):
        self.environ, self.build, self.opener, self.clock = environ, build, opener, clock
        self.say = say or (lambda text: print(text, file=sys.stderr, flush=True))
        self.access = keep.Access(access)
        self.handler, self.signins, self.tried, self.wanted, self.in_jobs, self.told, self.chores, self.host = None, None, None, set(), False, set(), [], None
        # The app takes the client secret out of the environment as it reads it. Held here as well, in memory and
        # nowhere else, so that a copy that has to build itself a second time is built with the same sign-in.
        self._secret = environ.get("FACTORY_SIGN_IN_SECRET") or ""
        self.events, self.built = None, None             # (measure.Events, only where readings are measured; the seconds it took to build this copy)

    def ready(self) -> bool:
        """Is this copy built? Built now if it is not, and no more often than every AGAIN_SECONDS."""
        if self.handler is not None:
            return True
        now = self.clock()
        if self.tried is not None and 0 <= now - self.tried < AGAIN_SECONDS:
            return False
        self.tried, began = now, time.perf_counter()
        try:
            if not self.environ.get("FACTORY_HOSTED") or not self.environ.get("FACTORY_STORE"):
                # (Without its address a copy cannot know which requests are its own page's; without a store it
                # would keep sign-ins in a memory that Lambda throws away. Neither is run on a guess.)
                self._tell("unset", "This function has not been told its address (FACTORY_HOSTED) and its store (FACTORY_STORE) yet. Until it is, every request is answered 503.")
                return False
            if self._secret:
                self.environ["FACTORY_SIGN_IN_SECRET"] = self._secret
            made = self.build([], sharing={"start": self._left, "own_clock": Steady(), "later": True}, proxied=False)
            if not isinstance(made, app.Built) or not (made.site.hosted and made.shared):
                self._tell("build", "This copy could not be built from its settings (why is said above). Every request is answered 503 until it can be; it tries again in a quarter of a minute.")
                return False
            handler = in_process(made.handler())
            self.handler, self.signins, self.chores, self.host = handler, made.signins, list(getattr(made, "later", ())), made.site.host
            self.told.clear()
            self.built = time.perf_counter() - began
            served_here = "the projects kept as records in its store" if app.listed(made) else ", ".join(app.every_one(made.serving))      # (A WALK on the fixed list)
            self.say(f"The factory floor for {served_here} answers at https://{made.site.host}/ on AWS Lambda. People sign in with GitHub "
                     f"({'one click, begun by itself when somebody arrives with no sign-in' if getattr(made, 'auto', False) else 'one click' if made.one_click else 'a code to type'}). Readings and cost reports are left to be done by a run of this function of their own.")
            return True
        except BaseException as e:  # noqa: BLE001  whatever went wrong (argparse leaves by SystemExit), this copy answers nothing
            self._tell("build", f"This copy could not be built ({type(e).__name__}). Every request is answered 503 until it can be; it tries again in a quarter of a minute.")
            return False

    def _tell(self, about: str, words: str) -> None:
        if about not in self.told:
            self.told.add(about)
            self.say(words)

    def _left(self, work) -> None:
        """Something was left in the store to be done later (shared.SignIns: where a long-lived copy would start
        a thread). Noted with the project it is for (shared.Kick), and Lambda is asked once for that project,
        before this request's answer goes. (Work that names no project, which shared.py never hands over, is
        asked for as the jobs event that names none.)"""
        project = getattr(work, "project", None)
        self.wanted.add(project if isinstance(project, str) and app.PROJECT.fullmatch(project) else None)

    def _invoke(self, project: str | None = None) -> None:
        """Ask Lambda to run this function once more, for the jobs of `project`. It never fails a request: if Lambda cannot be
        asked the job is still in the store, and a later request that finds it waiting asks again. Asked once
        more when the first try failed at once without reaching Lambda; never after a try that was waited out,
        so a silent Lambda holds a request up for INVOKE_TIMEOUT seconds and no longer."""
        function, region = self.environ.get("AWS_LAMBDA_FUNCTION_NAME") or "", self.environ.get("AWS_REGION") or ""
        if not FUNCTION.fullmatch(function) or not keep.REGION.fullmatch(region):
            return self._tell("invoke", "The jobs could not be started: this function does not know its own name and region.")
        why = ""
        for _ in range(2):
            try:
                invoke(function, region, self.access(), self.access.clock(), self.opener, project)
                self.told.discard("invoke")
                return
            except urllib.error.HTTPError as e:
                why = f"HTTP {e.code}"                   # Lambda's own no (the role may not, or the function is at its limit): asking again at once will not help
                try:
                    e.close()
                except Exception:  # noqa: BLE001
                    pass
                break
            except Exception as e:  # noqa: BLE001
                why = type(e).__name__
                if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
                    break
        self._tell("invoke", f"The jobs could not be started ({why}). What was left to be done is still in the store; the next request that finds it asks again.")

    def __call__(self, event, context=None) -> dict:
        if not kept.measuring(self.environ):
            return self._event(event)
        if self.events is None:
            from . import measure                        # (loaded only then)
            self.events = measure.Events(self.say, LOADED)
        began = time.perf_counter()
        found = self._event(event)
        path = event["rawPath"] if is_request(event) else ""
        self.events.took("jobs" if jobs_asked(event)[0] else "version" if VERSION_PATH.fullmatch(path) else "state" if path.endswith("/state") else "other",
                         time.perf_counter() - began, self.built)
        return found

    def _event(self, event) -> dict:
        kept.thawed()                                    # whatever was open before this copy was frozen is not used again
        ours, project = jobs_asked(event)
        if ours:
            if not self.ready():
                return {"factory": "jobs", "done": 0, "ready": False}
            self.in_jobs = True
            try:
                if project is None and app.listed(self.signins):
                    # The event as copies before 0.97.0 sent it asks for a walk of every project served, and a listed
                    # floor's records cannot be walked. Refused out loud, and never taken for "nothing to do": the
                    # jobs are in the store, and a request that finds one waiting asks for a run that names it.
                    self.say("A jobs event that names no project was refused: this floor's projects are records in its store, which cannot be walked. "
                             "Nothing was done; whatever was left to be done is still in the store.")
                    return {"factory": "jobs", "refused": "no project named"}
                try:
                    served_here = project is None or self.signins.serving.has(project) is not None
                except served.Unavailable:
                    # Whether it is served cannot be told just now: that is not "not served". The jobs stay where they are.
                    self.say("The jobs for a project were not run: the list of projects this floor serves could not be read just now. They are still in the store.")
                    return {"factory": "jobs", "done": 0}
                if not served_here:
                    return {"factory": "jobs", "done": 0}       # not served here: nothing at all is done, not even this copy's own tidying; answered as an idle run is
                while self.chores:                       # what was put off as the copy was built: once, here, where nobody waits for an answer
                    try:
                        self.chores.pop()()
                    except Exception:  # noqa: BLE001  tidying that failed is tidying another copy will do
                        pass
                # One project's jobs, where the event names it (its Room alone is made, if it is not yet); one with
                # nothing waiting does nothing more than look, and is answered as any run with nothing to do is.
                return {"factory": "jobs", "done": self.signins.run_jobs() if project is None else self.signins.run_jobs(project)}
            except Exception as e:  # noqa: BLE001  the jobs are still in the store
                self.say(f"The jobs could not be run ({type(e).__name__}).")
                return {"factory": "jobs", "done": 0}
            finally:
                self.in_jobs, self.wanted = False, set()       # a run of the jobs never asks for another
        if not is_request(event):
            self.say("An event that is neither a request nor this function's own jobs event was refused.")
            return {"factory": "refused"}
        if not self.ready():
            return not_now(event)
        agents = getattr(self.signins, "agents", None) is not None
        wrong = front(event, self.host, agents)
        if wrong and wrong[0] == 405:                    # (an MCP client asks once whether it may listen: no, and nothing is wrong)
            return said(*wrong, Allow="POST")
        if wrong:                                        # never handed to the app: said once in the log, as it is a front set up wrongly or a way in that should be shut
            self._tell(f"front {wrong[0]}", "A request was refused before the app saw it: AWS says it was sent to another address than this floor's own, or came by a stage "
                                            "or a route other than $default. If this floor has an address of its own, its API's own address should be switched off (docs/SERVERLESS.md).")
            return said(*wrong)
        self.wanted = set()
        try:
            found = answer(self.handler, event, self.host, agents)
        except Exception as e:  # noqa: BLE001  the handler answers for everything it knows; this is what it does not
            self.say(f"A request could not be answered ({type(e).__name__}).")
            found = said(500, "Something went wrong here.")
        wanted, self.wanted = self.wanted, set()
        for project in sorted(wanted, key=lambda name: (name is None, name or "")):      # one for each project a job was left for: in practice a request is about one
            self._invoke(project)
        return found


COPY = None
LOADED = time.perf_counter() - LOADING


def handler(event, context=None):
    """What Lambda calls, once for each event. The copy is built before the first, and kept."""
    global COPY
    if COPY is None:
        COPY = Copy()
    return COPY(event, context)


if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):           # on Lambda: the copy is made as the module loads, and asks nobody anything until its first event
    COPY = Copy()
