"""Somewhere for a hosted app to keep what it has read, so that a restart does not begin from nothing.

On your own machine the app keeps its history in a file in your cache directory (history.py). A hosted copy runs
in a container whose disk goes when it is replaced, so it starts every time knowing nothing, and the first person
in pays for a full reading of GitHub. `--keep` names somewhere that outlives the container:

    --keep /some/directory           a directory on a disk that stays (a mounted volume)
    --keep s3://BUCKET/PREFIX        an S3 bucket, written with the access the container itself was given

WHAT IS KEPT is one project's history: what GitHub said about it (titles and review notes are other people's
words), the notes of what people decided from the app, with their GitHub names, and a small dated summary of each
cost report the app made (numbers only). For a private project that is
private text: keep it somewhere only the app can read. No token is kept in it, and none is needed to read it back.
It is a cache: deleting it loses the steps older than a week and nothing more.

ONE THING MORE, only on a server told to keep people signed in (`--keep-sign-ins`, stay.py): an object of its own
beside the history, holding for each signed-in person a refresh token that AWS KMS has locked (kms.py), and never
an access token. Without that setting nothing about a sign-in is kept here at all.

S3 is spoken to directly, signed as AWS asks (Signature Version 4), with nothing but the standard library. The
access comes from where a container is given it: the environment, or the address AWS hands a running container.
It is held in memory and never printed.
"""
from __future__ import annotations

import datetime
import hashlib
import hmac
import json
import os
import pathlib
import re
import threading
import urllib.error
import urllib.request

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")                    # one part of a kept thing's name: nothing that needs escaping
S3 = re.compile(r"s3://([a-z0-9][a-z0-9-]{1,61}[a-z0-9])((?:/[A-Za-z0-9][A-Za-z0-9._-]*)*)/?")
REGION = re.compile(r"[a-z]{2}(?:-[a-z]+)+-\d")
LARGEST = 64 * 1024 * 1024                               # more than this is not something this app kept


class KeepError(Exception):
    """It could not be kept, or read back. The message is safe to show: it never holds access or content."""


class Clash(KeepError):
    """Somebody else wrote it first: what is there is not what this writer read (`Bucket.store`)."""


class Unseen(KeepError):
    """S3 refused a read (403). To a role that may read and write objects and may not list the bucket, which is
    what the hosting tools give a floor, that is also S3's answer for an object that is not there: so it says
    "refused, or not there", and only a write on the condition that nothing is there can tell which."""


SAME = object()                                          # `Bucket.fetch`: what is there is what the asker already has


class Files:
    """Kept as files in one directory, each readable only by whoever runs the app."""

    def __init__(self, directory: pathlib.Path, below: tuple = ()):
        # `below`: folders under the directory, for one project among several (`under`). Each is made for the
        # app's own eyes only, like the files.
        self.top, self.below, self.directory = directory, tuple(below), directory.joinpath(*below)

    def under(self, parts: tuple):
        return Files(self.top, self.below + tuple(parts))

    def __str__(self):
        return f"the directory {self.directory}"

    def load(self, name: str) -> str | None:
        try:
            return (self.directory / name).read_text(encoding="utf-8")
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            raise KeepError(f"{name} could not be read back ({type(e).__name__}).") from None

    def save(self, name: str, text: str) -> None:
        try:
            self.top.mkdir(parents=True, exist_ok=True, mode=0o700)
            folder = self.top
            for part in self.below:
                folder = folder / part
                folder.mkdir(exist_ok=True, mode=0o700)
            tmp = self.directory / f"{name}.{os.getpid()}.tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
            os.replace(tmp, self.directory / name)
        except OSError as e:
            raise KeepError(f"{name} could not be kept ({type(e).__name__}).") from None

    def remove(self, name: str) -> None:
        """Delete it. Nothing there is no failure."""
        try:
            (self.directory / name).unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            raise KeepError(f"{name} could not be removed ({type(e).__name__}).") from None


def sign(method: str, host: str, path: str, headers: dict, payload_hash: str, region: str, access: dict, now: datetime.datetime, service: str = "s3") -> dict:
    """The headers to send, with AWS's signature among them (Signature Version 4, no query string). The one signer
    for everything this app asks of AWS: S3 for what is kept, and KMS (`service="kms"`, kms.py) to lock a kept
    sign-in. `path` is already made only of characters that need no escaping."""
    stamp = now.strftime("%Y%m%dT%H%M%SZ")
    sending = {**{k.lower(): " ".join(str(v).split()) for k, v in headers.items()}, "host": host, "x-amz-content-sha256": payload_hash, "x-amz-date": stamp}
    if access.get("token"):
        sending["x-amz-security-token"] = access["token"]
    names = sorted(sending)
    request = "\n".join([method, path, "", *(f"{n}:{sending[n]}" for n in names), "", ";".join(names), payload_hash])
    scope = f"{stamp[:8]}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(request.encode()).hexdigest()])
    key = ("AWS4" + access["secret"]).encode()
    for part in (stamp[:8], region, service, "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()
    return {**sending, "Authorization": f"AWS4-HMAC-SHA256 Credential={access['id']}/{scope}, SignedHeaders={';'.join(names)}, Signature={signature}"}


def container_access(environ=os.environ, opener=urllib.request.urlopen) -> dict:
    """The access this container was given: {"id", "secret", "token", "until"}. From the environment, or from the
    address AWS hands a running container. Never printed, never kept on disk."""
    if environ.get("AWS_ACCESS_KEY_ID") and environ.get("AWS_SECRET_ACCESS_KEY"):
        return {"id": environ["AWS_ACCESS_KEY_ID"], "secret": environ["AWS_SECRET_ACCESS_KEY"], "token": environ.get("AWS_SESSION_TOKEN") or "", "until": None}
    where = environ.get("AWS_CONTAINER_CREDENTIALS_FULL_URI") or ""
    if not where and environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"):
        where = "http://169.254.170.2" + environ["AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"]
    # Only the addresses AWS gives a container for this: its own link-local ones, or this machine. Nowhere else is
    # ever sent the container's authorisation, whatever the environment says.
    if not re.fullmatch(r"http://(169\.254\.170\.2|169\.254\.170\.23|127\.0\.0\.1|localhost)(:\d{1,5})?/[!-~]*", where):
        raise KeepError("This container was given no AWS access to keep things with.")
    asking = urllib.request.Request(where, headers={"Authorization": environ["AWS_CONTAINER_AUTHORIZATION_TOKEN"]} if environ.get("AWS_CONTAINER_AUTHORIZATION_TOKEN") else {})
    try:
        with opener(asking, timeout=10) as resp:
            found = json.loads(resp.read(65536))
        until = datetime.datetime.strptime(found["Expiration"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc) if found.get("Expiration") else None
        return {"id": str(found["AccessKeyId"]), "secret": str(found["SecretAccessKey"]), "token": str(found.get("Token") or ""), "until": until}
    except Exception as e:  # noqa: BLE001  whatever went wrong, nothing of the answer is repeated
        raise KeepError(f"The container's AWS access could not be read ({type(e).__name__}).") from None


def given_access(environ=os.environ) -> bool:
    """Was this container given any AWS access at all? Looked for where `container_access` reads it, and nothing
    is asked of anybody: it can be said at the start, before anything is listened on."""
    return bool((environ.get("AWS_ACCESS_KEY_ID") and environ.get("AWS_SECRET_ACCESS_KEY"))
                or environ.get("AWS_CONTAINER_CREDENTIALS_FULL_URI") or environ.get("AWS_CONTAINER_CREDENTIALS_RELATIVE_URI"))


class Access:
    """The container's AWS access, held in memory and asked for again shortly before it lapses. One of these for
    each thing that signs requests with it (a bucket, a KMS key)."""

    def __init__(self, ask=container_access, clock=None):
        self.ask, self.clock = ask, clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self.held, self.lock = None, threading.Lock()

    def __call__(self) -> dict:
        with self.lock:
            held = self.held
            if held is None or (held["until"] is not None and held["until"] - self.clock() < datetime.timedelta(minutes=5)):
                held = self.held = self.ask()
            return held


class Bucket:
    """Kept as objects in one S3 bucket, under one prefix."""

    def __init__(self, bucket: str, prefix: str, region: str, access=container_access, opener=urllib.request.urlopen, clock=None):
        self.bucket, self.prefix, self.region, self.access, self.opener = bucket, prefix.strip("/"), region, access, opener
        self.clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self._access = Access(access, self.clock)

    def __str__(self):
        return f"the S3 bucket {self.bucket}" + (f" under {self.prefix}/" if self.prefix else "")

    def under(self, parts: tuple):
        return Bucket(self.bucket, "/".join([*([self.prefix] if self.prefix else []), *parts]), self.region, self.access, self.opener, self.clock)

    def _send(self, method: str, name: str, body: bytes | None = None) -> bytes | None:
        if not NAME.fullmatch(name):
            raise KeepError("That is not a name this app keeps things under.")
        host, path = f"{self.bucket}.s3.{self.region}.amazonaws.com", "/" + (self.prefix + "/" if self.prefix else "") + name
        headers = {"content-type": "application/json"} if body is not None else {}
        signed = sign(method, host, path, headers, hashlib.sha256(body or b"").hexdigest(), self.region, self._access(), self.clock())
        try:
            with self.opener(urllib.request.Request(f"https://{host}{path}", data=body, method=method, headers=signed), timeout=30) as resp:
                found = resp.read(LARGEST + 1)
        except urllib.error.HTTPError as e:
            e.close()                                    # its code is all that is read: nothing is left open
            if method == "GET" and e.code == 404:
                return None
            raise KeepError(f"S3 refused to {'keep' if body is not None else 'give back'} {name} (HTTP {e.code}).") from None
        except Exception as e:  # noqa: BLE001
            raise KeepError(f"S3 could not be reached for {name} ({type(e).__name__}).") from None
        if len(found) > LARGEST:
            raise KeepError(f"What S3 holds as {name} is too large to be this app's.")
        return found

    def load(self, name: str) -> str | None:
        found = self._send("GET", name)
        try:
            return None if found is None else found.decode("utf-8")
        except ValueError:
            raise KeepError(f"What S3 holds as {name} cannot be read.") from None

    def save(self, name: str, text: str) -> None:
        self._send("PUT", name, text.encode("utf-8"))

    # Reading and writing ON A CONDITION, for a thing several copies of the server may write (a shared store:
    # store.py, shared.py). S3 gives every object a tag (`ETag`) that changes when the object does. Three of S3's
    # own conditions are used, and nothing else:
    #
    #     GET  If-None-Match: TAG    "only if it is no longer this": 304 when it still is
    #     PUT  If-None-Match: *      "only if nothing is there":     412 when something is
    #     PUT  If-Match: TAG         "only if it is still this":     412 when it is not (409 when another write of
    #                                                                the same object is under way: the same to us)
    #
    # A writer reads, changes what it read, and writes on the condition that nobody wrote meanwhile. The one who
    # loses (`Clash`) reads again and tries again: no writer can undo another's work without knowing.

    def _ask(self, method: str, name: str, body: bytes | None, more: dict, timeout: float = 8):      # a copy's other people may be waiting behind this one
        """(status, body, tag). One request; 304 and 404 are answers here, not failures."""
        if not NAME.fullmatch(name):
            raise KeepError("That is not a name this app keeps things under.")
        host, path = f"{self.bucket}.s3.{self.region}.amazonaws.com", "/" + (self.prefix + "/" if self.prefix else "") + name
        headers = {**({"content-type": "application/json"} if body is not None else {}), **more}
        signed = sign(method, host, path, headers, hashlib.sha256(body or b"").hexdigest(), self.region, self._access(), self.clock())
        try:
            with self.opener(urllib.request.Request(f"https://{host}{path}", data=body, method=method, headers=signed), timeout=timeout) as resp:
                found, tag = resp.read(LARGEST + 1), resp.headers.get("ETag") if getattr(resp, "headers", None) is not None else None
        except urllib.error.HTTPError as e:
            e.close()                                    # its code is all that is read: nothing is left open
            if e.code in (304, 404, 409, 412) or (e.code == 403 and method == "GET"):
                return e.code, b"", None
            raise KeepError(f"S3 refused to {'keep' if body is not None else 'give back'} {name} (HTTP {e.code}).") from None
        except Exception as e:  # noqa: BLE001
            raise KeepError(f"S3 could not be reached for {name} ({type(e).__name__}).") from None
        if len(found) > LARGEST:
            raise KeepError(f"What S3 holds as {name} is too large to be this app's.")
        return 200, found, tag if isinstance(tag, str) and re.fullmatch(r'[!-~]{1,200}', tag) else None

    def fetch(self, name: str, tag: str | None = None):
        """(the text, its tag). (SAME, tag) when what is there still carries `tag`; (None, None) when nothing is there."""
        status, found, new = self._ask("GET", name, None, {"if-none-match": tag} if tag else {})
        if status == 304:
            return SAME, tag
        if status == 404:
            return None, None
        if status == 403:
            raise Unseen(f"S3 refused to give back {name} (HTTP 403).")
        if status != 200 or new is None:
            raise KeepError(f"S3 gave back {name} without saying which version it is.")
        try:
            return found.decode("utf-8"), new
        except ValueError:
            raise KeepError(f"What S3 holds as {name} cannot be read.") from None

    def store(self, name: str, text: str, tag: str | None = None) -> str:
        """Write it only if what is there still carries `tag` (None: only if nothing is there). The new tag.
        Clash when somebody else wrote first."""
        status, _, new = self._ask("PUT", name, text.encode("utf-8"), {"if-match": tag} if tag else {"if-none-match": "*"})
        if status in (409, 412) or (status == 404 and tag):      # (404 on `If-Match`: what this writer read is no longer there at all)
            raise Clash(f"{name} was written by another copy first.")
        if status != 200:
            raise KeepError(f"S3 refused to keep {name} (HTTP {status}).")
        if new is None:
            raise KeepError(f"S3 kept {name} without saying which version it is.")
        return new


def keeper(where: str, environ=os.environ):
    """`--keep`: a directory, or s3://BUCKET/PREFIX (the region is AWS_REGION's, the container's own)."""
    if where.startswith("s3:"):
        found = S3.fullmatch(where)
        region = environ.get("AWS_REGION") or environ.get("AWS_DEFAULT_REGION") or ""
        if not found:
            raise KeepError("--keep takes s3://BUCKET or s3://BUCKET/PREFIX: a bucket name without dots, and plain letters, digits, dots and dashes in the prefix.")
        if not REGION.fullmatch(region):
            raise KeepError("--keep s3://… needs AWS_REGION to say which region the bucket is in.")
        return Bucket(found.group(1), found.group(2), region)
    path = pathlib.Path(where)
    if not path.is_absolute():
        raise KeepError("--keep takes a whole path to a directory (starting with /), or s3://BUCKET/PREFIX.")
    return Files(path)


def name_for(project: str) -> str:
    return project.replace("/", "__") + ".history.json"


# One server, several projects: each project's history is kept in a folder of its own under the place `--keep`
# names, PLACE/owner/repo/history.json. The owner and the repository are two folders, one inside the other, so no
# two projects can come to the same folder whatever their names hold (the one thing a GitHub name cannot hold is
# the "/" between them). They are written in small letters, as GitHub takes capitals and small letters for the
# same name. A part is a GitHub name and nothing else: it cannot begin with a dot, so it is never "." or "..",
# and holds nothing that needs escaping, on a disk or in S3.
PART = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,99}")
SHARED_NAME = "history.json"


def under(keeper, project: str):
    """The same place, one project's own folder of it."""
    parts = project.split("/")
    if len(parts) != 2 or not all(PART.fullmatch(part) for part in parts):
        raise KeepError("That is not a project's name, so nothing can be kept for it.")
    return keeper.under(tuple(part.lower() for part in parts))
