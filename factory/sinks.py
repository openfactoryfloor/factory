"""Sending the record out: each event POSTed to every place the factory file names under `events:`.

    python3 -m factory.events send                      # the 30 pull requests changed most recently, and the releases
    python3 -m factory.events send --pr 12              # one pull request

The events are the ones `export` writes (events.py), from what GitHub holds, worked out afresh each time. Each goes
to each sink as one HTTPS POST: the event, exactly as `export` writes it, is the body, and nothing else is sent.

    Content-Type: application/json
    X-Factory-Event-Id: the event's id
    X-Factory-Signature-256: sha256=<the HMAC-SHA256 of the body, in hex>     (only when the sink names `sign_with`)

AS TEXT. A sink may ask for one plain sentence (`as: text`, sentences.py) in place of the event: {"text": ...}. It
is told at most once (missing one is better than saying it twice): never what happened before it was named, or,
with no memory, before the last run that kept one; written down before it is sent; never tried again after a send
that may have arrived; and never said by the sweep when a job said, or may have said, it (`taken_in_jobs`).

TWO WAYS. The gate's job and the reviewer's record job end with `send --own` (`own`): it sends the events made from
the gate's statuses THIS run set (each status names its run as its page), at once, one try each, within IN_JOB_BUDGET
seconds, never failing the job, and leaves a notice (SENT_NOTICE) naming the ids each sink took. A sweep
(starter/factory-events.yml, a few times a day) sends everything else: it reads those notices first
(`taken_in_jobs`), so nothing a job sent is sent again. Releases are left to the sweep: their events are written
from a run that has ended, and a step is always inside a run that has not: so the sweep's workflow also
runs when a release or watch run has finished (`send --releases`, `run(releases_only=True)`), waits until the newest
release event has settled, and sends the release events alone.

SENDING NEVER GETS IN THE WAY OF THE LINE. A sink that is slow, down or refusing is tried a few times (once, in a
job), each within TIMEOUT seconds, and then left for this run: what it did not take is tried again by the next sweep.
The command still ends well, and the sweep leaves a notice naming the sink, when and why, which the status report
reads (`reported`).

SENDING ONCE needs a memory, since `export` keeps nothing and a run on GitHub remembers nothing. It is a small file,
EVENTS_SENT, of which event ids went to which sink, kept behind the same interface as everything else this project
keeps (keep.py: a directory, or an S3 bucket). In the starter workflow that directory is carried from one run to the
next by GitHub's own cache, and the workflow runs one at a time (its `concurrency` group), so no two runs read the same
memory and both send. A sink takes an event when it answers 2xx; only then is the id written down. The memory is
kept as the run goes (every SAVE_EVERY events, after each sink, and on the way out of an error, Ctrl-C or SIGTERM),
so a run cut off part-way does not send the same events again next time. And a run stops beginning new sends once
BUDGET seconds could be passed, leaving the rest for the next run, well inside the starter job's 15 minutes.

  - A sink that receives JSON events is sent each event AT LEAST ONCE: whatever the memory does not show as taken is
    sent. A run that dies between sending and keeping the memory, or a memory that is lost (the cache was evicted, or
    what is there cannot be read), means some events are sent again, with the same ids. The event format already
    says repeats are harmless: a receiver keeps one event for each id.
  - THE RULE FOR A LOST MEMORY. The memory says when the last run that kept it finished (`finished`). With no memory
    at all, nothing tells a lost memory from a first run, so both are treated alike: every sink is sent what the
    look-back holds, as for a sink named for the first time. A receiver that cannot drop a repeat (a person reading a
    channel) would need the other rule, nothing dated before the sender's last finished run: that is for such a sink,
    which this version does not have, and `finished` is kept for it. The run says when it found no memory, and the
    status report repeats it.

Nothing older than OLDEST_DAYS is sent, and the memory forgets ids older than KEPT_DAYS: so an old event that a later
look-back still holds (a pull request opened long ago and changed today) is not sent again and again.

WHAT IS NEVER WRITTEN to the output, a notice or the memory: an address, a signing key, or a body. A sink is named
by the secret that holds its address, or by its place in the list (`entry 2`) when its address is written in the
factory file. Every refusal is in fixed words. The memory holds event ids, the times of those events, and for each
sink the name of its secret or a hash of its written address.

ADDRESSES. Only `https://`. Refused, from the address alone: a user name or password in it, a `#` part, anything
but plain printable characters, and a host that is `localhost` or an address on this machine, a link-local address
(where cloud machines answer questions about themselves), a multicast, reserved or unspecified address. A private
address or an internal name is allowed: on a factory you run yourself, the runner and its network are yours, and
anyone who can change the factory file can already change the workflows that run there. Names are not looked up to
check where they lead. Redirects are never followed: a 3xx is a failure.
"""
from __future__ import annotations

import contextlib
import datetime
import hashlib
import hmac
import http.client
import ipaddress
import json
import re
import signal
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__, config, events, keep, review_gate, sentences

MAX_SINKS = 10                   # sinks read from the factory file; more are refused
TRIES = 3                        # for one event to one sink, before that sink is left for this run
TIMEOUT = 5                      # seconds for each try: to connect, and for the whole answer to begin
PAUSES = (1, 3)                  # seconds between tries
PER_RUN = 300                    # events sent to one sink in one run, oldest first; the rest wait for the next run
SAVE_EVERY = 25                  # events sent between keeping the memory, so that a run cut off loses little
BUDGET = 540                     # seconds from the start of `send`: no event is begun that could end later than this
WORST_EVENT = TRIES * 2 * TIMEOUT + sum(PAUSES)   # 34 s: the longest one event to one sink can take (https_post's cap is 2 x TIMEOUT)
OLDEST_DAYS = 60                 # an event older than this is not sent
KEPT_DAYS = 70                   # ids of events older than this are forgotten
MAX_KEPT = 100_000               # ids remembered for one sink; the oldest go first
LARGEST_BODY = 64 * 1024         # an event larger than this is not sent (none is near it)
SHORTEST_KEY = 32                # characters in a signing key
EVENTS_SENT = "events-sent.json"
FORMAT = 1
NOTICE = "factory-events"        # the title of the notices a run leaves; the status report reads them
WORKFLOW = "factory-events.yml"  # the starter workflow's file name, whose runs the status report reads

ENTRY_KEYS = ("sink", "sink_secret", "sign_with", "only", "as")
FORMS = ("json", "text")           # `as`: the event itself (the default), or one plain sentence for a channel
SECRET = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,99}")
NOT_A_SECRET = ("GITHUB_", "RUNNER_", "ACTIONS_")      # names GitHub keeps for itself: never a sink's secret
EVENT_ID = re.compile(r"[A-Za-z0-9._:-]{1,128}")       # what may go in a header: nothing that could start another
LABEL = re.compile(r"entry [0-9]{1,2}|[A-Za-z_][A-Za-z0-9_]{0,99}")
WHY = re.compile(r"[a-z]+(?:-[a-z0-9]+)*")
SAID = re.compile(r"sink=(entry-[0-9]{1,2}|[A-Za-z_][A-Za-z0-9_]{0,99}) failed=([0-9TZ:-]{20}) why=([a-z0-9-]{1,40})\Z")
LOST = re.compile(r"memory=(missing|unreadable) at=([0-9TZ:-]{20})\Z")
FLOOR = re.compile(r"text-floor=([0-9TZ:-]{20})\Z")
NO_INTENT = re.compile(r"no-intent=([0-9]{1,4}) at=([0-9TZ:-]{20})\Z")
NO_STEP = re.compile(r"no-send-step=([0-9]{1,4}) at=([0-9TZ:-]{20})\Z")
LEFT = re.compile(r"left=([0-9]{1,7}) why=(time-limit|per-run-limit) at=([0-9TZ:-]{20})\Z")

# Sending from inside the job that made the events (`send --own`): seconds, in a job already running.
BUNDLE = "FACTORY_EVENTS"        # one secret holding every sink's secrets, a NAME=value line each
SENT_NOTICE = "factory-events-sent"
SENDING_NOTICE = "factory-events-sending"   # printed BEFORE a job sends to its text sinks: what it is about to say
SEND_STEP = "Send the events this run made"   # the step's name in review-gate.yml and reviewer.yml
UNSENT_NOTICE = "factory-events-unsent"     # printed AFTER: of that, what surely did not arrive (refused, an error answer, not tried)
IN_JOB_TRIES = 1                 # one try: what a sink does not take now, the next sweep sends
IN_JOB_WORST = IN_JOB_TRIES * 2 * TIMEOUT          # 10 s: the longest one event to one sink can take in a job
IN_JOB_BUDGET = 30               # seconds: no event is begun in a job that could end later than this
IN_JOB_WAIT = 2                  # seconds waited first, so that the second its own status was set in has passed
IN_JOB_PRS = 10                  # pull requests one job may have set statuses for
MAX_RUNS_READ = 60               # runs whose notices one sweep reads to learn what jobs sent themselves
OWN_KEY = r"(?:secret:[A-Za-z_][A-Za-z0-9_]{0,99}|address:[0-9a-f]{32})"
SENT_SAID = re.compile(rf"(run=([0-9]{{1,20}})((?: {OWN_KEY}=[A-Za-z0-9._:-]{{1,128}}(?:,[A-Za-z0-9._:-]{{1,128}}){{0,199}}){{1,10}})) sig=([0-9a-f]{{64}})\Z")


INTENT_SAID = re.compile(rf"(run=([0-9]{{1,20}})((?: {OWN_KEY}=[A-Za-z0-9._:-]{{1,128}}(?:,[A-Za-z0-9._:-]{{1,128}}){{0,199}}){{0,10}})) sig=([0-9a-f]{{64}})\Z")


def notice_key(environ) -> bytes | None:
    """The key that signs a job's `factory-events-sent` notice, worked out from the one secret FACTORY_EVENTS, which
    only the factory's own steps are given. Anything that can write an annotation without it (a pull request's own
    workflow, another app) cannot make a notice the sweep believes: a notice that is not signed is not read, and
    then the sweep sends those events again, which a receiver keeps once. None without the secret."""
    bundle = str(environ.get(BUNDLE) or "")
    return hmac.new(bundle.encode("utf-8"), b"factory-events-sent/1", hashlib.sha256).digest() if bundle else None


def kind_key(key: bytes, title: str) -> bytes:
    """The key a notice of this kind is signed with. A `factory-events-sent` notice is signed with the key itself;
    a `factory-events-sending` or `factory-events-unsent` notice with a key worked out from it for that kind alone.
    So a signed line of one kind, copied under another kind's title, does not verify: an intent replayed as
    "unsent" cannot free what a job already said, and a "sent" line cannot pass for either."""
    return key if title == SENT_NOTICE else hmac.new(key, f"{title}/1".encode(), hashlib.sha256).digest()


def notice_signature(key: bytes, said: str) -> str:
    return hmac.new(key, said.encode("utf-8"), hashlib.sha256).hexdigest()

# Why a sink was left, in fixed words: what the notice says, and what the status report explains.
WORDS = {
    "timeout": "it did not answer in time",
    "cut-off": "the connection broke while it was being sent",
    "unreachable": "it could not be reached",
    "tls": "its certificate could not be trusted",
    "redirect": "it answered with a redirect, which is not followed",
    "entry-refused": "its entry in the factory file could not be used",
    "address-refused": "its address is not one the factory sends to",
    "secret-not-set": "the secret holding its address is not given to the step that sends",
    "key-not-set": "the secret holding its signing key is not given to the step that sends",
    "key-too-short": f"its signing key is shorter than {SHORTEST_KEY} characters",
}


def why_words(why: str) -> str:
    """A reason from a notice, in plain words."""
    if why.startswith("answered-"):
        return f"it answered HTTP {why[9:]} each time it was tried"
    if why.startswith("refused-"):
        return f"it refused the event (HTTP {why[8:]})"
    return WORDS.get(why, "it failed")


class Sink:
    """One entry of `events:`, as far as it could be read. `problem` is a reason word when it cannot be sent to."""

    def __init__(self, label: str, key: str, address: str | None = None, secret: str | None = None,
                 sign_with: str | None = None, only: tuple | None = None, problem: str | None = None, detail: str = "",
                 text: bool = False):
        self.label, self.key, self.address, self.secret = label, key, address, secret
        self.sign_with, self.only, self.problem, self.detail, self.text = sign_with, only, problem, detail, text

    def wants(self, event: dict) -> bool:
        """Is this sink sent this event? Its `only`, or, for a text sink that names none, what a channel is sent by
        default (sentences.for_channel). A text sink is never sent an event its sentence is silent on."""
        if self.text:
            return (event["type"] in self.only if self.only else sentences.for_channel(event)) and sentences.words(event) is not None
        return not self.only or event["type"] in self.only

    def __repr__(self):                                  # never the address
        return f"Sink({self.label!r})"


def named(cfg: dict) -> bool:
    """Does the factory file name any sink at all? Without one, nothing here does anything."""
    found = (cfg.get("raw") or {}).get("events")
    return isinstance(found, list) and bool(found)


def address_problem(address) -> str | None:
    """Why this address is not one the factory sends to, in fixed words that never repeat it; None when it is."""
    if not isinstance(address, str) or not re.fullmatch(r"[!-~]{1,2048}", address):
        return "it must be one line of plain printable characters, at most 2,048 of them"
    try:
        parts = urllib.parse.urlsplit(address)
        port = parts.port
    except ValueError:
        return "it cannot be read as an address"
    if parts.scheme != "https":
        return "only https:// addresses are sent to"
    if "@" in parts.netloc:
        return "it holds a user name or password before its host"
    if parts.fragment or "#" in address:
        return "it has a # part"
    host = (parts.hostname or "").rstrip(".")
    if not host:
        return "it has no host"
    if port == 0:
        return "port 0 is not a port"
    if host == "localhost" or host.endswith(".localhost"):
        return "it is this machine"
    ip = literal(host)
    if ip is None:
        return None
    if ip.is_loopback or ip.is_unspecified:
        return "it is this machine"
    if ip.is_link_local:
        return "it is a link-local address"
    if ip.is_multicast or ip.is_reserved:
        return "it is not an address a receiver can have"
    return None


def literal(host: str):
    """The IP address a host is written as, or None when it is a name. An IPv4 address written as IPv6
    (::ffff:127.0.0.1) is the IPv4 one, whichever Python reads it."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return None
    return getattr(ip, "ipv4_mapped", None) or ip


def secret_name_problem(name) -> str | None:
    if not isinstance(name, str) or not SECRET.fullmatch(name):
        return "must be a secret's name: letters, digits and _, not starting with a digit"
    if name.upper().startswith(NOT_A_SECRET):
        return "names one of GitHub's own, which is never a sink's secret"
    if name.upper() == BUNDLE:
        return f"names {BUNDLE}, the secret that holds the others, which is never one sink's address or key"
    return None


def read_sinks(cfg: dict, environ) -> list[Sink]:
    """Every entry of `events:`, each a Sink. An entry that cannot be used is kept, with its problem, so that it is
    reported; the others are sent to as usual. `environ` holds the secrets the step was given."""
    entries = (cfg.get("raw") or {}).get("events")
    if not isinstance(entries, list):
        return []
    found, keys = [], set()
    for n, entry in enumerate(entries, 1):
        label = f"entry {n}"

        def refused(detail, why="entry-refused", label=label, key=f"entry:{n}"):
            return Sink(label, key, problem=why, detail=detail)
        if n > MAX_SINKS:
            found.append(refused(f"at most {MAX_SINKS} sinks are sent to"))
            continue
        if not isinstance(entry, dict):
            found.append(refused("an entry must be a mapping, such as `- sink_secret: FACTORY_SINK_OPS`"))
            continue
        unknown = sorted((str(k) for k in entry if k not in ENTRY_KEYS))
        if unknown:
            found.append(refused(f"it has a key the sender does not know: {unknown[0][:40]}"))
            continue
        if ("sink" in entry) == ("sink_secret" in entry):
            found.append(refused("it must give exactly one of `sink` (an address) and `sink_secret` (a secret's name)"))
            continue
        if "sink_secret" in entry:
            said = secret_name_problem(entry["sink_secret"])
            if said:
                found.append(refused(f"`sink_secret` {said}"))
                continue
            label, key = entry["sink_secret"], "secret:" + entry["sink_secret"]
        else:
            label, key = label, "address:" + hashlib.sha256(str(entry["sink"]).encode()).hexdigest()[:32]
        sign_with = entry.get("sign_with")
        if sign_with is not None:
            said = secret_name_problem(sign_with)
            if said:
                found.append(refused(f"`sign_with` {said}", label=label, key=key))
                continue
        form = entry.get("as", "json")
        if form not in FORMS:
            found.append(refused("`as` must be json or text", label=label, key=key))
            continue
        only = entry.get("only")
        if only is not None:
            if not isinstance(only, list) or not only or not all(isinstance(t, str) for t in only):
                found.append(refused("`only` must be a list of event types", label=label, key=key))
                continue
            strange = [t for t in only if t not in events.TYPES]
            if strange:
                found.append(refused(f"`only` names a type the event format does not have: {strange[0][:40]}", label=label, key=key))
                continue
            only = tuple(dict.fromkeys(only))
        if key in keys:
            found.append(refused("the same sink is named twice", label=label, key=f"entry:{n}"))
            continue
        keys.add(key)
        if "sink_secret" in entry:
            address = environ.get(entry["sink_secret"]) or ""
            if not address:
                found.append(Sink(label, key, problem="secret-not-set", detail=f"{entry['sink_secret']} is not set for the step that sends"))
                continue
            said = address_problem(address.strip())
            if said:
                found.append(Sink(label, key, problem="address-refused", detail=f"the address in {entry['sink_secret']}: {said}"))
                continue
            address = address.strip()
        else:
            address = entry["sink"]
            said = address_problem(address)
            if said:
                found.append(Sink(label, key, problem="address-refused", detail=f"its address: {said}"))
                continue
        if sign_with is not None:
            signing = environ.get(sign_with) or ""
            if not signing:
                found.append(Sink(label, key, problem="key-not-set", detail=f"{sign_with} is not set for the step that sends"))
                continue
            if len(signing) < SHORTEST_KEY:
                found.append(Sink(label, key, problem="key-too-short", detail=f"the key in {sign_with} is shorter than {SHORTEST_KEY} characters"))
                continue
        found.append(Sink(label, key, address=address, secret=entry.get("sink_secret"), sign_with=sign_with, only=only, text=form == "text"))
    return found


# ── the message ────────────────────────────────────────────────────────────────────────────────────────────────────
def body_of(event: dict) -> bytes:
    """The event exactly as `export` writes it, without the line's end."""
    return json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def signature(key: str, body: bytes) -> str:
    """The value of X-Factory-Signature-256: `sha256=` and the HMAC-SHA256 of the body, keyed with the key's UTF-8
    bytes, as 64 small hex digits."""
    return "sha256=" + hmac.new(key.encode("utf-8"), body, hashlib.sha256).hexdigest()


def text_body(sentence: str) -> bytes:
    """A text sink's body: {"text": the sentence}, and nothing else."""
    return json.dumps({"text": sentence}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def headers_for(event: dict, body: bytes, key: str | None) -> dict:
    out = {"Content-Type": "application/json", "User-Agent": f"OpenFactoryFloor-events/{__version__}", "X-Factory-Event-Id": event["id"]}
    if key:
        out["X-Factory-Signature-256"] = signature(key, body)
    return out


# ── the transport ──────────────────────────────────────────────────────────────────────────────────────────────────
def https_post(address: str, body: bytes, headers: dict, timeout: float, connection=None) -> int:
    """POST once and give the answer's status code. The answer's body is not read. Nothing follows a redirect:
    http.client never does. The whole try, from connecting to the status line and headers, must end within
    2 x `timeout` (a server that answers a byte at a time could otherwise hold it far longer)."""
    parts = urllib.parse.urlsplit(address)
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    make = connection or (lambda host, port, timeout: http.client.HTTPSConnection(host, port, timeout=timeout, context=ssl.create_default_context()))
    done: dict = {}

    def go():
        conn = None
        try:
            conn = make(parts.hostname, parts.port or 443, timeout)
            conn.request("POST", target, body=body, headers=headers)
            done["code"] = conn.getresponse().status
        except BaseException as e:                  # noqa: BLE001 - handed back to the caller below, by kind only
            done["error"] = e
        finally:
            try:
                if conn is not None:
                    conn.close()
            except Exception:                        # noqa: BLE001
                pass
    worker = threading.Thread(target=go, daemon=True)
    worker.start()
    worker.join(2 * timeout)
    if worker.is_alive():
        raise TimeoutError
    if "error" in done:
        raise done["error"]
    return done["code"]


DOUBTFUL = ("timeout", "cut-off")  # the sink may have taken it: a text sink is not asked again


def deliver(post, address: str, body: bytes, headers: dict, sleep=time.sleep, tries: int = TRIES, once: bool = False) -> str | None:
    """Try one event at one sink up to TRIES times. None when it was taken (2xx); otherwise why it was not, as a
    word. A redirect or a refusal (4xx other than 408 and 429) is not tried again: asking again will not mend it.
    With `once` (a text sink), a try that may have reached the sink (DOUBTFUL: no answer in time, or the connection
    broke after it was made) is not followed by another: a person would read it twice."""
    why = "unreachable"
    for attempt in range(tries):
        try:
            code = post(address, body, headers, TIMEOUT)
        except TimeoutError:
            why = "timeout"
        except ssl.SSLError:
            why = "tls"
        except (ConnectionRefusedError, socket.gaierror):
            why = "unreachable"                      # nothing reached it
        except Exception:                            # noqa: BLE001 - its words may hold the address: never shown
            why = "cut-off"
        else:
            if not isinstance(code, int):
                why = "unreachable"
            elif 200 <= code < 300:
                return None
            elif 300 <= code < 400:
                return "redirect"
            elif code in (408, 429) or code >= 500:
                why = f"answered-{code}"
            else:
                return f"refused-{code}"
        if once and why in DOUBTFUL:
            return why
        if attempt < tries - 1:
            sleep(PAUSES[min(attempt, len(PAUSES) - 1)])
    return why


# ── the memory ─────────────────────────────────────────────────────────────────────────────────────────────────────
class Memory:
    """Which event ids each sink has taken, kept in EVENTS_SENT at `place` (keep.Files or keep.Bucket, already the
    project's own folder). `lost` says how it was found: None (read), "missing" (nothing kept: a first run, or a
    memory lost), or "unreadable" (something is there that this code did not write, or cannot read)."""

    def __init__(self, place):
        self.place, self.lost = place, None
        self.data = {"format": FORMAT, "finished": None, "sinks": {}}
        try:
            text = place.load(EVENTS_SENT)
        except keep.KeepError:
            self.lost = "unreadable"
            return
        if text is None:
            self.lost = "missing"
            return
        try:
            held = json.loads(text)
        except (ValueError, RecursionError):
            self.lost = "unreadable"
            return
        if not self.well_made(held):
            self.lost = "unreadable"
            return
        self.data = held

    @staticmethod
    def well_made(held) -> bool:
        if not isinstance(held, dict) or held.get("format") != FORMAT or not isinstance(held.get("sinks"), dict):
            return False
        if held.get("finished") is not None and not events.is_time(held["finished"]):
            return False
        for key, sink in held["sinks"].items():
            if not isinstance(key, str) or not isinstance(sink, dict) or not events.is_time(sink.get("since")) \
                    or not isinstance(sink.get("ids"), dict) or not all(isinstance(k, str) and events.is_time(v) for k, v in sink["ids"].items()):
                return False
        return True

    def sink(self, key: str, now: str) -> dict:
        return self.data["sinks"].setdefault(key, {"since": now, "ids": {}})

    def taken(self, key: str, event_id: str) -> bool:
        return event_id in ((self.data["sinks"].get(key) or {}).get("ids") or {})

    def note(self, key: str, event: dict, now: str) -> None:
        self.sink(key, now)["ids"][event["id"]] = event["time"][:19] + "Z"

    def forget(self, key: str, event_id: str) -> None:
        ((self.data["sinks"].get(key) or {}).get("ids") or {}).pop(event_id, None)

    def tidy(self, keys: list[str], now: datetime.datetime) -> None:
        """Forget sinks no longer named, ids of events older than KEPT_DAYS, and all but the newest MAX_KEPT."""
        cutoff = (now - datetime.timedelta(days=KEPT_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.data["sinks"] = {k: v for k, v in self.data["sinks"].items() if k in keys}
        for sink in self.data["sinks"].values():
            ids = sorted(((t, i) for i, t in sink["ids"].items() if t >= cutoff), reverse=True)[:MAX_KEPT]
            sink["ids"] = {i: t for t, i in ids}

    def save(self) -> str | None:
        """Keep it. None when kept; otherwise why not, in words safe to show."""
        try:
            self.place.save(EVENTS_SENT, json.dumps(self.data, separators=(",", ":"), sort_keys=True))
        except keep.KeepError as e:
            return str(e)
        return None


# ── sending ────────────────────────────────────────────────────────────────────────────────────────────────────────
class Stopped(BaseException):
    """The run was told to stop (SIGTERM, as GitHub sends when a job is cancelled or runs out of time). It is not an
    Exception, so nothing that catches a sink's failure catches it: what was sent is kept, and the run ends."""


@contextlib.contextmanager
def stop_on_signals():
    """While sending, SIGTERM stops the run as Stopped (SIGINT already stops it as KeyboardInterrupt), so that the
    memory is kept on the way out. Only in the main thread, where Python delivers signals."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def stop(signum, frame):
        raise Stopped()
    before = signal.signal(signal.SIGTERM, stop)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, before)


def send(found: list[dict], sinks: list[Sink], memory: Memory, now: datetime.datetime, post=https_post, sleep=time.sleep,
         environ=None, clock=None, ticks=time.monotonic, began: float | None = None, tries: int = TRIES,
         worst: float = WORST_EVENT, budget: float = BUDGET, repo: str = "", server: str = "https://github.com") -> dict:
    """Send each event in `found` (in order of time) to each sink that has not taken it. Never raises for a sink.
    The answer says what was sent and what failed: {"sent": {label: count}, "failed": [{sink, when, why, detail}],
    "waiting": {label: count left for the next run}, "memory": None or how it was found, "kept": None or why not,
    "left": None, or why events were left for the next run ("time-limit" or "per-run-limit")}.

    The memory is kept as it goes: every SAVE_EVERY events, after each sink, and on the way out whatever ends the
    run (an error, Ctrl-C, Stopped). No new event is begun once BUDGET seconds from `began` (by `ticks`) could be
    passed by it: one event to one sink takes at most WORST_EVENT seconds."""
    environ = environ if environ is not None else {}
    clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
    began = ticks() if began is None else began
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    oldest = (now - datetime.timedelta(days=OLDEST_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    report = {"as_of": stamp, "sent": {}, "failed": [], "waiting": {}, "skipped": 0, "memory": memory.lost, "kept": None, "left": None}
    good = [e for e in found if not events.problems(e) and EVENT_ID.fullmatch(e["id"]) and len(body_of(e)) <= LARGEST_BODY]
    report["skipped"] = len(found) - len(good)
    out_of_time = False
    try:
        for sink in sinks:
            if sink.problem:
                report["failed"].append({"sink": sink.label, "when": stamp, "why": sink.problem, "detail": sink.detail})
                continue
            since = memory.sink(sink.key, stamp)["since"]
            # A text sink is told at most once: never what happened before it was named (or, when the memory was
            # lost, before the last run that kept one), and what it is sent is written down before the next send.
            wanted = [e for e in good if sink.wants(e) and e["time"][:19] + "Z" >= oldest and not memory.taken(sink.key, e["id"])
                      and (not sink.text or e["time"][:19] + "Z" >= since)]
            key = environ.get(sink.sign_with) if sink.sign_with else None
            sent = 0
            report["sent"][sink.label], report["waiting"][sink.label] = 0, len(wanted)
            for event in wanted[:PER_RUN]:
                if out_of_time or ticks() - began + worst > budget:
                    out_of_time = True
                    break
                body = text_body(sentences.text(event, repo, server)) if sink.text else body_of(event)
                if sink.text:
                    memory.note(sink.key, event, stamp)        # written down first: if the send is cut off, it is not said again
                    memory.save()
                why = deliver(post, sink.address, body, headers_for(event, body, key), sleep, tries, once=sink.text)
                if why and sink.text and why not in DOUBTFUL:
                    memory.forget(sink.key, event["id"])      # it surely did not arrive: the next run may say it
                    memory.save()
                if why:
                    report["failed"].append({"sink": sink.label, "when": clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
                                             "why": why, "detail": why_words(why)})
                    break
                if not sink.text:
                    memory.note(sink.key, event, stamp)
                sent += 1
                report["sent"][sink.label], report["waiting"][sink.label] = sent, len(wanted) - sent
                if sent % SAVE_EVERY == 0:
                    memory.save()
            if report["waiting"][sink.label] and not any(f["sink"] == sink.label for f in report["failed"]):
                report["left"] = "time-limit" if out_of_time else report["left"] or "per-run-limit"
            memory.save()
        memory.tidy([s.key for s in sinks], now)          # a sink that could not be sent to this time keeps what it took
        memory.data["finished"] = stamp
    finally:
        report["kept"] = memory.save()                     # also when the run is stopped part-way: what was taken stays taken
    return report


def told(report: dict, in_actions: bool) -> list[str]:
    """What a run says, line by line: plain sentences, and in GitHub Actions a notice for each failure, which the
    status report reads. No address, key or body is in any of them."""
    lines = []
    if report["memory"]:
        lines.append(("No memory of what was sent was found" if report["memory"] == "missing" else "The memory of what was sent could not be read")
                     + ", so every sink that takes events is sent what the look-back holds (a receiver keeps one event for each id), "
                     "and a channel (a text sink) is sent nothing it may have been told already.")
    for label, count in report["sent"].items():
        left = report["waiting"].get(label) or 0
        lines.append(f"{label}: {count} event{'s' if count != 1 else ''} sent" + (f", {left} left for the next run." if left else "."))
    for failed in report["failed"]:
        lines.append(f"{failed['sink']}: not sent: {failed['detail']}. The next run tries again.")
    if report["skipped"]:
        lines.append(f"{report['skipped']} event{'s' if report['skipped'] != 1 else ''} not sent: not well formed, or too large.")
    if report.get("no_intent"):
        lines.append(f"No review job has told a channel anything yet ({report['no_intent']} gate or reviewer runs read). If you expect it to, check that the "
                     "gate's and the reviewer's workflows pass the secret FACTORY_EVENTS (`events:` under `secrets:`) and run version 0.111.0 or later: "
                     "without both, a channel is never told that a change needs a person's review.")
    if report.get("no_step"):
        lines.append(f"{report['no_step']} gate or reviewer runs read have no step that sends events: they may be pinned to a version of Open Factory "
                     "Floor from before 0.111.0. Until they are moved on, a channel is never told that a change needs a person's review.")
    if report.get("text_floor"):
        lines.append(f"Channels (text sinks) were sent nothing dated before {report['text_floor']}, as there was no memory of what they had been sent: nothing is said twice.")
    left = sum(report["waiting"].values())
    if report.get("left") == "time-limit":
        lines.append(f"Sending stopped at its time limit ({BUDGET // 60} minutes); {left} event{'s' if left != 1 else ''} left for the next run.")
    elif report.get("left") == "per-run-limit":
        lines.append(f"At most {PER_RUN} events go to one sink in one run; {left} event{'s' if left != 1 else ''} left for the next run.")
    if report["kept"]:
        lines.append(f"What was sent could not be remembered: {report['kept']} The next run may send some events again.")
    if in_actions:
        for failed in report["failed"]:
            if LABEL.fullmatch(failed["sink"]) and WHY.fullmatch(failed["why"]):
                lines.append(f"::warning title={NOTICE}::sink={failed['sink'].replace(' ', '-')} failed={failed['when']} why={failed['why']}")
        if report["memory"]:
            lines.append(f"::warning title={NOTICE}::memory={report['memory']} at={report['as_of']}")
        if report.get("text_floor"):
            lines.append(f"::warning title={NOTICE}::text-floor={report['text_floor']}")
        if report.get("no_intent"):
            lines.append(f"::warning title={NOTICE}::no-intent={report['no_intent']} at={report['as_of']}")
        if report.get("no_step"):
            lines.append(f"::warning title={NOTICE}::no-send-step={report['no_step']} at={report['as_of']}")
        if report.get("left") in ("time-limit", "per-run-limit"):
            lines.append(f"::warning title={NOTICE}::left={left} why={report['left']} at={report['as_of']}")
    return lines


# ── what the status report says ────────────────────────────────────────────────────────────────────────────────────
RUNS_READ = 10                   # the sending workflow's newest finished runs read by the status report, in one request
ENDED = {"failure": "failed", "timed_out": "ran out of time", "cancelled": "was stopped", "startup_failure": "could not start",
         "action_required": "is waiting for approval", "stale": "was left unfinished"}


def ran(gh, run: dict) -> bool:
    """Did a cancelled run of the sending workflow get as far as running? A run that waited behind another and was
    replaced by a newer one (the workflow's `concurrency`) is cancelled before any step starts: that is ordinary."""
    jobs = (gh.get(f"actions/runs/{run['id']}/jobs?per_page=20") or {}).get("jobs") or []
    return any(isinstance(j, dict) and any(isinstance(st, dict) and st.get("conclusion") not in (None, "skipped") for st in j.get("steps") or [])
               for j in jobs)


def reported(gh) -> dict | None:
    """What the status report says about sending, from the starter's sending workflow: {"run": the newest
    successful run's page, "as_of": when it ended, "failed": [{sink, when, why, words}], "memory": None or how it
    was found, "left": None or {count, why}, "trouble": None or {"how": in words, "when", "run": page} for a newer
    run that did not succeed}. None when there is no finished run, or they cannot be read (the token may not read
    Actions): the status report then says nothing about sending.

    One request lists the newest RUNS_READ finished runs. A cancelled one is read once more to tell a run that was
    stopped from one that was only replaced while it waited; past one such, cancelled runs are passed over. If no
    successful run is among them, one more request finds the newest. Then its jobs, and their notices."""
    try:
        listed = gh.get(f"actions/workflows/{WORKFLOW}/runs?status=completed&per_page={RUNS_READ}")
        runs = [r for r in (listed.get("workflow_runs") if isinstance(listed, dict) else None) or [] if isinstance(r, dict) and type(r.get("id")) is int]
        if not runs:
            return None
        trouble, good, looked = None, None, 0
        for one in runs:
            how = one.get("conclusion")
            if how == "success":
                good = one
                break
            if how not in ENDED or trouble:
                continue
            if how == "cancelled":
                if looked:
                    continue
                looked += 1
                if not ran(gh, one):
                    continue
            trouble = {"how": ENDED[how], "when": one.get("updated_at") if events.is_time(one.get("updated_at")) else None,
                       "run": one.get("html_url") if str(one.get("html_url") or "").startswith("https://") else None}
        if good is None:
            found = gh.get(f"actions/workflows/{WORKFLOW}/runs?status=success&per_page=1")
            good = next((r for r in (found.get("workflow_runs") if isinstance(found, dict) else None) or [] if isinstance(r, dict) and type(r.get("id")) is int), None)
        out = {"run": None, "as_of": None, "failed": [], "memory": None, "left": None, "trouble": trouble, "text_floor": None, "no_intent": 0, "no_step": 0}
        if good is None:
            return out if trouble else None
        out["run"] = good.get("html_url") if str(good.get("html_url") or "").startswith("https://") else None
        out["as_of"] = good.get("updated_at") if events.is_time(good.get("updated_at")) else None
        jobs = [j for j in (gh.get(f"actions/runs/{good['id']}/jobs?per_page=20") or {}).get("jobs") or [] if isinstance(j, dict) and type(j.get("id")) is int]
        for job in jobs:
            notes = gh.get(f"check-runs/{job['id']}/annotations?per_page=50")
            for note in notes if isinstance(notes, list) else []:
                if not isinstance(note, dict) or note.get("title") != NOTICE:
                    continue
                message = str(note.get("message") or "").strip()
                m = SAID.match(message)
                if m and events.is_time(m.group(2)):
                    out["failed"].append({"sink": m.group(1).replace("-", " ") if m.group(1).startswith("entry-") else m.group(1),
                                          "when": m.group(2), "why": m.group(3), "words": why_words(m.group(3))})
                lost = LOST.match(message)
                if lost:
                    out["memory"] = lost.group(1)
                quiet = NO_INTENT.match(message)
                if quiet:
                    out["no_intent"] = int(quiet.group(1))
                old = NO_STEP.match(message)
                if old:
                    out["no_step"] = int(old.group(1))
                floor = FLOOR.match(message)
                if floor and events.is_time(floor.group(1)):
                    out["text_floor"] = floor.group(1)
                left = LEFT.match(message)
                if left:
                    out["left"] = {"count": int(left.group(1)), "why": left.group(2)}
        return out
    except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, AttributeError, TypeError):
        return None


def server_of(environ) -> str:
    """GitHub's address for links in a sentence: GITHUB_SERVER_URL when it is a plain https host, else github.com."""
    given = str(environ.get("GITHUB_SERVER_URL") or "")
    return given if sentences.SERVER.fullmatch(given) else "https://github.com"


def last_good_run(gh, environ) -> str | None:
    """When the newest successful run of the sending workflow (not this one) ended: nothing it sent was dated later,
    whatever it waited for or held back. A text sink with no memory is sent nothing dated before then (what came
    between that run's last-minute hold-back and its end may be missed: missing one is better than saying it twice).
    None when that cannot be read."""
    try:
        listed = gh.get(f"actions/workflows/{WORKFLOW}/runs?status=success&per_page=5")
    except Exception:                                # noqa: BLE001 - then nothing dated before now is sent to a text sink
        return None
    mine = str(environ.get("GITHUB_RUN_ID") or "")
    for one in (listed.get("workflow_runs") if isinstance(listed, dict) else None) or []:
        if not isinstance(one, dict) or str(one.get("id")) == mine:
            continue
        ended = one.get("updated_at")
        if events.is_time(ended):
            return ended[:19] + "Z"
    return None


def secret_values(environ) -> dict:
    """The secrets a sink's entry may name: the environment's own variables, and each `NAME=value` line of the one
    secret FACTORY_EVENTS, which is how the starter workflows pass them all with one line. A line that is not
    `NAME=value` with a name a sink may use is passed over, and never repeated anywhere."""
    values = dict(environ)
    for line in str(environ.get(BUNDLE) or "").splitlines():
        name, equals, value = line.strip().partition("=")
        if equals and not secret_name_problem(name.strip()):
            values[name.strip()] = value.strip()
    return values


def run_link(gh, environ) -> str | None:
    """This job's run, as the gate names it on the statuses it sets (review_gate.report)."""
    ident = str(environ.get("GITHUB_RUN_ID") or "")
    return f"{environ.get('GITHUB_SERVER_URL') or 'https://github.com'}/{gh.repo}/actions/runs/{ident}" if re.fullmatch(r"[0-9]{1,20}", ident) else None


class Unkept:
    """Where a job's own send keeps its memory: nowhere. A job sends each of its own events once, by construction."""

    def load(self, name):
        return None

    def save(self, name, text):
        pass


def crowded(event: dict, found: list[dict], made: dict, mine: str) -> bool:
    """Was another run's status on the same commit, at the same station, set within SETTLE_SECONDS before this
    event? Then what this event says may depend on something GitHub's lists have not caught up with, and it is left
    to the sweep, which reads it once that has settled."""
    when = datetime.datetime.strptime(event["time"][:19], "%Y-%m-%dT%H:%M:%S")
    for other in found:
        if other["id"] == event["id"] or made.get(other["id"]) == mine or other.get("station") != event.get("station") \
                or (other.get("change") or {}).get("commit") != (event.get("change") or {}).get("commit"):
            continue
        then = datetime.datetime.strptime(other["time"][:19], "%Y-%m-%dT%H:%M:%S")
        if datetime.timedelta(0) <= when - then <= datetime.timedelta(seconds=events.SETTLE_SECONDS):
            return True
    return False


OWN_PAGES = 2                    # pages of 100 read of one commit's statuses, and of one pull request's comments
OWN_READ_TIMEOUT = 5             # seconds, for each wait on one request to GitHub from a job
IN_JOB_READING = 15              # seconds from the start of `send --own` by which every read of GitHub must have begun


class Once(review_gate.GitHub):
    """GitHub as a job's own send asks it: each request once, never again on a refusal or a failure (the gate's
    client asks again after pauses of 2 and 4 seconds, which a job's send cannot afford), and none begun after
    `deadline` (by `ticks`). A request not answered in full within OWN_READ_TIMEOUT (or what is left before the
    deadline) fails."""

    def __init__(self, repo: str, token: str, deadline: float, ticks=time.monotonic, opener=None):
        super().__init__(repo, token)
        self.deadline, self.ticks, self.opener, self.asked = deadline, ticks, opener or urllib.request.urlopen, 0

    def _request(self, method: str, path: str, body: dict | None = None, accept: str = "application/vnd.github+json") -> bytes:
        left = self.deadline - self.ticks()
        if left < 1:
            raise TimeoutError("out of time to read GitHub")
        req = urllib.request.Request(f"{review_gate.API}/repos/{self.repo}/{path}", method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {self.token}", "Accept": accept,
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "review-gate"})
        self.asked += 1
        bound = min(OWN_READ_TIMEOUT, left)
        done: dict = {}

        def go():
            try:
                with self.opener(req, timeout=bound) as resp:
                    done["body"] = resp.read(5_000_000)
            except BaseException as e:                  # noqa: BLE001 - handed back below
                done["error"] = e
        # The whole request, not each wait, is bounded: a server answering a byte at a time is given up on.
        worker = threading.Thread(target=go, daemon=True)
        worker.start()
        worker.join(bound)
        if worker.is_alive():
            raise TimeoutError("GitHub did not answer in time")
        if "error" in done:
            raise done["error"]
        return done["body"]


def read_own(gh, cfg: dict, number: int, now: datetime.datetime, made: dict) -> tuple[list[dict], bool]:
    """The review station's events on pull request `number`'s present head commit, from the few things they are
    made of: the pull request, its head commit's statuses and its comments (one request each, more only for a long
    one). No commit list and no checks are read. (events, whether every list was read whole): when a list goes past
    OWN_PAGES pages, nothing is given, and the sweep sends what this run made."""
    pr = gh.get(f"pulls/{number}")
    head = ((pr or {}).get("head") or {}).get("sha") if isinstance(pr, dict) else None
    if not head:
        return [], False

    def whole(path):
        got = []
        for page in range(1, OWN_PAGES + 1):
            batch = gh.get(f"{path}?per_page=100&page={page}")
            batch = batch if isinstance(batch, list) else []
            got += batch
            if len(batch) < 100:
                return got
        return None
    statuses = whole(f"commits/{head}/statuses")
    comments = whole(f"issues/{number}/comments") if statuses is not None else None
    if statuses is None or comments is None:
        return [], False
    found = events.head_review_events(gh, cfg, pr, statuses, comments, recorded=now.strftime("%Y-%m-%dT%H:%M:%SZ"), settle=1, made_by=made)
    # Two records with the same verdict on this commit: the newest may not be listed yet, and the event would name
    # the older one's author. Such a pass or send-back is left to the sweep, which reads it once the lists settle.
    verdicts = [review_gate.parse_marker(c.get("body")) for c in comments if isinstance(c, dict)]
    twice = {v for v in verdicts if v and v[0] == head.lower() and verdicts.count(v) > 1}
    if twice:
        found = [e for e in found if not (e.get("type") == "station.finished" and e.get("outcome") in ("pass", "sent_back"))]
    return found, True


def unproven(event: dict) -> bool:
    """A pass or a send-back that names the gate as who decided it: the gate set it because it read a review record,
    and none was found before the status's time. The comments read may not yet show that record (GitHub's lists can
    run a little behind), so the event could name the wrong reviewer: it is left to the sweep, which reads it when
    the lists have settled."""
    return event.get("type") == "station.finished" and event.get("outcome") in ("pass", "sent_back") \
        and event.get("actor") == {"kind": "system", "id": "review gate"}


def own(gh, cfg: dict, environ, set_file: str, now: datetime.datetime | None = None, post=None, sleep=None, ticks=None,
        wait=None, began: float | None = None, say=None) -> tuple[int, list[str]]:
    """`send --own`: at the end of a job that set the gate's status, send the events made from the statuses THIS run
    set (their page is this run's), and nothing else, to each sink, at once. Always exit code 0: nothing here may
    fail the job. Nothing is kept: the sweep learns what was sent from the notice this leaves on the job.

      - A re-run (GITHUB_RUN_ATTEMPT above 1) sends nothing itself: its statuses name the same run as the first
        attempt's, and what the first attempt sent cannot be told from here. The sweep sends what it made.
      - Each sink gets one try of at most 2 x TIMEOUT for an event, and no event is begun once IN_JOB_BUDGET
        seconds could be passed. What a sink does not take, the sweep sends later.
      - It reads only what those events are made of (`read_own`: the pull request, its head's statuses, its
        comments), through `Once` (each request once, none after IN_JOB_READING seconds).
      - Where the lists may not be complete, the event is left to the sweep: another run's status close before
        (`crowded`), a pass or send-back whose record is not yet listed (`unproven`), a list past OWN_PAGES pages."""
    values = secret_values(environ)
    if not named(cfg):
        return 0, []
    sinks = read_sinks(cfg, values)
    mine = run_link(gh, environ)
    in_actions = environ.get("GITHUB_ACTIONS") == "true"

    early: list[str] = []                           # the notice, when there is no `say` to print it at once

    def intend(ids_by_key: dict) -> None:
        """Before anything goes to a text sink, say (signed, at once) what this run is about to say to each: the
        sweep never says those again, and says nothing of this run's for a text sink unless this notice is read.
        Printed even when there is nothing to say, so that the sweep knows this run said nothing."""
        key = notice_key(environ)
        if not (in_actions and mine and key and any(s.text and not s.problem for s in sinks)):
            return
        said = f"run={mine.rsplit('/', 1)[1]}" + "".join(f" {k}={','.join(sorted(v))}" for k, v in sorted(ids_by_key.items()) if v)
        line = f"::notice title={SENDING_NOTICE}::{said} sig={notice_signature(kind_key(key, SENDING_NOTICE), said)}"
        if say:
            say(line)                                   # at once, before the first send (send_own prints and flushes)
        else:
            early.append(line)
    if str(environ.get("GITHUB_RUN_ATTEMPT") or "1") != "1":
        intend({})
        return 0, early + ["This is a run attempted again: it sends nothing itself, and the next sweep sends what it made."]
    try:
        with open(set_file, encoding="utf-8") as fh:
            lines = fh.read(100_000).splitlines()
    except OSError:
        lines = []
    prs = []
    for line in lines:
        try:
            said = json.loads(line)
        except ValueError:
            continue
        prs += [n for n in (said.get("prs") if isinstance(said, dict) else None) or [] if type(n) is int and n > 0]
    prs = list(dict.fromkeys(prs))[:IN_JOB_PRS]
    if not mine or not prs:
        intend({})
        return 0, early + ["This job set no status, so it made no event of its own to send."]
    began = (ticks or time.monotonic)() if began is None else began
    (wait or time.sleep)(IN_JOB_WAIT)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    made: dict = {}
    found = []
    for number in prs:
        try:
            got, _ = read_own(gh, cfg, number, now, made)
        except Exception:                            # noqa: BLE001 - nothing here may fail the job: a read is not tried again
            intend({})
            return 0, early + ["GitHub could not be read just now; the next sweep sends this job's events."]
        found += got
    ours = [e for e in found if made.get(e["id"]) == mine and not crowded(e, found, made, mine) and not unproven(e)]
    intended = {s.key: {e["id"] for e in ours if s.wants(e)} for s in sinks if s.text and not s.problem}
    intend(intended)
    memory = Memory(Unkept())
    memory.lost = None
    for s in sinks:
        memory.sink(s.key, "1970-01-01T00:00:00Z")     # a job sends only what it has just made: no sink's `since` holds it back
    report = send(ours, sinks, memory, now, post=post or https_post, sleep=sleep or time.sleep, environ=values,
                  ticks=ticks or time.monotonic, began=began, tries=IN_JOB_TRIES, worst=IN_JOB_WORST, budget=IN_JOB_BUDGET,
                  repo=gh.repo, server=server_of(environ))
    lines = [f"{label}: {count} of this job's event{'s' if count != 1 else ''} sent." for label, count in report["sent"].items()]
    lines += [f"{f['sink']}: not sent from here: {f['detail']}. The next sweep sends it." for f in report["failed"]]
    if in_actions:
        text_keys = {s.key for s in sinks if s.text}
        taken = [f"{key}={','.join(sorted(sink['ids']))}" for key, sink in sorted(memory.data["sinks"].items()) if sink["ids"] and key not in text_keys]
        key = notice_key(environ)
        if taken and key:
            said = f"run={mine.rsplit('/', 1)[1]} " + " ".join(taken)
            lines.append(f"::notice title={SENT_NOTICE}::{said} sig={notice_signature(key, said)}")
        # Of what this run said it was about to say to a text sink, what surely did not arrive: refused, answered with
        # an error, or never tried. The sweep may say exactly those. A send that may have arrived is not among them.
        unsent = {k: ids - set((memory.data["sinks"].get(k) or {}).get("ids") or {}) for k, ids in intended.items()}
        if key and any(unsent.values()):
            said = f"run={mine.rsplit('/', 1)[1]}" + "".join(f" {k}={','.join(sorted(v))}" for k, v in sorted(unsent.items()) if v)
            lines.append(f"::notice title={UNSENT_NOTICE}::{said} sig={notice_signature(kind_key(key, UNSENT_NOTICE), said)}")
    return 0, early + lines


def taken_in_jobs(gh, memory: Memory, found: list[dict], made: dict, sinks: list[Sink], stamp: str, key: bytes | None = None,
                  seen: dict | None = None) -> int:
    """For a sweep: write into the memory what the jobs sent themselves (`own`), from the notices each left. Only the
    runs that made an event some sink has not taken are read (each: its jobs, of every attempt, and their notices),
    the newest MAX_RUNS_READ of them, and a notice counts only for events made by the run it is on. Returns the
    runs read.

    A JSON sink: what a run's `factory-events-sent` notice says it took is taken. A run that cannot be read is
    passed over: its events are sent again, which a receiver keeps once.

    A text sink is told at most once, so the other way about: what a run's `factory-events-sending` notice says it
    was about to say is taken, whether or not it arrived; and when no such notice of the run could be read (the run
    was not read, could not be, or left none: its step may have been cut off after sending), every event that run
    made is taken for text sinks too, and so never said by the sweep. Missing one is better than saying it twice.
    What a run's `factory-events-unsent` notice says surely did not arrive (and its sending notice named) is not
    taken: the sweep says it. Without that notice, nothing is freed.

    `seen`, when given, is filled with how many runs were read, and how many of them left a sending notice: a
    project that names a text sink but does not give its gate and reviewer jobs the secret leaves none.

    A notice counts only when it is signed with `key` (notice_key): an unsigned or wrongly signed one, which
    anything able to write an annotation could make, never stops a send to a JSON sink. Without the key, nothing is
    read, and no run-made event goes to a text sink."""
    runs = re.compile(rf"https://[^/\s]+/{re.escape(gh.repo)}/actions/runs/([0-9]{{1,20}})\Z")
    keys = [s.key for s in sinks if not s.problem]
    text_keys = [s.key for s in sinks if s.text and not s.problem]
    by_id = {e["id"]: e for e in found}
    wanted: dict = {}
    for e in found:
        m = runs.match(made.get(e["id"]) or "")
        if m and any(not memory.taken(k, e["id"]) for k in keys):
            wanted.setdefault(int(m.group(1)), set()).add(e["id"])
    read, intended, unsent = 0, {}, {}               # intended: {run: {text sink key: ids}} for the runs whose notice was read
    expected = set()                                 # runs whose send step ran, with events made after a text sink was named
    stepless = set()                                 # runs with events made after a text sink was named, and no send step at all
    since = min((((memory.data.get("sinks") or {}).get(k) or {}).get("since") or "9999") for k in text_keys) if text_keys else "9999"
    for ident in sorted(wanted, reverse=True)[:MAX_RUNS_READ] if key else []:
        try:
            jobs = [j for j in (gh.get(f"actions/runs/{ident}/jobs?filter=all&per_page=50") or {}).get("jobs") or []
                    if isinstance(j, dict) and type(j.get("id")) is int]
            notes = []
            for job in jobs:
                found_notes = gh.get(f"check-runs/{job['id']}/annotations?per_page=50")
                notes += [n for n in found_notes if isinstance(n, dict)] if isinstance(found_notes, list) else []
        except (urllib.error.HTTPError, urllib.error.URLError, OSError, ValueError, AttributeError, TypeError):
            continue
        read += 1
        stepped = any(isinstance(step, dict) and step.get("name") == SEND_STEP and step.get("conclusion") not in (None, "skipped")
                      for job in jobs for step in job.get("steps") or [])
        recent = any(by_id[i]["time"][:19] + "Z" >= since for i in wanted[ident])
        if stepped and recent:
            expected.add(ident)
        if recent and not any(isinstance(step, dict) and step.get("name") == SEND_STEP for job in jobs for step in job.get("steps") or []):
            stepless.add(ident)
        for note in notes:
            message = str(note.get("message") or "").strip()
            title = note.get("title")
            m = (SENT_SAID if title == SENT_NOTICE else INTENT_SAID if title in (SENDING_NOTICE, UNSENT_NOTICE) else None)
            m = m.match(message) if m else None
            if not m or int(m.group(2)) != ident or not hmac.compare_digest(m.group(4), notice_signature(kind_key(key, title), m.group(1))):
                continue
            if title == SENDING_NOTICE:
                intended.setdefault(ident, {})
            for part in m.group(3).split():
                sink_key, _, ids = part.rpartition("=")
                if title == SENT_NOTICE and sink_key in keys and sink_key not in text_keys:
                    for i in ids.split(","):
                        if i in wanted[ident]:
                            memory.note(sink_key, by_id[i], stamp)
                if title == SENDING_NOTICE and sink_key in text_keys:
                    intended[ident].setdefault(sink_key, set()).update(ids.split(","))
                if title == UNSENT_NOTICE and sink_key in text_keys:
                    unsent.setdefault(ident, {}).setdefault(sink_key, set()).update(ids.split(","))
    for ident, ids in wanted.items():
        for i in ids:
            for k in text_keys:
                freed = i in unsent.get(ident, {}).get(k, ())         # counts only beside the sending notice that named it
                if ident not in intended or (i in intended[ident].get(k, ()) and not freed):
                    memory.note(k, by_id[i], stamp)
    if seen is not None:
        seen.update({"runs": read, "expected": len(expected), "said": len(expected & set(intended)), "stepless": len(stepless)})
    return read


RELEASE_WAIT_MOST = 90           # seconds `send --releases` may wait for a release's newest event to settle
AFTER_RUN_MOST = 600             # seconds `send --after-run` waits for the run that started it to finish
AFTER_RUN_EVERY = 10             # seconds between asks of whether it has
SWEEP_WORKFLOW = "factory-events.yml"


def start_sweep(gh, environ) -> str:
    """From a release or watch job started by a workflow's own token (the batching timer's release, the watch the
    release starts): GitHub starts no `workflow_run` for such a run, so the events workflow is started here, by
    `workflow_dispatch`, handed this run's id to wait for. Only when the factory file names a sink, only the
    project's own events workflow (SWEEP_WORKFLOW), on the default branch, with nothing taken from a pull request or
    an issue. Whatever goes wrong is said, never raised: the six-hourly sweep is the net. Returns what to print."""
    run = str(environ.get("GITHUB_RUN_ID") or "")
    if not re.fullmatch(r"[0-9]{1,20}", run):
        return "Not in a GitHub Actions run: nothing to start."
    try:
        cfg = config.parse(gh._request("GET", f"contents/{config.FILE}", accept="application/vnd.github.raw+json").decode("utf-8", "replace"))
    except Exception:                                    # noqa: BLE001
        return f"{config.FILE} could not be read on the default branch: the events workflow was not started."
    if not named(cfg):
        return "The factory file names no sink under `events:`: nothing to tell, and nothing was started."
    try:
        branch = str((gh.get("") or {}).get("default_branch") or "")
    except Exception:                                    # noqa: BLE001
        branch = ""
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
        return "The repository's default branch could not be read: the events workflow was not started."
    try:
        gh._request("POST", f"actions/workflows/{SWEEP_WORKFLOW}/dispatches", {"ref": branch, "inputs": {"after_run": run}})
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return f"There is no {SWEEP_WORKFLOW} on the default branch: nothing was started (docs/EVENTS.md, sending events out)."
        if e.code == 422:
            return (f"{SWEEP_WORKFLOW} does not take `after_run`: copy the newer starter/factory-events.yml to have this run's events told now. "
                    "The six-hourly sweep tells them meanwhile.")
        return f"GitHub refused to start {SWEEP_WORKFLOW} (HTTP {e.code}); the six-hourly sweep tells what this run did."
    except Exception:                                    # noqa: BLE001
        return f"{SWEEP_WORKFLOW} could not be started just now; the six-hourly sweep tells what this run did."
    return f"Started {SWEEP_WORKFLOW} on {branch}, to tell what run {run} did once it has finished."


def finished(gh, run: str, wait, clock=time.monotonic) -> bool:
    """Wait (AFTER_RUN_MOST seconds at most) until run `run` of this repository has finished. True when it has."""
    if not re.fullmatch(r"[0-9]{1,20}", str(run or "")):
        return False
    began = clock()
    while True:
        try:
            if (gh.get(f"actions/runs/{run}") or {}).get("status") == "completed":
                return True
        except Exception:                                # noqa: BLE001 - not known: wait on, within the bound
            pass
        if clock() - began + AFTER_RUN_EVERY > AFTER_RUN_MOST:
            return False
        wait(AFTER_RUN_EVERY)


def releases_waiting(gh, cfg: dict, place, values, now: datetime.datetime, limit: int) -> list[dict]:
    """The release events, as GitHub has them this moment (nothing held back but the second still going on), that
    some sink has not yet taken. Only to decide whether there is anything to wait for: what is sent is read again
    afterwards, held back by the usual minute."""
    found = events.export_releases(gh, cfg, max(1, limit), recorded=now.strftime("%Y-%m-%dT%H:%M:%SZ"), settle=1)
    memory = Memory(place)
    keys = [s.key for s in read_sinks(cfg, values) if not s.problem]
    oldest = (now - datetime.timedelta(days=OLDEST_DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [e for e in found if e["time"][:19] + "Z" >= oldest and any(not memory.taken(k, e["id"]) for k in keys)]


def run(gh, cfg: dict, place, environ, numbers: list[int] | None = None, limit: int = 30, since: str | None = None,
        context: str | None = None, now: datetime.datetime | None = None, post=None, sleep=None, ticks=None,
        releases_only: bool = False, wait=None, after_run: str | None = None, clock=None) -> tuple[int, list[str]]:
    """`send`, the sweep, from the factory file to the lines it prints: (exit code, lines). With no sink named,
    GitHub is not read and nothing is kept. A sink's failure is not a failure of the command; GitHub's is (code 2),
    and then nothing is sent. What the jobs sent themselves is learnt first (`taken_in_jobs`), and not sent again."""
    values = secret_values(environ)
    if not named(cfg):
        return 0, ["The factory file names no sink under `events:`, so nothing was sent."]
    if releases_only and wait is not None and after_run:
        # Started by a release or watch run that was itself started by a workflow's own token: its events are
        # written from the run once it has finished, so that is waited for first (and the time budget and the
        # clock start after it).
        if not finished(gh, after_run, wait, clock or time.monotonic):
            return 0, [f"Run {str(after_run)[:20]} did not finish within {AFTER_RUN_MOST // 60} minutes; the six-hourly sweep tells what it did."]
    began = (ticks or time.monotonic)()             # the time budget counts reading GitHub too
    now = now or datetime.datetime.now(datetime.timezone.utc)
    made: dict = {}
    try:
        if releases_only and wait is not None:
            # Started because a release run finished: its events are written from the finished run, and are held
            # back for a minute like every event (GitHub's lists can run a little behind). So: is there a release
            # event no sink has taken? None: end now. Otherwise wait until the newest is a minute old, then read
            # again, held back as always, so that what is sent is exactly what the record says.
            waiting = releases_waiting(gh, cfg, place, values, now, limit)
            if not waiting:
                return 0, ["No release event waits to be sent."]
            newest = max(datetime.datetime.strptime(e["time"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=datetime.timezone.utc) for e in waiting)
            seconds = min(RELEASE_WAIT_MOST, max(0.0, (newest - now).total_seconds() + events.SETTLE_SECONDS + 2))
            if seconds:
                wait(seconds)
                now = now + datetime.timedelta(seconds=seconds)
        recorded = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        found = [] if releases_only else events.export(gh, cfg, numbers, max(1, limit), since, **({"context": context} if context else {}),
                                                       recorded=recorded, made_by=made, requests=True)
        if not numbers:
            found += events.export_releases(gh, cfg, max(1, limit), recorded=recorded, requests=True)
    except (Stopped, KeyboardInterrupt):
        return 1, ["Stopped while reading GitHub; nothing was sent."]
    except urllib.error.HTTPError as e:
        return 2, [f"GitHub refused a request (HTTP {e.code}); nothing was sent."]
    except (urllib.error.URLError, OSError, ValueError):
        return 2, ["GitHub could not be reached, or its answer could not be read; nothing was sent."]
    unique: dict = {}
    for e in sorted(found, key=lambda e: e.get("time") or ""):
        unique.setdefault(e.get("id"), e)
    sinks = read_sinks(cfg, values)
    memory = Memory(place)
    floor = None
    if memory.lost and any(s.text and not s.problem for s in sinks):
        # No memory: a text sink is sent nothing dated before the last run that kept one (less the minute that run
        # held back), or, when that cannot be read, nothing dated before now. Missing one is better than saying it twice.
        floor = last_good_run(gh, environ) or recorded
    try:
        for sink in sinks:
            if not sink.problem:
                memory.sink(sink.key, floor if sink.text and floor else recorded)
        seen: dict = {}
        taken_in_jobs(gh, memory, list(unique.values()), made, sinks, recorded, notice_key(environ), seen)
        report = send(list(unique.values()), sinks, memory, now, post=post or https_post, sleep=sleep or time.sleep,
                      environ=values, ticks=ticks or time.monotonic, began=began, repo=gh.repo, server=server_of(environ))
        report["text_floor"] = floor
        # A text sink, runs of the gate or the reviewer read, and not one of them said what it would tell a channel:
        # those jobs are not given FACTORY_EVENTS, and a channel is never told a review it needs.
        # Only runs whose send step ran (not the gate's timed runs, whose step is skipped), with events made after a
        # text sink was named (not the first sweep after one is added), count; it may still be a false alarm.
        texting = any(s.text and not s.problem for s in sinks)
        report["no_intent"] = seen.get("expected", 0) if texting and seen.get("expected") and not seen.get("said") else 0
        # Runs with no send step at all: a gate or reviewer pinned to a version from before the step existed.
        report["no_step"] = seen.get("stepless", 0) if texting and seen.get("stepless") and not seen.get("said") else 0
    except (Stopped, KeyboardInterrupt):
        memory.save()
        return 1, ["Stopped part-way. What each sink took before then is remembered, and the next run sends the rest."]
    return 0, told(report, environ.get("GITHUB_ACTIONS") == "true")
