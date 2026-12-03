#!/usr/bin/env python3
"""Hosted factory floors on AWS Lambda: set up, updated and taken away the same way every time. docs/SERVERLESS.md.

One floor is one function running the Open Factory Floor app (factory/on_lambda.py) at a public address of its own (a Lambda
FUNCTION URL). It runs while somebody is asking and costs nothing while nobody is. Everything it must remember is
outside it: a DynamoDB table of its own, its own folder of the kept bucket, and a KMS key that locks every token
in the table. hosting/aws_floor.py is the same thing for a floor that is always on (App Runner); this reuses its
bucket, its keys, its images and its rules.

    python3 hosting/aws_serverless.py image 0.74.0
    python3 hosting/aws_serverless.py create shop --repo OWNER/REPO [--repo …] --client-id Iv23... --version 0.74.0 \\
                                                  [--decide] [--secret NAME] [--own-key] [--plan]
    python3 hosting/aws_serverless.py update [shop …|--all] [--version 0.75.0] [--decide on|off] [--repo …] [--secret NAME|none]
    python3 hosting/aws_serverless.py update shop --shared-key | --own-key
    python3 hosting/aws_serverless.py list
    python3 hosting/aws_serverless.py cost shop [--days 7]
    python3 hosting/aws_serverless.py delete shop

It drives the `aws` command you are already signed in with (AWS_PROFILE and AWS_REGION choose the account and the
region), and `docker` for `image`. It holds no secret and makes none. Everything it makes is named
`factory-floor-…` and tagged project=factory, and it changes or removes nothing that is not.

ONE KEY FOR EVERY FLOOR. A KMS key costs about a dollar a month, which is nearly all a quiet floor costs. So the
floors in an account and region share one (`alias/factory-floors-sign-ins`), made by the first floor that needs
it and found by every later one, unless a floor is made with `--own-key`. What keeps floors apart is each role's
leave: it may lock and unlock with the key ONLY for words that name its own floor's address
(`kms:EncryptionContext:server`), and the app sends its own address with everything it locks or unlocks. So one
floor's role cannot have KMS open what another floor locked, nor lock anything another would open.
`update NAME --shared-key` moves a floor that has a key of its own to the shared one, and `--own-key` the other
way; everybody on that floor signs in again, once. No key is ever deleted by this tool.

`create NAME` asks everything that can be refused before it makes anything, then makes, in this order and each
only if it is not there already: the KMS key, the kept bucket, the table, the log group, the role and its leave,
the function, its limit on copies, its address, the role's leave to use the key for that address, and last of
all the leave for anybody to call that address. Stopped anywhere, it carries on when run again.
`create … --plan` asks AWS nothing and makes nothing: it prints every `aws` command a first `create` would run,
in order.

`--secret` names a secret that is already in AWS Secrets Manager (the GitHub App's client secret, for signing in
by one click). This tool never reads it: it asks only whether it is there, tells the function its name
(FACTORY_SIGN_IN_SECRET_FROM), and gives the function's role leave to read that one secret. The function reads it
itself as it starts (factory/secret.py).

`delete NAME` removes the function, its address and its role. It leaves the table, the folder of the bucket, the
key (its own, or the shared one, even when no floor is left that uses it) and the log group, and says so: they
hold what was kept, and a key cannot be brought back.

`cost NAME` reads the function's own figures from CloudWatch and prints what they come to at list prices.
"""
from __future__ import annotations

import argparse
import datetime
import importlib.util
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import urllib.parse

_spec = importlib.util.spec_from_file_location("aws_floor", pathlib.Path(__file__).with_name("aws_floor.py"))
floor = importlib.util.module_from_spec(_spec)           # the always-on floors' tool, beside this one: its bucket, keys, images and rules are used, not copied
_spec.loader.exec_module(floor)

Stop, KEEP, PREFIX, TAGS = floor.Stop, floor.KEEP, floor.PREFIX, floor.TAGS
LAMBDA = "lambda.amazonaws.com"                  # who may take a floor's role: Lambda, running this account's functions, nobody else
SUFFIX, DOCKERFILE, PLATFORM, ARCH = "-lambda", "hosting/lambda.Dockerfile", "linux/arm64", "arm64"      # arm64: a fifth cheaper a second than x86, and nothing here needs x86
NO_DIGEST = "sha256:" + "0" * 64                 # what hosting/lambda.Dockerfile names its base image by until somebody has put the real digest there
MEMORY = 256                                     # MB. A request is mostly waiting (for the table, for GitHub), and waiting costs memory times time: so as little as runs
                                                 # it well. The function's own log says whether it is enough (docs/SERVERLESS.md): `--memory` gives more
TIMEOUT = 300                                    # seconds one run may take: a reading or a cost report of a busy project, done by a run of its own (factory/on_lambda.py)
COPIES = 5                                       # copies that may run at once. A flood of requests cannot run up a bill, or ask more of GitHub than five copies can
LOG_DAYS = 14
EVENT_AGE = 60                                   # seconds Lambda keeps a jobs event it could not hand over at once (every copy busy): the page asks again anyway
SECRET_FROM = "FACTORY_SIGN_IN_SECRET_FROM"
TABLE_LEAVE, JOBS_LEAVE, LOG_LEAVE = "share-own-table", "run-own-jobs", "write-own-log"
LEAVES = (floor.FOLDER_LEAVE, TABLE_LEAVE, floor.KEY_LEAVE, floor.SECRET_LEAVE, JOBS_LEAVE, LOG_LEAVE)      # every policy a floor's role may carry, by name
# The two leaves that make a function URL public. The one an older `aws` command does not know how to write
# (`--invoked-via-function-url`) is given FIRST: by itself it opens nothing, so a command that fails on it leaves the
# floor closed. `lambda:InvokeFunction` is never given to everybody without that condition, by any road.
PUBLIC = (("FunctionURLAllowInvokeAction", ("--action", "lambda:InvokeFunction", "--principal", "*", "--invoked-via-function-url")),
          ("FunctionURLAllowPublicAccess", ("--action", "lambda:InvokeFunctionUrl", "--principal", "*", "--function-url-auth-type", "NONE")))
CLI_NEEDS = (2, 43, 0)                           # the `aws` command that knows `--invoked-via-function-url`: 2.43 or so. An older one answers "Unknown options"
CLI_ASK = "--version"                            # the one thing asked of the `aws` command itself, and not of AWS: which version it is
# The one key the floors of an account and region share, unless a floor is made with a key of its own: found by this
# alias, and made with these tags (which find it again when a run was stopped before it was named).
SHARED_ALIAS = "alias/factory-floors-sign-ins"
SHARED_TAGS = [*({"TagKey": t["Key"], "TagValue": t["Value"]} for t in TAGS), {"TagKey": "purpose", "TagValue": "sign-ins"}, {"TagKey": "shared", "TagValue": "floors"}]
SHARED_WHOSE = "the key that floors here share for sign-ins"
# EVERYTHING this tool ever asks of AWS, service by service. A command that is not here is refused by the tool's own
# hand before it is run (`Aws`), whatever is written further down. It cannot run a function, read or scan a table,
# read a log, fetch an object, read a secret's value, lock or unlock with a key, attach a policy, or ask anything
# of a service that is not named. (Beside these it asks the `aws` command which version it is, CLI_ASK: once, as
# `create` begins, and of nobody but the command itself.)
ASKS = {
    "sts": ("get-caller-identity",),
    "ecr": ("describe-images", "describe-repositories", "create-repository", "get-login-password"),
    "s3api": floor.ASKS["s3api"],                    # the kept bucket: is it there, whose is it, and its settings as it is made. Never an object
    "secretsmanager": ("describe-secret",),          # whether a secret is there. Never its value
    "kms": floor.KEY_ASKS,                           # find, make and name a key. Never lock, unlock, change or delete
    "lambda": ("list-functions", "get-function", "get-function-configuration", "get-function-url-config", "get-policy", "create-function", "update-function-code",
               "update-function-configuration", "put-function-concurrency", "put-function-event-invoke-config", "create-function-url-config", "add-permission",
               "delete-function-url-config", "delete-function"),
    "dynamodb": ("describe-table", "list-tags-of-resource", "describe-time-to-live", "create-table", "update-time-to-live"),
    "iam": ("get-role", "list-role-policies", "list-attached-role-policies", "create-role", "put-role-policy", "update-assume-role-policy", "delete-role-policy", "delete-role"),
    "logs": ("describe-log-groups", "list-tags-for-resource", "create-log-group", "put-retention-policy"),
    "cloudwatch": ("get-metric-statistics",),
}
# The function's settings this tool gives, reads and sends back. Of any other it keeps the name alone, never the value.
SETTINGS = ("FACTORY_HOSTED", "FACTORY_SIGN_IN", "GITHUB_REPOSITORY", "GITHUB_REPOSITORIES", "FACTORY_DECIDE", "FACTORY_LET_IN", "FACTORY_KEEP", floor.KEY_VAR, "FACTORY_STORE", "FACTORY_SIGN_IN_SECRET_FROM")

# LIST PRICES, in US dollars, for `cost`. From AWS's public price lists for US East (N. Virginia) as remembered in
# December 2026, and NOT checked against them since: check each at https://aws.amazon.com/lambda/pricing/,
# /dynamodb/pricing/on-demand/, /cloudwatch/pricing/ and /kms/pricing/ for your region, and give your own with the
# flags. They are list prices and not a bill: no free allowance, discount or tax is in them.
PRICES = {
    "request": 0.20 / 1_000_000,                 # Lambda: one request
    "gb_second": 0.0000133334,                   # Lambda: one second of one GB of memory, on arm64 (x86: 0.0000166667)
    "read": 0.125 / 1_000_000,                   # DynamoDB on demand: one read unit (a consistent read of up to 4 kB)
    "write": 0.625 / 1_000_000,                  # DynamoDB on demand: one write unit (a write of up to 1 kB)
    "log_gb": 0.50,                              # CloudWatch Logs: one GB taken in
    "key_month": 1.00,                           # KMS: one key of your own, a month
}


class NotOurs(Stop):
    """Something of a floor's name is there, and this tool did not make it."""


class Aws(floor.Aws):
    """The `aws` command, as aws_floor.Aws has it, held to this tool's own list (ASKS) and to nothing else."""
    asks = ASKS

    def version(self) -> tuple | None:
        """Which version the `aws` command is, as it says itself (`aws --version`: nothing is asked of AWS), or
        None when it does not say in the usual way."""
        done = self.run(["aws", CLI_ASK], capture_output=True, text=True)
        found = re.search(r"aws-cli/(\d+)\.(\d+)\.(\d+)", f"{done.stdout or ''} {done.stderr or ''}")      # (an old one says it on the other stream)
        return tuple(int(n) for n in found.groups()) if found else None


def too_old() -> str:
    needs = ".".join(str(n) for n in CLI_NEEDS[:2])
    return (f"This needs version {needs} or later of the AWS CLI (the `aws` command). The last step of making a floor gives leave for anybody to call its address, in two parts, and the second "
            f"(`lambda add-permission … --invoked-via-function-url`) is one an older `aws` does not know: it fails with \"Unknown options\". This tool does not go round that: it never "
            "gives everybody `lambda:InvokeFunction` without that condition. Update the AWS CLI (`aws --version` says which you have), then run this again with the same words.")


def new_enough(aws: Aws) -> None:
    """Before anything is made: is the `aws` command new enough to finish? Asked once, of the command itself."""
    found = aws.version()
    if found is None:
        raise Stop("`aws --version` did not say which version of the AWS CLI this is, so it cannot be told whether it can finish making a floor. Nothing was made. " + too_old())
    if found < CLI_NEEDS:
        raise Stop(f"The AWS CLI here is version {'.'.join(str(n) for n in found)}. Nothing was made. " + too_old())


def settings(config: dict) -> tuple[dict, list]:
    """(the function's settings this tool has a use for, the names of any others). What somebody put in a function's
    settings by hand is nothing this tool needs: its value is let go here, and never held, sent on or said."""
    held = (config.get("Environment") or {}).get("Variables") or {}
    return {name: held[name] for name in SETTINGS if name in held}, sorted(name for name in held if name not in SETTINGS)


def not_ours(name: str, others: list) -> None:
    """Before a function's settings are sent back (Lambda replaces them whole): there must be none this tool does
    not hold, or sending back would drop them."""
    if others:
        raise Stop(f"{function_name(name)} has settings this tool did not give it ({', '.join(others)}). Lambda replaces a function's settings whole, and this tool does not hold "
                   "the values of settings it has no use for, so it cannot send them back. Nothing was changed: take them off the function, or make the change by hand.")


class Ran:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out if isinstance(out, str) else json.dumps(out), code, err


class Pretend:
    """AWS, for `create --plan`: nothing is asked of anybody. Every command the tool would run is printed, in order,
    and answered as an account would answer in which nothing of this floor is there yet (and the image and the
    secret are). What only AWS can say is written as a stand-in: the account as twelve noughts, the key and the
    address as words in capitals."""
    ACCOUNT = "000000000000"

    def __init__(self, say, region: str):
        self.say, self.region, self.n, self.made = say, region, 0, set()

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        args = list(cmd[1:-2] if cmd[-2:-1] == ["--output"] else cmd[1:])      # without `aws` and the trailing --output
        what = " ".join(args[:2])
        if what == "configure get":
            return Ran("")
        self.n += 1
        self.say(f"{self.n:>3}. aws {shlex.join(args)}")
        arg = lambda flag: args[args.index(flag) + 1]    # noqa: E731
        if what == CLI_ASK:                              # (asked of the command, not of AWS: taken here to be new enough)
            return Ran("aws-cli/" + ".".join(str(n) for n in CLI_NEEDS))
        if what == "sts get-caller-identity":
            return Ran(self.ACCOUNT)
        if what == "ecr describe-images":
            return Ran({"imageDetails": [{}]})
        if what == "secretsmanager describe-secret":
            named = arg("--secret-id")
            return Ran({"ARN": named if named.startswith("arn:") else f"arn:aws:secretsmanager:{self.region}:{self.ACCOUNT}:secret:{named}-AbCdEf"})
        if what == "logs describe-log-groups":
            return Ran({"logGroups": []})
        if what == "kms list-keys":
            return Ran({"Keys": []})
        if what == "kms create-key":
            return Ran({"KeyMetadata": {"KeyId": "KEY-ID", "Arn": f"arn:aws:kms:{self.region}:{self.ACCOUNT}:key/KEY-ID"}})
        if what == "iam create-role":
            return Ran({"Role": {"Arn": f"arn:aws:iam::{self.ACCOUNT}:role/{arg('--role-name')}"}})
        if what == "dynamodb describe-table" and "dynamodb create-table" in self.made:
            return Ran({"Table": {"TableStatus": "ACTIVE"}})
        if what == "lambda get-function-configuration" and "lambda create-function" in self.made:
            return Ran({"State": "Active", "LastUpdateStatus": "Successful", "Environment": {"Variables": json.loads(self.env)["Variables"]}})
        if what == "lambda create-function":
            self.env = arg("--environment")
        if what == "lambda create-function-url-config":
            return Ran({"FunctionUrl": f"https://url-id.lambda-url.{self.region}.on.aws/"})
        if args[1].startswith(("describe-", "get-", "list-", "head-")):      # asked, and not there yet: in every word AWS says that with
            return Ran(code=254, err="(--plan) ResourceNotFoundException NoSuchEntity NotFoundException 404 Not Found NoSuchBucket NoSuchTagSet NoSuchLifecycleConfiguration")
        self.made.add(what)
        return Ran({})


def function_name(name: str) -> str:
    return PREFIX + name


def role_name(name: str) -> str:
    return PREFIX + name + SUFFIX                        # not the name an always-on floor's role has: that one is for App Runner to take, this one for Lambda


def table_name(name: str) -> str:
    return PREFIX + name


def log_name(name: str) -> str:
    return "/aws/lambda/" + PREFIX + name                # where Lambda writes a function's log, by its name


def image_uri(account: str, region: str, version: str) -> str:
    return f"{account}.dkr.ecr.{region}.amazonaws.com/{floor.IMAGES}:{version}{SUFFIX}"


def trust(account: str, plain: bool = False) -> dict:
    """Who may take a floor's role: Lambda, and only for this account's functions (`aws:SourceAccount`). `plain`:
    without that condition: Lambda, and nothing said of whose functions. The fallback (`create --plain-trust`) for
    an account where Lambda does not say whose function it takes a role for, and so can never meet the condition."""
    return {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": LAMBDA}, "Action": "sts:AssumeRole",
                                                    **({} if plain else {"Condition": {"StringEquals": {"aws:SourceAccount": account}}})}]}


def image(aws: Aws, version: str, run=subprocess.run) -> int:
    """Build hosting/lambda.Dockerfile at the commit tagged for the version and push it beside the always-on
    image, as VERSION-lambda. Everything about how is aws_floor.image's: only from the tagged commit, only from
    what git has, never over an image already there."""
    told = run(["git", "show", f"HEAD:{DOCKERFILE}"], capture_output=True, text=True)
    if told.returncode != 0 or not (told.stdout or "").strip():
        raise Stop(f"The commit checked out has no {DOCKERFILE}: it is from before the floor could run on Lambda. Check out a version that has it.")
    if NO_DIGEST in told.stdout:
        raise Stop(f"{DOCKERFILE} does not yet name its base image by a real digest (it holds a row of noughts), so nothing can be built from it. "
                   "Find the digest with `docker buildx imagetools inspect public.ecr.aws/lambda/python:3.13`, put it in the file in a reviewed pull request, and release that.")
    return floor.image(aws, version, run, file=DOCKERFILE, suffix=SUFFIX, platform=PLATFORM)


def function_there(aws: Aws, name: str) -> dict | None:
    """The floor's function as it is now, or None. A function of the floor's name that this tool did not make
    stops everything: it is never changed, and never removed."""
    found = aws("lambda", "get-function", "--function-name", function_name(name), missing=("ResourceNotFoundException",))
    if found is None:
        return None
    config, uri = found.get("Configuration") or {}, (found.get("Code") or {}).get("ImageUri") or ""
    if (found.get("Tags") or {}).get("project") != "factory" or config.get("PackageType") != "Image" or not uri.endswith(SUFFIX) or ":" not in uri:
        raise NotOurs(f"There is already a function called {function_name(name)} that this tool did not make (it has no tag project=factory, or does not run Open Factory Floor's image). "
                      "Nothing was changed: choose another name for the floor.")
    env, others = settings(config)
    if "FACTORY_SIGN_IN_SECRET" in others:
        raise Stop(f"{function_name(name)} holds the GitHub App's client secret itself, in its settings, where anybody who may look at the function can read it. "
                   f"This tool does not handle secrets, so nothing was changed. Put the secret in Secrets Manager, take that setting off the function by hand, and give `update {name} --secret NAME`.")
    return {"name": name, "arn": config.get("FunctionArn"), "state": config.get("State") or "Active", "updating": config.get("LastUpdateStatus") or "Successful", "env": env, "others": others,
            "version": uri.rsplit(":", 1)[-1][:-len(SUFFIX)], "image": uri, "address": env.get("FACTORY_HOSTED"), "repos": floor.repos_of(env), "decide": env.get("FACTORY_DECIDE") == "1",
            "secret": env.get(SECRET_FROM) or None, "key": env.get(floor.KEY_VAR) or None, "role": (config.get("Role") or "").rsplit("/", 1)[-1],
            "memory": config.get("MemorySize") or MEMORY, "arch": (config.get("Architectures") or ["x86_64"])[0], "timeout": config.get("Timeout"),
            "copies": (found.get("Concurrency") or {}).get("ReservedConcurrentExecutions")}


def floors(aws: Aws) -> list[dict]:
    """Every floor on Lambda in this account and region, as it is now."""
    named, marker = [], None
    while True:
        page = aws("lambda", "list-functions", *(["--starting-token", marker] if marker else []))
        named += [f["FunctionName"] for f in page.get("Functions") or [] if f.get("FunctionName", "").startswith(PREFIX) and f.get("PackageType") == "Image"]
        marker = page.get("NextToken")
        if not marker:
            break
    found = []
    for one in sorted(named):
        try:
            there = function_there(aws, one[len(PREFIX):])
        except NotOurs:
            continue                                     # named like a floor, but not one this tool made
        if there is not None:
            found.append(there)
    return found


def role_there(aws: Aws, name: str, account: str) -> dict | None:
    """The role of the floor's name, if there is one, and only if it can be the floor's: it carries nothing but
    what this tool gives it, and nobody may take it but Lambda, for this account. It only asks."""
    role = role_name(name)
    found = aws("iam", "get-role", "--role-name", role, missing=("NoSuchEntity",))
    if found is None:
        return None
    inline = aws("iam", "list-role-policies", "--role-name", role).get("PolicyNames") or []
    attached = aws("iam", "list-attached-role-policies", "--role-name", role).get("AttachedPolicies") or []
    if attached or set(inline) - set(LEAVES):
        raise Stop(f"There is already a role called {role} that allows other things. Nothing was changed: remove it, or choose another name for the floor.")
    said = (found.get("Role") or {}).get("AssumeRolePolicyDocument")
    if isinstance(said, str):                            # IAM itself answers with it packed for a web address; the aws command unpacks it
        try:
            said = json.loads(urllib.parse.unquote(said))
        except ValueError:
            said = None
    statements = said.get("Statement") if isinstance(said, dict) else None
    statements = [statements] if isinstance(statements, dict) else statements

    def right(one) -> bool:
        return (isinstance(one, dict) and one.get("Effect") == "Allow" and one.get("Principal") in ({"Service": LAMBDA}, {"Service": [LAMBDA]})
                and one.get("Action") in ("sts:AssumeRole", ["sts:AssumeRole"]) and "NotPrincipal" not in one and "NotAction" not in one
                and one.get("Condition") in (None, {"StringEquals": {"aws:SourceAccount": account}}) and set(one) <= {"Sid", "Effect", "Principal", "Action", "Condition"})
    if not isinstance(statements, list) or not statements or not all(right(one) for one in statements):
        raise Stop(f"The role {role} can be taken by others than Lambda running this account's functions, or does not say who may take it. It is given nothing. "
                   "Nothing was changed: put its trust back as this tool makes it, or remove the role.")
    return {**found, "inline": inline, "plain": not any("Condition" in one for one in statements)}


def ensure_role(aws: Aws, name: str, account: str, region: str, secret=KEEP, plain: bool = False, was_plain: bool | None = None) -> str:
    """The floor's own role, and its leave: its folder of the bucket, its table, its own log, running itself, and
    (when asked) one secret to read. Each is a policy of its own name, written whole each time. `role_there` has
    been asked already: a role that is there is the floor's.

    NOT its leave to use the key: that is held to the floor's own address (`floor.key_leave`), which is only
    known once the function has one, so `create` writes it then. A function that has not been told its address
    answers every request 503 and asks KMS nothing, so it wants no key meanwhile."""
    role, fn = role_name(name), function_name(name)
    found = aws("iam", "get-role", "--role-name", role, missing=("NoSuchEntity",))
    if found is None:
        found = aws("iam", "create-role", "--role-name", role, "--description", f"The hosted factory floor {name}, on Lambda: its own folder, table, key and log", "--tags", json.dumps(TAGS),
                    "--assume-role-policy-document", json.dumps(trust(account, plain)))
    elif plain and was_plain is False:                   # asked for, on a role made with the condition: the one change this tool ever makes to who may take a role
        aws("iam", "update-assume-role-policy", "--role-name", role, "--policy-document", json.dumps(trust(account, plain=True)))
        aws.say(f"The role {role} may now be taken by Lambda without the condition on the account (--plain-trust). It is still Lambda alone that may take it.")
    put = lambda leave, statement: aws("iam", "put-role-policy", "--role-name", role, "--policy-name", leave, "--policy-document",      # noqa: E731
                                       json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", **statement}]}))
    # Its own folder, and nothing else of the bucket (not even listing: the app does not need it).
    put(floor.FOLDER_LEAVE, {"Action": ["s3:GetObject", "s3:PutObject"], "Resource": f"arn:aws:s3:::{floor.bucket_name(account)}/{name}/*", "Condition": {"StringEquals": {"s3:ResourceAccount": account}}})
    # The four things the app asks of its table (factory/store.py), on that one table: it cannot scan it, change it or delete it.
    put(TABLE_LEAVE, {"Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"], "Resource": f"arn:aws:dynamodb:{region}:{account}:table/{table_name(name)}"})
    # Running ITSELF, without waiting, to do what a request left to be done (factory/on_lambda.py). No other function.
    put(JOBS_LEAVE, {"Action": "lambda:InvokeFunction", "Resource": f"arn:aws:lambda:{region}:{account}:function:{fn}"})
    # Writing to its own log, which this tool made: not making log groups, and not AWS's broad policy for functions.
    put(LOG_LEAVE, {"Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": f"arn:aws:logs:{region}:{account}:log-group:{log_name(name)}:*"})
    if secret is None:
        floor.take_leave(aws, role)                      # a role left from an earlier floor of this name keeps no secret
    elif secret is not KEEP:
        floor.give_leave(aws, role, [secret])
    return found["Role"]["Arn"]


def alias_arn(aws: Aws, alias: str) -> str | None:
    """The whole name (ARN) of the key an alias points at, or None. Only that: nothing is checked, and nothing is
    used on the strength of it (`floor.key_there` is what looks a key over before it is used)."""
    found = aws("kms", "describe-key", "--key-id", alias, missing=("NotFoundException",))
    return ((found or {}).get("KeyMetadata") or {}).get("Arn") or None


def key_wanted(aws: Aws, name: str, account: str, region: str, shared: bool) -> tuple:
    """(the key a floor is to lock with, or None when there is none yet; one an earlier run made and never named).
    `shared`: the one key floors here share; otherwise the floor's own. Either way it is looked over exactly as
    aws_floor.py looks a key over before using one it did not just make: in this account and region, switched
    on, of the kind this tool makes, tagged by it, with the policy a new key has and no grant to anybody. A key
    that fails any of that stops everything. It only asks."""
    if shared:
        key = floor.key_there(aws, name, account, region, alias=SHARED_ALIAS)
        return key, None if key else floor.key_unnamed(aws, name, account, region, alias=SHARED_ALIAS, tags=SHARED_TAGS, whose=SHARED_WHOSE)
    key = floor.key_there(aws, name, account, region)
    return key, None if key else floor.key_unnamed(aws, name, account, region)


def ensure_key(aws: Aws, name: str, shared: bool, key: str | None, unnamed: str | None) -> str:
    """The key, made only if `key_wanted` found none: the shared one by the first floor that needs it."""
    if key:
        return key
    if shared:
        return floor.make_key(aws, name, unnamed, alias=SHARED_ALIAS, tags=SHARED_TAGS, what="the sign-ins of every floor here that shares it")
    return floor.make_key(aws, name, unnamed)


def key_kind(aws: Aws, name: str, held: str | None, account: str, region: str, check: bool = True) -> str:
    """Which key a floor that is there locks with: "shared", "own", or "other" (neither, which `check` refuses).
    With `check`, the key is looked over as any key is before it is used (`key_wanted`)."""
    for kind, alias in (("shared", SHARED_ALIAS), ("own", floor.key_alias(name))):
        if held and alias_arn(aws, alias) == held:
            if check and key_wanted(aws, name, account, region, kind == "shared")[0] != held:
                break
            return kind
    if check:
        raise Stop(f"{name} locks its sign-ins with {held or 'no key'}, which is neither the key floors here share ({SHARED_ALIAS}) nor one of its own ({floor.key_alias(name)}). "
                   f"Nothing was changed. `update {name} --shared-key` moves it to the shared key (everybody on it signs in again, once).")
    return "other"


def sharing(aws: Aws, shared: str | None, but: str = "") -> list[str]:
    """The floors on Lambda here that lock with the shared key, by name (without `but`)."""
    return [f["name"] for f in floors(aws) if shared and f["key"] == shared and f["name"] != but]


def old_key_words(aws: Aws, name: str, key: str | None, kind: str, shared: str | None) -> str:
    """What is said of a key a floor has just stopped using: it is left, what it costs, and how to remove it."""
    if not key:
        return ""
    remove = f"aws kms schedule-key-deletion --key-id {key} --pending-window-in-days 30"
    if kind == "shared":
        others = sharing(aws, shared, name)
        return (f" The shared key ({SHARED_ALIAS}, {key}) was left as it is: " + (f"{len(others)} other floor{'' if len(others) == 1 else 's'} still lock{'s' if len(others) == 1 else ''} with it ({', '.join(others)})."
                if others else f"no floor on Lambda here locks with it now. It costs about a dollar a month for as long as it is there, and the next floor made without --own-key takes it up. "
                               f"This tool never deletes a key; to have it gone, when you are sure nothing locks with it: {remove}"))
    return (f" The key it had ({floor.key_alias(name) if kind == 'own' else 'not one this tool names'}, {key}) was left as it is. It costs about a dollar a month for as long as it is there. "
            f"This tool never deletes a key. When nothing else locks with it (an always-on floor called {name} would: `aws_floor.py list`), schedule its deletion yourself: {remove} "
            "Once it is deleted, nothing it locked can be opened again.")


def table_there(aws: Aws, name: str) -> str:
    """How the floor's table stands: "absent", "ours", or "unfinished" (made by this tool, and stopped before
    what lapses was set to be removed). A table of that name that is not this tool's stops everything."""
    table = table_name(name)
    found = aws("dynamodb", "describe-table", "--table-name", table, missing=("ResourceNotFoundException",))
    if found is None:
        return "absent"
    said = found.get("Table") or {}
    tags = aws("dynamodb", "list-tags-of-resource", "--resource-arn", said.get("TableArn") or "").get("Tags") or []
    if not any(t.get("Key") == "project" and t.get("Value") == "factory" for t in tags):
        raise Stop(f"There is already a table called {table} that this tool did not make (it has no tag project=factory). Nothing was changed: "
                   "if it is the floor's, put that tag on it; otherwise choose another name for the floor.")
    if said.get("KeySchema") != [{"AttributeName": "name", "KeyType": "HASH"}]:
        raise Stop(f"The table {table} is not of the shape the app keeps things in (one key, called `name`). Nothing was changed.")
    lapses = aws("dynamodb", "describe-time-to-live", "--table-name", table).get("TimeToLiveDescription") or {}
    return "ours" if lapses.get("TimeToLiveStatus") in ("ENABLED", "ENABLING") and lapses.get("AttributeName") == "until" else "unfinished"


def ensure_table(aws: Aws, name: str, state: str) -> None:
    """The floor's table (factory/store.py says what is in it). Paid for by the request, so it costs nothing while
    nobody asks. No point-in-time recovery: it holds sessions and what is being worked on, all of which lapses,
    and nothing that could not be had again by signing in or reading GitHub. Encrypted at rest as every table is."""
    table = table_name(name)
    if state == "absent":
        aws("dynamodb", "create-table", "--table-name", table, "--billing-mode", "PAY_PER_REQUEST", "--attribute-definitions", "AttributeName=name,AttributeType=S",
            "--key-schema", "AttributeName=name,KeyType=HASH", "--tags", "Key=project,Value=factory")
    if state != "ours":
        for _ in range(40):
            if (aws("dynamodb", "describe-table", "--table-name", table).get("Table") or {}).get("TableStatus") == "ACTIVE":
                break
            aws.sleep(3)
        else:
            raise Stop(f"The table {table} is still being made after two minutes. Run `create` again in a moment: it carries on from here.")
        # What has lapsed is removed by DynamoDB itself, when it gets to it. The app never relies on that: it is tidying.
        aws("dynamodb", "update-time-to-live", "--table-name", table, "--time-to-live-specification", "Enabled=true,AttributeName=until")
        aws.say(f"Made the table {table}." if state == "absent" else f"Finished setting up the table {table}, which an earlier run made and was stopped at.")


def log_there(aws: Aws, name: str, account: str, region: str) -> str:
    """How the function's log group stands: "absent", "ours", or "unfinished" (ours, and kept for ever so far)."""
    log = log_name(name)
    found = next((g for g in aws("logs", "describe-log-groups", "--log-group-name-prefix", log).get("logGroups") or [] if g.get("logGroupName") == log), None)
    if found is None:
        return "absent"
    tags = aws("logs", "list-tags-for-resource", "--resource-arn", f"arn:aws:logs:{region}:{account}:log-group:{log}").get("tags") or {}
    if tags.get("project") != "factory":
        raise Stop(f"There is already a log group called {log} that this tool did not make (it has no tag project=factory). Nothing was changed: "
                   "if it is left from an earlier function of this name, delete it or put that tag on it; otherwise choose another name for the floor.")
    return "ours" if found.get("retentionInDays") else "unfinished"


def ensure_log(aws: Aws, name: str, state: str) -> None:
    """The function's log group, made here so that the function need not be let make one, and kept a fortnight."""
    if state == "absent":
        aws("logs", "create-log-group", "--log-group-name", log_name(name), "--tags", "project=factory")
    if state != "ours":
        aws("logs", "put-retention-policy", "--log-group-name", log_name(name), "--retention-in-days", str(LOG_DAYS))


def wait_ready(aws: Aws, name: str, tries: int = 60) -> dict:
    """Wait until Lambda has the function ready (made, or changed). -> its settings as they then are."""
    for _ in range(tries):
        config = aws("lambda", "get-function-configuration", "--function-name", function_name(name))
        state, updating = config.get("State") or "Active", config.get("LastUpdateStatus") or "Successful"
        if state in ("Active", "Inactive") and updating == "Successful":      # (Inactive: not used for weeks. Lambda wakes it at the next request)
            return config
        if state == "Failed" or updating == "Failed":
            raise Stop(f"{name}: Lambda could not make the function ready ({config.get('StateReasonCode') or config.get('LastUpdateStatusReasonCode') or 'it gave no reason'}). "
                       "Look at it in the Lambda console before trying again.")
        aws.sleep(5)
    raise Stop(f"{name}: still not ready after {tries * 5 // 60} minutes. It may yet be; run `create` again and it carries on from here.")


def environment(aws: Aws, name: str, env: dict) -> None:
    """Set the function's settings, whole (Lambda replaces them as one), and wait until it runs with them."""
    aws("lambda", "update-function-configuration", "--function-name", function_name(name), "--environment", json.dumps({"Variables": env}))
    wait_ready(aws, name)


def create(aws: Aws, name: str, repos: list[str], client: str, version: str, decide: bool, secret: str | None = None, copies: int = COPIES, memory: int = MEMORY, timeout: int = TIMEOUT,
           plain: bool = False, own_key: bool = False) -> int:
    new_enough(aws)                                      # first of all, and of the `aws` command alone: can it finish what it begins?
    account, region = aws.account(), aws.region()
    fn = function_name(name)
    if not floor.has_image(aws, version + SUFFIX):
        raise Stop(f"There is no Lambda image for version {version} yet: make it with `image {version}`.")
    # EVERYTHING THAT CAN BE REFUSED IS ASKED FIRST, and only asked: a function, a role, a key, a bucket, a table or
    # a log group of the floor's name that is not this tool's, a secret that is not there. A refusal then leaves
    # nothing half made.
    there = function_there(aws, name)
    if there and (there["repos"], there["env"].get("FACTORY_SIGN_IN")) != (repos, client):
        raise Stop(f"There is already a floor called {name}, for {', '.join(there['repos'])}. Choose another name, or change its projects with `update {name} --repo …`.")
    if there:
        if secret:
            aws.say(f"{name} is already there, so --secret was not used: `update {name} --secret NAME` is what changes a floor that exists.")
        decide, secret = there["decide"], KEEP           # as it is: `update` is what changes a floor that exists
    elif secret:
        secret = floor.secret_there(aws, secret, account, region)
    held = role_there(aws, name, account)
    if there:                                            # the key it has, looked over again: `update` is what moves a floor from one key to another
        shared = key_kind(aws, name, there["key"], account, region) == "shared"
        key, unnamed = there["key"], None
        if own_key and shared:
            aws.say(f"{name} is already there and locks with the shared key, so --own-key was not used: `update {name} --own-key` is what changes a floor that exists.")
    else:
        shared = not own_key
        key, unnamed = key_wanted(aws, name, account, region, shared)      # (unnamed: one an earlier run made and was stopped before naming)
    bucket, table, log = floor.bucket_state(aws, account), table_there(aws, name), log_there(aws, name, account, region)
    address = aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) if there else None
    allowed = aws("lambda", "get-policy", "--function-name", fn, missing=("ResourceNotFoundException",)) if there else None
    # MADE FROM HERE ON, each only if it is not there. First what holds what is kept, then the role that may reach
    # it, then the function, and last what makes it public.
    key = ensure_key(aws, name, shared, key, unnamed)    # stopped after it, the next run finds it: by its alias, or unnamed, by its tags
    floor.ensure_bucket(aws, account, region, bucket)
    ensure_table(aws, name, table)
    ensure_log(aws, name, log)
    role = ensure_role(aws, name, account, region, secret, plain, held["plain"] if held else None)
    if not there:
        # Without its address (FACTORY_HOSTED): Lambda only says what the address is once the function is there.
        # A function without it answers every request 503 and does nothing else (factory/on_lambda.py).
        env = {"FACTORY_SIGN_IN": client, "FACTORY_KEEP": f"s3://{floor.bucket_name(account)}/{name}", floor.KEY_VAR: key, "FACTORY_STORE": f"dynamodb://{table_name(name)}",
               **({"FACTORY_DECIDE": "1"} if decide else {}), **({SECRET_FROM: secret} if secret else {})}
        floor.set_repos(env, repos)
        asked = ["lambda", "create-function", "--function-name", fn, "--description", f"The hosted factory floor {name}", "--package-type", "Image", "--code", f"ImageUri={image_uri(account, region, version)}",
                 "--role", role, "--architectures", ARCH, "--memory-size", str(memory), "--timeout", str(timeout), "--environment", json.dumps({"Variables": env}), "--tags", "project=factory"]
        for attempt in range(6):                         # a role just made takes a moment before Lambda may take it
            if aws(*asked, missing=("InvalidParameterValueException",)) is not None:
                break
            aws.sleep(10)
        else:
            conditioned = not (plain or (held or {}).get("plain"))
            raise Stop(f"Lambda would not make the function {fn}: six times in a minute it answered that what it was given cannot be used (InvalidParameterValueException), which is what it says "
                       f"when it cannot take the role {role_name(name)}. Nothing answers anywhere: there is no function and no address. "
                       + ("The likely cause is the condition in the role's trust: only Lambda may take the role, and only for this account's functions (aws:SourceAccount), and Lambda may not "
                          "say whose function it is taking a role for. Run `create` again with the same words and --plain-trust: the role is then Lambda's to take without that condition "
                          "(still Lambda alone, and still only this floor's leave), and everything already made is carried on with. docs/SERVERLESS.md says what that gives up."
                          if conditioned else
                          "The role's trust has no condition, so that is not why. Look at the function's settings as `create --plan` prints them, and at the image, beside AWS's own account of create-function."))
        aws.say(f"Made the function {fn}. It has no address yet, and answers nobody. Waiting for Lambda to have it ready…")
    else:
        aws.say(f"{name} is already there: carrying on.")
    wait_ready(aws, name)
    # How many copies may run at once, before it has an address: a floor is never public without its limit.
    try:
        aws("lambda", "put-function-concurrency", "--function-name", fn, "--reserved-concurrent-executions", str(copies))
    except Stop as e:
        raise Stop(f"{e}\nThe function {fn} was made and is not public: it has no address. Lambda would not set {copies} copies aside for it. An account that may run only a few functions "
                   "at once (a new one may run ten) can set none aside: ask AWS to raise the account's concurrent executions, then run `create` again, which carries on from here.") from None
    # A jobs event Lambda could not hand over is not kept for hours and not tried again and again: the page asks again.
    aws("lambda", "put-function-event-invoke-config", "--function-name", fn, "--maximum-retry-attempts", "0", "--maximum-event-age-in-seconds", str(EVENT_AGE))
    if address is None:
        address = aws("lambda", "create-function-url-config", "--function-name", fn, "--auth-type", "NONE")      # NONE: the app does its own sign-in. Nobody can call it yet (below)
    found = floor.ADDRESS.fullmatch(str(address.get("FunctionUrl") or ""))
    if not found:
        raise Stop(f"Lambda did not say what {fn}'s address is. Nothing further was changed; run `create` again.")
    here = "https://" + found.group(1)
    env, others = settings(wait_ready(aws, name))
    # THE KEY, FOR THIS ADDRESS AND NO OTHER. The role may lock and unlock with the key only for words that name
    # the floor's own address, which is known only now. Written whole at every run, so a floor whose address has
    # changed has its leave rewritten; and before the function is told the address, so it never runs asking for
    # a key it may not use.
    floor.give_key_leave(aws, role_name(name), key, here)
    if env.get("FACTORY_HOSTED") != here:
        not_ours(name, others)
        aws.sleep(10)                                    # a leave just given takes a moment before it holds
        environment(aws, name, {**env, "FACTORY_HOSTED": here})      # now it knows which requests are its own page's
    # LAST: leave for anybody to call the address. Until here the address answered nobody at all.
    try:
        held = [one.get("Sid") for one in json.loads((allowed or {}).get("Policy") or "{}").get("Statement") or []]
    except ValueError:
        held = []
    for sid, how in PUBLIC:
        if sid not in held:
            try:
                aws("lambda", "add-permission", "--function-name", fn, "--statement-id", sid, *how)
            except Stop as e:
                if "Unknown options" not in str(e):
                    raise
                raise Stop(f"{e}\nThe floor {name} was made" + (" and is not public: nobody can call its address yet. " if sid == PUBLIC[0][0] else ". ") + too_old()) from None
    aws.say(f"The floor {name} is at {here}/")
    aws.say(f"It runs version {there['version'] if there else version}, at most {copies} copies at once, {memory if not there else there['memory']} MB each, and costs nothing while nobody asks. `cost {name}` says what it has cost.")
    aws.say(f"Then: install the GitHub App on {', '.join(repos)} (its page on GitHub, Install), open {here}/ and sign in."
            + (" Deciding is on." if decide else f" It only looks: `update {name} --decide on` lets people decide from it."))
    signs = there["secret"] if there else secret
    aws.say(f"People sign in by one click: the GitHub App needs the callback URL {here}/signin/callback. The function may read {signs} and no other secret." if signs
            else f"People sign in by typing a code. `update {name} --secret NAME` turns on signing in by one click (docs/HOSTING.md says how the secret is put into Secrets Manager).")
    aws.say("People stay signed in for up to the week a sign-in lasts, whatever happens to the function: sessions are in its table, every token locked by "
            + (f"the key floors here share ({SHARED_ALIAS}), which this floor's role may use only for its own address." if shared else f"its own key ({floor.key_alias(name)})."))
    return 0


def update(aws: Aws, names: list[str], everything: bool, version: str | None, decide: bool | None, repos: list[str] | None = None, secret=KEEP, key=KEEP) -> int:
    """`key`: "shared" or "own", to move the floors named from the key they lock with to the other kind."""
    if version is None and decide is None and repos is None and secret is KEEP and key is KEEP:
        raise Stop("Update what? Give --version, --decide on|off, --repo, --secret, --shared-key or --own-key.")
    if version and not floor.has_image(aws, version + SUFFIX):
        raise Stop(f"There is no Lambda image for version {version} yet: make it with `image {version}`.")
    there = floors(aws)
    chosen = there if everything else [f for f in there if f["name"] in names]
    absent = [] if everything else sorted(set(names) - {f["name"] for f in there})
    if absent or not chosen:
        raise Stop("No such floor: " + ", ".join(absent) if absent else "Which floors? Name them, or give --all.")
    for what, given in (("Deciding is turned on or off", decide is not None), ("The secret is set or taken away", secret is not KEEP),
                        ("The key is changed (which signs everybody on a floor out, once)", key is not KEEP)):
        if given and everything:
            raise Stop(f"{what} for floors you name, never for --all.")
    if repos is not None and (everything or len(chosen) != 1):
        raise Stop("--repo sets the projects of one floor: name that floor, and only that one.")
    account, region = aws.account(), aws.region()
    for one in chosen:                                   # all looked at before any is touched
        if one["state"] not in ("Active", "Inactive") or one["updating"] != "Successful":
            raise Stop(f"{one['name']} is {one['state'].lower()}, and its last change is {one['updating'].lower()}: nothing was changed. Try again when it is ready.")
        if secret is not KEEP or key is not KEEP:
            if one["role"] != role_name(one["name"]) or role_there(aws, one["name"], account) is None:
                raise Stop(f"{one['name']} does not run with the role this tool makes ({role_name(one['name'])}). Nothing was changed.")
        if key is not KEEP and not one["address"]:
            raise Stop(f"{one['name']} has no address yet: it was stopped part-way through being made. Nothing was changed: finish it with `create` and the same words first.")
    if secret is not KEEP and secret is not None:
        secret = floor.secret_there(aws, secret, account, region)
    # The key each floor is to have, asked for (and only asked for) before anything is touched: there already and
    # looked over, or to be made. The shared one is asked about once, and made once, for all the floors named.
    wanted, kinds, shared_key = {}, {}, None
    if key is not KEEP:
        shared_key = alias_arn(aws, SHARED_ALIAS)
        common = key_wanted(aws, "", account, region, True) if key == "shared" else None
        for one in chosen:
            wanted[one["name"]] = common or key_wanted(aws, one["name"], account, region, False)
            kinds[one["name"]] = key_kind(aws, one["name"], one["key"], account, region, check=False)
    for one in chosen:
        name, role, had, env = one["name"], role_name(one["name"]), one["secret"], dict(one["env"])
        had_key, new_key = one["key"], None
        if key is not KEEP:
            # Made only now, when everything that could be refused has been asked: the shared key by the first
            # floor that needs it, and found there by the rest.
            new_key = env[floor.KEY_VAR] = ensure_key(aws, name, key == "shared", *wanted[name])
            if key == "shared":
                wanted = {other: (new_key, None) for other in wanted}
        moving = new_key is not None and new_key != had_key
        if decide is True:
            env["FACTORY_DECIDE"] = "1"
        elif decide is False:
            env.pop("FACTORY_DECIDE", None)
        if repos:
            floor.set_repos(env, repos)
        if secret is None:
            env.pop(SECRET_FROM, None)
        elif secret is not KEEP:
            env[SECRET_FROM] = secret
        newer = bool(version) and version != one["version"]
        if env != one["env"]:
            not_ours(name, one["others"])
        if env == one["env"] and not newer:
            if secret is None:
                floor.take_leave(aws, role)              # a leave left behind without the setting
            if new_key:                                  # its leave is written again all the same: held to this key and this address, whatever an earlier run left
                floor.give_key_leave(aws, role, new_key, one["address"])
            aws.say(f"{name}: already so, left alone." + (" (Its leave to use the key was written again, for its own address.)" if new_key else ""))
            continue
        changing = secret is not KEEP and secret is not None and had != secret
        if changing:
            # The leave comes before the setting, and while the floor changes from one secret to another it has
            # leave for both: whichever copy runs, it can read its own.
            floor.give_leave(aws, role, [had, secret] if had else [secret])
            aws.sleep(10)                                # a leave just given takes a moment before it holds
        before = [had_key] if had_key and floor.KEY_ARN.fullmatch(had_key) else []
        if moving:
            # As with a secret: the leave before the setting, and for both keys while the floor changes from one to
            # the other, each held to this floor's own address. Whichever copy runs, it can use the key it names.
            floor.give_key_leave(aws, role, [*before, new_key], one["address"])
            aws.sleep(10)
        try:
            if newer:
                aws("lambda", "update-function-code", "--function-name", function_name(name), "--image-uri", one["image"].rsplit(":", 1)[0] + ":" + version + SUFFIX)
                wait_ready(aws, name)
            if env != one["env"]:
                environment(aws, name, env)
        except Exception:
            if changing:                                 # refused: the floor is as it was, so its leave is put back as it was
                floor.give_leave(aws, role, [had]) if had else floor.take_leave(aws, role)
            if moving and before:
                floor.give_key_leave(aws, role, before[0], one["address"])
            raise
        if moving:
            floor.give_key_leave(aws, role, new_key, one["address"])      # the key it had before is no longer its to use
        if secret is None:
            floor.take_leave(aws, role)                  # only once the floor no longer asks for it
        elif changing and had:
            floor.give_leave(aws, role, [secret])        # the secret it had before is no longer its to read
        aws.say(f"{name}: " + ", ".join([*([f"now version {version}"] if newer else []), *([] if decide is None else [f"deciding {'on' if decide else 'off'}"]),
                                          *([] if repos is None else [f"its projects are now {', '.join(repos)}"]),
                                          *([] if secret is KEEP else ["people sign in by code again; the secret itself is untouched" if secret is None else f"people sign in by one click, and it may read {secret} and no other secret"]),
                                          *([] if key is KEEP else [(f"it locks its sign-ins with the key floors here share ({SHARED_ALIAS})" if key == "shared" else f"it locks its sign-ins with a key of its own ({floor.key_alias(name)})")
                                                                    + (", which its role may use only for its own address" if moving else ", as before; its leave was written again, for its own address")])])
                + ("." + " EVERYBODY ON THIS FLOOR SIGNS IN AGAIN, ONCE: what the key it had locked does not open with the new one, so the sessions kept are dropped as their cookies come back."
                   + old_key_words(aws, name, had_key, kinds[name], shared_key) if moving else ". Nobody was signed out: sessions are in its table."))
    return 0


def show(aws: Aws) -> int:
    there = floors(aws)
    if not there:
        aws.say("No floors on Lambda here yet.")
    shared = alias_arn(aws, SHARED_ALIAS) if there else None
    for f in there:
        fn = function_name(f["name"])
        public = f["address"] and aws("lambda", "get-policy", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None \
            and aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None
        running = "not ready" if f["state"] not in ("Active", "Inactive") or f["updating"] != "Successful" else "unfinished" if not public else "running" if f["state"] == "Active" else "asleep"
        key = "shared key" if shared and f["key"] == shared else "own key   "
        aws.say(f"{f['name']:<16} {f['version']:<9} {running:<10} {'decides' if f['decide'] else 'looks  '}  {'click' if f['secret'] else 'code '}  {key}  {f['address'] or '(no address yet)'}  ({floor.shown(f['repos'])})")
    if any(not f["address"] for f in there):
        aws.say("A floor with no address yet was stopped part-way through being made: `create` with the same words carries on.")
    sharers, alone = [f["name"] for f in there if shared and f["key"] == shared], [f["name"] for f in there if not (shared and f["key"] == shared)]
    if sharers:
        aws.say(f"{len(sharers)} floor{'' if len(sharers) == 1 else 's'} lock{'s' if len(sharers) == 1 else ''} with the one shared KMS key ({SHARED_ALIAS}): {', '.join(sharers)}. "
                "About a dollar a month between them, each held to its own address.")
    if alone:
        aws.say(f"{len(alone)} with a key of {'its' if len(alone) == 1 else 'their'} own, about a dollar a month each: {', '.join(alone)}. `update NAME --shared-key` moves one to the shared key.")
    return 0


def delete(aws: Aws, name: str) -> int:
    """Take a floor away: its address, its function, its role. What holds what was kept is left, and said."""
    account, region = aws.account(), aws.region()
    fn, role = function_name(name), role_name(name)
    there, why_not = function_there(aws, name), ""       # (a function of the name that is not this tool's stops it here)
    shared = alias_arn(aws, SHARED_ALIAS)
    was_shared = bool(there and shared and there["key"] == shared)
    try:
        held = role_there(aws, name, account)
    except Stop:                                         # a role of the name that carries more than this tool gives, or that others may take: it is not removed
        held, why_not = None, f"The role {role} was left as it is: it carries things this tool did not give it, or others than Lambda may take it. Look at it in the IAM console."
    if there is None and held is None and not why_not:
        raise Stop(f"No such floor: {name}. Nothing was removed.")
    if there is not None:
        if aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None:
            aws("lambda", "delete-function-url-config", "--function-name", fn)      # first: from here on nobody can reach it
        aws("lambda", "delete-function", "--function-name", fn)
    if held is not None:
        for leave in held["inline"]:
            aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", leave, missing=("NoSuchEntity",))
        aws("iam", "delete-role", "--role-name", role, missing=("NoSuchEntity",))
    aws.say(f"Removed the floor {name}: its address, its function ({fn})" + (f" and its role ({role})" if not why_not else "") + ". Nothing answers there any more.")
    if why_not:
        aws.say(why_not)
    aws.say("Left, because they hold what was kept, and this tool removes nothing it could not make again:")
    aws.say(f"  the table {table_name(name)}: who was signed in (every token locked), and what was being worked on. All of it lapses within a week. A floor made again by this name takes it up. "
            f"It costs nothing while nobody asks. To remove it: aws dynamodb delete-table --table-name {table_name(name)}")
    aws.say(f"  the folder {name}/ of the bucket {floor.bucket_name(account)}: each project's history and last cost report.")
    if was_shared:
        others = sharing(aws, shared, name)
        aws.say(f"  the shared KMS key {SHARED_ALIAS}: " + (f"{len(others)} other floor{'' if len(others) == 1 else 's'} still lock{'s' if len(others) == 1 else ''} with it ({', '.join(others)})." if others
                else "this was the last floor on Lambda here that locked with it. It is left all the same, and costs about a dollar a month until you schedule its deletion in the KMS console: "
                     "this tool never deletes a key, and the next floor made here takes this one up. Once deleted, nothing it locked can be opened again."))
    else:
        aws.say(f"  the KMS key {floor.key_alias(name)}, if the floor had one of its own: it costs about a dollar a month until you schedule its deletion in the KMS console, and once deleted nothing it locked can be opened again."
                + ("" if there else f" (The function was gone already, so which key it locked with is not known: if it was the shared one, {SHARED_ALIAS}, that is left too.)"))
    aws.say(f"  the log group {log_name(name)}: its lines go by themselves after {LOG_DAYS} days.")
    aws.say("  the images in the registry, which other floors run; and the secret in Secrets Manager, if there was one, which this tool never touches.")
    return 0


def figure(aws: Aws, namespace: str, metric: str, dimension: str, start: str, end: str) -> float:
    found = aws("cloudwatch", "get-metric-statistics", "--namespace", namespace, "--metric-name", metric, "--dimensions", dimension, "--start-time", start, "--end-time", end,
                "--period", "86400", "--statistics", "Sum")
    return float(sum(point.get("Sum") or 0 for point in found.get("Datapoints") or []))


def cost(aws: Aws, name: str, days: int, prices: dict, now=None) -> int:
    """What a floor's own figures come to at list prices: over the last `days` days, and as a month of the same."""
    there = function_there(aws, name)
    if there is None:
        raise Stop(f"No such floor: {name}.")
    now = now or datetime.datetime.now(datetime.timezone.utc)
    stamp = lambda when: when.strftime("%Y-%m-%dT%H:%M:%SZ")      # noqa: E731
    start, end = stamp(now - datetime.timedelta(days=days)), stamp(now)
    fn, table = f"Name=FunctionName,Value={function_name(name)}", f"Name=TableName,Value={table_name(name)}"
    requests, millis, throttled = (figure(aws, "AWS/Lambda", metric, fn, start, end) for metric in ("Invocations", "Duration", "Throttles"))
    reads, writes = (figure(aws, "AWS/DynamoDB", metric, table, start, end) for metric in ("ConsumedReadCapacityUnits", "ConsumedWriteCapacityUnits"))
    logged = figure(aws, "AWS/Logs", "IncomingBytes", f"Name=LogGroupName,Value={log_name(name)}", start, end)
    gb_seconds = millis / 1000 * there["memory"] / 1024
    lines = [("Lambda requests", f"{requests:,.0f}", requests * prices["request"]),
             (f"Lambda time ({there['memory']} MB, {there['arch']})", f"{millis / 1000:,.0f} s = {gb_seconds:,.1f} GB-seconds", gb_seconds * prices["gb_second"]),
             ("DynamoDB reads", f"{reads:,.0f} units", reads * prices["read"]), ("DynamoDB writes", f"{writes:,.0f} units", writes * prices["write"]),
             ("CloudWatch Logs taken in", f"{logged / 1e6:,.2f} MB", logged / 1e9 * prices["log_gb"])]
    used, month = sum(dollars for *_, dollars in lines), 30 / days
    aws.say(f"{name}: the last {days} day{'' if days == 1 else 's'}, at list prices (US dollars).")
    for what, how_much, dollars in lines:
        aws.say(f"  {what:<34} {how_much:>30}   ${dollars:.4f}")
    aws.say(f"  {'By use':<34} {'':>30}   ${used:.4f}   (a month of the same: ${used * month:.2f})")
    # A key shared by several floors is one key: its dollar is divided among the floors that lock with it.
    shared = alias_arn(aws, SHARED_ALIAS)
    sharers = sharing(aws, shared) if shared and there["key"] == shared else []
    share = prices["key_month"] / max(1, len(sharers))
    if len(sharers) > 1:
        aws.say(f"  {'The KMS key, whether used or not':<34} {'':>30}   ${share * days / 30:.4f}   (a month: ${share:.2f}: ${prices['key_month']:.2f} for the one key, divided among the "
                f"{len(sharers)} floors that share it: {', '.join(sharers)})")
    else:
        aws.say(f"  {'The KMS key, whether used or not':<34} {'':>30}   ${share * days / 30:.4f}   (a month: ${share:.2f}" + ("; the shared key, with no other floor sharing it yet)" if sharers else ")"))
    aws.say(f"  A month like these {days} day{'' if days == 1 else 's'}: ${used * month + share:.2f}")
    if requests:
        aws.say(f"  One request took {millis / requests:,.0f} ms on average. " + (f"{throttled:,.0f} were turned away because every copy was busy (the limit is {there['copies']})." if throttled
                                                                                else "None was turned away for want of a copy."))
    aws.say("  Not counted, because AWS gives no figure for them here: requests to S3 and to KMS (cents a month for a busy floor: docs/SERVERLESS.md says how to work them out), "
            "and the image's place in the registry, which every floor shares.")
    aws.say("  These are list prices and not a bill: no free allowance (Lambda's alone would cover a small floor), discount or tax is in them, and the prices are this tool's own "
            "(`cost --help` shows the flags that set them). Your bill is in AWS's Billing console.")
    return 0


def main(argv: list[str] | None = None, aws: Aws | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hosted factory floors on AWS Lambda: make one, list them, update them, see what one costs, take one away.")
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("list", help="the floors on Lambda in this account and region")
    one = sub.add_parser("image", help="build and push the Lambda container for a version (run at a checkout of that version)")
    one.add_argument("version")
    new = sub.add_parser("create", help="make a floor, or carry on making one")
    new.add_argument("name", help="short name for the floor: lower-case letters, digits, dashes")
    new.add_argument("--repo", required=True, action="append", help="OWNER/REPO; give it again for each further project the floor serves")
    new.add_argument("--client-id", required=True, help="the GitHub App's public client id")
    new.add_argument("--version", required=True)
    new.add_argument("--decide", action="store_true", help="let people decide from the floor")
    new.add_argument("--secret", default="", help="the name or ARN of the Secrets Manager secret holding the GitHub App's client secret: turns on signing in by one click")
    new.add_argument("--copies", type=int, default=COPIES, help=f"how many copies may run at once (default {COPIES})")
    new.add_argument("--memory", type=int, default=MEMORY, help=f"MB of memory for each copy (default {MEMORY})")
    new.add_argument("--timeout", type=int, default=TIMEOUT, help=f"seconds one run may take, a reading of GitHub among them (default {TIMEOUT})")
    new.add_argument("--own-key", action="store_true", help="give the floor a KMS key of its own (about a dollar a month) and not the one key the floors here share")
    new.add_argument("--plain-trust", action="store_true", help="make the role one Lambda may take without the condition on the account. Only if `create` has said Lambda would not take "
                     "the role as this tool makes it (docs/SERVERLESS.md)")
    new.add_argument("--plan", action="store_true", help="ask AWS nothing and make nothing: print every aws command a first `create` would run, in order")
    up = sub.add_parser("update", help="change floors' version, whether one lets people decide, one's projects, its secret, or which key it locks with")
    up.add_argument("names", nargs="*")
    up.add_argument("--all", action="store_true")
    up.add_argument("--version")
    up.add_argument("--decide", choices=("on", "off"))
    up.add_argument("--repo", action="append", help="OWNER/REPO; the floor's projects become exactly the ones given")
    up.add_argument("--secret", help="the name or ARN of a Secrets Manager secret, or `none` to take it away")
    which = up.add_mutually_exclusive_group()
    which.add_argument("--shared-key", action="store_true", help="move the floors named to the one KMS key the floors here share. Everybody on them signs in again, once")
    which.add_argument("--own-key", action="store_true", help="give each floor named a KMS key of its own. Everybody on them signs in again, once")
    gone = sub.add_parser("delete", help="take a floor away: its address, its function and its role. What was kept is left")
    gone.add_argument("name")
    bill = sub.add_parser("cost", help="what a floor's own figures come to at list prices")
    bill.add_argument("name")
    bill.add_argument("--days", type=int, default=7)
    for flag, key, words in (("--per-request", "request", "one Lambda request"), ("--per-gb-second", "gb_second", "one GB-second of Lambda"), ("--per-read", "read", "one DynamoDB read unit"),
                             ("--per-write", "write", "one DynamoDB write unit"), ("--per-log-gb", "log_gb", "one GB of logs taken in"), ("--key-month", "key_month", "a KMS key for a month")):
        bill.add_argument(flag, dest=key, type=float, default=PRICES[key], help=f"dollars for {words} (default {PRICES[key]:.10g})")
    args = parser.parse_args(argv)
    aws = aws or Aws()
    try:
        if getattr(args, "version", None) and not floor.VERSION.fullmatch(args.version):
            raise Stop("A version looks like 0.74.0.")
        if getattr(args, "name", None) is not None and not floor.NAME.fullmatch(args.name):
            raise Stop("A floor's name is lower-case letters, digits and dashes, starting with a letter.")
        if args.what == "list":
            return show(aws)
        if args.what == "image":
            return image(aws, args.version)
        if args.what == "delete":
            return delete(aws, args.name)
        if args.what == "cost":
            if not 1 <= args.days <= 60:
                raise Stop("--days is from 1 to 60.")
            return cost(aws, args.name, args.days, {key: getattr(args, key) for key in PRICES})
        if args.what == "update":
            if args.all and args.names:
                raise Stop("Name floors, or give --all: not both.")
            return update(aws, args.names, args.all, args.version, None if args.decide is None else args.decide == "on", floor.checked_repos(args.repo) if args.repo else None,
                          KEEP if args.secret is None else None if args.secret == "none" else args.secret, "shared" if args.shared_key else "own" if args.own_key else KEEP)
        if not floor.CLIENT.fullmatch(args.client_id):
            raise Stop("--client-id is the GitHub App's public client id (it starts with Iv), not a secret.")
        if not (1 <= args.copies <= 100 and 128 <= args.memory <= 3008 and 30 <= args.timeout <= 900):
            raise Stop("--copies is from 1 to 100, --memory from 128 to 3008 (MB), --timeout from 30 to 900 (seconds).")
        if args.plan:
            region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
            if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", region):
                raise Stop("--plan asks AWS nothing, so it cannot ask your profile which region: set AWS_REGION.")
            say = aws.say
            say(f"What `create {args.name}` would run in an account where nothing of this floor is there yet. NOTHING IS ASKED OF AWS AND NOTHING IS MADE.")
            say(f"The account is written {Pretend.ACCOUNT}, the key KEY-ID and the address url-id: AWS says what those are as each is made. Where a real run finds a thing there already, it leaves it and goes on.")
            aws = Aws(run=Pretend(say, region), say=lambda text: say("     (it would say: " + text.replace("\n", " ") + ")"), sleep=lambda seconds: None)
        return create(aws, args.name, floor.checked_repos(args.repo), args.client_id, args.version, args.decide, None if args.secret in ("", "none") else args.secret, args.copies, args.memory, args.timeout, args.plain_trust, args.own_key)
    except Stop as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
