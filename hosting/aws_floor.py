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

It drives the `aws` command you are already signed in with (AWS_PROFILE and AWS_REGION choose the account and the
region), and `docker` for `image`. It holds no secret and makes none: the floor's container is given a role that
can read and write its own folder of the bucket and nothing else. Everything it makes is named `factory-floor-…`
or `factory-…` and tagged project=factory.

`update` changes the version, or whether deciding is on, and nothing else: every other setting is read from the
running service and sent back as it was. Updating a floor restarts it, which signs everybody out of it.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time

NAME = re.compile(r"[a-z][a-z0-9-]{0,30}")
REPO = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9._-]{1,100}")
ADDRESS = re.compile(r"https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9])/?")
CLIENT = re.compile(r"Iv[0-9A-Za-z.]{8,40}")
VERSION = re.compile(r"\d+\.\d+\.\d+")
ZONE = re.compile(r"[A-Z0-9]{8,40}")
PREFIX, IMAGES, ONE_COPY, PULL_ROLE = "factory-floor-", "factory-app", "factory-one-copy", "AppRunnerECRAccessRole"
TAGS = [{"Key": "project", "Value": "factory"}]
LIFECYCLE = {"ID": "old-versions", "Status": "Enabled", "Filter": {}, "NoncurrentVersionExpiration": {"NoncurrentDays": 14}}      # old copies kept a fortnight


class Stop(Exception):
    """It cannot go on. The message says why, in words for the person running it."""


class Aws:
    """The `aws` command. Every call is one command, its answer read as JSON; a failure is None when `missing` names
    the words AWS uses for "there is no such thing", and stops everything otherwise."""

    def __init__(self, run=subprocess.run, say=print, sleep=time.sleep):
        self.run, self.say, self.sleep = run, say, sleep

    def __call__(self, *args: str, missing: tuple = (), text: bool = False):
        done = self.run(["aws", *args, "--output", "text" if text else "json"], capture_output=True, text=True)
        if done.returncode != 0:
            if any(word in (done.stderr or "") for word in missing):
                return None
            raise Stop(f"aws {' '.join(args[:2])} failed: {(done.stderr or '').strip().splitlines()[-1] if (done.stderr or '').strip() else 'no reason given'}")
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
        env = (image.get("ImageConfiguration") or {}).get("RuntimeEnvironmentVariables") or {}
        out.append({"name": service["ServiceName"][len(PREFIX):], "arn": service["ServiceArn"], "status": service["Status"], "source": service["SourceConfiguration"],
                    "version": image["ImageIdentifier"].rsplit(":", 1)[-1], "address": env.get("FACTORY_HOSTED"), "repo": env.get("GITHUB_REPOSITORY"),
                    "decide": env.get("FACTORY_DECIDE") == "1", "keep": env.get("FACTORY_KEEP")})
    return out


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


def sent_back(source: dict, version: str | None = None, decide: bool | None = None) -> dict:
    """A service's source settings as they are, to send back whole, with only the version or deciding changed.
    (App Runner replaces these as one: anything left out would be dropped.)"""
    image = source["ImageRepository"]
    config = dict(image.get("ImageConfiguration") or {})
    env = dict(config.get("RuntimeEnvironmentVariables") or {})
    if decide is True:
        env["FACTORY_DECIDE"] = "1"
    elif decide is False:
        env.pop("FACTORY_DECIDE", None)
    config["RuntimeEnvironmentVariables"] = env
    identifier = image["ImageIdentifier"].rsplit(":", 1)[0] + ":" + version if version else image["ImageIdentifier"]
    out = {"AutoDeploymentsEnabled": bool(source.get("AutoDeploymentsEnabled")), "ImageRepository": {"ImageIdentifier": identifier, "ImageRepositoryType": image["ImageRepositoryType"], "ImageConfiguration": config}}
    if (source.get("AuthenticationConfiguration") or {}).get("AccessRoleArn"):
        out["AuthenticationConfiguration"] = {"AccessRoleArn": source["AuthenticationConfiguration"]["AccessRoleArn"]}
    return out


def update(aws: Aws, names: list[str], everything: bool, version: str | None, decide: bool | None) -> int:
    if version is None and decide is None:
        raise Stop("Update what? Give --version, or --decide on|off.")
    if version and not has_image(aws, version):
        raise Stop(f"There is no image for version {version} yet: make it with `image {version}`.")
    there = floors(aws)
    chosen = there if everything else [f for f in there if f["name"] in names]
    absent = [] if everything else sorted(set(names) - {f["name"] for f in there})
    if absent or not chosen:
        raise Stop("No such floor: " + ", ".join(absent) if absent else "Which floors? Name them, or give --all.")
    if decide is not None and everything:
        raise Stop("Deciding is turned on or off for floors you name, never for --all.")
    for floor in chosen:                                 # all looked at before any is touched
        if floor["status"] != "RUNNING":
            raise Stop(f"{floor['name']} is {floor['status']}, not running: nothing was changed. Try again when it is.")
    for floor in chosen:
        new = sent_back(floor["source"], version, decide)
        if new == sent_back(floor["source"]):
            aws.say(f"{floor['name']}: already so, left alone.")
            continue
        aws("apprunner", "update-service", "--service-arn", floor["arn"], "--source-configuration", json.dumps(new))
        aws.say(f"{floor['name']}: updating" + (f" to {version}" if version else "") + ("" if decide is None else f", deciding {'on' if decide else 'off'}") + "…")
        aws.sleep(30)                                    # App Runner says "running" for a moment before it begins
        wait_running(aws, floor["arn"], floor["name"])
        now = aws("apprunner", "describe-service", "--service-arn", floor["arn"])["Service"]["SourceConfiguration"]
        if sent_back(now) != new:                        # App Runner puts the old one back when the new one will not start
            raise Stop(f"{floor['name']}: the change did not take: App Runner went back to what was running before. Nothing further was changed. Its log in the App Runner console says why.")
        aws.say(f"{floor['name']}: running. Everybody was signed out of it by the restart.")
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


def ensure_shared(aws: Aws, account: str, region: str, state: str) -> tuple[str, str]:
    """What every floor in the account shares: the bucket, the one-copy setting, the role that pulls the image.
    Made only if absent. `state` is bucket_state's answer. -> (the one-copy setting's arn, the pulling role's arn)"""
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
        if attached or set(inline) - {"keep-own-folder"}:
            raise Stop(f"There is already a role called {role} that allows other things. Nothing was changed: remove it, or choose another name for the floor.")
    return found


def ensure_role(aws: Aws, name: str, account: str) -> str:
    """The floor's own role: its own folder of the bucket, and nothing else."""
    role, bucket = PREFIX + name, bucket_name(account)
    found = role_there(aws, name)
    if found is None:
        found = aws("iam", "create-role", "--role-name", role, "--description", f"The hosted factory floor {name}: its own folder of one bucket", "--tags", json.dumps(TAGS),
                    "--assume-role-policy-document", json.dumps({"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "tasks.apprunner.amazonaws.com"}, "Action": "sts:AssumeRole",
                                                                                                           "Condition": {"StringEquals": {"aws:SourceAccount": account}}}]}))
    # Its own folder, in a bucket of this account, and nothing else. (Not even listing: a first start with nothing
    # kept is told "refused" by S3 where it would be told "not there", and the app says so once and carries on.)
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", "keep-own-folder", "--policy-document", json.dumps({"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": f"arn:aws:s3:::{bucket}/{name}/*", "Condition": {"StringEquals": {"s3:ResourceAccount": account}}}]}))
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


def create(aws: Aws, name: str, repo: str, address: str, client: str, version: str, zone: str | None, decide: bool) -> int:
    host = ADDRESS.fullmatch(address).group(1)
    account, region = aws.account(), aws.region()
    if not has_image(aws, version):
        raise Stop(f"There is no image for version {version} yet: make it with `image {version}`.")
    existing = next((f for f in floors(aws) if f["name"] == name), None)
    if existing and (existing["repo"], existing["address"]) != (repo, f"https://{host}"):
        raise Stop(f"There is already a floor called {name}, for {existing['repo']} at {existing['address']}. Choose another name.")
    if existing:
        arn, decide = existing["arn"], existing["decide"]        # as it is: `update` is what changes a floor that exists
        ensure_role(aws, name, account)                          # its role's leave is brought to what this version gives
        aws.say(f"{name} is already there: carrying on with its address.")
    else:
        # Everything that can be refused is asked first, and only asked: a role of the floor's name that allows other
        # things, a bucket of the shared name that is not this tool's, the address already in the zone. A refusal
        # then leaves nothing half made.
        role_there(aws, name)
        state = bucket_state(aws, account)
        if zone and in_zone(aws, zone, host):            # a new floor's address is a new name: one already there says something else
            raise Stop(f"The zone already has {host}. saying something else. Nothing was made: remove it or choose another address.")
        role = ensure_role(aws, name, account)
        one, pull = ensure_shared(aws, account, region, state)
        env = {"FACTORY_HOSTED": f"https://{host}", "FACTORY_SIGN_IN": client, "GITHUB_REPOSITORY": repo, "FACTORY_KEEP": f"s3://{bucket_name(account)}/{name}", "AWS_REGION": region,
               **({"FACTORY_DECIDE": "1"} if decide else {})}
        asked = ["apprunner", "create-service", "--service-name", PREFIX + name, "--tags", json.dumps(TAGS), "--auto-scaling-configuration-arn", one,
                 "--instance-configuration", json.dumps({"Cpu": "256", "Memory": "512", "InstanceRoleArn": role}),
                 "--health-check-configuration", json.dumps({"Protocol": "HTTP", "Path": "/healthz", "Interval": 10, "Timeout": 5, "HealthyThreshold": 1, "UnhealthyThreshold": 5}),
                 "--source-configuration", json.dumps({"AuthenticationConfiguration": {"AccessRoleArn": pull}, "AutoDeploymentsEnabled": False, "ImageRepository": {
                     "ImageIdentifier": f"{account}.dkr.ecr.{region}.amazonaws.com/{IMAGES}:{version}", "ImageRepositoryType": "ECR",
                     "ImageConfiguration": {"Port": "8080", "RuntimeEnvironmentVariables": env}}})]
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
    aws.say(f"Then: install the GitHub App on {repo} (its page on GitHub, Install), open https://{host}/ and sign in."
            + (" Deciding is on." if decide else " It only looks: `update " + name + " --decide on` lets people decide from it."))
    return 0


def image(aws: Aws, version: str, run=subprocess.run) -> int:
    """Build hosting/Dockerfile at this checkout and push it, named by the version. Never over an image already there."""
    account, region = aws.account(), aws.region()
    if has_image(aws, version):
        aws.say(f"There is already an image for {version}: left alone.")
        return 0
    # The image is named by the version for good (the registry does not let a name be reused), so it must be that
    # version: the commit checked out says it is, and is the very commit tagged v<version> (a later commit can keep
    # the number). It is built from that commit as git has it, not from the files lying here: nothing uncommitted
    # or ignored by git can be in it, and the commit's own .dockerignore is the one used.
    told = run(["git", "show", "HEAD:factory/__init__.py"], capture_output=True, text=True)
    said = re.search(r'__version__ = "([^"]+)"', told.stdout or "") if told.returncode == 0 else None
    if not said or said.group(1) != version:
        raise Stop(f"This checkout is {'version ' + said.group(1) if said else 'not a checkout of the factory'}, not {version}. Run `image` at the top of a checkout of the version you name.")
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
    if aws("ecr", "describe-repositories", "--repository-names", IMAGES, missing=("RepositoryNotFoundException",)) is None:
        aws("ecr", "create-repository", "--repository-name", IMAGES, "--image-scanning-configuration", "scanOnPush=true", "--image-tag-mutability", "IMMUTABLE", "--tags", json.dumps(TAGS))
    registry = f"{account}.dkr.ecr.{region}.amazonaws.com"
    password = aws("ecr", "get-login-password", text=True)       # handed straight to docker, never shown
    if run(["docker", "login", "--username", "AWS", "--password-stdin", registry], input=password, capture_output=True, text=True).returncode != 0:
        raise Stop("docker could not sign in to the registry. Is docker running?")
    tag = f"{registry}/{IMAGES}:{version}"
    built = run(["docker", "buildx", "build", "--platform", "linux/amd64", "--provenance=false", "--sbom=false", "-f", "hosting/Dockerfile", "-t", tag, "--load", "-"], input=packed.stdout, capture_output=True)
    if built.returncode != 0:
        why = built.stderr.decode("utf-8", "replace") if isinstance(built.stderr, bytes) else str(built.stderr or "")
        raise Stop("The image could not be built: " + (why.strip().splitlines() or ["no reason given"])[-1])
    run(["docker", "push", tag], capture_output=True, text=True)      # docker can report a failure on a wrapper it adds though the image landed: ask the registry
    if not has_image(aws, version):
        raise Stop(f"The image for {version} did not reach the registry.")
    aws.say(f"Pushed the image for {version}.")
    return 0


def show(aws: Aws) -> int:
    there = floors(aws)
    if not there:
        aws.say("No floors here yet.")
    for f in there:
        aws.say(f"{f['name']:<16} {f['version']:<9} {f['status'].lower():<22} {'decides' if f['decide'] else 'looks  '}  {f['address']}  ({f['repo']})")
    return 0


def main(argv: list[str] | None = None, aws: Aws | None = None) -> int:
    parser = argparse.ArgumentParser(description="Hosted factory floors on AWS App Runner: list them, make one, update them.")
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("list", help="the floors in this account and region")
    one = sub.add_parser("image", help="build and push the container for a version (run at a checkout of that version)")
    one.add_argument("version")
    new = sub.add_parser("create", help="make a floor, or carry on making one")
    new.add_argument("name", help="short name for the floor: lower-case letters, digits, dashes")
    new.add_argument("--repo", required=True, help="OWNER/REPO")
    new.add_argument("--address", required=True, help="https://NAME people will use")
    new.add_argument("--client-id", required=True, help="the GitHub App's public client id")
    new.add_argument("--version", required=True)
    new.add_argument("--zone", default="", help="a Route 53 hosted zone id to write the DNS records to (otherwise they are printed)")
    new.add_argument("--decide", action="store_true", help="let people decide from the floor")
    up = sub.add_parser("update", help="change floors' version, or whether one lets people decide")
    up.add_argument("names", nargs="*")
    up.add_argument("--all", action="store_true")
    up.add_argument("--version")
    up.add_argument("--decide", choices=("on", "off"))
    args = parser.parse_args(argv)
    aws = aws or Aws()
    try:
        if getattr(args, "version", None) and not VERSION.fullmatch(args.version):
            raise Stop("A version looks like 0.57.0.")
        if args.what == "list":
            return show(aws)
        if args.what == "image":
            return image(aws, args.version)
        if args.what == "update":
            if args.all and args.names:
                raise Stop("Name floors, or give --all: not both.")
            return update(aws, args.names, args.all, args.version, None if args.decide is None else args.decide == "on")
        for value, rule, words in ((args.name, NAME, "A floor's name is lower-case letters, digits and dashes, starting with a letter."), (args.repo, REPO, "--repo is OWNER/REPO."),
                                   (args.address, ADDRESS, "--address is the https address people will use, such as https://shop.floor.example.com, with nothing after the name."),
                                   (args.client_id, CLIENT, "--client-id is the GitHub App's public client id (it starts with Iv), not a secret."),
                                   (args.zone or "ZZZZZZZZ", ZONE, "--zone is a Route 53 hosted zone id, such as Z0123456789ABCDEFGHIJ.")):
            if not rule.fullmatch(value):
                raise Stop(words)
        return create(aws, args.name, args.repo, args.address, args.client_id, args.version, args.zone or None, args.decide)
    except Stop as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
