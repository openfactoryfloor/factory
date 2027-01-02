"""hosting/aws_floor.py: floors on AWS made and updated the same way every time. AWS itself is made up here."""
import contextlib
import copy
import datetime
import importlib.util
import io
import json
import pathlib
import re
import subprocess
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("aws_floor", ROOT / "hosting" / "aws_floor.py")
floor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(floor)

ACCOUNT, REGION = "123456789012", "eu-west-2"
SECRET = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:floor/sign-in-AbCdEf"       # a made-up secret's whole name; no secret has a value here
OTHER = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:floor/next-GhIjKl"
TRUST = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "tasks.apprunner.amazonaws.com"}, "Action": "sts:AssumeRole",
                                                 "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT}}}]}


def hours_ago(n):
    """A date as IAM writes one, n hours before now."""
    return (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=n)).isoformat(timespec="seconds")


def key_meta(n=1, **more):
    """A made-up KMS key as `describe-key` tells of one. No key here locks anything: there is nothing to lock."""
    made = f"{n:08d}-aaaa-bbbb-cccc-dddddddddddd"
    return {"KeyId": made, "Arn": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{made}", "AWSAccountId": ACCOUNT, "Enabled": True, "KeyState": "Enabled", "KeyManager": "CUSTOMER",
            "KeyUsage": "ENCRYPT_DECRYPT", "KeySpec": "SYMMETRIC_DEFAULT", "Origin": "AWS_KMS", **more}


KEY = key_meta(1)["Arn"]
OURS = [{"TagKey": "project", "TagValue": "factory"}]


def default_policy(arn):
    return {"Version": "2012-10-17", "Id": "key-default-1", "Statement": [{"Sid": "Enable IAM User Permissions", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:root"},
                                                                         "Action": "kms:*", "Resource": "*"}]}


class Done:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out if isinstance(out, str) else json.dumps(out), code, err


def service(name, version="0.56.0", status="RUNNING", secret=None, **env):
    made = {"ServiceName": "factory-floor-" + name, "ServiceArn": "arn:svc/" + name, "Status": status, "InstanceConfiguration": {"Cpu": "256", "Memory": "512", "InstanceRoleArn": f"arn:aws:iam::{ACCOUNT}:role/factory-floor-{name}"},
            "SourceConfiguration": {"AuthenticationConfiguration": {"AccessRoleArn": "arn:pull"}, "AutoDeploymentsEnabled": False, "ImageRepository": {
                "ImageIdentifier": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:{version}", "ImageRepositoryType": "ECR", "ImageConfiguration": {"Port": "8080", "RuntimeEnvironmentVariables": {
                    "FACTORY_HOSTED": f"https://{name}.floor.example.com", "FACTORY_SIGN_IN": "Iv23abcdefgh", "GITHUB_REPOSITORY": "example/" + name,
                    "FACTORY_KEEP": f"s3://factory-floor-keep-{ACCOUNT}/{name}", "AWS_REGION": REGION, **env}}}}}
    config = made["SourceConfiguration"]["ImageRepository"]["ImageConfiguration"]
    if "GITHUB_REPOSITORIES" in env:
        del config["RuntimeEnvironmentVariables"]["GITHUB_REPOSITORY"]
    if secret:
        config["RuntimeEnvironmentSecrets"] = {"FACTORY_SIGN_IN_SECRET": secret}
    return made


class Cloud:
    """As much of AWS as the tool asks of. Remembers every command that changes something."""

    def __init__(self, *services, images=("0.56.0", "0.57.0")):
        self.services, self.images, self.did, self.roles, self.bucket, self.zone, self.domains = {s["ServiceName"]: s for s in services}, set(images), [], {"AppRunnerECRAccessRole"}, False, [], {}
        self.inline, self.rolls_back, self.owner_asked, self.tagged = {}, False, [], False
        self.other_tags, self.holds, self.rules, self.stops_at = [], False, [], None      # of the bucket; and a command at which the run is cut short
        self.changes_left, self.deletes_in = None, 2     # or how many more changes go through before the run is cut short
        self.unlinks_in, self.unlinking = 1, {}          # how many times App Runner still lists an address as "deleting" after it is unlinked; and those it still lists
        self.holds_in = 1                                # how many times App Runner says it is busy pausing or resuming a service
        # What `delete` asks of: each service's and each role's tags (this tool's own, unless a test says otherwise),
        # managed policies attached to a role, App Runner's operations, and services being deleted (polls left).
        self.service_tags, self.role_tags, self.attached, self.operations, self.deleting = {}, {}, {}, {}, {}
        # Where and when IAM says each role was last used (a floor that is there used its own here, an hour ago), and
        # a permissions boundary put on a role by somebody.
        self.created = {}                                # when roles made by the tool here were made
        self.last_used, self.boundary = {made["ServiceName"]: {"Region": REGION, "LastUsedDate": hours_ago(1)} for made in services}, {}
        # Secrets are known by name and by whole name, and have no value at all: there is nothing here to hand over.
        self.asked = []                                  # every command, asking or changing
        self.secrets, self.secrets_asked, self.trust, self.leave, self.refuses_leave = {"floor/sign-in": {"ARN": SECRET}, "floor/next": {"ARN": OTHER}}, [], {}, {}, False
        for made in services:                            # a floor that is there has its role, and its leave for the secret it reads
            name = made["ServiceName"]
            self.roles.add(name)
            self.inline[name] = ["keep-own-folder"]
            held = (made["SourceConfiguration"].get("ImageRepository", {}).get("ImageConfiguration", {}).get("RuntimeEnvironmentSecrets") or {}).get("FACTORY_SIGN_IN_SECRET")
            if held:
                self.inline[name].append("read-sign-in-secret")
                self.leave[name] = held
        # KMS keys are known by their alias, and by their id once made. A floor that keeps sign-ins already has its
        # key, its alias and its leave.
        self.keys, self.made_keys, self.key_tags, self.key_leave, self.refuses_key_leave = {}, {}, {}, {}, False
        for made in services:
            name = made["ServiceName"]
            arn = made["SourceConfiguration"].get("ImageRepository", {}).get("ImageConfiguration", {}).get("RuntimeEnvironmentVariables", {}).get("FACTORY_SESSIONS_KEY")
            if arn:
                meta = key_meta(len(self.made_keys) + 1)
                assert meta["Arn"] == arn, "a made-up floor's key is the next one this cloud would make"
                self.made_keys[meta["KeyId"]], self.keys[f"alias/{name}-sign-ins"], self.key_tags[arn] = meta, meta, list(OURS)
                self.inline[name].append("lock-sign-ins")
                self.key_leave[name] = arn

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        a = cmd[1:]
        arg = lambda flag: a[a.index(flag) + 1]      # noqa: E731
        what = " ".join(a[:2])
        self.asked.append(what)
        if what == "configure get":
            return Done("")
        if what == "sts get-caller-identity":
            return Done(ACCOUNT)
        if what == "apprunner list-services":
            return Done({"ServiceSummaryList": [{"ServiceName": n, "ServiceArn": s["ServiceArn"], "Status": s["Status"]} for n, s in self.services.items()]
                         + [{"ServiceName": "someone-elses", "ServiceArn": "arn:other", "Status": "RUNNING"}]})
        if what == "apprunner describe-service":
            found = next((s for s in self.services.values() if s["ServiceArn"] == arg("--service-arn")), None)
            if found is not None and found["ServiceArn"] in self.deleting:       # App Runner deleting it: a while, then gone
                if self.deleting[found["ServiceArn"]] <= 0:
                    del self.services[found["ServiceName"]], self.deleting[found["ServiceArn"]]
                    self.domains.pop(found["ServiceArn"], None)
                    found = None
                else:
                    self.deleting[found["ServiceArn"]] -= 1
            if found is None:
                return Done(code=254, err="An error occurred (ResourceNotFoundException) when calling the DescribeService operation: no such service")
            if found.get("becomes"):                     # pausing or resuming: a while, then done
                if found["busy"] <= 0:
                    found["Status"] = found.pop("becomes")
                    found.pop("busy")
                else:
                    found["busy"] -= 1
            return Done(found["Status"]) if "--query" in a else Done({"Service": {k: v for k, v in found.items() if k not in ("becomes", "busy")}})
        if what == "apprunner list-tags-for-resource":
            return Done({"Tags": self.service_tags.get(arg("--resource-arn"), [{"Key": "project", "Value": "factory"}])})
        if what == "apprunner list-operations":
            return Done({"OperationSummaryList": self.operations.get(arg("--service-arn"), [])})
        if what == "ecr describe-images":
            return Done({"imageDetails": [{}]}) if arg("--image-ids").split("=")[1] in self.images else Done(code=254, err="An error occurred (ImageNotFoundException)")
        if what == "s3api head-bucket":
            self.owner_asked.append(arg("--expected-bucket-owner"))
            return Done() if self.bucket else Done(code=254, err="An error occurred (404) when calling the HeadBucket operation: Not Found")
        if what == "s3api get-bucket-tagging":
            tags = [*([{"Key": "project", "Value": "factory"}] if self.tagged else []), *self.other_tags]
            return Done({"TagSet": tags}) if tags else Done(code=254, err="An error occurred (NoSuchTagSet)")
        if what == "s3api list-object-versions":
            self.owner_asked.append(arg("--expected-bucket-owner"))
            return Done({"Versions": [{"Key": "shop/p.json"}]} if self.holds else {"RequestCharged": None})
        if what == "s3api get-bucket-lifecycle-configuration":
            self.owner_asked.append(arg("--expected-bucket-owner"))
            return Done({"Rules": self.rules}) if self.rules else Done(code=254, err="An error occurred (NoSuchLifecycleConfiguration)")
        if a[0] == "secretsmanager":
            self.secrets_asked.append(a[1])
            if a[1] != "describe-secret":                # the value is never to be asked for, by any road
                raise AssertionError("the tool asked Secrets Manager for more than whether a secret is there: " + what)
            found = next((s for n, s in self.secrets.items() if arg("--secret-id") in (n, s["ARN"])), None)
            return Done({"Name": "a-name", **found}) if found else Done(code=254, err="An error occurred (ResourceNotFoundException) when calling the DescribeSecret operation: Secrets Manager can't find the specified secret.")
        if what == "kms describe-key":
            found = self.keys.get(arg("--key-id")) or next((k for k in self.made_keys.values() if arg("--key-id") in (k["Arn"], k["KeyId"])), None)
            return Done({"KeyMetadata": found}) if found else Done(code=254, err="An error occurred (NotFoundException) when calling the DescribeKey operation: Alias is not found.")
        if what == "kms list-resource-tags":
            return Done({"Tags": self.key_tags.get(arg("--key-id"), []), "Truncated": False})
        if what in ("kms get-key-policy", "kms list-grants", "kms list-aliases"):      # what a key itself says of who may use it, and what it is called
            arn = next(k["Arn"] for k in self.made_keys.values() if arg("--key-id") in (k["Arn"], k["KeyId"]))
            policies, grants = getattr(self, "key_policies", {}), getattr(self, "key_grants", {})
            return Done({"Policy": json.dumps(policies.get(arn) or default_policy(arn))} if what == "kms get-key-policy" else {"Grants": grants.get(arn, [])} if what == "kms list-grants"
                        else {"Aliases": [{"AliasName": alias} for alias, k in self.keys.items() if k["Arn"] == arn]})
        if what == "kms list-keys":                      # (looked at only when no key answers to the floor's alias: one made and never named is found by its tags)
            return Done({"Keys": [{"KeyId": k["KeyId"], "KeyArn": k["Arn"]} for k in self.made_keys.values()]})
        if a[0] == "kms" and a[1] not in ("create-key", "create-alias"):      # nothing is ever locked or unlocked by the tool, and no key changed or deleted
            raise AssertionError("the tool asked KMS for more than to find, make and name a key: " + what)
        if what == self.stops_at:
            return Done(code=254, err="An error occurred (ServiceUnavailable)")
        if what == "iam get-role":
            role = arg("--role-name")
            return Done({"Role": {"Arn": f"arn:aws:iam::{ACCOUNT}:role/{role}", "AssumeRolePolicyDocument": self.trust.get(role, TRUST), "Tags": self.role_tags.get(role, [{"Key": "project", "Value": "factory"}]),
                                  "CreateDate": self.created.get(role, hours_ago(24 * 30)),      # a role that is there was made a month ago, unless made here
                                  **({"RoleLastUsed": self.last_used[role]} if role in self.last_used else {}),
                                  **({"PermissionsBoundary": {"PermissionsBoundaryType": "Policy", "PermissionsBoundaryArn": self.boundary[role]}} if role in self.boundary else {})}}) \
                if role in self.roles else Done(code=254, err="An error occurred (NoSuchEntity)")
        if what == "iam list-role-policies":
            return Done({"PolicyNames": self.inline.get(arg("--role-name"), [])})
        if what == "iam list-attached-role-policies":
            return Done({"AttachedPolicies": self.attached.get(arg("--role-name"), [])})
        if what == "apprunner list-auto-scaling-configurations":
            return Done({"AutoScalingConfigurationSummaryList": []})
        if what == "apprunner describe-custom-domains":
            arn = arg("--service-arn")
            for key in [k for k in self.unlinking if k[0] == arn]:      # App Runner lets go of an unlinked address a while later
                self.unlinking[key] -= 1
                if self.unlinking[key] < 0:
                    del self.unlinking[key]
            listed = [(d, "active") for d in self.domains.get(arn, [])] + [(d, "deleting") for (a, d) in self.unlinking if a == arn]
            return Done({"DNSTarget": "abc.awsapprunner.com", "CustomDomains": [{"DomainName": d, "Status": st, "CertificateValidationRecords": [{"Name": "_x." + d + ".", "Type": "CNAME", "Value": "_y.acm-validations.aws."}]}
                                                                                 for d, st in listed]})
        if what == "route53 list-resource-record-sets":
            order = lambda name: name.rstrip(".").split(".")[::-1]      # noqa: E731  as Route 53 lists a zone: by name, its labels read from the right
            return Done({"ResourceRecordSets": [r for r in sorted(self.zone, key=lambda r: order(r["Name"])) if order(r["Name"]) >= order(arg("--start-record-name"))][:int(arg("--max-items"))]})
        if what == "route53 change-resource-record-sets":      # all of a batch or none of it, and a DELETE only of a record exactly as it is
            changes = json.loads(arg("--change-batch"))["Changes"]
            if any(c["Action"] == "DELETE" and c["ResourceRecordSet"] not in self.zone for c in changes):
                return Done(code=254, err="An error occurred (InvalidChangeBatch): Tried to delete resource record set but it was not found")
        if what == "iam put-role-policy" and ((arg("--policy-name") == "read-sign-in-secret" and self.refuses_leave) or (arg("--policy-name") == "lock-sign-ins" and self.refuses_key_leave)):
            return Done(code=254, err="An error occurred (AccessDenied) when calling the PutRolePolicy operation: not allowed")
        if self.changes_left is not None:                # the run is cut short here: this change is not made
            if self.changes_left <= 0:
                return Done(code=254, err="An error occurred (ServiceUnavailable)")
            self.changes_left -= 1
        self.did.append(a[:-2])                          # without the trailing --output json
        if what == "route53 change-resource-record-sets":
            for c in json.loads(arg("--change-batch"))["Changes"]:
                record = c["ResourceRecordSet"]
                self.zone = [r for r in self.zone if (r["Name"], r["Type"]) != (record["Name"], record["Type"])] + ([record] if c["Action"] == "UPSERT" else [])
        if what == "apprunner disassociate-custom-domain":
            self.domains[arg("--service-arn")].remove(arg("--domain-name"))
            if self.unlinks_in:
                self.unlinking[(arg("--service-arn"), arg("--domain-name"))] = self.unlinks_in
        if what == "apprunner delete-service" and any(a2 == arg("--service-arn") for a2, _ in self.unlinking):
            del self.did[-1]                             # as App Runner answers
            return Done(code=254, err="An error occurred (InvalidStateException) when calling the DeleteService operation: You cannot delete the service while it has custom domains with a status of deleting.")
        if what in ("apprunner pause-service", "apprunner resume-service"):
            found = next(s for s in self.services.values() if s["ServiceArn"] == arg("--service-arn"))
            found["Status"], found["becomes"], found["busy"] = "OPERATION_IN_PROGRESS", "PAUSED" if a[1] == "pause-service" else "RUNNING", self.holds_in
        if what == "apprunner delete-service":
            found = next(s for s in self.services.values() if s["ServiceArn"] == arg("--service-arn"))
            found["Status"], self.deleting[found["ServiceArn"]] = "OPERATION_IN_PROGRESS", self.deletes_in
            self.operations[found["ServiceArn"]] = [{"Type": "DELETE_SERVICE", "Status": "IN_PROGRESS"}, *self.operations.get(found["ServiceArn"], [])]
        if what == "iam tag-role":
            given = json.loads(arg("--tags"))
            had = [t for t in self.role_tags.get(arg("--role-name"), [{"Key": "project", "Value": "factory"}]) if t["Key"] not in {g["Key"] for g in given}]
            self.role_tags[arg("--role-name")] = had + given
        if what == "iam delete-role":
            if self.inline.get(arg("--role-name")) or self.attached.get(arg("--role-name")):
                del self.did[-1]
                return Done(code=254, err="An error occurred (DeleteConflict): Cannot delete entity, must delete policies first.")
            self.roles.discard(arg("--role-name"))
        if what == "iam put-role-policy":
            self.inline.setdefault(arg("--role-name"), [])
            if arg("--policy-name") not in self.inline[arg("--role-name")]:
                self.inline[arg("--role-name")].append(arg("--policy-name"))
            if arg("--policy-name") == "read-sign-in-secret":
                self.leave[arg("--role-name")] = json.loads(arg("--policy-document"))["Statement"][0]["Resource"]
            if arg("--policy-name") == "lock-sign-ins":
                self.key_leave[arg("--role-name")] = json.loads(arg("--policy-document"))["Statement"][0]["Resource"]
        if what == "iam delete-role-policy":
            if arg("--policy-name") not in self.inline.get(arg("--role-name"), []):
                del self.did[-1]
                return Done(code=254, err="An error occurred (NoSuchEntity)")
            self.inline[arg("--role-name")].remove(arg("--policy-name"))
            (self.key_leave if arg("--policy-name") == "lock-sign-ins" else self.leave).pop(arg("--role-name"), None)
        if what == "kms create-key":
            meta = key_meta(len(self.made_keys) + 1)
            self.made_keys[meta["KeyId"]], self.key_tags[meta["Arn"]] = meta, json.loads(arg("--tags"))
            return Done({"KeyMetadata": meta})
        if what == "kms create-alias":
            self.keys[arg("--alias-name")] = self.made_keys[arg("--target-key-id")]
        if what == "s3api create-bucket":
            self.bucket = True
        if what == "s3api put-bucket-tagging":
            self.tagged = True
        if what == "s3api put-bucket-lifecycle-configuration":
            self.rules = json.loads(arg("--lifecycle-configuration"))["Rules"]
        if what == "iam create-role":
            self.roles.add(arg("--role-name"))
            self.role_tags[arg("--role-name")] = json.loads(arg("--tags"))
            self.created[arg("--role-name")] = hours_ago(0)
            return Done({"Role": {"Arn": f"arn:aws:iam::{ACCOUNT}:role/" + arg("--role-name")}})
        if what == "apprunner create-auto-scaling-configuration":
            return Done({"AutoScalingConfiguration": {"AutoScalingConfigurationArn": "arn:one"}})
        if what == "apprunner create-service":
            name = arg("--service-name")
            self.services[name] = {"ServiceName": name, "ServiceArn": "arn:svc/" + name[len("factory-floor-"):], "Status": "RUNNING", "SourceConfiguration": json.loads(arg("--source-configuration")),
                                   "InstanceConfiguration": json.loads(arg("--instance-configuration"))}
            self.service_tags[self.services[name]["ServiceArn"]] = json.loads(arg("--tags"))
            return Done({"Service": self.services[name]})
        if what == "apprunner associate-custom-domain":
            self.domains.setdefault(arg("--service-arn"), []).append(arg("--domain-name"))
        if what == "apprunner update-service":
            found = next(s for s in self.services.values() if s["ServiceArn"] == arg("--service-arn"))
            if not self.rolls_back:
                found["SourceConfiguration"] = json.loads(arg("--source-configuration"))
        return Done({})


def run(cloud, *argv):
    said, err = [], io.StringIO()
    with contextlib.redirect_stderr(err):
        code = floor.main(list(argv), floor.Aws(run=cloud, say=said.append, sleep=lambda s: None))
    return code, "\n".join(said) + err.getvalue()


def config_of(cloud, name):
    return cloud.services["factory-floor-" + name]["SourceConfiguration"]["ImageRepository"]["ImageConfiguration"]


def env_of(cloud, name):
    return config_of(cloud, name)["RuntimeEnvironmentVariables"]


def did(cloud, since=0):
    return [" ".join(d[:2]) for d in cloud.did[since:]]


class WhatAwsSays(unittest.TestCase):
    def test_a_refusal_is_said_whole_with_account_numbers_and_settings_left_out(self):
        said = ("\nAn error occurred (InvalidParameterValueException) when calling the UpdateFunctionConfiguration operation: Lambda was unable to configure your environment variables "
                "because the environment variables you have provided exceeded the 4KB limit for arn:aws:lambda:x:123456789012:function:y. String measured: {\"A\":\"made-up-value\"}\n\nAdditional error details:\nType: User\n")
        aws = floor.Aws(run=lambda *a, **k: Done("", 254, said), say=lambda text: None)
        with self.assertRaises(floor.Stop) as stopped:
            aws("sts", "get-caller-identity")
        words = str(stopped.exception)
        self.assertIn("exceeded the 4KB limit for arn:aws:lambda:x:************:function:y.", words)
        self.assertNotIn("made-up-value", words)
        self.assertEqual(floor.refusal("An error occurred (AccessDenied) when calling X: no\n\nAdditional error details:\nType: User"),
                         "An error occurred (AccessDenied) when calling X: no Additional error details: Type: User")
        self.assertEqual((floor.refusal("usage: aws\n\nUnknown options: --x"), floor.refusal(" \n")), ("Unknown options: --x", "no reason given"))


class Lists(unittest.TestCase):
    def test_only_floors_are_listed_with_what_matters_about_each(self):
        code, said = run(Cloud(service("shop"), service("trial", FACTORY_DECIDE="1")), "list")
        self.assertEqual(code, 0)
        self.assertNotIn("someone-elses", said)
        shop, trial = said.splitlines()
        self.assertIn("looks", shop)
        self.assertIn("https://shop.floor.example.com", shop)
        self.assertIn("decides", trial)

    def test_each_floor_is_listed_with_its_projects_and_the_way_people_sign_in(self):
        many = ",".join(f"example/project-{n}" for n in range(12))
        cloud = Cloud(service("shop"), service("pair", secret=SECRET, GITHUB_REPOSITORIES="example/one,example/two"), service("wide", GITHUB_REPOSITORIES=many))
        code, said = run(cloud, "list")
        pair, shop, wide = said.splitlines()
        self.assertIn("code", shop)
        self.assertIn("(example/shop)", shop)
        self.assertIn("click", pair)
        self.assertNotIn("code", pair)
        self.assertIn("(example/one, example/two)", pair)                    # all of them when they fit
        self.assertIn("(example/project-0 +11 more)", wide)                  # the first and how many more when they do not
        self.assertEqual(cloud.did, [])


class Updates(unittest.TestCase):
    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_a_new_version_changes_the_version_and_nothing_else(self):
        cloud = Cloud(service("shop"), service("trial", FACTORY_DECIDE="1"))
        before = {n: dict(env_of(cloud, n)) for n in ("shop", "trial")}
        self.assertEqual(run(cloud, "update", "--all", "--version", "0.57.0")[0], 0)
        for n in ("shop", "trial"):
            source = cloud.services["factory-floor-" + n]["SourceConfiguration"]
            self.assertTrue(source["ImageRepository"]["ImageIdentifier"].endswith(":0.57.0"))
            self.assertEqual(env_of(cloud, n), before[n])                       # deciding, keeping, the address: all as they were
            self.assertEqual((source["AuthenticationConfiguration"], source["ImageRepository"]["ImageConfiguration"]["Port"]), ({"AccessRoleArn": "arn:pull"}, "8080"))
        self.assertEqual([d[1] for d in cloud.did], ["update-service", "update-service"])

    def test_deciding_is_turned_on_and_off_for_named_floors_only(self):
        cloud = Cloud(service("shop"), service("trial", FACTORY_DECIDE="1"))
        self.assertEqual(run(cloud, "update", "shop", "--decide", "on")[0], 0)
        self.assertEqual((env_of(cloud, "shop").get("FACTORY_DECIDE"), env_of(cloud, "trial").get("FACTORY_DECIDE")), ("1", "1"))
        self.assertEqual(run(cloud, "update", "trial", "--decide", "off")[0], 0)
        self.assertNotIn("FACTORY_DECIDE", env_of(cloud, "trial"))
        code, said = run(cloud, "update", "--all", "--decide", "on")
        self.assertEqual(code, 2)
        self.assertIn("never for --all", said)
        self.assertNotIn("FACTORY_DECIDE", env_of(cloud, "trial"))

    def test_nothing_is_touched_when_anything_is_not_as_it_should_be(self):
        for cloud, argv, words in ((Cloud(service("shop")), ("update", "--all", "--version", "0.99.0"), "no image"),
                                   (Cloud(service("shop"), service("trial", status="OPERATION_IN_PROGRESS")), ("update", "--all", "--version", "0.57.0"), "not running"),
                                   (Cloud(service("shop")), ("update", "shop", "nosuch", "--version", "0.57.0"), "No such floor: nosuch"),
                                   (Cloud(service("shop")), ("update", "--version", "0.57.0"), "Which floors"),
                                   (Cloud(service("shop")), ("update", "shop"), "Update what"),
                                   (Cloud(service("shop")), ("update", "shop", "--all", "--version", "0.57.0"), "not both"),
                                   (Cloud(service("shop")), ("update", "shop", "--version", "latest"), "looks like")):
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)

    def test_a_change_app_runner_undid_is_not_called_done(self):
        cloud = Cloud(service("shop"), service("trial"))
        cloud.rolls_back = True                          # the new version will not start: App Runner puts the old one back
        code, said = run(cloud, "update", "--all", "--version", "0.57.0")
        self.assertEqual(code, 2)
        self.assertIn("did not take", said)
        self.assertNotIn("signed out", said)
        self.assertEqual(len(cloud.did), 1)              # and the next floor was not tried

    def test_a_service_named_like_a_floor_that_is_not_one_is_passed_over(self):
        odd = {"ServiceName": "factory-floor-odd", "ServiceArn": "arn:svc/odd", "Status": "RUNNING", "SourceConfiguration": {"CodeRepository": {}}}
        cloud = Cloud(service("shop"), odd)
        code, said = run(cloud, "list")
        self.assertEqual((code, len(said.splitlines())), (0, 1))

    def test_a_floor_already_so_is_left_alone(self):
        cloud = Cloud(service("shop"))
        code, said = run(cloud, "update", "shop", "--version", "0.56.0")
        self.assertEqual((code, cloud.did), (0, []))
        self.assertIn("already so", said)


class Creates(unittest.TestCase):
    ARGS = ("create", "shop", "--repo", "example/shop", "--address", "https://shop.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.57.0")

    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_a_floor_is_made_with_a_folder_and_a_role_of_its_own_and_one_copy(self):
        cloud = Cloud()
        code, said = run(cloud, *self.ARGS)
        self.assertEqual(code, 0, said)
        by = {" ".join(d[:2]): d for d in cloud.did}
        policy = json.loads(by["iam put-role-policy"][by["iam put-role-policy"].index("--policy-document") + 1])
        self.assertEqual(policy["Statement"][0]["Resource"], f"arn:aws:s3:::factory-floor-keep-{ACCOUNT}/shop/*")
        self.assertEqual((len(policy["Statement"]), policy["Statement"][0]["Action"], policy["Statement"][0]["Condition"]),
                         (1, ["s3:GetObject", "s3:PutObject"], {"StringEquals": {"s3:ResourceAccount": ACCOUNT}}))
        for d in cloud.did:                              # every word to the bucket says whose it must be
            if d[0] == "s3api" and d[1] != "create-bucket":
                self.assertEqual(d[d.index("--expected-bucket-owner") + 1], ACCOUNT, d[1])
        self.assertIn("BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true", by["s3api put-public-access-block"])
        made = by["apprunner create-service"]
        self.assertEqual(json.loads(made[made.index("--instance-configuration") + 1])["InstanceRoleArn"], f"arn:aws:iam::{ACCOUNT}:role/factory-floor-shop")
        self.assertEqual(made[made.index("--auto-scaling-configuration-arn") + 1], "arn:one")
        self.assertEqual(env_of(cloud, "shop"), {"FACTORY_HOSTED": "https://shop.floor.example.com", "FACTORY_SIGN_IN": "Iv23abcdefgh", "GITHUB_REPOSITORY": "example/shop",
                                                 "FACTORY_KEEP": f"s3://factory-floor-keep-{ACCOUNT}/shop", "AWS_REGION": REGION})       # it only looks unless asked
        self.assertIn("CNAME  shop.floor.example.com.  ->  abc.awsapprunner.com", said)      # no zone given: the records are printed
        self.assertIn("install the GitHub App on example/shop", said)
        self.assertNotIn("route53 change-resource-record-sets", by)

    def test_run_again_it_carries_on_and_makes_nothing_twice(self):
        cloud = Cloud()
        run(cloud, *self.ARGS)
        first = len(cloud.did)
        code, said = run(cloud, *self.ARGS, "--zone", "Z0123456789ABC")
        self.assertEqual(code, 0, said)
        again = [" ".join(d[:2]) for d in cloud.did[first:]]
        self.assertEqual(again, ["iam put-role-policy", "route53 change-resource-record-sets"])      # the role's leave is said again; nothing is made
        self.assertIn("already there", said)

    def test_a_bucket_already_there_is_left_as_its_owner_has_it_and_must_be_this_accounts(self):
        cloud = Cloud()
        cloud.bucket = cloud.tagged = True
        self.assertEqual(run(cloud, *self.ARGS)[0], 0)
        self.assertEqual([d[1] for d in cloud.did if d[0] == "s3api"], [])
        self.assertEqual(cloud.owner_asked, [ACCOUNT])
        theirs = Cloud()                                 # ours, with tags and rules its owner has added since: still ours, still left alone
        theirs.bucket = theirs.tagged = theirs.holds = True
        theirs.other_tags, theirs.rules = [{"Key": "team", "Value": "platform"}], [{"ID": "their-own"}]
        self.assertEqual(run(theirs, *self.ARGS)[0], 0)
        self.assertEqual([d[1] for d in theirs.did if d[0] == "s3api"], [])

    def test_a_bucket_whose_setting_up_was_cut_short_is_finished(self):
        cloud = Cloud()
        cloud.bucket = True                              # made, but stopped before its settings: it has no tag of ours yet
        self.assertEqual(run(cloud, *self.ARGS)[0], 0)
        self.assertEqual([d[1] for d in cloud.did if d[0] == "s3api"], ["put-public-access-block", "put-bucket-versioning", "put-bucket-lifecycle-configuration", "put-bucket-tagging"])
        self.assertEqual(set(cloud.owner_asked), {ACCOUNT})

    def test_stopped_anywhere_in_the_buckets_setting_up_the_next_run_finishes_it(self):
        settings = ["put-public-access-block", "put-bucket-versioning", "put-bucket-lifecycle-configuration", "put-bucket-tagging"]
        for at in settings:
            cloud = Cloud()
            cloud.stops_at = "s3api " + at
            code, said = run(cloud, *self.ARGS)
            self.assertEqual(code, 2, at)
            self.assertTrue(cloud.bucket and not cloud.tagged, at)           # made, and not marked as finished
            self.assertNotIn("apprunner create-service", [" ".join(d[:2]) for d in cloud.did])
            cloud.stops_at, first = None, len(cloud.did)
            code, said = run(cloud, *self.ARGS)
            self.assertEqual(code, 0, said)
            again = [d[1] for d in cloud.did[first:] if d[0] == "s3api"]
            self.assertEqual(again, settings, at)                            # every setting, and never a second bucket
            self.assertIn("Finished setting up the bucket", said)
            self.assertTrue(cloud.tagged)

    def test_a_bucket_of_the_name_that_this_tool_did_not_make_is_never_taken_over(self):
        def someone_elses(**how):
            cloud = Cloud()
            cloud.bucket = True
            for k, v in how.items():
                setattr(cloud, k, v)
            return cloud
        for how in ({"holds": True},                                                     # something is kept in it
                    {"other_tags": [{"Key": "team", "Value": "platform"}]},              # tagged by somebody, not by this tool
                    {"other_tags": [{"Key": "project", "Value": "something-else"}]},
                    {"rules": [{"ID": "their-own"}]},                                    # a rule this tool does not set
                    {"rules": [{"ID": "old-versions"}, {"ID": "their-own"}]}):
            cloud = someone_elses(**how)
            code, said = run(cloud, *self.ARGS)
            self.assertEqual((code, cloud.did), (2, []), how)                            # nothing written over, and nothing else made either
            self.assertIn("did not make", said)
            self.assertIn("put the tag project=factory back", said)
        ours = someone_elses(rules=[{"ID": "old-versions"}])                             # stopped just before the tag: this tool's own rule and nothing else
        self.assertEqual(run(ours, *self.ARGS)[0], 0)
        self.assertTrue(ours.tagged)

    def test_what_can_be_refused_is_asked_before_anything_is_made(self):
        role = Cloud()
        role.roles.add("factory-floor-shop")
        role.inline["factory-floor-shop"] = ["something-wider"]
        bucket = Cloud()
        bucket.bucket = bucket.holds = True
        zone = Cloud()
        zone.zone = [{"Name": "shop.floor.example.com.", "Type": "CNAME", "ResourceRecords": [{"Value": "old.awsapprunner.com"}]}]
        for cloud, more, words in ((role, (), "allows other things"), (bucket, (), "did not make"), (zone, ("--zone", "Z0123456789ABC"), "saying something else")):
            code, said = run(cloud, *self.ARGS, *more)
            self.assertEqual((code, cloud.did), (2, []), words)              # no bucket, no role, no service
            self.assertIn(words, said)
            self.assertFalse(cloud.bucket and not (cloud is bucket))
        other = Cloud()                                  # a neighbouring name in the zone is not this one
        other.zone = [{"Name": "shop.floor.example.com.zz.", "Type": "A", "ResourceRecords": [{"Value": "192.0.2.1"}]}]
        self.assertEqual(run(other, *self.ARGS, "--zone", "Z0123456789ABC")[0], 0)

    def test_a_role_that_cannot_be_used_stops_it_before_anything_is_made(self):
        cloud = Cloud()
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["something-wider"]
        self.assertEqual(run(cloud, *self.ARGS)[0], 2)
        self.assertEqual(cloud.did, [])

    def test_a_role_of_the_floors_name_that_allows_other_things_is_not_used(self):
        cloud = Cloud()
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["keep-own-folder", "something-wider"]
        code, said = run(cloud, *self.ARGS)
        self.assertEqual(code, 2)
        self.assertIn("allows other things", said)
        self.assertNotIn("apprunner create-service", [" ".join(d[:2]) for d in cloud.did])

    def test_carrying_on_with_a_floor_does_not_claim_to_have_turned_deciding_on(self):
        cloud = Cloud()
        run(cloud, *self.ARGS)
        code, said = run(cloud, *self.ARGS, "--decide")
        self.assertEqual(code, 0)
        self.assertNotIn("Deciding is on", said)
        self.assertNotIn("FACTORY_DECIDE", env_of(cloud, "shop"))

    def test_a_name_in_the_zone_saying_something_else_is_never_overwritten(self):
        cloud = Cloud()
        cloud.zone = [{"Name": "shop.floor.example.com.", "Type": "A", "ResourceRecords": [{"Value": "192.0.2.1"}]}]
        code, said = run(cloud, *self.ARGS, "--zone", "Z0123456789ABC")
        self.assertEqual(code, 2)
        self.assertIn("saying something else", said)
        self.assertEqual(cloud.did, [])                  # asked before anything was made
        late = Cloud()                                   # a name that turns up in the zone after the floor was made is still never written over
        run(late, *self.ARGS)
        late.zone = [{"Name": "_x.shop.floor.example.com.", "Type": "TXT", "ResourceRecords": [{"Value": "\"theirs\""}]}]
        code, said = run(late, *self.ARGS, "--zone", "Z0123456789ABC")
        self.assertEqual(code, 2)
        self.assertIn("saying something else", said)
        self.assertNotIn("route53 change-resource-record-sets", [" ".join(d[:2]) for d in late.did])

    def test_a_name_taken_by_another_project_and_bad_words_are_refused_before_anything_is_made(self):
        taken = Cloud(service("shop"))
        code, said = run(taken, "create", "shop", "--repo", "example/other", "--address", "https://shop.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.57.0")
        self.assertEqual((code, taken.did), (2, []))
        self.assertIn("already a floor called shop", said)
        for swap, words in ((("shop", "Shop!"), "name is"), (("example/shop", "nope"), "OWNER/REPO"), (("https://shop.floor.example.com", "http://shop.example.com"), "https address"),
                            (("Iv23abcdefgh", "ghp_secretlooking"), "client id"), (("0.57.0", "0.99.0"), "no image")):
            cloud = Cloud()
            code, said = run(cloud, *[swap[1] if a == swap[0] else a for a in self.ARGS])
            self.assertEqual((code, cloud.did), (2, []), swap)
            self.assertIn(words, said)


class Projects(unittest.TestCase):
    ARGS = ("create", "shop", "--address", "https://shop.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.57.0")

    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_a_floor_made_for_several_projects_is_given_the_list_and_not_the_single_name(self):
        cloud = Cloud()
        code, said = run(cloud, *self.ARGS, "--repo", "example/shop", "--repo", "example/till", "--repo", "other/stock")
        self.assertEqual(code, 0, said)
        self.assertEqual(env_of(cloud, "shop").get("GITHUB_REPOSITORIES"), "example/shop,example/till,other/stock")
        self.assertNotIn("GITHUB_REPOSITORY", env_of(cloud, "shop"))
        self.assertEqual(env_of(cloud, "shop")["FACTORY_KEEP"], f"s3://factory-floor-keep-{ACCOUNT}/shop")      # one folder for the floor, as for one project
        self.assertIn("install the GitHub App on example/shop, example/till, other/stock", said)

    def test_a_floor_made_for_one_project_is_named_as_it_always_was(self):
        cloud = Cloud()
        self.assertEqual(run(cloud, *self.ARGS, "--repo", "example/shop")[0], 0)
        self.assertEqual(env_of(cloud, "shop").get("GITHUB_REPOSITORY"), "example/shop")
        self.assertNotIn("GITHUB_REPOSITORIES", env_of(cloud, "shop"))

    def test_a_project_named_twice_or_badly_or_more_than_fifty_are_refused_before_anything_is_made(self):
        fifty_one = [x for n in range(51) for x in ("--repo", f"example/p{n}")]
        for repos, words in ((("--repo", "example/shop", "--repo", "Example/Shop"), "same project twice"), (("--repo", "example/shop", "--repo", "nope"), "OWNER/REPO"),
                             (("--repo", "example/shop", "--repo", "example/a,example/b"), "OWNER/REPO"), (fifty_one, "50 projects at most")):
            for cloud, argv in ((Cloud(), (*self.ARGS, *repos)), (Cloud(service("shop")), ("update", "shop", *repos))):
                code, said = run(cloud, *argv)
                self.assertEqual((code, cloud.did), (2, []), argv[:2])
                self.assertIn(words, said)
        cloud = Cloud()
        self.assertEqual(run(cloud, *self.ARGS, *fifty_one[:100])[0], 0)     # fifty are let in
        self.assertEqual(len(env_of(cloud, "shop")["GITHUB_REPOSITORIES"].split(",")), 50)

    def test_an_update_sets_the_projects_to_exactly_the_list_and_says_what_came_and_went(self):
        cloud = Cloud(service("shop", secret=SECRET, FACTORY_DECIDE="1", GITHUB_REPOSITORIES="example/shop,example/till"))
        before = dict(env_of(cloud, "shop"))
        code, said = run(cloud, "update", "shop", "--repo", "example/shop", "--repo", "example/stock")
        self.assertEqual(code, 0, said)
        self.assertEqual(env_of(cloud, "shop")["GITHUB_REPOSITORIES"], "example/shop,example/stock")
        self.assertIn("its projects are now example/shop, example/stock", said)
        self.assertIn("Added: example/stock", said)
        self.assertIn("Removed: example/till", said)
        self.assertIn("is not deleted", said)
        self.assertEqual(did(cloud), ["apprunner update-service"])           # nothing kept is touched, and neither is the role
        after = dict(env_of(cloud, "shop"))
        del before["GITHUB_REPOSITORIES"], after["GITHUB_REPOSITORIES"]
        self.assertEqual(after, before)                                      # deciding, keeping, the address: all as they were
        self.assertEqual(config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], {"FACTORY_SIGN_IN_SECRET": SECRET})

    def test_an_update_to_one_project_goes_back_to_the_single_name_and_from_one_to_the_list(self):
        cloud = Cloud(service("shop", GITHUB_REPOSITORIES="example/shop,example/till"))
        code, said = run(cloud, "update", "shop", "--repo", "example/till")
        self.assertEqual(code, 0, said)
        self.assertEqual((env_of(cloud, "shop").get("GITHUB_REPOSITORY"), "GITHUB_REPOSITORIES" in env_of(cloud, "shop")), ("example/till", False))
        self.assertNotIn("Added", said)
        self.assertEqual(run(cloud, "update", "shop", "--repo", "example/till", "--repo", "example/shop")[0], 0)
        self.assertEqual((env_of(cloud, "shop").get("GITHUB_REPOSITORIES"), "GITHUB_REPOSITORY" in env_of(cloud, "shop")), ("example/till,example/shop", False))

    def test_an_update_that_does_not_name_projects_leaves_them_and_the_secret_as_they_are(self):
        cloud = Cloud(service("shop", secret=SECRET, GITHUB_REPOSITORIES="example/shop,example/till"), service("trial"))
        before = json.loads(json.dumps(config_of(cloud, "shop")))
        self.assertEqual(run(cloud, "update", "--all", "--version", "0.57.0")[0], 0)
        self.assertEqual(run(cloud, "update", "shop", "--decide", "on")[0], 0)
        self.assertEqual(run(cloud, "update", "shop", "--decide", "off")[0], 0)
        self.assertEqual(config_of(cloud, "shop"), before)                   # the list, the secret's reference, the port: nothing dropped
        self.assertNotIn("RuntimeEnvironmentSecrets", config_of(cloud, "trial"))
        self.assertEqual(set(did(cloud)), {"apprunner update-service"})
        self.assertEqual(cloud.leave, {"factory-floor-shop": SECRET})

    def test_projects_are_set_for_one_named_floor_only_and_the_same_list_is_left_alone(self):
        for argv in (("update", "--all", "--repo", "example/a"), ("update", "shop", "trial", "--repo", "example/a")):
            cloud = Cloud(service("shop"), service("trial"))
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []))
            self.assertIn("one floor", said)
        cloud = Cloud(service("shop"))
        code, said = run(cloud, "update", "shop", "--repo", "example/shop")
        self.assertEqual((code, cloud.did), (0, []))
        self.assertIn("already so", said)

    def test_a_floor_of_the_name_with_other_projects_is_not_carried_on_with(self):
        cloud = Cloud(service("shop", GITHUB_REPOSITORIES="example/shop,example/till"))
        code, said = run(cloud, *self.ARGS, "--repo", "example/shop")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("for example/shop, example/till at", said)
        self.assertIn("update shop --repo", said)


def stored(name="shop", **env):
    """An always-on floor whose settings say FACTORY_PROJECTS=store, put there by hand: no repository beside it."""
    made = service(name, FACTORY_PROJECTS="store", **env)
    del made["SourceConfiguration"]["ImageRepository"]["ImageConfiguration"]["RuntimeEnvironmentVariables"]["GITHUB_REPOSITORY"]
    return made


class AFloorServingTheRecords(unittest.TestCase):
    """This tool makes no floor that serves the projects kept as records (hosting/aws_serverless.py does), and never
    puts a repository beside FACTORY_PROJECTS on one somebody made by hand."""
    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_repo_is_refused_on_such_a_floor_before_anything_is_changed_and_says_where_to_go(self):
        for argv in (("update", "shop", "--repo", "example/shop"), ("update", "shop", "--repo", "example/shop", "--decide", "on", "--version", "0.57.0")):
            cloud = Cloud(stored())
            before = json.loads(json.dumps(cloud.services))
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did, cloud.services), (2, [], before), argv)
            for words in ("shop has FACTORY_PROJECTS=store: it serves the projects kept as records in its store", "the floor would refuse to start. Nothing was changed.",
                          ".venv/bin/python -m factory.served", "hosting/aws_serverless.py makes one (create NAME --projects store)"):
                self.assertIn(words, said)

    def test_without_repo_an_update_keeps_the_setting_and_adds_no_repository(self):
        cloud = Cloud(stored())
        code, said = run(cloud, "update", "shop", "--decide", "on")
        self.assertEqual(code, 0, said)
        self.assertEqual((env_of(cloud, "shop")["FACTORY_PROJECTS"], "GITHUB_REPOSITORY" in env_of(cloud, "shop"), "GITHUB_REPOSITORIES" in env_of(cloud, "shop")), ("store", False, False))

    def test_create_has_no_projects_flag_and_does_not_carry_on_with_such_a_floor(self):
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                floor.main(["create", "shop", "--projects", "store", "--address", "https://shop.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.57.0"],
                           floor.Aws(run=Cloud(), say=lambda text: None))
        cloud = Cloud(stored())
        code, said = run(cloud, *Creates.ARGS)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("which serves the projects kept as records in its store. Nothing was changed: this tool does not make or change a floor of that kind", said)

    def test_it_is_listed_as_serving_the_records(self):
        code, said = run(Cloud(stored()), "list")
        self.assertEqual(code, 0)
        self.assertIn("(the projects kept as records in its store)", said)


class Secrets(unittest.TestCase):
    ARGS = Creates.ARGS

    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def leave_written(self, cloud, since=0):
        """Every writing of the role's leave to read a secret, in order: (role, what it may do, to what)."""
        out = []
        for d in cloud.did[since:]:
            if d[:2] == ["iam", "put-role-policy"] and d[d.index("--policy-name") + 1] == "read-sign-in-secret":
                policy = json.loads(d[d.index("--policy-document") + 1])
                self.assertEqual(len(policy["Statement"]), 1)
                out.append((d[d.index("--role-name") + 1], policy["Statement"][0]["Effect"], policy["Statement"][0]["Action"], policy["Statement"][0]["Resource"]))
        return out

    def test_a_floor_made_with_a_secret_is_handed_it_by_reference_and_may_read_that_one_only(self):
        for named in ("floor/sign-in", SECRET):          # by its name, or by its whole name
            cloud = Cloud()
            code, said = run(cloud, *self.ARGS, "--secret", named)
            self.assertEqual(code, 0, said)
            self.assertEqual(config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], {"FACTORY_SIGN_IN_SECRET": SECRET})
            self.assertNotIn("FACTORY_SIGN_IN_SECRET", env_of(cloud, "shop"))            # never as a plain setting
            self.assertEqual(self.leave_written(cloud), [("factory-floor-shop", "Allow", "secretsmanager:GetSecretValue", SECRET)])
            self.assertEqual(cloud.secrets_asked, ["describe-secret"])
            self.assertLess(did(cloud).index("iam put-role-policy"), did(cloud).index("apprunner create-service"))      # the leave before the floor that needs it
            self.assertIn("https://shop.floor.example.com/signin/callback", said)
            self.assertNotIn("kms", json.dumps(cloud.did))

    def test_secrets_manager_is_only_ever_asked_whether_a_secret_is_there(self):
        cloud = Cloud(service("trial", secret=OTHER))
        for argv in ((*self.ARGS, "--secret", "floor/sign-in"), (*self.ARGS, "--secret", "floor/sign-in"), ("list",), ("update", "shop", "--secret", "floor/next"), ("update", "shop", "--secret", OTHER),
                     ("update", "--all", "--version", "0.56.0"), ("update", "shop", "--repo", "example/shop", "--repo", "example/till"), ("update", "shop", "trial", "--secret", "floor/sign-in"),
                     ("update", "shop", "--secret", "none"), ("update", "shop", "--secret", "nosuch"), ("update", "trial", "--secret", "none")):
            code, said = run(cloud, *argv)               # the made-up AWS fails the test itself if it is asked for more
            self.assertNotIn("AssertionError", said)
        self.assertEqual(set(cloud.secrets_asked), {"describe-secret"})
        self.assertEqual([a for a in cloud.asked if "secret-value" in a or a.startswith("kms") or a.startswith("ssm")], [])
        self.assertEqual({a for a in cloud.asked if a.startswith("secretsmanager")}, {"secretsmanager describe-secret"})

    def test_the_tool_cannot_be_made_to_ask_for_a_secrets_value(self):
        cloud = Cloud()
        aws = floor.Aws(run=cloud, say=lambda text: None, sleep=lambda s: None)
        for call in (("secretsmanager", "get-secret-value", "--secret-id", "floor/sign-in"), ("secretsmanager", "batch-get-secret-value"), ("secretsmanager", "put-secret-value"), ("secretsmanager",)):
            with self.assertRaises(floor.Stop):
                aws(*call)
        self.assertEqual(cloud.asked, [])                # stopped before AWS was asked anything
        self.assertEqual(aws("secretsmanager", "describe-secret", "--secret-id", "floor/sign-in")["ARN"], SECRET)

    def test_a_secret_that_cannot_be_used_is_refused_before_anything_is_made_or_changed(self):
        elsewhere, abroad = f"arn:aws:secretsmanager:{REGION}:999999999999:secret:floor/sign-in-AbCdEf", f"arn:aws:secretsmanager:us-east-1:{ACCOUNT}:secret:floor/sign-in-AbCdEf"

        def clouds():
            made = Cloud(), Cloud(service("shop"))
            for cloud in made:
                cloud.secrets.update({"shared": {"ARN": elsewhere}, "copied": {"ARN": abroad}, "going": {"ARN": SECRET, "DeletedDate": "2026-01-01T00:00:00+00:00"}, "odd": {"ARN": ""}})
            return made
        for named, words in (("nosuch", "There is no secret by that name"),                     # not there
                             (elsewhere, "another account or region (999999999999"),            # named as another account's
                             (abroad, "another account or region (123456789012, us-east-1)"),   # named as another region's
                             ("shared", "another account or region (999999999999"),             # found, and it turns out to be another account's
                             ("copied", "us-east-1"),                                           # found, and it turns out to be another region's
                             ("going", "marked to be deleted"), ("odd", "did not say which secret"),
                             ("the secret itself!", "never the secret itself"), ("--output", "never the secret itself"), ("", "never the secret itself"),
                             ("arn:aws:s3:::a-bucket", "never the secret itself"), (SECRET + " x", "never the secret itself")):
            new, there = clouds()
            for cloud, argv in ((new, (*self.ARGS, "--secret=" + named)), (there, ("update", "shop", "--secret=" + named))):
                if named == "" and cloud is new:
                    continue                             # no --secret at all, to `create`
                before = json.loads(json.dumps(cloud.services))
                code, said = run(cloud, *argv)
                self.assertEqual((code, cloud.did), (2, []), (named, argv[0]))
                self.assertIn(words, said)
                self.assertEqual(cloud.services, before)
                self.assertLessEqual(set(cloud.secrets_asked), {"describe-secret"})
                if "itself" in words or named in (elsewhere, abroad):
                    self.assertEqual(cloud.secrets_asked, [])                                   # refused on its face: AWS was not even asked

    def test_an_update_gives_the_leave_first_then_the_setting_and_nothing_else_changes(self):
        cloud = Cloud(service("shop", FACTORY_DECIDE="1", GITHUB_REPOSITORIES="example/shop,example/till"))
        before = dict(env_of(cloud, "shop"))
        code, said = run(cloud, "update", "shop", "--secret", "floor/sign-in")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["iam put-role-policy", "apprunner update-service"])
        self.assertEqual(self.leave_written(cloud), [("factory-floor-shop", "Allow", "secretsmanager:GetSecretValue", SECRET)])
        self.assertEqual(config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], {"FACTORY_SIGN_IN_SECRET": SECRET})
        self.assertEqual((env_of(cloud, "shop"), config_of(cloud, "shop")["Port"]), (before, "8080"))
        self.assertIn("sign in by one click", said)
        self.assertIn(f"may read {SECRET} and no other secret", said)
        first = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--secret", SECRET)        # asked again: the leave is said again, the floor is not restarted
        self.assertEqual((code, did(cloud, first)), (0, ["iam put-role-policy"]))
        self.assertIn("already so", said)

    def test_changing_to_another_secret_the_floor_can_read_both_until_it_runs_with_the_new_one(self):
        cloud = Cloud(service("shop", secret=SECRET))
        code, said = run(cloud, "update", "shop", "--secret", "floor/next")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["iam put-role-policy", "apprunner update-service", "iam put-role-policy"])
        self.assertEqual([w[3] for w in self.leave_written(cloud)], [[SECRET, OTHER], OTHER])
        self.assertEqual((config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], cloud.leave), ({"FACTORY_SIGN_IN_SECRET": OTHER}, {"factory-floor-shop": OTHER}))

    def test_none_takes_the_secret_away_the_setting_first_and_then_the_leave(self):
        cloud = Cloud(service("shop", secret=SECRET, FACTORY_DECIDE="1"))
        before = dict(env_of(cloud, "shop"))
        code, said = run(cloud, "update", "shop", "--secret", "none")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["apprunner update-service", "iam delete-role-policy"])
        gone = cloud.did[-1]
        self.assertEqual((gone[gone.index("--role-name") + 1], gone[gone.index("--policy-name") + 1]), ("factory-floor-shop", "read-sign-in-secret"))
        self.assertNotIn("RuntimeEnvironmentSecrets", config_of(cloud, "shop"))
        self.assertEqual((env_of(cloud, "shop"), cloud.leave, cloud.inline["factory-floor-shop"]), (before, {}, ["keep-own-folder"]))
        self.assertIn("sign in by code again", said)
        self.assertEqual(cloud.secrets_asked, [])        # taking it away asks Secrets Manager nothing
        code, said = run(cloud, "update", "shop", "--secret", "none")        # and a floor without one is left alone
        self.assertEqual((code, len(cloud.did)), (0, 2))
        self.assertIn("already so", said)

    def test_a_leave_left_behind_without_the_setting_is_cleared_by_none(self):
        cloud = Cloud(service("shop"))
        cloud.inline["factory-floor-shop"].append("read-sign-in-secret")
        cloud.leave["factory-floor-shop"] = SECRET
        self.assertEqual(run(cloud, "update", "shop", "--secret", "none")[0], 0)
        self.assertEqual((did(cloud), cloud.leave), (["iam delete-role-policy"], {}))

    def test_a_leave_that_cannot_be_written_leaves_nothing_half_made(self):
        cloud = Cloud(service("shop"))
        cloud.refuses_leave = True
        before = json.loads(json.dumps(cloud.services))
        code, said = run(cloud, "update", "shop", "--secret", "floor/sign-in")
        self.assertEqual((code, cloud.did, cloud.services, cloud.leave), (2, [], before, {}))
        self.assertIn("put-role-policy failed", said)
        new = Cloud()
        new.refuses_leave = True
        code, said = run(new, *self.ARGS, "--secret", "floor/sign-in")
        self.assertEqual(code, 2)
        self.assertEqual(did(new), ["iam create-role", "iam put-role-policy"])       # a role with its own folder's leave and no more: no bucket, no floor
        self.assertEqual((new.services, new.bucket, new.leave), ({}, False, {}))
        new.refuses_leave = False                        # and run again, it carries on
        self.assertEqual(run(new, *self.ARGS, "--secret", "floor/sign-in")[0], 0)
        self.assertEqual((config_of(new, "shop")["RuntimeEnvironmentSecrets"], new.leave), ({"FACTORY_SIGN_IN_SECRET": SECRET}, {"factory-floor-shop": SECRET}))

    def test_a_change_app_runner_undid_puts_the_leave_back_as_it_was(self):
        cloud = Cloud(service("shop"))
        cloud.rolls_back = True
        code, said = run(cloud, "update", "shop", "--secret", "floor/sign-in")
        self.assertEqual(code, 2)
        self.assertIn("did not take", said)
        self.assertEqual((did(cloud), cloud.leave), (["iam put-role-policy", "apprunner update-service", "iam delete-role-policy"], {}))
        cloud = Cloud(service("shop", secret=SECRET))    # from one secret to another: back to the one it still runs with
        cloud.rolls_back = True
        self.assertEqual(run(cloud, "update", "shop", "--secret", "floor/next")[0], 2)
        self.assertEqual(cloud.leave, {"factory-floor-shop": SECRET})
        self.assertEqual(config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], {"FACTORY_SIGN_IN_SECRET": SECRET})
        cloud = Cloud(service("shop", secret=SECRET))    # taking it away: the floor still asks for it, so it may still read it
        cloud.rolls_back = True
        self.assertEqual(run(cloud, "update", "shop", "--secret", "none")[0], 2)
        self.assertEqual((did(cloud), cloud.leave), (["apprunner update-service"], {"factory-floor-shop": SECRET}))

    def test_a_role_others_may_take_is_never_given_a_secret_to_read(self):
        wide = [{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "sts:AssumeRole"}]},
                {"Version": "2012-10-17", "Statement": [TRUST["Statement"][0], {"Effect": "Allow", "Principal": {"AWS": "arn:aws:iam::999999999999:root"}, "Action": "sts:AssumeRole"}]},
                {"Version": "2012-10-17", "Statement": [{**TRUST["Statement"][0], "Principal": {"Service": ["tasks.apprunner.amazonaws.com", "ec2.amazonaws.com"]}}]},
                {"Version": "2012-10-17", "Statement": [{**TRUST["Statement"][0], "Principal": {"Service": "build.apprunner.amazonaws.com"}}]},
                {"Version": "2012-10-17", "Statement": []}, None, "not a policy"]
        for trust in wide:
            there, new = Cloud(service("shop")), Cloud()
            new.roles.add("factory-floor-shop")          # a role of the floor's name left from before
            for cloud, argv in ((there, ("update", "shop", "--secret", "floor/sign-in")), (new, (*self.ARGS, "--secret", "floor/sign-in"))):
                cloud.trust["factory-floor-shop"] = trust
                code, said = run(cloud, *argv)
                self.assertEqual((code, cloud.did), (2, []), trust)
                self.assertIn("It is not given a secret to read", said)
        import urllib.parse
        packed = Cloud(service("shop"))                  # as IAM itself answers, packed: read the same
        packed.trust["factory-floor-shop"] = urllib.parse.quote(json.dumps(TRUST))
        self.assertEqual(run(packed, "update", "shop", "--secret", "floor/sign-in")[0], 0)
        plain = Cloud(service("shop"))                   # and without a secret, an update asks nothing of the role
        plain.trust["factory-floor-shop"] = wide[0]
        self.assertEqual(run(plain, "update", "shop", "--version", "0.57.0")[0], 0)

    def test_a_secret_is_refused_for_a_role_that_is_not_the_floors_own_or_allows_other_things(self):
        other = service("shop")
        other["InstanceConfiguration"]["InstanceRoleArn"] = f"arn:aws:iam::{ACCOUNT}:role/somebody-elses"
        wider = Cloud(service("shop"))
        wider.inline["factory-floor-shop"].append("something-wider")
        gone = Cloud(service("shop"))
        gone.roles.discard("factory-floor-shop")
        for cloud, words in ((Cloud(other), "does not run with the role this tool makes"), (wider, "allows other things"), (gone, "not there any more")):
            for secret in ("floor/sign-in", "none"):
                code, said = run(cloud, "update", "shop", "--secret", secret)
                self.assertEqual((code, cloud.did), (2, []), words)
                self.assertIn(words, said)

    def test_a_secret_is_set_for_named_floors_and_never_for_all(self):
        cloud = Cloud(service("shop"), service("trial"))
        code, said = run(cloud, "update", "--all", "--secret", "floor/sign-in")
        self.assertEqual((code, cloud.did, cloud.secrets_asked), (2, [], []))
        self.assertIn("never for --all", said)
        self.assertEqual(run(cloud, "update", "shop", "trial", "--secret", "floor/sign-in")[0], 0)
        self.assertEqual(cloud.leave, {"factory-floor-shop": SECRET, "factory-floor-trial": SECRET})
        self.assertEqual(cloud.secrets_asked, ["describe-secret"])           # asked once, before either floor was touched

    def test_every_floor_named_is_looked_at_before_any_is_given_the_secret(self):
        cloud = Cloud(service("shop"), service("trial"))
        cloud.trust["factory-floor-trial"] = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "sts:AssumeRole"}]}
        self.assertEqual((run(cloud, "update", "shop", "trial", "--secret", "floor/sign-in")[0], cloud.did), (2, []))

    def test_a_secret_locked_with_a_key_of_your_own_is_said_and_no_key_is_opened(self):
        cloud = Cloud(service("shop"))
        cloud.secrets["floor/sign-in"]["KmsKeyId"] = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/1234abcd-12ab-34cd-56ef-1234567890ab"
        code, said = run(cloud, "update", "shop", "--secret", "floor/sign-in")
        self.assertEqual(code, 0, said)
        self.assertIn("kms:Decrypt on that one key, which this tool does not give", said)
        self.assertEqual([w[2] for w in self.leave_written(cloud)], ["secretsmanager:GetSecretValue"])
        usual = Cloud(service("shop"))                   # the key Secrets Manager uses when none is chosen needs nothing more
        usual.secrets["floor/sign-in"]["KmsKeyId"] = "alias/aws/secretsmanager"
        self.assertNotIn("kms", run(usual, "update", "shop", "--secret", "floor/sign-in")[1])

    def test_carrying_on_with_a_floor_leaves_its_secret_as_it_is(self):
        cloud = Cloud()
        run(cloud, *self.ARGS, "--secret", "floor/sign-in")
        first = len(cloud.did)
        code, said = run(cloud, *self.ARGS)              # run again without it: `update` is what takes a secret away
        self.assertEqual(code, 0, said)
        self.assertEqual((did(cloud, first), cloud.leave), (["iam put-role-policy"], {"factory-floor-shop": SECRET}))
        self.assertEqual(config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], {"FACTORY_SIGN_IN_SECRET": SECRET})
        self.assertIn("sign in by one click", said)
        plain = Cloud()
        run(plain, *self.ARGS)
        code, said = run(plain, *self.ARGS, "--secret", "floor/sign-in")     # nor does carrying on give one
        self.assertEqual((code, plain.leave, plain.secrets_asked), (0, {}, []))
        self.assertIn("typing a code", said)

    def test_a_role_left_from_an_earlier_floor_keeps_no_secret_the_new_floor_was_not_given(self):
        cloud = Cloud()
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["keep-own-folder", "read-sign-in-secret"]
        cloud.leave["factory-floor-shop"] = OTHER
        self.assertEqual(run(cloud, *self.ARGS)[0], 0)
        self.assertEqual((cloud.leave, cloud.inline["factory-floor-shop"]), ({}, ["keep-own-folder"]))
        self.assertNotIn("RuntimeEnvironmentSecrets", config_of(cloud, "shop"))

    def test_a_secrets_whole_name_is_all_that_is_ever_said_of_it(self):
        cloud = Cloud()
        said = "".join(run(cloud, *argv)[1] for argv in ((*self.ARGS, "--secret", "floor/sign-in"), ("list",), ("update", "shop", "--secret", "floor/next"), ("update", "shop", "--secret", "none")))
        self.assertIn(OTHER, said)                       # its name: fine
        self.assertNotIn("SecretString", said + json.dumps(cloud.did))


class SignInsKept(unittest.TestCase):
    """`--keep-sign-ins on|off`: a KMS key of the floor's own, leave for exactly that key, and the setting."""
    ARGS = Creates.ARGS
    ALIAS = "alias/factory-floor-shop-sign-ins"

    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def key_leave_written(self, cloud, since=0):
        """Every writing of the role's leave to use a key, in order: (role, the whole of what it says)."""
        out = []
        for d in cloud.did[since:]:
            if d[:2] == ["iam", "put-role-policy"] and d[d.index("--policy-name") + 1] == "lock-sign-ins":
                out.append((d[d.index("--role-name") + 1], json.loads(d[d.index("--policy-document") + 1])))
        return out

    LEAVE = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["kms:Encrypt", "kms:Decrypt"], "Resource": KEY}]}

    def test_a_floor_made_to_keep_sign_ins_is_given_a_key_of_its_own_and_leave_for_that_key_only(self):
        cloud = Cloud()
        code, said = run(cloud, *self.ARGS, "--keep-sign-ins", "on")
        self.assertEqual(code, 0, said)
        made = next(d for d in cloud.did if d[:2] == ["kms", "create-key"])
        self.assertEqual(made[2:], ["--description", "The hosted factory floor shop: locks the sign-ins it keeps", "--key-usage", "ENCRYPT_DECRYPT", "--key-spec", "SYMMETRIC_DEFAULT",
                                    "--tags", json.dumps([*OURS, {"TagKey": "floor", "TagValue": "shop"}, {"TagKey": "purpose", "TagValue": "sign-ins"}])])      # whose it is and what for: found by these if it is never named
        named = next(d for d in cloud.did if d[:2] == ["kms", "create-alias"])
        self.assertEqual(named[2:], ["--alias-name", self.ALIAS, "--target-key-id", key_meta(1)["KeyId"]])
        self.assertEqual(self.key_leave_written(cloud), [("factory-floor-shop", self.LEAVE)])      # to lock and unlock, with exactly that key, and nothing else
        self.assertEqual(env_of(cloud, "shop")["FACTORY_SESSIONS_KEY"], KEY)                       # the key by its whole name, which an alias moved later cannot change
        self.assertEqual(env_of(cloud, "shop")["FACTORY_KEEP"], f"s3://factory-floor-keep-{ACCOUNT}/shop")
        order = did(cloud)
        self.assertLess(order.index("kms create-alias"), order.index("iam create-role"))
        self.assertLess(len(order) - 1 - order[::-1].index("iam put-role-policy"), order.index("apprunner create-service"))      # all its leave before the floor that needs it
        self.assertIn("about a dollar a month", said)
        self.assertIn("It keeps sign-ins", said)
        self.assertEqual(cloud.inline["factory-floor-shop"], ["keep-own-folder", "lock-sign-ins"])

    def test_a_floor_made_without_it_asks_kms_nothing_and_keeps_no_sign_ins(self):
        cloud = Cloud()
        code, said = run(cloud, *self.ARGS)
        self.assertEqual(code, 0, said)
        self.assertNotIn("FACTORY_SESSIONS_KEY", env_of(cloud, "shop"))
        self.assertEqual(([asked for asked in cloud.asked if asked.startswith("kms")], cloud.key_leave), ([], {}))
        self.assertIn("A restart signs everybody out", said)

    def test_turning_it_on_makes_the_key_then_gives_the_leave_then_the_setting_and_nothing_else_changes(self):
        cloud = Cloud(service("shop", secret=SECRET, FACTORY_DECIDE="1", GITHUB_REPOSITORIES="example/shop,example/till"))
        before, secrets = dict(env_of(cloud, "shop")), dict(config_of(cloud, "shop")["RuntimeEnvironmentSecrets"])
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "on")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["kms create-key", "kms create-alias", "iam put-role-policy", "apprunner update-service"])
        self.assertEqual(self.key_leave_written(cloud), [("factory-floor-shop", self.LEAVE)])
        self.assertEqual(env_of(cloud, "shop"), {**before, "FACTORY_SESSIONS_KEY": KEY})          # that one setting more, and every other as it was
        self.assertEqual((config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], config_of(cloud, "shop")["Port"], cloud.leave), (secrets, "8080", {"factory-floor-shop": SECRET}))
        self.assertEqual([asked for asked in cloud.asked if asked.startswith("kms")], ["kms describe-key", "kms list-keys", "kms create-key", "kms create-alias"])      # (no key by the alias: is one left unnamed?)
        for words in ("about a dollar a month", f"may lock and unlock with {KEY} and no other key", "needs a version of the app that keeps sign-ins", "Everybody was signed out of it by the restart"):
            self.assertIn(words, said)
        first = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "on")   # asked again: the key is found, not made twice; the floor is not restarted
        self.assertEqual((code, did(cloud, first)), (0, ["iam put-role-policy"]))
        self.assertIn("already so", said)
        self.assertEqual(len(cloud.made_keys), 1)

    def test_a_key_left_from_before_is_found_by_its_alias_and_used_again(self):
        cloud = Cloud(service("shop", FACTORY_SESSIONS_KEY=KEY))
        self.assertEqual(run(cloud, "update", "shop", "--keep-sign-ins", "off")[0], 0)
        first = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "on")
        self.assertEqual((code, did(cloud, first)), (0, ["iam put-role-policy", "apprunner update-service"]))
        self.assertEqual((env_of(cloud, "shop")["FACTORY_SESSIONS_KEY"], len(cloud.made_keys), cloud.key_leave), (KEY, 1, {"factory-floor-shop": KEY}))

    def test_turning_it_off_takes_the_setting_first_then_the_leave_and_leaves_the_key(self):
        cloud = Cloud(service("shop", secret=SECRET, FACTORY_DECIDE="1", FACTORY_SESSIONS_KEY=KEY))
        before, secrets = dict(env_of(cloud, "shop")), dict(config_of(cloud, "shop")["RuntimeEnvironmentSecrets"])
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "off")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["apprunner update-service", "iam delete-role-policy"])
        gone = cloud.did[-1]
        self.assertEqual((gone[gone.index("--role-name") + 1], gone[gone.index("--policy-name") + 1]), ("factory-floor-shop", "lock-sign-ins"))
        self.assertEqual(env_of(cloud, "shop"), {k: v for k, v in before.items() if k != "FACTORY_SESSIONS_KEY"})
        self.assertEqual((config_of(cloud, "shop")["RuntimeEnvironmentSecrets"], cloud.leave, cloud.key_leave, cloud.inline["factory-floor-shop"]),
                         (secrets, {"factory-floor-shop": SECRET}, {}, ["keep-own-folder", "read-sign-in-secret"]))
        self.assertEqual([asked for asked in cloud.asked if asked.startswith("kms")], [])         # KMS is asked nothing: the key is neither changed nor deleted
        for words in ("The app removes what it kept as it starts", "The key itself (alias/factory-floor-shop-sign-ins) is left", "about a dollar a month", "Everybody was signed out"):
            self.assertIn(words, said)
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "off")  # and a floor that keeps none is left alone
        self.assertEqual((code, len(cloud.did)), (0, 2))
        self.assertIn("already so", said)

    def test_a_leave_left_behind_without_the_setting_is_cleared_by_off(self):
        cloud = Cloud(service("shop"))
        cloud.inline["factory-floor-shop"].append("lock-sign-ins")
        cloud.key_leave["factory-floor-shop"] = KEY
        self.assertEqual(run(cloud, "update", "shop", "--keep-sign-ins", "off")[0], 0)
        self.assertEqual((did(cloud), cloud.key_leave), (["iam delete-role-policy"], {}))

    def test_every_other_update_leaves_a_floor_keeping_its_sign_ins(self):
        cloud = Cloud(service("shop", secret=SECRET, FACTORY_DECIDE="1", FACTORY_SESSIONS_KEY=KEY))
        for argv in (("--version", "0.57.0"), ("--decide", "off"), ("--decide", "on"), ("--repo", "example/shop", "--repo", "example/till"), ("--secret", "floor/next"), ("--secret", "none")):
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertEqual((env_of(cloud, "shop")["FACTORY_SESSIONS_KEY"], cloud.key_leave, "lock-sign-ins" in cloud.inline["factory-floor-shop"]), (KEY, {"factory-floor-shop": KEY}, True), argv)
            self.assertIn("it keeps sign-ins: people stay signed in", said)
            self.assertNotIn("Everybody was signed out", said)
        self.assertEqual(run(cloud, "update", "--all", "--version", "0.56.0")[0], 0)
        self.assertEqual(env_of(cloud, "shop")["FACTORY_SESSIONS_KEY"], KEY)
        self.assertEqual([asked for asked in cloud.asked if asked.startswith("kms")], [])

    def test_everything_that_can_be_refused_is_asked_before_a_key_is_made_or_anything_changed(self):
        def untagged(cloud):
            cloud.keys[self.ALIAS], cloud.made_keys["x"] = key_meta(7), key_meta(7)

        def tagged(**more):
            def put(cloud):
                cloud.keys[self.ALIAS], cloud.made_keys["x"], cloud.key_tags[key_meta(7)["Arn"]] = key_meta(7, **more), key_meta(7, **more), list(OURS)
            return put

        def open_role(cloud):
            cloud.trust["factory-floor-shop"] = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "sts:AssumeRole"}]}

        def other_things(cloud):
            cloud.inline["factory-floor-shop"].append("something-else")

        def no_keep(cloud):
            del env_of(cloud, "shop")["FACTORY_KEEP"]
        for spoil, words in ((untagged, "this tool did not make"), (tagged(KeyState="Disabled", Enabled=False), "is Disabled"), (tagged(KeyState="PendingDeletion", Enabled=False), "is PendingDeletion"),
                             (tagged(KeySpec="RSA_2048"), "not of the kind this tool makes"), (tagged(KeyUsage="SIGN_VERIFY"), "not of the kind"), (tagged(KeyManager="AWS"), "not of the kind"), (tagged(MultiRegion=True), "not of the kind"), (tagged(KeyId="mrk-0123456789abcdef0123456789abcdef"), "not of the kind"),
                             (tagged(MultiRegionConfiguration={"MultiRegionKeyType": "PRIMARY"}), "not of the kind"), (tagged(CustomKeyStoreId="cks-1234567890abcdef0"), "not of the kind"),
                             (tagged(Arn=f"arn:aws:kms:{REGION}:999999999999:key/x"), "in this account and region"), (tagged(Arn=f"arn:aws:kms:us-east-1:{ACCOUNT}:key/x"), "in this account and region"),
                             (open_role, "can be taken by others"), (other_things, "allows other things"), (no_keep, "nowhere to keep sign-ins")):
            cloud = Cloud(service("shop"))
            spoil(cloud)
            code, said = run(cloud, "update", "shop", "--keep-sign-ins", "on")
            self.assertEqual((code, cloud.did), (2, []), words)
            self.assertIn(words, said)
            self.assertIn("Nothing was changed", said)
            if spoil not in (open_role, other_things, no_keep):               # and the same before a floor is made
                cloud = Cloud()
                spoil(cloud)
                code, said = run(cloud, *self.ARGS, "--keep-sign-ins", "on")
                self.assertEqual((code, cloud.did), (2, []), words)
        for cloud, argv, words in ((Cloud(service("shop", status="OPERATION_IN_PROGRESS")), ("update", "shop", "--keep-sign-ins", "on"), "not running"),
                                   (Cloud(service("shop"), service("trial")), ("update", "--all", "--keep-sign-ins", "on"), "never for --all"),
                                   (Cloud(service("shop"), service("trial")), ("update", "--all", "--keep-sign-ins", "off"), "never for --all"),
                                   (Cloud(service("shop")), ("update", "shop", "--keep-sign-ins", "perhaps"), "")):
            try:
                code, said = run(cloud, *argv)
            except SystemExit as e:                      # (a word that is neither on nor off is refused before anything is read)
                code, said = e.code, ""
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)

    def test_every_floor_named_is_looked_at_before_a_key_is_made_for_any(self):
        cloud = Cloud(service("shop"), service("trial"))
        cloud.inline["factory-floor-trial"].append("something-else")
        code, said = run(cloud, "update", "shop", "trial", "--keep-sign-ins", "on")
        self.assertEqual((code, cloud.did), (2, []))

    def test_a_change_app_runner_undid_takes_the_leave_back_and_says_the_key_is_there(self):
        cloud = Cloud(service("shop"))
        cloud.rolls_back = True
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "on")
        self.assertEqual(code, 2)
        self.assertEqual(did(cloud), ["kms create-key", "kms create-alias", "iam put-role-policy", "apprunner update-service", "iam delete-role-policy"])
        self.assertEqual((cloud.key_leave, cloud.inline["factory-floor-shop"]), ({}, ["keep-own-folder"]))
        self.assertNotIn("FACTORY_SESSIONS_KEY", env_of(cloud, "shop"))
        self.assertIn("did not take", said)
        self.assertIn("Made a KMS key", said)            # the key is there, and was said to be: it is found again by its alias next time
        cloud.rolls_back = False
        first = len(cloud.did)
        self.assertEqual(run(cloud, "update", "shop", "--keep-sign-ins", "on")[0], 0)
        self.assertEqual((did(cloud, first), len(cloud.made_keys)), (["iam put-role-policy", "apprunner update-service"], 1))

    def test_a_leave_that_cannot_be_written_stops_it_before_the_floor_is_touched(self):
        cloud = Cloud(service("shop"))
        cloud.refuses_key_leave = True
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "on")
        self.assertEqual((code, did(cloud)), (2, ["kms create-key", "kms create-alias"]))
        self.assertNotIn("FACTORY_SESSIONS_KEY", env_of(cloud, "shop"))

    def test_a_key_that_could_not_be_given_its_name_is_said_with_what_it_costs(self):
        cloud = Cloud(service("shop"))
        cloud.stops_at = "kms create-alias"
        code, said = run(cloud, "update", "shop", "--keep-sign-ins", "on")
        self.assertEqual((code, did(cloud)), (2, ["kms create-key"]))
        for words in (KEY, self.ALIAS, "about a dollar a month", "Run this again: it finds that key by its tags, names it, and makes no other"):
            self.assertIn(words, said)

    def test_a_run_stopped_between_making_the_key_and_naming_it_is_finished_with_that_key_and_no_second_is_made(self):
        for argv in ((*self.ARGS, "--keep-sign-ins", "on"), ("update", "shop", "--keep-sign-ins", "on")):
            cloud = Cloud(*([service("shop")] if argv[0] == "update" else []))
            cloud.stops_at = "kms create-alias"
            self.assertEqual(run(cloud, *argv)[0], 2)
            self.assertEqual((len(cloud.made_keys), list(cloud.keys)), (1, []))      # a key, and no name for it
            cloud.stops_at = None
            code, said = run(cloud, *argv)
            self.assertEqual((code, len(cloud.made_keys), cloud.keys[self.ALIAS]["Arn"], env_of(cloud, "shop")["FACTORY_SESSIONS_KEY"]), (0, 1, KEY, KEY), said)
            self.assertEqual([one for one in did(cloud) if one.startswith("kms")], ["kms create-key", "kms create-alias"])
            self.assertIn("was stopped before naming, and named it", said)

    def test_a_key_that_is_not_this_floors_or_is_nobodys_to_use_is_passed_over_and_a_key_of_the_floors_own_is_made(self):
        for tags, more in (([{"TagKey": "project", "TagValue": "factory"}], {}),                                                  # this tool's, and nobody's in particular (made before keys said whose they are)
                           ([{"TagKey": "project", "TagValue": "factory"}, {"TagKey": "floor", "TagValue": "till"}, {"TagKey": "purpose", "TagValue": "sign-ins"}], {}),      # another floor's
                           ([{"TagKey": "floor", "TagValue": "shop"}, {"TagKey": "purpose", "TagValue": "sign-ins"}], {}),              # not this tool's
                           (floor.key_tags("shop"), {"KeyState": "PendingDeletion"})):                                               # marked to be deleted: nobody's to use
            cloud = Cloud()
            meta = key_meta(1, **more)
            cloud.made_keys[meta["KeyId"]], cloud.key_tags[meta["Arn"]] = meta, tags
            code, said = run(cloud, *self.ARGS, "--keep-sign-ins", "on")
            self.assertEqual((code, len(cloud.made_keys)), (0, 2), tags)
            self.assertEqual(cloud.keys[self.ALIAS]["Arn"], key_meta(2)["Arn"])

    def planted(self, cloud, n=1, policy=None, grants=None, alias=None, **more):
        """A key with this floor's tags that this tool may not have made."""
        meta = key_meta(n, **more)
        cloud.made_keys[meta["KeyId"]], cloud.key_tags[meta["Arn"]] = meta, floor.key_tags("shop")
        cloud.key_policies = {**getattr(cloud, "key_policies", {}), **({meta["Arn"]: policy(default_policy(meta["Arn"]))} if policy else {})}
        cloud.key_grants = {**getattr(cloud, "key_grants", {}), **({meta["Arn"]: grants} if grants else {})}
        if alias:
            cloud.keys[alias] = meta
        return meta["Arn"]

    THEIRS = {"Sid": "theirs", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:user/somebody"}, "Action": ["kms:Decrypt"], "Resource": "*"}
    WIDENED = (
        (dict(policy=lambda p: {**p, "Statement": [{**p["Statement"][0], "Principal": {"AWS": [f"arn:aws:iam::{ACCOUNT}:root", f"arn:aws:iam::{ACCOUNT}:user/somebody"]}}]}), "lets somebody other than this account itself use it"),
        (dict(policy=lambda p: {**p, "Statement": [{**p["Statement"][0], "Principal": {"AWS": "arn:aws:iam::999999999999:root"}}]}), "lets somebody other than this account itself use it"),
        (dict(policy=lambda p: {**p, "Statement": [{**p["Statement"][0], "Principal": "*"}]}), "lets somebody other than this account itself use it"),
        (dict(policy=lambda p: {**p, "Statement": [*p["Statement"], SignInsKept.THEIRS]}), "more than the one statement a new key has"),
        (dict(policy=lambda p: {**p, "Statement": [{**p["Statement"][0], "Condition": {"Bool": {"aws:SecureTransport": "true"}}}]}), "is not the one a new key has"),
        (dict(policy=lambda p: {**p, "Statement": [{**p["Statement"][0], "NotAction": "kms:Delete*"}]}), "is not the one a new key has"),
        (dict(grants=[{"GrantId": "g", "GranteePrincipal": f"arn:aws:iam::{ACCOUNT}:user/somebody", "Operations": ["Decrypt"]}]), "somebody has been granted the use of it"))

    def test_a_key_tagged_for_this_floor_that_is_not_as_the_tool_makes_one_is_refused_by_name_and_no_key_is_made(self):
        for how, why in (*self.WIDENED, (dict(alias="alias/something-else"), "it has a name already, and not this floor's"), (dict(KeyState="Disabled"), "it is Disabled, not switched on"),
                         (dict(KeyUsage="SIGN_VERIFY"), "not of the kind this tool makes"), (dict(MultiRegion=True), "not of the kind this tool makes"), (dict(CustomKeyStoreId="cks-1234567890abcdef0"), "not of the kind this tool makes")):
            for argv in ((*self.ARGS, "--keep-sign-ins", "on"), ("update", "shop", "--keep-sign-ins", "on")):
                cloud = Cloud(*([service("shop")] if argv[0] == "update" else []))
                arn = self.planted(cloud, **how)
                code, said = run(cloud, *argv)
                self.assertEqual((code, cloud.did, len(cloud.made_keys), self.ALIAS in cloud.keys), (2, [], 1, False), why)      # not taken, not named, and no other made beside it
                for words in (arn, why, "Tags are not proof of who made a key", "Nothing was changed"):
                    self.assertIn(words, said)

    def test_two_keys_tagged_for_this_floor_are_both_refused_and_listed_and_neither_is_chosen(self):
        cloud = Cloud()
        first, second = self.planted(cloud, 1), self.planted(cloud, 2)       # each as the tool would have made it
        code, said = run(cloud, *self.ARGS, "--keep-sign-ins", "on")
        self.assertEqual((code, cloud.did, self.ALIAS in cloud.keys), (2, [], False))
        for words in (first, second, "does not choose between them"):
            self.assertIn(words, said)

    def test_a_key_at_the_floors_alias_whose_policy_was_widened_or_that_has_a_grant_is_refused(self):
        for how, why in self.WIDENED:
            for argv in ((*self.ARGS, "--keep-sign-ins", "on"), ("update", "shop", "--keep-sign-ins", "on")):
                cloud = Cloud(*([service("shop")] if argv[0] == "update" else []))
                arn = self.planted(cloud, alias=self.ALIAS, **how)
                code, said = run(cloud, *argv)
                self.assertEqual((code, cloud.did), (2, []), why)
                for words in (arn, why, "is not as this tool makes a key", "Nothing was changed"):
                    self.assertIn(words, said)

    def test_the_key_the_tool_made_passes_every_one_of_those_checks(self):
        cloud = Cloud()
        self.assertEqual(run(cloud, *self.ARGS, "--keep-sign-ins", "on")[0], 0)
        asked = len(cloud.asked)
        self.assertEqual(run(cloud, "update", "shop", "--keep-sign-ins", "on")[0], 0)      # found by its alias, and looked at: its policy and its grants
        self.assertEqual([one for one in cloud.asked[asked:] if one.startswith("kms")], ["kms describe-key", "kms list-resource-tags", "kms get-key-policy", "kms list-grants"])

    def test_the_tool_asks_aws_nothing_that_is_not_on_its_written_list_whatever_the_service(self):
        ran = []
        aws = floor.Aws(run=lambda *a, **k: ran.append(a) or Done({}), say=lambda text: None)
        for asked in (("s3api", "get-object", "--bucket", "x", "--key", "y", "out"), ("s3api", "put-object"), ("s3api", "delete-bucket"), ("s3", "cp", "s3://x/y", "."), ("s3", "rm", "s3://x"),
                      ("ec2", "describe-instances"), ("ssm", "get-parameter", "--name", "x"), ("iam", "create-user"), ("iam", "delete-user"), ("iam", "detach-role-policy"), ("iam", "create-access-key"),
                      ("sts", "assume-role"), ("lambda", "invoke"), ("dynamodb", "scan"), ("apprunner", "delete-auto-scaling-configuration"), ("apprunner", "delete-connection"),
                      ("ecr", "batch-delete-image"), ("ecr", "delete-repository"), ("route53", "delete-hosted-zone"), ("s3api", "delete-object"), ("kms", "schedule-key-deletion"), ("kms", "delete-alias"),
                      ("logs", "get-log-events"), ("configure", "export-credentials"), ("secretsmanager", "get-secret-value"), ("kms", "decrypt")):
            with self.assertRaises(floor.Stop, msg=asked):
                aws(*asked)
        self.assertEqual(ran, [])
        for service, asks in floor.ASKS.items():
            for ask in asks:
                aws(service, ask)
        self.assertEqual(len(ran), sum(len(asks) for asks in floor.ASKS.values()))
        self.assertEqual(sorted(floor.ASKS), ["apprunner", "ecr", "iam", "kms", "route53", "s3api", "secretsmanager", "sts"])

    def test_the_tool_cannot_be_made_to_lock_unlock_change_or_delete_with_a_key(self):
        cloud = Cloud()
        aws = floor.Aws(run=cloud, say=lambda text: None, sleep=lambda s: None)
        for asked in (("decrypt", "--ciphertext-blob", "x"), ("encrypt", "--key-id", KEY, "--plaintext", "x"), ("generate-data-key", "--key-id", KEY), ("schedule-key-deletion", "--key-id", KEY),
                      ("disable-key", "--key-id", KEY), ("put-key-policy", "--key-id", KEY), ("create-grant", "--key-id", KEY), ("update-alias", "--alias-name", self.ALIAS)):
            with self.assertRaises(floor.Stop):
                aws("kms", *asked)
        self.assertEqual(cloud.asked, [])                # refused by its own hand: AWS was never asked

    def test_list_says_which_floors_keep_sign_ins(self):
        code, said = run(Cloud(service("shop", FACTORY_SESSIONS_KEY=KEY), service("trial")), "list")
        shop, trial = said.splitlines()
        self.assertIn("  kept  ", shop)
        self.assertNotIn("kept", trial)
        self.assertNotIn(KEY, said)

    def test_carrying_on_with_a_floor_leaves_its_keeping_as_it_is(self):
        cloud = Cloud()
        run(cloud, *self.ARGS, "--keep-sign-ins", "on")
        first = len(cloud.did)
        code, said = run(cloud, *self.ARGS)              # run again without it: `update` is what turns it off
        self.assertEqual(code, 0, said)
        self.assertEqual((env_of(cloud, "shop")["FACTORY_SESSIONS_KEY"], cloud.key_leave, did(cloud, first)), (KEY, {"factory-floor-shop": KEY}, ["iam put-role-policy"]))
        self.assertIn("It keeps sign-ins", said)
        plain = Cloud()
        run(plain, *self.ARGS)
        code, said = run(plain, *self.ARGS, "--keep-sign-ins", "on")         # nor does carrying on turn it on
        self.assertEqual((code, plain.key_leave, plain.made_keys), (0, {}, {}))
        self.assertIn("`update shop --keep-sign-ins on` is what changes a floor that exists", said)

    def test_a_role_left_from_an_earlier_floor_keeps_no_leave_for_a_key_the_new_floor_was_not_given(self):
        cloud = Cloud()
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["keep-own-folder", "lock-sign-ins"]
        cloud.key_leave["factory-floor-shop"] = KEY
        self.assertEqual(run(cloud, *self.ARGS)[0], 0)
        self.assertEqual((cloud.key_leave, cloud.inline["factory-floor-shop"]), ({}, ["keep-own-folder"]))

    def test_a_floor_stopped_after_its_key_was_made_carries_on_with_that_key(self):
        cloud = Cloud()
        cloud.stops_at = "iam create-role"
        self.assertEqual(run(cloud, *self.ARGS, "--keep-sign-ins", "on")[0], 2)
        self.assertEqual(did(cloud), ["kms create-key", "kms create-alias"])
        cloud.stops_at = None
        code, said = run(cloud, *self.ARGS, "--keep-sign-ins", "on")
        self.assertEqual((code, len(cloud.made_keys), env_of(cloud, "shop")["FACTORY_SESSIONS_KEY"]), (0, 1, KEY))


ZONE_ID = "Z0123456789ABC"


def addressed(cloud, *names):
    """Floors as `create --zone` leaves them: each linked to its address, with its two records in the one zone."""
    for name in names:
        host = f"{name}.floor.example.com"
        cloud.domains.setdefault("arn:svc/" + name, []).append(host)
        cloud.zone += [{"Name": host + ".", "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": "abc.awsapprunner.com"}]},
                       {"Name": f"_x.{host}.", "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": "_y.acm-validations.aws."}]}]
    return cloud


def state(cloud, name):
    """Everything of one floor's that the made-up AWS holds, to compare before and after."""
    role, host = "factory-floor-" + name, f"{name}.floor.example.com."
    service = cloud.services.get(role)
    return copy.deepcopy({"service": service, "tags": cloud.service_tags.get(service and service["ServiceArn"]), "role": role in cloud.roles, "inline": cloud.inline.get(role),
                          "leave": cloud.leave.get(role), "key leave": cloud.key_leave.get(role), "domains": cloud.domains.get("arn:svc/" + name),
                          "records": sorted((r for r in cloud.zone if r["Name"] == host or r["Name"].endswith("." + host)), key=lambda r: r["Name"])})


class Deletes(unittest.TestCase):
    STEPS = ["iam tag-role", "route53 change-resource-record-sets", "apprunner disassociate-custom-domain", "apprunner delete-service", "iam delete-role-policy", "iam delete-role"]

    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def three(self):
        """Three floors sharing one zone and one bucket; one of them reads a secret."""
        return addressed(Cloud(service("shop"), service("shop-old"), service("trial", secret=SECRET)), "shop", "shop-old", "trial")

    def test_a_floor_is_taken_away_its_records_first_then_its_address_and_service_then_its_role(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), self.STEPS)
        batch = json.loads(cloud.did[1][cloud.did[1].index("--change-batch") + 1])
        self.assertEqual([(c["Action"], c["ResourceRecordSet"]["Name"]) for c in batch["Changes"]], [("DELETE", "shop.floor.example.com."), ("DELETE", "_x.shop.floor.example.com.")])
        self.assertEqual((cloud.zone, cloud.services, "factory-floor-shop" in cloud.roles), ([], {}, False))
        for words in ("Took the floor shop away", "the App Runner service factory-floor-shop", "the role factory-floor-shop, and its policies (keep-own-folder)",
                      f"its folder shop/ of the bucket factory-floor-keep-{ACCOUNT}: the history it kept", f"the bucket factory-floor-keep-{ACCOUNT} itself", "(factory-app)",
                      "(factory-one-copy)", "(AppRunnerECRAccessRole)", "any secret in Secrets Manager: this tool never touches one"):
            self.assertIn(words, said)
        self.assertEqual([one for one in cloud.asked if one.split()[0] in ("s3api", "ecr", "secretsmanager")], [])      # the bucket, the images and secrets are not even asked about

    def test_with_three_floors_sharing_a_zone_and_a_bucket_deleting_one_leaves_the_other_two_exactly_as_they_were(self):
        cloud = Cloud()
        for name in ("shop", "shop-old", "trial"):       # made as a person makes them
            self.assertEqual(run(cloud, "create", name, "--repo", "example/" + name, "--address", f"https://{name}.floor.example.com", "--client-id", "Iv23abcdefgh",
                                 "--version", "0.57.0", "--zone", ZONE_ID)[0], 0)
        self.assertEqual(len(cloud.zone), 6)
        before, first = {n: state(cloud, n) for n in ("shop-old", "trial")}, len(cloud.did)
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud, first), self.STEPS)
        self.assertEqual({n: state(cloud, n) for n in before}, before)                     # records, services, roles, addresses: all as they were
        self.assertEqual((state(cloud, "shop")["records"], state(cloud, "shop")["service"], state(cloud, "shop")["role"]), ([], None, False))
        self.assertEqual(len(cloud.zone), 4)
        for d in cloud.did[first:]:
            self.assertNotIn("shop-old", " ".join(d))
            self.assertNotIn("trial", " ".join(d))
        self.assertTrue(cloud.bucket and cloud.tagged)

    def test_cut_short_at_any_step_the_next_run_finishes_and_no_other_floor_is_touched(self):
        steps = self.STEPS[:4] + ["iam delete-role-policy", "iam delete-role-policy", "iam delete-role"]      # its role reads a secret: two policies
        for n in range(len(steps)):
            cloud = self.three()
            before = {name: state(cloud, name) for name in ("shop", "shop-old")}
            cloud.changes_left = n
            code, said = run(cloud, "delete", "trial", "--zone", ZONE_ID)
            self.assertEqual((code, did(cloud)), (2, steps[:n]), n)
            cloud.changes_left = None
            code, said = run(cloud, "delete", "trial", "--zone", ZONE_ID)
            self.assertEqual(code, 0, said)
            self.assertEqual(did(cloud), steps, n)                                          # each step once, in order, over the two runs
            self.assertEqual({name: state(cloud, name) for name in before}, before, n)
            self.assertEqual((state(cloud, "trial")["service"], state(cloud, "trial")["role"], state(cloud, "trial")["records"]), (None, False, []), n)
            self.assertIn("Took the floor trial away", said)
            self.assertIn(SECRET if n < 4 else "any secret in Secrets Manager", said)          # named while the service that was handed it is there to say so
            self.assertEqual(run(cloud, "delete", "trial", "--zone", ZONE_ID)[0], 2)      # and once it is all gone, there is nothing to take away
            self.assertEqual(did(cloud), steps)

    def test_a_run_cut_short_while_app_runner_deletes_is_finished_by_the_next_without_asking_again(self):
        cloud = self.three()
        cloud.deletes_in = 1000                          # App Runner takes longer than the run waits
        code, said = run(cloud, "delete", "trial", "--zone", ZONE_ID)
        self.assertEqual((code, did(cloud)), (2, self.STEPS[:4]))
        self.assertIn("still deleting", said)
        self.assertTrue(state(cloud, "trial")["role"])   # the role waits for the service
        cloud.deleting["arn:svc/trial"] = 2
        code, said = run(cloud, "delete", "trial", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), self.STEPS[:4] + ["iam delete-role-policy", "iam delete-role-policy", "iam delete-role"])      # no second delete-service, nor mark
        self.assertIn("deleting its service already", said)

    def test_a_delete_already_under_way_is_waited_for_and_then_finished(self):
        cloud = addressed(Cloud(service("shop", status="OPERATION_IN_PROGRESS"), service("trial")), "shop", "trial")
        cloud.operations["arn:svc/shop"], cloud.deleting["arn:svc/shop"] = [{"Type": "DELETE_SERVICE", "Status": "IN_PROGRESS"}, {"Type": "UPDATE_SERVICE", "Status": "SUCCEEDED"}], 3
        before = state(cloud, "trial")
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["iam tag-role", "route53 change-resource-record-sets", "iam delete-role-policy", "iam delete-role"])
        self.assertIn("App Runner is deleting its service already", said)
        self.assertEqual(state(cloud, "trial"), before)

    def test_a_floor_in_the_middle_of_something_else_is_left_as_it_is_and_says_what(self):
        cloud = addressed(Cloud(service("shop", status="OPERATION_IN_PROGRESS")), "shop")
        cloud.operations["arn:svc/shop"] = [{"Type": "UPDATE_SERVICE", "Status": "IN_PROGRESS"}]
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("in the middle of something else (update service)", said)

    def test_a_paused_or_failed_floor_is_said_as_it_is_and_taken_away(self):
        for status, words in (("PAUSED", "paused"), ("CREATE_FAILED", "create failed"), ("DELETE_FAILED", "delete failed")):
            cloud = addressed(Cloud(service("shop", status=status)), "shop")
            code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
            self.assertEqual((code, did(cloud)), (0, self.STEPS), status)
            self.assertIn(f"its service is {words}. It is taken away all the same", said)
        cloud = Cloud(service("shop", status="SOMETHING_NEW"))
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("SOMETHING_NEW", said)

    def test_nothing_is_removed_when_anything_is_not_as_this_tool_leaves_it_and_what_was_found_is_said(self):
        def where(change):
            cloud = addressed(Cloud(service("shop")), "shop")
            change(cloud)
            return cloud
        opened = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "sts:AssumeRole"}]}
        for change, words in ((lambda c: c.service_tags.update({"arn:svc/shop": []}), "this tool did not make it: it has no tag project=factory"),
                              (lambda c: c.service_tags.update({"arn:svc/shop": [{"Key": "project", "Value": "something-else"}]}), "this tool did not make it"),
                              (lambda c: c.role_tags.update({"factory-floor-shop": []}), "it has no tag project=factory"),
                              (lambda c: c.attached.update({"factory-floor-shop": [{"PolicyName": "AdministratorAccess", "PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess"}]}),
                               "policies attached that this tool never attaches (AdministratorAccess)"),
                              (lambda c: c.inline["factory-floor-shop"].append("something-wider"), "policies of its own that this tool does not write (something-wider)"),
                              (lambda c: c.trust.update({"factory-floor-shop": opened}), "others than App Runner's running containers"),
                              (lambda c: c.boundary.update({"factory-floor-shop": f"arn:aws:iam::{ACCOUNT}:policy/limits"}), f"a permissions boundary (arn:aws:iam::{ACCOUNT}:policy/limits)"),
                              (lambda c: c.services["factory-floor-shop"]["InstanceConfiguration"].update({"InstanceRoleArn": f"arn:aws:iam::{ACCOUNT}:role/someone-elses"}),
                               "runs with the role someone-elses"),
                              (lambda c: c.domains["arn:svc/shop"].append("www.example.org"), "an address this tool did not give it (www.example.org)")):
            cloud = where(change)
            before = state(cloud, "shop")
            code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
            self.assertEqual((code, cloud.did), (2, []), words)
            self.assertIn(words, said)
            self.assertIn("othing was removed", said)
            self.assertEqual(state(cloud, "shop"), before, words)
        gone = Cloud()                                   # the service gone, and a role of the name that is not as this tool makes one
        gone.roles.add("factory-floor-shop")
        gone.inline["factory-floor-shop"] = ["keep-own-folder", "something-wider"]
        code, said = run(gone, "delete", "shop")
        self.assertEqual((code, gone.did), (2, []))
        self.assertIn("something-wider", said)
        for argv, words in ((("delete", "shop"), "No such floor: shop, in eu-west-2. Nothing was removed."), (("delete", "Shop"), "lower-case letters"),
                            (("delete", "shop", "--zone", "not-a-zone"), "--zone is a Route 53 hosted zone id")):
            cloud = Cloud(service("trial"))
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)

    def test_a_record_that_says_anything_other_than_what_app_runner_said_is_left_and_named(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        cloud.zone[0]["ResourceRecords"] = [{"Value": "elsewhere.example.net"}]           # the address, pointed elsewhere by somebody
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        batch = json.loads(cloud.did[1][cloud.did[1].index("--change-batch") + 1])
        self.assertEqual([c["ResourceRecordSet"]["Name"] for c in batch["Changes"]], ["_x.shop.floor.example.com."])
        self.assertEqual([r["Name"] for r in cloud.zone], ["shop.floor.example.com."])
        self.assertIn("shop.floor.example.com.  CNAME  -> elsewhere.example.net", said)
        routed = addressed(Cloud(service("shop")), "shop")                                   # the same value, but with routing of its own: not what this tool wrote
        routed.zone[1].update({"SetIdentifier": "theirs", "Weight": 10})
        code, said = run(routed, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertEqual([r["Name"] for r in routed.zone], ["_x.shop.floor.example.com."])
        self.assertIn("_x.shop.floor.example.com.  CNAME", said)

    def test_without_a_zone_no_record_is_touched_and_the_records_to_remove_are_said(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), [one for one in self.STEPS if not one.startswith("route53")])
        self.assertEqual(len(cloud.zone), 2)
        self.assertNotIn("route53", " ".join(cloud.asked))
        self.assertIn("No --zone was given", said)
        self.assertIn("CNAME  shop.floor.example.com.  ->  abc.awsapprunner.com", said)
        self.assertIn("CNAME  _x.shop.floor.example.com.  ->  _y.acm-validations.aws.", said)

    def test_the_key_and_the_secret_are_left_and_named_with_what_a_key_costs_and_how_to_delete_it(self):
        cloud = addressed(Cloud(service("shop", secret=SECRET, FACTORY_SESSIONS_KEY=KEY)), "shop")
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), self.STEPS[:4] + ["iam delete-role-policy"] * 3 + ["iam delete-role"])
        self.assertEqual([one for one in cloud.asked if one.startswith("kms")], ["kms describe-key"])      # looked at, and nothing more
        self.assertIn("alias/factory-floor-shop-sign-ins", cloud.keys)
        for words in (f"the secret {SECRET}, which the floor was handed: this tool never touches a secret", f"the KMS key {KEY} (alias/factory-floor-shop-sign-ins)", "about a dollar a month",
                      "a deleted key cannot be brought back", f"aws kms schedule-key-deletion --key-id {KEY} --pending-window-in-days 30", "aws kms delete-alias --alias-name alias/factory-floor-shop-sign-ins"):
            self.assertIn(words, said)

    def test_plan_asks_aws_nothing_and_prints_every_command_a_delete_sends_in_order(self):
        cloud = Cloud()
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID, "--plan")
        self.assertEqual((code, cloud.asked), (0, []), said)
        self.assertIn("NOTHING IS ASKED OF AWS AND NOTHING IS CHANGED", said)
        sent = [" ".join(line.split()[2:4]) for line in said.splitlines() if re.match(r"\s*\d+\. aws ", line)]
        self.assertEqual(sent, ["sts get-caller-identity", "apprunner list-services", "apprunner describe-service", "apprunner list-tags-for-resource", "apprunner describe-custom-domains",
                                "iam get-role", "iam list-role-policies", "iam list-attached-role-policies", "route53 list-resource-record-sets", "route53 list-resource-record-sets", "kms describe-key",
                                "iam tag-role", "route53 change-resource-record-sets", "apprunner disassociate-custom-domain", "apprunner describe-custom-domains", "apprunner describe-service", "apprunner delete-service",
                                "apprunner describe-service", "iam delete-role-policy", "iam delete-role"])
        real = addressed(Cloud(service("shop")), "shop")                                     # the changes it prints are the ones a real run makes
        run(real, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual([one for one in sent if one in self.STEPS], did(real))
        self.assertIn("(it would say: Took the floor shop away", said)
        import os
        region = os.environ.pop("AWS_REGION")
        try:
            code, said = run(Cloud(), "delete", "shop", "--plan")
        finally:
            os.environ["AWS_REGION"] = region
        self.assertEqual(code, 2)
        self.assertIn("set AWS_REGION", said)

    def elsewhere(self, used=None, mark=None):
        """A floor called shop in another region, as this region sees it: no service here, its role (IAM is the same in
        every region) with its policies, and its records in the shared zone."""
        cloud = addressed(Cloud(service("trial")), "shop", "trial")
        cloud.domains.pop("arn:svc/shop")
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["keep-own-folder", "read-sign-in-secret"]
        if used:
            cloud.last_used["factory-floor-shop"] = used
        if mark:
            cloud.role_tags["factory-floor-shop"] = [{"Key": "project", "Value": "factory"}, {"Key": "factory-floor-deleting", "Value": mark}]
        return cloud

    def test_the_account_and_the_region_are_said_before_anything_else(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertTrue(said.startswith(f"ACCOUNT {ACCOUNT}, REGION {REGION}. Only this region is looked at"), said)
        code, said = run(Cloud(), "delete", "shop", "--zone", ZONE_ID, "--plan")
        self.assertTrue(said.startswith(f"REGION {REGION} (from AWS_REGION)"), said)
        self.assertIn(f"(it would say: ACCOUNT 000000000000, REGION {REGION}.", said)

    def test_in_the_wrong_region_a_floor_of_the_name_elsewhere_is_never_touched(self):
        for used, mark in (({"Region": "us-east-1", "LastUsedDate": hours_ago(1)}, None),          # running there now
                           ({"Region": "us-east-1", "LastUsedDate": hours_ago(24 * 90)}, None),    # there, long ago
                           (None, None),                                                         # never used, as far as IAM says
                           ({"Region": REGION, "LastUsedDate": hours_ago(1)}, None),               # used here lately, and no service here: not shown to be this region's
                           ({"Region": "us-east-1", "LastUsedDate": hours_ago(1)}, "us-east-1")):  # marked by a delete over there
            cloud = self.elsewhere(used, mark)
            before = {name: state(cloud, name) for name in ("shop", "trial")}
            tags = list(cloud.role_tags.get("factory-floor-shop", []))
            code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
            self.assertEqual((code, cloud.did), (2, []), (used, mark))
            self.assertEqual({name: state(cloud, name) for name in before}, before)               # its role, its policies, its records: all as they were
            self.assertEqual(cloud.role_tags.get("factory-floor-shop", []), tags)
            self.assertIn(f"REGION {REGION}", said)
            self.assertIn("Nothing was removed", said)
            if used and used["Region"] != REGION:
                self.assertIn(f"last used in us-east-1", said)
                self.assertIn("AWS_REGION=us-east-1", said)
            else:
                self.assertIn(f"There is no App Runner service called factory-floor-shop in {REGION} (account {ACCOUNT})", said)
                self.assertIn("It is left alone", said)
                self.assertIn("--role-only", said)

    def test_a_floor_here_whose_role_was_last_used_in_another_region_is_refused_whole(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        cloud.last_used["factory-floor-shop"] = {"Region": "us-east-1", "LastUsedDate": hours_ago(1)}      # a floor of the same name there shares the role
        before = state(cloud, "shop")
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertEqual(state(cloud, "shop"), before)
        self.assertIn("last used in us-east-1", said)

    def test_a_role_that_another_service_here_runs_with_is_never_deleted(self):
        borrower = service("other")
        borrower["InstanceConfiguration"]["InstanceRoleArn"] = f"arn:aws:iam::{ACCOUNT}:role/factory-floor-shop"
        for cloud in (addressed(Cloud(service("shop"), borrower), "shop"), Cloud(borrower)):
            if "factory-floor-shop" not in cloud.roles:
                cloud.roles.add("factory-floor-shop")
                cloud.inline["factory-floor-shop"] = ["keep-own-folder"]
            for argv in (("delete", "shop"), ("delete", "shop", "--role-only")):
                code, said = run(cloud, *argv)
                if "factory-floor-shop" in cloud.services and "--role-only" in argv:
                    self.assertIn("--role-only is for a role with no floor", said)
                else:
                    self.assertIn("is also what factory-floor-other runs with, here in", said)
                self.assertEqual((code, cloud.did), (2, []), argv)

    def test_role_only_removes_a_role_no_floor_has_used_lately_and_refuses_one_used_lately_or_elsewhere(self):
        for used, removed in (({"Region": REGION, "LastUsedDate": hours_ago(24 * 3)}, True), (None, True),
                              ({"Region": REGION, "LastUsedDate": hours_ago(1)}, False), ({"Region": REGION, "LastUsedDate": hours_ago(47)}, False),
                              ({"Region": REGION, "LastUsedDate": "yesterday"}, False), ({"Region": "us-east-1", "LastUsedDate": hours_ago(24 * 90)}, False)):
            cloud = self.elsewhere(used)
            before = state(cloud, "trial")
            code, said = run(cloud, "delete", "shop", "--role-only")
            self.assertEqual(state(cloud, "trial"), before)
            if removed:
                self.assertEqual((code, did(cloud)), (0, ["iam delete-role-policy", "iam delete-role-policy", "iam delete-role"]), used)
                self.assertIn("the role factory-floor-shop, and its policies (keep-own-folder, read-sign-in-secret)", said)
            else:
                self.assertEqual((code, cloud.did), (2, []), used)
                self.assertTrue("within the last 2 days" in said or "last used in us-east-1" in said, said)
        code, said = run(addressed(Cloud(service("shop")), "shop"), "delete", "shop", "--role-only")
        self.assertEqual(code, 2)
        self.assertIn("--role-only is for a role with no floor", said)

    def test_a_stop_after_changes_began_says_exactly_what_was_already_done(self):
        cloud = self.three()
        cloud.changes_left = 3                           # delete-service is refused
        code, said = run(cloud, "delete", "trial", "--zone", ZONE_ID)
        self.assertEqual(code, 2)
        self.assertIn(f"This run had already marked the role factory-floor-trial with factory-floor-deleting={REGION}; removed from the zone {ZONE_ID}, the DNS records it wrote: "
                      "trial.floor.example.com. CNAME, _x.trial.floor.example.com. CNAME; removed its address, trial.floor.example.com, unlinked from the service. "
                      f"Nothing else was changed. Run this again, in {REGION}, to finish.", said)
        cloud = self.three()
        cloud.changes_left = 5                           # the second policy is refused
        code, said = run(cloud, "delete", "trial", "--zone", ZONE_ID)
        self.assertIn("removed the App Runner service factory-floor-trial; removed the policy keep-own-folder of the role factory-floor-trial (the role itself is still there)", said)
        untagged = addressed(Cloud(service("shop")), "shop")
        untagged.service_tags["arn:svc/shop"] = []
        code, said = run(untagged, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual((code, untagged.did), (2, []))
        self.assertNotIn("This run had already", said)    # refused before any change: nothing done, and nothing said to be

    def test_plan_says_that_the_wait_after_delete_service_repeats(self):
        code, said = run(Cloud(), "delete", "shop", "--plan")
        lines = said.splitlines()
        at = next(i for i, line in enumerate(lines) if "aws apprunner delete-service" in line)
        self.assertIn("apprunner describe-service", lines[at + 2])
        self.assertIn("a real run asks this again every 15 seconds", lines[at + 3])

    def test_create_refuses_a_name_whose_role_a_floor_in_another_region_is_using(self):
        cloud = Cloud()
        cloud.roles.add("factory-floor-shop")
        cloud.inline["factory-floor-shop"] = ["keep-own-folder"]
        cloud.last_used["factory-floor-shop"] = {"Region": "us-east-1", "LastUsedDate": hours_ago(1)}
        code, said = run(cloud, *Creates.ARGS)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("last used in us-east-1 at", said)
        self.assertIn("most likely by a floor in that region", said)
        cloud.last_used["factory-floor-shop"]["Region"] = REGION                               # one left from a floor here: taken up as before
        self.assertEqual(run(cloud, *Creates.ARGS)[0], 0)

    def lately_made(self, made, used=None, mark=None, origin=None):
        """The floor shop's role as `elsewhere`, made at `made`, and tagged for a region (`origin`) as `create` now tags one."""
        cloud = self.elsewhere(used, mark)
        cloud.created["factory-floor-shop"] = made
        if origin:
            cloud.role_tags["factory-floor-shop"] = [*cloud.role_tags.get("factory-floor-shop", [{"Key": "project", "Value": "factory"}]), {"Key": "factory-floor-region", "Value": origin}]
        return cloud

    def test_role_only_refuses_a_role_iam_has_not_recorded_a_use_of_yet_when_it_was_made_lately(self):
        minute_ago, week_ago = hours_ago(1 / 60), hours_ago(24 * 7)
        for made, origin, removed in ((minute_ago, None, False), (minute_ago, REGION, False), (week_ago, None, True), (None, None, False), ("not a date", None, False)):
            cloud = self.lately_made(made, origin=origin)
            if made is None:
                cloud.created["factory-floor-shop"] = None
            code, said = run(cloud, "delete", "shop", "--role-only")
            if removed:
                self.assertEqual((code, did(cloud)), (0, ["iam delete-role-policy", "iam delete-role-policy", "iam delete-role"]), made)
            else:
                self.assertEqual((code, cloud.did), (2, []), made)
                self.assertIn("IAM records a use hours late" + (": a floor made lately may be running with it" if origin else ", and the role does not say which region"), said)
                self.assertIn("Nothing was removed", said)
        cloud = self.elsewhere({"LastUsedDate": hours_ago(24 * 90)})                       # a date, and no region
        code, said = run(cloud, "delete", "shop", "--role-only")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("IAM does not say in which region", said)

    def test_a_mark_for_this_region_on_a_role_iam_has_not_recorded_a_use_of_finishes_only_when_the_role_says_it_was_made_here(self):
        minute_ago, week_ago = hours_ago(1 / 60), hours_ago(24 * 7)
        for made, origin, finished in ((minute_ago, None, False), (minute_ago, "us-east-1", False), (minute_ago, REGION, True), (week_ago, None, True)):
            cloud = self.lately_made(made, mark=REGION, origin=origin)
            code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
            if finished:
                self.assertEqual((code, did(cloud)), (0, ["iam delete-role-policy", "iam delete-role-policy", "iam delete-role"]), (made, origin))
                self.assertIn("marked its role before deleting its service", said)
            else:
                self.assertEqual((code, cloud.did), (2, []), (made, origin))
                self.assertIn("It is left alone", said)
                self.assertIn("made for a floor in us-east-1" if origin else "IAM has recorded no use of it yet", said)

    def test_a_floor_here_whose_role_may_also_be_a_new_floor_elsewhere_is_refused_whole(self):
        for origin, refused in ((None, True), ("us-east-1", True), (REGION, False)):
            cloud = addressed(Cloud(service("shop")), "shop")
            del cloud.last_used["factory-floor-shop"]
            cloud.created["factory-floor-shop"] = hours_ago(1 / 60)
            if origin:
                cloud.role_tags["factory-floor-shop"] = [{"Key": "project", "Value": "factory"}, {"Key": "factory-floor-region", "Value": origin}]
            before = state(cloud, "shop")
            code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
            if refused:
                self.assertEqual((code, cloud.did), (2, []), origin)
                self.assertEqual(state(cloud, "shop"), before)
                self.assertIn("is what the service here runs with, but", said)
            else:
                self.assertEqual((code, did(cloud)), (0, self.STEPS), said)

    def test_create_tags_the_role_with_its_region_and_refuses_one_that_may_be_a_floors_elsewhere(self):
        cloud = Cloud()
        self.assertEqual(run(cloud, *Creates.ARGS)[0], 0)
        self.assertIn({"Key": "factory-floor-region", "Value": REGION}, cloud.role_tags["factory-floor-shop"])
        for origin, made, refused in (("us-east-1", hours_ago(24 * 30), "made for a floor in us-east-1"), (None, hours_ago(1 / 60), "IAM has recorded no use of it yet"),
                                      (REGION, hours_ago(1 / 60), None), (None, hours_ago(24 * 30), None)):
            cloud = Cloud()
            cloud.roles.add("factory-floor-shop")
            cloud.inline["factory-floor-shop"] = ["keep-own-folder"]
            cloud.created["factory-floor-shop"] = made
            if origin:
                cloud.role_tags["factory-floor-shop"] = [{"Key": "project", "Value": "factory"}, {"Key": "factory-floor-region", "Value": origin}]
            code, said = run(cloud, *Creates.ARGS)
            if refused:
                self.assertEqual((code, cloud.did), (2, []), origin)
                self.assertIn(refused, said)
            else:
                self.assertEqual(code, 0, said)

    def test_the_wrong_region_message_says_to_find_the_floors_region_before_it_names_role_only(self):
        code, said = run(self.elsewhere({"Region": "us-east-1", "LastUsedDate": hours_ago(24 * 90)}), "delete", "shop")
        self.assertLess(said.index("First find which region the floor called shop runs in"), said.index("--role-only"))
        self.assertIn("(start with AWS_REGION=us-east-1)", said)
        self.assertIn("Only if you know its floor is gone from every region", said)

    def test_a_run_stopped_after_marking_the_role_says_what_the_mark_means_and_how_to_take_it_off(self):
        cloud = self.three()
        cloud.changes_left = 1
        code, said = run(cloud, "delete", "trial", "--zone", ZONE_ID)
        self.assertEqual(code, 2)
        self.assertIn(f"The role factory-floor-trial now carries the tag factory-floor-deleting={REGION}", said)
        self.assertIn("aws iam untag-role --role-name factory-floor-trial --tag-keys factory-floor-deleting", said)
        self.assertIn("may finish by removing the role once the service is gone", said)

    def test_the_service_is_deleted_only_once_app_runner_has_let_go_of_its_address(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        cloud.unlinks_in = 4                             # App Runner lists the address as "deleting" for a while after it is unlinked
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)                  # (without the wait, App Runner refuses delete-service: "custom domains with a status of deleting")
        self.assertEqual(did(cloud), self.STEPS)
        between = cloud.asked[cloud.asked.index("apprunner disassociate-custom-domain"):cloud.asked.index("apprunner delete-service")]
        self.assertGreaterEqual(between.count("apprunner describe-custom-domains"), 4)
        self.assertIn("App Runner is unlinking shop.floor.example.com. Waiting for it to finish", said)

    def test_a_run_stopped_while_app_runner_unlinks_the_address_is_finished_by_the_next_without_unlinking_again(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        cloud.unlinks_in = 10_000
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual((code, did(cloud)), (2, self.STEPS[:3]))
        self.assertIn("still unlinking the address shop.floor.example.com", said)
        self.assertIn("Run this again later: it waits for that and finishes", said)
        cloud.unlinking = {key: 1 for key in cloud.unlinking}
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), self.STEPS)         # unlinked once, across both runs
        self.assertNotIn("App Runner no longer said", said)      # the first run removed those records: nothing to say of them

    def test_records_left_under_an_address_app_runner_no_longer_speaks_of_are_named_and_nothing_else_is_said(self):
        cloud = addressed(Cloud(service("shop")), "shop")
        cloud.domains["arn:svc/shop"] = []               # unlinked by hand, its records left behind
        code, said = run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(code, 0, said)
        self.assertIn("App Runner no longer said which records proved shop.floor.example.com", said)
        self.assertIn("_x.shop.floor.example.com. CNAME", said)
        self.assertEqual([r["Name"] for r in cloud.zone], ["_x.shop.floor.example.com."])      # said, not touched

    def test_delete_asks_only_what_is_on_the_written_list_and_adds_no_service_to_it(self):
        self.assertEqual(floor.ASKS["apprunner"][-4:], ("list-tags-for-resource", "list-operations", "disassociate-custom-domain", "delete-service"))
        self.assertEqual(floor.ASKS["iam"][-2:], ("delete-role", "tag-role"))
        listed = {f"{service} {ask}" for service, asks in floor.ASKS.items() for ask in asks} | {"configure get"}
        cloud = addressed(Cloud(service("shop", secret=SECRET, FACTORY_SESSIONS_KEY=KEY), service("trial")), "shop", "trial")
        run(cloud, "delete", "shop", "--zone", ZONE_ID)
        self.assertEqual(set(cloud.asked) - listed, set())


class PausesAndResumes(unittest.TestCase):
    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_a_running_floor_is_paused_and_waited_for_and_resumed_and_waited_for_and_nothing_else_is_touched(self):
        cloud = addressed(Cloud(service("shop"), service("trial")), "shop", "trial")
        before = {n: state(cloud, n) for n in ("shop", "trial")}
        code, said = run(cloud, "pause", "shop")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["apprunner pause-service"])
        self.assertEqual(cloud.services["factory-floor-shop"]["Status"], "PAUSED")
        self.assertGreaterEqual(cloud.asked.count("apprunner describe-service"), 2)          # waited for
        self.assertIn("shop is paused: it answers nobody and writes nothing", said)
        code, said = run(cloud, "pause", "shop")
        self.assertEqual((code, did(cloud)), (0, ["apprunner pause-service"]))
        self.assertIn("shop is paused already. Nothing was changed.", said)
        code, said = run(cloud, "resume", "shop")
        self.assertEqual((code, did(cloud)), (0, ["apprunner pause-service", "apprunner resume-service"]), said)
        self.assertEqual(cloud.services["factory-floor-shop"]["Status"], "RUNNING")
        self.assertIn("started afresh: it has read the kept history", said)
        after = {n: state(cloud, n) for n in ("shop", "trial")}
        self.assertEqual(after, before)                  # its address, records, role: as they were; the other floor untouched

    def test_a_service_that_is_not_ours_or_not_in_a_state_that_allows_it_is_refused_with_nothing_changed(self):
        for put, argv, why in ((lambda c: c.service_tags.update({"arn:svc/shop": []}), ("pause", "shop"), "this tool did not make it"),
                               (lambda c: None, ("pause", "absent"), "There is no floor called absent"),
                               (lambda c: c.services["factory-floor-shop"].update(Status="OPERATION_IN_PROGRESS"), ("pause", "shop"), "its service is OPERATION_IN_PROGRESS, not running"),
                               (lambda c: None, ("resume", "shop"), "running already"),
                               (lambda c: c.services["factory-floor-shop"].update(Status="CREATE_FAILED"), ("resume", "shop"), "its service is CREATE_FAILED, not paused")):
            cloud = Cloud(service("shop"))
            put(cloud)
            code, said = run(cloud, *argv)
            self.assertEqual(cloud.did, [], argv)
            self.assertIn(why, said)
            self.assertEqual(code, 0 if "already" in why else 2, argv)

    def test_plan_asks_aws_nothing_and_prints_what_pause_and_resume_send(self):
        for how in ("pause", "resume"):
            cloud = Cloud()
            code, said = run(cloud, how, "shop", "--plan")
            self.assertEqual((code, cloud.asked), (0, []), said)
            sent = [" ".join(line.split()[2:4]) for line in said.splitlines() if re.match(r"\s*\d+\. aws ", line)]
            self.assertEqual(sent, ["sts get-caller-identity", "apprunner list-services", "apprunner describe-service", "apprunner list-tags-for-resource", f"apprunner {how}-service",
                                    "apprunner describe-service"])
            self.assertIn("NOTHING IS ASKED OF AWS AND NOTHING IS CHANGED", said)

    def test_pause_and_resume_are_on_the_written_list(self):
        self.assertIn("pause-service", floor.ASKS["apprunner"])
        self.assertIn("resume-service", floor.ASKS["apprunner"])


class Images(unittest.TestCase):
    def test_an_image_already_there_is_never_pushed_over(self):
        import os
        os.environ["AWS_REGION"] = REGION
        cloud = Cloud()
        code, said = run(cloud, "image", "0.56.0")
        self.assertEqual((code, cloud.did), (0, []))
        self.assertIn("left alone", said)

    def test_an_image_is_made_only_at_a_clean_checkout_of_the_version_it_is_named_for(self):
        import os
        os.environ["AWS_REGION"] = REGION
        here = os.getcwd()
        os.chdir(ROOT)
        try:
            cloud = Cloud(images=())
            code, said = run(cloud, "image", "9.9.9")        # this checkout is not 9.9.9
            self.assertEqual((code, cloud.did), (2, []))
            self.assertIn("not 9.9.9", said)
        finally:
            os.chdir(here)

    def test_an_image_is_built_from_the_tagged_commit_as_git_has_it(self):
        import os
        os.environ["AWS_REGION"] = REGION

        class Ran:
            def __init__(self, out="", code=0, err=""):
                self.stdout, self.returncode, self.stderr = out, code, err

        where = []

        def build(tags="v1.2.3\n", archive=b"TAR", top="/somewhere/factory\n"):
            cloud, did, said = Cloud(images=()), [], []
            del where[:]

            def local(argv, **kw):
                did.append((argv, kw.get("input")))
                where.append((argv[:2], kw.get("cwd")))
                if argv[:2] == ["git", "show"]:
                    return Ran('__version__ = "1.2.3"\n')
                if argv[:2] == ["git", "rev-parse"]:
                    return Ran(top)
                if argv[:2] == ["git", "tag"]:
                    return Ran(tags)
                if argv[:2] == ["git", "archive"]:
                    return Ran(archive)
                if argv[:2] == ["docker", "push"]:
                    cloud.images.add("1.2.3")
                return Ran(b"" if argv[1] == "buildx" else "")
            try:
                code = floor.image(floor.Aws(run=cloud, say=said.append, sleep=lambda s: None), "1.2.3", run=local)
            except floor.Stop as e:
                code, said = 2, [str(e)]
            return code, " ".join(said), did
        code, said, did = build()
        self.assertEqual(code, 0, said)
        built, = [(argv, given) for argv, given in did if argv[:3] == ["docker", "buildx", "build"]]
        self.assertEqual((built[0][-1], built[1]), ("-", b"TAR"))            # the commit as git packed it, not the files lying here
        self.assertIn(["git", "archive", "--format=tar", "HEAD"], [argv for argv, _ in did])
        # Packed at the top of the checkout, whichever directory it was run from: git packs only the directory it is in.
        self.assertIn((["git", "archive"], "/somewhere/factory"), where)
        code, said, did = build(top="")
        self.assertEqual(code, 2)
        self.assertIn("at the top of a checkout", said)
        self.assertFalse([argv for argv, _ in did if argv[0] == "docker"])
        for tags in ("", "v1.2.30\nv0.1.2.3\n", "1.2.3\n"):                 # a later commit that kept the number is not the tagged one
            code, said, did = build(tags=tags)
            self.assertEqual(code, 2)
            self.assertIn("not the one tagged v1.2.3", said)
            self.assertFalse([argv for argv, _ in did if argv[0] == "docker"])
        code, said, did = build(archive=b"")
        self.assertEqual(code, 2)


    def test_run_from_a_directory_inside_the_checkout_the_whole_commit_is_packed(self):
        import os
        import subprocess
        import tempfile
        os.environ["AWS_REGION"] = REGION
        git = lambda *a, at: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *a], cwd=at, capture_output=True, check=True)      # noqa: E731
        with tempfile.TemporaryDirectory() as made:
            top = pathlib.Path(made).resolve()
            (top / "factory").mkdir()
            (top / "hosting").mkdir()
            (top / "factory" / "__init__.py").write_text('__version__ = "1.2.3"\n')
            (top / "hosting" / "Dockerfile").write_text("FROM scratch\n")
            git("init", "-q", at=top)
            git("add", ".", at=top)
            git("commit", "-q", "-m", "one", at=top)
            git("tag", "v1.2.3", at=top)
            cloud, packed = Cloud(images=()), []

            def local(argv, **kw):
                if argv[0] == "git":
                    return subprocess.run(argv, **kw)      # git itself, in the made-up checkout
                if argv[:3] == ["docker", "buildx", "build"]:
                    import io as _io
                    import tarfile
                    packed.extend(tarfile.open(fileobj=_io.BytesIO(kw["input"])).getnames())
                if argv[:2] == ["docker", "push"]:
                    cloud.images.add("1.2.3")
                return Done("")
            here = os.getcwd()
            os.chdir(top / "hosting")
            try:
                code = floor.image(floor.Aws(run=cloud, say=lambda text: None, sleep=lambda s: None), "1.2.3", run=local)
            finally:
                os.chdir(here)
        self.assertEqual(code, 0)
        self.assertIn("hosting/Dockerfile", packed)                          # not only the directory it was run in
        self.assertIn("factory/__init__.py", packed)


class TheMainLineInTheImage(unittest.TestCase):
    """0.160.38: `image` hands the build the commits of the main line, so a floor knows the builder's versions by itself."""

    def build(self, line, shallow="false", code=0, file="hosting/Dockerfile"):
        import os
        os.environ["AWS_REGION"] = REGION
        cloud, ran = Cloud(images=()), []

        class Ran:
            def __init__(self, out="", returncode=0):
                self.stdout, self.returncode, self.stderr = out, returncode, ""

        def local(argv, **kw):
            ran.append(argv)
            if argv[:2] == ["docker", "push"]:
                cloud.images.add("1.2.3")
            return {("git", "show"): Ran('__version__ = "1.2.3"\n'), ("git", "tag"): Ran("v1.2.3\n"), ("git", "archive"): Ran(b"TAR"),
                    ("git", "rev-parse"): Ran(shallow + "\n" if "--is-shallow-repository" in argv else "/somewhere/factory\n"),
                    ("git", "rev-list"): Ran(line, code)}.get(tuple(argv[:2]), Ran())
        floor.image(floor.Aws(run=cloud, say=lambda text: None, sleep=lambda s: None), "1.2.3", run=local, file=file)
        return next(argv for argv in ran if argv[:3] == ["docker", "buildx", "build"]), ran

    def test_the_build_is_handed_it(self):
        built, ran = self.build("a" * 40 + "\n" + "b" * 40 + "\n")
        self.assertEqual(built[built.index("--build-arg") + 1], "MAIN_LINE=" + "a" * 40 + " " + "b" * 40)
        self.assertIn(["git", "rev-list", "--first-parent", "HEAD"], ran)
        self.assertEqual(built[-1], "-")

    def test_a_checkout_without_the_whole_history_builds_nothing(self):
        for given in ({"shallow": "true"}, {"code": 128}):
            with self.assertRaises(floor.Stop) as stopped:
                self.build("a" * 40, **given)
            self.assertIn("git fetch --unshallow", str(stopped.exception))

    def test_the_repository_holds_no_file_of_that_name(self):
        """Only building an image makes it: one kept here would be trusted by every checkout, and never be up to date."""
        top = pathlib.Path(floor.__file__).resolve().parent.parent
        self.assertEqual([one for where in ("factory", "hosting", "starter") for one in (top / where).rglob("main_line.txt")], [])

    def test_both_images_write_it_where_the_floor_reads_it(self):
        from factory import intake
        top = pathlib.Path(floor.__file__).resolve().parent.parent
        self.assertEqual(intake.MAIN_LINE, top / "factory" / "main_line.txt")
        for name in ("Dockerfile", "lambda.Dockerfile"):
            text = (top / "hosting" / name).read_text()
            self.assertRegex(text, r"""(?m)^ARG MAIN_LINE=""\nRUN printf '%s\\n' \$MAIN_LINE > "?(\$\{LAMBDA_TASK_ROOT\}/)?factory/main_line\.txt"?$""")
            self.assertLess(text.index("COPY factory "), text.index("RUN printf"))      # written over anything of that name


class TheVersionIsTheTags(unittest.TestCase):
    """No change sets a number: the release's tag is the number, and the image is told it."""

    def image(self, says, tags="v1.2.3\n", version="1.2.3", code=0):
        import os
        os.environ["AWS_REGION"] = REGION
        cloud, ran = Cloud(images=()), []

        def local(argv, **kw):
            ran.append(argv)
            if argv[:2] == ["docker", "push"]:
                cloud.images.add(version)
            given = {("git", "show"): says, ("git", "tag"): tags, ("git", "archive"): b"TAR", ("git", "rev-parse"): "/somewhere\n", ("git", "rev-list"): "a" * 40}
            return subprocess.CompletedProcess(argv, code if argv[:2] == ["git", "show"] else 0, given.get(tuple(argv[:2]), ""), "")
        try:
            floor.image(floor.Aws(run=cloud, say=lambda text: None, sleep=lambda s: None), version, run=local)
        except floor.Stop as e:
            return str(e), [argv for argv in ran if argv[0] == "docker"]
        return "", next(argv for argv in ran if argv[:3] == ["docker", "buildx", "build"])

    def test_a_commit_that_holds_no_number_is_built_as_its_tag_and_told_it(self):
        ours = (pathlib.Path(floor.__file__).resolve().parent.parent / "factory" / "__init__.py").read_text()
        said, built = self.image(ours)
        self.assertEqual(said, "")
        self.assertIn("VERSION=1.2.3", built)
        said, built = self.image(ours, tags="v1.2.4\n")
        self.assertIn("not the one tagged v1.2.3", said)
        self.assertEqual(built, [])

    def test_nothing_else_is_built(self):
        for given, words in (({"says": '__version__ = "1.2.2"\n'}, "version 1.2.2, not 1.2.3"), ({"says": ""}, "not a checkout of Open Factory Floor"),
                             ({"says": "", "code": 128}, "not a checkout of Open Factory Floor"),
                             ({"says": "__version__ = version()\n", "version": "dev", "tags": "vdev\n"}, "not a release, not dev")):
            with self.subTest(**given):
                said, built = self.image(**given)
                self.assertIn(words, said)
                self.assertEqual(built, [])

    def test_the_image_writes_it_where_the_floor_reads_it_and_a_checkout_is_dev(self):
        import tempfile

        import factory
        top = pathlib.Path(floor.__file__).resolve().parent.parent
        self.assertEqual(factory.VERSION_FILE, top / "factory" / "version.txt")
        for name in ("Dockerfile", "lambda.Dockerfile"):
            self.assertRegex((top / "hosting" / name).read_text(), r"""(?m)^ARG VERSION=""\nRUN printf '%s\\n' "\$VERSION" > "?(\$\{LAMBDA_TASK_ROOT\}/)?factory/version\.txt"?$""")
        self.assertEqual(factory.__version__, "dev")                          # and no number, or file of one, is kept here
        with tempfile.TemporaryDirectory() as made:
            there = pathlib.Path(made) / "version.txt"
            for written, read in (("1.2.3\n", "1.2.3"), ("\n", "dev")):        # (built by hand with no number given)
                there.write_text(written)
                self.assertEqual(factory.version(there), read)


class TheSecretGivenByMistake(unittest.TestCase):
    def test_something_shaped_like_a_secret_is_not_sent_to_aws_and_not_said_back(self):
        import os
        os.environ["AWS_REGION"] = REGION
        looks = "0123456789abcdef0123456789abcdef01234567"
        cloud = Cloud(service("shop"))
        code, said = run(cloud, "update", "shop", "--secret", looks)
        self.assertEqual(code, 2)
        self.assertNotIn(looks, said)
        self.assertIn("looks like a secret itself", said)
        self.assertFalse([d for d in cloud.did if "secretsmanager" in json.dumps(d)])
        code, said = run(Cloud(service("shop")), "update", "shop", "--secret", "factory/no-such-one")
        self.assertEqual(code, 2)
        self.assertNotIn("factory/no-such-one", said)                # a name that is not there is not said back either


class Themes(unittest.TestCase):
    """The floor's own theme: one plain setting, set and taken away like the others, and every other setting kept."""
    def setUp(self):
        import os
        os.environ["AWS_REGION"] = REGION

    def test_a_theme_is_set_and_taken_away_and_nothing_else_changes(self):
        cloud = Cloud(service("shop", version="0.83.0", secret=SECRET, FACTORY_DECIDE="1", FACTORY_SESSIONS_KEY=KEY, GITHUB_REPOSITORIES="example/shop,example/till"), service("trial", version="0.83.0"),
                      images=("0.83.0",))
        before = json.loads(json.dumps(config_of(cloud, "shop")))
        code, said = run(cloud, "update", "shop", "--theme", "control-room")
        self.assertEqual(code, 0, said)
        self.assertIn("shop: updating, its theme control-room…", said)
        after = json.loads(json.dumps(config_of(cloud, "shop")))
        self.assertEqual(after["RuntimeEnvironmentVariables"].pop("FACTORY_THEME"), "control-room")
        self.assertEqual(after, before)                                      # deciding, the projects, the key, the secret's reference, the port: all as they were
        self.assertNotIn("FACTORY_THEME", env_of(cloud, "trial"))
        for argv in (("--version", "0.83.0"), ("--decide", "off"), ("--repo", "example/shop"), ("--secret", "none"), ("--keep-sign-ins", "on")):
            self.assertEqual(run(cloud, "update", "shop", *argv)[0], 0, argv)
            self.assertEqual(env_of(cloud, "shop")["FACTORY_THEME"], "control-room", argv)      # every other change keeps it
        self.assertEqual(run(cloud, "update", "shop", "--theme", "classic")[0], 0)
        self.assertNotIn("FACTORY_THEME", env_of(cloud, "shop"))             # classic is the floor without the setting
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--theme", "classic")
        self.assertEqual((code, cloud.did[since:]), (0, []))
        self.assertIn("already so, left alone", said)

    def test_a_theme_is_refused_before_anything_is_touched_when_it_is_unknown_or_the_floor_too_old(self):
        for argv, words in ((("update", "shop", "--theme", "nosuch"), "There is no theme called 'nosuch'. The themes are: classic, control-room, transit."),
                            (("update", "shop", "--theme", "control-room"), "shop would run version 0.57.0, which does not have the theme control-room: it first came with 0.83.0."),
                            (("update", "--all", "--theme", "control-room"), "would run version 0.57.0"),
                            (("update", "shop", "--theme", "control-room", "--version", "0.56.0"), "would run version 0.56.0")):
            cloud = Cloud(service("shop", version="0.57.0"), service("new", version="0.83.0"), images=("0.56.0", "0.57.0", "0.83.0"))
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)
        cloud = Cloud(service("shop", version="0.57.0"), images=("0.57.0", "0.83.0"))
        self.assertEqual(run(cloud, "update", "shop", "--theme", "control-room", "--version", "0.83.0")[0], 0)      # with a version that has it
        self.assertEqual(env_of(cloud, "shop")["FACTORY_THEME"], "control-room")
        self.assertEqual(run(Cloud(service("shop", version="0.57.0")), "update", "shop", "--theme", "classic")[0], 0)   # classic needs no setting: any version

    def test_a_floor_is_made_with_its_theme_and_one_already_there_keeps_its_own(self):
        args = ("create", "shop", "--repo", "example/shop", "--address", "https://shop.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.83.0")
        cloud = Cloud(images=("0.83.0",))
        code, said = run(cloud, *args, "--theme", "control-room")
        self.assertEqual(code, 0, said)
        self.assertEqual(env_of(cloud, "shop")["FACTORY_THEME"], "control-room")
        code, said = run(cloud, *args, "--theme", "classic")
        self.assertEqual(code, 0, said)
        self.assertIn("so --theme was not used: `update shop --theme classic`", said)
        self.assertEqual(env_of(cloud, "shop")["FACTORY_THEME"], "control-room")
        cloud = Cloud(images=("0.83.0",))
        self.assertEqual(run(cloud, *args)[0], 0)
        self.assertNotIn("FACTORY_THEME", env_of(cloud, "shop"))
        for theme, version, words in (("nosuch", "0.83.0", "no theme called"), ("control-room", "0.57.0", "does not have the theme")):
            cloud = Cloud(images=("0.57.0", "0.83.0"))
            code, said = run(cloud, *args[:-1], version, "--theme", theme)
            self.assertEqual((code, cloud.did), (2, []))
            self.assertIn(words, said)

    def test_from_0_103_1_a_floor_without_the_setting_is_transit_and_classic_is_kept_by_name(self):
        self.assertEqual([floor.plain_theme(v) for v in ("0.83.0", "0.103.0", "0.103.1", "0.104.0", "1.0.0", "")], ["classic", "classic", "transit", "transit", "transit", "classic"])
        cloud = Cloud(service("shop", version="0.103.1"), images=("0.103.1",))
        self.assertEqual(run(cloud, "update", "shop", "--theme", "classic")[0], 0)
        self.assertEqual(env_of(cloud, "shop")["FACTORY_THEME"], "classic")      # classic is no longer the floor without the setting: it is said
        self.assertEqual(run(cloud, "update", "shop", "--theme", "transit")[0], 0)
        self.assertNotIn("FACTORY_THEME", env_of(cloud, "shop"))                 # transit is
        args = ("create", "new", "--repo", "example/new", "--address", "https://new.floor.example.com", "--client-id", "Iv23abcdefgh", "--version", "0.103.1")
        cloud = Cloud(images=("0.103.1",))
        self.assertEqual(run(cloud, *args)[0], 0)
        self.assertNotIn("FACTORY_THEME", env_of(cloud, "new"))


if __name__ == "__main__":
    unittest.main()
