#!/usr/bin/env python3
"""Hosted factory floors on AWS Lambda: set up, updated and taken away the same way every time. docs/SERVERLESS.md.

One floor is one function running the Open Factory Floor app (factory/on_lambda.py) at a public address: its Lambda FUNCTION
URL, or (`--address`) an address of its own, such as https://floor.example.com, through an API Gateway HTTP API, and
then no function URL at all. It runs while somebody is asking and costs nothing while nobody is. Everything it must
remember is outside it: a DynamoDB table of its own, its own folder of the kept bucket, and a KMS key that locks every token
in the table. hosting/aws_floor.py is the same thing for a floor that is always on (App Runner); this reuses its
bucket, its keys, its images and its rules.

    python3 hosting/aws_serverless.py image 0.74.0
    python3 hosting/aws_serverless.py create shop --repo OWNER/REPO [--repo …] --client-id Iv23... --version 0.74.0 \\
                                                  [--decide] [--secret NAME [--sign-in-auto on]] [--builder-commits COMMITS] [--own-key] [--address https://NAME --zone ZONE] [--plan]
    python3 hosting/aws_serverless.py create shop --projects store [--not-served-link URL] --client-id Iv23... --version 0.99.0 [… as above]
    python3 hosting/aws_serverless.py switch shop --zone ZONE [--was VALUE] [--plan]
    python3 hosting/aws_serverless.py update [shop …|--all] [--version 0.75.0] [--decide on|off] [--repo …] [--secret NAME|none] [--theme NAME]
    python3 hosting/aws_serverless.py update shop --projects store --plan|--records-checked
    python3 hosting/aws_serverless.py update shop --projects list --repo OWNER/REPO [--repo …] [--plan]
    python3 hosting/aws_serverless.py update shop --not-served-link URL|none
    python3 hosting/aws_serverless.py update shop --sign-in-auto on|off
    python3 hosting/aws_serverless.py update shop --measure-readings on|off
    python3 hosting/aws_serverless.py update shop --github-news on|off --check-often on|off
    python3 hosting/aws_serverless.py update shop --stored-copy on|off
    python3 hosting/aws_serverless.py update shop --feed shadow --receiver FUNCTION --feed-installations N --feed-accounts N
    python3 hosting/aws_serverless.py update shop --feed off --receiver FUNCTION
    python3 hosting/aws_serverless.py update shop --roles on --service NAME | --roles off
    python3 hosting/aws_serverless.py update shop --reader FUNCTION|off [--receiver FUNCTION]
    python3 hosting/aws_serverless.py update shop --app-slug SLUG | --no-app-slug
    python3 hosting/aws_serverless.py update shop --account https://account.example.com/setup | --no-account
    python3 hosting/aws_serverless.py update shop --builder-commits COMMIT[,COMMIT…]|none
    python3 hosting/aws_serverless.py update shop --shared-key | --own-key
    python3 hosting/aws_serverless.py list
    python3 hosting/aws_serverless.py writer shop
    python3 hosting/aws_serverless.py cost shop [--days 7]
    python3 hosting/aws_serverless.py delete shop

It drives the `aws` command you are already signed in with (AWS_PROFILE and AWS_REGION choose the account and the
region), and `docker` for `image`. It holds no secret and makes none. Everything it makes is named
`factory-floor-…` (a certificate, a custom domain and a record: by the address) and tagged project=factory where
AWS takes a tag, and it changes or removes nothing that is not, but for the one record `switch` replaces, which
hosting/aws_floor.py wrote.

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

`create … --address https://NAME --zone ZONE` gives the floor an address of its own, a name in a Route 53 zone of
this account, and no function URL. Asked first, beside the rest: the zone (public, and the name's), and anything of
the floor's certificate, API or custom domain that is there and is not this tool's or not as it makes it, or
anything else that may call the function. Then made, in this order: the certificate for the name (ACM, in the
floor's own region, proved by a record written to the zone, and waited for ten minutes at most: run again, it
carries on); the key, the bucket, the table, the log group, the role and its leave (the key's held to NAME); the
function, told its address as it is made, and its limits; the HTTP API (its own execute-api address switched off),
its Lambda integration (payload format 2.0), its `$default` route and its `$default` stage (RATE requests a
second, BURST at once); the leave for that API, and nothing else, to call the function; the API's custom domain
and its mapping; and LAST the name, an alias to the API. A name that already has a record is never written over:
`create` stops before it, says what it says and how to look at the new floor first, and `switch` is what changes it.

`switch NAME --zone ZONE` takes the address over from an always-on floor of ours (hosting/aws_floor.py): it
replaces the one record the name has, a CNAME to that floor's App Runner service and nothing else, with the alias,
in one Route 53 change, only in the zone the floor was made in. It prints, last, the `hosting/aws_floor.py pause`
command to run at once (until the always-on floor is paused, a reading on it writes the history over what this
floor adds), and how to put the address back, in order: pause, resume, then the one Route 53 command.

`--secret` names a secret that is already in AWS Secrets Manager (the GitHub App's client secret, for signing in
by one click). This tool never reads it: it asks only whether it is there, tells the function its name
(FACTORY_SIGN_IN_SECRET_FROM), and gives the function's role leave to read that one secret. The function reads it
itself as it starts (factory/secret.py).

`delete NAME` removes the function, its address and its role (and for an address of its own: the name, while it
still leads to this floor's API, and never while an always-on floor of ours still claims the address: then it
refuses, changes nothing, and prints how to put the address back first; the mapping, the custom domain, the API; the certificate, when ACM says nothing
else uses it, and the record that proved the name for it, when no other certificate here is for that name). It leaves the table, the folder of the bucket, the
key (its own, or the shared one, even when no floor is left that uses it) and the log group, and says so: they
hold what was kept, and a key cannot be brought back.

`cost NAME` reads the function's own figures from CloudWatch and prints what they come to at list prices.

A FLOOR THAT SERVES THE PROJECTS KEPT AS RECORDS IN ITS STORE (`create NAME --projects store`, in place of
`--repo`): its function is given FACTORY_PROJECTS=store and no repository, and whoever runs the floor adds and
removes projects while it runs, one record each (`.venv/bin/python -m factory.served`). Everything else is made as for any
floor. `update --projects store` moves a floor given its projects to this kind, and `--projects list --repo …` moves it
back (`move_projects`): one change of its settings each way. This tool reads and writes no record, so `--plan` prints the
commands that do, and the move is refused without `--records-checked`. `writer NAME` prints, and only prints, the IAM
policy that lets something else add and remove that floor's projects and nothing more.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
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
# of a service that is not named. It writes one thing in a floor's table, the builder commits it trusts. (Beside these it asks the `aws` command which version it is, CLI_ASK: once, as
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
    "dynamodb": ("describe-table", "list-tags-of-resource", "describe-time-to-live", "create-table", "update-time-to-live",
                 "put-item"),                    # one item and no other, in a floor's own table: the builder commits it trusts (`commits_ask`, which `Aws` holds it to)
    "iam": ("get-role", "list-role-policies", "list-attached-role-policies", "create-role", "put-role-policy", "update-assume-role-policy", "delete-role-policy", "delete-role"),
    "logs": ("describe-log-groups", "list-tags-for-resource", "create-log-group", "put-retention-policy"),
    "cloudwatch": ("get-metric-statistics",),
    # For a floor at an address of its own (`create --address`): its certificate, its API and the name in the zone.
    "acm": ("list-certificates", "list-tags-for-certificate", "describe-certificate", "request-certificate", "delete-certificate"),
    "apigatewayv2": ("get-apis", "get-integrations", "get-routes", "get-stages", "get-domain-name", "get-api-mappings", "create-api", "create-integration", "create-route",
                     "create-stage", "create-domain-name", "create-api-mapping", "delete-api-mapping", "delete-domain-name", "delete-api"),
    "route53": ("get-hosted-zone", "list-resource-record-sets", "change-resource-record-sets"),
    # Only looked at, by `switch`: is the record it replaces the one an always-on floor of ours stands behind?
    "apprunner": ("list-services", "describe-service", "describe-custom-domains"),
}
# The function's settings this tool gives, reads and sends back. Of any other it keeps the name alone, never the value.
SETTINGS = ("FACTORY_HOSTED", "FACTORY_SIGN_IN", "GITHUB_REPOSITORY", "GITHUB_REPOSITORIES", "FACTORY_DECIDE", "FACTORY_LET_IN", "FACTORY_KEEP", floor.KEY_VAR, "FACTORY_STORE", "FACTORY_SIGN_IN_SECRET_FROM", floor.THEME_VAR,
            "FACTORY_SETUP_GUIDE", "FACTORY_PROJECTS", "FACTORY_NOT_SERVED_LINK", "FACTORY_SIGN_IN_AUTO", "FACTORY_BUILDER_COMMITS",
            "FACTORY_MEASURE_READINGS", "FACTORY_APP_SLUG", "FACTORY_ACCOUNT", "FACTORY_GITHUB_NEWS", "FACTORY_CHECK_OFTEN", "FACTORY_COPY", "FACTORY_ROLES", "FACTORY_AI_KEYS", "FACTORY_AI_MODEL",
            "FACTORY_AGENTS", "FACTORY_AGENTS_SINCE", "FACTORY_GITHUB_FEED", "FACTORY_FEED", "FACTORY_FEED_ACCOUNTS", "FACTORY_SIGN_UPS", "FACTORY_READER")       # (FACTORY_SETUP_GUIDE only ever put there by hand: the tool keeps it and sends it back, and never sets it)

# A FLOOR THAT SIGNS PEOPLE IN BY ITSELF (`--sign-in-auto on`: docs/APP.md, "Signing in by itself"). Only with one click
# (`--secret`), which is what it begins; the app refuses to start with it otherwise.
AUTO = "FACTORY_SIGN_IN_AUTO"                    # its one value here is `on`: off is the setting taken away
# MEASURING READINGS (`update NAME --measure-readings on|off`, from 0.143.0: docs/APP.md, "Measuring what a reading is
# made of"). On, the floor writes a few lines to its log for each reading, naming the project read: meant to be switched
# on briefly, to measure, and off again. Never at create, never for --all; `list` says so beside a floor that has it on.
MEASURE = "FACTORY_MEASURE_READINGS"             # its one value here is `1`: off is the setting taken away
# TOLD WHAT GITHUB SAYS (`update NAME --github-news on|off`, from 0.146.0: docs/SERVERLESS.md, "Told by GitHub"). On, the
# floor reads the marks that the function which takes GitHub's deliveries (factory/github_events.py) leaves in a table of
# their own, and its role may read that table and nothing more. This tool makes neither that function nor that table yet:
# turning it on is refused until the table is there. Neither at create nor for --all; `list` says which floors have it.
# ASKING OFTEN (`--check-often on|off`, from 0.147.0): an open page asks the floor every few seconds, and goes with it. Only
# where that one question has a route and a limit of its own on the floor's API: within the whole API's (RATE) a few open
# pages would use it up for everybody. The route is made by hand (docs/SERVERLESS.md); `on` is refused until it is there. A
# floor older than 0.147.0 answers 404 to what comes by that route, and its open pages stop updating, whether or not they
# ask often: so no `update` leaves a floor on such a version while its API has the route (`route_fits`), and `list` says so.
NEWS, OFTEN = "FACTORY_GITHUB_NEWS", "FACTORY_CHECK_OFTEN"
NEWS_SINCE = "0.146.0"
OFTEN_SINCE = "0.147.0"
VERSION_ROUTE = "GET /api/v1/projects/{owner}/{repo}/version"      # as factory/on_lambda.py names it
NEWS_LEAVE = "read-github-news"                  # with COPY_LEAVE and ROLES_LEAVE, the leaves a floor's role may carry that `create` does not give (LEAVES)
# THE STORED COPY (`--stored-copy on|off`, from 0.155.0: docs/SERVERLESS.md, "The stored copy"). On, the floor keeps what GitHub
# last said of each project (factory/copied.py) in a table of its own, which this tool makes, as it makes the floor's
# (`ensure_table`), with leave to get, put and delete there and nothing more. Off, the setting and the leave go, and the
# table is left, with what is in it: the tool says for how long (COPY_LASTS), and how to delete it. Neither at create nor for --all.
COPY = "FACTORY_COPY"
COPY_SINCE = "0.155.0"
COPY_LEAVE = "keep-the-copy"
# THE FEED (`--feed off|shadow --receiver FUNCTION`: docs/SERVERLESS.md, "The feed"). The function that takes GitHub's
# deliveries (made by hand: this tool does not make it) keeps the few fields of each that the page is drawn from in a table
# of their own, and the floor compares them with what GitHub answers. This tool makes the table, gives the floor's role and
# the receiver's one leave each on it, and sets both. `shadow` is refused unless the receiver is this floor's, runs a version
# that has the feed, and is held to two copies at once (so that a flood starts no more, whoever it is from: what it keeps is counted in the table). Both are given the
# list of accounts: only their projects have a feed, and a stored copy kept twelve months, whoever else is on the floor. THE RECEIVER'S IMAGE AND ITS COPIES ARE CHANGED BY HAND, by the commands this
# prints. The receiver is also given the table of stored copies, with leave to DELETE there and nothing more (the owner's word, 31
# December 2026): GitHub tells it, and nobody else, that a project was taken away. Off, the receiver stops first and keeps its leaves and
# both tables' names, so that what is taken away still goes from them.
FEED, FEED_TABLE = "FACTORY_FEED", "FACTORY_GITHUB_FEED"
SIGN_UPS = "FACTORY_SIGN_UPS"                    # asked for by 0.159.0 and 0.159.1 alone: read by nothing now, and taken off
FEED_INSTALLATIONS, FEED_ACCOUNTS = "FACTORY_FEED_INSTALLATIONS", "FACTORY_FEED_ACCOUNTS"
FEED_SINCE, RECEIVER_SINCE = "0.159.2", "0.159.3"      # the floor, once it is given the accounts; the receiver, once it deletes the copy of what is taken away
FEED_LEAVE = "keep-the-feed"                     # on the floor's role and on the receiver's
FORGET_LEAVE = "forget-a-copy"                   # on the receiver's alone: to delete a stored copy, and nothing else (`forget_leave`)
RECEIVER_COPIES = 2
RECEIVER_SECONDS = 60                            # ...and how long one delivery may take it. GitHub stops waiting after ten, and it goes on
COPY_LASTS = "up to 14 days, or twelve months where its account was on the feed's list"      # factory/fields.py ALONE and DAYS: each copy ends as it was last written
NUMBERS = re.compile(r"[1-9][0-9]{0,18}(?:,[1-9][0-9]{0,18})*")
# The receiver's settings, as factory/github_events.py has them. Lambda replaces them whole, so one with any other is refused.
RECEIVER_SETTINGS = ("FACTORY_HOSTED", "FACTORY_STORE", "FACTORY_GITHUB_NEWS", "FACTORY_GITHUB_APP", "FACTORY_GITHUB_INSTALLATIONS", "FACTORY_GITHUB_SECRET_FROM",
                     FEED_TABLE, FEED, FEED_INSTALLATIONS, FEED_ACCOUNTS, COPY, "FACTORY_READER")
Feeding = collections.namedtuple("Feeding", "on receiver installations accounts")
# THE READER (`update NAME --reader FUNCTION|off`, from 0.160.21: docs/READER.md). The floor is told its reader's name, and with
# `--receiver` the function that takes its deliveries is too. Neither gets a leave: who may start the reader is the reader's own permission.
READER, READER_SINCE = "FACTORY_READER", "0.160.21"
Reading = collections.namedtuple("Reading", "function receiver")      # `function` None: off. `receiver` None: the floor's own function alone
# ROLES (`update NAME --roles on --service SERVICE | --roles off`, from 0.154.0: docs/SERVERLESS.md, "Roles"). The floor is
# told the account service's function for roles (factory/roles.py), and its role gets one leave more: to read that
# service's marks. THE LEAVE TO CALL THE FUNCTION IS NOT GIVEN HERE: it is the function's own permission, which the
# account service's tool gives and takes away, so that there is one such leave and not two. A WRONG NAME WOULD READ AS "OFF" FOR EVERYBODY (another table has no
# marks in it), so none is taken on trust: the service's own function, which writes the marks, must say it adds to THIS
# floor and which table is its own; the function for roles must read that same table, and let this floor's role, and
# nothing else, call it (`roles_fits`). The leave names that one table: a name put in the setting by hand is refused by
# AWS, which the floor takes as "could not be checked", never as "off". Neither at create nor for --all.
ROLES, ROLES_SINCE = "FACTORY_ROLES", "0.151.0"
SERVICE = re.compile(r"[A-Za-z0-9_-]{3,58}")     # what factory/roles.py FUNCTION takes before "-roles" (tests keep the two in step)
MARKS = "signup|roleson/"                        # how a mark's name begins in the service's table (factory/roles.py SPACE, Roles.ask)
ROLES_LEAVE = "read-role-marks"                  # as NEWS_LEAVE: `create` does not give it
# PEOPLE'S OWN AI KEYS (`update NAME --ai-keys KEY|off`, from 0.160.31: docs/SERVERLESS.md, "People's own AI keys"). The floor locks what
# people paste in with one KMS key that a person made for this alone: never the key its sign-ins are locked with. This tool makes no such key.
AI_KEYS, AI_KEYS_SINCE, AI_KEYS_LEAVE = "FACTORY_AI_KEYS", "0.160.31", "lock-ai-keys"
# LETTING PEOPLE'S AGENTS IN (`update NAME --agent-routes`, then `update NAME --agents on|off`: docs/YOUR_AGENTS.md). Agents
# come by two routes of their own on the floor's API, each with a limit of its own, so that they cannot use up what the
# whole floor may be asked. `--agent-routes` makes the two and nothing else. THEIR LIMITS ARE GIVEN BY HAND: the ask for
# that is not on this tool's list (ASKS), so it prints the command, with the limits other routes have now. `--agents on`
# is refused until both routes and both limits are there. A later change of the stage, by hand, may drop them: `list` and
# every `update` say so (`agents_loose`). Neither at create nor for --all; `list` says which floors have it. FACTORY_AGENTS_SINCE is only ever put there by hand: the tool keeps it and sends it back, and never sets it.
AGENTS = "FACTORY_AGENTS"                        # its one value here is `on`: off is the setting taken away
AGENTS_SINCE = "0.157.0"
AGENT_ROUTES = ("POST /mcp", "GET /agent/{proxy+}")      # as factory/on_lambda.py names them
AGENT_LIMITS = {"POST /mcp": {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 5},      # what the printed command gives each. At once: few, because COPIES
                "GET /agent/{proxy+}": {"ThrottlingRateLimit": 1, "ThrottlingBurstLimit": 3}}      # run at once and people's pages need them too. Any under the whole floor's (RATE, BURST) is taken
BOTH_LIMITS = ("ThrottlingRateLimit", "ThrottlingBurstLimit")
# THE REPOSITORIES LISTING'S TWO LINKS (`update NAME --app-slug SLUG` / `--account ADDRESS`, from 0.144.0: docs/APP.md,
# "Every repository you can reach"). The GitHub App's slug, for GitHub's page to install it on another account; and an
# account service's setup page, where "Set it up" hands over. Each held to the app's own form (`slug_fits`,
# `account_fits`); an empty value or --no-app-slug / --no-account takes it away. Never at create, never for --all.
SLUG, ACCOUNT = "FACTORY_APP_SLUG", "FACTORY_ACCOUNT"
SLUG_RULE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")      # the very pattern of factory/app.py's APP_SLUG (tests keep the two in step)
AUTO_SINCE = "0.103.0"                           # the first version that has it (an older one does not look at the setting, and shows the button)

# THE BUILDER COMMITS A FLOOR TRUSTS (`--builder-commits`: docs/REQUESTS.md, "What the page needs of the project"). The
# Request page sends only where a project's builder is at a version it knows. From 0.160.35 the floor's image holds every
# released one up to its own (aws_floor.image puts them there), so a floor needs none of these: they are an extra, for
# a commit that is not on the main line, or an older floor; and an empty list (`none`) has a floor trust nothing at all,
# its image's included. They are kept in the floor's own
# table (0.160.28): there is a new one with nearly every release, and a function's settings may hold 4 KB in all. The
# setting they were in before is taken away once they are in the table.
COMMITS_ITEM, COMMITS_SINCE = "settings/builder-commits", "0.160.28"      # factory/intake.py's COMMITS_ITEM (a test keeps the two in step), and the first version that reads it
BUILDERS = "FACTORY_BUILDER_COMMITS"
COMMIT = re.compile(r"[0-9a-f]{40}")
BUILDERS_WORDS = ("--builder-commits takes the full commit ids of the builder versions the floor's Request page may trust (v0.127.0 or later): each 40 characters of 0-9 and "
                  "a-f, in small letters, separated by commas or spaces, such as 0123…(40 characters),4567…(40 characters). `--builder-commits none` has it trust none.")


def builders_fit(given: str) -> str | None:
    """The commits as the floor is given them (commas between, each once, in the order given), or None when anything in
    `given` is not a full commit id: the very rule of factory/intake.py's Page.trusted, which takes a setting with
    anything else in it as trusting nothing, so such a value is refused here rather than sent."""
    said = str(given or "").replace(",", " ").split()
    if not said or not all(COMMIT.fullmatch(c) for c in said):
        return None
    return ",".join(dict.fromkeys(said))


def commits_ask(table: str, host: str, commits: list[str]) -> tuple:
    """The one thing this tool ever writes in a table: a floor's builder commits, as factory/store.py keeps an item."""
    text = json.dumps({"commits": commits}, separators=(",", ":"))
    return ("dynamodb", "put-item", "--table-name", table, "--item",
            json.dumps({"name": {"S": host + "|" + COMMITS_ITEM}, "value": {"S": text}, "version": {"S": hashlib.sha256(text.encode()).hexdigest()[:16]}}))


def is_commits_ask(asked: tuple) -> bool:
    """Is this that, and nothing else: that item, whole commit ids, and a floor's own table (never its inbox, its copies or its feed)?"""
    try:
        table, item = asked[3], json.loads(asked[5])
        host, commits = item["name"]["S"].split("|")[0], json.loads(item["value"]["S"])["commits"]
        return bool(table.startswith(PREFIX) and floor.NAME.fullmatch(table[len(PREFIX):]) and not table.endswith(("-inbox", "-copy", "-feed")) and floor.ADDRESS.fullmatch("https://" + host)
                    and all(COMMIT.fullmatch(c) for c in commits) and tuple(asked) == commits_ask(table, host, commits))
    except (IndexError, KeyError, TypeError, ValueError, AttributeError):
        return False


def commits_fit(version: str, name: str, nothing: str) -> None:
    """The list is put in the table, and the setting taken away, only for a floor that will read the table."""
    found = version_of(version)
    if found is None or found < version_of(COMMITS_SINCE):
        raise Stop((f"Which version {name} runs cannot be told ({version})" if found is None else f"{name} would run version {version}")
                   + f", and only {COMMITS_SINCE} or later reads its builder commits from its table: with the setting taken away, an older one would send from no project. {nothing} "
                     f"Give --version {COMMITS_SINCE} or later in the same run.")


def keep_commits(aws, name: str, address: str, builders: str | None) -> None:
    found = floor.ADDRESS.fullmatch(address or "")
    if not found:
        raise Stop(f"{name} has no address yet, so its builder commits cannot be kept: finish it with `create` and the same words first.")
    aws(*commits_ask(table_name(name), found.group(1), builders.split(",") if builders else []))


# A FLOOR THAT SERVES THE PROJECTS KEPT AS RECORDS IN ITS STORE (`create --projects store`; docs/SERVERLESS.md).
PROJECTS, LINK = "FACTORY_PROJECTS", "FACTORY_NOT_SERVED_LINK"
STORED = "store"                                 # FACTORY_PROJECTS's one value
STORED_SINCE = "0.99.0"                          # the first version that serves the records (0.98.0 refuses the setting at start)
STORED_WORDS = "the projects kept as records in its store"
RECORD_ACTIONS = ("dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem")      # all that `.venv/bin/python -m factory.served` asks of the table: show and remove read, put writes, remove deletes
RECORD_FAMILY = "project/"                       # factory/served.py PREFIX: every record's name, after the floor's address and "|"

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
    "gateway_request": 1.00 / 1_000_000,         # API Gateway, an HTTP API: one request (the first 300 million a month; one of up to 512 kB counts once).
                                                 # As remembered in December 2026, not checked since: https://aws.amazon.com/api-gateway/pricing/
}


# AN ADDRESS OF ITS OWN (`create --address https://NAME --zone ZONE`). The function then has no URL at all: it is
# reached through an API Gateway HTTP API whose custom domain is NAME, and the API is the only thing that may call it.
GATEWAY = "apigateway.amazonaws.com"             # who may call such a floor's function: API Gateway, for this one API (`gateway_leave`)
GATEWAY_SID = "FactoryFloorGateway-"             # the leave's name, with the API's id after it
DEFAULT = "$default"                             # the one route and the one stage: the path then reaches the function as the browser sent it
RATE, BURST = 5, 25                              # requests a second the API takes, and how many at once above that: a page opened is seven at once, a
                                                 # person waiting asks every few seconds. Past it the API answers 429 itself, and nothing is run or paid for but the ask
GATEWAY_WAIT = 30_000                            # ms: the longest an HTTP API waits for the function (and AWS's limit for one)
CERT_TRIES, CERT_EVERY = 60, 10                  # the certificate is waited for ten minutes, asked every ten seconds; then `create` stops and carries on when run again
KEY_TYPES = ("RSA_1024", "RSA_2048", "RSA_3072", "RSA_4096", "EC_prime256v1", "EC_secp384r1", "EC_secp521r1")      # every kind ACM lists when asked (by default it lists some only)
URL_ADDRESS = re.compile(r"https://[a-z0-9]+\.lambda-url\.[a-z]{2}(?:-[a-z]+)+-\d\.on\.aws")      # a function URL's own address
NOT_A_NAME = re.compile(r".*\.(?:on\.aws|amazonaws\.com|awsapprunner\.com)")      # AWS's own names: never an address of a floor's own


def condition_of(one: dict) -> dict:
    """A statement's condition with each key's name in small letters. IAM takes a condition key's name in any case
    (`AWS:SourceArn` and `aws:sourcearn` are one key), so what is read back is compared without it."""
    held = one.get("Condition") if isinstance(one, dict) else None
    if not isinstance(held, dict):
        return held
    return {op: ({str(k).lower(): v for k, v in keys.items()} if isinstance(keys, dict) else keys) for op, keys in held.items()}


class NotOurs(Stop):
    """Something of a floor's name is there, and this tool did not make it."""


class Aws(floor.Aws):
    """The `aws` command, as aws_floor.Aws has it, held to this tool's own list (ASKS) and to nothing else."""
    asks = ASKS

    def __call__(self, *args: str, **how):
        if args[:2] == ("dynamodb", "put-item") and not is_commits_ask(args):
            raise Stop("This tool writes one thing in a table, the builder commits a floor trusts, in that floor's own table: it writes nothing else there. Nothing was sent.")
        return super().__call__(*args, **how)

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


def version_of(text) -> tuple | None:
    """A version as numbers, to be compared as numbers (0.100.0 is later than 0.99.0); None for anything that is not
    three numbers (an image tagged by hand, `dev-lambda`, has no version this tool can read)."""
    return tuple(int(n) for n in text.split(".")) if isinstance(text, str) and floor.VERSION.fullmatch(text) else None


def link_fits(address: str) -> bool:
    """Would the app take this as FACTORY_NOT_SERVED_LINK? The very rule of factory/app.py's `setup_guide`, which
    `not_served_link` applies (tests/test_hosting_serverless.py keeps the two in step): https, a name, no user name
    or password, nothing but printable ASCII (no spaces, no unseen characters, no backslash), at most 500
    characters. Repeated here so that this tool loads nothing of the app."""
    if not address or len(address) > 500 or not all(0x21 <= ord(c) <= 0x7e and c != "\\" for c in address):
        return False
    try:
        found = urllib.parse.urlsplit(address)
        found.port                                       # (a port that is not a number is refused here)
    except ValueError:
        return False
    return found.scheme == "https" and bool(found.hostname) and "@" not in found.netloc


def slug_fits(slug: str) -> bool:
    """Would the app take this as FACTORY_APP_SLUG? factory/app.py's APP_SLUG and its length, repeated here so that this
    tool loads nothing of the app (tests/test_hosting_serverless.py keeps the two in step)."""
    return bool(slug) and len(slug) <= 100 and bool(SLUG_RULE.fullmatch(slug))


def account_fits(address: str) -> bool:
    """Would the app take this as FACTORY_ACCOUNT? factory/app.py's `account_page`: as `link_fits`, and with no query
    or fragment (the page adds the repository as the query)."""
    if not link_fits(address) or "?" in address or "#" in address:
        return False
    found = urllib.parse.urlsplit(address)
    return not (found.query or found.fragment)


SLUG_WORDS = "--app-slug takes the GitHub App's slug, as in https://github.com/apps/SLUG: small letters, digits and single dashes between them, at most 100 characters."
ACCOUNT_WORDS = ("--account takes the https address of an account service's setup page, such as https://account.example.com/setup: a name after https://, no user name, "
                 "password, query or fragment, plain ASCII with no spaces, at most 500 characters.")


LINK_WORDS = ("--not-served-link takes the https address of a page saying how to have a project served on the floor, such as https://example.com/served/: a name after https://, "
              "no user name or password, plain ASCII with no spaces, at most 500 characters (the floor itself takes nothing else).")


def stored_fits(version: str, name: str) -> None:
    """A floor that serves the records needs a version that does: refused here, before anything is changed. A floor
    running an image whose version cannot be read (not three numbers) is refused as well, in words that say so: this
    tool cannot tell what it serves, so it leaves it alone unless --version moves it to one it can."""
    if version_of(version) is None:
        raise Stop(f"{name} runs an image whose version this tool cannot read (its tag is not three numbers, such as {STORED_SINCE}), so it cannot tell whether "
                   f"that image serves {STORED_WORDS}. Nothing was changed: give --version {STORED_SINCE} or later to move it to a version this tool can read, "
                   "or change it by hand.")
    if version_of(version) < version_of(STORED_SINCE):
        raise Stop(f"{name} would run version {version}, which does not serve {STORED_WORDS}: that came with {STORED_SINCE}. "
                   f"Nothing was changed. Give --version {STORED_SINCE} or later.")


def auto_fits(version: str, name: str) -> None:
    """A floor told to sign people in by itself needs a version that does: refused here, before anything is changed
    (an older one would start, ignore the setting and show the button, which is not what was asked for)."""
    if version_of(version) is None or version_of(version) < version_of(AUTO_SINCE):
        raise Stop(f"{name} would run version {version}, which does not sign people in by itself: that came with {AUTO_SINCE}. Nothing was changed. Give --version {AUTO_SINCE} or later as well.")


def news_name(name: str) -> str:
    """The table the marks of a floor's deliveries are in: its own, apart from the floor's."""
    return table_name(name) + "-inbox"


def news_fits(aws: Aws, one: dict, version: str, told, account: str) -> None:
    """Can this floor be told what GitHub says? Refused here, before anything is changed."""
    name = one["name"]
    if one["role"] != role_name(name) or role_there(aws, name, account) is None:
        raise Stop(f"{name} does not run with the role this tool makes ({role_name(name)}). Nothing was changed.")
    if told is not True:
        return
    if not one["stored"]:
        raise Stop(f"{name} serves the projects it was given, and --github-news is only for a floor that serves {STORED_WORDS} (the app refuses to start with it otherwise). Nothing was changed.")
    if version_of(version) is None or version_of(version) < version_of(NEWS_SINCE):
        raise Stop(f"{name} would run version {version}, which cannot be told what GitHub says: that came with {NEWS_SINCE}. Nothing was changed. Give --version {NEWS_SINCE} or later as well.")
    if aws("dynamodb", "describe-table", "--table-name", news_name(name), missing=("ResourceNotFoundException",)) is None:
        raise Stop(f"There is no table {news_name(name)} yet, where GitHub's deliveries are marked. Nothing was changed: docs/SERVERLESS.md, \"Told by GitHub\", says what is made first.")


def copy_name(name: str) -> str:
    """The table of a floor's stored copies: its own, apart from the floor's."""
    return table_name(name) + "-copy"


def copy_fits(aws: Aws, one: dict, version: str, copied, account: str) -> str | None:
    """Can this floor keep the stored copy? Refused here, before anything is changed. -> how its table stands (`table_there`)."""
    name = one["name"]
    if one["role"] != role_name(name) or role_there(aws, name, account) is None:
        raise Stop(f"{name} does not run with the role this tool makes ({role_name(name)}). Nothing was changed.")
    if copied is not True:
        return None
    if not one["stored"]:
        raise Stop(f"{name} serves the projects it was given, and --stored-copy is only for a floor that serves {STORED_WORDS} (the app refuses to start with it otherwise). Nothing was changed.")
    if version_of(version) is None or version_of(version) < version_of(COPY_SINCE):
        raise Stop(f"{name} would run version {version}, which keeps no stored copy: that came with {COPY_SINCE}. Nothing was changed. Give --version {COPY_SINCE} or later as well.")
    return table_there(aws, name, copy_name(name))


def feed_name(name: str) -> str:
    """The table of what GitHub's deliveries said: its own, apart from the floor's and from the stored copies'."""
    return table_name(name) + "-feed"


def receiver_there(aws: Aws, one: dict, fn: str) -> dict:
    """The function that takes this floor's deliveries, as it is now. Refused when it is not this floor's, or has a setting
    that is not known here. It says no setting's value."""
    name, found = one["name"], aws("lambda", "get-function", "--function-name", fn, missing=("ResourceNotFoundException",))
    if found is None:
        raise Stop(f"There is no function {fn} here. Nothing was changed: --receiver is the function that takes GitHub's deliveries (docs/SERVERLESS.md, \"Told by GitHub\").")
    config, uri = found.get("Configuration") or {}, (found.get("Code") or {}).get("ImageUri") or ""
    env = (config.get("Environment") or {}).get("Variables") or {}
    if fn == function_name(name) or env.get(NEWS) != "dynamodb://" + news_name(name) or not one["address"] or env.get("FACTORY_HOSTED") != one["address"]:
        raise Stop(f"{fn} is not the function that takes GitHub's deliveries for {name}. Nothing was changed.")
    unknown = sorted(set(env) - set(RECEIVER_SETTINGS))
    if unknown:
        raise Stop(f"{fn} has settings this tool does not know ({', '.join(unknown)}). Lambda replaces a function's settings whole. Nothing was changed: take them off, or make the change by hand.")
    if (config.get("State") or "Active") not in ("Active", "Inactive") or (config.get("LastUpdateStatus") or "Successful") != "Successful":
        raise Stop(f"{fn} is still being changed. Nothing was changed. Try again when it is ready.")
    return {"name": fn, "env": env, "role": (config.get("Role") or "").rsplit("/", 1)[-1], "version": uri.rsplit(":", 1)[-1].removesuffix(SUFFIX),
            "copies": (found.get("Concurrency") or {}).get("ReservedConcurrentExecutions"), "seconds": config.get("Timeout") or 3}


def feed_fits(aws: Aws, one: dict, version: str, feed: Feeding, copied, account: str) -> tuple[dict, str | None]:
    """Can this floor take the feed (or stop)? Refused here, before anything is changed. -> the receiver, and how the table stands."""
    name = one["name"]
    if one["role"] != role_name(name) or role_there(aws, name, account) is None:
        raise Stop(f"{name} does not run with the role this tool makes ({role_name(name)}). Nothing was changed.")
    receiver = receiver_there(aws, one, feed.receiver)
    if not feed.on:
        return receiver, None
    if not (one["copy"] if copied is KEEP else copied):
        raise Stop(f"{name} keeps no stored copy, which the feed is held against (the app refuses to start with it otherwise). Nothing was changed. Give --stored-copy on as well.")
    if version_of(version) is None or version_of(version) < version_of(FEED_SINCE):
        raise Stop(f"{name} would run version {version}, which takes no list of the feed's accounts: that came with {FEED_SINCE}. Nothing was changed. Give --version {FEED_SINCE} or later as well.")
    if version_of(receiver["version"]) is None or version_of(receiver["version"]) < version_of(RECEIVER_SINCE):
        raise Stop(f"{feed.receiver} runs version {receiver['version']}, which does not delete the stored copy of a project that is taken away: that came with {RECEIVER_SINCE}. Nothing was changed. Move it first: "
                   f"aws lambda update-function-code --function-name {feed.receiver} --image-uri {one['image'].rsplit(':', 1)[0]}:{version}{SUFFIX}")
    if receiver["copies"] != RECEIVER_COPIES:
        raise Stop(f"{feed.receiver} is held to {receiver['copies'] or 'no number of'} copies at once, and a flood of deliveries would start as many as there are. Nothing was changed. Hold it to {RECEIVER_COPIES} first: "
                   f"aws lambda put-function-concurrency --function-name {feed.receiver} --reserved-concurrent-executions {RECEIVER_COPIES}")
    if receiver["seconds"] < RECEIVER_SECONDS:
        raise Stop(f"{feed.receiver} may run for {receiver['seconds']} seconds, and what an account of many projects takes away may take longer to delete. Nothing was changed. Give it {RECEIVER_SECONDS} first: "
                   f"aws lambda update-function-configuration --function-name {feed.receiver} --timeout {RECEIVER_SECONDS}")
    if not receiver["role"] or receiver["role"] == role_name(name):
        raise Stop(f"{feed.receiver} has no role of its own. Nothing was changed.")
    return receiver, table_there(aws, name, feed_name(name))


def feed_leave(aws: Aws, role: str, name: str, account: str, region: str) -> None:
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", FEED_LEAVE, "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], "Resource": f"arn:aws:dynamodb:{region}:{account}:table/{feed_name(name)}"}]}))


def forget_leave(aws: Aws, role: str, name: str, account: str, region: str) -> None:
    """The receiver's leave on the table of stored copies: to delete one by its name, and to be told nothing of what it held.
    NOT dynamodb:DeleteItem: with that, one whose condition fails is answered with the item whole when that is asked for
    (ReturnValuesOnConditionCheckFailure), and AWS has no condition key to refuse it. BatchWriteItem takes no condition and
    answers with nothing it deleted. It could also put, so it may name no attribute but the item's own name: a put of
    anything a floor could read is refused, and one of the name alone leaves nothing there. Nor may it ask what a request
    used, which tells an item's size."""
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", FORGET_LEAVE, "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "dynamodb:BatchWriteItem", "Resource": f"arn:aws:dynamodb:{region}:{account}:table/{copy_name(name)}",
         "Condition": {"ForAllValues:StringEquals": {"dynamodb:Attributes": ["name"]}, "Null": {"dynamodb:Attributes": "false"}, "StringEqualsIfExists": {"dynamodb:ReturnConsumedCapacity": "NONE"}}}]}))


def reader_fits(aws: Aws, one: dict, version: str, reader: Reading) -> dict | None:
    """Refused here, before anything is changed. -> the receiver, when one was named."""
    receiver = receiver_there(aws, one, reader.receiver) if reader.receiver else None
    if reader.function is None:
        return receiver
    if reader.function != function_name(one["name"]) + "-reader":
        raise Stop(f"{one['name']}'s reader is called {function_name(one['name'])}-reader. Nothing was changed.")
    if not one["copy"] or not one["news"]:
        raise Stop(f"{one['name']} must keep the stored copy and be told by GitHub first: --stored-copy on --github-news on. Nothing was changed.")
    for what, runs in ((one["name"], version), *([(receiver["name"], receiver["version"])] if receiver else [])):
        if version_of(runs) is None or version_of(runs) < version_of(READER_SINCE):
            raise Stop(f"{what} would run version {runs}, which knows no reader: that came with {READER_SINCE}. Nothing was changed.")
    return receiver


def with_reader(env: dict, reader: Reading) -> dict:
    return {**{n: v for n, v in env.items() if n != READER}, **({READER: reader.function} if reader.function else {})}


def reader_receiver(aws: Aws, reader: Reading, receiver: dict | None) -> None:
    if receiver is not None and with_reader(receiver["env"], reader) != receiver["env"]:
        aws("lambda", "update-function-configuration", "--function-name", receiver["name"], "--environment", json.dumps({"Variables": with_reader(receiver["env"], reader)}))


def feed_receiver(aws: Aws, name: str, feed: Feeding, receiver: dict) -> None:
    """Have the receiver keep the feed, or stop. Off, it keeps the table's name: what is taken away still goes from it."""
    env = {**receiver["env"], **({FEED_TABLE: "dynamodb://" + feed_name(name), FEED: "shadow", FEED_INSTALLATIONS: feed.installations, FEED_ACCOUNTS: feed.accounts, COPY: "dynamodb://" + copy_name(name)} if feed.on else {FEED: "off"})}
    if env != receiver["env"] and (feed.on or FEED in receiver["env"]):
        aws("lambda", "update-function-configuration", "--function-name", receiver["name"], "--environment", json.dumps({"Variables": env}))


def ai_keys_fit(aws: Aws, one: dict, version: str, named, account: str, region: str) -> str | None:
    """The whole name (ARN) of the key this floor is to lock people's AI keys with (`named`: its alias or ARN; None: none any more). Refused
    here, before anything is changed. It only asks."""
    name = one["name"]
    if one["role"] != role_name(name) or role_there(aws, name, account) is None:
        raise Stop(f"{name} does not run with the role this tool makes ({role_name(name)}). Nothing was changed.")
    if named is None:
        return None
    if not one["address"]:
        raise Stop(f"{name} has no address yet: it was stopped part-way through being made. Nothing was changed: finish it with `create` and the same words first.")
    if version_of(version) is None or version_of(version) < version_of(AI_KEYS_SINCE):
        raise Stop(f"{name} would run version {version}, which keeps no AI keys: that came with {AI_KEYS_SINCE}. Nothing was changed. Give --version {AI_KEYS_SINCE} or later as well.")
    meta = (aws("kms", "describe-key", "--key-id", named, missing=("NotFoundException",)) or {}).get("KeyMetadata") or {}
    whole = floor.KEY_ARN.fullmatch(meta.get("Arn") or "")
    if not whole or (whole.group(2), whole.group(1)) != (account, region):
        raise Stop(f"There is no key called {named} in this account and region. Nothing was changed.")
    if not floor.of_our_kind(meta) or meta.get("KeyState") != "Enabled":
        raise Stop(f"{named} is not a key for this: it must be symmetric, for locking and unlocking, of your own, in this one region, and switched on. Nothing was changed.")
    if meta["Arn"] in (one["key"], alias_arn(aws, SHARED_ALIAS), alias_arn(aws, floor.key_alias(name))):
        raise Stop(f"{named} is the key sign-ins are locked with. People's AI keys have one of their own. Nothing was changed.")
    why = floor.key_opened(aws, meta["Arn"], account)
    if why:
        raise Stop(f"{named} is open to others: {why}. Nothing was changed.")
    return meta["Arn"]


def roles_fits(aws: Aws, one: dict, version: str, service, account: str, region: str) -> None:
    """May this floor ask this account service about roles (`service`: its function's name; None: stop asking)? Refused
    here, before anything is changed. It only asks, and says no setting's value."""
    name = one["name"]
    if one["role"] != role_name(name) or role_there(aws, name, account) is None:
        raise Stop(f"{name} does not run with the role this tool makes ({role_name(name)}). Nothing was changed.")
    if service is None:
        return
    if not one["stored"]:
        raise Stop(f"{name} serves the projects it was given, and --roles is only for a floor that serves {STORED_WORDS} (the app refuses to start with it otherwise). Nothing was changed.")
    if version_of(version) is None or version_of(version) < version_of(ROLES_SINCE):
        raise Stop(f"{name} would run version {version}, which knows no roles: they came with {ROLES_SINCE}. Nothing was changed. Give --version {ROLES_SINCE} or later as well.")
    office = service + "-roles"

    def settings_of(fn: str) -> dict:
        found = aws("lambda", "get-function", "--function-name", fn, missing=("ResourceNotFoundException",))
        if found is None:
            raise Stop(f"There is no function {fn} here. Nothing was changed.")
        return ((found.get("Configuration") or {}).get("Environment") or {}).get("Variables") or {}
    own = settings_of(service)
    if own.get("OWN_STORE") != f"dynamodb://{service}" or own.get("FLOOR_STORE") != f"dynamodb://{table_name(name)}":
        raise Stop(f"{service} is not an account service that adds projects to {name}. Nothing was changed.")
    if settings_of(office).get("OWN_STORE") != own["OWN_STORE"]:
        raise Stop(f"{office} does not read {service}'s own table. Nothing was changed.")
    table = (aws("dynamodb", "describe-table", "--table-name", service, missing=("ResourceNotFoundException",)) or {}).get("Table") or {}
    if table.get("TableStatus") != "ACTIVE" or table.get("KeySchema") != [{"AttributeName": "name", "KeyType": "HASH"}]:
        raise Stop(f"{service}'s table is not there, not ready, or not of the store's shape. Nothing was changed.")
    fn_arn = f"arn:aws:lambda:{region}:{account}:function:{office}"
    leaves = leave_to_call(aws, office)
    if len(leaves) != 1 or not isinstance(leaves[0], dict) or {k: v for k, v in leaves[0].items() if k != "Sid"} != {
            "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{account}:role/{role_name(name)}"}, "Action": "lambda:InvokeFunction", "Resource": fn_arn}:
        raise Stop(f"{office} does not let {name}'s role, and nothing else, call it. Nothing was changed: the account service's own tool gives that leave.")


def roles_policy(account: str, region: str, service: str) -> dict:
    """All that a floor with roles is given: to read a mark, by its name, in the service's table
    (`dynamodb:LeadingKeys`, as `writer_policy` says). Not to call the function for roles: that is the function's own
    permission, which `roles_fits` reads."""
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "ReadRoleMarks", "Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": f"arn:aws:dynamodb:{region}:{account}:table/{service}",
         "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": [MARKS + "*"]}, "Null": {"dynamodb:LeadingKeys": "false"}}}]}


def often_fits(aws: Aws, one: dict, version: str, told) -> None:
    """May this floor's pages ask often? Refused here, before anything is changed. It only asks."""
    name, words = one["name"], "Pages asking every few seconds would use up what the whole floor may be asked, and everybody would be turned away. Nothing was changed. "
    if told is False or (told is KEEP and not one["news"]):
        raise Stop("--check-often on goes with --github-news on: without it there is nothing sooner to see. Nothing was changed.")
    if version_of(version) is None or version_of(version) < version_of(OFTEN_SINCE):
        raise Stop(f"{name} would run version {version}, whose pages may not ask every few seconds: that came with {OFTEN_SINCE}. Nothing was changed. Give --version {OFTEN_SINCE} or later as well.")
    api = api_there(aws, name) if at_own_address(one["env"]) else None
    if api is None:
        raise Stop(f"{name} has no API in front of it, so \"has this project changed?\" cannot have a limit of its own. " + words
                   + "Only a floor at an address of its own (`create --address`) can have one.")
    leads = {r.get("Target") for r in api["routes"] if r.get("RouteKey") == DEFAULT and r.get("Target")}
    route = any(r.get("RouteKey") == VERSION_ROUTE and r.get("Target") in leads and (r.get("AuthorizationType") or "NONE") == "NONE" for r in api["routes"])

    def limited(stage: dict) -> bool:
        limits = (stage.get("RouteSettings") or {}).get(VERSION_ROUTE) or {}
        return stage.get("StageName") == DEFAULT and all(isinstance(limits.get(k), (int, float)) and limits[k] > 0 for k in ("ThrottlingRateLimit", "ThrottlingBurstLimit"))
    if not route or not any(limited(s) for s in api["stages"]):
        raise Stop(f"\"Has this project changed?\" has no limit of its own on {name}. " + words
                   + f"First give its API ({api['id']}) the route `{VERSION_ROUTE}`, leading where $default leads, and give that route a limit: docs/SERVERLESS.md, \"Told by GitHub\", says how.")


def agents_run(name: str, version: str) -> None:
    """Does this version let agents in? One before it answers their two ways in with "nothing at that address"."""
    if version_of(version) is None or version_of(version) < version_of(AGENTS_SINCE):
        raise Stop(f"{name} would run version {version}, which knows no agents: they came with {AGENTS_SINCE}. Nothing was changed. Move it to {AGENTS_SINCE} or later first, or give --version as well.")


def agent_limited(limits) -> bool:
    """A limit of its own, on how many a second and how many at once, both under the whole floor's: and no other setting."""
    if not isinstance(limits, dict) or any(v for k, v in limits.items() if k not in BOTH_LIMITS):
        return False
    rate, burst = (limits.get(k) for k in BOTH_LIMITS)
    return all(type(n) in (int, float) and n > 0 for n in (rate, burst)) and rate < RATE and burst < BURST


def agents_front(aws: Aws, one: dict) -> tuple[dict, str, list[str]]:
    """(the floor's API, where $default leads, which of the agents' routes are not there yet). One that is there and is not
    as it should be stops everything. It only asks."""
    api = api_there(aws, one["name"]) if at_own_address(one["env"]) else None
    if api is None:
        raise Stop(f"{one['name']} has no API in front of it, and agents come by two routes of their own. Nothing was changed. Only a floor at an address of its own (`create --address`) can let them in.")
    leads = {r.get("Target") for r in api["routes"] if r.get("RouteKey") == DEFAULT}
    if len(leads) != 1 or not re.fullmatch(r"integrations/[A-Za-z0-9]+", next(iter(leads)) or ""):
        raise Stop(f"The API of {one['name']} ({api['id']}) has no one place where $default leads. Nothing was changed: finish the floor with `create` and the same words first.")
    target = next(iter(leads))
    for r in api["routes"]:
        if r.get("RouteKey") in AGENT_ROUTES and (r.get("Target") != target or (r.get("AuthorizationType") or "NONE") != "NONE"):
            raise Stop(f"The API of {one['name']} ({api['id']}) has the route `{r['RouteKey']}`, but not leading where $default leads, for anybody. Nothing was changed: "
                       f"take it off first (aws apigatewayv2 delete-route --api-id {api['id']} --route-id {r.get('RouteId')}).")
    return api, target, [key for key in AGENT_ROUTES if key not in {r.get("RouteKey") for r in api["routes"]}]


def limits_by_hand(api: dict) -> str | None:
    """The command that gives the agents' routes their limits, with every limit the API's other routes have now; None when
    both have theirs."""
    held = next((s.get("RouteSettings") or {} for s in api["stages"] if s.get("StageName") == DEFAULT), {})
    if all(agent_limited(held.get(key)) for key in AGENT_ROUTES):
        return None
    whole = {**held, **{key: held[key] if agent_limited(held.get(key)) else AGENT_LIMITS[key] for key in AGENT_ROUTES}}
    return f"aws apigatewayv2 update-stage --api-id {api['id']} --stage-name '{DEFAULT}' --route-settings {shlex.quote(json.dumps(whole))}"


def agents_fit(aws: Aws, one: dict, version: str, clicks: bool) -> None:
    """May this floor let agents in? Refused here, before anything is changed. It only asks."""
    name = one["name"]
    if not one["stored"] or not clicks:
        raise Stop(f"--agents on is only for a floor that serves {STORED_WORDS} and signs people in with one click (the app refuses to start with it otherwise), which {name} is not. Nothing was changed.")
    agents_run(name, version)
    api, _, absent = agents_front(aws, one)
    if absent:
        raise Stop(f"{name}'s API ({api['id']}) has no route `{absent[0]}`" + (f" and no route `{absent[1]}`" if len(absent) > 1 else "") + f". Nothing was changed: `update {name} --agent-routes` first.")
    command = limits_by_hand(api)
    if command:
        raise Stop(f"The agents' routes have no limits of their own on {name}, or not under the whole floor's ({RATE} a second, {BURST} at once), so agents could use up what everybody may ask. "
                   f"Nothing was changed. {BY_HAND}\n  {command}")


BY_HAND = ("Give them by hand, with this, then look that every route still has its limit (`aws apigatewayv2 get-stages --api-id API`): changing a stage may drop the limits of routes it is not "
           "given. This carries those they have now.")


def agents_loose(aws: Aws, one: dict, env: dict) -> str | None:
    """What to say of a floor that lets agents in (by `env`, its settings now) while its API has not both routes, each with
    its limit: they were there when it was turned on, and a change of the stage by hand may have dropped them since. None
    where all is well, or no agent is let in. It only asks, and never stops what called it."""
    if not env.get(AGENTS):
        return None
    name = one["name"]
    try:
        api, _, absent = agents_front(aws, one)
        command = limits_by_hand(api)
    except Stop:
        return f"LOOK AT THIS: {name} lets agents in, and this tool cannot tell whether their two routes have their limits. `update {name} --agent-routes` says why."
    if absent:
        return f"LOOK AT THIS: {name} lets agents in, but its API ({api['id']}) has no route {' and no route '.join(f'`{key}`' for key in absent)}, so what comes that way is refused. `update {name} --agent-routes` makes what is missing."
    if command:
        return f"LOOK AT THIS: {name} lets agents in, but their two routes do not both have a limit of their own under the whole floor's, so agents can use up what everybody may ask. {BY_HAND}\n  {command}"
    return None


def say_loose(aws: Aws, one: dict, env: dict) -> None:
    words = agents_loose(aws, one, env)
    if words:
        aws.say(words)


def agent_routes(aws: Aws, name: str) -> int:
    """`update NAME --agent-routes`: make the two routes agents come by, each only if it is not there, and say how their
    limits are given. They change nothing for anybody: until `--agents on` the floor answers them "nothing at that
    address". Stopped between the two, the same words carry on."""
    one = function_there(aws, name)
    if one is None:
        raise Stop(f"No such floor: {name}")
    if one["state"] not in ("Active", "Inactive") or one["updating"] != "Successful":
        raise Stop(f"{name} is {one['state'].lower()}, and its last change is {one['updating'].lower()}: nothing was changed. Try again when it is ready.")
    agents_run(name, one["version"])
    api, target, absent = agents_front(aws, one)
    for key in absent:
        aws("apigatewayv2", "create-route", "--api-id", api["id"], "--route-key", key, "--target", target)
    aws.say(f"{name}: " + (f"made the route{'s' if len(absent) > 1 else ''} {' and '.join(f'`{key}`' for key in absent)}." if absent else "both routes were there already.") + " The floor answers nothing by them yet.")
    command = limits_by_hand(api)
    aws.say(f"Now their limits. {BY_HAND}\n  {command}\nThen: update {name} --agents on" if command else f"Both have their limits. Next: update {name} --agents on")
    return 0


def agents_over(name: str, one: dict) -> str:
    """What is left to do once a floor no longer lets agents in."""
    return (f" Every agent is refused. The GitHub access kept for them is still in its table, locked: end it with .venv/bin/python -m factory.agents --store dynamodb://{table_name(name)} --hosted {one['address']} off all. "
            "The two routes were left, and lead to \"nothing at that address\": docs/YOUR_AGENTS.md says how to take them off.")


def shut_out(aws: Aws, one: dict, version: str) -> str | None:
    """The API (its id) that sends "has this project changed?" by VERSION_ROUTE to a floor of this version, which would
    answer it 404; None where the version takes it, or no such route is there. Told by the route itself, never by whether
    pages ask often: AWS sends the question by it either way. A version that cannot be read is taken as too old."""
    if not at_own_address(one["env"]) or (version_of(version) or (0,)) >= version_of(OFTEN_SINCE):
        return None
    api = api_there(aws, one["name"])
    return api["id"] if api and any(r.get("RouteKey") == VERSION_ROUTE for r in api["routes"]) else None


def route_fits(aws: Aws, one: dict, version: str) -> None:
    """Would open pages go on updating with the floor on this version? Refused here, before anything is changed."""
    api = shut_out(aws, one, version)
    if api:
        raise Stop(f"{one['name']} would run version {version} while its API ({api}) has the route `{VERSION_ROUTE}`, which a version before {OFTEN_SINCE} answers with \"nothing at that address\": "
                   f"open pages would stop updating, whatever --check-often says. Nothing was changed. Give --version {OFTEN_SINCE} or later, or take that route off the API first: "
                   "docs/SERVERLESS.md, \"Told by GitHub\", says in what order.")


def serving(one: dict) -> str:
    """What a floor serves, in words, after its name: "for" its projects, or "which serves" the records."""
    return "which serves " + STORED_WORDS if one["stored"] else "for " + (", ".join(one["repos"]) or "no project")


def adding(name: str, here: str, region: str) -> str:
    """How to give a floor that serves the records its projects, said once it is made."""
    return (f"It serves {STORED_WORDS}, and there are none yet: until a project has a record, it serves nothing, and somebody who signs in is told that none of their projects is served here. "
            f"For each project: install the GitHub App on its repository (its page on GitHub, Install); find GitHub's number for the repository (`gh api repos/OWNER/REPO --jq .id`); "
            f"give the repository its factory.yml, if it has none; and put its record, from a copy of Open Factory Floor with AWS access that may write the table: "
            f"AWS_REGION={region} .venv/bin/python -m factory.served --store dynamodb://{table_name(name)} --hosted {here} put OWNER/REPO --repo NUMBER --show always|public [--decide]. "
            f"`writer {name}` prints a policy that lets something else add and remove the floor's projects and do nothing more (docs/SERVERLESS.md).")


class Ran:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out if isinstance(out, str) else json.dumps(out), code, err


class Pretend:
    """AWS, for `create --plan`: nothing is asked of anybody. Every command the tool would run is printed, in order,
    and answered as an account would answer in which nothing of this floor is there yet (and the image and the
    secret are). What only AWS can say is written as a stand-in: the account as twelve noughts, the key and the
    address as words in capitals."""
    ACCOUNT = "000000000000"

    def __init__(self, say, region: str, host: str | None = None):
        self.say, self.region, self.host, self.n, self.made = say, region, host, 0, set()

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
        # An address of its own: the zone is the name's, nothing of the floor's is there yet, and ACM issues at once.
        if what == "route53 get-hosted-zone":
            return Ran({"HostedZone": {"Id": arg("--id"), "Name": (self.host or "example.com").split(".", 1)[1] + ".", "Config": {"PrivateZone": False}}})
        if what in ("route53 list-resource-record-sets", "acm list-certificates", "apigatewayv2 get-apis"):
            return Ran({})
        if what == "acm request-certificate":
            self.made.add(what)
            return Ran({"CertificateArn": f"arn:aws:acm:{self.region}:{self.ACCOUNT}:certificate/CERT-ID"})
        if what == "acm describe-certificate":
            return Ran({"Certificate": {"CertificateArn": arg("--certificate-arn"), "Status": "ISSUED", "DomainValidationOptions": [
                {"DomainName": self.host, "ResourceRecord": {"Name": f"_PROOF.{self.host}.", "Type": "CNAME", "Value": "_PROOF-VALUE.acm-validations.aws."}}]}})
        if what == "apigatewayv2 create-api":
            return Ran({"ApiId": "API-ID"})
        if what == "apigatewayv2 create-integration":
            return Ran({"IntegrationId": "INTEGRATION-ID"})
        if what == "apigatewayv2 create-domain-name":
            self.made.add(what)
            self.tags = json.loads(arg("--tags"))
            return Ran({})
        if what == "apigatewayv2 get-domain-name" and "apigatewayv2 create-domain-name" in self.made:
            return Ran({"DomainName": arg("--domain-name"), "Tags": self.tags, "DomainNameConfigurations": [
                {"ApiGatewayDomainName": f"d-DOMAIN-ID.execute-api.{self.region}.amazonaws.com", "HostedZoneId": "ZONE-OF-THE-API", "CertificateArn": "CERT", "EndpointType": "REGIONAL"}]})
        if what == "apigatewayv2 get-api-mappings":
            return Ran({"Items": []})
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
            "stored": bool(env.get(PROJECTS)), "link": env.get(LINK) or None, "auto": env.get(AUTO) == "on", "measuring": env.get(MEASURE) == "1", "news": bool(env.get(NEWS)), "often": env.get(OFTEN) == "1", "copy": bool(env.get(COPY)), "feed": env.get(FEED) == "shadow", "roles": env.get(ROLES) or None, "ai_keys": env.get(AI_KEYS) or None, "agents": env.get(AGENTS) == "on", "slug": env.get(SLUG) or None, "account": env.get(ACCOUNT) or None, "builders": env.get(BUILDERS) or None,      # (any value at all counts as the records' kind: the app takes `store` and refuses to start with any other)
            "secret": env.get(SECRET_FROM) or None, "key": env.get(floor.KEY_VAR) or None, "theme": env.get(floor.THEME_VAR) or floor.plain_theme(uri.rsplit(":", 1)[-1][:-len(SUFFIX)]), "role": (config.get("Role") or "").rsplit("/", 1)[-1],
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
    if attached or set(inline) - {*LEAVES, NEWS_LEAVE, COPY_LEAVE, FEED_LEAVE, ROLES_LEAVE, AI_KEYS_LEAVE}:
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
                and condition_of(one) in (None, {"StringEquals": {"aws:sourceaccount": account}}) and set(one) <= {"Sid", "Effect", "Principal", "Action", "Condition"})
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


def table_there(aws: Aws, name: str, table: str | None = None) -> str:
    """How the floor's table stands (or `table`, another of its own): "absent", "ours", or "unfinished" (made by this tool, and stopped before
    what lapses was set to be removed). A table of that name that is not this tool's stops everything."""
    table = table or table_name(name)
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


def ensure_table(aws: Aws, name: str, state: str, table: str | None = None) -> None:
    """The floor's table (factory/store.py says what is in it). Paid for by the request, so it costs nothing while
    nobody asks. No point-in-time recovery: it holds sessions and what is being worked on, all of which lapses,
    and nothing that could not be had again by signing in or reading GitHub. Encrypted at rest as every table is."""
    table = table or table_name(name)
    if state == "absent":
        aws("dynamodb", "create-table", "--table-name", table, "--billing-mode", "PAY_PER_REQUEST", "--attribute-definitions", "AttributeName=name,AttributeType=S",
            "--key-schema", "AttributeName=name,KeyType=HASH", "--tags", "Key=project,Value=factory")
    if state != "ours":
        for _ in range(40):
            if (aws("dynamodb", "describe-table", "--table-name", table).get("Table") or {}).get("TableStatus") == "ACTIVE":
                break
            aws.sleep(3)
        else:
            raise Stop(f"The table {table} is still being made after two minutes. Run this again in a moment: it carries on from here.")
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


def at_own_address(env: dict) -> bool:
    """Is this a floor at an address of its own (reached through its API), and not at its function URL? Told by the
    address it was given: a floor of that kind is given it as it is made, before anything can call it."""
    hosted = env.get("FACTORY_HOSTED") or ""
    return bool(hosted) and not URL_ADDRESS.fullmatch(hosted)


def api_name(name: str) -> str:
    return PREFIX + name


def front_tags(name: str, host: str, zone: str) -> dict:
    """What a floor's certificate, API, stage and custom domain are tagged with: this tool's tag, the floor, its
    address and its zone. They are found again by these, and `delete` finds the rest from them."""
    return {**{t["Key"]: t["Value"] for t in TAGS}, "floor": name, "address": host, "zone": zone}


def ours(tags: dict, name: str) -> bool:
    return (tags or {}).get("project") == "factory" and (tags or {}).get("floor") == name


def pages(aws: Aws, service: str, ask: str, field: str, token_flag: str, *more: str) -> list:
    """Every item a listing gives, page after page. (The `aws` command gathers the pages itself, and says NextToken
    only when told to stop early; this goes on from there if it ever does.)"""
    found, token = [], None
    while True:
        page = aws(service, ask, *more, *([token_flag, token] if token else []))
        found += page.get(field) or []
        token = page.get("NextToken")
        if not token:
            return found


def zone_for(aws: Aws, zone: str, host: str) -> str:
    """The zone's own name, once it is known to be one the address can be written in: a public zone whose name the
    address ends with. It only asks."""
    found = (aws("route53", "get-hosted-zone", "--id", zone, missing=("NoSuchHostedZone",)) or {}).get("HostedZone")
    if not found:
        raise Stop(f"There is no Route 53 zone {zone} in this account. Nothing was made.")
    named = (found.get("Name") or "").rstrip(".").lower()
    if (found.get("Config") or {}).get("PrivateZone"):
        raise Stop(f"The zone {zone} ({named}) is a private one: nobody outside a VPC would find the floor. Nothing was made.")
    if host == named:
        raise Stop(f"{host} is the zone's own name (its apex), where the zone's NS and SOA records are and no CNAME can be: an always-on floor never answers there, and "
                   "this tool does not put a floor there. Nothing was made: give the floor a name in the zone, such as floor." + named + ".")
    if not named or not host.endswith("." + named):
        raise Stop(f"{host} is not a name in the zone {zone} ({named or 'which has no name'}). Nothing was made: give the zone the address belongs in.")
    return named


def named_records(aws: Aws, zone: str, host: str) -> list[dict]:
    """Every record of exactly this name in the zone, of whatever kind (aws_floor.in_zone gives the first alone)."""
    there = aws("route53", "list-resource-record-sets", "--hosted-zone-id", zone, "--start-record-name", host, "--max-items", "10").get("ResourceRecordSets") or []
    return [r for r in there if r.get("Name", "").rstrip(".").lower() == host.rstrip(".").lower()]


def alias(host: str, domain: dict) -> dict:
    """The record that takes the name to the API: an alias (no TTL of its own: it follows the API's address)."""
    return {"Name": host + ".", "Type": "A", "AliasTarget": {"HostedZoneId": domain["zone"], "DNSName": domain["target"], "EvaluateTargetHealth": False}}


def is_alias_to(record: dict, domain: dict | None) -> bool:
    """Does this record take the name to this API's custom domain, and nowhere else?"""
    target = record.get("AliasTarget") or {}
    return bool(domain) and record.get("Type") == "A" and not record.get("ResourceRecords") and not record.get("SetIdentifier") \
        and (target.get("DNSName") or "").rstrip(".").lower() == domain["target"].rstrip(".").lower() and target.get("HostedZoneId") == domain["zone"]


def said_of(record: dict) -> str:
    """What a record says, in one line."""
    target = record.get("AliasTarget")
    told = f"an alias to {target.get('DNSName')} (zone {target.get('HostedZoneId')})" if target else ", ".join(v.get("Value", "") for v in record.get("ResourceRecords") or [])
    return f"{record.get('Type')} {record.get('Name')} {told}" + (f" (TTL {record['TTL']})" if record.get("TTL") is not None else "") \
        + (f" (one of several: {record['SetIdentifier']})" if record.get("SetIdentifier") else "")


def value_of(record: dict) -> str:
    """The one value a plain record holds ("" for an alias or several)."""
    held = record.get("ResourceRecords") or []
    return held[0].get("Value", "").rstrip(".") if len(held) == 1 and not record.get("AliasTarget") else ""


def certificate_there(aws: Aws, name: str, host: str) -> dict | None:
    """The floor's certificate for its address, being checked or issued: as ACM describes it, or None. Found by
    the address and by this tool's tags, so a certificate somebody else made for the name is never used (nor
    touched). Two of ours stop everything: this tool does not choose. It only asks."""
    listed = pages(aws, "acm", "list-certificates", "CertificateSummaryList", "--starting-token", "--certificate-statuses", "PENDING_VALIDATION", "ISSUED")
    mine = []
    for one in listed:
        if (one.get("DomainName") or "").lower() != host:
            continue
        tags = {t.get("Key"): t.get("Value") for t in aws("acm", "list-tags-for-certificate", "--certificate-arn", one["CertificateArn"]).get("Tags") or []}
        if ours(tags, name):
            mine.append(one["CertificateArn"])
    if len(mine) > 1:
        raise Stop(f"{len(mine)} certificates for {host} carry this floor's tags ({', '.join(mine)}). This tool makes one, and does not choose between them. Nothing was made: "
                   "delete the one that is not used (aws acm delete-certificate --certificate-arn …) and run this again.")
    if not mine:
        return None
    cert = aws("acm", "describe-certificate", "--certificate-arn", mine[0])["Certificate"]
    wrong = [*([f"it was {'imported' if cert.get('Type') == 'IMPORTED' else 'not issued by ACM'} ({cert.get('Type')}), so somebody else may hold its private key"] if cert.get("Type") != "AMAZON_ISSUED" else []),
             *([f"it is for {', '.join(cert.get('SubjectAlternativeNames') or [cert.get('DomainName') or '?'])}, not exactly {host}"]
               if (cert.get("DomainName") or "").lower() != host or [n.lower() for n in cert.get("SubjectAlternativeNames") or [host]] != [host] else [])]
    if wrong:
        raise Stop(f"The certificate {mine[0]} carries this floor's tags, and is not as this tool asks for one: {'; and '.join(wrong)}. It is not used. Nothing was made: "
                   f"delete it (aws acm delete-certificate --certificate-arn {mine[0]}), or take its tags off, and run this again.")
    return cert


def validation_record(aws: Aws, arn: str, tries: int = 12) -> dict:
    """The record that proves the name for the certificate, as ACM says it once it has worked it out (a few seconds
    after the certificate is asked for)."""
    for _ in range(tries):
        cert = aws("acm", "describe-certificate", "--certificate-arn", arn)["Certificate"]
        record = next((o.get("ResourceRecord") for o in cert.get("DomainValidationOptions") or [] if o.get("ResourceRecord")), None)
        if record:
            return {"Name": record["Name"], "Type": record["Type"], "Value": record["Value"]}
        aws.sleep(5)
    raise Stop(f"ACM has not yet said which record proves the name for the certificate {arn}. Run `create` again in a minute: it carries on from here.")


def ensure_certificate(aws: Aws, name: str, host: str, zone: str, cert: dict | None) -> str:
    """The certificate for the address, in the floor's own region, proved by a record in the zone, and issued. Asked
    for only if there is none of ours; its record written only where the zone has nothing of that name saying
    something else (aws_floor.write_dns); waited for CERT_TRIES × CERT_EVERY seconds, and then `create` stops and
    carries on from here when it is run again."""
    if cert is None:
        token = "ff" + hashlib.sha256(f"{name}|{host}".encode()).hexdigest()[:30]      # the same request made twice within the hour is one certificate
        arn = aws("acm", "request-certificate", "--domain-name", host, "--validation-method", "DNS", "--idempotency-token", token,
                  "--tags", json.dumps([{"Key": k, "Value": v} for k, v in front_tags(name, host, zone).items()]))["CertificateArn"]
        aws.say(f"Asked ACM for a certificate for {host} ({arn}).")
        status = "PENDING_VALIDATION"
    else:
        arn, status = cert["CertificateArn"], cert.get("Status")
    if status == "ISSUED":
        return arn
    floor.write_dns(aws, zone, [validation_record(aws, arn)])
    aws.say(f"Wrote the record that proves {host} for its certificate. Waiting for ACM to issue it (usually a few minutes; up to {CERT_TRIES * CERT_EVERY // 60} here)…")
    for _ in range(CERT_TRIES):
        status = aws("acm", "describe-certificate", "--certificate-arn", arn)["Certificate"].get("Status")
        if status == "ISSUED":
            aws.say(f"The certificate for {host} is issued.")
            return arn
        if status != "PENDING_VALIDATION":
            raise Stop(f"ACM says the certificate for {host} is {status}, not issued. Nothing further was made. Delete it (aws acm delete-certificate --certificate-arn {arn}) and run `create` again.")
        aws.sleep(CERT_EVERY)
    raise Stop(f"The certificate for {host} is still being checked after {CERT_TRIES * CERT_EVERY // 60} minutes. ACM usually takes a few, now and then half an hour. "
               f"Nothing public was made. Run `create` again with the same words: it carries on from here. If it is still waiting after an hour, the zone {zone} is "
               f"probably not the one the world asks about {host} (compare `dig NS` for the name's domain with the zone's own name servers).")


def api_there(aws: Aws, name: str) -> dict | None:
    """The floor's HTTP API, found by its name and this tool's tags, with its parts: {"id", "tags", "integrations",
    "routes", "stages"}; or None. An API of its name that this tool did not make, or whose own address
    (ID.execute-api…) has been switched on, stops everything. It only asks."""
    named = [a for a in pages(aws, "apigatewayv2", "get-apis", "Items", "--starting-token") if a.get("Name") == api_name(name)]
    if len(named) > 1:
        raise Stop(f"There are {len(named)} APIs called {api_name(name)}. This tool makes one, and does not choose. Nothing was changed.")
    if not named:
        return None
    api = named[0]
    if not ours(api.get("Tags"), name) or api.get("ProtocolType") != "HTTP":
        raise NotOurs(f"There is already an API called {api_name(name)} that this tool did not make (it has no tags project=factory and floor={name}). Nothing was changed: choose another name for the floor.")
    if not api.get("DisableExecuteApiEndpoint"):
        raise Stop(f"The API {api_name(name)} ({api['ApiId']}) answers at its own address too (https://{api['ApiId']}.execute-api…), not only at the floor's. "
                   f"This tool makes it with that switched off. Nothing was changed: switch it off again (aws apigatewayv2 update-api --api-id {api['ApiId']} --disable-execute-api-endpoint).")
    asked = lambda what: aws("apigatewayv2", what, "--api-id", api["ApiId"]).get("Items") or []      # noqa: E731
    return {"id": api["ApiId"], "tags": api.get("Tags") or {}, "cors": api.get("CorsConfiguration"), "integrations": asked("get-integrations"), "routes": asked("get-routes"), "stages": asked("get-stages")}


def api_as_made(api: dict, fn_arn: str) -> None:
    """Is the API's every part as this tool makes it, and nothing more: one Lambda proxy integration with this
    floor's function and payload format 2.0, one route ($default) to it, one stage ($default) deploying itself? It
    may be part-made (a run stopped); anything else of it stops everything, but for the agents' two routes: both, beside
    $default and leading where it does, each with its limit (`agent_limited`), and no other route with one."""
    keys = [r.get("RouteKey") for r in api["routes"]]
    agents = sorted(keys) == sorted((DEFAULT, *AGENT_ROUTES))
    wrong = [f"integration {i.get('IntegrationId')}" + (" (with mappings or credentials of its own)" if (i.get("IntegrationType"), i.get("IntegrationUri"), i.get("PayloadFormatVersion")) == ("AWS_PROXY", fn_arn, "2.0") else "")
             for i in api["integrations"]
             if (i.get("IntegrationType"), i.get("IntegrationUri"), i.get("PayloadFormatVersion")) != ("AWS_PROXY", fn_arn, "2.0")
             or any(i.get(k) for k in ("RequestParameters", "ResponseParameters", "RequestTemplates", "CredentialsArn", "TlsConfig")) or i.get("TimeoutInMillis") not in (None, GATEWAY_WAIT)]
    if api.get("cors"):
        wrong.append("CORS settings (it lets pages of other sites ask it)")
    made = {i.get("IntegrationId") for i in api["integrations"]}
    wrong += [f"route {r.get('RouteKey')}" for r in api["routes"] if not (r.get("RouteKey") == DEFAULT or agents) or (r.get("Target") or "").removeprefix("integrations/") not in made
              or (r.get("AuthorizationType") or "NONE") != "NONE"]
    def stage_as_made(st: dict) -> bool:
        limits, own = st.get("DefaultRouteSettings") or {}, st.get("RouteSettings") or {}
        return (st.get("StageName") == DEFAULT and bool(st.get("AutoDeploy")) and not (st.get("AccessLogSettings") or {}).get("DestinationArn") and (set(own) == set(AGENT_ROUTES) and all(agent_limited(one) for one in own.values()) if agents else not own)
                and not st.get("StageVariables") and not st.get("ClientCertificateId")
                and (limits.get("ThrottlingRateLimit"), limits.get("ThrottlingBurstLimit")) in ((RATE, BURST), (float(RATE), BURST), (float(RATE), float(BURST))))
    wrong += [f"stage {s.get('StageName')} (" + ("an access log" if (s.get("AccessLogSettings") or {}).get("DestinationArn") else "not the stage this tool makes, with its limit of "
                                                 f"{RATE} requests a second, {BURST} at once") + ")" for s in api["stages"] if not stage_as_made(s)]
    if wrong or len(api["integrations"]) > 1:
        raise Stop(f"The API {api_name(api['tags'].get('floor', ''))} ({api['id']}) has parts this tool did not give it, or not as it gives them: {', '.join(wrong) or 'more than one integration'}. "
                   "Nothing was changed. A floor's API has one Lambda integration with the floor's function, one route ($default) and one stage ($default), and may have the two routes agents come by, each with a limit under the floor's: put it back so, or delete the API and run this again.")


def domain_there(aws: Aws, name: str, host: str) -> dict | None:
    """The API Gateway custom domain for the address: {"target", "zone", "cert", "tags", "mappings"}, or None. One
    that this tool did not make stops everything. It only asks."""
    found = aws("apigatewayv2", "get-domain-name", "--domain-name", host, missing=("NotFoundException",))
    if found is None:
        return None
    if not ours(found.get("Tags"), name):
        raise NotOurs(f"API Gateway already has the custom domain {host}, and this tool did not make it for {name} (it has no tags project=factory and floor={name}). Nothing was changed.")
    config = (found.get("DomainNameConfigurations") or [{}])[0]
    mappings = aws("apigatewayv2", "get-api-mappings", "--domain-name", host).get("Items") or []
    return {"target": config.get("ApiGatewayDomainName") or "", "zone": config.get("HostedZoneId") or "", "cert": config.get("CertificateArn"), "tags": found.get("Tags") or {},
            "mappings": mappings, "type": config.get("EndpointType"), "policy": config.get("SecurityPolicy"), "mtls": (found.get("MutualTlsAuthentication") or {}).get("TruststoreUri"),
            "more": len(found.get("DomainNameConfigurations") or [])}


def leave_to_call(aws: Aws, fn: str) -> list[dict]:
    """The function's resource policy: who may call it, statement by statement."""
    held = aws("lambda", "get-policy", "--function-name", fn, missing=("ResourceNotFoundException",))
    try:
        said = json.loads((held or {}).get("Policy") or "{}").get("Statement") or []
    except ValueError:
        raise Stop(f"Lambda's account of who may call {fn} could not be read. Nothing was changed.") from None
    return [said] if isinstance(said, dict) else said


def source_arn(region: str, account: str, api: str) -> str:
    """Every request to this one API, by any stage and route: the API itself and nothing else may call the function."""
    return f"arn:aws:execute-api:{region}:{account}:{api}/*"


def gateway_leave_right(one: dict, fn_arn: str, region: str, account: str, api: str | None) -> bool:
    """Is this statement exactly the leave this tool gives: API Gateway may invoke the function, for this API only?"""
    condition = condition_of(one) or {}
    return (api is not None and one.get("Sid") == GATEWAY_SID + api and one.get("Effect") == "Allow" and one.get("Principal") in ({"Service": GATEWAY}, {"Service": [GATEWAY]})
            and one.get("Action") in ("lambda:InvokeFunction", ["lambda:InvokeFunction"]) and one.get("Resource") in (fn_arn, None)
            and (condition.get("ArnLike") or {}).get("aws:sourcearn") == source_arn(region, account, api)
            and set(condition) <= {"ArnLike", "StringEquals"} and (condition.get("StringEquals") or {}) in ({}, {"aws:sourceaccount": account}))


def front_found(aws: Aws, name: str, host: str, zone: str, there: dict | None, account: str, region: str) -> dict:
    """Everything of a floor's own front that is there already, looked over before anything is made: its certificate,
    its API, its custom domain, who may call the function, and what the name says in the zone. Anything that is not
    this tool's, or not as it makes it, stops everything here. It only asks."""
    fn_arn = f"arn:aws:lambda:{region}:{account}:function:{function_name(name)}"
    cert, api, domain = certificate_there(aws, name, host), api_there(aws, name), domain_there(aws, name, host)
    if api:
        api_as_made(api, fn_arn)
        if (api["tags"].get("address"), api["tags"].get("zone")) != (host, zone):
            raise Stop(f"The API {api_name(name)} was made for {api['tags'].get('address')} in the zone {api['tags'].get('zone')}, not {host} in {zone}. Nothing was changed: "
                       f"`delete {name}` first, to make it again at another address.")
    if domain:
        if cert is None or domain["cert"] != cert["CertificateArn"] or domain["type"] != "REGIONAL" or domain["policy"] != "TLS_1_2" or domain["mtls"] or domain["more"] != 1:
            raise Stop(f"The custom domain {host} carries this floor's tags, and is not as this tool makes it (one regional configuration, with the floor's own certificate, "
                       f"security policy TLS_1_2 and no client certificates): it has {domain['type']}, {domain['policy']}, "
                       + (f"client certificates from {domain['mtls']}, " if domain["mtls"] else "") + f"the certificate {domain['cert']}. It is not used. Nothing was changed: "
                       f"delete it (aws apigatewayv2 delete-domain-name --domain-name {host}) and run this again.")
        strays = [m for m in domain["mappings"] if not api or (m.get("ApiId"), m.get("Stage"), m.get("ApiMappingKey") or "") != (api["id"], DEFAULT, "")]
        if strays:
            raise Stop(f"The custom domain {host} leads to something else as well as this floor ({', '.join(str(m.get('ApiId')) + '/' + str(m.get('Stage')) for m in strays)}). Nothing was changed.")
    if there:
        stray = [one.get("Sid") or "(no name)" for one in leave_to_call(aws, function_name(name)) if not gateway_leave_right(one, fn_arn, region, account, api and api["id"])]
        if stray:
            raise Stop(f"{function_name(name)} may be called by others than this floor's own API ({', '.join(stray)}). A floor with an address of its own is called by its API alone. "
                       f"Nothing was changed: take that leave away (aws lambda remove-permission --function-name {function_name(name)} --statement-id NAME) and run this again.")
        if aws("lambda", "get-function-url-config", "--function-name", function_name(name), missing=("ResourceNotFoundException",)) is not None:
            raise Stop(f"{function_name(name)} has a function URL. A floor with an address of its own has none: it is reached through its API alone. Nothing was changed: "
                       f"delete it (aws lambda delete-function-url-config --function-name {function_name(name)}) and run this again.")
    return {"cert": cert, "api": api, "domain": domain, "records": named_records(aws, zone, host), "fn_arn": fn_arn}


def ensure_api(aws: Aws, name: str, host: str, zone: str, fn_arn: str, api: dict | None) -> str:
    """The HTTP API, made only where it is not there: the API (its own address switched off, so that the floor's
    is the only way in), a Lambda proxy integration with payload format 2.0, the `$default` route to it, and the
    `$default` stage, which deploys itself and holds every route to RATE requests a second (BURST at once). Access
    logging is left off: the function's own log says what it did. -> the API's id."""
    tags = json.dumps(front_tags(name, host, zone))
    if api is None:
        made = aws("apigatewayv2", "create-api", "--name", api_name(name), "--protocol-type", "HTTP", "--disable-execute-api-endpoint",
                   "--description", f"The hosted factory floor {name}, at {host}", "--tags", tags)
        api = {"id": made["ApiId"], "integrations": [], "routes": [], "stages": []}
    if not api["integrations"]:
        api["integrations"] = [aws("apigatewayv2", "create-integration", "--api-id", api["id"], "--integration-type", "AWS_PROXY", "--integration-uri", fn_arn,
                                   "--payload-format-version", "2.0", "--timeout-in-millis", str(GATEWAY_WAIT))]
    if not api["routes"]:
        aws("apigatewayv2", "create-route", "--api-id", api["id"], "--route-key", DEFAULT, "--target", "integrations/" + api["integrations"][0]["IntegrationId"])
    if not api["stages"]:
        aws("apigatewayv2", "create-stage", "--api-id", api["id"], "--stage-name", DEFAULT, "--auto-deploy",
            "--default-route-settings", json.dumps({"ThrottlingRateLimit": RATE, "ThrottlingBurstLimit": BURST}), "--tags", tags)
    return api["id"]


def gateway_leave(aws: Aws, name: str, fn_arn: str, api: str, account: str, region: str) -> None:
    """Leave for this API, and nothing else, to call the function: `lambda:InvokeFunction` for API Gateway, held to
    the API's own ARN (aws:SourceArn, any stage and route of it) and to this account (aws:SourceAccount)."""
    if any(gateway_leave_right(one, fn_arn, region, account, api) for one in leave_to_call(aws, function_name(name))):
        return
    aws("lambda", "add-permission", "--function-name", function_name(name), "--statement-id", GATEWAY_SID + api, "--action", "lambda:InvokeFunction",
        "--principal", GATEWAY, "--source-arn", source_arn(region, account, api), "--source-account", account)


def ensure_domain(aws: Aws, name: str, host: str, zone: str, cert: str, api: str, domain: dict | None) -> dict:
    """The API's custom domain for the address (regional, TLS 1.2, with the floor's certificate), and the mapping that
    takes the whole of it to the API's `$default` stage. -> the domain as `domain_there` gives it."""
    if domain is None:
        aws("apigatewayv2", "create-domain-name", "--domain-name", host, "--domain-name-configurations",
            json.dumps([{"CertificateArn": cert, "EndpointType": "REGIONAL", "SecurityPolicy": "TLS_1_2"}]), "--tags", json.dumps(front_tags(name, host, zone)))
        domain = domain_there(aws, name, host)
    if not domain["mappings"]:
        aws("apigatewayv2", "create-api-mapping", "--domain-name", host, "--api-id", api, "--stage", DEFAULT)
    if not domain["target"] or not domain["zone"]:
        raise Stop(f"API Gateway did not say where the custom domain {host} is. Nothing further was changed; run `create` again.")
    return domain


def how_to_look(host: str, domain: dict) -> list[str]:
    """How to ask the floor behind a custom domain directly, before the name leads to it."""
    target = domain["target"].rstrip(".")
    return [f"  curl --connect-to {host}:443:{target}:443 https://{host}/healthz          (it answers: ok)",
            f"  curl --connect-to {host}:443:{target}:443 https://{host}/api/v1/me        (it answers: {{\"login\": null, … \"one_click\": …}})",
            "  curl sends the request to the API's own address and says the floor's name in it, as a browser would once the name leads there: the certificate and the floor are the ones people will meet.",
            f"  To sign in on it from a browser first, take the name to it on that one machine for a while: put an address of {target} (`dig +short {target}`) in /etc/hosts as {host}, "
            "sign in and look round, and take the line out again. (GitHub sends the browser back to the name itself, which elsewhere still leads to what it leads to now.)"]


def create(aws: Aws, name: str, repos: list[str], client: str, version: str, decide: bool, secret: str | None = None, copies: int = COPIES, memory: int = MEMORY, timeout: int = TIMEOUT,
           plain: bool = False, own_key: bool = False, host: str | None = None, zone: str | None = None, theme: str | None = None, stored: bool = False, link: str | None = None,
           auto: bool = False, builders: str | None = None) -> int:
    """`builders`: the builder commits its Request page may trust (kept in its table), as builders_fit gives them.
    `host`, `zone`: an address of its own (`--address https://HOST --zone ZONE`), reached through an HTTP API, and
    no function URL. Without them, the floor is at its function URL. `theme`: the floor's own theme. `stored`: it
    serves the projects kept as records in its store (`repos` is then empty), with `link` (FACTORY_NOT_SERVED_LINK)
    when one is given. Such a floor needs its sign-in (`client`), its store and its address, as every floor here has.
    `auto`: it begins the one-click sign-in by itself (FACTORY_SIGN_IN_AUTO=on), which needs `secret`."""
    gateway = host is not None
    if auto and not secret:
        raise Stop("--sign-in-auto on goes with --secret: a floor signs people in by itself only by one click, which needs the GitHub App's client secret "
                   "(the app refuses to start with it otherwise). Nothing was made.")
    if auto:
        auto_fits(version, name)
    if bool(stored) == bool(repos) or (link and not stored) or not client:
        raise Stop("A floor serves the projects given with --repo, or (--projects store) the projects kept as records in its store: one of the two, and --not-served-link only with the second. "
                   "Every floor here has its sign-in (--client-id). Nothing was made.")
    if link is not None and not link_fits(link):
        raise Stop(LINK_WORDS + " Nothing was made.")
    if stored:
        stored_fits(version, name)
    if theme:
        floor.theme_fits(theme, version, name)
    if builders is not None:
        commits_fit(version, name, "Nothing was made.")
    if not gateway:
        new_enough(aws)                                  # first of all, and of the `aws` command alone: can it finish what it begins? (Only a function URL needs the newer one)
    account, region = aws.account(), aws.region()
    fn = function_name(name)
    if not floor.has_image(aws, version + SUFFIX):
        raise Stop(f"There is no Lambda image for version {version} yet: make it with `image {version}`.")
    if gateway:
        zone_for(aws, zone, host)
    # EVERYTHING THAT CAN BE REFUSED IS ASKED FIRST, and only asked: a function, a role, a key, a bucket, a table or
    # a log group of the floor's name that is not this tool's, a secret that is not there; and for an address of its
    # own, a certificate, an API or a custom domain that is not this tool's or not as it makes them, and anything
    # else that may call the function. A refusal then leaves nothing half made.
    there = function_there(aws, name)
    if there and there["stored"] != stored:
        raise Stop(f"There is already a floor called {name}, {serving(there)}. Nothing was changed: this tool does not change a floor from serving the projects given "
                   f"with --repo to serving {STORED_WORDS}, or back, in this version. A new floor, by another name, is the way."
                   + (f" To add or remove its projects, put or remove their records (.venv/bin/python -m factory.served: docs/SERVERLESS.md)." if there["stored"] else ""))
    if there and (there["repos"], there["env"].get("FACTORY_SIGN_IN")) != (repos, client):
        raise Stop(f"There is already a floor called {name}, {serving(there)}" + (" with another GitHub App's client id" if there["repos"] == repos else "")
                   + ". Choose another name" + ("." if there["stored"] or there["repos"] == repos else f", or change its projects with `update {name} --repo …`."))
    if there and at_own_address(there["env"]) != gateway:
        raise Stop(f"There is already a floor called {name}, at {there['address']}: " + ("an address of its own, so give its --address and --zone again to carry on with it."
                   if not gateway else "its function URL. Nothing was changed: this tool does not move a floor from its function URL to an address of its own. Make a new floor at the address."))
    if there and gateway and there["address"] != "https://" + host:
        raise Stop(f"There is already a floor called {name}, at {there['address']}, not https://{host}. Nothing was changed: choose another name, or `delete {name}` first.")
    if there:
        if secret:
            aws.say(f"{name} is already there, so --secret was not used: `update {name} --secret NAME` is what changes a floor that exists.")
        if theme and theme != there["theme"]:
            aws.say(f"{name} is already there, so --theme was not used: `update {name} --theme {theme}` is what changes a floor that exists.")
        if link is not None and link != there["link"]:
            aws.say(f"{name} is already there, so --not-served-link was not used: `update {name} --not-served-link URL` is what changes a floor that exists.")
        if builders is not None and builders != there["builders"]:
            aws.say(f"{name} is already there, so --builder-commits was not used: `update {name} --builder-commits …` is what changes a floor that exists.")
        if auto != there["auto"]:
            aws.say(f"{name} is already there, so --sign-in-auto was not used: `update {name} --sign-in-auto {'on' if auto else 'off'}` is what changes a floor that exists.")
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
    found = front_found(aws, name, host, zone, there, account, region) if gateway else None
    address = aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) if there and not gateway else None
    allowed = aws("lambda", "get-policy", "--function-name", fn, missing=("ResourceNotFoundException",)) if there and not gateway else None
    # MADE FROM HERE ON, each only if it is not there. For an address of its own, first its certificate: it is the
    # slow part, and stopped while it waits, nothing else has been made. Then what holds what is kept, then the role
    # that may reach it, then the function, and last what makes it public.
    cert = ensure_certificate(aws, name, host, zone, found["cert"]) if gateway else None
    key = ensure_key(aws, name, shared, key, unnamed)    # stopped after it, the next run finds it: by its alias, or unnamed, by its tags
    floor.ensure_bucket(aws, account, region, bucket)
    ensure_table(aws, name, table)
    ensure_log(aws, name, log)
    role = ensure_role(aws, name, account, region, secret, plain, held["plain"] if held else None)
    if gateway:
        # An address of its own is known before the function is made, so the function is told it as it is made, and
        # the role's leave to use the key, held to that address, is written first. (Nothing can call the function
        # until its API is given leave to, further on.)
        floor.give_key_leave(aws, role_name(name), key, "https://" + host)
        if builders and not there:
            keep_commits(aws, name, "https://" + host, builders)
    if not there:
        # Without its address (FACTORY_HOSTED): Lambda only says what the address is once the function is there.
        # A function without it answers every request 503 and does nothing else (factory/on_lambda.py).
        env = {"FACTORY_SIGN_IN": client, "FACTORY_KEEP": f"s3://{floor.bucket_name(account)}/{name}", floor.KEY_VAR: key, "FACTORY_STORE": f"dynamodb://{table_name(name)}",
               **({"FACTORY_DECIDE": "1"} if decide else {}), **({SECRET_FROM: secret} if secret else {}), **({"FACTORY_HOSTED": "https://" + host} if gateway else {}),
               **({floor.THEME_VAR: theme} if theme and theme != floor.plain_theme(version) else {}), **({AUTO: "on"} if auto else {})}
        if stored:
            env.update({PROJECTS: STORED, **({LINK: link} if link else {})})      # and no repository: the floor refuses to start with both
        else:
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
        aws.say(f"Made the function {fn}. " + ("Nothing may call it yet." if gateway else "It has no address yet, and answers nobody.") + " Waiting for Lambda to have it ready…")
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
    if gateway:
        return at_own_address_last(aws, name, host, zone, cert, found, account, region, there, version, copies, memory, repos, decide, secret, shared, stored)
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
    if builders and not there:
        keep_commits(aws, name, here, builders)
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
    aws.say((adding(name, here, region) + f" Then open {here}/ and sign in." if stored else f"Then: install the GitHub App on {', '.join(repos)} (its page on GitHub, Install), open {here}/ and sign in.")
            + ((" Deciding is on, on each project whose record says so (--decide)." if stored else " Deciding is on.") if decide else f" It only looks: `update {name} --decide on` lets people decide from it."))
    signs = there["secret"] if there else secret
    aws.say(f"People sign in by one click: the GitHub App needs the callback URL {here}/signin/callback. The function may read {signs} and no other secret." if signs
            else f"People sign in by typing a code. `update {name} --secret NAME` turns on signing in by one click (docs/HOSTING.md says how the secret is put into Secrets Manager).")
    aws.say("People stay signed in for up to the week a sign-in lasts, whatever happens to the function: sessions are in its table, every token locked by "
            + (f"the key floors here share ({SHARED_ALIAS}), which this floor's role may use only for its own address." if shared else f"its own key ({floor.key_alias(name)})."))
    return 0


def at_own_address_last(aws: Aws, name: str, host: str, zone: str, cert: str, found: dict, account: str, region: str, there, version: str, copies: int, memory: int,
                        repos: list[str], decide: bool, secret, shared: bool, stored: bool = False) -> int:
    """The public parts of a floor at an address of its own, in this order, each only if it is not there: the API,
    the leave for it (and nothing else) to call the function, the custom domain and its mapping, and LAST the name
    in the zone. A name that already has a record is never written over here: the floor is left ready behind it,
    and `switch` is what changes it."""
    here = "https://" + host
    api = ensure_api(aws, name, host, zone, found["fn_arn"], found["api"])
    gateway_leave(aws, name, found["fn_arn"], api, account, region)
    domain = ensure_domain(aws, name, host, zone, cert, api, found["domain"])
    records = named_records(aws, zone, host)             # asked again now: it may have changed while the certificate was waited for
    if not records:
        aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({
            "Comment": f"The hosted factory floor {name}", "Changes": [{"Action": "CREATE", "ResourceRecordSet": alias(host, domain)}]}))      # CREATE: refused if a record came meanwhile
        aws.say(f"The floor {name} is at {here}/ (the name may take a minute or two to reach everybody).")
    elif len(records) == 1 and is_alias_to(records[0], domain):
        aws.say(f"The floor {name} is at {here}/")
    else:
        was = value_of(records[0]) if len(records) == 1 else ""
        aws.say(f"NOT SWITCHED. The name {host} already has {'a record' if len(records) == 1 else f'{len(records)} records'} in the zone {zone}, and it was left as it is:")
        for one in records:
            aws.say("  " + said_of(one))
        aws.say(f"The floor {name} is ready behind it: everything is made but that record. To look at the new floor before anybody is sent to it:")
        for line in how_to_look(host, domain):
            aws.say(line)
        aws.say(f"When it is as it should be, `switch {name} --zone {zone}" + (f" --was {shlex.quote(was)}" if was else "") + "` takes the name to it, in one change, and says how to put it back. "
                "`switch … --plan` shows that change and makes none.")
    signs = there["secret"] if there else secret
    aws.say(f"It runs version {there['version'] if there else version}, at most {copies} copies at once, {memory if not there else there['memory']} MB each, behind an API that takes "
            f"{RATE} requests a second ({BURST} at once), and costs nothing while nobody asks. `cost {name}` says what it has cost.")
    deciding = there["decide"] if there else decide
    aws.say((adding(name, here, region) if stored else f"Install the GitHub App on {', '.join(repos)} (its page on GitHub, Install), if it is not there yet.")
            + ((" Deciding is on, on each project whose record says so (--decide)." if stored else " Deciding is on.") if deciding else f" It only looks: `update {name} --decide on` lets people decide from it."))
    aws.say(f"People sign in by one click: the GitHub App needs the callback URL {here}/signin/callback (an always-on floor at this address has it already). The function may read {signs} and no other secret." if signs
            else f"People sign in by typing a code. `update {name} --secret NAME` turns on signing in by one click (docs/HOSTING.md says how the secret is put into Secrets Manager).")
    aws.say("People stay signed in for up to the week a sign-in lasts, whatever happens to the function: sessions are in its table, every token locked by "
            + (f"the key floors here share ({SHARED_ALIAS}), which this floor's role may use only for {here}." if shared else f"its own key ({floor.key_alias(name)}), for {here} only."))
    return 0


def update(aws: Aws, names: list[str], everything: bool, version: str | None, decide: bool | None, repos: list[str] | None = None, secret=KEEP, key=KEEP, theme=KEEP,
           link=KEEP, auto=KEEP, builders=KEEP, measure=KEEP, slug=KEEP, setup_page=KEEP, told=KEEP, often=KEEP, copied=KEEP, roles=KEEP, agents=KEEP, feed=KEEP, reader=KEEP, ai_keys=KEEP) -> int:
    """`key`: "shared" or "own", to move the floors named from the key they lock with to the other kind. `theme`:
    the floor's own theme (the one its version has without the setting: the setting taken away). `link`: FACTORY_NOT_SERVED_LINK, on a floor that serves
    the records only (None: taken away); `repos` is refused on one. (`move_projects` is what changes a floor's kind.) `auto`: True or False to
    have the floor sign people in by itself (FACTORY_SIGN_IN_AUTO=on), or not; only on one that signs in by one click.
    `builders`: the builder commits its Request page may trust, as builders_fit gives them, or None for none: kept in
    its table, and the setting they were in before (FACTORY_BUILDER_COMMITS) taken away. `measure`: True or False to have the floor write each reading's log line
    (FACTORY_MEASURE_READINGS=1), or not; for floors named, never --all. `slug`, `setup_page`: FACTORY_APP_SLUG and
    FACTORY_ACCOUNT, each held to the app's form, or None to take it away; for floors named, never --all. `told`, `often`:
    True or False for FACTORY_GITHUB_NEWS and FACTORY_CHECK_OFTEN on a floor that serves the records; `copied`: for FACTORY_COPY. `roles`: the
    account service whose function for roles such a floor asks (FACTORY_ROLES), or None to ask none. `agents`: True or
    False for FACTORY_AGENTS, only where its API has the agents' routes with their limits (`agents_fit`). `feed`: a Feeding. `reader`: a Reading. Left out
    (KEEP), the floor keeps what it has, whatever else changes."""
    if version is None and decide is None and repos is None and secret is KEEP and key is KEEP and theme is KEEP and link is KEEP and auto is KEEP and builders is KEEP and measure is KEEP and slug is KEEP and setup_page is KEEP and told is KEEP and often is KEEP and copied is KEEP and roles is KEEP and agents is KEEP and feed is KEEP and reader is KEEP and ai_keys is KEEP:
        raise Stop("Update what? Give --version, --decide on|off, --repo, --secret, --shared-key, --own-key, --theme, --not-served-link, --sign-in-auto on|off, --builder-commits, "
                   "--measure-readings on|off, --app-slug, --account, --github-news on|off, --check-often on|off, --stored-copy on|off, --feed off|shadow, --reader, --roles on|off, --ai-keys or --agents on|off.")
    if slug is not KEEP and slug is not None and not slug_fits(slug):
        raise Stop(SLUG_WORDS + " `--no-app-slug` takes it away. Nothing was changed.")
    if setup_page is not KEEP and setup_page is not None and not account_fits(setup_page):
        raise Stop(ACCOUNT_WORDS + " `--no-account` takes it away. Nothing was changed.")
    if builders is not KEEP and builders is not None and builders_fit(builders) != builders:
        raise Stop(BUILDERS_WORDS + " Nothing was changed.")
    if link is not KEEP and link is not None and not link_fits(link):
        raise Stop(LINK_WORDS + " `--not-served-link none` takes the link away. Nothing was changed.")
    if version and not floor.has_image(aws, version + SUFFIX):
        raise Stop(f"There is no Lambda image for version {version} yet: make it with `image {version}`.")
    there = floors(aws)
    chosen = there if everything else [f for f in there if f["name"] in names]
    absent = [] if everything else sorted(set(names) - {f["name"] for f in there})
    if absent or not chosen:
        raise Stop("No such floor: " + ", ".join(absent) if absent else "Which floors? Name them, or give --all.")
    for what, given in (("Deciding is turned on or off", decide is not None), ("The secret is set or taken away", secret is not KEEP),
                        ("The key is changed (which signs everybody on a floor out, once)", key is not KEEP), ("The link for people none of whose projects is served is set or taken away", link is not KEEP),
                        ("Signing people in by itself is turned on or off", auto is not KEEP), ("Measuring readings is turned on or off", measure is not KEEP),
                        ("The GitHub App's slug is set or taken away", slug is not KEEP), ("The account service's setup page is set or taken away", setup_page is not KEEP),
                        ("Being told by GitHub is turned on or off", told is not KEEP), ("Checking often is turned on or off", often is not KEEP),
                        ("The stored copy is turned on or off", copied is not KEEP), ("Asking for roles is turned on or off", roles is not KEEP), ("Keeping AI keys is turned on or off", ai_keys is not KEEP),
                        ("Letting agents in is turned on or off", agents is not KEEP), ("The feed is turned on or off", feed is not KEEP)):
        if given and everything:
            raise Stop(f"{what} for floors you name, never for --all.")
    if repos is not None and (everything or len(chosen) != 1):
        raise Stop("--repo sets the projects of one floor: name that floor, and only that one.")
    if feed is not KEEP and len(chosen) != 1:
        raise Stop("--feed is for one floor, with the function that takes its deliveries: name that floor, and only that one.")
    if reader is not KEEP and (everything or len(chosen) != 1):
        raise Stop("--reader is for one floor: name that floor, and only that one.")
    account, region, copies, feeding = aws.account(), aws.region(), {}, (None, None)
    ai_with = {}
    for one in chosen:                                   # all looked at before any is touched
        if one["state"] not in ("Active", "Inactive") or one["updating"] != "Successful":
            raise Stop(f"{one['name']} is {one['state'].lower()}, and its last change is {one['updating'].lower()}: nothing was changed. Try again when it is ready.")
        if secret is not KEEP or key is not KEEP:
            if one["role"] != role_name(one["name"]) or role_there(aws, one["name"], account) is None:
                raise Stop(f"{one['name']} does not run with the role this tool makes ({role_name(one['name'])}). Nothing was changed.")
        if key is not KEEP and not one["address"]:
            raise Stop(f"{one['name']} has no address yet: it was stopped part-way through being made. Nothing was changed: finish it with `create` and the same words first.")
        if theme is not KEEP:
            floor.theme_fits(theme, version or one["version"], one["name"])
        # A floor keeps its kind here (`move_projects` changes it). Refused before anything of any floor named is changed.
        if one["stored"] and repos is not None:
            raise Stop(f"{one['name']} serves {STORED_WORDS} (FACTORY_PROJECTS), so it is given no projects at start: --repo would put repositories beside that setting, and the floor "
                       "would refuse to start. Nothing was changed. To add a project, put its record; to take one away, remove it: .venv/bin/python -m factory.served put|remove OWNER/REPO "
                       f"(docs/SERVERLESS.md). To have it serve a list again, give --projects list with --repo.")
        if link is not KEEP and not one["stored"]:
            raise Stop(f"{one['name']} serves the projects it was given, and --not-served-link is only for a floor that serves {STORED_WORDS} (the app refuses to start with it otherwise). "
                       "Nothing was changed.")
        if one["stored"]:
            stored_fits(version or one["version"], one["name"])
        if builders is not KEEP:
            commits_fit(version or one["version"], one["name"], "Nothing was changed.")
            if not one["address"]:
                raise Stop(f"{one['name']} has no address yet: it was stopped part-way through being made. Nothing was changed: finish it with `create` and the same words first.")
        # Signing in by itself is one click's: on only where the floor will have its secret, and the secret taken away
        # only where it is not on (or is turned off in the same update). The app would refuse to start otherwise.
        clicks = secret is not None and (secret is not KEEP or bool(one["secret"]))
        if auto is True and not clicks:
            raise Stop(f"{one['name']} signs people in with a code, not with one click, so it has nothing to begin by itself: --sign-in-auto on goes with its secret "
                       f"(`update {one['name']} --secret NAME`, in the same update or before). Nothing was changed.")
        if secret is None and (auto is True or (auto is KEEP and one["auto"])):
            raise Stop(f"{one['name']} signs people in by itself (FACTORY_SIGN_IN_AUTO), which is one click's: taking its secret away would leave it a setting it refuses to start "
                       f"with. Nothing was changed. Give --sign-in-auto off as well.")
        if auto is True:
            auto_fits(version or one["version"], one["name"])
        if told is not KEEP:
            news_fits(aws, one, version or one["version"], told, account)
        if copied is not KEEP:
            copies[one["name"]] = copy_fits(aws, one, version or one["version"], copied, account)
        if feed is not KEEP:
            feeding = feed_fits(aws, one, version or one["version"], feed, copied, account)
        elif one["feed"] and copied is False:
            raise Stop(f"{one['name']} holds the feed against its stored copy: the app would refuse to start. Nothing was changed. Give --feed off --receiver FUNCTION as well.")
        elif one["feed"] and one["env"].get(FEED_ACCOUNTS) and version and (version_of(version) or (0,)) < version_of(FEED_SINCE):
            raise Stop(f"{one['name']} takes the feed, and version {version} takes no list of its accounts: that came with {FEED_SINCE}. Nothing was changed. Give --feed off --receiver FUNCTION as well.")
        elif one["feed"] and not one["env"].get(FEED_ACCOUNTS) and (version_of(version or one["version"]) or (0,)) >= version_of(FEED_SINCE):
            raise Stop(f"{one['name']} takes the feed and has no list of its accounts: the app would refuse to start from {FEED_SINCE}. Nothing was changed. Give --feed shadow, --receiver and both lists (or --feed off) as well.")
        hears = reader_fits(aws, one, version or one["version"], reader) if reader is not KEEP else None
        if ai_keys is not KEEP:
            ai_with[one["name"]] = ai_keys_fit(aws, one, version or one["version"], ai_keys, account, region)
        if roles is not KEEP:
            roles_fits(aws, one, version or one["version"], roles, account, region)
        elif one["roles"] and version and (version_of(version) or (0,)) < version_of(ROLES_SINCE):
            raise Stop(f"{one['name']} asks for roles, which version {version} knows nothing of. Nothing was changed. Give --roles off as well.")
        if agents is True:
            agents_fit(aws, one, version or one["version"], clicks)
        elif one["agents"] and agents is KEEP:
            if secret is None:
                raise Stop(f"{one['name']} lets agents in, which goes with signing in by one click: the app would refuse to start. Nothing was changed. Give --agents off as well.")
            if version and (version_of(version) or (0,)) < version_of(AGENTS_SINCE):
                raise Stop(f"{one['name']} lets agents in, which version {version} knows nothing of. Nothing was changed. Give --agents off as well.")
        if often is True:
            often_fits(aws, one, version or one["version"], told)
        route_fits(aws, one, version or one["version"])
        if one["often"] and often is KEEP and told is not False and version_of(version or one["version"]) is not None and version_of(version or one["version"]) < version_of(OFTEN_SINCE):
            raise Stop(f"{one['name']}'s pages ask every few seconds, which goes with {OFTEN_SINCE} or later, and it would run version {version or one['version']}. Nothing was changed. Give --check-often off as well.")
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
        if theme is not KEEP and theme == floor.plain_theme(version or one["version"]):
            env.pop(floor.THEME_VAR, None)
        elif theme is not KEEP:
            env[floor.THEME_VAR] = theme
        if link is None:
            env.pop(LINK, None)
        elif link is not KEEP:
            env[LINK] = link
        if auto is True:
            env[AUTO] = "on"
        elif auto is False:
            env.pop(AUTO, None)
        for name_, value in ((SLUG, slug), (ACCOUNT, setup_page)):
            if value is None:
                env.pop(name_, None)
            elif value is not KEEP:
                env[name_] = value
        if measure is True:
            env[MEASURE] = "1"
        elif measure is False:
            env.pop(MEASURE, None)
        if told is True:
            env[NEWS] = "dynamodb://" + news_name(name)
        elif told is False:                              # and asking often with it: the app refuses to start with that alone
            env.pop(NEWS, None)
            env.pop(OFTEN, None)
        if often is True:
            env[OFTEN] = "1"
        elif often is False:
            env.pop(OFTEN, None)
        if copied is True:
            env[COPY] = "dynamodb://" + copy_name(name)
        elif copied is False:
            env.pop(COPY, None)
        if feed is not KEEP and feed.on:
            env.update({FEED: "shadow", FEED_TABLE: "dynamodb://" + feed_name(name), FEED_ACCOUNTS: feed.accounts})
            env.pop(SIGN_UPS, None)
        elif feed is not KEEP:
            for setting in (FEED, FEED_TABLE, FEED_ACCOUNTS, SIGN_UPS):
                env.pop(setting, None)
        if reader is not KEEP:
            env = with_reader(env, reader)
        if ai_keys is None:
            env.pop(AI_KEYS, None)
        elif ai_keys is not KEEP:
            env[AI_KEYS] = ai_with[name]
        if roles is None:
            env.pop(ROLES, None)
        elif roles is not KEEP:
            env[ROLES] = roles + "-roles"
        if agents is True:
            env[AGENTS] = "on"
        elif agents is False:
            env.pop(AGENTS, None)
        if builders is not KEEP:
            env.pop(BUILDERS, None)                      # (they are in its table by then, below)
        newer = bool(version) and version != one["version"]
        if env != one["env"]:
            not_ours(name, one["others"])
        trusts = [] if builders is KEEP else [(f"its Request page trusts the builder at {len(builders.split(','))} commit{'' if len(builders.split(',')) == 1 else 's'}: {builders}"
                                               if builders else "its Request page trusts no builder commit, so it sends from no project") + " (kept in its table, and read within five minutes)"]
        if builders is not KEEP:                         # the list in the table before the setting is taken away
            keep_commits(aws, name, one["address"], builders)
        if told is True:                                 # the leave before the setting: to read what is marked in that one table, and nothing more
            aws("iam", "put-role-policy", "--role-name", role, "--policy-name", NEWS_LEAVE, "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": f"arn:aws:dynamodb:{region}:{account}:table/{news_name(name)}"}]}))
        if copied is True:                               # the table, then the leave, then the setting
            ensure_table(aws, name, copies[name], copy_name(name))
            aws("iam", "put-role-policy", "--role-name", role, "--policy-name", COPY_LEAVE, "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
                {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], "Resource": f"arn:aws:dynamodb:{region}:{account}:table/{copy_name(name)}"}]}))
        if feed is not KEEP and feed.on:                 # the table, then both leaves, then the settings: the floor's below, and the receiver's last
            ensure_table(aws, name, feeding[1], feed_name(name))
            for whose in (role, feeding[0]["role"]):
                feed_leave(aws, whose, name, account, region)
            forget_leave(aws, feeding[0]["role"], name, account, region)
        elif feed is not KEEP:                           # the receiver first: nothing more is kept from here on
            feed_receiver(aws, name, feed, feeding[0])
        if ai_keys is not KEEP and ai_keys is not None:  # the leave before the setting: this one key, in this floor's own name
            aws("iam", "put-role-policy", "--role-name", role, "--policy-name", AI_KEYS_LEAVE, "--policy-document", json.dumps(floor.key_leave(ai_with[name], one["address"])))
        if roles is not KEEP and roles is not None:      # the leave before the setting, as above
            aws("iam", "put-role-policy", "--role-name", role, "--policy-name", ROLES_LEAVE, "--policy-document", json.dumps(roles_policy(account, region, roles)))
        if env == one["env"] and not newer:
            if reader is not KEEP:
                reader_receiver(aws, reader, hears)
            if feed is not KEEP and feed.on:
                feed_receiver(aws, name, feed, feeding[0])
            elif feed is not KEEP:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", FEED_LEAVE, missing=("NoSuchEntity",))
            if copied is False:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", COPY_LEAVE, missing=("NoSuchEntity",))
            if ai_keys is None:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", AI_KEYS_LEAVE, missing=("NoSuchEntity",))
            if roles is None:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", ROLES_LEAVE, missing=("NoSuchEntity",))
            if told is False:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", NEWS_LEAVE, missing=("NoSuchEntity",))
            if secret is None:
                floor.take_leave(aws, role)              # a leave left behind without the setting
            if new_key:                                  # its leave is written again all the same: held to this key and this address, whatever an earlier run left
                floor.give_key_leave(aws, role, new_key, one["address"])
            aws.say((f"{name}: {trusts[0]}." if trusts else f"{name}: already so, left alone.") + (" (Its leave to use the key was written again, for its own address.)" if new_key else ""))
            say_loose(aws, one, env)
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
        if reader is not KEEP:
            reader_receiver(aws, reader, hears)
        if moving:
            floor.give_key_leave(aws, role, new_key, one["address"])      # the key it had before is no longer its to use
        if feed is not KEEP and feed.on:
            feed_receiver(aws, name, feed, feeding[0])
        elif feed is not KEEP:                           # only once the floor no longer reads it. (The receiver's leave stays: it deletes with it)
            aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", FEED_LEAVE, missing=("NoSuchEntity",))
        if copied is False:                              # only once the floor no longer uses it
            aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", COPY_LEAVE, missing=("NoSuchEntity",))
        if ai_keys is None:                              # only once the floor no longer uses it
            aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", AI_KEYS_LEAVE, missing=("NoSuchEntity",))
        if roles is None:                                # only once the floor no longer asks
            aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", ROLES_LEAVE, missing=("NoSuchEntity",))
        if told is False:                                # only once the floor no longer reads it
            aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", NEWS_LEAVE, missing=("NoSuchEntity",))
        if secret is None:
            floor.take_leave(aws, role)                  # only once the floor no longer asks for it
        elif changing and had:
            floor.give_leave(aws, role, [secret])        # the secret it had before is no longer its to read
        aws.say(f"{name}: " + ", ".join([*([f"now version {version}"] if newer else []), *([] if decide is None else [f"deciding {'on' if decide else 'off'}"]),
                                          *([] if repos is None else [f"its projects are now {', '.join(repos)}"]), *([] if theme is KEEP else [f"its theme is now {theme}"]),
                                          *([] if link is KEEP else [f"somebody none of whose projects is served is pointed to {link}" if link else "somebody none of whose projects is served is given no link"]),
                                          *([] if slug is KEEP else [f"\"Connect another organisation\" goes to https://github.com/apps/{slug}/installations/new" if slug
                                                                     else "\"Connect another organisation\" is a plain sentence, with no link"]),
                                          *([] if setup_page is KEEP else [f"\"Set it up\" hands over to {setup_page}" if setup_page else "\"Set it up\" shows the steps to set a project up by a pull request"]),
                                          *([] if measure is KEEP else ["it writes a line to its log for each reading, naming the project read: turn it off when you have measured" if measure
                                                                        else "it no longer writes a line for each reading"]),
                                          *([] if told is KEEP else ["it is told when something happens on GitHub, and its page shows it sooner" if told else "it is no longer told when something happens on GitHub, and reads GitHub as it did before"]),
                                          *([] if often is KEEP else ["an open page asks it every few seconds whether anything changed" if often else "an open page asks it every half minute whether anything changed"]),
                                          *([] if copied is KEEP else ["it keeps what GitHub last said of each project, and asks again only what moved" if copied
                                                                       else f"it keeps no copy of what GitHub said. THE TABLE {copy_name(name)} IS LEFT, with what is in it, for {COPY_LASTS}: to remove it now, aws dynamodb delete-table --table-name {copy_name(name)}"]),
                                          *([] if reader is KEEP else [f"it starts {reader.function}, for the projects that is switched on for" if reader.function else "it starts no reader"]),
                                          *([] if feed is KEEP else [f"what GitHub's deliveries say is compared with what GitHub answers, and never shown: {feed.receiver} keeps it in the table {feed_name(name)}, for the {len(set(feed.accounts.split(',')))} accounts listed alone" if feed.on
                                                                     else f"{feed.receiver} keeps nothing more of GitHub's deliveries but numbers. THE TABLE {feed_name(name)} IS LEFT, with what is in it, for up to twelve months: "
                                                                          f"to remove it now, aws dynamodb delete-table --table-name {feed_name(name)}. "
                                                                          f"A stored copy written for an account on the list keeps its twelve months until it is next written: a project nobody opens again keeps them"]),
                                          *([] if roles is KEEP else [f"it asks {roles}-roles what role a person holds" if roles else "it asks nobody for roles"]),
                                          *([] if ai_keys is KEEP else ["people may keep their own AI keys on it" if ai_keys else "it keeps no more AI keys. Those it kept stay in its table, locked"]),
                                          *([] if agents is KEEP else ["people may connect their agents, which look and do nothing else" if agents else "it lets no agent in"]),
                                          *([] if auto is KEEP else ["it signs people in by itself when they arrive with no sign-in" if auto else "it shows the button to sign in, and begins nothing by itself"]),
                                          *trusts,
                                          *([] if secret is KEEP else ["people sign in by code again; the secret itself is untouched" if secret is None else f"people sign in by one click, and it may read {secret} and no other secret"]),
                                          *([] if key is KEEP else [(f"it locks its sign-ins with the key floors here share ({SHARED_ALIAS})" if key == "shared" else f"it locks its sign-ins with a key of its own ({floor.key_alias(name)})")
                                                                    + (", which its role may use only for its own address" if moving else ", as before; its leave was written again, for its own address")])])
                + ("." + " EVERYBODY ON THIS FLOOR SIGNS IN AGAIN, ONCE: what the key it had locked does not open with the new one, so the sessions kept are dropped as their cookies come back."
                   + old_key_words(aws, name, had_key, kinds[name], shared_key) if moving else ". Nobody was signed out: sessions are in its table.")
                + (agents_over(name, one) if agents is False and one["agents"] else ""))
        if newer and not env.get(BUILDERS) and (version_of(version) or (0,)) < version_of(COMMITS_SINCE) <= (version_of(one["version"]) or (0,)):
            aws.say(f"  Version {version} does not read builder commits from the table. If {name}'s are kept there (this tool cannot look), its Request page sends from no project until it runs {COMMITS_SINCE} or later.")
        say_loose(aws, one, env)
    return 0


def kept_paths(name: str, repos: list[str], repo: str) -> tuple[str, str]:
    """Where a floor given its projects keeps one's history and last cost report, in the bucket (factory/app.py's build:
    one project by its name whole; each of several in a folder of its own, in small letters)."""
    start = f"{name}/{repo.replace('/', '__')}." if len(repos) == 1 else f"{name}/{repo.lower()}/"
    return start + "history.json", start + "cost.json"


def record_steps(name: str, repos: list[str], address: str, decide: bool, account: str, region: str, back: bool = False) -> list[str]:
    """The commands a person runs with their own access, ready to paste: this tool can read or write neither a record nor
    an object (ASKS). `back`: only the copies, from the records' folders to the list's."""
    lines, bucket = [f"export AWS_REGION={region}"], f"s3://{floor.bucket_name(account)}/"
    for repo in repos:
        number = f"n=$(gh api repos/{repo} --jq .id)"
        if not back:
            served = f".venv/bin/python -m factory.served --store dynamodb://{table_name(name)} --hosted {address}"
            lines.append(f"{number} && {served} put {repo} --repo \"$n\" --show always{' --decide' if decide else ''} && {served} show {repo}")
        copies = []
        for old in kept_paths(name, repos, repo):
            new = f"{name}/{repo.lower()}/$n/" + ("history.json" if old.endswith("history.json") else "cost.json")
            copies.append("aws s3 cp " + " ".join(f'"{bucket}{path}"' for path in ((new, old) if back else (old, new))))
        lines.append(f"{number} && {{ {'; '.join(copies)}; }}")
    return lines


def move_projects(aws: Aws, name: str, to: str, repos: list[str] | None, checked: bool, plan: bool) -> int:
    """Change a floor, in place, from the projects it was given to the records in its store (`to`: "store"), or back
    ("list", with `repos`): one change of its settings, and nothing else of it. Everything that can be refused is asked
    first. It reads no record: `checked` is the person's word that each was put and shown (`--records-checked`), and
    `plan` prints the commands for that and changes nothing. No setting's value is said but the floor's address and projects."""
    one = function_there(aws, name)
    if one is None:
        raise Stop(f"No such floor: {name}")
    if one["state"] not in ("Active", "Inactive") or one["updating"] != "Successful":
        raise Stop(f"{name} is {one['state'].lower()}, and its last change is {one['updating'].lower()}: nothing was changed. Try again when it is ready.")
    if to == STORED:
        stored_fits(one["version"], name)
    route_fits(aws, one, one["version"])                 # as every `update`
    if one["stored"] == (to == STORED):
        if repos and [r.lower() for r in repos] != [r.lower() for r in one["repos"]]:
            raise Stop(f"{name} already serves a list. Nothing was changed: give --repo without --projects to change it.")
        aws.say(f"{name}: already so, left alone.")
        say_loose(aws, one, one["env"])
        return 0
    account, region, env = aws.account(), aws.region(), dict(one["env"])
    absent = [setting for setting in ("FACTORY_HOSTED", "FACTORY_SIGN_IN", "FACTORY_STORE", "FACTORY_KEEP", floor.KEY_VAR) if not env.get(setting)]
    if absent:
        raise Stop(f"{name} has no {', '.join(absent)}, which a floor that serves {STORED_WORDS} needs. Nothing was changed.")
    # Its role's leave is for this table and this folder, whole: so it holds for both kinds, and only while these are what the floor uses.
    if env["FACTORY_STORE"] != f"dynamodb://{table_name(name)}" or env["FACTORY_KEEP"].rstrip("/") != f"s3://{floor.bucket_name(account)}/{name}" or not floor.ADDRESS.fullmatch(env["FACTORY_HOSTED"]):
        raise Stop(f"{name}'s address, store or kept place is not as this tool gives it, so it cannot tell where the records go. Nothing was changed.")
    role = role_there(aws, name, account) if one["role"] == role_name(name) else None
    if role is None or not {TABLE_LEAVE, floor.FOLDER_LEAVE} <= set(role["inline"]):
        raise Stop(f"{name}'s role is not the one this tool makes ({role_name(name)}), with leave to use its table and its folder. Nothing was changed.")
    not_ours(name, one["others"])
    dropped = []
    if to == STORED:
        repos = floor.checked_repos(one["repos"])
        if not repos:
            raise Stop(f"{name} names no project. Nothing was changed.")
        env.pop("GITHUB_REPOSITORY", None)
        env.pop("GITHUB_REPOSITORIES", None)
        env[PROJECTS] = STORED
    else:
        dropped = [setting for setting in (LINK, NEWS, OFTEN, COPY, FEED, FEED_TABLE, FEED_ACCOUNTS, SIGN_UPS, ROLES, AGENTS) if env.pop(setting, None) is not None]      # the app refuses to start with these on a list
        env.pop(PROJECTS)
        floor.set_repos(env, repos)
    whatever = "" if to == STORED else " Every project named is served, and may be decided on where the floor decides, whatever its record says."
    also = f" It also loses {', '.join(dropped)}, which only the records' kind has." if dropped else ""
    if plan:
        aws.say(f"{name}: {', '.join(repos)}. NOTHING WAS CHANGED.")
        if to == STORED:
            aws.say("1. Run these, from a copy of Open Factory Floor. Each project must say \"is served\". The `aws s3 cp` lines are optional: they keep its history and last cost report. A file that is not there is no matter.")
        else:
            aws.say("1. To keep the history added since the move, run these. A file that is not there is no matter.")
        for line in record_steps(name, repos, env["FACTORY_HOSTED"].rstrip("/"), one["decide"], account, region, back=to != STORED):
            aws.say("   " + line)
        aws.say("2. Then: python3 hosting/aws_serverless.py update " + name + (" --projects store --records-checked" if to == STORED else " --projects list " + " ".join(f"--repo {r}" for r in repos)))
        if whatever or also:
            aws.say((whatever + also).strip())
        return 0
    if to == STORED and not checked:
        raise Stop(f"Each project needs its record first, or {name} would stop serving it. Nothing was changed. `update {name} --projects store --plan` prints the commands; "
                   "when every record shows, run this again with --records-checked.")
    try:
        aws("lambda", "update-function-configuration", "--function-name", function_name(name), "--environment", json.dumps({"Variables": env}))
    except Stop as e:                                    # only the kind of failure: what `aws` says of the words it was given could hold a setting's value
        kind = re.search(r"failed: An error occurred \(([A-Za-z]{1,60})\)", str(e))
        raise Stop(f"AWS did not take {name}'s new settings ({kind.group(1) if kind else 'no reason it gives in one word'}). `list` shows what it serves.") from None
    wait_ready(aws, name)
    if NEWS in dropped:                                  # only once the floor no longer reads it
        aws("iam", "delete-role-policy", "--role-name", role_name(name), "--policy-name", NEWS_LEAVE, missing=("NoSuchEntity",))
    if COPY in dropped:
        aws("iam", "delete-role-policy", "--role-name", role_name(name), "--policy-name", COPY_LEAVE, missing=("NoSuchEntity",))
    left = [table for setting, table in ((COPY, copy_name(name)), (FEED, feed_name(name))) if setting in dropped]
    if FEED in dropped:
        aws("iam", "delete-role-policy", "--role-name", role_name(name), "--policy-name", FEED_LEAVE, missing=("NoSuchEntity",))
        aws.say(f"THE FUNCTION THAT TAKES GITHUB'S DELIVERIES STILL KEEPS THEM. Take {FEED} off it, or remove it.")
    if left:
        aws.say(f"What GitHub said of the projects is still kept, shown to nobody, for {COPY_LASTS}. To remove it now: " + "; ".join(f"aws dynamodb delete-table --table-name {table}" for table in left))
    if ROLES in dropped:
        aws("iam", "delete-role-policy", "--role-name", role_name(name), "--policy-name", ROLES_LEAVE, missing=("NoSuchEntity",))
    undo = f" Back: update {name} --projects list " + " ".join(f"--repo {r}" for r in repos)
    aws.say(f"{name}: now serves {STORED_WORDS if to == STORED else ', '.join(repos)}. Nobody was signed out." + (undo if to == STORED else " Its records were left." + whatever) + also + (agents_over(name, one) if AGENTS in dropped else ""))
    return 0


def show(aws: Aws) -> int:
    there = floors(aws)
    if not there:
        aws.say("No floors on Lambda here yet.")
    shared = alias_arn(aws, SHARED_ALIAS) if there else None
    behind, shut, loose = [], [], []
    for f in there:
        fn, led = function_name(f["name"]), True
        if at_own_address(f["env"]):                     # reached through its API: public once the API may call it and the domain leads to the API; and led to once the name says so
            host = f["address"][len("https://"):]
            try:
                domain = domain_there(aws, f["name"], host)
            except Stop:
                domain = None
            public = bool(domain and domain["mappings"] and leave_to_call(aws, fn))
            zone = (domain or {}).get("tags", {}).get("zone")
            led = bool(public and zone and floor.ZONE.fullmatch(zone) and any(is_alias_to(r, domain) for r in named_records(aws, zone, host)))
            if public and not led:
                behind.append((f["name"], zone))
            try:
                if shut_out(aws, f, f["version"]):
                    shut.append((f["name"], f["version"]))
            except Stop:                                 # an API this tool cannot vouch for: `update` says what is wrong with it
                pass
        else:
            public = f["address"] and aws("lambda", "get-policy", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None \
                and aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None
        loose.append(agents_loose(aws, f, f["env"]))
        running = "not ready" if f["state"] not in ("Active", "Inactive") or f["updating"] != "Successful" else "unfinished" if not public else "behind" if not led \
            else "running" if f["state"] == "Active" else "asleep"
        key = "shared key" if shared and f["key"] == shared else "own key   "
        aws.say(f"{f['name']:<16} {f['version']:<9} {running:<10} {'decides' if f['decide'] else 'looks  '}  {'click' if f['secret'] else 'code '}  {key}  {f['address'] or '(no address yet)'}  ({STORED_WORDS if f['stored'] else floor.shown(f['repos'])})"
                + ("  signs in by itself" if f["auto"] else "") + ("  measuring readings" if f.get("measuring") else "") + ("  told by GitHub" if f.get("news") else "") + ("  checks often" if f.get("often") else "") + ("  stored copy" if f.get("copy") else "") + ("  AI keys" if f.get("ai_keys") else "") + ("  feed in shadow" if f.get("feed") else "") + (f"  asks {f['roles']}" if f.get("roles") else "") + ("  lets agents in" if f.get("agents") else "")
                + (f"  app {f['slug']}" if f.get("slug") else "") + (f"  sets up at {f['account']}" if f.get("account") else "") + (f"  trusts {len(f['builders'].split(','))} builder commit{'' if len(f['builders'].split(',')) == 1 else 's'}" if f["builders"] else ""))
    if any(not f["address"] for f in there):
        aws.say("A floor with no address yet was stopped part-way through being made: `create` with the same words carries on.")
    for name, zone in behind:
        aws.say(f"{name} is ready behind its address, which still leads elsewhere: `switch {name} --zone {zone or 'ZONE'}` takes the name to it (`--plan` first shows how).")
    for name, version in shut:
        aws.say(f"{name}'s open pages do not update: its API has the route `{VERSION_ROUTE}`, which version {version} does not take. Move it to {OFTEN_SINCE} or later, or take the route off its API.")
    for words in filter(None, loose):
        aws.say(words)
    sharers, alone = [f["name"] for f in there if shared and f["key"] == shared], [f["name"] for f in there if not (shared and f["key"] == shared)]
    if sharers:
        aws.say(f"{len(sharers)} floor{'' if len(sharers) == 1 else 's'} lock{'s' if len(sharers) == 1 else ''} with the one shared KMS key ({SHARED_ALIAS}): {', '.join(sharers)}. "
                "About a dollar a month between them, each held to its own address.")
    if alone:
        aws.say(f"{len(alone)} with a key of {'its' if len(alone) == 1 else 'their'} own, about a dollar a month each: {', '.join(alone)}. `update NAME --shared-key` moves one to the shared key.")
    return 0


def front_left(aws: Aws, name: str, there: dict | None) -> dict:
    """What there is of a floor's own front, to be taken away: found from the function's address, or, once the
    function is gone, from the tags of its API, its custom domain or its certificate. Anything of its names that
    this tool did not make is left, and said (`left`)."""
    found, left = {"api": None, "domain": None, "cert": None, "host": None, "zone": None, "apis": None}, []
    try:
        found["apis"] = {a.get("ApiId") for a in pages(aws, "apigatewayv2", "get-apis", "Items", "--starting-token")}      # every API here: a mapping to one that is gone is nobody's
        found["api"] = api_there(aws, name)
    except NotOurs as e:
        left.append(str(e).replace(" Nothing was changed: choose another name for the floor.", " It was left as it is."))
    except Stop:
        found["api"] = next((dict(a, id=a["ApiId"], tags=a.get("Tags") or {}) for a in pages(aws, "apigatewayv2", "get-apis", "Items", "--starting-token")
                             if a.get("Name") == api_name(name) and ours(a.get("Tags"), name)), None)      # changed by hand since, and still the floor's own: it goes
    host = (there["address"][len("https://"):] if there and at_own_address(there["env"]) else None) or ((found["api"] or {}).get("tags") or {}).get("address")
    certs = []
    if host is None:                                     # neither the function nor its API is left to say the address: a certificate of the floor's may
        for one in pages(aws, "acm", "list-certificates", "CertificateSummaryList", "--starting-token", "--certificate-statuses", "PENDING_VALIDATION", "ISSUED"):
            tags = {t.get("Key"): t.get("Value") for t in aws("acm", "list-tags-for-certificate", "--certificate-arn", one["CertificateArn"]).get("Tags") or []}
            if ours(tags, name) and tags.get("address"):
                host = tags["address"]
    if host:
        try:
            found["domain"] = domain_there(aws, name, host)
        except NotOurs as e:
            left.append(str(e).replace(" Nothing was changed.", " It was left as it is."))
        try:
            found["cert"] = certificate_there(aws, name, host)
        except Stop as e:                                # tagged as the floor's, and not one this tool asked for: never deleted
            left.append(str(e).split(" Nothing was made")[0] + " It was left as it is.")
    found["host"] = host
    tagged = [((found["api"] or {}).get("tags") or {}).get("zone"), ((found["domain"] or {}).get("tags") or {}).get("zone")]
    if found["cert"] and not any(tagged):                # the certificate, the last to go, says it too
        tagged.append({t.get("Key"): t.get("Value") for t in aws("acm", "list-tags-for-certificate", "--certificate-arn", found["cert"]["CertificateArn"]).get("Tags") or []}.get("zone"))
    found["zone"] = next((z for z in tagged if z and floor.ZONE.fullmatch(z)), None)
    found["left"] = left
    return found


def delete(aws: Aws, name: str) -> int:
    """Take a floor away: its address, its function, its role. What holds what was kept is left, and said. A floor at
    an address of its own loses, in this order, the name in the zone (only while it still leads to this floor's
    API), the custom domain's mapping, the custom domain, the API; then the function and its role; then the
    certificate (only when ACM says nothing uses it) and the record that proved the name for it (only when no other
    certificate here is for that name, and it still says what ACM said)."""
    account, region = aws.account(), aws.region()
    fn, role = function_name(name), role_name(name)
    there, why_not = function_there(aws, name), ""       # (a function of the name that is not this tool's stops it here)
    shared = alias_arn(aws, SHARED_ALIAS)
    was_shared = bool(there and shared and there["key"] == shared)
    try:
        held = role_there(aws, name, account)
    except Stop:                                         # a role of the name that carries more than this tool gives, or that others may take: it is not removed
        held, why_not = None, f"The role {role} was left as it is: it carries things this tool did not give it, or others than Lambda may take it. Look at it in the IAM console."
    # Its own front, if it may have one: a floor at its function URL has none, and nothing is looked for. Once the
    # function is gone it is looked for; but whoever may not read API Gateway and ACM (enough to take away a floor at
    # its function URL) is not stopped by that: such a floor had nothing there, and it is said.
    nothing = {"api": None, "domain": None, "cert": None, "host": None, "zone": None, "apis": None, "left": []}
    try:
        front = front_left(aws, name, there) if there is None or at_own_address(there["env"]) else nothing
    except Stop as e:
        if there is not None or not any(word in str(e) for word in ("AccessDenied", "UnauthorizedOperation", "not authorized")):
            raise
        front = {**nothing, "left": ["API Gateway and ACM could not be asked (this access may not read them), so nothing of an address of its own was looked for: "
                                     "a floor at its function URL has none."]}
    api, domain, cert, host, zone = front["api"], front["domain"], front["cert"], front["host"], front["zone"]
    if there is None and held is None and not why_not and not (api or domain or cert):
        raise Stop(f"No such floor: {name}. Nothing was removed." + (" " + " ".join(front["left"]) if front["left"] else ""))
    named = named_records(aws, zone, host) if domain and zone else []
    led = [r for r in named if is_alias_to(r, domain)]
    claim = always_on(aws, host) if led else None
    if claim:
        # Undoing in the wrong order: the name leads here, and an always-on floor of ours still claims the address.
        # Removing the alias would leave the name with no record at all, and the command `switch` printed to put the
        # always-on floor's record back (a DELETE of this very alias) would then fail whole.
        back = {"Name": host + ".", "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": claim[1]}]}
        raise Stop("\n".join([f"{host} leads to this floor, and the always-on floor {claim[0]} still claims that address. Taking this floor away now would leave the name with no record, "
                               "and the command `switch` printed to put it back would then fail. Nothing was removed. Put the name back first, in this order (the same AWS_REGION):",
                               *back_steps(claim[0], region, putting_back(zone, host, led[0], back)),
                               f"  (The record put back is the CNAME hosting/aws_floor.py writes, with its TTL of 300 seconds.) Then run `delete {name}` again."]))
    said = []
    # The name first: from here on nobody is sent to the floor. Only a record that leads to this floor's API.
    if domain and zone:
        for record in named:
            if is_alias_to(record, domain):
                aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Changes": [{"Action": "DELETE", "ResourceRecordSet": record}]}))
                said.append(f"the name {host} (it led to this floor; now it has no record, and leads nowhere)")
        others = [said_of(r) for r in named_records(aws, zone, host)]
        if others:
            front["left"].append(f"The name {host} was left as it is ({'; '.join(others)}): it does not lead to this floor.")
    elif domain:
        front["left"].append(f"Which zone {host} is in is not known (its custom domain carries no zone), so no record of it was touched: remove its alias by hand if it has one.")
    if domain:
        # Its mappings: to this floor's API, or to an API that is gone (deleted by hand), which leads nowhere.
        gone = lambda m: (api and m.get("ApiId") == api["id"]) or (front["apis"] is not None and m.get("ApiId") not in front["apis"])      # noqa: E731
        for mapping in domain["mappings"]:
            if gone(mapping):
                aws("apigatewayv2", "delete-api-mapping", "--api-mapping-id", mapping["ApiMappingId"], "--domain-name", host, missing=("NotFoundException",))
        if all(gone(m) for m in domain["mappings"]):
            aws("apigatewayv2", "delete-domain-name", "--domain-name", host, missing=("NotFoundException",))
            said.append(f"its custom domain in API Gateway ({host})")
        else:
            front["left"].append(f"The custom domain {host} was left: it leads to something else as well.")
    if api:
        aws("apigatewayv2", "delete-api", "--api-id", api["id"], missing=("NotFoundException",))      # with it go its integration, its route and its stage
        said.append(f"its API ({api['id']})")
    if there is not None:
        if aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None:
            aws("lambda", "delete-function-url-config", "--function-name", fn)      # first: from here on nobody can reach it
        aws("lambda", "delete-function", "--function-name", fn)
    if held is not None:
        for leave in held["inline"]:
            aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", leave, missing=("NoSuchEntity",))
        aws("iam", "delete-role", "--role-name", role, missing=("NoSuchEntity",))
    if cert:
        arn = cert["CertificateArn"]
        record = next((o.get("ResourceRecord") for o in cert.get("DomainValidationOptions") or [] if o.get("ResourceRecord")), None)
        using = [u for u in cert.get("InUseBy") or [] if not (host and u.endswith(f"/domainnames/{host}"))]      # (its own custom domain, gone just now, ACM may not have let go of yet)
        if using:
            front["left"].append(f"The certificate {arn} was left, with the record that proves the name for it: ACM says something else uses it ({', '.join(using)}).")
        else:
            # The proof first, then the certificate: stopped between the two, the next run finds the certificate by its
            # tags and finishes; and a certificate nothing uses needs no proof. The proof goes only when no other
            # certificate here is for the same name (ACM proves them all with the one record), and only as ACM said it.
            others = [c["CertificateArn"] for c in pages(aws, "acm", "list-certificates", "CertificateSummaryList", "--starting-token", "--certificate-statuses", "PENDING_VALIDATION", "ISSUED",
                                                         "--includes", "keyTypes=" + ",".join(KEY_TYPES))
                      if (c.get("DomainName") or "").lower() == host and c["CertificateArn"] != arn]
            proof = record and zone and next((r for r in named_records(aws, zone, record["Name"]) if r.get("Type") == record["Type"] and value_of(r) == record["Value"].rstrip(".")), None)
            if proof and not others:
                aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Changes": [{"Action": "DELETE", "ResourceRecordSet": proof}]}))
                said.append(f"the record that proved the name for its certificate ({record['Name']})")
                front["left"].append(f"The record that proved {host} was removed because no other certificate for that name is in this region ({region}), with keys of any kind. ACM proves a "
                                     f"name with that one record in every region, and other regions were not looked in: if a certificate for {host} lives in another, put it back: "
                                     f"{record['Name']} CNAME {record['Value']}")
            elif proof:
                front["left"].append(f"The record that proves {host} ({record['Name']}) was left: another certificate here is for the same name ({', '.join(others)}), and ACM proves both with it.")
            if aws("acm", "delete-certificate", "--certificate-arn", arn, missing=("ResourceInUseException", "ResourceNotFoundException")) is not None:
                said.append(f"its certificate ({arn})")
            else:
                front["left"].append(f"The certificate {arn} was left: ACM has not yet let go of it. It costs nothing, and nothing can use it. Run `delete {name}` again in a few minutes and it goes; "
                                     f"or remove it yourself: aws acm delete-certificate --certificate-arn {arn}")
    if not (api or domain or cert or said):              # a floor at its function URL, as it always was
        aws.say(f"Removed the floor {name}: its address, its function ({fn})" + (f" and its role ({role})" if not why_not else "") + ". Nothing answers there any more.")
    else:
        parts = [*said, *([f"its function ({fn})"] if there is not None else []), *([f"its role ({role})"] if held is not None else [])]
        aws.say(f"Removed the floor {name}: {', '.join(parts)}. Nothing answers there any more.")
    for words in ([why_not] if why_not else []) + front["left"]:
        aws.say(words)
    aws.say("Left, because they hold what was kept, and this tool removes nothing it could not make again:")
    aws.say(f"  the table {table_name(name)}: who was signed in (every token locked), and what was being worked on. All of it lapses within a week. A floor made again by this name takes it up. "
            + (f"It also holds the records of the projects this floor served, which do not lapse unless they were put with a lease: a floor made again by this name, at the address "
               f"{there['address']}, serves them again; at another address it does not see them. " if there and there["stored"] else "")
            + f"It costs nothing while nobody asks. To remove it: aws dynamodb delete-table --table-name {table_name(name)}")
    if there and there.get("copy"):
        aws.say(f"  the table {copy_name(name)}: what GitHub last said of each project. It is kept for {COPY_LASTS}. To remove it: aws dynamodb delete-table --table-name {copy_name(name)}")
    if there and there.get("feed"):
        aws.say(f"  the table {feed_name(name)}: what GitHub's deliveries said, kept for up to twelve months; and the function that writes it, which this tool did not make. To remove the table: aws dynamodb delete-table --table-name {feed_name(name)}")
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


def always_on(aws: Aws, host: str) -> tuple[str, str] | None:
    """(the name, App Runner's own name for its address) of an always-on floor of ours in this region that claims
    this address, or None. hosting/aws_floor.py writes the address's record as one CNAME to exactly that name. It
    only asks."""
    for one in floor.floors(aws):
        if one.get("address") == "https://" + host:
            found = aws("apprunner", "describe-custom-domains", "--service-arn", one["arn"])
            if any(d.get("DomainName") == host for d in found.get("CustomDomains") or []):
                target = (found.get("DNSTarget") or "").rstrip(".").lower()
                return (one["name"], target) if target else None
    return None


def always_on_target(aws: Aws, host: str) -> str | None:
    found = always_on(aws, host)
    return found[1] if found else None


def putting_back(zone: str, host: str, now: dict, back: dict) -> str:
    """The one command that puts the always-on floor's record back in place of this floor's alias, in one change."""
    batch = {"Comment": f"The address {host} goes back to the always-on floor", "Changes": [{"Action": "DELETE", "ResourceRecordSet": now}, {"Action": "CREATE", "ResourceRecordSet": back}]}
    return f"aws route53 change-resource-record-sets --hosted-zone-id {zone} --change-batch {shlex.quote(json.dumps(batch))}"


def back_steps(always: str, region: str, command: str) -> list[str]:
    """How to give the address back to the always-on floor, in the order that keeps its history and its address."""
    return [f"  1. AWS_REGION={region} python3 hosting/aws_floor.py pause {always}     (if it is not paused already: it says so, and does nothing)",
            f"  2. AWS_REGION={region} python3 hosting/aws_floor.py resume {always}    (it starts afresh and reads the history as this floor left it; it waits until it runs)",
            f"  3. {command}",
            "  Only in this order: a floor that ran on unpaused holds the history from when it started, and its first reading would write that over what was added here."]


def switch(aws: Aws, name: str, zone: str, was: str | None = None, plan: bool = False) -> int:
    """Take the address over: replace the one record the name has, which leads to an always-on floor of ours, with the
    alias to this floor's API, in one Route 53 change (the old record deleted and the new made, together, so the
    name is never without one). Route 53 deletes a record only when it is given exactly what the record says, so
    if it changed after it was looked at here the whole change is refused and nothing moves. `was`: the value the
    record must still hold (as `create` printed it). `plan`: look, say what would be sent, and send nothing."""
    account, region = aws.account(), aws.region()
    there = function_there(aws, name)
    if there is None or not at_own_address(there["env"]):
        raise Stop(f"There is no floor called {name} at an address of its own here" + (f" ({name} is at its function URL, {there['address']})" if there else "") + ". Nothing was changed.")
    host = there["address"][len("https://"):]
    named = zone_for(aws, zone, host)
    domain, api = domain_there(aws, name, host), api_there(aws, name)
    made_in = ((domain or {}).get("tags") or {}).get("zone") or ((api or {}).get("tags") or {}).get("zone")
    if made_in != zone:
        raise Stop(f"The floor {name} was made with its name in the zone {made_in or '(not said)'}, not {zone}. Nothing was changed: `switch` changes the zone the floor was made in, "
                   f"and no other (another zone of the same name is not the one the world asks).")
    fn_arn = f"arn:aws:lambda:{region}:{account}:function:{function_name(name)}"
    if api:
        api_as_made(api, fn_arn)
    ready = domain and api and api["integrations"] and api["routes"] and api["stages"] and [m.get("ApiId") for m in domain["mappings"]] == [api["id"]] \
        and any(gateway_leave_right(one, fn_arn, region, account, api["id"]) for one in leave_to_call(aws, function_name(name)))
    if not ready:
        raise Stop(f"The floor {name} is not finished behind its address yet (its API, its custom domain or the leave to call it is missing). Nothing was changed: "
                   f"run `create` with the same words first.")
    records = named_records(aws, zone, host)
    if len(records) == 1 and is_alias_to(records[0], domain):
        aws.say(f"{host} leads to the floor {name} already. Nothing was changed.")
        return 0
    if not records:
        raise Stop(f"{host} has no record in the zone {zone} ({named}): there is nothing to switch. `create` with the same words writes the name for the floor. Nothing was changed.")
    if len(records) > 1:
        raise Stop(f"{host} has {len(records)} records ({'; '.join(said_of(r) for r in records)}). This tool replaces one record that it made, and nothing else. Nothing was changed.")
    old = records[0]
    if was is not None and value_of(old) != was.rstrip("."):
        raise Stop(f"{host} says {said_of(old)} now, not {was} as given. Nothing was changed: look again before switching.")
    claim = always_on(aws, host)
    always, target = claim if claim else (None, None)
    plain = old.get("Type") == "CNAME" and value_of(old) and set(old) <= {"Name", "Type", "TTL", "ResourceRecords"}
    if not (plain and target and value_of(old).lower() == target):
        raise Stop(f"{host} says {said_of(old)}. That is not the record hosting/aws_floor.py writes for an always-on floor of ours here (one CNAME to the App Runner service that "
                   f"answers at https://{host}/" + (f", which is {target}" if target else ", and there is no such service in this account and region") + "). "
                   "This tool replaces only that, so that it never writes over a record by mistake. Nothing was changed: change it by hand if it is right to.")
    new = alias(host, domain)
    forward = {"Comment": f"The address {host} moves to the hosted factory floor {name} on Lambda", "Changes": [{"Action": "DELETE", "ResourceRecordSet": old}, {"Action": "CREATE", "ResourceRecordSet": new}]}
    command = putting_back(zone, host, new, old)
    pause = f"AWS_REGION={region} python3 hosting/aws_floor.py pause {always}"
    if plan:
        aws.say(f"`switch {name}` would send Route 53 this one change, in the zone {zone}, AND NOTHING WAS SENT:")
        aws.say("  " + json.dumps(forward))
        aws.say(f"It replaces {said_of(old)}, the always-on floor's ({always}), with {said_of(new)}, this floor's API.")
        aws.say(f"Then the always-on floor is to be paused at once: {pause}")
        aws.say("To put it back afterwards, in this order:")
        for line in back_steps(always, region, command):
            aws.say(line)
        return 0
    aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps(forward))
    aws.say(f"Switched: {host} now leads to the floor {name} on Lambda. It was {said_of(old)}, the always-on floor {always}'s.")
    aws.say(f"Resolvers that asked in the last {old.get('TTL', 300)} seconds keep sending people to the always-on floor until their answer lapses, and pages already open there keep "
            "asking it until it is paused. Everybody signs in again here, once: the sessions the always-on floor holds are its own.")
    aws.say("To put it back later, in this order (the same AWS_REGION):")
    for line in back_steps(always, region, command):
        aws.say(line)
    aws.say(f"To take the always-on floor away for good, once you are sure: AWS_REGION={region} python3 hosting/aws_floor.py delete {always} --zone {zone} "
            "(it leaves the name, which no longer says what App Runner said for it, and removes App Runner's own proof records).")
    aws.say(f"NOW, AT ONCE: {pause}")
    aws.say(f"  Why: until it is paused, the always-on floor still answers whoever reaches it, and a reading made there writes the kept history whole, from what it held when it "
            f"started, over what this floor adds from now on: those steps of the history are lost (nothing on GitHub is). Paused, it answers nobody and writes nothing, "
            f"and it is kept as it is, ready to be resumed.")
    return 0


def records_of(address: str) -> str:
    """The beginning every record of a floor's projects has in its table: the floor's own host (as the app reads
    FACTORY_HOSTED: factory/app.py's Site, which store.Dynamo puts before every name, with "|"), then `project/`."""
    found = floor.ADDRESS.fullmatch(address or "")
    if not found:
        raise Stop(f"{address!r} is not a floor's address. Nothing was printed.")
    return found.group(1) + "|" + RECORD_FAMILY


def writer_policy(account: str, region: str, name: str, address: str) -> dict:
    """The IAM policy that lets its holder add and remove this floor's projects, and nothing more: the three
    requests `.venv/bin/python -m factory.served` makes (GetItem for `show` and `remove`, PutItem for `put`, DeleteItem for
    `remove`), on the floor's own table, and only on names that begin with the floor's address and `project/`.
    `dynamodb:LeadingKeys` is the partition key (`name`) of the item asked for. `ForAllValues` would also hold for
    a request that named no key at all, so the `Null` condition requires one; Scan and Query are never given."""
    return {"Version": "2012-10-17", "Statement": [{
        "Sid": "AddAndRemoveProjects", "Effect": "Allow", "Action": list(RECORD_ACTIONS), "Resource": f"arn:aws:dynamodb:{region}:{account}:table/{table_name(name)}",
        "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": [records_of(address) + "*"]}, "Null": {"dynamodb:LeadingKeys": "false"}}}]}


def writer(aws: Aws, name: str, out=None, err=None) -> int:
    """Print, and only print, the IAM policy for something else that adds and removes this floor's projects
    (`writer_policy`): the document alone on standard output, to be piped; what it is, on standard error. It asks
    AWS three things (the account, the region, the function's settings) and makes, attaches and changes nothing."""
    out, err = out or sys.stdout, err or sys.stderr
    account, region = aws.account(), aws.region()
    there = function_there(aws, name)
    if there is None:
        raise Stop(f"No such floor: {name}. Nothing was printed.")
    if not there["stored"]:
        raise Stop(f"{name} serves the projects it was given ({', '.join(there['repos'])}), and reads no record: there is nothing for anything else to add or remove. Nothing was printed.")
    if not there["address"]:
        raise Stop(f"{name} has no address yet: it was stopped part-way through being made, and its records are kept under its address. Nothing was printed: finish it with `create` and the same words first.")
    print(json.dumps(writer_policy(account, region, name, there["address"]), indent=2), file=out)
    print(f"Above: an IAM policy for something else that adds and removes the projects of the floor {name} ({there['address']}), and nothing more. Nothing was made or attached: "
          "give it to whatever is to do that (a role or a user of its own), in IAM. It allows dynamodb:GetItem, PutItem and DeleteItem on the table "
          f"{table_name(name)}, and only for names that begin with {records_of(there['address'])} (the floor's address, then project/): the three requests "
          "`.venv/bin/python -m factory.served` makes. Whoever holds it can add any project to the floor, and remove any. Adding can only offer a project that GitHub still decides on, "
          "person by person; it never lets anybody in whom GitHub would not. It gives no leave to read sessions, or anything else in the table, to list or scan it, or to use the key. "
          "docs/SERVERLESS.md says more.", file=err)
    return 0


def figure(aws: Aws, namespace: str, metric: str, dimension, start: str, end: str) -> float:
    dimensions = [dimension] if isinstance(dimension, str) else list(dimension)
    found = aws("cloudwatch", "get-metric-statistics", "--namespace", namespace, "--metric-name", metric, "--dimensions", *dimensions, "--start-time", start, "--end-time", end,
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
    asked = None
    if at_own_address(there["env"]):                     # and the requests its API took, the ones it turned away among them
        try:
            api = api_there(aws, name)
        except Stop:
            api = None
        asked = figure(aws, "AWS/ApiGateway", "Count", (f"Name=ApiId,Value={api['id']}", f"Name=Stage,Value={DEFAULT}"), start, end) if api else 0.0
    lines = [*([("API Gateway requests (HTTP API)", f"{asked:,.0f}", asked * prices["gateway_request"])] if asked is not None else []),
             ("Lambda requests", f"{requests:,.0f}", requests * prices["request"]),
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
    write = sub.add_parser("writer", help="print (and only print) the IAM policy that lets something else add and remove a floor's projects, kept as records in its store, and nothing more")
    write.add_argument("name")
    one = sub.add_parser("image", help="build and push the Lambda container for a version (run at a checkout of that version)")
    one.add_argument("version")
    new = sub.add_parser("create", help="make a floor, or carry on making one")
    new.add_argument("name", help="short name for the floor: lower-case letters, digits, dashes")
    new.add_argument("--repo", action="append", help="OWNER/REPO; give it again for each further project the floor serves. Or, in its place, --projects store")
    new.add_argument("--projects", choices=(STORED,), help="`store`: serve the projects kept as records in the floor's store, added and removed while it runs "
                     "(.venv/bin/python -m factory.served), in place of --repo. Needs version " + STORED_SINCE + " or later")
    new.add_argument("--not-served-link", metavar="URL", help="with --projects store: the https address of a page saying how to have a project served on the floor")
    new.add_argument("--client-id", required=True, help="the GitHub App's public client id")
    new.add_argument("--version", required=True)
    new.add_argument("--decide", action="store_true", help="let people decide from the floor")
    new.add_argument("--secret", default="", help="the name or ARN of the Secrets Manager secret holding the GitHub App's client secret: turns on signing in by one click")
    new.add_argument("--sign-in-auto", choices=("on", "off"), default="off", help="with --secret: `on` begins the one-click sign-in by itself when a person arrives with no "
                     "sign-in, in place of showing the button (default off). Needs version " + AUTO_SINCE + " or later (docs/APP.md)")
    new.add_argument("--builder-commits", metavar="COMMITS", help="the full commit ids of the builder versions (v0.127.0 or later) the floor's Request page may trust, "
                     "separated by commas or spaces, besides those its image holds. Not needed from 0.160.35 (docs/REQUESTS.md)")
    new.add_argument("--copies", type=int, default=COPIES, help=f"how many copies may run at once (default {COPIES})")
    new.add_argument("--memory", type=int, default=MEMORY, help=f"MB of memory for each copy (default {MEMORY})")
    new.add_argument("--timeout", type=int, default=TIMEOUT, help=f"seconds one run may take, a reading of GitHub among them (default {TIMEOUT})")
    new.add_argument("--theme", help="the floor's own theme, its colours and fonts (default: transit from 0.103.1, classic before). Each person may still choose another for themselves")
    new.add_argument("--own-key", action="store_true", help="give the floor a KMS key of its own (about a dollar a month) and not the one key the floors here share")
    new.add_argument("--plain-trust", action="store_true", help="make the role one Lambda may take without the condition on the account. Only if `create` has said Lambda would not take "
                     "the role as this tool makes it (docs/SERVERLESS.md)")
    new.add_argument("--plan", action="store_true", help="ask AWS nothing and make nothing: print every aws command a first `create` would run, in order")
    new.add_argument("--address", default="", help="https://NAME: an address of its own, through an API Gateway HTTP API, and no function URL. Needs --zone")
    new.add_argument("--zone", default="", help="with --address: the Route 53 hosted zone id the name is in (in this account)")
    move = sub.add_parser("switch", help="take a floor's address over from the always-on floor that answers there: one change of one record, said how to put back")
    move.add_argument("name")
    move.add_argument("--zone", required=True, help="the Route 53 hosted zone id the floor's address is in")
    move.add_argument("--was", help="the value the name's record must still hold (as `create` printed it)")
    move.add_argument("--plan", action="store_true", help="look, and say what would be sent, and send nothing")
    up = sub.add_parser("update", help="change floors' version, whether one lets people decide, one's projects, its secret, or which key it locks with")
    up.add_argument("names", nargs="*")
    up.add_argument("--all", action="store_true")
    up.add_argument("--version")
    up.add_argument("--decide", choices=("on", "off"))
    up.add_argument("--repo", action="append", help="OWNER/REPO; the floor's projects become exactly the ones given")
    up.add_argument("--secret", help="the name or ARN of a Secrets Manager secret, or `none` to take it away")
    up.add_argument("--theme", help="the floor's own theme: its colours and fonts, for everybody who has not chosen another for themselves")
    up.add_argument("--projects", choices=(STORED, "list"), help="move one floor, by itself: `store`, to the projects kept as records in its store (first --plan, then --records-checked); "
                    "`list`, back to the ones given with --repo")
    up.add_argument("--records-checked", action="store_true", help="with --projects store: every project's record was put and shown, as --plan says")
    up.add_argument("--plan", action="store_true", help="with --projects: print what to run, and change nothing")
    up.add_argument("--not-served-link", metavar="URL", help="on a floor that serves the projects kept as records: the https address of a page saying how to have a project served there, or `none` to take it away")
    up.add_argument("--sign-in-auto", choices=("on", "off"), help="on a floor that signs people in with one click: `on` begins that sign-in by itself when a person arrives with "
                    "no sign-in; `off` shows the button again. Needs version " + AUTO_SINCE + " or later")
    up.add_argument("--builder-commits", metavar="COMMITS", help="the full commit ids of the builder versions (v0.127.0 or later) the floor's Request page may trust, "
                    "separated by commas or spaces, besides those its image holds; or `none` to have it trust none at all. Not needed from 0.160.35: its image holds the released ones. Left out, the floor keeps what it has")
    slugs = up.add_mutually_exclusive_group()
    slugs.add_argument("--app-slug", metavar="SLUG", help="for floors named: the GitHub App's slug, for \"Connect another organisation\" (GitHub's own page to install it); "
                       "an empty value takes it away")
    slugs.add_argument("--no-app-slug", action="store_true", help="take the GitHub App's slug away: the page then says it in a plain sentence, with no link")
    accounts = up.add_mutually_exclusive_group()
    accounts.add_argument("--account", metavar="ADDRESS", help="for floors named: the https address of an account service's setup page, where \"Set it up\" hands over; "
                          "an empty value takes it away")
    accounts.add_argument("--no-account", action="store_true", help="take the setup page away: the page then shows the steps to set a project up by a pull request")
    up.add_argument("--measure-readings", choices=("on", "off"), help="for floors named: `on` writes a few lines to the floor's log for each reading, naming the project read "
                    "and what the reading was made of (docs/APP.md); meant to be on briefly, to measure. `off` takes it away")
    up.add_argument("--github-news", choices=("on", "off"), help="for floors named that serve the projects kept as records: `on` has the floor read what GitHub's deliveries marked in its table "
                    "factory-floor-NAME-inbox, which must be there (docs/SERVERLESS.md, \"Told by GitHub\"). `off` takes it away. Needs version " + NEWS_SINCE + " or later")
    up.add_argument("--check-often", choices=("on", "off"), help="with --github-news, on a floor whose API gives that question a limit of its own (docs/SERVERLESS.md, \"Told by GitHub\"): `on` has an open page ask every few seconds "
                    "whether anything changed; `off` puts it back to every half minute. Needs version " + OFTEN_SINCE + " or later")
    up.add_argument("--stored-copy", choices=("on", "off"), help="for floors named that serve the projects kept as records: `on` makes the table factory-floor-NAME-copy and keeps there what GitHub last "
                    "said of each project (docs/SERVERLESS.md, \"The stored copy\"), so that a reading asks only what moved; `off` stops it. Needs version " + COPY_SINCE + " or later")
    up.add_argument("--feed", choices=("off", "shadow"), help="for one floor with a stored copy, with --receiver: `shadow` has the function that takes GitHub's deliveries keep the few fields the page is "
                    "drawn from, in the table factory-floor-NAME-feed, and the floor compare them with what GitHub answers. Nothing is shown from them (docs/SERVERLESS.md, \"The feed\"). Needs version " + FEED_SINCE + " or later")
    up.add_argument("--receiver", metavar="FUNCTION", help="with --feed or --reader: the function that takes GitHub's deliveries, in this account and region")
    up.add_argument("--reader", metavar="FUNCTION", help="for one floor that keeps the stored copy and is told by GitHub: its reader, factory-floor-NAME-reader (docs/READER.md), or `off`. "
                    "With --receiver, the function that takes its deliveries is told too. Needs version " + READER_SINCE + " or later")
    up.add_argument("--feed-installations", metavar="N,N", help="with --feed shadow: the GitHub App's installations whose deliveries are kept, by number")
    up.add_argument("--feed-accounts", metavar="N,N", help="with --feed shadow: the GitHub accounts whose repositories they are of, by number. The floor is given this list too: only their projects have a feed, and a stored copy kept twelve months")
    up.add_argument("--roles", choices=("on", "off"), help="for floors named that serve the projects kept as records: `on`, with --service, has the floor ask that account service what role a person "
                    "holds in an organisation (docs/SERVERLESS.md, \"Roles\"). `off` takes it away. Needs version " + ROLES_SINCE + " or later")
    up.add_argument("--ai-keys", metavar="KEY", help="for floors named: a KMS key you made for this alone, by its alias or ARN, to lock the AI keys people put in with; or `off` "
                    "(docs/SERVERLESS.md, \"People's own AI keys\"). Needs version " + AI_KEYS_SINCE + " or later")
    up.add_argument("--service", metavar="NAME", help="with --roles on: the account service's own function, in this account and region")
    up.add_argument("--agent-routes", action="store_true", help="for one floor, by itself, and before --agents on: make the two routes agents come by on its API, and print how their limits are given by hand")
    up.add_argument("--agents", choices=("on", "off"), help="for floors named that serve the projects kept as records and sign in with one click: `on` lets people connect their own agents, to look and "
                    "nothing else (docs/YOUR_AGENTS.md). Refused until --agent-routes was run and the routes have their limits. `off` refuses every agent at once")
    which = up.add_mutually_exclusive_group()
    which.add_argument("--shared-key", action="store_true", help="move the floors named to the one KMS key the floors here share. Everybody on them signs in again, once")
    which.add_argument("--own-key", action="store_true", help="give each floor named a KMS key of its own. Everybody on them signs in again, once")
    gone = sub.add_parser("delete", help="take a floor away: its address, its function and its role. What was kept is left")
    gone.add_argument("name")
    bill = sub.add_parser("cost", help="what a floor's own figures come to at list prices")
    bill.add_argument("name")
    bill.add_argument("--days", type=int, default=7)
    for flag, key, words in (("--per-request", "request", "one Lambda request"), ("--per-gb-second", "gb_second", "one GB-second of Lambda"), ("--per-read", "read", "one DynamoDB read unit"),
                             ("--per-write", "write", "one DynamoDB write unit"), ("--per-log-gb", "log_gb", "one GB of logs taken in"), ("--key-month", "key_month", "a KMS key for a month"),
                             ("--per-gateway-request", "gateway_request", "one request to a floor's HTTP API (a floor at an address of its own)")):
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
        if args.what == "writer":
            return writer(aws, args.name)
        if args.what == "image":
            return image(aws, args.version)
        if args.what == "delete":
            return delete(aws, args.name)
        if args.what == "switch":
            if not floor.ZONE.fullmatch(args.zone):
                raise Stop("--zone is a Route 53 hosted zone id, such as Z0123456789ABCDEFGHIJ.")
            return switch(aws, args.name, args.zone, args.was, args.plan)
        if args.what == "cost":
            if not 1 <= args.days <= 60:
                raise Stop("--days is from 1 to 60.")
            return cost(aws, args.name, args.days, {key: getattr(args, key) for key in PRICES})
        if args.what == "update":
            if args.all and args.names:
                raise Stop("Name floors, or give --all: not both.")
            if args.repo and args.projects == STORED:
                raise Stop("A floor serves the projects given with --repo, or the projects kept as records in its store: not both. Nothing was changed.")
            if args.projects:
                if args.all or len(args.names) != 1:
                    raise Stop("--projects moves one floor: name that floor, and only that one.")
                if not floor.NAME.fullmatch(args.names[0]):
                    raise Stop("A floor's name is lower-case letters, digits and dashes, starting with a letter.")
                if any(value not in (None, False) for key, value in vars(args).items() if key not in ("what", "names", "projects", "repo", "records_checked", "plan")):
                    raise Stop("--projects goes by itself: make any other change in an update of its own. Nothing was changed.")
                if args.projects == "list" and (args.records_checked or not args.repo):
                    raise Stop("--projects list goes with --repo OWNER/REPO, once for each project, and not with --records-checked. Nothing was changed.")
                return move_projects(aws, args.names[0], args.projects, floor.checked_repos(args.repo) if args.repo else None, args.records_checked, args.plan)
            if args.agent_routes:
                if args.all or len(args.names) != 1 or not floor.NAME.fullmatch(args.names[0]) or any(value not in (None, False) for key, value in vars(args).items() if key not in ("what", "names", "agent_routes")):
                    raise Stop("--agent-routes goes by itself, for one floor you name. Nothing was changed.")
                return agent_routes(aws, args.names[0])
            if args.plan or args.records_checked:
                raise Stop("--plan and --records-checked go with --projects. Nothing was changed.")
            if args.not_served_link not in (None, "none") and not link_fits(args.not_served_link):
                raise Stop(LINK_WORDS + " `--not-served-link none` takes the link away. Nothing was changed.")
            if (args.roles == "on") != (args.service is not None) or args.service is not None and not SERVICE.fullmatch(args.service):
                raise Stop("--roles on goes with --service NAME, the name of the account service's own function; --roles off goes without it. Nothing was changed.")
            if args.ai_keys is not None and args.ai_keys != "off" and not (floor.KEY_ARN.fullmatch(args.ai_keys) or re.fullmatch(r"alias/[A-Za-z0-9/_-]{1,250}", args.ai_keys)):
                raise Stop("--ai-keys takes a KMS key's alias (alias/NAME) or ARN, or off. Nothing was changed.")
            if args.reader is not None and (args.feed is not None or not args.reader):
                raise Stop("--reader goes with the reader's name, or off, and not with --feed. Nothing was changed.")
            if (args.feed is None) != (args.receiver is None) and args.reader is None or args.receiver is not None and not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", args.receiver):
                raise Stop("--feed goes with --receiver FUNCTION, the name of the function that takes GitHub's deliveries. Nothing was changed.")
            lists = (args.feed_installations, args.feed_accounts)
            if args.feed == "shadow" and not all(one and NUMBERS.fullmatch(one) for one in lists) or args.feed != "shadow" and any(one is not None for one in lists):
                raise Stop("--feed shadow goes with --feed-installations and --feed-accounts, GitHub's numbers with commas between, and --feed off without them. Nothing was changed.")
            given = KEEP if args.builder_commits is None else None if args.builder_commits == "none" else builders_fit(args.builder_commits)
            if given is not KEEP and given is None and args.builder_commits != "none":
                raise Stop(BUILDERS_WORDS + " Nothing was changed.")
            return update(aws, args.names, args.all, args.version, None if args.decide is None else args.decide == "on", floor.checked_repos(args.repo) if args.repo else None,
                          KEEP if args.secret is None else None if args.secret == "none" else args.secret, "shared" if args.shared_key else "own" if args.own_key else KEEP,
                          KEEP if args.theme is None else floor.checked_theme(args.theme), KEEP if args.not_served_link is None else None if args.not_served_link == "none" else args.not_served_link,
                          KEEP if args.sign_in_auto is None else args.sign_in_auto == "on", given,
                          KEEP if args.measure_readings is None else args.measure_readings == "on",
                          None if args.no_app_slug or args.app_slug == "" else KEEP if args.app_slug is None else args.app_slug,
                          None if args.no_account or args.account == "" else KEEP if args.account is None else args.account,
                          KEEP if args.github_news is None else args.github_news == "on", KEEP if args.check_often is None else args.check_often == "on",
                          KEEP if args.stored_copy is None else args.stored_copy == "on", KEEP if args.roles is None else args.service,
                          KEEP if args.agents is None else args.agents == "on",
                          KEEP if args.feed is None else Feeding(args.feed == "shadow", args.receiver, args.feed_installations, args.feed_accounts),
                          KEEP if args.reader is None else Reading(None if args.reader == "off" else args.reader, args.receiver),
                          KEEP if args.ai_keys is None else None if args.ai_keys == "off" else args.ai_keys)
        stored = args.projects == STORED
        builders = builders_fit(args.builder_commits) if args.builder_commits is not None else None
        if args.builder_commits is not None and builders is None:
            raise Stop(BUILDERS_WORDS.replace(" `--builder-commits none` has it trust none.", "") + " Nothing was made.")
        if bool(args.repo) == stored:
            raise Stop("Give the projects the floor serves with --repo OWNER/REPO, or --projects store for a floor that serves the projects kept as records in its store "
                       "(added and removed while it runs): one of the two, not both. Nothing was made.")
        if args.not_served_link is not None and not stored:
            raise Stop("--not-served-link goes with --projects store: only a floor that serves the projects kept as records in its store says it (the app refuses to start with it otherwise).")
        if args.not_served_link is not None and not link_fits(args.not_served_link):
            raise Stop(LINK_WORDS)
        if stored:
            stored_fits(args.version, args.name)
        if not floor.CLIENT.fullmatch(args.client_id):
            raise Stop("--client-id is the GitHub App's public client id (it starts with Iv), not a secret.")
        if not (1 <= args.copies <= 100 and 128 <= args.memory <= 3008 and 30 <= args.timeout <= 900):
            raise Stop("--copies is from 1 to 100, --memory from 128 to 3008 (MB), --timeout from 30 to 900 (seconds).")
        host = None
        if args.address or args.zone:
            given = floor.ADDRESS.fullmatch(args.address)
            if not given or NOT_A_NAME.fullmatch(given.group(1)):
                raise Stop("--address is the https address people will use, such as https://floor.example.com, with nothing after the name (and a name of your own, not one of AWS's).")
            if not floor.ZONE.fullmatch(args.zone):
                raise Stop("--address goes with --zone: the Route 53 hosted zone id the name is in, such as Z0123456789ABCDEFGHIJ.")
            host = given.group(1)
        if args.plan:
            region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
            if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", region):
                raise Stop("--plan asks AWS nothing, so it cannot ask your profile which region: set AWS_REGION.")
            say = aws.say
            say(f"What `create {args.name}` would run in an account where nothing of this floor is there yet. NOTHING IS ASKED OF AWS AND NOTHING IS MADE.")
            say(f"The account is written {Pretend.ACCOUNT}, the key KEY-ID and the address url-id: AWS says what those are as each is made. Where a real run finds a thing there already, it leaves it and goes on.")
            if host:
                say(f"For an address of its own: the certificate is written CERT-ID, the API API-ID, and the API's own name for the address d-DOMAIN-ID. The zone {args.zone} is taken to be "
                    f"the one {host} is in, and to have no record of that name yet: where a real run finds one, it stops before the last step and `switch` is what changes it.")
            aws = Aws(run=Pretend(say, region, host), say=lambda text: say("     (it would say: " + text.replace("\n", " ") + ")"), sleep=lambda seconds: None)
        return create(aws, args.name, [] if stored else floor.checked_repos(args.repo), args.client_id, args.version, args.decide, None if args.secret in ("", "none") else args.secret, args.copies,
                      args.memory, args.timeout, args.plain_trust, args.own_key, host, args.zone or None, floor.checked_theme(args.theme) if args.theme else None, stored, args.not_served_link,
                      args.sign_in_auto == "on", builders)
    except Stop as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
