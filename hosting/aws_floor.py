#!/usr/bin/env python3
"""Hosted factory floors on AWS, set up and updated the same way every time. See docs/HOSTING.md.

One floor is one project's factory app at its own https address: an App Runner service running hosting/Dockerfile,
one copy, with a folder of its own in a private S3 bucket to keep its history in. This does by one command what is
otherwise a dozen by hand, and it reads what is there before it changes anything, so running it again is safe.

    python3 hosting/aws_floor.py list
    python3 hosting/aws_floor.py image 0.57.0
    python3 hosting/aws_floor.py create shop --repo OWNER/REPO --address https://shop.floor.example.com \\
                                             --client-id Iv23... --version 0.57.0 [--zone ZONE_ID] [--decide]
    python3 hosting/aws_floor.py update --all --version 0.57.0
    python3 hosting/aws_floor.py update shop --decide on
    python3 hosting/aws_floor.py update shop --repo OWNER/REPO --repo OWNER/OTHER
    python3 hosting/aws_floor.py update shop --secret NAME-OR-ARN | none
    python3 hosting/aws_floor.py update shop --keep-sign-ins on | off
    python3 hosting/aws_floor.py update shop --theme control-room
    python3 hosting/aws_floor.py delete shop [--zone ZONE_ID] [--plan] [--role-only]
    python3 hosting/aws_floor.py pause shop [--plan]
    python3 hosting/aws_floor.py resume shop [--plan]

It drives the `aws` command you are already signed in with (AWS_PROFILE and AWS_REGION choose the account and the
region), and `docker` for `image`. It holds no secret and makes none: the floor's container is given a role that
can read and write its own folder of the bucket and nothing else. Everything it makes is named `factory-floor-…`
or `factory-…` and tagged project=factory.

A floor serves one project, or several: `--repo` may be given more than once. `--secret` names a secret that is
already in AWS Secrets Manager (the GitHub App's client secret, for signing in by one click). This tool never reads
it and never sees it: it asks only whether it is there, tells App Runner to hand it to the container, and gives the
floor's role leave to read that one secret.

`--keep-sign-ins on` has a floor keep people signed in across a restart. The app then keeps each session's refresh
token in the floor's folder, locked by AWS KMS, so the floor is given a KMS key of its own (found again by its alias,
`alias/factory-floor-NAME-sign-ins`, or, when a run was stopped before naming it, by the tags it was made with), leave to lock and unlock with exactly that key, and the key's name as
FACTORY_SESSIONS_KEY. This tool never locks or unlocks anything with it. `off` takes the setting and the leave
away and leaves the key, which costs about a dollar a month until you delete it.

`update` changes the version, whether deciding is on, the projects, the secret, whether sign-ins are kept or the
floor's own theme, and nothing else: every other setting is read from the running service and sent back as it was. Updating a floor
restarts it, which signs everybody out of it unless it keeps sign-ins.

This tool makes floors that serve the projects they are given (`--repo`), and no other kind. A floor that serves the
projects kept as records in its store is made by hosting/aws_serverless.py (`create NAME --projects store`). On a
service whose settings say FACTORY_PROJECTS (put there by hand), `update --repo` is refused before anything is
changed: repositories beside that setting would stop the floor from starting.

`delete` takes one named floor away: the DNS records it wrote (only those that still say what App Runner said for
this floor), its address, its service and its role. It leaves what was kept (the floor's folder of the bucket), what
floors share (the bucket, the images, the one-copy setting) and anything it never deletes (a secret, a KMS key), and
says so by name. `--plan` prints every command it would send, in order, and sends none. It works in one region
(said first), and leaves the role alone unless that region's floor is shown to be its own (see `delete`).

`pause` stops a floor's service without taking anything away (App Runner keeps it, its address and its settings,
and charges nothing for running while it is paused), and waits until it is paused; `resume` starts it again, and
waits until it runs. A resumed floor starts afresh: it reads the kept history again, and everybody signs in again
unless it keeps sign-ins. Used when a floor's address moves to a floor on Lambda (docs/SERVERLESS.md), so that the
always-on floor stops writing the history the moment it is no longer the one people are sent to.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import time
import urllib.parse

NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
ADDRESS = re.compile(r"https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9])/?")
CLIENT = re.compile(r"Iv[0-9A-Za-z.]{8,40}")
VERSION = re.compile(r"\d+\.\d+\.\d+")
ZONE = re.compile(r"[A-Z0-9]{8,40}")
SECRET_NAME = re.compile(r"[A-Za-z0-9/_+=.@][A-Za-z0-9/_+=.@-]{0,511}")
SECRET_ARN = re.compile(r"arn:aws[a-z-]*:secretsmanager:([a-z0-9-]+):(\d{12}):secret:[A-Za-z0-9/_+=.@-]{1,519}")
SECRET_VAR, SECRET_LEAVE, FOLDER_LEAVE = "FACTORY_SIGN_IN_SECRET", "read-sign-in-secret", "keep-own-folder"
KEY_VAR, KEY_LEAVE = "FACTORY_SESSIONS_KEY", "lock-sign-ins"
THEME_VAR, CLASSIC = "FACTORY_THEME", "classic"          # the floor's own theme; classic is what every version before 0.103.1 has without the setting
PLAIN_THEME, PLAIN_SINCE = "transit", "0.103.1"     # and transit, what a floor has without the setting from 0.103.1 (factory/themes.py, DEFAULT)
PROJECTS_VAR = "FACTORY_PROJECTS"                # only ever put there by hand: a floor that serves the projects kept as records. This tool never sets it, and refuses --repo beside it
THEMES = pathlib.Path(__file__).resolve().parent.parent / "factory" / "themes.json"
KEY_ARN = re.compile(r"arn:aws[a-z-]*:kms:([a-z0-9-]+):(\d{12}):key/[A-Za-z0-9-]{1,128}")
KEY_ASKS = ("describe-key", "list-resource-tags", "list-keys", "get-key-policy", "list-grants", "list-aliases", "create-key", "create-alias")      # all this tool ever asks of KMS: six that only look, two that make
# EVERYTHING this tool ever asks of AWS, service by service. A command that is not here is refused by the tool's own
# hand before it is run (`Aws`), whatever is written further down: it cannot fetch an object, read a secret, lock
# or unlock with a key, or touch a service it has no business with.
ASKS = {
    "sts": ("get-caller-identity",),
    "apprunner": ("list-services", "describe-service", "list-auto-scaling-configurations", "create-auto-scaling-configuration", "create-service", "update-service",
                  "describe-custom-domains", "associate-custom-domain",
                  "pause-service", "resume-service",      # for `pause` and `resume` only
                  "list-tags-for-resource", "list-operations", "disassociate-custom-domain", "delete-service"),      # the last four for `delete` only (the first of them for `pause` and `resume` too)
    "ecr": ("describe-images", "describe-repositories", "create-repository", "get-login-password"),
    "s3api": ("head-bucket", "get-bucket-tagging", "list-object-versions", "get-bucket-lifecycle-configuration", "create-bucket", "put-public-access-block", "put-bucket-versioning",
              "put-bucket-lifecycle-configuration", "put-bucket-tagging"),
    "iam": ("get-role", "list-role-policies", "list-attached-role-policies", "create-role", "attach-role-policy", "put-role-policy", "delete-role-policy",
            "delete-role", "tag-role"),                  # for `delete` only, and only the floor's own role
    "route53": ("list-resource-record-sets", "change-resource-record-sets"),
    "secretsmanager": ("describe-secret",),
    "kms": KEY_ASKS,
}
TASKS = "tasks.apprunner.amazonaws.com"          # who may take a floor's role: App Runner's running containers, nobody else
MOST_REPOS = 50
KEEP = object()                                  # "as it is", where None already means "take it away"
PREFIX, IMAGES, ONE_COPY, PULL_ROLE = "factory-floor-", "factory-app", "factory-one-copy", "AppRunnerECRAccessRole"
TAGS = [{"Key": "project", "Value": "factory"}]
# IAM is the same in every region and App Runner is not: a role named for a floor is found from any region. `delete`
# marks the role with this tag, saying in which region the floor's service is being deleted, before it deletes the
# service: a later run that finds no service there may then finish by deleting the role, and a run anywhere else may not.
MARK = "factory-floor-deleting"
# And `create` tags a role it makes with the region of the floor it is made for: a role found from another region then
# says whose it is, even before IAM has recorded any use of it. (Roles made by earlier versions have no such tag.)
ORIGIN = "factory-floor-region"
# IAM records when and where a role was last used, but hours late (AWS says within four hours, usually). So a role IAM
# calls never used, made within RECENT, may be the role of a floor that is running now: nothing is concluded from it.
# And a role used within RECENT is taken to be in use: a floor's running copy takes its role again about every hour.
# Two days is twelve times IAM's usual delay, and short enough that a person is not kept waiting long.
RECENT = datetime.timedelta(hours=48)
LIFECYCLE = {"ID": "old-versions", "Status": "Enabled", "Filter": {}, "NoncurrentVersionExpiration": {"NoncurrentDays": 14}}      # old copies kept a fortnight


class Stop(Exception):
    """It cannot go on. The message says why, in words for the person running it."""


def themes_shipped() -> dict:
    """The themes the app at this checkout ships, by name, each with the version of the app it first came with
    (factory/themes.json). Only their names and versions are read here: the app itself checks everything else."""
    try:
        listed = json.loads(THEMES.read_text(encoding="utf-8"))["themes"]
        found = {t["name"]: t["since"] for t in listed}
    except (OSError, ValueError, KeyError, TypeError):
        raise Stop("The app's themes (factory/themes.json) cannot be read here: run this at a checkout of Open Factory Floor.") from None
    if not all(isinstance(n, str) and NAME.fullmatch(n) and isinstance(v, str) and VERSION.fullmatch(v) for n, v in found.items()):
        raise Stop("factory/themes.json is not as the app ships it. Nothing was changed.")
    return found


def checked_theme(theme: str) -> str:
    shipped = themes_shipped()
    if theme not in shipped:
        raise Stop(f"There is no theme called {theme!r}. The themes are: {', '.join(shipped)}.")
    return theme


def plain_theme(version: str | None) -> str:
    """The theme a floor of this version has without the setting: transit from 0.103.1, classic before."""
    runs = re.match(r"(\d+)\.(\d+)\.(\d+)", version or "")
    return PLAIN_THEME if runs and tuple(int(n) for n in runs.groups()) >= tuple(int(n) for n in PLAIN_SINCE.split(".")) else CLASSIC


def theme_fits(theme: str, version: str, name: str) -> None:
    """A floor told a theme its version does not have would not start: refused here, before anything is changed.
    Classic fits every version: it is what a version before themes has, and every version since knows it."""
    if theme in (CLASSIC, plain_theme(version)):
        return
    since, runs = themes_shipped()[theme], re.match(r"(\d+)\.(\d+)\.(\d+)", version or "")
    if not runs or tuple(int(n) for n in runs.groups()) < tuple(int(n) for n in since.split(".")):
        raise Stop(f"{name} would run version {version}, which does not have the theme {theme}: it first came with {since}. Nothing was changed. Give --version {since} or later as well.")


def refusal(said: str) -> str:
    """Why an `aws` command failed, in AWS's own words: from "An error occurred" to the end (a newer `aws` adds lines under
    it, so the last line alone may say nothing), or the last line of anything else. Account numbers are masked, and the
    settings Lambda repeats when they are too long are left out."""
    lines = [line.strip() for line in said.splitlines() if line.strip()]
    first = next((i for i, line in enumerate(lines) if "An error occurred" in line), len(lines) - 1)
    words = re.sub(r"\s*String measured:.*", "", " ".join(lines[max(first, 0):]))
    return re.sub(r"(?<!\d)\d{12}(?!\d)", "************", words) or "no reason given"


class Aws:
    """The `aws` command. Every call is one command, its answer read as JSON; a failure is None when `missing` names
    the words AWS uses for "there is no such thing", and stops everything otherwise."""

    asks = ASKS                                      # (hosting/aws_serverless.py's caller has a list of its own)

    def __init__(self, run=subprocess.run, say=print, sleep=time.sleep):
        self.run, self.say, self.sleep = run, say, sleep

    def __call__(self, *args: str, missing: tuple = (), text: bool = False):
        if args[0] == "secretsmanager" and args[1:2] != ("describe-secret",):
            raise Stop("This tool asks Secrets Manager whether a secret is there and nothing else: it never reads one.")      # held here, whatever is written below
        if args[0] == "kms" and args[1:2] not in [(ask,) for ask in KEY_ASKS]:
            raise Stop("This tool asks KMS to find, make and name a key and nothing else: it never locks or unlocks anything, and never changes or deletes a key.")      # held here too
        if args[1:2] not in [(ask,) for ask in self.asks.get(args[0], ())]:
            raise Stop(f"This tool does not ask `aws {' '.join(args[:2])}` of AWS: it is not among the few things it was written to ask. Nothing was sent.")
        done = self.run(["aws", *args, "--output", "text" if text else "json"], capture_output=True, text=True)
        if done.returncode != 0:
            if any(word in (done.stderr or "") for word in missing):
                return None
            raise Stop(f"aws {' '.join(args[:2])} failed: {refusal(done.stderr or '')}")
        out = (done.stdout or "").strip()
        return out if text else (json.loads(out) if out else {})

    def account(self) -> str:
        return self("sts", "get-caller-identity", "--query", "Account", text=True)

    def region(self) -> str:
        found = self.run(["aws", "configure", "get", "region"], capture_output=True, text=True).stdout.strip()
        found = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or found
        if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", found or ""):
            raise Stop("Which region? Set AWS_REGION, or a region for the profile.")
        return found


def bucket_name(account: str) -> str:
    return f"factory-floor-keep-{account}"


def floors(aws: Aws) -> list[dict]:
    """Every floor in this account and region, as it is now."""
    found, token = [], None
    while True:
        page = aws("apprunner", "list-services", *(["--next-token", token] if token else []))
        found += [s for s in page.get("ServiceSummaryList") or [] if s["ServiceName"].startswith(PREFIX)]
        token = page.get("NextToken")
        if not token:
            break
    out = []
    for summary in sorted(found, key=lambda s: s["ServiceName"]):
        service = aws("apprunner", "describe-service", "--service-arn", summary["ServiceArn"])["Service"]
        image = (service.get("SourceConfiguration") or {}).get("ImageRepository")
        if not image or ":" not in image.get("ImageIdentifier", ""):
            continue                                     # named like a floor, but not one this tool made
        config = image.get("ImageConfiguration") or {}
        env = config.get("RuntimeEnvironmentVariables") or {}
        out.append({"name": service["ServiceName"][len(PREFIX):], "arn": service["ServiceArn"], "status": service["Status"], "source": service["SourceConfiguration"],
                    "version": image["ImageIdentifier"].rsplit(":", 1)[-1], "address": env.get("FACTORY_HOSTED"), "repos": repos_of(env),
                    "decide": env.get("FACTORY_DECIDE") == "1", "keep": env.get("FACTORY_KEEP"), "secret": (config.get("RuntimeEnvironmentSecrets") or {}).get(SECRET_VAR),
                    "key": env.get(KEY_VAR) or None, "theme": env.get(THEME_VAR) or plain_theme(image["ImageIdentifier"].rsplit(":", 1)[-1]), "projects": env.get(PROJECTS_VAR) or None,
                    "role": ((service.get("InstanceConfiguration") or {}).get("InstanceRoleArn") or "").rsplit("/", 1)[-1]})
    return out


def repos_of(env: dict) -> list[str]:
    """The projects a floor serves, as its settings say: a list under GITHUB_REPOSITORIES, or the one under
    GITHUB_REPOSITORY."""
    several = [r.strip() for r in (env.get("GITHUB_REPOSITORIES") or "").split(",") if r.strip()]
    return several or ([env["GITHUB_REPOSITORY"]] if env.get("GITHUB_REPOSITORY") else [])


def set_repos(env: dict, repos: list[str]) -> None:
    """One project is named as it always was; several are a list under the other name, and never both."""
    env.pop("GITHUB_REPOSITORY", None)
    env.pop("GITHUB_REPOSITORIES", None)
    env.update({"GITHUB_REPOSITORY": repos[0]} if len(repos) == 1 else {"GITHUB_REPOSITORIES": ",".join(repos)})


def checked_repos(repos: list[str]) -> list[str]:
    for repo in repos:
        if not REPO.fullmatch(repo):
            raise Stop("--repo is OWNER/REPO.")
    twice = sorted({r for r in repos if [x.lower() for x in repos].count(r.lower()) > 1})       # GitHub's names differ by more than their case
    if twice:
        raise Stop("--repo names the same project twice: " + ", ".join(twice))
    if len(repos) > MOST_REPOS:
        raise Stop(f"A floor serves {MOST_REPOS} projects at most: {len(repos)} were named.")
    return repos


def secret_there(aws: Aws, named: str, account: str, region: str) -> str:
    """The whole ARN of a secret that is already in this account and region, or a stop. It asks whether the secret is
    there (describe-secret, which never answers with the value) and nothing else: the value is never asked for."""
    given = SECRET_ARN.fullmatch(named)
    # A client secret is forty letters and digits, which is also a fair name for a secret. Something of that shape is
    # taken for the secret itself, given by mistake: it is not sent on to AWS (a second command line, and AWS's own
    # record of the request) and not said back.
    if re.fullmatch(r"[0-9a-fA-F]{40}", named):
        raise Stop("--secret takes the NAME of a secret in AWS Secrets Manager, and that looks like a secret itself. Nothing was sent anywhere. "
                   "If it was the real one, it is now in this shell's history: make a new one in the GitHub App's settings and delete that one.")
    if not given and not SECRET_NAME.fullmatch(named):
        raise Stop("--secret is the name or the ARN of a secret in AWS Secrets Manager (letters, digits and /_+=.@-), never the secret itself.")
    here = f"this account and region ({account}, {region})"
    if given and (given.group(2), given.group(1)) != (account, region):
        raise Stop(f"That secret is in another account or region ({given.group(2)}, {given.group(1)}): it must be in {here}. Nothing was changed.")
    found = aws("secretsmanager", "describe-secret", "--secret-id", named, missing=("ResourceNotFoundException",))
    if found is None:
        raise Stop(f"There is no secret by that name in {here}. Nothing was changed: put it into Secrets Manager first (docs/HOSTING.md says how).")
    whole = SECRET_ARN.fullmatch(found.get("ARN") or "")
    if not whole:
        raise Stop(f"Secrets Manager did not say which secret {named} is. Nothing was changed.")
    if (whole.group(2), whole.group(1)) != (account, region):
        raise Stop(f"That secret is in another account or region ({whole.group(2)}, {whole.group(1)}): it must be in {here}. Nothing was changed.")
    if found.get("DeletedDate"):
        raise Stop(f"The secret {named} is marked to be deleted. Nothing was changed: restore it, or name another.")
    if found.get("KmsKeyId") and not str(found["KmsKeyId"]).endswith("alias/aws/secretsmanager"):
        aws.say(f"The secret is locked with a key of your own ({found['KmsKeyId']}). The floor's role also needs kms:Decrypt on that one key, which this tool does not give: allow the role factory-floor-NAME in that key's own policy, or the floor will not start (docs/HOSTING.md).")
    return found["ARN"]


def key_alias(name: str) -> str:
    return f"alias/{PREFIX}{name}-sign-ins"


def of_our_kind(meta: dict) -> bool:
    """Is this a key of the one kind `make_key` makes: a symmetric key of the account's own, for locking and
    unlocking, with AWS's own key material, living in this one region and in KMS itself. A multi-region key
    (`MultiRegion`, or an id that begins `mrk-`) is refused whatever else it is: it has copies in other regions,
    each with a policy and grants of its own that looking at this one does not show. So is a key kept in a
    store outside KMS."""
    return ((meta.get("KeyManager"), meta.get("KeyUsage"), meta.get("KeySpec"), meta.get("Origin", "AWS_KMS")) == ("CUSTOMER", "ENCRYPT_DECRYPT", "SYMMETRIC_DEFAULT", "AWS_KMS")
            and not meta.get("MultiRegion") and not meta.get("MultiRegionConfiguration") and not str(meta.get("KeyId") or "").startswith("mrk-")
            and not meta.get("CustomKeyStoreId") and not meta.get("XksKeyConfiguration"))


def key_there(aws: Aws, name: str, account: str, region: str, alias: str | None = None) -> str | None:
    """The floor's own key for locking the sign-ins it keeps, found by its alias: its whole name (ARN), or None when
    there is none yet. A key of that alias that cannot be the floor's stops everything: one this tool did not make
    (no tag project=factory), one of another kind, one switched off or marked to be deleted. It only asks.
    `alias`: another alias to look under than the floor's own (the one key that floors on Lambda share,
    hosting/aws_serverless.py); every check is the same."""
    alias = alias or key_alias(name)
    found = aws("kms", "describe-key", "--key-id", alias, missing=("NotFoundException",))
    if found is None:
        return None
    meta = found.get("KeyMetadata") or {}
    whole = KEY_ARN.fullmatch(meta.get("Arn") or "")
    if not whole or (whole.group(2), whole.group(1)) != (account, region):
        raise Stop(f"KMS did not say that {alias} is a key in this account and region ({account}, {region}). Nothing was changed.")
    if not of_our_kind(meta):
        raise Stop(f"The key called {alias} is not of the kind this tool makes (a symmetric key of your own, for locking and unlocking, in this one region). Nothing was changed.")
    if meta.get("KeyState") != "Enabled":
        raise Stop(f"The key called {alias} is {meta.get('KeyState') or 'in no state KMS would say'}: switched off, or marked to be deleted. Nothing was changed: "
                   "enable it again in the KMS console, or delete the alias there and run this again to have a new key made.")
    tags = aws("kms", "list-resource-tags", "--key-id", meta["Arn"]).get("Tags") or []
    if not any(t.get("TagKey") == "project" and t.get("TagValue") == "factory" for t in tags):
        raise Stop(f"There is already a key called {alias} that this tool did not make (it has no tag project=factory). Nothing was changed: "
                   + ("if it is the floor's, put that tag on it; otherwise delete the alias, or choose another name for the floor." if alias == key_alias(name)
                      else "if it is the floors' own, put that tag on it; otherwise delete the alias, or give the floor a key of its own."))
    # A name and a tag are not proof that this tool made a key: anybody in the account who may make keys can give
    # one both. What a floor locks with a key is every sign-in it keeps, so who the KEY ITSELF lets use it is looked at.
    why = key_opened(aws, meta["Arn"], account)
    if why:
        raise Stop(f"The key called {alias} ({meta['Arn']}) is not as this tool makes a key: {why}. The floor would lock every sign-in it keeps with it, so it is not used. "
                   "Nothing was changed. Look at the key in the KMS console: put its policy back to the account alone and retire its grants, or delete the alias and run this again to have a new key made.")
    return meta["Arn"]


def key_opened(aws: Aws, key: str, account: str) -> str:
    """Does the key let anybody use it but the account itself? "" when it is as `kms create-key` leaves a key: its
    policy is the one statement that hands the key to the account (and so to whoever the account's own IAM policies
    allow, and nobody else), and nobody has been granted anything on it. Otherwise why not, in words. It only asks.
    The policy is compared as what it says, not as text."""
    try:
        policy = json.loads(aws("kms", "get-key-policy", "--key-id", key, "--policy-name", "default").get("Policy") or "")
    except (ValueError, TypeError):
        return "its policy could not be read"
    said = policy.get("Statement") if isinstance(policy, dict) else None
    said = [said] if isinstance(said, dict) else said
    if not isinstance(said, list) or len(said) != 1 or not isinstance(said[0], dict):
        return "its policy has more than the one statement a new key has" if isinstance(said, list) and len(said) > 1 else "its policy is not the one a new key has"
    one, partition = said[0], key.split(":")[1]
    if set(one) - {"Sid", "Effect", "Principal", "Action", "Resource"} or one.get("Effect") != "Allow":
        return "its policy is not the one a new key has"
    if one.get("Principal") not in ({"AWS": f"arn:{partition}:iam::{account}:root"}, {"AWS": [f"arn:{partition}:iam::{account}:root"]}, {"AWS": account}):
        return "its policy lets somebody other than this account itself use it"
    if one.get("Action") not in ("kms:*", ["kms:*"]) or one.get("Resource") not in ("*", ["*"]):
        return "its policy is not the one a new key has"
    if aws("kms", "list-grants", "--key-id", key).get("Grants"):
        return "somebody has been granted the use of it"
    return ""


def key_tags(name: str) -> list[dict]:
    """What a floor's key is tagged with as it is made: this tool's own tag, and whose key it is and what for. A key
    is found again by its alias; these find one that was made and never given it (`key_unnamed`)."""
    return [*({"TagKey": t["Key"], "TagValue": t["Value"]} for t in TAGS), {"TagKey": "floor", "TagValue": name}, {"TagKey": "purpose", "TagValue": "sign-ins"}]


def key_unnamed(aws: Aws, name: str, account: str, region: str, alias: str | None = None, tags: list | None = None, whose: str | None = None) -> str | None:
    """A key this tool made for this floor and never named: a run that was stopped between making the key and
    giving it its alias. Its whole name (ARN), or None. Asked only when no key answers to the alias, so that such a
    run is finished with the key it made and a second is not left costing a dollar a month. It only asks.
    `alias`, `tags`, `whose`: for a key that is not one floor's own (the one that floors on Lambda share): the
    alias it would have been given, the tags it was made with, and what to call it. Every check is the same.

    The account's keys are listed and each one's tags read. That is one question for each key in the account, and
    it is KMS's own, current answer: AWS's index of tags across services would be one question, but can be minutes
    behind a key that was only just made, which is exactly the key looked for here.

    TAGS ARE NOT PROOF. Anybody in the account who may make a key can tag one for this floor, with a policy that
    lets them unlock what it locks, and wait for this tool to take it up. So a key carrying this floor's tags is
    taken only if it is, in every way that can be asked, the key `make_key` would have left: in this account and
    region, switched on, of the kind this tool makes, with no alias at all, with the policy a new key has (the
    account itself, and nobody else) and no grant to anybody (`key_opened`). One that is not stops everything, by
    name, with the reason: it is not used, and not passed over for a new key either, since somebody put it there.
    Two that are stop everything too: this tool does not choose. (One marked to be deleted is nobody's to use and
    is passed over.)"""
    alias, whose = alias or key_alias(name), whose or f"{name}'s key for sign-ins"
    wanted, found = {(t["TagKey"], t["TagValue"]) for t in (tags or key_tags(name))}, []
    for one in aws("kms", "list-keys").get("Keys") or []:
        whole = KEY_ARN.fullmatch(one.get("KeyArn") or "")
        if not whole or (whole.group(2), whole.group(1)) != (account, region):
            continue
        tags = (aws("kms", "list-resource-tags", "--key-id", one["KeyArn"], missing=("AccessDeniedException", "NotFoundException")) or {}).get("Tags") or []
        if not wanted <= {(t.get("TagKey"), t.get("TagValue")) for t in tags}:
            continue
        meta = (aws("kms", "describe-key", "--key-id", one["KeyArn"], missing=("NotFoundException",)) or {}).get("KeyMetadata") or {}
        if meta.get("KeyState") in ("PendingDeletion", "PendingReplicaDeletion", None):
            continue
        found.append((one["KeyArn"], meta))
    if not found:
        return None
    left = "Nothing was changed. Look at it in the KMS console: if it is not yours, schedule its deletion; if it is, and is as it should be, give it the alias " + alias + " yourself. Then run this again."
    if len(found) > 1:
        raise Stop(f"{len(found)} keys without a name carry the tags of {whose}: {', '.join(arn for arn, _ in found)}. This tool made one at most, and does not choose between them. "
                   + left.replace("Look at it", "Look at each").replace("if it is not yours, schedule its deletion; if it is, and is as it should be, give it", "schedule the deletion of any that is not yours, and give the one that is"))
    key, meta = found[0]
    why = ""
    if not of_our_kind(meta):
        why = "it is not of the kind this tool makes (a symmetric key of your own, for locking and unlocking, in this one region)"
    elif meta.get("KeyState") != "Enabled":
        why = f"it is {meta.get('KeyState')}, not switched on"
    elif aws("kms", "list-aliases", "--key-id", key).get("Aliases"):
        why = "it has a name already, and not " + ("this floor's" if alias == key_alias(name) else "the one it was made for")
    why = why or key_opened(aws, key, account)
    if why:
        raise Stop(f"A key without {'this floor' if alias == key_alias(name) else 'its'}'s name carries the tags of {whose} ({key}), and is not as this tool makes one: {why}. Tags are not proof of who made a key, "
                   "and the floor would lock every sign-in it keeps with it, so it is not used; and no other key is made while it is there. " + left)
    return key


def make_key(aws: Aws, name: str, unnamed: str | None = None, alias: str | None = None, tags: list | None = None, what: str | None = None) -> str:
    """A key of the floor's own, and its alias, by which the next run finds it. `unnamed`: a key an earlier run made
    for this floor and was stopped before naming (`key_unnamed`): it is given the alias, and no other is made.
    AWS's usual key policy is left on it: the account itself, and so only those the account's own IAM policies allow.
    `alias`, `tags`, `what`: for a key that is not one floor's own (the one that floors on Lambda share): its
    alias, its tags, and what it is for, in words."""
    alias, what = alias or key_alias(name), what or f"{name}'s sign-ins"
    if unnamed:
        aws("kms", "create-alias", "--alias-name", alias, "--target-key-id", unnamed.rsplit("/", 1)[-1])
        aws.say(f"Found the KMS key an earlier run made for {what} and was stopped before naming, and named it ({alias}). No second key was made.")
        return unnamed
    made = aws("kms", "create-key", "--description", f"The hosted factory floor {name}: locks the sign-ins it keeps" if alias == key_alias(name) else "Hosted factory floors: locks the sign-ins they keep",
               "--key-usage", "ENCRYPT_DECRYPT", "--key-spec", "SYMMETRIC_DEFAULT", "--tags", json.dumps(tags or key_tags(name)))["KeyMetadata"]
    try:
        aws("kms", "create-alias", "--alias-name", alias, "--target-key-id", made["KeyId"])
    except Stop as e:
        raise Stop(f"{e}\nA key was made ({made['Arn']}) and could not be given its name, {alias}. Run this again: it finds that key by its tags, names it, and makes no other. "
                   "(It costs about a dollar a month for as long as it is there, named or not.)") from None
    aws.say(f"Made a KMS key for {what} ({alias}). It costs about a dollar a month, and is never deleted by this tool.")
    return made["Arn"]


def key_leave(key, server: str | None = None) -> dict:
    """The policy that lets a role lock and unlock with exactly this key (or these, while a floor moves from one
    to another) and no other. `server`: and only for words that name this address. KMS is sent a handful of
    plain words with everything it locks or unlocks (its "encryption context", factory/kms.py), and the app always
    sends its own address among them, as `server`. Held to that, a role can ask KMS for nothing in another
    floor's name: not to unlock what another floor locked, and not to lock anything another floor would open.
    A request that sends no words at all has no `server` to compare, and is refused with the rest."""
    return {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["kms:Encrypt", "kms:Decrypt"], "Resource": key,
                                                    **({"Condition": {"StringEquals": {"kms:EncryptionContext:server": server}}} if server else {})}]}


def give_key_leave(aws: Aws, role: str, key, server: str | None = None) -> None:
    """Leave to lock and unlock with exactly this key and no other, as a policy of its own name (`key_leave`)."""
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", KEY_LEAVE, "--policy-document", json.dumps(key_leave(key, server)))


def take_key_leave(aws: Aws, role: str) -> None:
    aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", KEY_LEAVE, missing=("NoSuchEntity",))


def has_image(aws: Aws, version: str) -> bool:
    return aws("ecr", "describe-images", "--repository-name", IMAGES, "--image-ids", f"imageTag={version}", missing=("ImageNotFoundException", "RepositoryNotFoundException")) is not None


def wait_running(aws: Aws, arn: str, what: str, tries: int = 80) -> None:
    for _ in range(tries):
        status = aws("apprunner", "describe-service", "--service-arn", arn, "--query", "Service.Status", text=True)
        if status == "RUNNING":
            return
        if status != "OPERATION_IN_PROGRESS":
            raise Stop(f"{what}: the service is {status}. Look at it in the App Runner console before trying again.")
        aws.sleep(15)
    raise Stop(f"{what}: still not running after {tries * 15 // 60} minutes. It may yet come up; `list` shows it.")


def stored_refused(name: str, value: str) -> Stop:
    """A floor whose settings say FACTORY_PROJECTS (put there by hand: this tool never sets it) serves the projects kept
    as records in its store, and is given no repository: one put beside it stops the floor from starting."""
    return Stop(f"{name} has {PROJECTS_VAR}={value}: it serves the projects kept as records in its store, and is given no projects at start. --repo would put repositories "
                "beside that setting, and the floor would refuse to start. Nothing was changed. Its projects are added and removed as records (.venv/bin/python -m factory.served: "
                "docs/SERVERLESS.md). This tool does not make or change a floor of that kind: hosting/aws_serverless.py makes one (create NAME --projects store).")


def sent_back(source: dict, version: str | None = None, decide: bool | None = None, repos: list[str] | None = None, secret=KEEP, key=KEEP, theme=KEEP) -> dict:
    """A service's source settings as they are, to send back whole, with only what was asked for changed: the
    version, deciding, the projects, the secret (an ARN, or None to take it away), the key sign-ins are locked
    with (an ARN, or None for sign-ins not kept), the floor's own theme (the one its version has without the setting: the setting taken away).
    (App Runner replaces these as one: anything left out would be dropped.)"""
    image = source["ImageRepository"]
    config = dict(image.get("ImageConfiguration") or {})
    env = dict(config.get("RuntimeEnvironmentVariables") or {})
    if decide is True:
        env["FACTORY_DECIDE"] = "1"
    elif decide is False:
        env.pop("FACTORY_DECIDE", None)
    if repos:
        set_repos(env, repos)
    if key is None:
        env.pop(KEY_VAR, None)
    elif key is not KEEP:
        env[KEY_VAR] = key
    if theme is not KEEP and theme == plain_theme(version or image["ImageIdentifier"].rsplit(":", 1)[-1]):
        env.pop(THEME_VAR, None)
    elif theme is not KEEP:
        env[THEME_VAR] = theme
    config["RuntimeEnvironmentVariables"] = env
    secrets = dict(config.pop("RuntimeEnvironmentSecrets", None) or {})      # references only: App Runner never hands back a value
    if secret is None:
        secrets.pop(SECRET_VAR, None)
    elif secret is not KEEP:
        secrets[SECRET_VAR] = secret
    if secrets:
        config["RuntimeEnvironmentSecrets"] = secrets
    identifier = image["ImageIdentifier"].rsplit(":", 1)[0] + ":" + version if version else image["ImageIdentifier"]
    out = {"AutoDeploymentsEnabled": bool(source.get("AutoDeploymentsEnabled")), "ImageRepository": {"ImageIdentifier": identifier, "ImageRepositoryType": image["ImageRepositoryType"], "ImageConfiguration": config}}
    if (source.get("AuthenticationConfiguration") or {}).get("AccessRoleArn"):
        out["AuthenticationConfiguration"] = {"AccessRoleArn": source["AuthenticationConfiguration"]["AccessRoleArn"]}
    return out


def update(aws: Aws, names: list[str], everything: bool, version: str | None, decide: bool | None, repos: list[str] | None = None, secret=KEEP, stay: bool | None = None, theme=KEEP) -> int:
    if version is None and decide is None and repos is None and secret is KEEP and stay is None and theme is KEEP:
        raise Stop("Update what? Give --version, --decide on|off, --repo, --secret, --keep-sign-ins on|off, or --theme.")
    if version and not has_image(aws, version):
        raise Stop(f"There is no image for version {version} yet: make it with `image {version}`.")
    there = floors(aws)
    chosen = there if everything else [f for f in there if f["name"] in names]
    absent = [] if everything else sorted(set(names) - {f["name"] for f in there})
    if absent or not chosen:
        raise Stop("No such floor: " + ", ".join(absent) if absent else "Which floors? Name them, or give --all.")
    if decide is not None and everything:
        raise Stop("Deciding is turned on or off for floors you name, never for --all.")
    if secret is not KEEP and everything:
        raise Stop("The secret is set or taken away for floors you name, never for --all.")
    if stay is not None and everything:
        raise Stop("Keeping sign-ins is turned on or off for floors you name, never for --all.")
    if repos is not None and (everything or len(chosen) != 1):
        raise Stop("--repo sets the projects of one floor: name that floor, and only that one.")
    for floor in chosen:                                 # all looked at before any is touched
        if repos is not None and floor["projects"]:
            raise stored_refused(floor["name"], floor["projects"])
        if floor["status"] != "RUNNING":
            raise Stop(f"{floor['name']} is {floor['status']}, not running: nothing was changed. Try again when it is.")
        if theme is not KEEP:
            theme_fits(theme, version or floor["version"], floor["name"])
    if secret is not KEEP:                               # and everything about the secret and the roles asked, before anything is written
        if secret is not None:
            secret = secret_there(aws, secret, aws.account(), aws.region())
        for floor in chosen:
            if floor["role"] != PREFIX + floor["name"]:
                raise Stop(f"{floor['name']} does not run with the role this tool makes ({PREFIX + floor['name']}). Nothing was changed.")
            role = role_there(aws, floor["name"])
            if role is None:
                raise Stop(f"The role {PREFIX + floor['name']} is not there any more. Nothing was changed.")
            if secret is not None:
                tasks_only(role, PREFIX + floor["name"])
    keys, unnamed = {}, {}
    if stay is not None:                                 # and everything about the key and the roles: asked, and only asked
        account, region = aws.account(), aws.region()
        for floor in chosen:
            if floor["role"] != PREFIX + floor["name"]:
                raise Stop(f"{floor['name']} does not run with the role this tool makes ({PREFIX + floor['name']}). Nothing was changed.")
            role = role_there(aws, floor["name"])
            if role is None:
                raise Stop(f"The role {PREFIX + floor['name']} is not there any more. Nothing was changed.")
            if stay:
                tasks_only(role, PREFIX + floor["name"])
                if not floor["keep"]:
                    raise Stop(f"{floor['name']} keeps no history (it has no FACTORY_KEEP), so it has nowhere to keep sign-ins. Nothing was changed.")
                keys[floor["name"]] = key_there(aws, floor["name"], account, region)
                unnamed[floor["name"]] = None if keys[floor["name"]] else key_unnamed(aws, floor["name"], account, region)
    for floor in chosen:
        name, role, had, had_key, key = floor["name"], PREFIX + floor["name"], floor["secret"], floor["key"], KEEP
        if stay:
            # The key (made only now, when everything that could be refused has been asked), then the leave, then the
            # setting: a floor never runs asking for a key it may not use.
            key = keys[name] or make_key(aws, name, unnamed[name])
            give_key_leave(aws, role, key)
        elif stay is False:
            key = None
        new = sent_back(floor["source"], version, decide, repos, secret, key, theme)
        if secret is not KEEP and secret is not None:
            # The leave comes before the setting, and while the floor changes from one secret to another it has
            # leave for both: whichever of the two App Runner ends up running, it can read its own.
            give_leave(aws, role, [had, secret] if had and had != secret else [secret])

        def key_leave_back():                            # the floor is as it was, so its leave for a key is put back as it was
            if stay and had_key != key:
                give_key_leave(aws, role, had_key) if had_key and KEY_ARN.fullmatch(had_key) else take_key_leave(aws, role)
        if new == sent_back(floor["source"]):
            if secret is None:
                take_leave(aws, role)
            if stay is False:
                take_key_leave(aws, role)
            aws.say(f"{name}: already so, left alone.")
            continue
        if (secret is not KEEP and secret is not None and had != secret) or (stay and had_key != key):
            aws.sleep(10)                                # a leave just given takes a moment before it holds
        try:
            aws("apprunner", "update-service", "--service-arn", floor["arn"], "--source-configuration", json.dumps(new))
        except Exception:
            # Refused outright: the floor is as it was, so the role's leave is put back as it was too.
            if secret is not KEEP and secret is not None and had != secret:
                give_leave(aws, role, [had]) if had else take_leave(aws, role)
            key_leave_back()
            raise
        aws.say(f"{name}: updating" + (f" to {version}" if version else "") + ("" if decide is None else f", deciding {'on' if decide else 'off'}")
                + ("" if repos is None else f", {len(repos)} project{'' if len(repos) == 1 else 's'}") + ("" if secret is KEEP else ", signing in by code" if secret is None else ", signing in by one click")
                + ("" if stay is None else ", keeping sign-ins" if stay else ", not keeping sign-ins") + ("" if theme is KEEP else f", its theme {theme}") + "…")
        aws.sleep(30)                                    # App Runner says "running" for a moment before it begins
        wait_running(aws, floor["arn"], name)
        now = aws("apprunner", "describe-service", "--service-arn", floor["arn"])["Service"]["SourceConfiguration"]
        if sent_back(now) != new:                        # App Runner puts the old one back when the new one will not start
            if secret is not KEEP and secret is not None and had != secret:      # and so the role's leave is put back as it was, too
                give_leave(aws, role, [had]) if had else take_leave(aws, role)
            key_leave_back()
            raise Stop(f"{name}: the change did not take: App Runner went back to what was running before. Nothing further was changed. Its log in the App Runner console says why.")
        if secret is None:
            take_leave(aws, role)                        # only once the floor no longer asks for it
        elif secret is not KEEP and had and had != secret:
            give_leave(aws, role, [secret])              # the secret it had before is no longer its to read
        if stay is False:
            take_key_leave(aws, role)                    # only once the floor no longer asks for the key
        if had_key and stay is not False:                # it kept sign-ins before this restart and keeps them still
            aws.say(f"{name}: running. It was restarted, and it keeps sign-ins: people stay signed in, if its version is one that keeps them.")
        else:
            aws.say(f"{name}: running. Everybody was signed out of it by the restart.")
        if stay:
            aws.say(f"{name}: sign-ins are kept from now on: people stay signed in across a restart, for up to the week a sign-in lasts. "
                    f"The floor may lock and unlock with {key} and no other key. It needs a version of the app that keeps sign-ins; an older one does not look at the setting.")
        elif stay is False:
            aws.say(f"{name}: sign-ins are not kept any more. The app removes what it kept as it starts, and the floor may no longer use the key. "
                    f"The key itself ({key_alias(name)}) is left, and costs about a dollar a month: schedule its deletion in the KMS console if it is not wanted.")
        if repos is not None:
            was, kept = floor["repos"], {r.lower() for r in floor["repos"]}
            added, removed = [r for r in repos if r.lower() not in kept], [r for r in was if r.lower() not in {x.lower() for x in repos}]
            aws.say(f"{name}: its projects are now {', '.join(repos)}.")
            if added:
                aws.say(f"  Added: {', '.join(added)}. Install the GitHub App on {'it' if len(added) == 1 else 'each'}, if it is not there yet.")
            if removed:
                aws.say(f"  Removed: {', '.join(removed)}. What was kept for {'it' if len(removed) == 1 else 'them'} is not deleted: it stays in the floor's folder of the bucket.")
        if secret is None:
            aws.say(f"{name}: people sign in by code again. The secret itself is untouched in Secrets Manager; the floor may no longer read it.")
        elif secret is not KEEP:
            aws.say(f"{name}: people sign in by one click. The floor may read {secret} and no other secret.")
    return 0


def bucket_state(aws: Aws, account: str) -> str:
    """How the shared bucket stands, asked before anything is made: "absent", "ours" (it carries the tag this tool
    puts on last), or "unfinished" (made by this tool and stopped before its settings were all on). A bucket of
    that name that is none of these stops everything: it is never taken over."""
    bucket, ours = bucket_name(account), ("--expected-bucket-owner", account)
    # The bucket's name can be guessed, so every question about it says whose it must be: a bucket of that name in
    # somebody else's account is never used.
    if aws("s3api", "head-bucket", "--bucket", bucket, *ours, missing=("404", "Not Found", "NoSuchBucket")) is None:
        return "absent"
    tags = (aws("s3api", "get-bucket-tagging", "--bucket", bucket, *ours, missing=("NoSuchTagSet",)) or {}).get("TagSet") or []
    if any(t.get("Key") == "project" and t.get("Value") == "factory" for t in tags):
        return "ours"
    # No tag of ours. The tag is put on last, so a bucket this tool made and was stopped at is exactly this: no tags
    # at all, nothing in it, and no rule but the one this tool sets. Only that is finished. Anything else was made
    # or changed by somebody, and setting it up would write over their tags and rules.
    held = aws("s3api", "list-object-versions", "--bucket", bucket, *ours, "--max-items", "1")
    rules = (aws("s3api", "get-bucket-lifecycle-configuration", "--bucket", bucket, *ours, missing=("NoSuchLifecycleConfiguration",)) or {}).get("Rules") or []
    if tags or held.get("Versions") or held.get("DeleteMarkers") or any(not isinstance(r, dict) or r.get("ID") != LIFECYCLE["ID"] for r in rules):
        raise Stop(f"There is already a bucket called {bucket} in this account that this tool did not make, or whose tag project=factory was taken off: "
                   "it holds something, or has tags or rules of its own. Nothing was changed. If it is the factory's, put the tag project=factory back on it and run this again.")
    return "unfinished"


def ensure_bucket(aws: Aws, account: str, region: str, state: str) -> None:
    """The bucket every floor in the account keeps its folder in. Made only if absent, and finished if an earlier
    run was stopped part-way. `state` is bucket_state's answer."""
    bucket, ours = bucket_name(account), ("--expected-bucket-owner", account)
    if state == "absent":
        aws("s3api", "create-bucket", "--bucket", bucket, *(["--create-bucket-configuration", f"LocationConstraint={region}"] if region != "us-east-1" else []))
    if state != "ours":
        # Private, and old copies kept a fortnight. Set when it is made, and left as its owner has it after that.
        # The tag goes on last and says the setting up was finished: stopped anywhere before it, the next run
        # finds a bucket without the tag and does these again.
        aws("s3api", "put-public-access-block", "--bucket", bucket, *ours, "--public-access-block-configuration", "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
        aws("s3api", "put-bucket-versioning", "--bucket", bucket, *ours, "--versioning-configuration", "Status=Enabled")
        aws("s3api", "put-bucket-lifecycle-configuration", "--bucket", bucket, *ours, "--lifecycle-configuration", json.dumps({"Rules": [LIFECYCLE]}))
        aws("s3api", "put-bucket-tagging", "--bucket", bucket, *ours, "--tagging", json.dumps({"TagSet": TAGS}))
        aws.say(f"Made the bucket {bucket}." if state == "absent" else f"Finished setting up the bucket {bucket}, which an earlier run made and was stopped at.")


def ensure_shared(aws: Aws, account: str, region: str, state: str) -> tuple[str, str]:
    """What every floor in the account shares: the bucket, the one-copy setting, the role that pulls the image.
    Made only if absent. `state` is bucket_state's answer. -> (the one-copy setting's arn, the pulling role's arn)"""
    ensure_bucket(aws, account, region, state)
    scaling = [c for c in aws("apprunner", "list-auto-scaling-configurations", "--auto-scaling-configuration-name", ONE_COPY).get("AutoScalingConfigurationSummaryList") or []]
    if scaling:
        one = scaling[0]["AutoScalingConfigurationArn"]
    else:                                                # one copy, always: sign-ins live in its memory
        one = aws("apprunner", "create-auto-scaling-configuration", "--auto-scaling-configuration-name", ONE_COPY, "--max-concurrency", "200", "--min-size", "1", "--max-size", "1",
                  "--tags", json.dumps(TAGS))["AutoScalingConfiguration"]["AutoScalingConfigurationArn"]
    pull = aws("iam", "get-role", "--role-name", PULL_ROLE, missing=("NoSuchEntity",))
    if pull is None:
        pull = aws("iam", "create-role", "--role-name", PULL_ROLE, "--assume-role-policy-document",
                   json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "build.apprunner.amazonaws.com"}, "Action": "sts:AssumeRole"}]}))
        aws("iam", "attach-role-policy", "--role-name", PULL_ROLE, "--policy-arn", "arn:aws:iam::aws:policy/service-role/AWSAppRunnerServicePolicyForECRAccess")
    return one, pull["Role"]["Arn"]


def role_there(aws: Aws, name: str) -> dict | None:
    """The role of the floor's name, if there is one, and only if it can be the floor's: it allows nothing but what
    this tool gives it. It only asks, so it can be asked before anything is made."""
    role = PREFIX + name
    found = aws("iam", "get-role", "--role-name", role, missing=("NoSuchEntity",))
    if found is not None:
        inline = aws("iam", "list-role-policies", "--role-name", role).get("PolicyNames") or []
        attached = aws("iam", "list-attached-role-policies", "--role-name", role).get("AttachedPolicies") or []
        if attached or set(inline) - {FOLDER_LEAVE, SECRET_LEAVE, KEY_LEAVE}:
            raise Stop(f"There is already a role called {role} that allows other things. Nothing was changed: remove it, or choose another name for the floor.")
    return found


def tasks_only(found: dict, role: str) -> None:
    """Before a role is given leave to read a secret: nobody may take the role but App Runner's running containers.
    (The same who that reads the floor's folder: App Runner hands a secret to a container with the service's
    instance role.) A role this tool made is so; one that somebody has opened to others is not given the secret."""
    trust = (found.get("Role") or {}).get("AssumeRolePolicyDocument")
    if isinstance(trust, str):                           # IAM itself answers with it packed for a web address; the aws command unpacks it
        try:
            trust = json.loads(urllib.parse.unquote(trust))
        except ValueError:
            trust = None
    said = trust.get("Statement") if isinstance(trust, dict) else None
    said = [said] if isinstance(said, dict) else said
    def right(one) -> bool:
        return (isinstance(one, dict) and one.get("Effect") == "Allow" and one.get("Principal") in ({"Service": TASKS}, {"Service": [TASKS]})
                and one.get("Action") in ("sts:AssumeRole", ["sts:AssumeRole"]) and "NotPrincipal" not in one and "NotAction" not in one)
    if not isinstance(said, list) or not said or not all(right(one) for one in said):
        raise Stop(f"The role {role} can be taken by others than App Runner's running containers ({TASKS}), or does not say who may take it. "
                   "It is not given a secret to read. Nothing was changed: put its trust back as this tool makes it, or remove the role.")


def give_leave(aws: Aws, role: str, secrets: list[str]) -> None:
    """Leave to read exactly these secrets, as a policy of its own name: written whole each time, so what it said
    before is replaced, and removed whole by take_leave."""
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", SECRET_LEAVE, "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": secrets if len(secrets) > 1 else secrets[0]}]}))


def take_leave(aws: Aws, role: str) -> None:
    aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", SECRET_LEAVE, missing=("NoSuchEntity",))


def ensure_role(aws: Aws, name: str, account: str, secret=KEEP, key=KEEP, region: str | None = None) -> str:
    """The floor's own role: its own folder of the bucket, and nothing else but, when asked, one secret to read
    (`secret`: its ARN; None for no secret; KEEP to leave that leave as it is) and one key to lock and unlock
    sign-ins with (`key`, the same way)."""
    role, bucket = PREFIX + name, bucket_name(account)
    found = role_there(aws, name)
    if found is None:
        found = aws("iam", "create-role", "--role-name", role, "--description", f"The hosted factory floor {name}: its own folder of one bucket",
                    "--tags", json.dumps([*TAGS, *([{"Key": ORIGIN, "Value": region}] if region else [])]),
                    "--assume-role-policy-document", json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": TASKS}, "Action": "sts:AssumeRole",
                                                                                                           "Condition": {"StringEquals": {"aws:SourceAccount": account}}}]}))
    elif (secret is not KEEP and secret is not None) or (key is not KEEP and key is not None):
        tasks_only(found, role)
    # Its own folder, in a bucket of this account, and nothing else. (Not even listing: a first start with nothing
    # kept is told "refused" by S3 where it would be told "not there", and the app says so once and carries on.)
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", FOLDER_LEAVE, "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": f"arn:aws:s3:::{bucket}/{name}/*", "Condition": {"StringEquals": {"s3:ResourceAccount": account}}}]}))
    if secret is None:
        take_leave(aws, role)                            # a role left from an earlier floor of this name keeps no secret
    elif secret is not KEEP:
        give_leave(aws, role, [secret])
    if key is None:
        take_key_leave(aws, role)                        # nor leave for a key
    elif key is not KEEP:
        give_key_leave(aws, role, key)
    return found["Role"]["Arn"]


def records(aws: Aws, arn: str, host: str) -> list[dict]:
    """The DNS records the address needs: the name itself, and the ones that prove it for the certificate."""
    for _ in range(40):
        found = aws("apprunner", "describe-custom-domains", "--service-arn", arn)
        mine = next((d for d in found.get("CustomDomains") or [] if d.get("DomainName") == host), None)
        if mine and mine.get("CertificateValidationRecords"):
            return [{"Name": host + ".", "Type": "CNAME", "Value": found["DNSTarget"]}, *({"Name": r["Name"], "Type": r["Type"], "Value": r["Value"]} for r in mine["CertificateValidationRecords"])]
        aws.sleep(10)
    raise Stop("AWS has not yet said which DNS records the address needs. Run `create` again in a few minutes: it carries on from here.")


def in_zone(aws: Aws, zone: str, name: str) -> list[dict]:
    """The zone's records of exactly this name."""
    there = aws("route53", "list-resource-record-sets", "--hosted-zone-id", zone, "--start-record-name", name, "--max-items", "1").get("ResourceRecordSets") or []
    return [r for r in there if r["Name"].rstrip(".").lower() == name.rstrip(".").lower()]


def write_dns(aws: Aws, zone: str, wanted: list[dict]) -> None:
    """Add the records to a Route 53 zone. A name that is already there saying something else is never overwritten."""
    for record in wanted:
        same = in_zone(aws, zone, record["Name"])
        if same and not (same[0]["Type"] == record["Type"] and [v["Value"].rstrip(".") for v in same[0].get("ResourceRecords") or []] == [record["Value"].rstrip(".")]):
            raise Stop(f"The zone already has {record['Name']} saying something else. Nothing was written: remove it or choose another address.")
    aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Changes": [
        {"Action": "UPSERT", "ResourceRecordSet": {"Name": r["Name"], "Type": r["Type"], "TTL": 300, "ResourceRecords": [{"Value": r["Value"]}]}} for r in wanted]}))


def create(aws: Aws, name: str, repos: list[str], address: str, client: str, version: str, zone: str | None, decide: bool, secret: str | None = None, stay: bool = False,
           theme: str | None = None) -> int:
    host = ADDRESS.fullmatch(address).group(1)
    if theme:
        theme_fits(theme, version, name)
    account, region = aws.account(), aws.region()
    if not has_image(aws, version):
        raise Stop(f"There is no image for version {version} yet: make it with `image {version}`.")
    existing = next((f for f in floors(aws) if f["name"] == name), None)
    if existing and existing["projects"]:
        raise Stop(f"There is already a floor called {name}, at {existing['address']}, which serves the projects kept as records in its store. Nothing was changed: "
                   "this tool does not make or change a floor of that kind (hosting/aws_serverless.py makes one). Choose another name.")
    if existing and (existing["repos"], existing["address"]) != (repos, f"https://{host}"):
        raise Stop(f"There is already a floor called {name}, for {', '.join(existing['repos'])} at {existing['address']}. Choose another name"
                   + (f", or change its projects with `update {name} --repo …`." if existing["address"] == f"https://{host}" else "."))
    if existing:
        if secret:
            aws.say(f"{name} is already there, so --secret was not used: `update {name} --secret NAME` is what changes a floor that exists.")
        if stay:
            aws.say(f"{name} is already there, so --keep-sign-ins was not used: `update {name} --keep-sign-ins on` is what changes a floor that exists.")
        if theme and theme != existing["theme"]:
            aws.say(f"{name} is already there, so --theme was not used: `update {name} --theme {theme}` is what changes a floor that exists.")
        arn, decide, secret, stay = existing["arn"], existing["decide"], existing["secret"], bool(existing["key"])        # as it is: `update` is what changes a floor that exists
        ensure_role(aws, name, account)                          # its role's leave for its folder is brought to what this version gives; its leave for a secret is left as it is
        aws.say(f"{name} is already there: carrying on with its address.")
    else:
        # Everything that can be refused is asked first, and only asked: the secret not there or not this account's,
        # a role of the floor's name that allows other things (or, when it is to read a secret, that others may
        # take), a bucket of the shared name that is not this tool's, the address already in the zone. A refusal
        # then leaves nothing half made.
        if secret:
            secret = secret_there(aws, secret, account, region)
        role = role_there(aws, name)
        whose = role_elsewhere((role or {}).get("Role") or {}, region, datetime.datetime.now(datetime.timezone.utc))
        if role and whose:                               # one role name for every region: a floor of this name elsewhere would share it
            raise Stop(f"A role called {PREFIX + name} is there already: {whose}. IAM roles are the same in every region, so a floor of the same name here would share "
                       "that role, and taking either away would break the other. Nothing was made: choose another name, or make the floor in the region it belongs to.")
        if role and (secret or stay):
            tasks_only(role, PREFIX + name)
        key = key_there(aws, name, account, region) if stay else None      # a key of the floor's alias that is not the floor's stops it here
        unnamed = key_unnamed(aws, name, account, region) if stay and not key else None
        state = bucket_state(aws, account)
        if zone and in_zone(aws, zone, host):            # a new floor's address is a new name: one already there says something else
            raise Stop(f"The zone already has {host}. saying something else. Nothing was made: remove it or choose another address.")
        if stay:
            key = key or make_key(aws, name, unnamed)    # the first thing made. Stopped after it, the next run finds it: by its alias, or unnamed, by its tags
        role = ensure_role(aws, name, account, secret, key, region)   # the role and all its leave, before the bucket and the service: stopped here, there is a role that can do nothing yet, and the next run carries on
        one, pull = ensure_shared(aws, account, region, state)
        env = {"FACTORY_HOSTED": f"https://{host}", "FACTORY_SIGN_IN": client, "FACTORY_KEEP": f"s3://{bucket_name(account)}/{name}", "AWS_REGION": region,
               **({"FACTORY_DECIDE": "1"} if decide else {}), **({KEY_VAR: key} if key else {}), **({THEME_VAR: theme} if theme and theme != plain_theme(version) else {})}
        set_repos(env, repos)
        asked = ["apprunner", "create-service", "--service-name", PREFIX + name, "--tags", json.dumps(TAGS), "--auto-scaling-configuration-arn", one,
                 "--instance-configuration", json.dumps({"Cpu": "256", "Memory": "512", "InstanceRoleArn": role}),
                 "--health-check-configuration", json.dumps({"Protocol": "HTTP", "Path": "/healthz", "Interval": 10, "Timeout": 5, "HealthyThreshold": 1, "UnhealthyThreshold": 5}),
                 "--source-configuration", json.dumps({"AuthenticationConfiguration": {"AccessRoleArn": pull}, "AutoDeploymentsEnabled": False, "ImageRepository": {
                     "ImageIdentifier": f"{account}.dkr.ecr.{region}.amazonaws.com/{IMAGES}:{version}", "ImageRepositoryType": "ECR",
                     "ImageConfiguration": {"Port": "8080", "RuntimeEnvironmentVariables": env, **({"RuntimeEnvironmentSecrets": {SECRET_VAR: secret}} if secret else {})}}})]
        made = None
        for attempt in range(6):                         # a role just made takes a moment before App Runner may use it
            made = aws(*asked, missing=("InvalidRequestException",) if attempt < 5 else ())
            if made is not None:
                break
            aws.sleep(10)
        arn = made["Service"]["ServiceArn"]
        aws.say(f"Made the floor {name}. Waiting for it to start…")
        wait_running(aws, arn, name)
    domains = aws("apprunner", "describe-custom-domains", "--service-arn", arn).get("CustomDomains") or []
    if not any(d.get("DomainName") == host for d in domains):
        aws("apprunner", "associate-custom-domain", "--service-arn", arn, "--domain-name", host, "--no-enable-www-subdomain")
    wanted = records(aws, arn, host)
    if zone:
        write_dns(aws, zone, wanted)
        aws.say(f"Wrote {len(wanted)} DNS records. The address comes alive when AWS has issued its certificate, usually within ten minutes.")
    else:
        aws.say("Add these DNS records where the address's domain is kept:")
        for r in wanted:
            aws.say(f"  {r['Type']}  {r['Name']}  ->  {r['Value']}")
    aws.say(f"Then: install the GitHub App on {', '.join(repos)} (its page on GitHub, Install), open https://{host}/ and sign in."
            + (" Deciding is on." if decide else " It only looks: `update " + name + " --decide on` lets people decide from it."))
    aws.say(f"People sign in by one click: the GitHub App needs the callback URL https://{host}/signin/callback." if secret
            else f"People sign in by typing a code. `update {name} --secret NAME` turns on signing in by one click (docs/HOSTING.md says how).")
    aws.say("It keeps sign-ins: people stay signed in across a restart, for up to the week a sign-in lasts." if stay
            else f"A restart signs everybody out. `update {name} --keep-sign-ins on` has it keep people signed in (docs/HOSTING.md says what is then kept).")
    return 0


def is_ours(tags) -> bool:
    """Do these tags (as App Runner and IAM give them, Key and Value) carry this tool's own, project=factory?"""
    return any(isinstance(t, dict) and t.get("Key") == "project" and t.get("Value") == "factory" for t in tags or [])


def services_here(aws: Aws) -> list[dict]:
    """Every App Runner service in this region, as list-services sums each up."""
    found, token = [], None
    while True:
        page = aws("apprunner", "list-services", *(["--next-token", token] if token else []))
        found += page.get("ServiceSummaryList") or []
        token = page.get("NextToken")
        if not token:
            return found


def service_of(aws: Aws, name: str, listed: list[dict]) -> dict | None:
    """The App Runner service of the floor's name in this region as App Runner tells of it now, whoever made it; None
    when there is none (one App Runner calls DELETED is none). Only the name is looked at here: whose it is, is
    asked after."""
    arn = next((s["ServiceArn"] for s in listed if s.get("ServiceName") == PREFIX + name and s.get("Status") != "DELETED"), None)
    if arn is None:
        return None
    found = (aws("apprunner", "describe-service", "--service-arn", arn, missing=("ResourceNotFoundException",)) or {}).get("Service")
    return found if found and found.get("Status") != "DELETED" else None


def users_of(aws: Aws, role: str, listed: list[dict], but: str | None = None) -> list[str]:
    """The other services in this region that run with this role: each one is asked which role it runs with."""
    users = []
    for summary in listed:
        if summary.get("Status") == "DELETED" or summary.get("ServiceArn") == but:
            continue
        found = (aws("apprunner", "describe-service", "--service-arn", summary["ServiceArn"], missing=("ResourceNotFoundException",)) or {}).get("Service") or {}
        if ((found.get("InstanceConfiguration") or {}).get("InstanceRoleArn") or "").rsplit("/", 1)[-1] == role and found.get("Status") != "DELETED":
            users.append(found.get("ServiceName") or summary.get("ServiceName"))
    return users


def role_to_remove(aws: Aws, name: str) -> dict | None:
    """The floor's own role, if it is there: its policies (every one of them one that this tool writes), the region
    an earlier `delete` marked it with, and where and when IAM says it was last used. A role of the floor's name
    that is anything else stops everything, saying what was found: it is not this tool's to delete. It only asks."""
    role = PREFIX + name
    found = aws("iam", "get-role", "--role-name", role, missing=("NoSuchEntity",))
    if found is None:
        return None
    inline = aws("iam", "list-role-policies", "--role-name", role).get("PolicyNames") or []
    attached = aws("iam", "list-attached-role-policies", "--role-name", role).get("AttachedPolicies") or []
    told, wrong = found.get("Role") or {}, []
    if not is_ours(told.get("Tags")):
        wrong.append("it has no tag project=factory")
    if attached:
        wrong.append("it has policies attached that this tool never attaches (" + ", ".join(p.get("PolicyName") or p.get("PolicyArn") or "unnamed" for p in attached) + ")")
    extra = [p for p in inline if p not in (FOLDER_LEAVE, SECRET_LEAVE, KEY_LEAVE)]
    if extra:
        wrong.append("it has policies of its own that this tool does not write (" + ", ".join(extra) + ")")
    if told.get("PermissionsBoundary"):
        wrong.append("it has a permissions boundary (" + str(told["PermissionsBoundary"].get("PermissionsBoundaryArn") or "unnamed") + "), which this tool never sets")
    try:
        tasks_only(found, role)
    except Stop:
        wrong.append(f"others than App Runner's running containers ({TASKS}) may take it, or it does not say who may")
    if wrong:
        raise Stop(f"The role {role} is not as this tool makes a floor's role: " + "; ".join(wrong) + ". It is not this tool's to delete, so nothing was removed. "
                   "Look at it in the IAM console: take off what was added, or delete the role yourself, and run this again.")
    return {"inline": inline, "mark": tag_of(told, MARK), "last": told.get("RoleLastUsed") or {}, "told": told}


def tag_of(told: dict, key: str) -> str | None:
    return next((t.get("Value") for t in told.get("Tags") or [] if isinstance(t, dict) and t.get("Key") == key), None)


def within_recent(stamp, now: datetime.datetime) -> bool:
    """Is this date (as IAM writes one) within RECENT of now? A date that is missing or cannot be read counts as
    within: the safe answer."""
    try:
        when = datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        when = when if when.tzinfo else when.replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return True
    return now - when < RECENT


def use_unknown(told: dict) -> bool:
    """IAM has recorded no use of the role. With a role made within RECENT that says nothing: its use may not be
    recorded yet (`young`)."""
    return not (told.get("RoleLastUsed") or {}).get("LastUsedDate")


def young(told: dict, now: datetime.datetime) -> bool:
    """A role IAM has recorded no use of, made within RECENT (or whose making IAM does not date): it may be in use."""
    return use_unknown(told) and within_recent(told.get("CreateDate"), now)


def role_elsewhere(told: dict, region: str, now: datetime.datetime) -> str:
    """Why this role may be a floor's in another region than this one, in words; "" when nothing says so. A role
    made for a floor in another region (its ORIGIN tag), or last used in another: so. A role IAM has not yet
    recorded a use of, made lately, and not tagged as made for a floor here: it cannot be told apart from the role
    of a floor just made elsewhere, so that is said too."""
    origin, last = tag_of(told, ORIGIN), told.get("RoleLastUsed") or {}
    if origin and origin != region:
        return f"it was made for a floor in {origin}"
    if last.get("Region") and last["Region"] != region:
        return f"it was {when_used(last)}: most likely by a floor in that region"
    if origin != region and young(told, now):
        return (f"IAM has recorded no use of it yet, and it was made at {told.get('CreateDate') or 'a time IAM does not say'}, within the last {RECENT.days} days; IAM records a use "
                "hours late, and the role does not say which region it was made for, so it may be the role of a floor just made in another region")
    return ""


def when_used(last: dict) -> str:
    return f"last used in {last.get('Region') or 'a region IAM does not say'} at {last['LastUsedDate']}" if last.get("LastUsedDate") else "never used, as far as IAM says"


def used_lately(last: dict, now: datetime.datetime) -> bool:
    """Was the role used within RECENT? A date that cannot be read counts as lately: the safe answer."""
    return bool(last.get("LastUsedDate")) and within_recent(last["LastUsedDate"], now)


def says_the_same(there: dict, record: dict) -> bool:
    """Does a record set in the zone say exactly what App Runner said this record should: the same name and type, the
    one value, and nothing else (no alias, no routing of its own)?"""
    values = [v.get("Value", "").rstrip(".").lower() for v in there.get("ResourceRecords") or []]
    return (not set(there) - {"Name", "Type", "TTL", "ResourceRecords"} and there.get("Type") == record["Type"]
            and there["Name"].rstrip(".").lower() == record["Name"].rstrip(".").lower() and values == [record["Value"].rstrip(".").lower()])


def wait_settled(aws: Aws, arn: str, what: str, tries: int = 80) -> None:
    """Until App Runner is not in the middle of something with the service (it deletes nothing that is)."""
    for _ in range(tries):
        if aws("apprunner", "describe-service", "--service-arn", arn, "--query", "Service.Status", text=True, missing=("ResourceNotFoundException",)) != "OPERATION_IN_PROGRESS":
            return
        aws.sleep(15)
    raise Stop(f"{what}: App Runner is still busy with the service after {tries * 15 // 60} minutes, so it was not deleted. Run this again later: it carries on from here.")


def wait_gone(aws: Aws, arn: str, what: str, tries: int = 80) -> None:
    """Until App Runner has finished deleting the service: it is not there, or says DELETED."""
    for _ in range(tries):
        status = aws("apprunner", "describe-service", "--service-arn", arn, "--query", "Service.Status", text=True, missing=("ResourceNotFoundException",))
        if status in (None, "DELETED"):
            return
        if status != "OPERATION_IN_PROGRESS":
            raise Stop(f"{what}: App Runner did not delete the service: it is {status}. Its role was left. Look at the service in the App Runner console, then run this again.")
        aws.sleep(15)
    raise Stop(f"{what}: App Runner is still deleting the service after {tries * 15 // 60} minutes. Run this again later: it waits for that and finishes.")


def wait_unlinked(aws: Aws, arn: str, host: str, what: str, tries: int = 80) -> None:
    """Until App Runner no longer lists the address as the service's. It refuses to delete a service while one of
    its custom domains is still being unlinked ("custom domains with a status of deleting"), so that is waited for."""
    for _ in range(tries):
        found = aws("apprunner", "describe-custom-domains", "--service-arn", arn, missing=("ResourceNotFoundException", "InvalidStateException")) or {}
        if not any(str(d.get("DomainName") or "").lower() == host.lower() for d in found.get("CustomDomains") or []):
            return
        aws.sleep(15)
    raise Stop(f"{what}: App Runner is still unlinking the address {host} from the service after {tries * 15 // 60} minutes, so the service was not deleted. "
               "Run this again later: it waits for that and finishes.")


def delete(aws: Aws, name: str, zone: str | None, role_only: bool = False, now: datetime.datetime | None = None) -> int:
    """Take one floor away: the DNS records it wrote that still say what App Runner said for it, its address, its
    service and its role. Everything is asked first, and nothing is changed if anything is not as this tool leaves
    it. Each step can be run again: stopped anywhere, the next run finds what is left and finishes it. What was kept,
    what floors share, and what this tool never deletes are left, and said by name.

    ONE REGION. App Runner is of one region and IAM of none: the role `factory-floor-NAME` is found from every region,
    and may be the role of a floor of that name in another. So the role is deleted only when it is shown to be this
    region's floor's: its service is here (and no other service here runs with the role, and IAM does not say it was
    last used in another region), or an earlier run marked the role (MARK) before deleting its service in this very
    region. The mark is the tool's own record, written before the service is touched; App Runner's own list of
    deleted services is not relied on, since how long it shows one is not written down.
    And it is refused whenever the role may be another region's floor's as well (`role_elsewhere`): tagged for
    another region, last used in one, or not yet known to IAM to be used and made lately without this region's tag.
    `role_only`: a role with no floor here, deleted only if IAM says it was last used in this region and not within
    RECENT, or never used and made more than RECENT ago. A floor's running copy takes its role again about every hour, and IAM may report that some
    hours late; two days leaves room for both, so a role used in the last two days is taken to belong to a running
    floor."""
    account, region, role = aws.account(), aws.region(), PREFIX + name
    now = now or datetime.datetime.now(datetime.timezone.utc)
    aws.say(f"ACCOUNT {account}, REGION {region}. Only this region is looked at: a floor called {name} in any other region is not this one, and is not touched.")
    listed = services_here(aws)
    service, deleting, host, domain, wanted, secret, key_set = service_of(aws, name, listed), False, None, None, [], None, None
    if service is not None and role_only:
        raise Stop(f"There is a floor called {name} in {region}: --role-only is for a role with no floor. Nothing was removed: run this again without it to take the whole floor away.")
    if service is not None:
        arn, status = service["ServiceArn"], service.get("Status")
        if not is_ours(aws("apprunner", "list-tags-for-resource", "--resource-arn", arn).get("Tags")):
            raise Stop(f"There is a service called {role}, but this tool did not make it: it has no tag project=factory. It is not this tool's to delete. Nothing was removed.")
        runs_as = ((service.get("InstanceConfiguration") or {}).get("InstanceRoleArn") or "").rsplit("/", 1)[-1]
        if runs_as != role:
            raise Stop(f"The service {role} runs with the role {runs_as or '(none)'}, not the one this tool makes ({role}). Nothing was removed: look at it in the App Runner console.")
        if status == "OPERATION_IN_PROGRESS":            # the newest operation comes first
            last = (aws("apprunner", "list-operations", "--service-arn", arn, "--max-results", "1").get("OperationSummaryList") or [{}])[0]
            if last.get("Type") != "DELETE_SERVICE":
                raise Stop(f"{name} is in the middle of something else ({(last.get('Type') or 'App Runner does not say what').lower().replace('_', ' ')}). Nothing was removed: run this again when it is done (`list` shows it).")
            deleting = True
            aws.say(f"{name}: App Runner is deleting its service already. That is waited for, and the rest finished.")
        elif status in ("PAUSED", "CREATE_FAILED", "DELETE_FAILED"):
            aws.say(f"{name}: its service is {status.lower().replace('_', ' ')}. It is taken away all the same.")
        elif status != "RUNNING":
            raise Stop(f"{name}: its service is {status}, which this tool does not know what to do with. Nothing was removed: look at it in the App Runner console.")
        config = ((service.get("SourceConfiguration") or {}).get("ImageRepository") or {}).get("ImageConfiguration") or {}
        env = config.get("RuntimeEnvironmentVariables") or {}
        secret, key_set = (config.get("RuntimeEnvironmentSecrets") or {}).get(SECRET_VAR), env.get(KEY_VAR) or None
        hosted = env.get("FACTORY_HOSTED") or ""
        host = hosted[len("https://"):].rstrip("/") if hosted.startswith("https://") else None
        # What App Runner says the address needs, read now: once the service is gone nobody can say it.
        told = aws("apprunner", "describe-custom-domains", "--service-arn", arn, missing=("InvalidStateException",) if deleting else ()) or {}
        domains = told.get("CustomDomains") or []
        domain = next((d for d in domains if host and str(d.get("DomainName") or "").lower() == host.lower()), None)
        others = [d.get("DomainName") for d in domains if d is not domain]
        if (others or told.get("NextToken")) and not deleting:
            raise Stop(f"The service {role} also answers at an address this tool did not give it ({', '.join(others) or 'more than App Runner says at once'}). Deleting the service would take that away too. "
                       "Nothing was removed: unlink it in the App Runner console, then run this again.")
        if host and told.get("DNSTarget"):              # the address's own record points at the service, linked or not
            wanted.append({"Name": host + ".", "Type": "CNAME", "Value": told["DNSTarget"]})
        wanted += [{"Name": r["Name"], "Type": r["Type"], "Value": r["Value"]} for r in (domain or {}).get("CertificateValidationRecords") or []]
    held = role_to_remove(aws, name)
    if service is None and held is None:
        raise Stop(f"No such floor: {name}, in {region}. Nothing was removed.")
    if held is not None:
        users = users_of(aws, role, listed, but=service and service["ServiceArn"])
        if users:
            raise Stop(f"The role {role} is also what {', '.join(users)} runs with, here in {region}. Deleting it would break {'that' if len(users) == 1 else 'those'}. Nothing was removed.")
        last, told = held["last"], held["told"]
        elsewhere = role_elsewhere(told, region, now)
        hint = (last.get("Region") if last.get("Region") and last["Region"] != region else None) or (tag_of(told, ORIGIN) if tag_of(told, ORIGIN) not in (None, region) else None)
        find = (f"First find which region the floor called {name} runs in: `list`, with AWS_REGION set to each region you use"
                + (f" (start with AWS_REGION={hint})" if hint else "") + "; if it is in another, run `delete` there. "
                f"(Only if you know its floor is gone from every region: `delete {name} --role-only` removes the role alone, and refuses a role IAM says was used in the last "
                f"{RECENT.days} days or in another region, or has not yet recorded a use of.)")
        if service is None and held["mark"] == region and not elsewhere:
            aws.say(f"{name}: an earlier run here, in {region}, marked its role before deleting its service, and the service is gone. Finishing with the role.")
        elif service is None and role_only and not elsewhere:
            if young(told, now) or used_lately(last, now) or (last.get("LastUsedDate") and not last.get("Region")):
                raise Stop(f"The role {role} was {when_used(last)}" + (f", and made at {told.get('CreateDate') or 'a time IAM does not say'}" if use_unknown(told) else "") + ". "
                           + (f"That is within the last {RECENT.days} days, and IAM records a use hours late: a floor made lately may be running with it. " if young(told, now)
                              else "IAM does not say in which region, so it may be in use elsewhere. " if not last.get("Region")
                              else f"That is within the last {RECENT.days} days: a floor may still be running with it. ")
                           + f"--role-only removes only a role IAM says was last used in this region more than {RECENT.days} days ago, or never used and made more than "
                           f"{RECENT.days} days ago. Nothing was removed.")
        elif service is None:
            raise Stop(f"There is no App Runner service called {role} in {region} (account {account}). A role of that name is there (IAM is the same in every region): "
                       + (elsewhere or when_used(last)) + (f"; it is marked by a run that was deleting its service in {held['mark']}" if held["mark"] else "") + ". "
                       f"It is left alone, as it may be the role of a floor called {name} in another region. Nothing was removed. " + find)
        elif elsewhere:                                  # the service is here, and the role may be another region's floor's as well
            raise Stop(f"The role {role} is what the service here runs with, but {elsewhere}. IAM roles are the same in every region, so a floor called {name} there may be running "
                       f"with it too. Nothing was removed. " + (f"If that is the floor you mean, run this again with AWS_REGION={last['Region']}. " if last.get("Region") and last["Region"] != region else "")
                       + (f"If the role is new and only this floor's, run this again once IAM has recorded the floor's use of it (within hours of its starting), or after {RECENT.days} days."
                          if young(told, now) else ""))
    remove, left, absent = [], [], []
    for record in wanted if zone else []:
        same = in_zone(aws, zone, record["Name"])
        (absent if not same else remove if says_the_same(same[0], record) else left).append(same[0] if same else record)
    # With the address unlinked already (a run that was stopped), App Runner no longer says which records proved it:
    # what the zone still holds under the address is looked at, so that a word is said only of records really left.
    leftover = []
    if zone and host and domain is None:
        near = aws("route53", "list-resource-record-sets", "--hosted-zone-id", zone, "--start-record-name", host, "--max-items", "20").get("ResourceRecordSets") or []
        leftover = [r for r in near if r["Name"].rstrip(".").lower().endswith("." + host.lower()) and not any(says_the_same(r, w) for w in wanted)]
    alias = key_alias(name)
    meta = (aws("kms", "describe-key", "--key-id", alias, missing=("NotFoundException",)) or {}).get("KeyMetadata") or {}
    keys = list(dict.fromkeys(k for k in (meta.get("Arn"), key_set) if k))

    # Everything asked. From here on, changes: the DNS records first, so that no name of yours points at a service
    # that is going; then the address and the service; then the role, once nothing runs with it.
    done, marked, policies = [], [], []
    try:
        if service is not None and held is not None and held["mark"] != region:
            # The first change of all: the role is marked as this region's floor's, whose service is about to be
            # deleted. A run stopped once the service is gone finds the mark here and finishes; one elsewhere does not.
            aws("iam", "tag-role", "--role-name", role, "--tags", json.dumps([{"Key": MARK, "Value": region}]))
            marked.append(f"marked the role {role} with {MARK}={region}")
        if remove:
            aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Comment": f"Take the hosted factory floor {name} away",
                                                                                                             "Changes": [{"Action": "DELETE", "ResourceRecordSet": r} for r in remove]}))
            done.append(f"from the zone {zone}, the DNS record{'' if len(remove) == 1 else 's'} it wrote: {', '.join(r['Name'] + ' ' + r['Type'] for r in remove)}")
        if service is not None:
            arn = service["ServiceArn"]
            if not deleting:
                if domain is not None and str(domain.get("Status") or "").lower() != "deleting":
                    aws("apprunner", "disassociate-custom-domain", "--service-arn", arn, "--domain-name", domain["DomainName"])
                    done.append(f"its address, {host}, unlinked from the service")
                if domain is not None:                   # unlinked now, or by a run that was stopped: App Runner deletes no service while it is still unlinking one
                    aws.say(f"{name}: App Runner is unlinking {host}. Waiting for it to finish…")
                    wait_unlinked(aws, arn, host, name)
                wait_settled(aws, arn, name)
                aws("apprunner", "delete-service", "--service-arn", arn)
                aws.say(f"{name}: App Runner is deleting the service {role}. Waiting for it to finish…")
                aws.sleep(30)                            # App Runner says what it was for a moment before it begins
            wait_gone(aws, arn, name)
            done.append(f"the App Runner service {role}")
        if held is not None:
            for leave in held["inline"]:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", leave, missing=("NoSuchEntity",))
                policies.append(leave)
            aws("iam", "delete-role", "--role-name", role, missing=("NoSuchEntity",))
            done.append(f"the role {role}" + (f", and its policies ({', '.join(policies)})" if policies else ""))
    except Stop as e:
        if policies and not any(d.startswith(f"the role {role}") for d in done):
            done.append(f"the polic{'y' if len(policies) == 1 else 'ies'} {', '.join(policies)} of the role {role} (the role itself is still there)")
        if done or marked:                               # said exactly, before "run it again"
            raise Stop(f"{e}\nThis run had already {'; '.join(marked + ['removed ' + d for d in done])}. Nothing else was changed. Run this again, in {region}, to finish."
                       + (f"\nThe role {role} now carries the tag {MARK}={region}: it says that a delete of this floor's service here was begun, so that a later `delete {name}` here "
                          f"may finish by removing the role once the service is gone. If you keep the floor instead, take the mark off: "
                          f"aws iam untag-role --role-name {role} --tag-keys {MARK}" if held is not None and held["mark"] != region else "")) from None
        raise

    aws.say(f"Took the floor {name} away. Removed:")
    for line in done:
        aws.say("  " + line)
    if left:
        aws.say(f"Left in the zone {zone}, because {'it says' if len(left) == 1 else 'they say'} something other than what App Runner said for this floor, so {'it is' if len(left) == 1 else 'they are'} not taken to be this tool's:")
        for r in left:
            aws.say(f"  {r['Name']}  {r.get('Type')}  -> " + (", ".join(v.get("Value", "") for v in r.get("ResourceRecords") or []) or "an alias or routing of its own") + ". Remove it yourself if it is yours to remove.")
    if zone and absent and not remove and not left:
        aws.say(f"The zone {zone} had none of its DNS records any more.")
    if wanted and not zone:
        aws.say("No --zone was given, so no DNS record was touched. Where the address's domain is kept, remove these if they are there:")
        for r in wanted:
            aws.say(f"  {r['Type']}  {r['Name']}  ->  {r['Value']}")
    if zone and service is None:
        aws.say(f"The service was gone already, so App Runner can no longer say which DNS records were this floor's, and none was removed from the zone {zone}. "
                "Look there for the floor's address and the _… records beside it.")
    elif zone and host and domain is None and leftover:  # only when records that may be the floor's are really there: after a run that removed them, nothing is said
        aws.say(f"App Runner no longer said which records proved {host} for its certificate (the address was unlinked already)"
                + ("" if wanted else ", nor where the address pointed") + f", so these were not touched: {', '.join(r['Name'] + ' ' + r.get('Type', '') for r in leftover)}. "
                f"Remove any that were this floor's from the zone {zone} yourself.")
    bucket = bucket_name(account)
    aws.say("Left, on purpose:")
    aws.say(f"  its folder {name}/ of the bucket {bucket}: the history it kept, which somebody may want. A floor made again by this name takes it up. "
            f"To remove it: aws s3 rm s3://{bucket}/{name}/ --recursive (the bucket keeps old copies a fortnight more).")
    aws.say(f"  the bucket {bucket} itself, the images in the registry ({IMAGES}), the one-copy setting ({ONE_COPY}) and the role App Runner pulls images with ({PULL_ROLE}): every floor here shares them.")
    aws.say(f"  the secret {secret}, which the floor was handed: this tool never touches a secret. Delete it in Secrets Manager, and the client secret in the GitHub App's settings, if nothing else uses it."
            if secret else "  any secret in Secrets Manager: this tool never touches one.")
    for key in keys:
        aws.say(f"  the KMS key {key}" + (f" ({alias})" if key == meta.get("Arn") else "") + (": already marked to be deleted." if key == meta.get("Arn") and meta.get("KeyState") == "PendingDeletion" else
                ": it costs about a dollar a month for as long as it is there. This tool never deletes a key: a deleted key cannot be brought back, and nothing it locked (sign-ins kept in the folder) can then be opened. "
                f"If you want it gone: aws kms schedule-key-deletion --key-id {key} --pending-window-in-days 30" + (f" (and aws kms delete-alias --alias-name {alias})" if key == meta.get("Arn") else "")))
    aws.say("  at GitHub, the GitHub App and its callback address: this tool never touches them.")
    return 0


HOLD = {"pause": ("pause-service", "RUNNING", "PAUSED", "paused"), "resume": ("resume-service", "PAUSED", "RUNNING", "running")}      # what each asks, from what, to what


def hold(aws: Aws, name: str, how: str, tries: int = 80) -> int:
    """`pause` or `resume` one floor, and wait until App Runner says it is done. Only a service of the floor's name
    in this region that this tool made (tagged project=factory) and that is as the command needs it (running, to be
    paused; paused, to be resumed). One that is so already is left alone, and said. Nothing else is touched: not its
    address, its records, its role or what it kept."""
    ask, before, after, word = HOLD[how]
    account, region = aws.account(), aws.region()
    service = service_of(aws, name, services_here(aws))
    if service is None:
        raise Stop(f"There is no floor called {name} in {region} (account {account}). Nothing was changed.")
    arn, status = service["ServiceArn"], service.get("Status")
    if not is_ours(aws("apprunner", "list-tags-for-resource", "--resource-arn", arn).get("Tags")):
        raise Stop(f"There is a service called {PREFIX + name}, but this tool did not make it: it has no tag project=factory. Nothing was changed.")
    if status == after:
        aws.say(f"{name} is {word} already. Nothing was changed.")
        return 0
    if status != before:
        raise Stop(f"{name}: its service is {status}, not {before.lower()}, so it cannot be {'paused' if how == 'pause' else 'resumed'} now. Nothing was changed: run this again when it is "
                   f"(`list` shows it).")
    aws("apprunner", ask, "--service-arn", arn)
    aws.say(f"{name}: App Runner is {'pausing' if how == 'pause' else 'resuming'} the service {PREFIX + name}. Waiting for it to finish…")
    aws.sleep(15)                                        # App Runner says what it was for a moment before it begins
    for _ in range(tries):
        now = aws("apprunner", "describe-service", "--service-arn", arn, "--query", "Service.Status", text=True)
        if now == after:
            break
        if now != "OPERATION_IN_PROGRESS":
            raise Stop(f"{name}: App Runner did not {how} the service: it is {now}. Look at it in the App Runner console.")
        aws.sleep(15)
    else:
        raise Stop(f"{name}: App Runner is still {'pausing' if how == 'pause' else 'resuming'} the service after {tries * 15 // 60} minutes. `list` shows when it is done.")
    if how == "pause":
        aws.say(f"{name} is paused: it answers nobody and writes nothing, and its service, address and settings are kept. `resume {name}` starts it again, afresh: "
                "it reads the kept history again, and people sign in again unless it keeps sign-ins.")
    else:
        aws.say(f"{name} is running again, started afresh: it has read the kept history as it now is.")
    return 0


class Held:
    """AWS, for `pause --plan` and `resume --plan`: nothing is asked of anybody. Every command is printed, in order,
    and answered as for a floor of ours that is as the command needs it."""
    ACCOUNT = "000000000000"

    def __init__(self, say, region: str, name: str, how: str):
        self.say, self.name, self.n, self.changed = say, name, 0, False
        self.arn, (self.ask, self.before, self.after, _) = f"arn:aws:apprunner:{region}:{self.ACCOUNT}:service/{PREFIX}{name}/SERVICE-ID", HOLD[how]

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        args = list(cmd[1:-2] if cmd[-2:-1] == ["--output"] else cmd[1:])
        what = " ".join(args[:2])
        if what == "configure get":
            return Ran("")
        self.n += 1
        self.say(f"{self.n:>3}. aws {shlex.join(args)}")
        if what == "sts get-caller-identity":
            return Ran(self.ACCOUNT)
        if what == "apprunner list-services":
            return Ran({"ServiceSummaryList": [{"ServiceName": PREFIX + self.name, "ServiceArn": self.arn, "Status": self.before}]})
        if what == "apprunner list-tags-for-resource":
            return Ran({"Tags": TAGS})
        if what == "apprunner describe-service" and self.changed:
            self.say("     (a real run asks this again every 15 seconds, for up to 20 minutes, until App Runner has finished)")
            return Ran(self.after)
        if what == "apprunner describe-service":
            return Ran({"Service": {"ServiceName": PREFIX + self.name, "ServiceArn": self.arn, "Status": self.before}})
        self.changed = True
        return Ran({})


class Ran:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out if isinstance(out, str) else json.dumps(out), code, err


class Pretend:
    """AWS, for `delete --plan`: nothing is asked of anybody. Every command `delete` would send is printed, in order,
    and answered as an account would answer in which the floor is as `create` leaves it (with its DNS records in the
    zone, when one is given; without a secret or a key of its own). What only AWS can say is written as a stand-in:
    the account as twelve noughts, the service, the address and its records as words in capitals."""
    ACCOUNT = "000000000000"

    def __init__(self, say, region: str, name: str):
        self.say, self.region, self.name, self.n, self.made = say, region, name, 0, set()
        self.arn = f"arn:aws:apprunner:{region}:{self.ACCOUNT}:service/{PREFIX}{name}/SERVICE-ID"
        self.target, self.host = f"SERVICE-ID.{region}.awsapprunner.com", "ADDRESS"
        self.check = {"Name": "_VALIDATION.ADDRESS.", "Type": "CNAME", "Value": "_VALIDATION.acm-validations.aws."}

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        args = list(cmd[1:-2] if cmd[-2:-1] == ["--output"] else cmd[1:])      # without `aws` and the trailing --output
        what = " ".join(args[:2])
        if what == "configure get":
            return Ran("")
        self.n += 1
        self.say(f"{self.n:>3}. aws {shlex.join(args)}")
        arg = lambda flag: args[args.index(flag) + 1]    # noqa: E731
        role, gone = PREFIX + self.name, "apprunner delete-service" in self.made
        if what == "sts get-caller-identity":
            return Ran(self.ACCOUNT)
        if what == "apprunner list-services":
            return Ran({"ServiceSummaryList": [{"ServiceName": role, "ServiceArn": self.arn, "Status": "RUNNING"}]})
        if what == "apprunner describe-service" and gone:
            self.say("     (a real run asks this again every 15 seconds, for up to 20 minutes, until App Runner has finished deleting the service)")
        if what == "apprunner describe-service" and not gone:
            return Ran("RUNNING") if "--query" in args else Ran({"Service": {"ServiceName": role, "ServiceArn": self.arn, "Status": "RUNNING",
                                                                            "InstanceConfiguration": {"InstanceRoleArn": f"arn:aws:iam::{self.ACCOUNT}:role/{role}"},
                                                                            "SourceConfiguration": {"ImageRepository": {"ImageConfiguration": {"RuntimeEnvironmentVariables": {"FACTORY_HOSTED": "https://" + self.host}}}}}})
        if what == "apprunner list-tags-for-resource":
            return Ran({"Tags": TAGS})
        if what == "apprunner describe-custom-domains" and "apprunner disassociate-custom-domain" in self.made:
            self.say("     (a real run asks this again every 15 seconds, for up to 20 minutes, until App Runner has finished unlinking the address)")
            return Ran({"DNSTarget": self.target, "CustomDomains": []})
        if what == "apprunner describe-custom-domains":
            return Ran({"DNSTarget": self.target, "CustomDomains": [{"DomainName": self.host, "Status": "active", "CertificateValidationRecords": [self.check]}]})
        if what == "route53 list-resource-record-sets":
            said = next((r for r in ({"Name": self.host + ".", "Type": "CNAME", "Value": self.target}, self.check) if r["Name"] == arg("--start-record-name")), None)
            return Ran({"ResourceRecordSets": [{"Name": said["Name"], "Type": said["Type"], "TTL": 300, "ResourceRecords": [{"Value": said["Value"]}]}] if said else []})
        if what == "iam get-role":
            return Ran({"Role": {"Arn": f"arn:aws:iam::{self.ACCOUNT}:role/{role}", "Tags": [*TAGS, {"Key": ORIGIN, "Value": self.region}], "RoleLastUsed": {"Region": self.region, "LastUsedDate": "LAST-USED"},
                                 "AssumeRolePolicyDocument": {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": TASKS}, "Action": "sts:AssumeRole"}]}}})
        if what == "iam list-role-policies":
            return Ran({"PolicyNames": [FOLDER_LEAVE]})
        if what == "iam list-attached-role-policies":
            return Ran({"AttachedPolicies": []})
        if args[1].startswith(("describe-", "get-", "list-")):      # asked, and not there: in every word AWS says that with
            return Ran(code=254, err="(--plan) ResourceNotFoundException NotFoundException NoSuchEntity")
        self.made.add(what)
        return Ran({})


def image(aws: Aws, version: str, run=subprocess.run, file: str = "hosting/Dockerfile", suffix: str = "", platform: str = "linux/amd64") -> int:
    """Build hosting/Dockerfile at this checkout and push it, named by the version. Never over an image already there.
    (`file`, `suffix`, `platform`: another Dockerfile of the same commit, pushed to the same repository under the
    version with `suffix` after it, built for another kind of machine: hosting/aws_serverless.py's, for AWS Lambda.)"""
    account, region = aws.account(), aws.region()
    if has_image(aws, version + suffix):
        aws.say(f"There is already an image for {version + suffix}: left alone.")
        return 0
    # The image is named by the version for good (the registry does not let a name be reused), so it must be that
    # version: the commit checked out is the very one tagged v<version>. The tag is the number, and the image is told it
    # (factory/__init__.py). A release up to v0.160.48 says its number itself, and that must be the same. It is built from that commit as git has it, not from the files lying here: nothing uncommitted
    # or ignored by git can be in it, and the commit's own .dockerignore is the one used.
    told = run(["git", "show", "HEAD:factory/__init__.py"], capture_output=True, text=True)
    ours = told.returncode == 0 and "__version__ = " in (told.stdout or "")
    said = re.search(r'__version__ = "([^"]+)"', told.stdout) if ours else None
    if not ours or said and said.group(1) != version or not VERSION.fullmatch(version):
        raise Stop(f"This checkout is {'version ' + said.group(1) if said else 'not a release' if ours else 'not a checkout of Open Factory Floor'}, not {version}. Run `image` at the top of a checkout of the version you name.")
    tagged = run(["git", "tag", "--points-at", "HEAD"], capture_output=True, text=True)
    if tagged.returncode != 0 or "v" + version not in (tagged.stdout or "").split():
        raise Stop(f"The commit checked out is not the one tagged v{version}: the image would not be the version it is named for. Check out v{version} (or tag the release first).")
    # git packs only the directory it is run in, and the build needs the whole commit (hosting/Dockerfile is named
    # from the top): so it is packed at the top of the checkout, whichever directory this was run from.
    top = run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True)
    if top.returncode != 0 or not (top.stdout or "").strip():
        raise Stop("git could not say where the top of this checkout is. Run `image` at the top of a checkout of the version you name.")
    packed = run(["git", "archive", "--format=tar", "HEAD"], capture_output=True, cwd=top.stdout.strip())
    if packed.returncode != 0 or not packed.stdout:
        raise Stop("git could not hand over the commit to build from.")
    # The main line up to this commit, for the floor's Request page: the builder versions it knows, so that nobody has to
    # tell it of each new one (factory/intake.py, MAIN_LINE). A shallow checkout would leave the older ones out.
    shallow = run(["git", "rev-parse", "--is-shallow-repository"], capture_output=True, text=True)
    line = run(["git", "rev-list", "--first-parent", "HEAD"], capture_output=True, text=True)
    if line.returncode != 0 or (shallow.stdout or "").strip() == "true":
        raise Stop("This checkout does not hold the whole history, which the floor needs to know the builder's versions. Run `git fetch --unshallow`, then `image` again.")
    known = ["--build-arg", "MAIN_LINE=" + " ".join(line.stdout.split())] if (line.stdout or "").strip() else []
    known += ["--build-arg", "VERSION=" + version]
    if aws("ecr", "describe-repositories", "--repository-names", IMAGES, missing=("RepositoryNotFoundException",)) is None:
        aws("ecr", "create-repository", "--repository-name", IMAGES, "--image-scanning-configuration", "scanOnPush=true", "--image-tag-mutability", "IMMUTABLE", "--tags", json.dumps(TAGS))
    registry = f"{account}.dkr.ecr.{region}.amazonaws.com"
    password = aws("ecr", "get-login-password", text=True)       # handed straight to docker, never shown
    if run(["docker", "login", "--username", "AWS", "--password-stdin", registry], input=password, capture_output=True, text=True).returncode != 0:
        raise Stop("docker could not sign in to the registry. Is docker running?")
    tag = f"{registry}/{IMAGES}:{version + suffix}"
    built = run(["docker", "buildx", "build", "--platform", platform, "--provenance=false", "--sbom=false", "-f", file, "-t", tag, *known, "--load", "-"], input=packed.stdout, capture_output=True)
    if built.returncode != 0:
        why = built.stderr.decode("utf-8", "replace") if isinstance(built.stderr, bytes) else str(built.stderr or "")
        raise Stop("The image could not be built: " + (why.strip().splitlines() or ["no reason given"])[-1])
    run(["docker", "push", tag], capture_output=True, text=True)      # docker can report a failure on a wrapper it adds though the image landed: ask the registry
    if not has_image(aws, version + suffix):
        raise Stop(f"The image for {version + suffix} did not reach the registry.")
    aws.say(f"Pushed the image for {version + suffix}.")
    return 0


def show(aws: Aws) -> int:
    there = floors(aws)
    if not there:
        aws.say("No floors here yet.")
    for f in there:
        aws.say(f"{f['name']:<16} {f['version']:<9} {f['status'].lower():<22} {'decides' if f['decide'] else 'looks  '}  {'click' if f['secret'] else 'code '}  {'kept' if f['key'] else '-   '}  {f['address']}  ({'the projects kept as records in its store' if f['projects'] else shown(f['repos'])})")
    return 0


def shown(repos: list[str], room: int = 60) -> str:
    """A floor's projects for one line of `list`: all of them, or the first and how many more when they would not fit."""
    whole = ", ".join(repos)
    return whole if len(whole) <= room or len(repos) < 2 else f"{repos[0]} +{len(repos) - 1} more"


def main(argv: list[str] | None = None, aws: Aws | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hosted factory floors on AWS App Runner: list them, make one, update them, pause and resume one, take one away.")
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("list", help="the floors in this account and region")
    one = sub.add_parser("image", help="build and push the container for a version (run at a checkout of that version)")
    one.add_argument("version")
    new = sub.add_parser("create", help="make a floor, or carry on making one")
    new.add_argument("name", help="short name for the floor: lower-case letters, digits, dashes")
    new.add_argument("--repo", required=True, action="append", help="OWNER/REPO; give it again for each further project the floor serves")
    new.add_argument("--address", required=True, help="https://NAME people will use")
    new.add_argument("--client-id", required=True, help="the GitHub App's public client id")
    new.add_argument("--version", required=True)
    new.add_argument("--zone", default="", help="a Route 53 hosted zone id to write the DNS records to (otherwise they are printed)")
    new.add_argument("--decide", action="store_true", help="let people decide from the floor")
    new.add_argument("--secret", default="", help="the name or ARN of the Secrets Manager secret holding the GitHub App's client secret: turns on signing in by one click")
    new.add_argument("--keep-sign-ins", choices=("on", "off"), default="off", help="on: people stay signed in across a restart. The floor is given a KMS key of its own to lock what it keeps")
    new.add_argument("--theme", help="the floor's own theme, its colours and fonts (default: transit from 0.103.1, classic before). Each person may still choose another for themselves")
    up = sub.add_parser("update", help="change floors' version, whether one lets people decide, one's projects, or its secret")
    up.add_argument("names", nargs="*")
    up.add_argument("--all", action="store_true")
    up.add_argument("--version")
    up.add_argument("--decide", choices=("on", "off"))
    up.add_argument("--repo", action="append", help="OWNER/REPO; the floor's projects become exactly the ones given")
    up.add_argument("--secret", help="the name or ARN of a Secrets Manager secret, or `none` to take it away")
    up.add_argument("--keep-sign-ins", choices=("on", "off"), help="whether people stay signed in across a restart, for floors you name")
    up.add_argument("--theme", help="the floor's own theme: its colours and fonts, for everybody who has not chosen another for themselves")
    gone = sub.add_parser("delete", help="take one floor away: its DNS records, its address, its service and its role. What was kept, and what floors share, is left")
    gone.add_argument("name")
    gone.add_argument("--zone", default="", help="the Route 53 hosted zone id its DNS records were written to: those that still say what App Runner said for this floor are removed")
    gone.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing: print every aws command `delete` would send, in order")
    gone.add_argument("--role-only", action="store_true", help="remove only the role factory-floor-NAME, when no floor here has it: refused if it was used in the last two days or from another region")
    for how, words in (("pause", "stop a floor's service and keep everything of it (it answers nobody and writes nothing), and wait until it is paused"),
                       ("resume", "start a paused floor again, afresh, and wait until it runs")):
        held = sub.add_parser(how, help=words)
        held.add_argument("name")
        held.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing: print every aws command it would send, in order")
    args = parser.parse_args(argv)
    aws = aws or Aws()
    try:
        if getattr(args, "version", None) and not VERSION.fullmatch(args.version):
            raise Stop("A version looks like 0.57.0.")
        if args.what == "delete":
            if not NAME.fullmatch(args.name):
                raise Stop("A floor's name is lower-case letters, digits and dashes, starting with a letter.")
            if args.zone and not ZONE.fullmatch(args.zone):
                raise Stop("--zone is a Route 53 hosted zone id, such as Z0123456789ABCDEFGHIJ.")
            if args.plan:
                region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
                if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", region):
                    raise Stop("--plan asks AWS nothing, so it cannot ask your profile which region: set AWS_REGION.")
                say = aws.say
                say(f"REGION {region} (from AWS_REGION). What `delete {args.name}` would send there, in order, for a floor as `create` leaves it. NOTHING IS ASKED OF AWS AND NOTHING IS CHANGED.")
                say(f"The account is written {Pretend.ACCOUNT}, the service SERVICE-ID, the address ADDRESS and its record for the certificate _VALIDATION. A real run asks the first of these "
                    "for real, and stops, changing nothing, if anything is not as this tool leaves it.")
                aws = Aws(run=Pretend(say, region, args.name), say=lambda text: say("     (it would say: " + text.replace("\n", " ") + ")"), sleep=lambda seconds: None)
            return delete(aws, args.name, args.zone or None, args.role_only)
        if args.what in HOLD:
            if not NAME.fullmatch(args.name):
                raise Stop("A floor's name is lower-case letters, digits and dashes, starting with a letter.")
            if args.plan:
                region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
                if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", region):
                    raise Stop("--plan asks AWS nothing, so it cannot ask your profile which region: set AWS_REGION.")
                say = aws.say
                say(f"REGION {region} (from AWS_REGION). What `{args.what} {args.name}` would send there, in order. NOTHING IS ASKED OF AWS AND NOTHING IS CHANGED.")
                aws = Aws(run=Held(say, region, args.name, args.what), say=lambda text: say("     (it would say: " + text.replace("\n", " ") + ")"), sleep=lambda seconds: None)
            return hold(aws, args.name, args.what)
        if args.what == "list":
            return show(aws)
        if args.what == "image":
            return image(aws, args.version)
        if args.what == "update":
            if args.all and args.names:
                raise Stop("Name floors, or give --all: not both.")
            return update(aws, args.names, args.all, args.version, None if args.decide is None else args.decide == "on", checked_repos(args.repo) if args.repo else None,
                          KEEP if args.secret is None else None if args.secret == "none" else args.secret, None if args.keep_sign_ins is None else args.keep_sign_ins == "on",
                          KEEP if args.theme is None else checked_theme(args.theme))
        for value, rule, words in ((args.name, NAME, "A floor's name is lower-case letters, digits and dashes, starting with a letter."),
                                   (args.address, ADDRESS, "--address is the https address people will use, such as https://shop.floor.example.com, with nothing after the name."),
                                   (args.client_id, CLIENT, "--client-id is the GitHub App's public client id (it starts with Iv), not a secret."),
                                   (args.zone or "ZZZZZZZZ", ZONE, "--zone is a Route 53 hosted zone id, such as Z0123456789ABCDEFGHIJ.")):
            if not rule.fullmatch(value):
                raise Stop(words)
        return create(aws, args.name, checked_repos(args.repo), args.address, args.client_id, args.version, args.zone or None, args.decide, None if args.secret in ("", "none") else args.secret, args.keep_sign_ins == "on",
                      checked_theme(args.theme) if args.theme else None)
    except Stop as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
