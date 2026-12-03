"""Reading one secret from AWS Secrets Manager, for a server that cannot be handed it any other way.

A hosted server that signs people in with one click needs the GitHub App's client secret (signin.py). A container
is handed it by the platform, as an environment variable filled in from Secrets Manager when the container starts
(FACTORY_SIGN_IN_SECRET). AWS Lambda has no such thing: a function's environment variables are plain settings,
shown to anybody who may look at the function. So there the server is told only WHICH secret
(FACTORY_SIGN_IN_SECRET_FROM: its name or its whole name, an ARN) and reads the value itself, once, as it starts,
with its own role.

Secrets Manager is spoken to directly, as S3, KMS and DynamoDB are (keep.py, kms.py, store.py): one https request,
signed with the same signer and the access the server itself was given. THE REQUEST is made in one place, `fetch`,
so that it can be compared with AWS's own description (the Secrets Manager API Reference: GetSecretValue):

    POST https://secretsmanager.REGION.amazonaws.com/
    Content-Type: application/x-amz-json-1.1
    X-Amz-Target: secretsmanager.GetSecretValue

    {"SecretId": NAME-OR-ARN}                answers {"SecretString": the value, ...}

The role needs `secretsmanager:GetSecretValue` on that one secret, and nothing else of Secrets Manager.

THE VALUE is handed back to the caller and kept nowhere here. Nothing of AWS's answer is ever put in an error's
words, printed, or logged: when AWS refuses, the one word that says which refusal it is (`__type`) is read,
checked against the words AWS is known to use, and nothing else of the answer is looked at.

WHAT GOES WRONG is one of two things, and both stop the server from starting (app.build):

    Refused       Secrets Manager answered no, or with something that is not a secret this app can use: there is
                  no such secret, the role may not read it, it is marked to be deleted, it holds bytes and not text.
    Unreachable   It could not be asked, did not answer in time, or failed on its own side. Asked twice before this
                  is said: a first try that never reached it is worth one more, and no more.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.request

from . import keep, signin

TIMEOUT = 5                      # seconds: Secrets Manager answers in a few hundredths of one
NAMED = re.compile(r"(?:arn:aws[a-z-]*:secretsmanager:(?P<region>[a-z]{2}(?:-[a-z]+)+-\d):\d{12}:secret:[A-Za-z0-9/_+=.@-]{1,519}|[A-Za-z0-9/_+=.@][A-Za-z0-9/_+=.@-]{0,511})")
NEVER = ("ResourceNotFoundException", "AccessDeniedException", "InvalidRequestException", "InvalidParameterException", "DecryptionFailure", "ValidationException",
         "UnrecognizedClientException", "InvalidSignatureException", "MissingAuthenticationTokenException", "IncompleteSignatureException")
KNOWN = (*NEVER, "InternalServiceError", "ThrottlingException", "ExpiredTokenException", "ServiceUnavailable", "RequestLimitExceeded")      # each is AWS's own word, and none holds anything of the secret


class SecretError(Exception):
    """The secret could not be had. The message is safe to show: it never holds the secret, any part of AWS's
    answer but one known word, or the server's access."""


class Refused(SecretError):
    """Secrets Manager said no, or what it holds is not something this app can use."""


class Unreachable(SecretError):
    """Secrets Manager could not be asked, or failed on its own side."""


def _once(host: str, region: str, sent: bytes, access: dict, now, opener) -> str:
    headers = keep.sign("POST", host, "/", {"content-type": "application/x-amz-json-1.1", "x-amz-target": "secretsmanager.GetSecretValue"},
                        hashlib.sha256(sent).hexdigest(), region, access, now, service="secretsmanager")
    try:
        with opener(urllib.request.Request(f"https://{host}/", data=sent, method="POST", headers=headers), timeout=TIMEOUT) as resp:
            if not 200 <= (getattr(resp, "status", None) or 200) < 300:
                raise Unreachable("Secrets Manager did not answer for itself.")
            found = json.loads(resp.read(1_000_000))
    except urllib.error.HTTPError as e:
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
        if kind in NEVER and 400 <= e.code < 500:
            raise Refused(f"Secrets Manager refused ({kind}): the secret is not there, is marked to be deleted, or this server's role may not read it.") from None
        raise Unreachable(f"Secrets Manager will not just now ({kind if kind in KNOWN else 'HTTP ' + str(e.code)}).") from None
    except SecretError:
        raise
    except Exception as e:  # noqa: BLE001  out of reach, too slow, or an answer that is not Secrets Manager's
        raise Unreachable(f"Secrets Manager could not be reached ({type(e).__name__}).") from None
    value = found.get("SecretString") if isinstance(found, dict) else None
    if not isinstance(value, str) or not value:
        raise Refused("What Secrets Manager holds under that name is not text, so it is not a secret this app can use.")
    return value


def fetch(named: str, environ=os.environ, access=keep.container_access, opener=signin.straight, clock=None) -> str:
    """The value of the secret called `named` (a name, or an ARN), read once. The region is the one an ARN says,
    else AWS_REGION's. SecretError, with words safe to show, when it cannot be had."""
    found = NAMED.fullmatch(named or "")
    if not found:
        raise Refused("That is not the name or the ARN of a secret in AWS Secrets Manager.")
    region = found.group("region") or environ.get("AWS_REGION") or environ.get("AWS_DEFAULT_REGION") or ""
    if not keep.REGION.fullmatch(region):
        raise Refused("AWS_REGION must say which region the secret is in (or give the secret's ARN, which says).")
    asking = keep.Access(access, clock)
    host, sent, last = f"secretsmanager.{region}.amazonaws.com", json.dumps({"SecretId": named}).encode("utf-8"), None
    for _ in range(2):
        try:
            held = asking()
        except Exception as e:  # noqa: BLE001  the server's access could not be had: nothing of it is repeated
            raise Unreachable(f"This server's AWS access could not be read ({type(e).__name__}).") from None
        try:
            return _once(host, region, sent, held, asking.clock(), opener)
        except Unreachable as e:
            last = e
    raise last
