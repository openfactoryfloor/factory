"""hosting/aws_serverless.py: floors on AWS Lambda made, updated, costed and taken away the same way every time.
AWS itself is made up here: nothing in this file reaches AWS, docker or GitHub."""
import contextlib
import datetime
import importlib.util
import io
import json
import os
import pathlib
import re
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("aws_serverless", ROOT / "hosting" / "aws_serverless.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

ACCOUNT, REGION = "123456789012", "eu-west-2"
SECRET = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:floor/sign-in-AbCdEf"       # a made-up secret's whole name; no secret has a value here
OTHER = f"arn:aws:secretsmanager:{REGION}:{ACCOUNT}:secret:floor/next-GhIjKl"
FN, ROLE, TABLE, LOG, BUCKET = "factory-floor-shop", "factory-floor-shop-lambda", "factory-floor-shop", "/aws/lambda/factory-floor-shop", f"factory-floor-keep-{ACCOUNT}"
TRUST = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole",
                                                 "Condition": {"StringEquals": {"aws:SourceAccount": ACCOUNT}}}]}
OURS = {"project": "factory"}
CREATE = ("create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", "0.74.0")
ALLOWED = {"configure get", tool.CLI_ASK, *(f"{service} {ask}" for service, asks in tool.ASKS.items() for ask in asks)}
SHARED = "alias/factory-floors-sign-ins"
HERE = f"https://shop0made0up.lambda-url.{REGION}.on.aws"
ASKING = ("describe-", "get-", "list-", "head-")


def default_policy(arn):
    return {"Version": "2012-10-17", "Id": "key-default-1", "Statement": [{"Sid": "Enable IAM User Permissions", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:root"},
                                                                         "Action": "kms:*", "Resource": "*"}]}


class Done:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out if isinstance(out, str) else json.dumps(out), code, err


def no(kind):
    return Done(code=254, err=f"An error occurred ({kind}) when calling an operation: no")


class Cloud:
    """As much of AWS as the tool asks of, and no more: a command it does not know is a failure of the test. It
    remembers every command (`asked`), and those that change something (`did`)."""

    def __init__(self, images=("0.74.0-lambda", "0.75.0-lambda", "0.74.0")):
        self.images, self.asked, self.did = set(images), [], []
        self.functions, self.roles, self.tables, self.logs = {}, {}, {}, {}
        self.keys, self.made_keys, self.key_tags = {}, {}, {}
        self.bucket, self.bucket_tagged, self.bucket_holds = False, False, False
        self.secrets, self.secrets_asked = {"floor/sign-in": {"ARN": SECRET}, "floor/next": {"ARN": OTHER}}, []
        self.stops_at, self.refuses, self.role_not_yet, self.pending, self.metrics, self.measured, self.table_takes = None, set(), 0, 0, {}, [], 0
        self.wants_plain = False                         # True: a Lambda that does not say whose function it takes a role for, and so never meets the trust's condition
        self.cli = "aws-cli/2.43.1 Python/3.13.9 Darwin/25.1.0 exe/arm64"      # what the `aws` command says of itself

    # What a test puts there beforehand.
    def key(self, name="shop", shared=False):
        """A key as this tool makes one, there already: the floor's own, or the one floors share. -> its ARN."""
        alias = SHARED if shared else f"alias/factory-floor-{name}-sign-ins"
        if alias not in self.keys:
            meta = key_meta(len(self.made_keys) + 1)
            self.made_keys[meta["KeyId"]], self.keys[alias], self.key_tags[meta["Arn"]] = meta, meta, tool.SHARED_TAGS if shared else tool.floor.key_tags(name)
        return self.keys[alias]["Arn"]

    def function(self, name="shop", version="0.74.0", public=True, tags=OURS, shared=False, **env):
        fn = "factory-floor-" + name
        host = f"{name}0made0up.lambda-url.{REGION}.on.aws"
        key = self.key(name, shared)
        self.functions[fn] = {"Configuration": {"FunctionName": fn, "FunctionArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{fn}", "State": "Active", "LastUpdateStatus": "Successful",
                                                "PackageType": "Image", "Role": f"arn:aws:iam::{ACCOUNT}:role/{fn}-lambda", "MemorySize": 512, "Timeout": 300, "Architectures": ["arm64"],
                                                "Environment": {"Variables": {"FACTORY_SIGN_IN": "Iv23abcdefgh", "FACTORY_KEEP": f"s3://{BUCKET}/{name}", "FACTORY_SESSIONS_KEY": key,
                                                                              "FACTORY_STORE": f"dynamodb://{fn}", "GITHUB_REPOSITORY": "example/" + name,
                                                                              **({"FACTORY_HOSTED": "https://" + host} if public else {}), **env}}},
                              "Code": {"ImageUri": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:{version}-lambda"}, "Tags": dict(tags), "Concurrency": {"ReservedConcurrentExecutions": 5},
                              "url": f"https://{host}/" if public else None, "policy": [sid for sid, _ in tool.PUBLIC] if public else []}
        if "GITHUB_REPOSITORIES" in env:
            del self.functions[fn]["Configuration"]["Environment"]["Variables"]["GITHUB_REPOSITORY"]
        self.roles[fn + "-lambda"] = {"trust": TRUST, "inline": {leave: {} for leave in ("keep-own-folder", "share-own-table", "lock-sign-ins", "run-own-jobs", "write-own-log",
                                                                                          *(["read-sign-in-secret"] if "FACTORY_SIGN_IN_SECRET_FROM" in env else []))}, "attached": []}
        if "FACTORY_SIGN_IN_SECRET_FROM" in env:
            self.roles[fn + "-lambda"]["inline"]["read-sign-in-secret"] = {"Statement": [{"Resource": env["FACTORY_SIGN_IN_SECRET_FROM"]}]}
        return self

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        a = list(cmd[1:-2] if cmd[-2:-1] == ["--output"] else cmd[1:])
        arg = lambda flag: a[a.index(flag) + 1]      # noqa: E731
        what = " ".join(a[:2])
        self.asked.append(what)
        if what not in ALLOWED:                          # nothing is ever asked of AWS beyond the short lists, by any road
            raise AssertionError("the tool asked AWS for something it has no business asking: aws " + " ".join(a))
        if what == tool.CLI_ASK:
            return Done(self.cli)
        if what == "configure get":
            return Done("")
        if what == "sts get-caller-identity":
            return Done(ACCOUNT)
        if what in self.refuses:
            return no("AccessDeniedException")
        changes = not a[1].startswith(ASKING)
        if changes:
            if self.stops_at is not None and len(self.did) == self.stops_at:
                self.stops_at = None
                return no("ServiceUnavailable")
            self.did.append(a)
        return getattr(self, "_" + a[0])(a, arg, what)

    def _ecr(self, a, arg, what):
        return Done({"imageDetails": [{}]}) if arg("--image-ids").split("=")[1] in self.images else no("ImageNotFoundException")

    def _secretsmanager(self, a, arg, what):
        self.secrets_asked.append(a[1])
        found = next((s for n, s in self.secrets.items() if arg("--secret-id") in (n, s["ARN"])), None)
        return Done({"Name": "a-name", **found}) if found else no("ResourceNotFoundException")

    def _kms(self, a, arg, what):
        if what == "kms describe-key":
            found = self.keys.get(arg("--key-id")) or next((k for k in self.made_keys.values() if arg("--key-id") in (k["Arn"], k["KeyId"])), None)
            return Done({"KeyMetadata": found}) if found else no("NotFoundException")
        if what in ("kms get-key-policy", "kms list-grants", "kms list-aliases"):      # what a key itself says of who may use it, and what it is called
            arn = next(k["Arn"] for k in self.made_keys.values() if arg("--key-id") in (k["Arn"], k["KeyId"]))
            policies, grants = getattr(self, "key_policies", {}), getattr(self, "key_grants", {})
            return Done({"Policy": json.dumps(policies.get(arn) or default_policy(arn))} if what == "kms get-key-policy" else {"Grants": grants.get(arn, [])} if what == "kms list-grants"
                        else {"Aliases": [{"AliasName": alias} for alias, k in self.keys.items() if k["Arn"] == arn]})
        if what == "kms list-keys":
            return Done({"Keys": [{"KeyId": k["KeyId"], "KeyArn": k["Arn"]} for k in self.made_keys.values()]})
        if what == "kms list-resource-tags":
            return Done({"Tags": self.key_tags.get(arg("--key-id"), [])})
        if what == "kms create-key":
            meta = key_meta(len(self.made_keys) + 1)
            self.made_keys[meta["KeyId"]], self.key_tags[meta["Arn"]] = meta, json.loads(arg("--tags"))
            return Done({"KeyMetadata": meta})
        self.keys[arg("--alias-name")] = self.made_keys[arg("--target-key-id")]
        return Done({})

    def _s3api(self, a, arg, what):
        assert arg("--bucket") == BUCKET
        if what != "s3api create-bucket":
            assert arg("--expected-bucket-owner") == ACCOUNT          # a bucket of that name in somebody else's account is never used
        if what == "s3api head-bucket":
            return Done() if self.bucket else no("404")
        if what == "s3api get-bucket-tagging":
            return Done({"TagSet": [{"Key": "project", "Value": "factory"}]}) if self.bucket_tagged else no("NoSuchTagSet")
        if what == "s3api list-object-versions":
            return Done({"Versions": [{"Key": "x"}]} if self.bucket_holds else {})
        if what == "s3api get-bucket-lifecycle-configuration":
            return no("NoSuchLifecycleConfiguration")
        if what == "s3api create-bucket":
            self.bucket = True
        if what == "s3api put-bucket-tagging":
            self.bucket_tagged = True
        return Done({})

    def _dynamodb(self, a, arg, what):
        if what == "dynamodb list-tags-of-resource":
            return Done({"Tags": self.tables[arg("--resource-arn").rsplit("/", 1)[1]]["tags"]})
        name = arg("--table-name")
        if what == "dynamodb create-table":
            if name in self.tables:
                return no("ResourceInUseException")
            assert (arg("--billing-mode"), arg("--attribute-definitions"), arg("--key-schema")) == ("PAY_PER_REQUEST", "AttributeName=name,AttributeType=S", "AttributeName=name,KeyType=HASH")
            assert "--point-in-time-recovery-specification" not in a
            self.tables[name] = {"tags": [{"Key": "project", "Value": "factory"}] if arg("--tags") == "Key=project,Value=factory" else [], "lapses": None,
                                 "keys": [{"AttributeName": "name", "KeyType": "HASH"}], "status": [*["CREATING"] * self.table_takes, "ACTIVE"]}
            return Done({})
        if name not in self.tables:
            return no("ResourceNotFoundException")
        table = self.tables[name]
        if what == "dynamodb describe-table":
            status = table["status"].pop(0) if len(table["status"]) > 1 else table["status"][0]
            return Done({"Table": {"TableName": name, "TableArn": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{name}", "TableStatus": status, "KeySchema": table["keys"]}})
        if what == "dynamodb describe-time-to-live":
            return Done({"TimeToLiveDescription": {"TimeToLiveStatus": "ENABLED", "AttributeName": table["lapses"]} if table["lapses"] else {"TimeToLiveStatus": "DISABLED"}})
        assert table["status"] == ["ACTIVE"], "what lapses cannot be set on a table that is still being made"
        assert arg("--time-to-live-specification") == "Enabled=true,AttributeName=until"
        table["lapses"] = "until"
        return Done({})

    def _logs(self, a, arg, what):
        if what == "logs describe-log-groups":
            return Done({"logGroups": [{"logGroupName": name, **({"retentionInDays": log["days"]} if log["days"] else {})} for name, log in self.logs.items() if name.startswith(arg("--log-group-name-prefix"))]})
        if what == "logs list-tags-for-resource":
            assert arg("--resource-arn").startswith(f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:")
            return Done({"tags": self.logs[arg("--resource-arn").split(":log-group:")[1]]["tags"]})
        name = arg("--log-group-name")
        if what == "logs create-log-group":
            if name in self.logs:
                return no("ResourceAlreadyExistsException")
            self.logs[name] = {"tags": dict(pair.split("=") for pair in arg("--tags").split(",")), "days": None}
        else:
            self.logs[name]["days"] = int(arg("--retention-in-days"))
        return Done({})

    def _iam(self, a, arg, what):
        name = arg("--role-name")
        if what == "iam create-role":
            if name in self.roles:
                return no("EntityAlreadyExists")
            self.roles[name] = {"trust": json.loads(arg("--assume-role-policy-document")), "inline": {}, "attached": [], "tags": json.loads(arg("--tags"))}
            return Done({"Role": {"Arn": f"arn:aws:iam::{ACCOUNT}:role/{name}"}})
        if name not in self.roles:
            return no("NoSuchEntity")
        role = self.roles[name]
        if what == "iam get-role":
            return Done({"Role": {"Arn": f"arn:aws:iam::{ACCOUNT}:role/{name}", "AssumeRolePolicyDocument": role["trust"]}})
        if what == "iam list-role-policies":
            return Done({"PolicyNames": list(role["inline"])})
        if what == "iam list-attached-role-policies":
            return Done({"AttachedPolicies": role["attached"]})
        if what == "iam update-assume-role-policy":
            role["trust"] = json.loads(arg("--policy-document"))
        if what == "iam put-role-policy":
            role["inline"][arg("--policy-name")] = json.loads(arg("--policy-document"))
        if what == "iam delete-role-policy":
            if arg("--policy-name") not in role["inline"]:
                del self.did[-1]
                return no("NoSuchEntity")
            del role["inline"][arg("--policy-name")]
        if what == "iam delete-role":
            if role["inline"] or role["attached"]:
                return no("DeleteConflict")
            del self.roles[name]
        return Done({})

    def _lambda(self, a, arg, what):
        if what == "lambda list-functions":
            return Done({"Functions": [{"FunctionName": name, "PackageType": f["Configuration"]["PackageType"]} for name, f in self.functions.items()]
                         + [{"FunctionName": "someone-elses", "PackageType": "Zip"}]})
        name = arg("--function-name")
        if what == "lambda create-function":
            role = arg("--role").rsplit("/", 1)[1]
            if self.role_not_yet or role not in self.roles or (self.wants_plain and "Condition" in self.roles[role]["trust"]["Statement"][0]):
                self.role_not_yet = max(0, self.role_not_yet - 1)
                del self.did[-1]
                return no("InvalidParameterValueException")
            if name in self.functions:
                return no("ResourceConflictException")
            uri = arg("--code").split("=", 1)[1]
            assert uri.rsplit(":", 1)[1] in self.images and arg("--package-type") == "Image"
            self.functions[name] = {"Configuration": {"FunctionName": name, "FunctionArn": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{name}", "State": "Active", "LastUpdateStatus": "Successful",
                                                      "PackageType": "Image", "Role": arg("--role"), "MemorySize": int(arg("--memory-size")), "Timeout": int(arg("--timeout")),
                                                      "Architectures": [arg("--architectures")], "Environment": json.loads(arg("--environment"))},
                                    "Code": {"ImageUri": uri}, "Tags": dict(pair.split("=") for pair in arg("--tags").split(",")), "url": None, "policy": []}
            self.waits = self.pending
            return Done({})
        if name not in self.functions:
            return no("ResourceNotFoundException")
        f = self.functions[name]
        if what == "lambda get-function":
            return Done({k: v for k, v in f.items() if k not in ("url", "policy", "invoke")})
        if what == "lambda get-function-configuration":
            if getattr(self, "waits", 0):
                self.waits -= 1
                return Done({**f["Configuration"], "State": "Pending", "LastUpdateStatus": "InProgress"})
            return Done(f["Configuration"])
        if what == "lambda get-function-url-config":
            return Done({"FunctionUrl": f["url"], "AuthType": "NONE"}) if f["url"] else no("ResourceNotFoundException")
        if what == "lambda get-policy":
            return Done({"Policy": json.dumps({"Statement": [{"Sid": sid} for sid in f["policy"]]})}) if f["policy"] else no("ResourceNotFoundException")
        if what == "lambda put-function-concurrency":
            f["Concurrency"] = {"ReservedConcurrentExecutions": int(arg("--reserved-concurrent-executions"))}
        if what == "lambda put-function-event-invoke-config":
            f["invoke"] = (arg("--maximum-retry-attempts"), arg("--maximum-event-age-in-seconds"))
        if what == "lambda create-function-url-config":
            if f["url"]:
                return no("ResourceConflictException")
            assert arg("--auth-type") == "NONE"
            f["url"] = f"https://{name[len('factory-floor-'):]}0made0up.lambda-url.{REGION}.on.aws/"
            return Done({"FunctionUrl": f["url"], "AuthType": "NONE"})
        if what == "lambda add-permission":
            if arg("--statement-id") in f["policy"]:
                return no("ResourceConflictException")
            f["policy"].append(arg("--statement-id"))
        if what == "lambda update-function-configuration":
            f["Configuration"]["Environment"] = json.loads(arg("--environment"))
        if what == "lambda update-function-code":
            assert arg("--image-uri").rsplit(":", 1)[1] in self.images
            f["Code"]["ImageUri"] = arg("--image-uri")
        if what == "lambda delete-function-url-config":
            f["url"] = None
        if what == "lambda delete-function":
            del self.functions[name]
        return Done({})

    def _cloudwatch(self, a, arg, what):
        self.measured.append((arg("--namespace"), arg("--metric-name"), arg("--dimensions"), arg("--start-time"), arg("--end-time"), arg("--period"), arg("--statistics")))
        return Done({"Datapoints": [{"Sum": value, "Unit": "Count"} for value in self.metrics.get((arg("--namespace"), arg("--metric-name")), [])]})

    def state(self):
        """Everything there is, to compare one account with another."""
        return json.loads(json.dumps({"functions": self.functions, "roles": self.roles, "tables": self.tables, "logs": self.logs, "keys": sorted(self.keys), "made_keys": len(self.made_keys),
                                      "bucket": (self.bucket, self.bucket_tagged)}))


def key_meta(n=1, **more):
    made = f"{n:08d}-aaaa-bbbb-cccc-dddddddddddd"
    return {"KeyId": made, "Arn": f"arn:aws:kms:{REGION}:{ACCOUNT}:key/{made}", "AWSAccountId": ACCOUNT, "Enabled": True, "KeyState": "Enabled", "KeyManager": "CUSTOMER",
            "KeyUsage": "ENCRYPT_DECRYPT", "KeySpec": "SYMMETRIC_DEFAULT", "Origin": "AWS_KMS", **more}


def run(cloud, *argv):
    said, err = [], io.StringIO()
    with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"AWS_REGION": REGION}):
        code = tool.main(list(argv), tool.Aws(run=cloud, say=said.append, sleep=lambda s: None))
    return code, "\n".join(said) + err.getvalue()


def did(cloud, since=0):
    return [" ".join(d[:2]) for d in cloud.did[since:]]


def flag(args, name):
    return args[args.index(name) + 1]


def env_of(cloud, fn=FN):
    return cloud.functions[fn]["Configuration"]["Environment"]["Variables"]


class Making(unittest.TestCase):
    def test_a_floor_is_made_with_a_table_a_role_a_log_and_a_function_of_its_own_and_the_shared_key_and_made_public_last(self):
        cloud = Cloud()
        code, said = run(cloud, *CREATE, "--decide")
        self.assertEqual(code, 0, said)
        self.assertEqual(cloud.asked[0], "--version")    # first of all: is the `aws` command new enough to finish what it begins
        self.assertEqual(did(cloud), ["kms create-key", "kms create-alias", "s3api create-bucket", "s3api put-public-access-block", "s3api put-bucket-versioning",
                                      "s3api put-bucket-lifecycle-configuration", "s3api put-bucket-tagging", "dynamodb create-table", "dynamodb update-time-to-live",
                                      "logs create-log-group", "logs put-retention-policy", "iam create-role", "iam put-role-policy", "iam put-role-policy", "iam put-role-policy",
                                      "iam put-role-policy", "lambda create-function", "lambda put-function-concurrency", "lambda put-function-event-invoke-config",
                                      "lambda create-function-url-config", "iam put-role-policy", "lambda update-function-configuration", "lambda add-permission", "lambda add-permission"])
        self.assertEqual((list(cloud.keys), cloud.key_tags[key_meta(1)["Arn"]]), ([SHARED], [{"TagKey": "project", "TagValue": "factory"}, {"TagKey": "purpose", "TagValue": "sign-ins"},
                                                                                             {"TagKey": "shared", "TagValue": "floors"}]))
        self.assertIn(f"every token locked by the key floors here share ({SHARED}), which this floor's role may use only for its own address", said)
        made = next(d for d in cloud.did if d[:2] == ["lambda", "create-function"])
        self.assertEqual((flag(made, "--function-name"), flag(made, "--package-type"), flag(made, "--code"), flag(made, "--architectures"), flag(made, "--memory-size"), flag(made, "--timeout"), flag(made, "--tags")),
                         (FN, "Image", f"ImageUri={ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:0.74.0-lambda", "arm64", "256", "300", "project=factory"))
        self.assertEqual(flag(made, "--role"), f"arn:aws:iam::{ACCOUNT}:role/{ROLE}")
        key = key_meta(1)["Arn"]
        self.assertEqual(env_of(cloud), {"FACTORY_SIGN_IN": "Iv23abcdefgh", "FACTORY_KEEP": f"s3://{BUCKET}/shop", "FACTORY_SESSIONS_KEY": key, "FACTORY_STORE": f"dynamodb://{TABLE}",
                                         "FACTORY_DECIDE": "1", "GITHUB_REPOSITORY": "example/shop", "FACTORY_HOSTED": f"https://shop0made0up.lambda-url.{REGION}.on.aws"})
        self.assertNotIn("AWS_REGION", env_of(cloud))    # Lambda says that itself, and refuses to be told
        f = cloud.functions[FN]
        self.assertEqual((f["Concurrency"], f["invoke"], f["policy"], f["Tags"]), ({"ReservedConcurrentExecutions": 5}, ("0", "60"), ["FunctionURLAllowInvokeAction", "FunctionURLAllowPublicAccess"], OURS))
        self.assertEqual((cloud.tables[TABLE]["lapses"], cloud.tables[TABLE]["tags"], cloud.logs[LOG]), ("until", [{"Key": "project", "Value": "factory"}], {"tags": OURS, "days": 14}))
        self.assertIn(f"The floor shop is at https://shop0made0up.lambda-url.{REGION}.on.aws/", said)
        self.assertIn("People sign in by typing a code", said)
        self.assertEqual(cloud.secrets_asked, [])

    def test_the_role_can_be_taken_by_lambda_alone_and_may_do_exactly_six_things(self):
        cloud = Cloud()
        run(cloud, *CREATE, "--secret", "floor/sign-in")
        role = cloud.roles[ROLE]
        self.assertEqual((role["trust"], role["attached"], role["tags"]), (TRUST, [], [{"Key": "project", "Value": "factory"}]))
        allowed = {name: doc["Statement"] for name, doc in role["inline"].items()}
        self.assertEqual(allowed, {
            "keep-own-folder": [{"Effect": "Allow", "Action": ["s3:GetObject", "s3:PutObject"], "Resource": f"arn:aws:s3:::{BUCKET}/shop/*", "Condition": {"StringEquals": {"s3:ResourceAccount": ACCOUNT}}}],
            "share-own-table": [{"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem"], "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{TABLE}"}],
            "lock-sign-ins": [{"Effect": "Allow", "Action": ["kms:Encrypt", "kms:Decrypt"], "Resource": key_meta(1)["Arn"],
                               "Condition": {"StringEquals": {"kms:EncryptionContext:server": HERE}}}],      # the key, and only for words that name this floor's own address
            "run-own-jobs": [{"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FN}"}],
            "write-own-log": [{"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:{LOG}:*"}],
            "read-sign-in-secret": [{"Effect": "Allow", "Action": "secretsmanager:GetSecretValue", "Resource": SECRET}]})
        self.assertEqual(set(role["inline"]), set(tool.LEAVES))
        self.assertNotIn("attach-role-policy", " ".join(cloud.asked))         # not AWS's broad policy for functions

    def test_the_function_is_made_without_its_address_told_it_once_it_has_one_and_only_then_made_public(self):
        cloud = Cloud()
        run(cloud, *CREATE)
        made, told = (next(d for d in cloud.did if d[:2] == ["lambda", what]) for what in ("create-function", "update-function-configuration"))
        first, then = json.loads(flag(made, "--environment"))["Variables"], json.loads(flag(told, "--environment"))["Variables"]
        self.assertNotIn("FACTORY_HOSTED", first)        # a function that does not know its address answers every request 503 (tests/test_on_lambda.py)
        self.assertEqual(then, {**first, "FACTORY_HOSTED": f"https://shop0made0up.lambda-url.{REGION}.on.aws"})
        order = did(cloud)
        self.assertLess(order.index("lambda put-function-concurrency"), order.index("lambda create-function-url-config"))      # never an address without its limit on copies
        self.assertLess(order.index("lambda create-function-url-config"), order.index("lambda update-function-configuration"))
        self.assertEqual(order[-2:], ["lambda add-permission", "lambda add-permission"])
        public = [d for d in cloud.did if d[:2] == ["lambda", "add-permission"]]
        # The one an older `aws` cannot write goes first: by itself it opens nothing, so a command that fails on it leaves the floor closed.
        self.assertEqual([d[4:] for d in public], [["--statement-id", "FunctionURLAllowInvokeAction", "--action", "lambda:InvokeFunction", "--principal", "*", "--invoked-via-function-url"],
                                                   ["--statement-id", "FunctionURLAllowPublicAccess", "--action", "lambda:InvokeFunctionUrl", "--principal", "*", "--function-url-auth-type", "NONE"]])

    def test_the_leave_to_use_the_key_is_written_once_the_address_is_known_and_before_the_function_is_told_it(self):
        cloud = Cloud()
        run(cloud, *CREATE)
        puts = [(n, flag(d, "--policy-name")) for n, d in enumerate(cloud.did) if d[:2] == ["iam", "put-role-policy"]]
        at = {" ".join(d[:2]): n for n, d in enumerate(cloud.did) if d[0] == "lambda"}
        key_leave = [n for n, leave in puts if leave == "lock-sign-ins"]
        self.assertEqual(len(key_leave), 1)              # never written without the address: a function that has not been told its address asks KMS nothing
        self.assertLess(at["lambda create-function-url-config"], key_leave[0])
        self.assertLess(key_leave[0], at["lambda update-function-configuration"])
        self.assertLess(at["lambda update-function-configuration"], at["lambda add-permission"])

    def test_a_floor_whose_address_has_changed_has_its_leave_rewritten_for_the_new_one(self):
        cloud = Cloud()
        run(cloud, *CREATE)
        cloud.functions[FN]["url"] = f"https://another0address.lambda-url.{REGION}.on.aws/"      # its address was taken away and made again, by hand
        code, said = run(cloud, *CREATE)
        self.assertEqual(code, 0, said)
        there = f"https://another0address.lambda-url.{REGION}.on.aws"
        self.assertEqual((cloud.roles[ROLE]["inline"]["lock-sign-ins"]["Statement"][0]["Condition"], env_of(cloud)["FACTORY_HOSTED"]), ({"StringEquals": {"kms:EncryptionContext:server": there}}, there))

    def test_the_second_floor_finds_the_shared_key_and_makes_none_and_each_role_is_held_to_its_own_address(self):
        cloud = Cloud()
        run(cloud, *CREATE)
        since = len(cloud.did)
        code, said = run(cloud, "create", "till", "--repo", "example/till", "--client-id", "Iv23abcdefgh", "--version", "0.74.0")
        self.assertEqual(code, 0, said)
        self.assertEqual([one for one in did(cloud, since) if one.startswith("kms")], [])
        self.assertEqual((len(cloud.made_keys), env_of(cloud, "factory-floor-till")["FACTORY_SESSIONS_KEY"], env_of(cloud)["FACTORY_SESSIONS_KEY"]), (1, key_meta(1)["Arn"], key_meta(1)["Arn"]))
        leaves = {name: cloud.roles[f"factory-floor-{name}-lambda"]["inline"]["lock-sign-ins"]["Statement"] for name in ("shop", "till")}
        self.assertEqual(leaves, {name: [{"Effect": "Allow", "Action": ["kms:Encrypt", "kms:Decrypt"], "Resource": key_meta(1)["Arn"],
                                          "Condition": {"StringEquals": {"kms:EncryptionContext:server": f"https://{name}0made0up.lambda-url.{REGION}.on.aws"}}}] for name in ("shop", "till")})
        for asked in ("kms get-key-policy", "kms list-grants", "kms list-resource-tags"):      # a key the run did not just make is looked over before it is used, every time
            self.assertIn(asked, cloud.asked[cloud.asked.index("--version", 1):])

    def test_a_floor_made_with_own_key_has_a_key_of_its_own_and_its_leave_is_held_to_its_address_all_the_same(self):
        cloud = Cloud()
        run(cloud, *CREATE)
        code, said = run(cloud, "create", "till", "--repo", "example/till", "--client-id", "Iv23abcdefgh", "--version", "0.74.0", "--own-key")
        self.assertEqual(code, 0, said)
        self.assertEqual((sorted(cloud.keys), env_of(cloud, "factory-floor-till")["FACTORY_SESSIONS_KEY"]), (["alias/factory-floor-till-sign-ins", SHARED], key_meta(2)["Arn"]))
        self.assertEqual(cloud.key_tags[key_meta(2)["Arn"]], tool.floor.key_tags("till"))
        self.assertEqual(cloud.roles["factory-floor-till-lambda"]["inline"]["lock-sign-ins"]["Statement"][0],
                         {"Effect": "Allow", "Action": ["kms:Encrypt", "kms:Decrypt"], "Resource": key_meta(2)["Arn"], "Condition": {"StringEquals": {"kms:EncryptionContext:server": f"https://till0made0up.lambda-url.{REGION}.on.aws"}}})
        self.assertIn("every token locked by its own key (alias/factory-floor-till-sign-ins)", said)
        code, said = run(cloud, *CREATE, "--own-key")    # asked of a floor that is there and shares: not done, and said
        self.assertEqual((code, env_of(cloud)["FACTORY_SESSIONS_KEY"], len(cloud.made_keys)), (0, key_meta(1)["Arn"], 2))
        self.assertIn("so --own-key was not used: `update shop --own-key` is what changes a floor that exists", said)

    def test_a_shared_key_that_is_not_as_this_tool_makes_one_is_refused_by_every_check_a_floors_own_key_gets(self):
        theirs = {"Sid": "theirs", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:user/somebody"}, "Action": ["kms:Decrypt"], "Resource": "*"}

        def planted(named=True, tags=tool.SHARED_TAGS, **more):
            def put(cloud):
                meta = key_meta(1, **more.pop("meta", {}))
                cloud.made_keys[meta["KeyId"]], cloud.key_tags[meta["Arn"]] = meta, tags
                if named:
                    cloud.keys[SHARED] = meta
                for what, value in more.items():
                    setattr(cloud, what, {meta["Arn"]: value})
            return put
        arn = key_meta(1)["Arn"]
        opened = {**default_policy(arn), "Statement": [*default_policy(arn)["Statement"], theirs]}
        for put, why in ((planted(tags=[]), "that this tool did not make"), (planted(key_policies=opened), "its policy has more than the one statement a new key has"),
                         (planted(key_grants=[{"GrantId": "g"}]), "somebody has been granted the use of it"), (planted(meta={"KeyState": "Disabled"}), "switched off"),
                         (planted(meta={"MultiRegion": True}), "not of the kind this tool makes"), (planted(meta={"KeyUsage": "SIGN_VERIFY"}), "not of the kind this tool makes"),
                         (planted(named=False, key_policies=opened), "its policy has more than the one statement a new key has"),      # tagged as the shared key, and never named
                         (planted(named=False, key_grants=[{"GrantId": "g"}]), "somebody has been granted the use of it")):
            cloud = Cloud()
            put(cloud)
            code, said = run(cloud, *CREATE)
            self.assertEqual((code, cloud.did), (2, []), why)
            self.assertIn(why, said)
        cloud = Cloud()                                  # two unnamed keys that both pass: the tool does not choose
        for n in (1, 2):
            meta = key_meta(n)
            cloud.made_keys[meta["KeyId"]], cloud.key_tags[meta["Arn"]] = meta, tool.SHARED_TAGS
        code, said = run(cloud, *CREATE)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("2 keys without a name carry the tags of the key that floors here share for sign-ins", said)

    def test_a_floors_own_key_from_an_earlier_floor_of_its_name_is_not_taken_for_the_shared_one(self):
        cloud = Cloud()
        cloud.key("shop")                                # a key of shop's own is there (an always-on floor of that name, or a floor made before keys were shared)
        code, said = run(cloud, *CREATE)
        self.assertEqual(code, 0, said)
        self.assertEqual((sorted(cloud.keys), env_of(cloud)["FACTORY_SESSIONS_KEY"]), (["alias/factory-floor-shop-sign-ins", SHARED], key_meta(2)["Arn"]))

    def test_an_aws_command_too_old_to_make_a_floor_public_safely_is_refused_before_anything_is_made(self):
        for says, why in (("aws-cli/2.31.4 Python/3.13.7 Darwin/25.0.0 exe/arm64", "The AWS CLI here is version 2.31.4"), ("aws-cli/1.42.9 Python/3.12.1 Linux/6.1 botocore/1.40.9", "The AWS CLI here is version 1.42.9"),
                          ("", "did not say which version"), ("something else entirely", "did not say which version")):
            cloud = Cloud()
            cloud.cli = says
            code, said = run(cloud, *CREATE)
            self.assertEqual((code, cloud.did, cloud.asked), (2, [], ["--version"]), says)      # nothing made, and AWS itself not asked a thing
            for words in (why, "Nothing was made", "version 2.43 or later of the AWS CLI", "--invoked-via-function-url", "never gives everybody `lambda:InvokeFunction` without that condition"):
                self.assertIn(words, said)
        cloud = Cloud()
        cloud.cli = "aws-cli/2.43.0 Python/3.13.9 Darwin/25.1.0 exe/arm64"
        self.assertEqual(run(cloud, *CREATE)[0], 0)
        self.assertEqual(cloud.asked.count("--version"), 1)                   # asked once

    def test_an_aws_command_that_does_not_know_the_flag_after_all_leaves_the_floor_closed_and_is_never_gone_round(self):
        cloud = Cloud()
        real = cloud._lambda

        def old(a, arg, what):
            if what == "lambda add-permission" and "--invoked-via-function-url" in a:
                del cloud.did[-1]
                return Done(code=252, err="usage: aws [options] <command> <subcommand> [<subcommand> ...] [parameters]\n\nUnknown options: --invoked-via-function-url\n")
            return real(a, arg, what)
        cloud._lambda = old
        code, said = run(cloud, *CREATE)
        self.assertEqual((code, cloud.functions[FN]["policy"]), (2, []))      # nobody may call it: the leave that would have opened it was never reached
        for words in ("Unknown options", "The floor shop was made and is not public: nobody can call its address yet", "version 2.43 or later of the AWS CLI"):
            self.assertIn(words, said)
        for d in cloud.did:                              # and by no road is everybody given lambda:InvokeFunction without the condition
            if d[:2] == ["lambda", "add-permission"] and "lambda:InvokeFunction" in d:
                self.assertIn("--invoked-via-function-url", d)
        cloud._lambda = real
        self.assertEqual(run(cloud, *CREATE)[0], 0)      # with a newer `aws`, the same words finish it
        self.assertEqual(cloud.functions[FN]["policy"], ["FunctionURLAllowInvokeAction", "FunctionURLAllowPublicAccess"])

    def test_a_floor_made_with_a_secret_is_told_its_name_and_may_read_that_one_and_the_tool_only_asks_whether_it_is_there(self):
        cloud = Cloud()
        code, said = run(cloud, *CREATE, "--secret", "floor/sign-in")
        self.assertEqual((code, cloud.secrets_asked), (0, ["describe-secret"]))
        self.assertEqual(env_of(cloud)["FACTORY_SIGN_IN_SECRET_FROM"], SECRET)
        self.assertNotIn("FACTORY_SIGN_IN_SECRET", env_of(cloud))             # the name, never the secret
        self.assertIn(f"the GitHub App needs the callback URL https://shop0made0up.lambda-url.{REGION}.on.aws/signin/callback", said)
        self.assertIn(f"The function may read {SECRET} and no other secret", said)

    def test_a_floor_is_given_256_mb_unless_more_is_asked_for(self):
        cloud = Cloud()
        code, said = run(cloud, *CREATE, "--memory", "512")
        self.assertEqual((code, cloud.functions[FN]["Configuration"]["MemorySize"]), (0, 512))
        self.assertIn("512 MB each", said)
        self.assertEqual(tool.MEMORY, 256)

    def test_a_floor_for_several_projects_is_given_the_list(self):
        cloud = Cloud()
        run(cloud, "create", "shop", "--repo", "example/shop", "--repo", "example/till", "--client-id", "Iv23abcdefgh", "--version", "0.74.0")
        self.assertEqual((env_of(cloud).get("GITHUB_REPOSITORIES"), "GITHUB_REPOSITORY" in env_of(cloud)), ("example/shop,example/till", False))

    def test_what_can_be_refused_is_asked_before_anything_is_made(self):
        def foreign_function(cloud):
            cloud.function(tags={})

        def zip_function(cloud):
            cloud.function()
            cloud.functions[FN]["Configuration"]["PackageType"] = "Zip"

        def other_projects(cloud):
            cloud.function(GITHUB_REPOSITORIES="example/other,example/more")

        def role(**more):
            def put(cloud):
                cloud.roles[ROLE] = {"trust": TRUST, "inline": {}, "attached": [], **more}
            return put

        def key(**more):
            def put(cloud):
                meta = key_meta(1, **more.pop("meta", {}))
                cloud.made_keys[meta["KeyId"]], cloud.keys[SHARED], cloud.key_tags[meta["Arn"]] = meta, meta, more.get("tags", [])
            return put

        def bucket(cloud):
            cloud.bucket, cloud.bucket_holds = True, True

        def table(**more):
            def put(cloud):
                cloud.tables[TABLE] = {"tags": [{"Key": "project", "Value": "factory"}], "lapses": "until", "keys": [{"AttributeName": "name", "KeyType": "HASH"}], "status": ["ACTIVE"], **more}
            return put

        def log(cloud):
            cloud.logs[LOG] = {"tags": {}, "days": None}
        anybody = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"AWS": "*"}, "Action": "sts:AssumeRole"}]}
        no_condition = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
        app_runner = json.loads(json.dumps(TRUST).replace("lambda.amazonaws.com", "tasks.apprunner.amazonaws.com"))
        another = json.loads(json.dumps(TRUST).replace(ACCOUNT, "999999999999"))
        for put, extra, why in ((foreign_function, (), "a function called factory-floor-shop that this tool did not make"), (zip_function, (), "that this tool did not make"),
                                (other_projects, (), "already a floor called shop, for example/other, example/more"),
                                (role(inline={"something-else": {}}), (), "allows other things"), (role(attached=[{"PolicyName": "AdministratorAccess"}]), (), "allows other things"),
                                (role(trust=anybody), (), "can be taken by others than Lambda"),
                                (role(trust={**no_condition, "Statement": [{**no_condition["Statement"][0], "Condition": {"StringLike": {"aws:SourceAccount": "*"}}}]}), (), "can be taken by others than Lambda"),
                                (role(trust=app_runner), (), "can be taken by others than Lambda"), (role(trust=another), (), "can be taken by others than Lambda"),
                                (role(trust={**TRUST, "Statement": [*TRUST["Statement"], anybody["Statement"][0]]}), (), "can be taken by others than Lambda"),
                                (key(), (), "that this tool did not make"), (key(tags=[{"TagKey": "project", "TagValue": "factory"}], meta={"KeyState": "PendingDeletion"}), (), "PendingDeletion"),
                                (bucket, (), "that this tool did not make"), (table(tags=[]), (), "a table called factory-floor-shop that this tool did not make"),
                                (table(keys=[{"AttributeName": "id", "KeyType": "HASH"}]), (), "not of the shape"), (log, (), "a log group called /aws/lambda/factory-floor-shop that this tool did not make"),
                                (lambda cloud: None, ("--secret", "floor/absent"), "no secret by that name"), (lambda cloud: None, ("--secret", "a" * 40), "looks like a secret itself"),
                                (lambda cloud: cloud.images.clear(), (), "no Lambda image for version 0.74.0")):
            cloud = Cloud()
            put(cloud)
            before = cloud.state()
            code, said = run(cloud, *CREATE, *extra)
            self.assertEqual((code, cloud.did), (2, []), why)
            self.assertIn(why, said)
            self.assertEqual(cloud.state(), before)

    def test_an_image_made_for_an_always_on_floor_is_not_one_a_function_can_run(self):
        cloud = Cloud(images=("0.74.0",))
        code, said = run(cloud, *CREATE)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("make it with `image 0.74.0`", said)

    def test_cut_short_at_any_step_the_next_run_finishes_and_nothing_is_made_twice(self):
        whole = Cloud()
        run(whole, *CREATE, "--secret", "floor/sign-in", "--decide")
        steps = len(whole.did)
        self.assertGreater(steps, 20)
        for at in range(steps):
            cloud = Cloud()
            cloud.stops_at = at
            code, said = run(cloud, *CREATE, "--secret", "floor/sign-in", "--decide")
            self.assertEqual(code, 2, at)
            if did(whole)[at] == "kms create-alias":     # a key was made and not named: said, and the next run finds it by its tags and names it
                self.assertIn("Run this again: it finds that key by its tags, names it, and makes no other", said)
            public = cloud.functions.get(FN, {}).get("policy")
            if public:                                   # anybody may call it only once everything before was done
                self.assertEqual((cloud.functions[FN]["Concurrency"], "FACTORY_HOSTED" in env_of(cloud)), ({"ReservedConcurrentExecutions": 5}, True), at)
            code, said = run(cloud, *CREATE, "--secret", "floor/sign-in", "--decide")      # the same words again
            self.assertEqual(code, 0, f"{at}: {said}")
            self.assertEqual(cloud.state(), whole.state(), at)
            made = [one for one in did(cloud) if one.split()[1].startswith("create-") or one == "lambda add-permission"]
            self.assertEqual(sorted(made), sorted(one for one in did(whole) if one.split()[1].startswith("create-") or one == "lambda add-permission"), at)      # each made once, across both runs

    def test_a_lambda_that_will_not_take_the_role_is_said_plainly_with_the_way_out_and_plain_trust_is_it(self):
        cloud = Cloud()
        cloud.wants_plain = True                         # this Lambda never meets the condition in the role's trust
        code, said = run(cloud, *CREATE)
        self.assertEqual((code, FN in cloud.functions, cloud.asked.count("lambda create-function")), (2, False, 6))
        for words in ("Lambda would not make the function", f"cannot take the role {ROLE}", "aws:SourceAccount", "--plain-trust", "there is no function and no address"):
            self.assertIn(words, said)
        self.assertEqual(cloud.roles[ROLE]["trust"], TRUST)                   # the default is not changed by a failure: only by asking
        code, said = run(cloud, *CREATE, "--plain-trust")
        self.assertEqual(code, 0, said)
        plain = {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
        self.assertEqual((cloud.roles[ROLE]["trust"], len(cloud.functions[FN]["policy"]), cloud.made_keys.__len__()), (plain, 2, 1))
        self.assertEqual(did(cloud).count("iam update-assume-role-policy"), 1)
        self.assertIn("It is still Lambda alone that may take it", said)
        since = len(cloud.did)
        for argv in (CREATE, (*CREATE, "--plain-trust"), ("update", "shop", "--secret", "floor/sign-in")):      # and a role made so is the floor's, and is left so
            self.assertEqual(run(cloud, *argv)[0], 0, argv)
        self.assertEqual((cloud.roles[ROLE]["trust"], did(cloud, since).count("iam update-assume-role-policy")), (plain, 0))

    def test_a_key_somebody_planted_with_this_floors_tags_or_name_is_refused_and_nothing_is_made(self):
        theirs = {"Sid": "theirs", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:user/somebody"}, "Action": ["kms:Decrypt"], "Resource": "*"}
        for named in (False, True):                      # tagged for the floor and left unnamed; or given the floor's alias
            cloud = Cloud()
            meta = key_meta(1)
            cloud.made_keys[meta["KeyId"]], cloud.key_tags[meta["Arn"]] = meta, tool.floor.key_tags("shop")
            cloud.key_policies = {meta["Arn"]: {**default_policy(meta["Arn"]), "Statement": [*default_policy(meta["Arn"])["Statement"], theirs]}}
            if named:
                cloud.keys["alias/factory-floor-shop-sign-ins"] = meta
            code, said = run(cloud, *CREATE, "--own-key")
            self.assertEqual((code, cloud.did), (2, []), named)
            self.assertIn(meta["Arn"], said)
            self.assertIn("its policy has more than the one statement a new key has", said)
            self.assertIn("it is not used", said)

    def test_a_floor_made_with_plain_trust_from_the_first_has_a_role_only_lambda_may_take(self):
        cloud = Cloud()
        cloud.wants_plain = True
        code, said = run(cloud, *CREATE, "--plain-trust")
        self.assertEqual((code, cloud.roles[ROLE]["trust"]["Statement"]), (0, [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]))
        self.assertNotIn("iam update-assume-role-policy", did(cloud))

    def test_when_the_trust_is_plain_already_the_refusal_is_not_blamed_on_it(self):
        cloud = Cloud()
        cloud.role_not_yet = 99
        code, said = run(cloud, *CREATE, "--plain-trust")
        self.assertEqual(code, 2)
        self.assertIn("The role's trust has no condition, so that is not why", said)

    def test_settings_somebody_put_on_the_function_by_hand_are_not_held_and_are_never_dropped_or_said(self):
        cloud = Cloud().function(SOMEBODYS_TOKEN="made-up-token-nobody-should-repeat", TZ="Europe/London")
        said = []
        there = tool.function_there(tool.Aws(run=cloud, say=said.append), "shop")
        self.assertEqual(there["others"], ["SOMEBODYS_TOKEN", "TZ"])
        self.assertNotIn("made-up-token", json.dumps(there))                 # the names, and no value
        self.assertEqual(set(there["env"]) - set(tool.SETTINGS), set())
        for argv in (("update", "shop", "--decide", "on"), ("update", "shop", "--secret", "floor/sign-in")):      # a change that would send the settings back, without those two
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn("has settings this tool did not give it (SOMEBODYS_TOKEN, TZ)", said)
            self.assertNotIn("made-up-token", said)
        code, said = run(cloud, "update", "shop", "--version", "0.75.0")     # a new version sends no settings: done, and theirs are untouched
        self.assertEqual((code, env_of(cloud)["SOMEBODYS_TOKEN"]), (0, "made-up-token-nobody-should-repeat"))
        for argv in (("list",), ("cost", "shop")):
            code, said = run(cloud, *argv)
            self.assertEqual(code, 0)
            self.assertNotIn("made-up-token", said)

    def test_run_again_on_a_floor_that_is_finished_it_makes_nothing_and_changes_nothing(self):
        cloud = Cloud()
        run(cloud, *CREATE, "--secret", "floor/sign-in")
        before, since = cloud.state(), len(cloud.did)
        code, said = run(cloud, *CREATE, "--secret", "floor/next", "--decide")
        self.assertEqual((code, cloud.state()), (0, before))
        self.assertEqual([one for one in did(cloud, since) if not one.startswith(("iam put-role-policy", "lambda put-function-"))], [])      # (its leave and its limits are written again, as they were)
        self.assertIn("shop is already there, so --secret was not used", said)
        self.assertIn("It only looks", said)             # and it is not said to decide because the flag was given

    def test_a_role_just_made_is_waited_for_and_the_function_made_once(self):
        cloud = Cloud()
        cloud.role_not_yet = 3
        code, said = run(cloud, *CREATE)
        self.assertEqual((code, cloud.asked.count("lambda create-function"), did(cloud).count("lambda create-function")), (0, 4, 1))

    def test_the_table_and_the_function_are_waited_for_until_they_are_ready(self):
        cloud = Cloud()
        cloud.pending, cloud.table_takes = 4, 3
        code, said = run(cloud, *CREATE)
        self.assertEqual(code, 0)                        # (the made-up table refuses to be told what lapses while it is still being made)
        self.assertGreaterEqual(cloud.asked.count("lambda get-function-configuration"), 5)
        self.assertEqual(cloud.asked.count("dynamodb describe-table"), 1 + 4)

    def test_a_floor_whose_copies_cannot_be_limited_is_never_given_an_address(self):
        cloud = Cloud()
        cloud.refuses.add("lambda put-function-concurrency")
        code, said = run(cloud, *CREATE)
        self.assertEqual(code, 2)
        self.assertIn("was made and is not public: it has no address", said)
        self.assertEqual((cloud.functions[FN]["url"], cloud.functions[FN]["policy"]), (None, []))
        self.assertNotIn("FACTORY_HOSTED", env_of(cloud))
        cloud.refuses.clear()
        self.assertEqual(run(cloud, *CREATE)[0], 0)
        self.assertEqual(len(cloud.functions[FN]["policy"]), 2)

    def test_bad_words_are_refused_before_aws_is_asked_anything(self):
        for argv, why in ((("create", "Shop", *CREATE[2:]), "A floor's name"), ((*CREATE[:3], "not-a-repo", *CREATE[4:]), "--repo is OWNER/REPO"), ((*CREATE[:5], "a-secret", *CREATE[6:]), "--client-id"),
                          ((*CREATE[:7], "soon"), "A version looks like"), ((*CREATE, "--copies", "0"), "--copies is from 1 to 100"), ((*CREATE, "--timeout", "5000"), "--timeout from 30 to 900"),
                          (("delete", "../x"), "A floor's name"), (("cost", "shop", "--days", "0"), "--days is from 1 to 60")):
            cloud = Cloud()
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.asked), (2, []), argv)
            self.assertIn(why, said)


class ADryLook(unittest.TestCase):
    def plan(self, *more):
        said, err = [], io.StringIO()

        def never(*a, **k):
            raise AssertionError("--plan ran a command")
        with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"AWS_REGION": REGION}), mock.patch.object(tool.subprocess, "run", never):
            code = tool.main([*CREATE, "--plan", *more], tool.Aws(run=never, say=said.append, sleep=never))
        return code, said, err.getvalue()

    def test_a_plan_asks_aws_nothing_makes_nothing_and_prints_every_command_in_order(self):
        code, said, err = self.plan("--secret", "floor/sign-in", "--decide")
        self.assertEqual((code, err), (0, ""))
        self.assertIn("NOTHING IS ASKED OF AWS AND NOTHING IS MADE", said[0])
        planned = [" ".join(line.split()[2:4]) for line in said if re.match(r"\s*\d+\. aws ", line)]
        cloud = Cloud()
        run(cloud, *CREATE, "--secret", "floor/sign-in", "--decide")
        self.assertEqual(planned, [one for one in cloud.asked if one != "configure get"])      # the very commands a first run makes of an empty account, in the very order
        self.assertEqual([int(line.split(".")[0]) for line in said if re.match(r"\s*\d+\. aws ", line)], list(range(1, len(planned) + 1)))
        whole = "\n".join(said)
        for needed in ("--reserved-concurrent-executions 5", "--auth-type NONE", "lambda:InvokeFunctionUrl", '"aws:SourceAccount": "000000000000"', "Enabled=true,AttributeName=until",
                       "--retention-in-days 14", "FACTORY_SIGN_IN_SECRET_FROM", "0.74.0-lambda", "(it would say: The floor shop is at https://url-id.lambda-url.eu-west-2.on.aws/)",
                       "1. aws --version", "--alias-name alias/factory-floors-sign-ins", '"TagKey": "shared", "TagValue": "floors"',
                       '"Condition": {"StringEquals": {"kms:EncryptionContext:server": "https://url-id.lambda-url.eu-west-2.on.aws"}}', "--invoked-via-function-url"):
            self.assertIn(needed, whole)

    def test_a_plan_for_a_floor_with_a_key_of_its_own_prints_that_key_and_the_same_leave(self):
        code, said, err = self.plan("--own-key")
        whole = "\n".join(said)
        self.assertEqual((code, err), (0, ""))
        for needed in ("--alias-name alias/factory-floor-shop-sign-ins", '"TagKey": "floor", "TagValue": "shop"', '"kms:EncryptionContext:server": "https://url-id.lambda-url.eu-west-2.on.aws"'):
            self.assertIn(needed, whole)
        self.assertNotIn("factory-floors-sign-ins --target", whole)

    def test_a_plan_cannot_ask_which_region_so_it_must_be_told(self):
        said, err = [], io.StringIO()
        with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {}, clear=True):
            code = tool.main([*CREATE, "--plan"], tool.Aws(run=lambda *a, **k: (_ for _ in ()).throw(AssertionError("ran")), say=said.append))
        self.assertEqual((code, said), (2, []))
        self.assertIn("set AWS_REGION", err.getvalue())


class ItsOwnHand(unittest.TestCase):
    def test_the_tool_cannot_be_made_to_ask_what_is_not_on_its_short_lists(self):
        ran = []
        aws = tool.Aws(run=lambda *a, **k: ran.append(a) or Done({}), say=lambda text: None)
        for asked in (("lambda", "invoke", "--function-name", FN), ("lambda", "delete-function-concurrency"), ("lambda", "update-function-url-config"), ("lambda", "remove-permission"),
                      ("lambda", "publish-version"), ("dynamodb", "scan", "--table-name", TABLE), ("dynamodb", "get-item"), ("dynamodb", "put-item"), ("dynamodb", "delete-table"),
                      ("dynamodb", "update-table"), ("iam", "attach-role-policy"), ("iam", "create-user"), ("iam", "create-access-key"),
                      ("iam", "put-user-policy"), ("iam", "attach-role-policy"), ("s3api", "get-object", "--bucket", BUCKET, "--key", "shop/history.json", "out"), ("s3api", "put-object"),
                      ("s3api", "delete-object"), ("s3api", "delete-bucket"), ("s3api", "list-objects-v2"), ("s3", "cp", "s3://x/y", "."), ("s3", "ls"), ("s3", "rm", "s3://x/y"),
                      ("ec2", "describe-instances"), ("ec2", "run-instances"), ("ssm", "get-parameter", "--name", "x", "--with-decryption"), ("ssm", "send-command"),
                      ("sts", "assume-role"), ("sts", "get-session-token"), ("ecr", "batch-delete-image"), ("ecr", "delete-repository"), ("apprunner", "list-services"),
                      ("route53", "change-resource-record-sets"), ("organizations", "list-accounts"), ("configure", "export-credentials"), ("resourcegroupstaggingapi", "get-resources"), ("logs", "get-log-events"), ("logs", "filter-log-events"), ("logs", "delete-log-group"), ("cloudwatch", "put-metric-data"),
                      ("cloudwatch", "delete-alarms"), ("secretsmanager", "get-secret-value", "--secret-id", "floor/sign-in"), ("secretsmanager", "put-secret-value"),
                      ("secretsmanager", "delete-secret"), ("kms", "decrypt"), ("kms", "encrypt"), ("kms", "schedule-key-deletion"), ("kms", "put-key-policy"), ("kms", "disable-key")):
            with self.assertRaises(tool.Stop, msg=asked):
                aws(*asked)
        self.assertEqual(ran, [])                        # refused here: none of them was run
        for service, asks in tool.ASKS.items():          # and what is on the lists goes through
            aws(service, asks[0])
        self.assertEqual(len(ran), len(tool.ASKS))

    def test_the_lists_hold_nothing_that_reads_what_is_kept_or_opens_what_is_locked(self):
        every = {f"{service} {ask}" for service, asks in tool.ASKS.items() for ask in asks}
        self.assertEqual({service: len(asks) for service, asks in tool.ASKS.items()},
                         {"sts": 1, "ecr": 4, "s3api": 9, "secretsmanager": 1, "kms": 8, "lambda": 14, "dynamodb": 5, "iam": 8, "logs": 4, "cloudwatch": 1})      # every one of them, and no service else
        self.assertFalse([one for one in every if one.split()[1].endswith("-object") or one.startswith(("s3 ", "ec2 ", "ssm "))])      # (it asks whether the bucket holds anything; never for a thing in it)
        for never in ("invoke", "get-item", "scan", "query", "get-log-events", "delete-table", "delete-log-group", "attach-role-policy", "remove-permission"):
            self.assertFalse([one for one in every if one.split()[1] == never], never)
        self.assertEqual({one for one in every if one.split()[1].startswith("delete-")},
                         {"lambda delete-function-url-config", "lambda delete-function", "iam delete-role-policy", "iam delete-role"})

    def test_a_function_that_holds_the_secret_itself_is_not_touched_and_the_secret_is_not_said(self):
        for argv in (("update", "shop", "--version", "0.75.0"), ("list",), ("delete", "shop"), ("cost", "shop"), CREATE):
            cloud = Cloud().function(FACTORY_SIGN_IN_SECRET="made-up-client-secret-0123456789abcdef")
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn("This tool does not handle secrets", said)
            self.assertNotIn("made-up-client-secret", said)


class Updating(unittest.TestCase):
    def test_a_new_version_changes_the_image_and_nothing_else_and_signs_nobody_out(self):
        cloud = Cloud().function()
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--version", "0.75.0")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-code"]))
        self.assertEqual((cloud.functions[FN]["Code"]["ImageUri"], env_of(cloud)), (f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:0.75.0-lambda", before))
        self.assertIn("shop: now version 0.75.0. Nobody was signed out: sessions are in its table.", said)

    def test_every_floor_is_updated_by_all_and_one_already_so_is_left_alone(self):
        cloud = Cloud().function("shop").function("till", version="0.75.0")
        code, said = run(cloud, "update", "--all", "--version", "0.75.0")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-code"]))
        self.assertIn("till: already so, left alone.", said)

    def test_deciding_and_the_projects_are_set_in_the_settings_sent_back_whole(self):
        cloud = Cloud().function()
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--decide", "on", "--repo", "example/shop", "--repo", "example/till")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration"]))
        self.assertEqual(env_of(cloud), {**{k: v for k, v in before.items() if k != "GITHUB_REPOSITORY"}, "FACTORY_DECIDE": "1", "GITHUB_REPOSITORIES": "example/shop,example/till"})
        code, said = run(cloud, "update", "shop", "--decide", "off", "--repo", "example/shop")
        self.assertEqual(env_of(cloud), before)

    def test_a_secret_is_given_its_leave_first_and_then_the_setting(self):
        cloud = Cloud().function()
        code, said = run(cloud, "update", "shop", "--secret", "floor/sign-in")
        self.assertEqual((code, did(cloud), cloud.secrets_asked), (0, ["iam put-role-policy", "lambda update-function-configuration"], ["describe-secret"]))
        self.assertEqual((env_of(cloud)["FACTORY_SIGN_IN_SECRET_FROM"], cloud.roles[ROLE]["inline"]["read-sign-in-secret"]["Statement"][0]["Resource"]), (SECRET, SECRET))
        self.assertIn(f"people sign in by one click, and it may read {SECRET} and no other secret", said)

    def test_changing_to_another_secret_it_can_read_both_until_it_runs_with_the_new_one(self):
        cloud = Cloud().function(FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        code, said = run(cloud, "update", "shop", "--secret", "floor/next")
        leaves = [json.loads(flag(d, "--policy-document"))["Statement"][0]["Resource"] for d in cloud.did if d[:2] == ["iam", "put-role-policy"]]
        self.assertEqual((did(cloud), leaves), (["iam put-role-policy", "lambda update-function-configuration", "iam put-role-policy"], [[SECRET, OTHER], OTHER]))

    def test_none_takes_the_setting_away_first_and_then_the_leave(self):
        cloud = Cloud().function(FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        code, said = run(cloud, "update", "shop", "--secret", "none")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration", "iam delete-role-policy"]))
        self.assertNotIn("FACTORY_SIGN_IN_SECRET_FROM", env_of(cloud))
        self.assertIn("people sign in by code again; the secret itself is untouched", said)
        self.assertEqual(cloud.secrets_asked, [])

    def test_a_setting_lambda_refused_puts_the_leave_back_as_it_was(self):
        cloud = Cloud().function(FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        cloud.refuses.add("lambda update-function-configuration")
        code, said = run(cloud, "update", "shop", "--secret", "floor/next")
        self.assertEqual(code, 2)
        self.assertEqual((env_of(cloud)["FACTORY_SIGN_IN_SECRET_FROM"], cloud.roles[ROLE]["inline"]["read-sign-in-secret"]["Statement"][0]["Resource"]), (SECRET, SECRET))

    def test_nothing_is_touched_when_anything_is_not_as_it_should_be(self):
        def not_ready(cloud):
            cloud.functions["factory-floor-till"]["Configuration"]["LastUpdateStatus"] = "InProgress"

        def other_role(cloud):
            cloud.roles[ROLE]["inline"]["something-else"] = {}
        for argv, put, why in ((("update", "shop", "till", "--version", "0.75.0"), not_ready, "till is active, and its last change is inprogress"),
                               (("update", "shop", "--version", "9.9.9"), None, "no Lambda image for version 9.9.9"), (("update", "shop", "nobody", "--decide", "on"), None, "No such floor: nobody"),
                               (("update", "--all", "--decide", "on"), None, "never for --all"), (("update", "--all", "--secret", "floor/sign-in"), None, "never for --all"),
                               (("update", "shop", "till", "--repo", "example/x"), None, "--repo sets the projects of one floor"), (("update", "shop"), None, "Update what?"),
                               (("update", "--version", "0.75.0"), None, "Which floors?"), (("update", "shop", "--all", "--version", "0.75.0"), None, "not both"),
                               (("update", "shop", "--secret", "floor/absent"), None, "no secret by that name"), (("update", "shop", "--secret", "floor/sign-in"), other_role, "allows other things")):
            cloud = Cloud().function("shop").function("till")
            if put:
                put(cloud)
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(why, said)


class MovingBetweenKeys(unittest.TestCase):
    def leave(self, cloud, name="shop"):
        return cloud.roles[f"factory-floor-{name}-lambda"]["inline"]["lock-sign-ins"]["Statement"]

    def held_to(self, key, name="shop"):
        return {"Effect": "Allow", "Action": ["kms:Encrypt", "kms:Decrypt"], "Resource": key, "Condition": {"StringEquals": {"kms:EncryptionContext:server": f"https://{name}0made0up.lambda-url.{REGION}.on.aws"}}}

    def test_a_floor_is_moved_to_the_shared_key_with_leave_for_both_while_it_changes_and_the_old_key_is_left_and_named(self):
        cloud = Cloud().function("shop").function("till", shared=True)
        own, shared = key_meta(1)["Arn"], key_meta(2)["Arn"]
        code, said = run(cloud, "update", "shop", "--shared-key")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["iam put-role-policy", "lambda update-function-configuration", "iam put-role-policy"])
        first = json.loads(flag(cloud.did[0], "--policy-document"))["Statement"]
        self.assertEqual(first, [self.held_to([own, shared])])                # both keys while it changes, each only for this floor's own address
        self.assertEqual((self.leave(cloud), env_of(cloud)["FACTORY_SESSIONS_KEY"]), ([self.held_to(shared)], shared))      # and then the shared one alone
        self.assertEqual({k: v for k, v in env_of(cloud).items() if k != "FACTORY_SESSIONS_KEY"}, {k: v for k, v in Cloud().function("shop").functions[FN]["Configuration"]["Environment"]["Variables"].items() if k != "FACTORY_SESSIONS_KEY"})
        for words in (f"shop: it locks its sign-ins with the key floors here share ({SHARED}), which its role may use only for its own address.", "EVERYBODY ON THIS FLOOR SIGNS IN AGAIN, ONCE",
                      f"The key it had (alias/factory-floor-shop-sign-ins, {own}) was left as it is. It costs about a dollar a month for as long as it is there.", "This tool never deletes a key.",
                      f"aws kms schedule-key-deletion --key-id {own} --pending-window-in-days 30", "an always-on floor called shop would", "nothing it locked can be opened again"):
            self.assertIn(words, said)
        self.assertNotIn("Nobody was signed out", said)
        self.assertEqual((len(cloud.made_keys), sorted(cloud.keys)), (2, ["alias/factory-floor-shop-sign-ins", SHARED]))      # nothing made, nothing removed

    def test_the_first_floor_moved_makes_the_shared_key_once_for_all_the_floors_named(self):
        cloud = Cloud().function("shop").function("till")
        code, said = run(cloud, "update", "shop", "till", "--shared-key")
        self.assertEqual(code, 0, said)
        self.assertEqual([one for one in did(cloud) if one.startswith("kms")], ["kms create-key", "kms create-alias"])
        shared = cloud.keys[SHARED]["Arn"]
        self.assertEqual((env_of(cloud)["FACTORY_SESSIONS_KEY"], env_of(cloud, "factory-floor-till")["FACTORY_SESSIONS_KEY"]), (shared, shared))
        self.assertEqual((self.leave(cloud), self.leave(cloud, "till")), ([self.held_to(shared)], [self.held_to(shared, "till")]))
        self.assertEqual(cloud.key_tags[shared], tool.SHARED_TAGS)

    def test_a_floor_is_moved_from_the_shared_key_to_one_of_its_own_and_the_shared_key_is_left_with_who_still_uses_it(self):
        cloud = Cloud().function("shop", shared=True).function("till", shared=True)
        shared = key_meta(1)["Arn"]
        code, said = run(cloud, "update", "shop", "--own-key")
        self.assertEqual(code, 0, said)
        own = cloud.keys["alias/factory-floor-shop-sign-ins"]["Arn"]
        self.assertEqual((self.leave(cloud), env_of(cloud)["FACTORY_SESSIONS_KEY"], cloud.key_tags[own]), ([self.held_to(own)], own, tool.floor.key_tags("shop")))
        self.assertEqual(cloud.roles["factory-floor-till-lambda"]["inline"]["lock-sign-ins"], {})      # the other floor is not touched
        for words in ("shop: it locks its sign-ins with a key of its own (alias/factory-floor-shop-sign-ins)", "EVERYBODY ON THIS FLOOR SIGNS IN AGAIN, ONCE",
                      f"The shared key ({SHARED}, {shared}) was left as it is: 1 other floor still locks with it (till)."):
            self.assertIn(words, said)
        code, said = run(cloud, "update", "till", "--own-key")
        self.assertIn("no floor on Lambda here locks with it now. It costs about a dollar a month for as long as it is there", said)
        self.assertIn(f"aws kms schedule-key-deletion --key-id {shared} --pending-window-in-days 30", said)
        self.assertEqual(list(cloud.keys)[0], SHARED)                          # still there

    def test_a_floor_already_on_the_key_asked_for_is_left_alone_but_for_its_leave_written_again_for_its_address(self):
        cloud = Cloud().function("shop", shared=True)
        code, said = run(cloud, "update", "shop", "--shared-key")
        self.assertEqual((code, did(cloud)), (0, ["iam put-role-policy"]))
        self.assertEqual(self.leave(cloud), [self.held_to(key_meta(1)["Arn"])])      # a floor made before leaves were held to an address is brought up to date by this
        self.assertIn("shop: already so, left alone. (Its leave to use the key was written again, for its own address.)", said)

    def test_a_setting_lambda_refused_puts_the_leave_back_for_the_key_it_had(self):
        cloud = Cloud().function("shop").function("till", shared=True)
        own = key_meta(1)["Arn"]
        cloud.refuses = {"lambda update-function-configuration"}
        code, said = run(cloud, "update", "shop", "--shared-key")
        self.assertEqual((code, self.leave(cloud), env_of(cloud)["FACTORY_SESSIONS_KEY"]), (2, [self.held_to(own)], own))

    def test_everything_is_asked_before_anything_is_made_or_changed(self):
        theirs = {"Sid": "theirs", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:user/somebody"}, "Action": ["kms:Decrypt"], "Resource": "*"}

        def opened_shared(cloud):
            arn = cloud.key(shared=True)
            cloud.key_policies = {arn: {**default_policy(arn), "Statement": [*default_policy(arn)["Statement"], theirs]}}

        def more_on_the_role(cloud):
            cloud.roles[ROLE]["inline"]["something-else"] = {}
        for put, argv, why in ((opened_shared, ("update", "shop", "--shared-key"), "its policy has more than the one statement a new key has"),
                               (more_on_the_role, ("update", "shop", "--shared-key"), "allows other things"),
                               (lambda cloud: cloud.function("half", public=False), ("update", "shop", "half", "--shared-key"), "half has no address yet"),
                               (lambda cloud: None, ("update", "--all", "--shared-key"), "The key is changed (which signs everybody on a floor out, once) for floors you name, never for --all."),
                               (lambda cloud: None, ("update", "shop", "absent", "--own-key"), "No such floor: absent")):
            cloud = Cloud().function("shop")
            put(cloud)
            before = cloud.state()
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did, cloud.state()), (2, [], before), why)
            self.assertIn(why, said)
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):      # one or the other, never both
            run(Cloud().function(), "update", "shop", "--shared-key", "--own-key")

    def test_a_floor_whose_key_is_neither_is_not_carried_on_with_by_create_and_can_be_moved_to_the_shared_one(self):
        cloud = Cloud().function("shop")
        env_of(cloud)["FACTORY_SESSIONS_KEY"] = f"arn:aws:kms:{REGION}:{ACCOUNT}:key/99999999-aaaa-bbbb-cccc-dddddddddddd"      # put there by hand
        code, said = run(cloud, *CREATE)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn(f"which is neither the key floors here share ({SHARED}) nor one of its own (alias/factory-floor-shop-sign-ins)", said)
        code, said = run(cloud, "update", "shop", "--shared-key")
        self.assertEqual((code, env_of(cloud)["FACTORY_SESSIONS_KEY"]), (0, cloud.keys[SHARED]["Arn"]))
        self.assertIn("The key it had (not one this tool names, arn:aws:kms:", said)


class Listing(unittest.TestCase):
    def test_each_floor_is_listed_with_its_version_address_projects_and_how_it_stands(self):
        cloud = Cloud().function("shop", FACTORY_DECIDE="1", FACTORY_SIGN_IN_SECRET_FROM=SECRET).function("till", version="0.75.0", shared=True, GITHUB_REPOSITORIES="example/till,example/more")
        cloud.function("half", public=False, shared=True).function("slow")
        cloud.functions["factory-floor-slow"]["Configuration"]["State"] = "Pending"
        cloud.functions["factory-floor-notours"] = {"Configuration": {"PackageType": "Image", "Environment": {"Variables": {}}}, "Code": {"ImageUri": "somewhere/else:1"}, "Tags": {}, "url": None, "policy": []}
        code, said = run(cloud, "list")
        lines = {line.split()[0]: " ".join(line.split()) for line in said.splitlines()}
        self.assertEqual(lines["shop"], f"shop 0.74.0 running decides click own key https://shop0made0up.lambda-url.{REGION}.on.aws (example/shop)")
        self.assertEqual(lines["till"], f"till 0.75.0 running looks code shared key https://till0made0up.lambda-url.{REGION}.on.aws (example/till, example/more)")
        self.assertEqual(lines["half"], "half 0.74.0 unfinished looks code shared key (no address yet) (example/half)")
        self.assertIn(f"2 floors lock with the one shared KMS key ({SHARED}): half, till. About a dollar a month between them, each held to its own address.", said)
        self.assertIn("2 with a key of their own, about a dollar a month each: shop, slow. `update NAME --shared-key` moves one to the shared key.", said)
        self.assertTrue(lines["slow"].startswith("slow 0.74.0 not ready"))
        self.assertNotIn("notours", said)
        self.assertNotIn("someone-elses", said)
        self.assertIn("`create` with the same words carries on", said)
        self.assertEqual(cloud.did, [])

    def test_an_account_with_no_floors_says_so(self):
        self.assertIn("No floors on Lambda here yet.", run(Cloud(), "list")[1])


class TakingAway(unittest.TestCase):
    def kept(self, cloud):
        cloud.tables[TABLE] = {"tags": [{"Key": "project", "Value": "factory"}], "lapses": "until", "keys": [], "status": ["ACTIVE"]}
        cloud.logs[LOG], cloud.bucket, cloud.bucket_tagged = {"tags": OURS, "days": 14}, True, True
        return cloud

    def test_a_floor_is_taken_away_address_first_and_what_was_kept_is_left_and_said(self):
        cloud = self.kept(Cloud().function(FACTORY_SIGN_IN_SECRET_FROM=SECRET).function("till"))
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["lambda delete-function-url-config", "lambda delete-function", *["iam delete-role-policy"] * 6, "iam delete-role"])
        self.assertEqual((FN in cloud.functions, ROLE in cloud.roles), (False, False))
        self.assertEqual((sorted(cloud.functions), sorted(cloud.roles)), (["factory-floor-till"], ["factory-floor-till-lambda"]))      # and no other floor is touched
        self.assertEqual((list(cloud.tables), list(cloud.logs), cloud.bucket, list(cloud.keys)), ([TABLE], [LOG], True, ["alias/factory-floor-shop-sign-ins", "alias/factory-floor-till-sign-ins"]))
        for left in (f"the table {TABLE}", f"the folder shop/ of the bucket {BUCKET}", "the KMS key alias/factory-floor-shop-sign-ins", f"the log group {LOG}", "once deleted nothing it locked can be opened again",
                     "the secret in Secrets Manager, if there was one, which this tool never touches"):
            self.assertIn(left, said)
        self.assertEqual(cloud.secrets_asked, [])

    def test_the_shared_key_is_left_when_floors_still_use_it_and_when_the_last_one_goes_and_each_is_said(self):
        cloud = Cloud().function("shop", shared=True).function("till", shared=True).function("bank", shared=True)
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        self.assertIn(f"the shared KMS key {SHARED}: 2 other floors still lock with it (bank, till).", said)
        code, said = run(cloud, "delete", "bank")
        self.assertIn(f"the shared KMS key {SHARED}: 1 other floor still locks with it (till).", said)
        code, said = run(cloud, "delete", "till")
        self.assertEqual((code, list(cloud.keys), len(cloud.made_keys)), (0, [SHARED], 1))      # the last floor is gone, and the key is not
        for words in (f"the shared KMS key {SHARED}: this was the last floor on Lambda here that locked with it. It is left all the same", "about a dollar a month until you schedule its deletion",
                      "this tool never deletes a key", "the next floor made here takes this one up"):
            self.assertIn(words, said)
        self.assertNotIn("kms", " ".join(did(cloud)))    # nothing was asked of KMS but to look
        code, said = run(cloud, *CREATE)                 # and the next floor made does take it up
        self.assertEqual((code, len(cloud.made_keys), env_of(cloud)["FACTORY_SESSIONS_KEY"]), (0, 1, key_meta(1)["Arn"]))

    def test_a_taking_away_that_was_cut_short_is_finished_by_the_next(self):
        whole = Cloud().function()
        run(whole, "delete", "shop")
        for at in range(len(whole.did)):
            cloud = Cloud().function()
            cloud.stops_at = at
            self.assertEqual(run(cloud, "delete", "shop")[0], 2, at)
            code, said = run(cloud, "delete", "shop")
            self.assertEqual((code, cloud.functions, cloud.roles), (0, {}, {}), f"{at}: {said}")

    def test_nothing_this_tool_did_not_make_is_ever_removed(self):
        cloud = Cloud().function(tags={})
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("that this tool did not make", said)
        cloud = Cloud().function()
        cloud.roles[ROLE]["inline"]["something-else"] = {}
        code, said = run(cloud, "delete", "shop")        # the function is the floor's, and goes; the role carries more than this tool gave it, and stays
        self.assertEqual((code, did(cloud), ROLE in cloud.roles), (0, ["lambda delete-function-url-config", "lambda delete-function"], True))
        self.assertIn(f"The role {ROLE} was left as it is", said)
        code, said = run(Cloud(), "delete", "shop")
        self.assertEqual(code, 2)
        self.assertIn("No such floor: shop. Nothing was removed.", said)


class WhatItCosts(unittest.TestCase):
    def test_the_floors_own_figures_are_read_from_cloudwatch_and_priced_at_list_prices(self):
        cloud = Cloud().function()
        cloud.metrics = {("AWS/Lambda", "Invocations"): [60_000, 40_000], ("AWS/Lambda", "Duration"): [3_000_000, 2_000_000], ("AWS/Lambda", "Throttles"): [3],
                         ("AWS/DynamoDB", "ConsumedReadCapacityUnits"): [400_000], ("AWS/DynamoDB", "ConsumedWriteCapacityUnits"): [80_000], ("AWS/Logs", "IncomingBytes"): [50_000_000]}
        said = []
        code = tool.cost(tool.Aws(run=cloud, say=said.append), "shop", 7, dict(tool.PRICES), now=datetime.datetime(2026, 12, 8, 12, 0, tzinfo=datetime.timezone.utc))
        said = "\n".join(said)
        self.assertEqual(cloud.measured, [(namespace, metric, dimension, "2026-12-01T12:00:00Z", "2026-12-08T12:00:00Z", "86400", "Sum") for namespace, metric, dimension in (
            ("AWS/Lambda", "Invocations", f"Name=FunctionName,Value={FN}"), ("AWS/Lambda", "Duration", f"Name=FunctionName,Value={FN}"), ("AWS/Lambda", "Throttles", f"Name=FunctionName,Value={FN}"),
            ("AWS/DynamoDB", "ConsumedReadCapacityUnits", f"Name=TableName,Value={TABLE}"), ("AWS/DynamoDB", "ConsumedWriteCapacityUnits", f"Name=TableName,Value={TABLE}"),
            ("AWS/Logs", "IncomingBytes", f"Name=LogGroupName,Value={LOG}"))])
        # 100,000 requests = $0.02; 5,000 s at 512 MB = 2,500 GB-seconds = $0.0333; 400,000 reads = $0.05; 80,000 writes = $0.05; 50 MB of log = $0.025
        for line in ("100,000   $0.0200", "5,000 s = 2,500.0 GB-seconds   $0.0333", "400,000 units   $0.0500", "80,000 units   $0.0500", "50.00 MB   $0.0250"):
            self.assertIn(line, said)
        self.assertIn("$0.1783   (a month of the same: $0.76)", said)
        self.assertIn("A month like these 7 days: $1.76", said)              # with the key's dollar
        self.assertIn("One request took 50 ms on average. 3 were turned away because every copy was busy (the limit is 5).", said)
        self.assertIn("These are list prices and not a bill", said)
        self.assertEqual(cloud.did, [])

    def test_a_shared_keys_dollar_is_divided_among_the_floors_that_share_it_and_said_so(self):
        cloud = Cloud().function("shop", shared=True).function("till", shared=True).function("bank", shared=True).function("alone").function("half", public=False, shared=True)
        code, said = run(cloud, "cost", "shop", "--days", "30")
        self.assertEqual(code, 0, said)
        self.assertIn("(a month: $0.25: $1.00 for the one key, divided among the 4 floors that share it: bank, half, shop, till)", said)
        self.assertIn("A month like these 30 days: $0.25", said)
        code, said = run(cloud, "cost", "alone", "--days", "30")
        self.assertIn("A month like these 30 days: $1.00", said)
        self.assertNotIn("divided", said)
        code, said = run(Cloud().function("shop", shared=True), "cost", "shop", "--days", "30")
        self.assertIn("(a month: $1.00; the shared key, with no other floor sharing it yet)", said)
        self.assertEqual(cloud.did, [])

    def test_prices_are_this_tools_own_and_can_be_given(self):
        cloud = Cloud().function()
        cloud.metrics = {("AWS/Lambda", "Invocations"): [1_000_000]}
        code, said = run(cloud, "cost", "shop", "--days", "30", "--per-request", "0.000001", "--key-month", "0")
        self.assertEqual(code, 0)
        self.assertIn("A month like these 30 days: $1.00", said)
        code, said = run(Cloud(), "cost", "shop")
        self.assertEqual(code, 2)
        self.assertIn("No such floor: shop", said)

    def test_every_price_says_where_it_is_from_and_that_it_is_to_be_checked(self):
        source = (ROOT / "hosting" / "aws_serverless.py").read_text()
        about = source[source.index("# LIST PRICES"):source.index("PRICES = {")]
        for needed in ("NOT checked", "December 2026", "aws.amazon.com/lambda/pricing", "list prices and not a bill"):
            self.assertIn(needed, about)


class TheImage(unittest.TestCase):
    class Ran:
        def __init__(self, out="", code=0, err=""):
            self.stdout, self.returncode, self.stderr = out, code, err

    def build(self, dockerfile="FROM public.ecr.aws/lambda/python:3.13@sha256:" + "ab" * 32 + "\n", images=()):
        cloud, ran, said = Cloud(images=images), [], []

        def local(argv, **kw):
            ran.append((argv, kw.get("input")))
            if argv[:2] == ["git", "show"]:
                return self.Ran(dockerfile, 0 if dockerfile is not None else 128) if argv[2].endswith("lambda.Dockerfile") else self.Ran('__version__ = "0.74.0"\n')
            if argv[:2] == ["git", "rev-parse"]:
                return self.Ran("/somewhere/factory\n")
            if argv[:2] == ["git", "tag"]:
                return self.Ran("v0.74.0\n")
            if argv[:2] == ["git", "archive"]:
                return self.Ran(b"TAR")
            if argv[:2] == ["docker", "push"]:
                cloud.images.add(argv[2].rsplit(":", 1)[1])
            return self.Ran(b"" if argv[1] == "buildx" else "")
        with mock.patch.dict(os.environ, {"AWS_REGION": REGION}):
            try:
                code = tool.image(tool.Aws(run=self.registry(cloud), say=said.append, sleep=lambda s: None), "0.74.0", run=local)
            except tool.Stop as e:
                code, said = 2, [str(e)]
        return code, " ".join(said), ran, cloud

    @staticmethod
    def registry(cloud):
        def aws(cmd, **kw):                              # the registry's own commands, which the image needs and a floor does not
            a = cmd[1:]
            if a[:2] == ["ecr", "describe-repositories"]:
                return Done({"repositories": [{}]})
            if a[:2] == ["ecr", "get-login-password"]:
                return Done("made-up-registry-password")
            return cloud(cmd, **kw)
        return aws

    def test_the_lambda_image_is_built_for_arm64_from_the_tagged_commit_and_pushed_beside_the_other_under_its_own_name(self):
        code, said, ran, cloud = self.build()
        self.assertEqual(code, 0, said)
        built, given = next((argv, given) for argv, given in ran if argv[:3] == ["docker", "buildx", "build"])
        tag = f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:0.74.0-lambda"
        self.assertEqual((flag(built, "--platform"), flag(built, "-f"), flag(built, "-t"), built[-1], given), ("linux/arm64", "hosting/lambda.Dockerfile", tag, "-", b"TAR"))
        self.assertIn(["docker", "push", tag], [argv for argv, _ in ran])
        self.assertIn("Pushed the image for 0.74.0-lambda.", said)
        self.assertNotIn("made-up-registry-password", said)

    def test_an_image_already_there_is_never_pushed_over_and_one_for_an_always_on_floor_is_not_it(self):
        code, said, ran, cloud = self.build(images=("0.74.0-lambda",))
        self.assertEqual((code, [argv for argv, _ in ran if argv[0] == "docker"]), (0, []))
        self.assertIn("already an image for 0.74.0-lambda: left alone", said)
        code, said, ran, cloud = self.build(images=("0.74.0",))
        self.assertEqual(cloud.images, {"0.74.0", "0.74.0-lambda"})

    def test_nothing_is_built_from_a_base_that_is_not_named_by_a_real_digest_or_a_version_from_before_lambda(self):
        code, said, ran, cloud = self.build(dockerfile=f"FROM public.ecr.aws/lambda/python:3.13@{tool.NO_DIGEST}\n")
        self.assertEqual((code, [argv for argv, _ in ran if argv[0] == "docker"]), (2, []))
        self.assertIn("does not yet name its base image by a real digest", said)
        code, said, ran, cloud = self.build(dockerfile=None)
        self.assertEqual((code, [argv for argv, _ in ran if argv[0] == "docker"]), (2, []))
        self.assertIn("from before the floor could run on Lambda", said)

    def test_the_dockerfile_names_its_base_by_digest_pins_the_dependency_by_hash_and_runs_the_handler(self):
        text = (ROOT / "hosting" / "lambda.Dockerfile").read_text()
        self.assertRegex(text, r"(?m)^FROM public\.ecr\.aws/lambda/python:3\.13@sha256:[0-9a-f]{64}$")
        self.assertIn("--require-hashes --only-binary :all:", text)
        self.assertRegex(text, r'(?m)^CMD \["factory\.on_lambda\.handler"\]$')
        self.assertNotRegex(text, r"(?m)^(ENV|ARG) .*SECRET")
        from factory import on_lambda                    # noqa: PLC0415  (the handler it names is there)
        self.assertTrue(callable(on_lambda.handler))


if __name__ == "__main__":
    unittest.main()
