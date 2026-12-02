"""Locking and unlocking a few bytes with a key that AWS KMS holds, for the one thing this app keeps that could
become access: a signed-in person's refresh token (stay.py).

Python's standard library has no cipher, and this app takes no dependency and makes no cipher of its own. So the
locking is done by AWS: the app sends the bytes to KMS, which locks them with a key that never leaves it, and
sends them back to be unlocked. Whoever holds only what was kept holds nothing they can open.

KMS is spoken to directly, as S3 is (keep.py): one https request, signed with the same signer (Signature Version
4) and the access the container itself was given. THE REQUEST is made in one place, `Key._ask`, so that it can be
compared with AWS's own description of it (the KMS API Reference: Encrypt, Decrypt):

    POST https://kms.REGION.amazonaws.com/
    Content-Type: application/x-amz-json-1.1
    X-Amz-Target: TrentService.Encrypt            (or TrentService.Decrypt)

    Encrypt   {"KeyId": KEY, "Plaintext": base64, "EncryptionContext": {...}}        answers {"CiphertextBlob": base64, ...}
    Decrypt   {"KeyId": KEY, "CiphertextBlob": base64, "EncryptionContext": {...}}   answers {"Plaintext": base64, ...}

THE ENCRYPTION CONTEXT is a handful of plain words sent with both requests. KMS unlocks only when the words are
the very ones the bytes were locked with, so bytes locked for one sign-in on one server cannot be opened as
another's, or on another server. The words are not secret (AWS writes them in its own record of each request), and
nothing secret is ever put in them.

THE KEY IS NAMED ON BOTH. KMS could find the key from the locked bytes alone; naming it means bytes locked with
any other key are refused, whatever else the container's access could open.

WHAT GOES WRONG is one of two things, and the difference matters to what is kept:

    Refused       KMS answered that the locked bytes themselves will not do: they are not what this key locked, or
                  the words differ. Asking again will not help, and the bytes may be somebody's forgery.
    Unreachable   Everything else, which says nothing about the bytes and may mend itself: KMS could not be asked,
                  did not answer in time, said to ask again later, said the key is switched off or may not be used
                  by this container (`about_the_key`: then it is so for everything the key locked), or said
                  something this code does not know.

Neither ever carries what was sent, what came back, or the container's access in its words.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import urllib.error
import urllib.request

from . import keep, signin

# How a key may be named: its id, an alias, or the whole name (ARN) of either. Nothing that needs escaping.
KEY = re.compile(r"(?:arn:aws[a-z-]*:kms:(?P<region>[a-z]{2}(?:-[a-z]+)+-\d):\d{12}:)?(?:key/[A-Za-z0-9-]{1,128}|alias/[A-Za-z0-9/_-]{1,250}|[A-Za-z0-9-]{1,128})")
LARGEST = 4096                   # the most KMS locks in one request, in bytes
TIMEOUT = 5                      # seconds: KMS answers in a few hundredths of one. Nobody waits long on it
# The refusals that are about the locked bytes themselves, in AWS's words: they are not what this key locked, or not
# for these words. Asking again cannot help, and such bytes may have been put there by somebody else.
SPOILED = ("InvalidCiphertextException", "IncorrectKeyException")
# The refusals that are about the key, or this container's leave to use it. They can mend themselves (a key switched
# off for a while, a policy changed part-way through a rollout), and they are the same for everything the key locked.
THE_KEY = ("AccessDeniedException", "DisabledException", "KMSInvalidStateException", "NotFoundException", "KeyUnavailableException", "InvalidKeyUsageException")
KNOWN = (*SPOILED, *THE_KEY, "ThrottlingException", "LimitExceededException", "KMSInternalException", "DependencyTimeoutException", "ValidationException",
         "UnrecognizedClientException", "InvalidSignatureException", "ExpiredTokenException")      # the names that are said: each is AWS's own word, and none holds anything of the request


class Refused(Exception):
    """KMS said no. The message is safe to show: it never holds what was sent or what came back."""


class Unreachable(Exception):
    """KMS could not be asked, or its no may mend itself: ask again later. The message is safe to show.
    `about_the_key`: KMS said the key itself cannot be used just now, which is so whatever was to be unlocked."""
    about_the_key = False


class Key:
    """One KMS key, used to lock and unlock small things."""

    def __init__(self, key: str, region: str, access=keep.container_access, opener=signin.straight, clock=None, timeout: float = TIMEOUT):
        # The opener follows no redirect (signin.straight): KMS answers for itself or not at all.
        self.key, self.region, self.opener, self.timeout = key, region, opener, timeout
        self.access = keep.Access(access, clock)
        self.clock = self.access.clock

    def __str__(self):
        return "the AWS KMS key this server was given"

    def _ask(self, target: str, body: dict) -> dict:
        """THE REQUEST, whole: one signed POST to KMS in this key's region. `target` is Encrypt or Decrypt."""
        host, sent = f"kms.{self.region}.amazonaws.com", json.dumps(body).encode("utf-8")
        try:
            headers = keep.sign("POST", host, "/", {"content-type": "application/x-amz-json-1.1", "x-amz-target": "TrentService." + target},
                                hashlib.sha256(sent).hexdigest(), self.region, self.access(), self.clock(), service="kms")
        except Exception as e:  # noqa: BLE001  the container's access could not be had: nothing of it is repeated
            raise Unreachable(f"The container's AWS access could not be read ({type(e).__name__}).") from None
        try:
            with self.opener(urllib.request.Request(f"https://{host}/", data=sent, method="POST", headers=headers), timeout=self.timeout) as resp:
                if not 200 <= (getattr(resp, "status", None) or 200) < 300:
                    raise Unreachable("KMS did not answer for itself.")
                found = json.loads(resp.read(65536))
        except urllib.error.HTTPError as e:
            # KMS says which refusal it is in `__type`. That one word is read, checked against the words AWS is
            # known to use, and nothing else of the answer is looked at or repeated.
            kind = ""
            try:
                said = json.loads(e.read(4096))
                kind = str(said.get("__type") or "").rsplit("#", 1)[-1] if isinstance(said, dict) else ""
            except Exception:  # noqa: BLE001
                kind = ""
            finally:
                try:
                    e.close()
                except Exception:  # noqa: BLE001
                    pass
            if kind in SPOILED and 400 <= e.code < 500:
                raise Refused(f"KMS refused ({kind}).") from None
            no = Unreachable(f"KMS will not just now ({kind if kind in KNOWN else 'HTTP ' + str(e.code)}).")
            no.about_the_key = kind in THE_KEY
            raise no from None
        except (Refused, Unreachable):
            raise
        except Exception as e:  # noqa: BLE001  out of reach, too slow, or an answer that is not KMS's
            raise Unreachable(f"KMS could not be reached ({type(e).__name__}).") from None
        if not isinstance(found, dict):
            raise Unreachable("KMS's answer could not be read.")
        return found

    @staticmethod
    def _words(context: dict) -> dict:
        if not context or not all(isinstance(k, str) and isinstance(v, str) and k and v for k, v in context.items()):
            raise Refused("Nothing is locked without the words that say whose it is.")
        return dict(context)

    def lock(self, plain: bytes, context: dict) -> str:
        """`plain`, locked by KMS for exactly these words: text that is safe to keep (base64)."""
        if not isinstance(plain, bytes) or not 0 < len(plain) <= LARGEST:
            raise Refused("That is not something this app locks.")
        found = self._ask("Encrypt", {"KeyId": self.key, "Plaintext": base64.b64encode(plain).decode("ascii"), "EncryptionContext": self._words(context)})
        locked = found.get("CiphertextBlob")
        if not (isinstance(locked, str) and LOCKED.fullmatch(locked)):
            raise Unreachable("KMS's answer could not be read.")
        return locked

    def unlock(self, locked: str, context: dict) -> bytes:
        """What was locked, when KMS says these are the words it was locked with, by this key."""
        if not (isinstance(locked, str) and LOCKED.fullmatch(locked)):
            raise Refused("That is not something this app locked.")
        found = self._ask("Decrypt", {"KeyId": self.key, "CiphertextBlob": locked, "EncryptionContext": self._words(context)})
        try:
            plain = base64.b64decode(found.get("Plaintext") or "", validate=True)
        except (binascii.Error, ValueError, TypeError):
            plain = b""
        if not plain:
            raise Unreachable("KMS's answer could not be read.")
        return plain


LOCKED = re.compile(r"[A-Za-z0-9+/]{16,8192}={0,2}")      # what KMS hands back for something this small, as text


def key(named: str, environ=os.environ) -> Key:
    """`--keep-sign-ins KEY`: a KMS key's id, alias or whole name (ARN). The region is the one its whole name says,
    or AWS_REGION's, the container's own. ValueError, with words safe to show, when it cannot be used."""
    found = KEY.fullmatch(named or "")
    if not found:
        raise ValueError("--keep-sign-ins takes an AWS KMS key: its id, an alias (alias/NAME), or the whole name (ARN) of either.")
    region = found.group("region") or environ.get("AWS_REGION") or environ.get("AWS_DEFAULT_REGION") or ""
    if not keep.REGION.fullmatch(region):
        raise ValueError("--keep-sign-ins needs AWS_REGION to say which region the KMS key is in (or give the key's whole name, which says).")
    return Key(named, region)
