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
import shlex
import subprocess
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


ZONE, NAME, ADDRESS = "Z0123456789EXAMPLE", "floor.example.com", "https://floor.example.com"
RUNNER = "abcdefghij.eu-west-2.awsapprunner.com"         # App Runner's own name for an always-on floor's address
APIGW_ZONE = "ZAPIGATEWAYEUWEST2"                         # the zone API Gateway's regional names are in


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
        # For a floor at an address of its own: ACM, API Gateway (HTTP APIs), Route 53 and, to be looked at, App Runner.
        self.certs, self.apis, self.domains, self.services = {}, {}, {}, []
        self.zones = {ZONE: {"name": "example.com.", "private": False, "records": []}}
        self.issue_after = 2                             # times ACM is asked about a certificate whose proof is in the zone before it says ISSUED
        self.cert_lags = False                           # True: ACM still says a certificate is in use for a while after its custom domain is gone
        self.before_change = None                        # called before Route 53 applies a change: to change the zone in between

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

    def always_on(self, host=NAME, target=RUNNER, record=True, ttl=300):
        """An always-on floor of ours at this address, as hosting/aws_floor.py leaves one: an App Runner service, and
        the address's record, one CNAME to App Runner's name for it."""
        arn = f"arn:aws:apprunner:{REGION}:{ACCOUNT}:service/factory-floor-shop/0123456789abcdef"
        self.services.append({"ServiceName": "factory-floor-shop", "ServiceArn": arn, "host": host, "target": target})
        if record:
            self.zones[ZONE]["records"].append({"Name": host + ".", "Type": "CNAME", "TTL": ttl, "ResourceRecords": [{"Value": target}]})
        return self

    def records(self, name=NAME, zone=ZONE):
        return [r for r in self.zones[zone]["records"] if r["Name"].rstrip(".") == name.rstrip(".")]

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
        if what == "dynamodb put-item":
            self.items = {**getattr(self, "items", {}), name: json.loads(arg("--item"))}
            return Done({})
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
            return Done({"Policy": json.dumps({"Statement": [f.get("statements", {}).get(sid) or {"Sid": sid} for sid in f["policy"]]})}) if f["policy"] else no("ResourceNotFoundException")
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
            if "--source-arn" in a:                      # as Lambda writes such a leave down
                f.setdefault("statements", {})[arg("--statement-id")] = {
                    "Sid": arg("--statement-id"), "Effect": "Allow", "Principal": {"Service": arg("--principal")}, "Action": arg("--action"), "Resource": f["Configuration"]["FunctionArn"],
                    "Condition": {**({"StringEquals": {"AWS:SourceAccount": arg("--source-account")}} if "--source-account" in a else {}), "ArnLike": {"AWS:SourceArn": arg("--source-arn")}}}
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

    def _acm(self, a, arg, what):
        if what == "acm list-certificates":
            statuses = a[a.index("--certificate-statuses") + 1:] if "--certificate-statuses" in a else None
            return Done({"CertificateSummaryList": [{"CertificateArn": arn, "DomainName": c["domain"], "Status": c["status"]} for arn, c in self.certs.items()
                                                    if statuses is None or c["status"] in statuses]})
        if what == "acm request-certificate":
            token = arg("--idempotency-token")
            same = next((arn for arn, c in self.certs.items() if c["token"] == token), None)
            if same:
                return Done({"CertificateArn": same})
            n = len(self.certs) + 1
            arn = f"arn:aws:acm:{REGION}:{ACCOUNT}:certificate/{n:08d}-cert"
            assert arg("--validation-method") == "DNS"
            self.certs[arn] = {"domain": arg("--domain-name"), "tags": json.loads(arg("--tags")), "status": "PENDING_VALIDATION", "token": token, "asked": 0, "in_use": [],
                               "record": {"Name": f"_proof{n}.{arg('--domain-name')}.", "Type": "CNAME", "Value": f"_value{n}.acm-validations.aws."}}
            return Done({"CertificateArn": arn})
        arn = arg("--certificate-arn")
        if arn not in self.certs:
            return no("ResourceNotFoundException")
        c = self.certs[arn]
        if what == "acm list-tags-for-certificate":
            return Done({"Tags": c["tags"]})
        if what == "acm describe-certificate":
            proved = any(r["Name"] == c["record"]["Name"] and r.get("ResourceRecords") == [{"Value": c["record"]["Value"]}] for z in self.zones.values() for r in z["records"])
            if c["status"] == "PENDING_VALIDATION" and proved:
                c["asked"] += 1
                if c["asked"] > self.issue_after:
                    c["status"] = "ISSUED"
            return Done({"Certificate": {"CertificateArn": arn, "DomainName": c["domain"], "Status": c["status"], "InUseBy": list(c["in_use"]), "Type": c.get("type", "AMAZON_ISSUED"),
                                         "SubjectAlternativeNames": c.get("names", [c["domain"]]),
                                         "DomainValidationOptions": [{"DomainName": c["domain"], "ValidationMethod": "DNS", "ResourceRecord": c["record"]}]}})
        if c["in_use"]:                                  # delete-certificate
            del self.did[-1]
            return no("ResourceInUseException")
        del self.certs[arn]
        return Done({})

    def _apigatewayv2(self, a, arg, what):
        if what == "apigatewayv2 get-apis":
            return Done({"Items": [{k: v for k, v in api.items() if k not in ("integrations", "routes", "stages")} for api in self.apis.values()]})
        if what == "apigatewayv2 create-api":
            made = f"api{len(self.apis) + 1:04d}xyz"
            assert arg("--protocol-type") == "HTTP"
            self.apis[made] = {"ApiId": made, "Name": arg("--name"), "ProtocolType": "HTTP", "DisableExecuteApiEndpoint": "--disable-execute-api-endpoint" in a,
                               "ApiEndpoint": f"https://{made}.execute-api.{REGION}.amazonaws.com", "Tags": json.loads(arg("--tags")), "integrations": [], "routes": [], "stages": []}
            return Done({"ApiId": made, "Name": arg("--name")})
        if what.split()[1] in ("get-domain-name", "create-domain-name", "get-api-mappings", "create-api-mapping", "delete-api-mapping", "delete-domain-name"):
            return self._domain(a, arg, what)
        api = self.apis.get(arg("--api-id"))
        if api is None:
            return no("NotFoundException")
        if what in ("apigatewayv2 get-integrations", "apigatewayv2 get-routes", "apigatewayv2 get-stages"):
            return Done({"Items": api[what.split("-", 1)[1]]})
        if what == "apigatewayv2 create-integration":
            made = {"IntegrationId": f"int{len(api['integrations']) + 1}", "IntegrationType": arg("--integration-type"), "IntegrationUri": arg("--integration-uri"),
                    "PayloadFormatVersion": arg("--payload-format-version"), "TimeoutInMillis": int(arg("--timeout-in-millis"))}
            api["integrations"].append(made)
            return Done(made)
        if what == "apigatewayv2 create-route":
            api["routes"].append({"RouteId": f"route{len(api['routes']) + 1}", "RouteKey": arg("--route-key"), "Target": arg("--target"), "AuthorizationType": "NONE"})
            return Done(api["routes"][-1])
        if what == "apigatewayv2 create-stage":
            api["stages"].append({"StageName": arg("--stage-name"), "AutoDeploy": "--auto-deploy" in a, "DefaultRouteSettings": json.loads(arg("--default-route-settings")),
                                  "Tags": json.loads(arg("--tags"))})
            return Done(api["stages"][-1])
        assert what == "apigatewayv2 delete-api"
        del self.apis[arg("--api-id")]
        return Done({})

    def _domain(self, a, arg, what):
        host = arg("--domain-name")
        if what == "apigatewayv2 create-domain-name":
            if host in self.domains:
                return no("ConflictException")
            config = json.loads(arg("--domain-name-configurations"))[0]
            cert = self.certs.get(config["CertificateArn"])
            if not cert or cert["status"] != "ISSUED":
                del self.did[-1]
                return no("BadRequestException")
            cert["in_use"].append(f"arn:aws:apigateway:{REGION}::/domainnames/{host}")
            self.domains[host] = {"tags": json.loads(arg("--tags")), "mappings": [], "config": {**config, "ApiGatewayDomainName": f"d-{len(self.domains) + 1:04d}made.execute-api.{REGION}.amazonaws.com",
                                                                                                "HostedZoneId": APIGW_ZONE, "DomainNameStatus": "AVAILABLE"}}
            return Done({"DomainName": host})
        if host not in self.domains:
            return no("NotFoundException")
        domain = self.domains[host]
        if what == "apigatewayv2 get-domain-name":
            return Done({"DomainName": host, "Tags": domain["tags"], "DomainNameConfigurations": [domain["config"]]})
        if what == "apigatewayv2 get-api-mappings":
            return Done({"Items": domain["mappings"]})
        if what == "apigatewayv2 create-api-mapping":
            assert "--api-mapping-key" not in a and arg("--stage") == "$default"
            domain["mappings"].append({"ApiMappingId": f"map{len(domain['mappings']) + 1}", "ApiId": arg("--api-id"), "Stage": arg("--stage")})
            return Done(domain["mappings"][-1])
        if what == "apigatewayv2 delete-api-mapping":
            domain["mappings"] = [m for m in domain["mappings"] if m["ApiMappingId"] != arg("--api-mapping-id")]
            return Done({})
        del self.domains[host]                           # delete-domain-name
        if not self.cert_lags:
            for cert in self.certs.values():
                cert["in_use"] = [u for u in cert["in_use"] if not u.endswith("/domainnames/" + host)]
        return Done({})

    def _route53(self, a, arg, what):
        zone = self.zones.get(arg("--hosted-zone-id") if what != "route53 get-hosted-zone" else arg("--id"))
        if zone is None:
            return no("NoSuchHostedZone")
        if what == "route53 get-hosted-zone":
            return Done({"HostedZone": {"Id": "/hostedzone/" + arg("--id"), "Name": zone["name"], "Config": {"PrivateZone": zone["private"]}}})
        if what == "route53 list-resource-record-sets":
            start = arg("--start-record-name").rstrip(".") + "."
            after = sorted((r for r in zone["records"] if r["Name"] >= start), key=lambda r: (r["Name"], r["Type"]))
            return Done({"ResourceRecordSets": json.loads(json.dumps(after[:int(arg("--max-items"))]))})
        if self.before_change is not None:
            self.before_change(zone)
        held = json.loads(json.dumps(zone["records"]))   # change-resource-record-sets: all of it, or nothing
        for change in json.loads(arg("--change-batch"))["Changes"]:
            record, how = change["ResourceRecordSet"], change["Action"]
            same = [r for r in held if (r["Name"], r["Type"]) == (record["Name"], record["Type"])]
            if how == "DELETE":
                if record not in held:                   # Route 53 deletes only what is given exactly
                    del self.did[-1]
                    return no("InvalidChangeBatch")
                held.remove(record)
            elif how == "CREATE":
                if same or any(r["Name"] == record["Name"] and "CNAME" in (r["Type"], record["Type"]) for r in held):
                    del self.did[-1]
                    return no("InvalidChangeBatch")
                held.append(record)
            else:
                held = [r for r in held if r not in same] + [record]
        zone["records"] = held
        return Done({"ChangeInfo": {"Status": "PENDING"}})

    def _apprunner(self, a, arg, what):
        if what == "apprunner list-services":
            return Done({"ServiceSummaryList": [{"ServiceName": s["ServiceName"], "ServiceArn": s["ServiceArn"]} for s in self.services]})
        one = next(s for s in self.services if s["ServiceArn"] == arg("--service-arn"))
        if what == "apprunner describe-service":
            return Done({"Service": {"ServiceName": one["ServiceName"], "ServiceArn": one["ServiceArn"], "Status": "RUNNING", "InstanceConfiguration": {},
                                     "SourceConfiguration": {"ImageRepository": {"ImageIdentifier": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:0.74.0", "ImageRepositoryType": "ECR",
                                                                                 "ImageConfiguration": {"RuntimeEnvironmentVariables": {"FACTORY_HOSTED": "https://" + one["host"], "GITHUB_REPOSITORY": "example/shop"}}}}}})
        return Done({"DNSTarget": one["target"], "CustomDomains": [{"DomainName": one["host"], "Status": "ACTIVE"}]})

    def _cloudwatch(self, a, arg, what):
        dims = a[a.index("--dimensions") + 1:a.index("--start-time")]
        self.measured.append((arg("--namespace"), arg("--metric-name"), dims[0] if len(dims) == 1 else tuple(dims), arg("--start-time"), arg("--end-time"), arg("--period"), arg("--statistics")))
        return Done({"Datapoints": [{"Sum": value, "Unit": "Count"} for value in self.metrics.get((arg("--namespace"), arg("--metric-name")), [])]})

    def state(self):
        """Everything there is, to compare one account with another."""
        return json.loads(json.dumps({"functions": self.functions, "roles": self.roles, "tables": self.tables, "logs": self.logs, "keys": sorted(self.keys), "made_keys": len(self.made_keys),
                                      "bucket": (self.bucket, self.bucket_tagged), "certs": self.certs, "apis": self.apis, "domains": self.domains, "zones": self.zones}))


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
                      ("sts", "assume-role"), ("sts", "get-session-token"), ("ecr", "batch-delete-image"), ("ecr", "delete-repository"),
                      ("route53", "delete-hosted-zone"), ("apprunner", "update-service"), ("apprunner", "delete-service"), ("apprunner", "pause-service"), ("acm", "export-certificate"),
                      ("acm", "import-certificate"), ("apigatewayv2", "update-api"), ("apigatewayv2", "create-authorizer"), ("apigatewayv2", "update-stage"), ("organizations", "list-accounts"), ("configure", "export-credentials"), ("resourcegroupstaggingapi", "get-resources"), ("logs", "get-log-events"), ("logs", "filter-log-events"), ("logs", "delete-log-group"), ("cloudwatch", "put-metric-data"),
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
                         {"sts": 1, "ecr": 4, "s3api": 9, "secretsmanager": 1, "kms": 8, "lambda": 14, "dynamodb": 6, "iam": 8, "logs": 4, "cloudwatch": 1,
                          "acm": 5, "apigatewayv2": 15, "route53": 3, "apprunner": 3})      # every one of them, and no service else
        self.assertFalse([one for one in every if one.split()[1].endswith("-object") or one.startswith(("s3 ", "ec2 ", "ssm "))])      # (it asks whether the bucket holds anything; never for a thing in it)
        for never in ("invoke", "get-item", "scan", "query", "get-log-events", "delete-table", "delete-log-group", "attach-role-policy", "remove-permission"):
            self.assertFalse([one for one in every if one.split()[1] == never], never)
        self.assertEqual({one for one in every if one.split()[1].startswith("delete-")},
                         {"lambda delete-function-url-config", "lambda delete-function", "iam delete-role-policy", "iam delete-role", "acm delete-certificate",
                          "apigatewayv2 delete-api-mapping", "apigatewayv2 delete-domain-name", "apigatewayv2 delete-api"})
        self.assertEqual(sorted(one for one in every if one.startswith("apprunner ")), ["apprunner describe-custom-domains", "apprunner describe-service", "apprunner list-services"])      # App Runner: looked at, never changed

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


AT = (*CREATE, "--address", ADDRESS, "--zone", ZONE)


def domain_target(cloud, host=NAME):
    return cloud.domains[host]["config"]["ApiGatewayDomainName"]


class AnAddressOfItsOwn(unittest.TestCase):
    def test_a_floor_at_an_address_of_its_own_is_made_in_order_with_no_function_url_and_the_name_written_last(self):
        cloud = Cloud()
        code, said = run(cloud, *AT, "--secret", "floor/sign-in")
        self.assertEqual(code, 0, said)
        self.assertNotIn("--version", cloud.asked)       # (only a function URL's leave needs the newer `aws` command)
        self.assertEqual(did(cloud), ["acm request-certificate", "route53 change-resource-record-sets",
                                      "kms create-key", "kms create-alias", "s3api create-bucket", "s3api put-public-access-block", "s3api put-bucket-versioning",
                                      "s3api put-bucket-lifecycle-configuration", "s3api put-bucket-tagging", "dynamodb create-table", "dynamodb update-time-to-live",
                                      "logs create-log-group", "logs put-retention-policy", "iam create-role", *["iam put-role-policy"] * 5, "iam put-role-policy",
                                      "lambda create-function", "lambda put-function-concurrency", "lambda put-function-event-invoke-config",
                                      "apigatewayv2 create-api", "apigatewayv2 create-integration", "apigatewayv2 create-route", "apigatewayv2 create-stage", "lambda add-permission",
                                      "apigatewayv2 create-domain-name", "apigatewayv2 create-api-mapping", "route53 change-resource-record-sets"])
        self.assertNotIn("lambda create-function-url-config", did(cloud))
        f = cloud.functions[FN]
        self.assertIsNone(f["url"])
        made = next(d for d in cloud.did if d[:2] == ["lambda", "create-function"])
        self.assertEqual(json.loads(flag(made, "--environment"))["Variables"]["FACTORY_HOSTED"], ADDRESS)      # told its address as it is made
        key_leave = next(n for n, d in enumerate(cloud.did) if d[:2] == ["iam", "put-role-policy"] and flag(d, "--policy-name") == "lock-sign-ins")
        self.assertLess(key_leave, cloud.did.index(made))                     # the leave to use the key, for that address, first
        self.assertEqual(cloud.roles[ROLE]["inline"]["lock-sign-ins"]["Statement"][0]["Condition"], {"StringEquals": {"kms:EncryptionContext:server": ADDRESS}})
        (api_id, api), = cloud.apis.items()
        self.assertEqual((api["Name"], api["ProtocolType"], api["DisableExecuteApiEndpoint"], api["Tags"]), (FN, "HTTP", True, {"project": "factory", "floor": "shop", "address": NAME, "zone": ZONE}))
        self.assertEqual([(i["IntegrationType"], i["IntegrationUri"], i["PayloadFormatVersion"], i["TimeoutInMillis"]) for i in api["integrations"]],
                         [("AWS_PROXY", f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FN}", "2.0", 30000)])
        self.assertEqual([(r["RouteKey"], r["Target"]) for r in api["routes"]], [("$default", "integrations/int1")])
        self.assertEqual([(st["StageName"], st["AutoDeploy"], st["DefaultRouteSettings"]) for st in api["stages"]], [("$default", True, {"ThrottlingRateLimit": 5, "ThrottlingBurstLimit": 25})])
        # The API alone may call the function: Lambda's leave for API Gateway, held to this API and this account.
        self.assertEqual(f["policy"], [f"FactoryFloorGateway-{api_id}"])
        self.assertEqual(f["statements"][f"FactoryFloorGateway-{api_id}"], {"Sid": f"FactoryFloorGateway-{api_id}", "Effect": "Allow", "Principal": {"Service": "apigateway.amazonaws.com"},
                                                                             "Action": "lambda:InvokeFunction", "Resource": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FN}",
                                                                             "Condition": {"StringEquals": {"AWS:SourceAccount": ACCOUNT}, "ArnLike": {"AWS:SourceArn": f"arn:aws:execute-api:{REGION}:{ACCOUNT}:{api_id}/*"}}})
        (cert_arn, cert), = cloud.certs.items()
        self.assertEqual((cert["domain"], cert["status"], cert["in_use"]), (NAME, "ISSUED", [f"arn:aws:apigateway:{REGION}::/domainnames/{NAME}"]))
        self.assertEqual(cloud.domains[NAME]["config"]["CertificateArn"], cert_arn)
        self.assertEqual((cloud.domains[NAME]["config"]["EndpointType"], cloud.domains[NAME]["config"]["SecurityPolicy"], cloud.domains[NAME]["mappings"]),
                         ("REGIONAL", "TLS_1_2", [{"ApiMappingId": "map1", "ApiId": api_id, "Stage": "$default"}]))
        self.assertEqual(cloud.records(), [{"Name": NAME + ".", "Type": "A", "AliasTarget": {"HostedZoneId": APIGW_ZONE, "DNSName": domain_target(cloud), "EvaluateTargetHealth": False}}])
        self.assertEqual(cloud.records(cert["record"]["Name"]), [{"Name": cert["record"]["Name"], "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": cert["record"]["Value"]}]}])
        for words in (f"The floor shop is at {ADDRESS}/", f"the GitHub App needs the callback URL {ADDRESS}/signin/callback", "5 requests a second (25 at once)", f"may use only for {ADDRESS}"):
            self.assertIn(words, said)

    def test_the_certificate_is_waited_for_ten_minutes_and_a_run_stopped_while_it_waits_carries_on_with_it(self):
        cloud = Cloud()
        cloud.issue_after = 10_000                       # ACM takes longer than the tool waits
        code, said = run(cloud, *AT)
        self.assertEqual(code, 2)
        self.assertEqual(did(cloud), ["acm request-certificate", "route53 change-resource-record-sets"])      # nothing else made while it waits
        for words in ("still being checked after 10 minutes", "Nothing public was made", "Run `create` again with the same words: it carries on from here", "dig NS"):
            self.assertIn(words, said)
        self.assertEqual(cloud.asked.count("acm describe-certificate"), 1 + 60)
        cloud.issue_after = 0
        code, said = run(cloud, *AT)
        self.assertEqual((code, len(cloud.certs), did(cloud).count("acm request-certificate")), (0, 1, 1), said)

    def test_cut_short_at_any_step_the_next_run_finishes_and_nothing_is_made_twice(self):
        whole = Cloud()
        run(whole, *AT, "--secret", "floor/sign-in")
        steps = len(whole.did)
        for at in range(steps):
            cloud = Cloud()
            cloud.stops_at = at
            code, said = run(cloud, *AT, "--secret", "floor/sign-in")
            self.assertEqual(code, 2, at)
            if cloud.functions.get(FN, {}).get("policy"):      # anything may call it only once the function is told its address and limited
                self.assertEqual((cloud.functions[FN]["Concurrency"], env_of(cloud)["FACTORY_HOSTED"]), ({"ReservedConcurrentExecutions": 5}, ADDRESS), at)
            if cloud.records():                          # and the name leads to it only once all else is there
                self.assertTrue(cloud.domains[NAME]["mappings"], at)
            code, said = run(cloud, *AT, "--secret", "floor/sign-in")
            self.assertEqual(code, 0, f"{at}: {said}")
            self.assertEqual(json.dumps(cloud.state(), sort_keys=True), json.dumps(whole.state(), sort_keys=True), at)
            made = lambda c: sorted(one for one in did(c) if one.split()[1].startswith("create-") or one in ("lambda add-permission", "acm request-certificate"))      # noqa: E731
            self.assertEqual(made(cloud), made(whole), at)

    def test_run_again_on_a_finished_floor_it_makes_nothing(self):
        cloud = Cloud()
        run(cloud, *AT)
        before, since = cloud.state(), len(cloud.did)
        code, said = run(cloud, *AT)
        self.assertEqual((code, cloud.state()), (0, before), said)
        self.assertEqual([one for one in did(cloud, since) if not one.startswith(("iam put-role-policy", "lambda put-function-"))], [])
        self.assertIn(f"The floor shop is at {ADDRESS}/", said)

    def test_a_name_that_already_has_a_record_is_never_written_over_and_the_floor_is_left_ready_behind_it(self):
        cloud = Cloud().always_on()
        before = cloud.records()
        code, said = run(cloud, *AT)
        self.assertEqual(code, 0, said)
        self.assertEqual(cloud.records(), before)        # the always-on floor's record, untouched
        self.assertEqual(did(cloud)[-1], "apigatewayv2 create-api-mapping")   # everything made but the name
        target = domain_target(cloud)
        for words in ("NOT SWITCHED", f"CNAME {NAME}. {RUNNER} (TTL 300)", "The floor shop is ready behind it",
                      f"curl --connect-to {NAME}:443:{target}:443 https://{NAME}/healthz", f"dig +short {target}", "/etc/hosts",
                      f"`switch shop --zone {ZONE} --was {RUNNER}`"):
            self.assertIn(words, said)
        self.assertNotIn("The floor shop is at", said)
        code, said = run(cloud, "list")
        self.assertIn(f"shop 0.74.0 behind looks code shared key {ADDRESS}", " ".join(said.split()))
        self.assertIn(f"`switch shop --zone {ZONE}`", said)

    def test_switch_replaces_that_one_record_in_one_change_and_says_exactly_how_to_put_it_back(self):
        cloud = Cloud().always_on()
        run(cloud, *AT)
        old, since = cloud.records(), len(cloud.did)
        code, said = run(cloud, "switch", "shop", "--zone", ZONE, "--was", RUNNER)
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud, since), ["route53 change-resource-record-sets"])      # one change
        batch = json.loads(flag(cloud.did[-1], "--change-batch"))
        new = {"Name": NAME + ".", "Type": "A", "AliasTarget": {"HostedZoneId": APIGW_ZONE, "DNSName": domain_target(cloud), "EvaluateTargetHealth": False}}
        self.assertEqual([(c["Action"], c["ResourceRecordSet"]) for c in batch["Changes"]], [("DELETE", old[0]), ("CREATE", new)])      # never without a record
        self.assertEqual(cloud.records(), [new])
        for words in ("Switched", "Everybody signs in again here, once", "pages already open there keep asking it until it is paused", "To put it back later, in this order",
                      f"1. AWS_REGION={REGION} python3 hosting/aws_floor.py pause shop", f"2. AWS_REGION={REGION} python3 hosting/aws_floor.py resume shop",
                      f"python3 hosting/aws_floor.py delete shop --zone {ZONE}", "those steps of the history are lost (nothing on GitHub is)"):
            self.assertIn(words, said)
        self.assertEqual(said.splitlines()[-2], f"NOW, AT ONCE: AWS_REGION={REGION} python3 hosting/aws_floor.py pause shop")      # its last words: what to run next, and why
        self.assertLess(said.index("pause shop     (if it is not paused"), said.index("resume shop"))
        self.assertLess(said.index("resume shop"), said.index("3. aws route53 change-resource-record-sets"))
        back = re.search(r"aws route53 change-resource-record-sets --hosted-zone-id (\S+) --change-batch '([^']+)'", said)
        self.assertEqual(back.group(1), ZONE)
        code, _ = run(cloud, "list")
        self.assertIn("running", _)
        cloud(["aws", "route53", "change-resource-record-sets", "--hosted-zone-id", ZONE, "--change-batch", back.group(2), "--output", "json"])      # put back, as it says
        self.assertEqual(cloud.records(), old)
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)                     # and switched again
        self.assertEqual((code, cloud.records()), (0, [new]))
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)
        self.assertEqual((code, len(cloud.records())), (0, 1))
        self.assertIn("leads to the floor shop already. Nothing was changed.", said)

    def test_switch_with_plan_says_the_change_and_sends_nothing(self):
        cloud = Cloud().always_on()
        run(cloud, *AT)
        old, since = cloud.records(), len(cloud.did)
        code, said = run(cloud, "switch", "shop", "--zone", ZONE, "--plan")
        self.assertEqual((code, did(cloud, since), cloud.records()), (0, [], old), said)
        for words in ("AND NOTHING WAS SENT", '"Action": "DELETE"', '"Action": "CREATE"', "To put it back afterwards"):
            self.assertIn(words, said)

    def test_switch_refuses_any_record_but_the_one_an_always_on_floor_of_ours_stands_behind(self):
        def other_cname(cloud):
            cloud.zones[ZONE]["records"].append({"Name": NAME + ".", "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": "somewhere.example.net"}]})

        def other_service(cloud):
            cloud.always_on(target="zzzzzzzzzz.eu-west-2.awsapprunner.com", record=False)
            cloud.zones[ZONE]["records"].append({"Name": NAME + ".", "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": RUNNER}]})

        def plain_a(cloud):
            cloud.always_on(record=False)
            cloud.zones[ZONE]["records"].append({"Name": NAME + ".", "Type": "A", "TTL": 300, "ResourceRecords": [{"Value": "192.0.2.1"}]})

        def two(cloud):
            cloud.always_on()
            cloud.zones[ZONE]["records"].append({"Name": NAME + ".", "Type": "TXT", "TTL": 300, "ResourceRecords": [{"Value": '"x"'}]})

        def weighted(cloud):
            cloud.always_on(record=False)
            cloud.zones[ZONE]["records"].append({"Name": NAME + ".", "Type": "CNAME", "TTL": 300, "SetIdentifier": "a", "Weight": 50, "ResourceRecords": [{"Value": RUNNER}]})
        for put, more, why in ((other_cname, (), "and there is no such service in this account and region"), (other_service, (), "which is zzzzzzzzzz.eu-west-2.awsapprunner.com"),
                               (plain_a, (), "That is not the record hosting/aws_floor.py writes"), (two, (), "has 2 records"), (weighted, (), "That is not the record"),
                               (lambda cloud: cloud.always_on(), ("--was", "elsewhere.example.net"), "not elsewhere.example.net as given")):
            cloud = Cloud()
            put(cloud)
            run(cloud, *AT)
            before, since = cloud.records(), len(cloud.did)
            code, said = run(cloud, "switch", "shop", "--zone", ZONE, *more)
            self.assertEqual((code, did(cloud, since), cloud.records()), (2, [], before), why)
            self.assertIn(why, said)
            self.assertIn("Nothing was changed", said)

    def test_a_record_that_changed_after_it_was_looked_at_makes_route53_refuse_the_whole_change(self):
        cloud = Cloud().always_on()
        run(cloud, *AT)

        def meanwhile(zone):                             # somebody changes the record between the look and the change
            next(r for r in zone["records"] if r["Name"] == NAME + ".")["TTL"] = 60
            cloud.before_change = None
        cloud.before_change = meanwhile
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)
        self.assertEqual(code, 2)
        self.assertEqual([r["Type"] for r in cloud.records()], ["CNAME"])      # still the always-on floor's: nothing half done
        self.assertIn("InvalidChangeBatch", said)

    def test_switch_refuses_a_floor_that_is_not_finished_or_not_at_an_address_of_its_own(self):
        cloud = Cloud().function()
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("is at its function URL", said)
        cloud = Cloud().always_on()
        cloud.stops_at = 26                              # stopped before its API may call it
        run(cloud, *AT)
        since = len(cloud.did)
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)
        self.assertEqual((code, did(cloud, since)), (2, []), said)
        self.assertIn("is not finished behind its address yet", said)

    def test_what_can_be_refused_is_asked_before_anything_is_made(self):
        def no_zone(cloud):
            cloud.zones.clear()

        def private(cloud):
            cloud.zones[ZONE]["private"] = True

        def elsewhere(cloud):
            cloud.zones[ZONE]["name"] = "example.org."

        def their_api(cloud):
            cloud.apis["theirs00"] = {"ApiId": "theirs00", "Name": FN, "ProtocolType": "HTTP", "DisableExecuteApiEndpoint": True, "Tags": {}, "integrations": [], "routes": [], "stages": []}

        def open_api(cloud):
            cloud.apis["ours0000"] = {"ApiId": "ours0000", "Name": FN, "ProtocolType": "HTTP", "DisableExecuteApiEndpoint": False, "Tags": {"project": "factory", "floor": "shop"},
                                      "integrations": [], "routes": [], "stages": []}

        def more_routes(cloud):
            cloud.apis["ours0000"] = {"ApiId": "ours0000", "Name": FN, "ProtocolType": "HTTP", "DisableExecuteApiEndpoint": True,
                                      "Tags": {"project": "factory", "floor": "shop", "address": NAME, "zone": ZONE},
                                      "integrations": [{"IntegrationId": "int1", "IntegrationType": "AWS_PROXY", "IntegrationUri": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{FN}", "PayloadFormatVersion": "2.0"}],
                                      "routes": [{"RouteKey": "$default", "Target": "integrations/int1"}, {"RouteKey": "GET /admin", "Target": "integrations/int1"}], "stages": []}

        def their_domain(cloud):
            cloud.domains[NAME] = {"tags": {}, "mappings": [], "config": {"ApiGatewayDomainName": "d-x.execute-api.eu-west-2.amazonaws.com", "HostedZoneId": APIGW_ZONE, "EndpointType": "REGIONAL"}}

        def two_certs(cloud):
            for n in (1, 2):
                cloud.certs[f"arn:aws:acm:{REGION}:{ACCOUNT}:certificate/{n}"] = {"domain": NAME, "tags": [{"Key": "project", "Value": "factory"}, {"Key": "floor", "Value": "shop"}],
                                                                                 "status": "ISSUED", "token": str(n), "asked": 0, "in_use": [], "record": {}}

        def at_its_url(cloud):
            cloud.function()

        def called_by_others(cloud):
            cloud.function(FACTORY_HOSTED=ADDRESS)
            cloud.functions[FN]["url"], cloud.functions[FN]["policy"] = None, ["FunctionURLAllowPublicAccess"]

        def with_a_url(cloud):
            cloud.function(FACTORY_HOSTED=ADDRESS)
            cloud.functions[FN]["policy"] = []

        def elsewhere_floor(cloud):
            cloud.function(FACTORY_HOSTED="https://other.example.com")
        for put, why in ((no_zone, "There is no Route 53 zone"), (private, "is a private one"), (elsewhere, "is not a name in the zone"), (their_api, "an API called factory-floor-shop that this tool did not make"),
                         (open_api, "answers at its own address too"), (more_routes, "route GET /admin"), (their_domain, "API Gateway already has the custom domain floor.example.com"),
                         (two_certs, "2 certificates for floor.example.com carry this floor's tags"), (at_its_url, "its function URL. Nothing was changed"),
                         (called_by_others, "may be called by others than this floor's own API (FunctionURLAllowPublicAccess)"), (with_a_url, "has a function URL"),
                         (elsewhere_floor, "at https://other.example.com, not https://floor.example.com")):
            cloud = Cloud()
            put(cloud)
            before = cloud.state()
            code, said = run(cloud, *AT)
            self.assertEqual((code, cloud.did), (2, []), why)
            self.assertIn(why, said)
            self.assertEqual(cloud.state(), before)

    def test_a_certificate_somebody_else_made_for_the_name_is_neither_used_nor_touched(self):
        cloud = Cloud()
        theirs = f"arn:aws:acm:{REGION}:{ACCOUNT}:certificate/theirs"
        cloud.certs[theirs] = {"domain": NAME, "tags": [], "status": "ISSUED", "token": "t", "asked": 0, "in_use": [], "record": {}}
        code, said = run(cloud, *AT)
        self.assertEqual(code, 0, said)
        self.assertNotEqual(cloud.domains[NAME]["config"]["CertificateArn"], theirs)
        self.assertEqual(len(cloud.certs), 2)

    def test_bad_words_about_the_address_are_refused_before_aws_is_asked_anything(self):
        for more, why in ((("--address", ADDRESS), "--address goes with --zone"), (("--zone", ZONE), "--address is the https address"),
                          (("--address", "http://floor.example.com", "--zone", ZONE), "--address is the https address"),
                          (("--address", "https://floor.example.com/x", "--zone", ZONE), "--address is the https address"),
                          (("--address", f"https://abc.lambda-url.{REGION}.on.aws", "--zone", ZONE), "not one of AWS's"),
                          (("--address", "https://x.execute-api.eu-west-2.amazonaws.com", "--zone", ZONE), "not one of AWS's"),
                          (("--address", ADDRESS, "--zone", "z-lower"), "--address goes with --zone")):
            cloud = Cloud()
            code, said = run(cloud, *CREATE, *more)
            self.assertEqual((code, cloud.asked), (2, []), more)
            self.assertIn(why, said)
        code, said = run(Cloud(), "switch", "shop", "--zone", "nope")
        self.assertIn("--zone is a Route 53 hosted zone id", said)

    def test_create_without_the_address_does_not_give_such_a_floor_a_function_url(self):
        cloud = Cloud()
        run(cloud, *AT)
        before = cloud.state()
        code, said = run(cloud, *CREATE)
        self.assertEqual((code, cloud.state()), (2, before))
        self.assertIn("an address of its own, so give its --address and --zone again", said)

    def test_a_floor_at_an_address_of_its_own_is_updated_as_any_floor_is_with_its_leave_held_to_its_own_address(self):
        cloud = Cloud()
        run(cloud, *AT, "--own-key")
        code, said = run(cloud, "update", "shop", "--shared-key", "--secret", "floor/sign-in", "--version", "0.75.0")
        self.assertEqual(code, 0, said)
        leave = cloud.roles[ROLE]["inline"]["lock-sign-ins"]["Statement"][0]
        self.assertEqual((leave["Resource"], leave["Condition"]), (cloud.keys[SHARED]["Arn"], {"StringEquals": {"kms:EncryptionContext:server": ADDRESS}}))
        self.assertEqual((env_of(cloud)["FACTORY_HOSTED"], env_of(cloud)["FACTORY_SIGN_IN_SECRET_FROM"], cloud.functions[FN]["url"]), (ADDRESS, SECRET, None))

    def test_a_plan_for_an_address_of_its_own_prints_the_very_commands_a_first_run_makes(self):
        said, err = [], io.StringIO()

        def never(*a, **k):
            raise AssertionError("--plan ran a command")
        with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"AWS_REGION": REGION}), mock.patch.object(tool.subprocess, "run", never):
            code = tool.main([*AT, "--plan", "--secret", "floor/sign-in"], tool.Aws(run=never, say=said.append, sleep=never))
        self.assertEqual((code, err.getvalue()), (0, ""))
        planned = [" ".join(line.split()[2:4]) for line in said if re.match(r"\s*\d+\. aws ", line)]
        cloud = Cloud()
        cloud.issue_after = 0
        run(cloud, *AT, "--secret", "floor/sign-in")
        self.assertEqual(planned, [one for one in cloud.asked if one != "configure get"])
        whole = "\n".join(said)
        for needed in ("--disable-execute-api-endpoint", "--payload-format-version 2.0", "--route-key '$default'", '"ThrottlingRateLimit": 5', "--principal apigateway.amazonaws.com",
                       "--source-arn 'arn:aws:execute-api:eu-west-2:000000000000:API-ID/*'", '"EndpointType": "REGIONAL"', '"Action": "CREATE"', "--validation-method DNS",
                       '"kms:EncryptionContext:server": "https://floor.example.com"', "(it would say: The floor shop is at https://floor.example.com/"):
            self.assertIn(needed, whole)
        self.assertNotIn("create-function-url-config", whole)


class TakingAnAddressAway(unittest.TestCase):
    def test_the_name_the_domain_the_api_the_function_the_role_the_certificate_and_its_proof_go_and_what_was_kept_is_left(self):
        cloud = Cloud()
        run(cloud, *AT)
        proof = next(iter(cloud.certs.values()))["record"]["Name"]
        since = len(cloud.did)
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud, since), ["route53 change-resource-record-sets", "apigatewayv2 delete-api-mapping", "apigatewayv2 delete-domain-name", "apigatewayv2 delete-api",
                                             "lambda delete-function", *["iam delete-role-policy"] * 5, "iam delete-role", "route53 change-resource-record-sets", "acm delete-certificate"])
        self.assertEqual((cloud.records(), cloud.records(proof), cloud.apis, cloud.domains, cloud.certs, cloud.functions), ([], [], {}, {}, {}, {}))
        self.assertIn(f"Removed the floor shop: the name {NAME}", said)
        self.assertIn(f"the table {TABLE}", said)

    def test_a_name_that_leads_elsewhere_is_left_and_said(self):
        cloud = Cloud().always_on()
        run(cloud, *AT)
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        self.assertEqual(cloud.records()[0]["ResourceRecords"], [{"Value": RUNNER}])      # the always-on floor's record is not this tool's to take away
        self.assertIn(f"The name {NAME} was left as it is (CNAME {NAME}. {RUNNER}", said)

    def test_a_certificate_acm_has_not_yet_let_go_of_is_left_and_goes_at_the_next_run(self):
        cloud = Cloud()
        run(cloud, *AT)
        cloud.cert_lags = True
        proof = next(iter(cloud.certs.values()))["record"]["Name"]
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, len(cloud.certs), cloud.records(proof), cloud.functions), (0, 1, [], {}), said)
        self.assertIn("was left: ACM has not yet let go of it", said)
        for cert in cloud.certs.values():                # ACM lets go of it
            cert["in_use"] = []
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, cloud.certs, cloud.records(proof)), (0, {}, []), said)
        self.assertIn("Removed what was left of the floor shop" if "what was left" in said else "Removed the floor shop", said)
        self.assertEqual(run(cloud, "delete", "shop")[0], 2)      # and then there is nothing

    def test_the_proof_is_left_when_another_certificate_here_is_for_the_same_name(self):
        cloud = Cloud()
        run(cloud, *AT)
        proof = next(iter(cloud.certs.values()))["record"]
        cloud.certs["arn:aws:acm:eu-west-2:123456789012:certificate/theirs"] = {"domain": NAME, "tags": [], "status": "ISSUED", "token": "t", "asked": 0, "in_use": [], "record": proof}
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, len(cloud.records(proof["Name"]))), (0, 1), said)
        self.assertIn("another certificate here is for the same name", said)

    def test_a_certificate_something_else_uses_is_left_with_its_proof(self):
        cloud = Cloud()
        run(cloud, *AT)
        cert = next(iter(cloud.certs.values()))
        cert["in_use"].append(f"arn:aws:elasticloadbalancing:{REGION}:{ACCOUNT}:loadbalancer/app/somebodys/1")
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, len(cloud.certs), len(cloud.records(cert["record"]["Name"]))), (0, 1, 1), said)
        self.assertIn("ACM says something else uses it (arn:aws:elasticloadbalancing", said)

    def test_cut_short_at_any_step_the_next_run_finishes(self):
        whole = Cloud()
        run(whole, *AT)
        start = len(whole.did)
        run(whole, "delete", "shop")
        for at in range(len(whole.did) - start):
            cloud = Cloud()
            run(cloud, *AT)
            cloud.stops_at = len(cloud.did) + at
            self.assertEqual(run(cloud, "delete", "shop")[0], 2, at)
            code, said = run(cloud, "delete", "shop")
            self.assertEqual(code, 0, f"{at}: {said}")
            self.assertEqual((cloud.functions, cloud.roles, cloud.apis, cloud.domains, cloud.certs, cloud.zones[ZONE]["records"]), ({}, {}, {}, {}, {}, []), at)


class AfterTheReview(unittest.TestCase):
    """The independent review's remarks on #104, each held by a test."""

    def switched(self):
        cloud = Cloud().always_on()
        run(cloud, *AT)
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)
        assert code == 0, said
        return cloud, said

    def test_delete_of_a_floor_switched_to_is_refused_while_an_always_on_floor_still_claims_the_address_and_says_the_put_back_in_full(self):
        cloud, _ = self.switched()
        before, since = cloud.state(), len(cloud.did)
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, did(cloud, since), cloud.state()), (2, [], before), said)      # nothing changed: the name keeps its one record
        for words in ("the always-on floor shop still claims that address", "Put the name back first, in this order", f"python3 hosting/aws_floor.py pause shop",
                      f"python3 hosting/aws_floor.py resume shop", "Then run `delete shop` again"):
            self.assertIn(words, said)
        back = re.search(r"aws route53 change-resource-record-sets --hosted-zone-id (\S+) --change-batch '([^']+)'", said)
        cloud(["aws", "route53", "change-resource-record-sets", "--hosted-zone-id", back.group(1), "--change-batch", back.group(2), "--output", "json"])      # the command, as printed
        self.assertEqual(cloud.records(), [{"Name": NAME + ".", "Type": "CNAME", "TTL": 300, "ResourceRecords": [{"Value": RUNNER}]}])
        code, said = run(cloud, "delete", "shop")        # and now it goes, leaving the always-on floor's record
        self.assertEqual((code, cloud.records()[0]["Type"], cloud.functions), (0, "CNAME", {}), said)

    def test_delete_of_a_floor_switched_to_goes_once_no_always_on_floor_claims_the_address(self):
        cloud, _ = self.switched()
        cloud.services.clear()                           # the always-on floor was taken away (hosting/aws_floor.py delete)
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, cloud.records()), (0, []), said)

    def test_switch_holds_to_the_zone_the_floor_was_made_in(self):
        cloud = Cloud().always_on()
        run(cloud, *AT)
        other = "Z9999999999OTHER"
        cloud.zones[other] = json.loads(json.dumps(cloud.zones[ZONE]))      # another public zone of the same name, with the same CNAME
        since = len(cloud.did)
        code, said = run(cloud, "switch", "shop", "--zone", other)
        self.assertEqual((code, did(cloud, since)), (2, []), said)
        self.assertIn(f"was made with its name in the zone {ZONE}, not {other}", said)

    def test_an_address_at_the_zones_own_name_is_refused_before_anything_is_made(self):
        cloud = Cloud()
        cloud.zones[ZONE]["records"] += [{"Name": "example.com.", "Type": "NS", "TTL": 172800, "ResourceRecords": [{"Value": "ns-1.example.net."}]}]
        code, said = run(cloud, *CREATE, "--address", "https://example.com", "--zone", ZONE)
        self.assertEqual((code, cloud.did), (2, []), said)
        self.assertIn("is the zone's own name (its apex)", said)

    def test_the_leave_and_the_trust_are_read_back_whatever_the_case_of_their_condition_keys(self):
        cloud = Cloud()
        run(cloud, *AT)
        f = cloud.functions[FN]
        for st in f["statements"].values():              # as AWS's own examples write them
            st["Condition"] = {"StringEquals": {"aws:sourceaccount": ACCOUNT}, "ArnLike": {"aws:sourcearn": st["Condition"]["ArnLike"]["AWS:SourceArn"]}}
        cloud.roles[ROLE]["trust"]["Statement"][0]["Condition"] = {"StringEquals": {"AWS:SOURCEACCOUNT": ACCOUNT}}
        code, said = run(cloud, *AT)
        self.assertEqual(code, 0, said)
        self.assertIn(f"The floor shop is at {ADDRESS}/", said)
        cloud.always_on(record=False)
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)
        self.assertIn("leads to the floor shop already", said)

    def test_a_tagged_api_certificate_or_domain_not_as_the_tool_makes_it_is_refused_by_name(self):
        def run_made(cloud):
            run(cloud, *AT)

        def cors(cloud):
            next(iter(cloud.apis.values()))["CorsConfiguration"] = {"AllowOrigins": ["https://evil.example"]}

        def access_log(cloud):
            next(iter(cloud.apis.values()))["stages"][0]["AccessLogSettings"] = {"DestinationArn": "arn:aws:logs:eu-west-2:999999999999:log-group:theirs", "Format": "$context.requestId"}

        def no_throttle(cloud):
            next(iter(cloud.apis.values()))["stages"][0]["DefaultRouteSettings"] = {"ThrottlingRateLimit": 10000.0, "ThrottlingBurstLimit": 5000}

        def mapped(cloud):
            next(iter(cloud.apis.values()))["integrations"][0]["RequestParameters"] = {"overwrite:header.x": "y"}

        def imported(cloud):
            next(iter(cloud.certs.values()))["type"] = "IMPORTED"

        def wider(cloud):
            next(iter(cloud.certs.values()))["names"] = [NAME, "*.example.com"]

        def old_tls(cloud):
            cloud.domains[NAME]["config"]["SecurityPolicy"] = "TLS_1_0"
        for spoil, why in ((cors, "CORS settings"), (access_log, "an access log"), (no_throttle, "with its limit of 5 requests a second"), (mapped, "with mappings or credentials of its own"),
                           (imported, "it was imported (IMPORTED), so somebody else may hold its private key"), (wider, "not exactly floor.example.com"), (old_tls, "TLS_1_0")):
            cloud = Cloud()
            run_made(cloud)
            spoil(cloud)
            before, since = cloud.state(), len(cloud.did)
            code, said = run(cloud, *AT)
            self.assertEqual((code, did(cloud, since)), (2, []), why)
            self.assertIn(why, said)
            self.assertEqual(cloud.state(), before, why)

    def test_delete_of_a_floor_at_its_function_url_needs_no_leave_to_read_api_gateway_or_acm(self):
        cloud = Cloud().function()
        cloud.stops_at = 2                               # cut short with the function gone and the role left
        run(cloud, "delete", "shop")
        self.assertNotIn(FN, cloud.functions)
        cloud.refuses = {"apigatewayv2 get-apis", "acm list-certificates", "apigatewayv2 get-domain-name"}
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, ROLE in cloud.roles), (0, False), said)
        self.assertIn("API Gateway and ACM could not be asked", said)

    def test_a_custom_domain_whose_api_was_deleted_by_hand_is_taken_away_with_its_stale_mapping(self):
        cloud = Cloud()
        run(cloud, *AT)
        cloud.apis.clear()                               # its API deleted by hand; the mapping to it is left
        code, said = run(cloud, "delete", "shop")
        self.assertEqual((code, cloud.domains, cloud.certs), (0, {}, {}), said)

    def test_the_proof_is_said_to_be_checked_in_this_region_only_and_every_kind_of_key_is_asked_for(self):
        cloud = Cloud()
        run(cloud, *AT)
        proof = next(iter(cloud.certs.values()))["record"]
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        self.assertIn(f"no other certificate for that name is in this region ({REGION})", said)
        self.assertIn(f"{proof['Name']} CNAME {proof['Value']}", said)
        asked = [d for d in cloud.asked if d == "acm list-certificates"]
        self.assertTrue(asked)


class WhatAnAddressCosts(unittest.TestCase):
    def test_the_apis_requests_are_counted_at_their_list_price(self):
        cloud = Cloud()
        run(cloud, *AT)
        api = next(iter(cloud.apis))
        cloud.metrics = {("AWS/ApiGateway", "Count"): [2_000_000], ("AWS/Lambda", "Invocations"): [1_000_000]}
        code, said = run(cloud, "cost", "shop", "--days", "30", "--key-month", "0")
        self.assertEqual(code, 0, said)
        self.assertIn(("AWS/ApiGateway", "Count", (f"Name=ApiId,Value={api}", "Name=Stage,Value=$default")), [m[:3] for m in cloud.measured])
        self.assertIn("API Gateway requests (HTTP API)", said)
        self.assertIn("2,000,000   $2.0000", said)
        self.assertIn("A month like these 30 days: $2.20", said)                # $2 for the API's, $0.20 for Lambda's
        code, said = run(cloud, "cost", "shop", "--days", "30", "--key-month", "0", "--per-gateway-request", "0")
        self.assertIn("A month like these 30 days: $0.20", said)
        code, said = run(Cloud().function(), "cost", "shop")
        self.assertNotIn("API Gateway", said)            # a floor at its function URL has no API

    def test_the_price_says_where_it_is_from(self):
        source = (ROOT / "hosting" / "aws_serverless.py").read_text()
        line = source[source.index('"gateway_request"'):source.index("}", source.index('"gateway_request"'))]
        for needed in ("December 2026", "not checked", "aws.amazon.com/api-gateway/pricing"):
            self.assertIn(needed, line)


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


class SetupGuide(unittest.TestCase):
    def test_a_setup_guide_put_on_a_function_by_hand_is_kept_and_sent_back_by_every_change(self):
        cloud = Cloud(images=("0.83.0-lambda",)).function(version="0.83.0", GITHUB_REPOSITORIES="example/shop,example/till", FACTORY_SETUP_GUIDE="https://example.com/setup/")
        self.assertIn("FACTORY_SETUP_GUIDE", tool.SETTINGS)
        for argv in (("--decide", "on"), ("--theme", "control-room")):
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertEqual(env_of(cloud)["FACTORY_SETUP_GUIDE"], "https://example.com/setup/", argv)


class Themes(unittest.TestCase):
    """The floor's own theme on Lambda: one of the settings this tool holds, so every other change sends it back."""
    def test_a_theme_is_set_and_taken_away_in_the_settings_sent_back_whole(self):
        cloud = Cloud(images=("0.83.0-lambda",)).function(version="0.83.0", FACTORY_DECIDE="1", GITHUB_REPOSITORIES="example/shop,example/till")
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--theme", "control-room")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration"]), said)
        self.assertIn("its theme is now control-room", said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_THEME": "control-room"})
        for argv in (("--decide", "off"), ("--repo", "example/shop"), ("--secret", "floor/sign-in"), ("--secret", "none")):
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertEqual(env_of(cloud)["FACTORY_THEME"], "control-room", argv)       # every other change keeps it
        self.assertIn("FACTORY_THEME", tool.SETTINGS)                    # one of the settings the tool holds and sends back
        self.assertEqual(run(cloud, "update", "shop", "--theme", "classic")[0], 0)
        self.assertNotIn("FACTORY_THEME", env_of(cloud))
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--theme", "classic")
        self.assertEqual((code, cloud.did[since:]), (0, []))
        self.assertIn("already so, left alone", said)

    def test_a_theme_is_refused_before_anything_is_touched_when_it_is_unknown_or_the_floor_too_old(self):
        for argv, words in ((("update", "shop", "--theme", "nosuch"), "There is no theme called 'nosuch'."),
                            (("update", "shop", "--theme", "control-room"), "shop would run version 0.74.0, which does not have the theme control-room"),
                            (("update", "--all", "--theme", "control-room", "--version", "0.75.0"), "would run version 0.75.0")):
            cloud = Cloud().function()
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)

    def test_a_floor_is_made_with_its_theme(self):
        made = ("create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", "0.83.0")
        cloud = Cloud(images=("0.83.0-lambda",))
        code, said = run(cloud, *made, "--theme", "control-room")
        self.assertEqual(code, 0, said)
        self.assertEqual(env_of(cloud)["FACTORY_THEME"], "control-room")
        code, said = run(cloud, *made)
        self.assertEqual(code, 0, said)
        self.assertNotIn("--theme", said)                                # none given: nothing to say
        code, said = run(cloud, *made, "--theme", "classic")
        self.assertEqual(code, 0, said)
        self.assertIn("so --theme was not used", said)
        self.assertEqual(env_of(cloud)["FACTORY_THEME"], "control-room")
        cloud = Cloud()
        code, said = run(cloud, *CREATE, "--theme", "control-room")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("does not have the theme control-room: it first came with 0.83.0", said)



class SigningInByItself(unittest.TestCase):
    """`--sign-in-auto on|off` (FACTORY_SIGN_IN_AUTO): only with one click, only from 0.103.0, shown by `list`, and
    held and sent back by every other change, like every setting this tool holds."""

    AUTO_IMAGES = ("0.102.0-lambda", "0.103.0-lambda", "0.104.0-lambda")

    def test_it_is_turned_on_and_off_on_a_floor_that_signs_in_by_one_click(self):
        cloud = Cloud(images=self.AUTO_IMAGES).function(version="0.103.0", FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--sign-in-auto", "on")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration"]), said)
        self.assertIn("it signs people in by itself when they arrive with no sign-in", said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_SIGN_IN_AUTO": "on"})
        self.assertIn("FACTORY_SIGN_IN_AUTO", tool.SETTINGS)
        lines = {line.split()[0]: " ".join(line.split()) for line in run(cloud, "list")[1].splitlines()}
        self.assertTrue(lines["shop"].endswith("(example/shop) signs in by itself"), lines["shop"])
        for argv in (("--decide", "on"), ("--theme", "control-room"), ("--version", "0.104.0"), ("--secret", "floor/next")):
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertEqual(env_of(cloud)["FACTORY_SIGN_IN_AUTO"], "on", argv)      # every other change keeps it
        code, said = run(cloud, "update", "shop", "--sign-in-auto", "off")
        self.assertEqual(code, 0, said)
        self.assertIn("it shows the button to sign in, and begins nothing by itself", said)
        self.assertNotIn("FACTORY_SIGN_IN_AUTO", env_of(cloud))
        self.assertFalse(run(cloud, "list")[1].count("signs in by itself"))
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--sign-in-auto", "off")
        self.assertEqual((code, cloud.did[since:]), (0, []))
        self.assertIn("already so, left alone", said)

    def test_it_is_refused_before_anything_is_touched_without_one_click_too_old_or_for_all(self):
        for setup, argv, words in (
                ({}, ("update", "shop", "--sign-in-auto", "on"), "signs people in with a code, not with one click"),
                ({"FACTORY_SIGN_IN_SECRET_FROM": SECRET}, ("update", "shop", "--sign-in-auto", "on", "--secret", "none"), "signs people in with a code, not with one click"),
                ({"FACTORY_SIGN_IN_SECRET_FROM": SECRET, "FACTORY_SIGN_IN_AUTO": "on"}, ("update", "shop", "--secret", "none"), "Give --sign-in-auto off as well."),
                ({"FACTORY_SIGN_IN_SECRET_FROM": SECRET}, ("update", "shop", "--sign-in-auto", "on", "--version", "0.102.0"), "which does not sign people in by itself: that came with 0.103.0"),
                ({"FACTORY_SIGN_IN_SECRET_FROM": SECRET}, ("update", "--all", "--sign-in-auto", "on"), "Signing people in by itself is turned on or off for floors you name, never for --all.")):
            cloud = Cloud(images=self.AUTO_IMAGES).function(version="0.103.0", **setup)
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)
            self.assertIn("Nothing was changed" if "--all" not in argv else "never for --all", said)
        cloud = Cloud(images=self.AUTO_IMAGES).function(version="0.102.0", FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        code, said = run(cloud, "update", "shop", "--sign-in-auto", "on")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("shop would run version 0.102.0, which does not sign people in by itself", said)
        code, said = run(cloud, "update", "shop", "--secret", "none", "--sign-in-auto", "off")      # off and the secret away together: fine
        self.assertEqual(code, 0, said)

    def test_a_floor_is_made_with_it_and_only_with_its_secret(self):
        made = ("create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", "0.103.0")
        cloud = Cloud(images=self.AUTO_IMAGES)
        code, said = run(cloud, *made, "--secret", "floor/sign-in", "--sign-in-auto", "on")
        self.assertEqual(code, 0, said)
        self.assertEqual(env_of(cloud)["FACTORY_SIGN_IN_AUTO"], "on")
        code, said = run(cloud, *made, "--secret", "floor/sign-in")
        self.assertEqual(code, 0, said)
        self.assertIn("so --sign-in-auto was not used", said)
        self.assertEqual(env_of(cloud)["FACTORY_SIGN_IN_AUTO"], "on")
        for argv, words in (((*made, "--sign-in-auto", "on"), "--sign-in-auto on goes with --secret"),
                            (("create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", "0.102.0", "--secret", "floor/sign-in", "--sign-in-auto", "on"),
                             "which does not sign people in by itself: that came with 0.103.0")):
            cloud = Cloud(images=self.AUTO_IMAGES)
            code, said = run(cloud, *argv)
            self.assertEqual((code, [d for d in cloud.did if not d[1].startswith(ASKING)]), (2, []), argv)
            self.assertIn(words, said)
        cloud = Cloud(images=self.AUTO_IMAGES)
        self.assertEqual(run(cloud, *made, "--secret", "floor/sign-in", "--sign-in-auto", "off")[0], 0)
        self.assertNotIn("FACTORY_SIGN_IN_AUTO", env_of(cloud))


class MeasuringReadings(unittest.TestCase):
    """`update NAME --measure-readings on|off` (FACTORY_MEASURE_READINGS=1, from 0.143.0): for one floor named, never at
    create or for --all; shown by `list`; held and sent back by every other change; and nothing else of the floor's
    settings changed or said."""

    def test_it_is_turned_on_and_off_for_one_floor_and_list_says_so(self):
        cloud = Cloud().function(FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--measure-readings", "on")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration"]), said)
        self.assertIn("it writes a line to its log for each reading, naming the project read: turn it off when you have measured", said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_MEASURE_READINGS": "1"})      # that one setting, and nothing else changed
        for value in before.values():
            if len(value) > 3:
                self.assertNotIn(value, said)                                            # no other setting's value is said
        self.assertIn("FACTORY_MEASURE_READINGS", tool.SETTINGS)                         # so later updates are not refused
        lines = {line.split()[0]: " ".join(line.split()) for line in run(cloud, "list")[1].splitlines()}
        self.assertIn("measuring readings", lines["shop"])
        for argv in (("--decide", "on"), ("--secret", "floor/next")):
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertEqual(env_of(cloud)["FACTORY_MEASURE_READINGS"], "1", argv)      # every other change keeps it
            self.assertNotIn("each reading", said)
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--measure-readings", "off")
        self.assertEqual(code, 0, said)
        self.assertIn("it no longer writes a line for each reading", said)
        self.assertEqual(env_of(cloud), {k: v for k, v in before.items() if k != "FACTORY_MEASURE_READINGS"})
        self.assertNotIn("measuring readings", run(cloud, "list")[1])
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--measure-readings", "off")
        self.assertEqual((code, cloud.did[since:]), (0, []))
        self.assertIn("already so, left alone", said)

    def test_never_for_all_and_never_at_create(self):
        cloud = Cloud().function()
        code, said = run(cloud, "update", "--all", "--measure-readings", "on")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("Measuring readings is turned on or off for floors you name, never for --all.", said)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            run(Cloud(), "create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--measure-readings", "on")


class ToldByGitHub(unittest.TestCase):
    """`update NAME --github-news on|off` and `--check-often on|off` (FACTORY_GITHUB_NEWS, FACTORY_CHECK_OFTEN, from
    0.146.0): for floors named that serve the records, once the table of marks is there; one leave more for the
    floor's role, to read that table alone, given before the setting and taken after it."""

    INBOX = "factory-floor-shop-inbox"

    def cloud(self, version="0.147.0", inbox=True):
        cloud = stored(Cloud(images=("0.145.1-lambda", "0.146.0-lambda", "0.147.0-lambda")), version=version)
        if inbox:
            cloud.tables[self.INBOX] = {"status": ["ACTIVE"], "keys": [{"AttributeName": "name", "KeyType": "HASH"}], "lapses": "until", "tags": []}
        return cloud

    def leaves(self, cloud):
        return cloud.roles[FN + "-lambda"]["inline"]

    def limited(self, cloud, limits={"ThrottlingRateLimit": 20.0, "ThrottlingBurstLimit": 40}, key=tool.VERSION_ROUTE, route=True, target="integrations/int1", **more):
        """The floor at an address of its own, behind its API; with a route for "has it changed?", and its limit, as asked."""
        env_of(cloud)["FACTORY_HOSTED"] = ADDRESS
        cloud.apis["api0001"] = {"ApiId": "api0001", "Name": FN, "ProtocolType": "HTTP", "DisableExecuteApiEndpoint": True, "Tags": tool.front_tags("shop", NAME, ZONE), "integrations": [],
                                 "routes": [{"RouteKey": "$default", "Target": "integrations/int1"}, *([{"RouteKey": key, "Target": target, **more}] if route else [])],
                                 "stages": [{"StageName": "$default", "DefaultRouteSettings": {"ThrottlingRateLimit": 5, "ThrottlingBurstLimit": 25}, "RouteSettings": {key: limits} if limits else {}}]}
        return cloud

    def test_asking_often_is_refused_until_that_question_has_a_limit_of_its_own(self):
        self.assertIn(f'\nVERSION_ROUTE = "{tool.VERSION_ROUTE}"\n', (ROOT / "factory" / "on_lambda.py").read_text(encoding="utf-8"))      # the very route the floor takes
        both, none = ("update", "shop", "--github-news", "on", "--check-often", "on"), "has no limit of its own on shop"
        for cloud, words in ((self.cloud(), "has no API in front of it"), (self.limited(self.cloud(), None, route=False), none), (self.limited(self.cloud(), None), none),
                             (self.limited(self.cloud(), route=False), none), (self.limited(self.cloud(), {"ThrottlingRateLimit": 0, "ThrottlingBurstLimit": 0}), none),
                             (self.limited(self.cloud(), {"DetailedMetricsEnabled": True}), none), (self.limited(self.cloud(), key="POST /api/v1/github/events"), none),
                             (self.limited(self.cloud(), target="integrations/other"), none), (self.limited(self.cloud(), AuthorizationType="AWS_IAM"), none),
                             (self.limited(self.cloud(version="0.146.0")), "that came with 0.147.0")):
            code, said = run(cloud, *both)
            self.assertEqual((code, cloud.did), (2, []), said)
            self.assertIn(words, said)
            self.assertIn("Nothing was changed.", said)
        for argv in (("--check-often", "on"), ("--github-news", "off", "--check-often", "on")):
            cloud = self.limited(self.cloud())
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual((code, cloud.did), (2, []), said)
            self.assertIn("goes with --github-news on", said)

    def refused(self, cloud, *argv, words="open pages would stop updating, whatever --check-often says"):
        since, before = len(cloud.did), dict(env_of(cloud))
        code, said = run(cloud, "update", *argv)
        self.assertEqual((code, cloud.did[since:], env_of(cloud)), (2, [], before), (argv, said))
        self.assertIn(words, said)
        self.assertIn("Nothing was changed.", said)

    def test_no_change_leaves_a_floor_on_a_version_that_shuts_out_its_own_apis_route(self):
        """(the review of 0.147.0) It is the route that counts, not whether pages ask often: AWS sends the question by it."""
        back = ("--version", "0.146.0")
        cloud = self.limited(self.cloud())
        self.assertEqual(run(cloud, "update", "shop", "--github-news", "on", "--check-often", "on")[0], 0)
        for argv in (("shop", *back), ("--all", *back), ("shop", *back, "--check-often", "off"), ("shop", *back, "--github-news", "off"), ("shop", *back, "--decide", "on")):
            self.refused(cloud, *argv)
        self.assertEqual(run(cloud, "update", "shop", "--check-often", "off")[0], 0)      # allowed by itself, and opens no way round
        self.refused(cloud, "shop", *back)
        self.assertEqual(run(cloud, "update", "shop", "--github-news", "off")[0], 0)
        self.refused(cloud, "shop", *back)
        for more in ({"target": "integrations/other"}, {"limits": None}, {"AuthorizationType": "AWS_IAM"}):      # however the route is made
            self.refused(self.limited(self.cloud(), **more), "shop", *back)
        cloud.apis["api0001"]["routes"].pop()                                            # the route gone: back it goes
        self.assertEqual(run(cloud, "update", "shop", *back)[0], 0)
        self.assertEqual(run(self.limited(self.cloud(), key="POST /api/v1/github/events"), "update", "shop", *back)[0], 0)      # (another route is no reason)

    def test_a_floor_already_shut_out_is_said_by_list_and_only_moved_forward(self):
        cloud = self.limited(self.cloud(version="0.146.0"))
        self.assertIn("shop's open pages do not update", run(cloud, "list")[1])
        self.refused(cloud, "shop", "--decide", "on")
        self.refused(cloud, "shop", "--version", "0.145.1")
        code, said = run(cloud, "update", "shop", "--version", "0.147.0")
        self.assertEqual(code, 0, said)
        self.assertNotIn("do not update", run(cloud, "list")[1])
        self.assertNotIn("do not update", run(self.limited(self.cloud(version="0.146.0"), route=False), "list")[1])
        odd = self.limited(self.cloud(version="0.146.0"))
        odd.apis["api0001"]["DisableExecuteApiEndpoint"] = False                         # an API the tool cannot vouch for: `list` still lists
        self.assertEqual(run(odd, "list")[0], 0)

    def test_asking_often_is_turned_off_before_a_floor_goes_back_even_with_the_route_gone(self):
        cloud = self.limited(self.cloud())
        self.assertEqual(run(cloud, "update", "shop", "--github-news", "on", "--check-often", "on")[0], 0)
        cloud.apis["api0001"]["routes"].pop()
        self.refused(cloud, "shop", "--version", "0.146.0", words="Give --check-often off as well.")
        self.assertEqual(run(cloud, "update", "shop", "--version", "0.146.0", "--check-often", "off")[0], 0)

    def test_on_and_off(self):
        cloud = self.limited(self.cloud())
        before, had = dict(env_of(cloud)), set(self.leaves(cloud))
        code, said = run(cloud, "update", "shop", "--github-news", "on")
        self.assertEqual((code, did(cloud)), (0, ["iam put-role-policy", "lambda update-function-configuration"]), said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_GITHUB_NEWS": "dynamodb://" + self.INBOX})
        self.assertEqual(self.leaves(cloud)["read-github-news"]["Statement"],
                         [{"Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{self.INBOX}"}])
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--check-often", "on")
        self.assertEqual((code, did(cloud, since)), (0, ["lambda update-function-configuration"]), said)
        self.assertEqual(env_of(cloud)["FACTORY_CHECK_OFTEN"], "1")
        listed = run(cloud, "list")[1]
        self.assertIn("told by GitHub  checks often", listed)
        self.assertEqual(run(cloud, "update", "shop", "--decide", "on")[0], 0)            # every other change keeps both, and is not refused for the leave
        self.assertEqual((env_of(cloud)["FACTORY_CHECK_OFTEN"], env_of(cloud)["FACTORY_GITHUB_NEWS"]), ("1", "dynamodb://" + self.INBOX))
        self.assertEqual(run(cloud, "update", "shop", "--decide", "off")[0], 0)
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--github-news", "off")                 # asking often goes with it
        self.assertEqual((code, did(cloud, since)), (0, ["lambda update-function-configuration", "iam delete-role-policy"]), said)
        self.assertEqual((env_of(cloud), set(self.leaves(cloud))), (before, had))
        self.assertNotIn("told by GitHub", run(cloud, "list")[1])

    def test_what_would_not_work_is_refused_before_anything_is_changed(self):
        on = ("--github-news", "on")
        for cloud, argv, words in ((self.cloud(inbox=False), ("shop", *on), f"There is no table {self.INBOX} yet"),
                                   (self.cloud(version="0.145.1"), ("shop", *on), "that came with 0.146.0"),
                                   (Cloud(images=("0.146.0-lambda",)).function(version="0.146.0"), ("shop", *on), "only for a floor that serves"),
                                   (self.cloud(), ("--all", *on), "for floors you name, never for --all."),
                                   (self.cloud(), ("--all", "--check-often", "on"), "for floors you name, never for --all.")):
            code, said = run(cloud, "update", *argv)
            self.assertEqual((code, cloud.did), (2, []), (argv, said))
            self.assertIn(words, said)
        self.assertEqual(set(tool.LEAVES) & {tool.NEWS_LEAVE}, set())                     # `create` never gives it



class TheStoredCopy(unittest.TestCase):
    """`update NAME --stored-copy on|off` (FACTORY_COPY, from 0.155.0): its table made, then one leave more, then the setting."""

    COPY = "factory-floor-shop-copy"

    def cloud(self, version="0.155.0"):
        return stored(Cloud(images=("0.151.0-lambda", "0.155.0-lambda")), version=version)

    def test_on_makes_the_table_and_off_leaves_it(self):
        cloud = self.cloud()
        before, had = dict(env_of(cloud)), set(cloud.roles[FN + "-lambda"]["inline"])
        code, said = run(cloud, "update", "shop", "--stored-copy", "on")
        self.assertEqual((code, did(cloud)), (0, ["dynamodb create-table", "dynamodb update-time-to-live", "iam put-role-policy", "lambda update-function-configuration"]), said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_COPY": "dynamodb://" + self.COPY})
        self.assertEqual(cloud.roles[FN + "-lambda"]["inline"][tool.COPY_LEAVE]["Statement"],
                         [{"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{self.COPY}"}])
        self.assertIn("stored copy", run(cloud, "list")[1])
        since = len(cloud.did)
        self.assertEqual((run(cloud, "update", "shop", "--stored-copy", "on")[0], did(cloud, since)), (0, ["iam put-role-policy"]))      # again: nothing made twice
        self.assertEqual(run(cloud, "update", "shop", "--decide", "on")[0], 0)            # every other change keeps it, and is not refused for the leave
        self.assertEqual(run(cloud, "update", "shop", "--decide", "off")[0], 0)
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--stored-copy", "off")
        self.assertEqual((code, did(cloud, since)), (0, ["lambda update-function-configuration", "iam delete-role-policy"]), said)
        self.assertEqual((env_of(cloud), set(cloud.roles[FN + "-lambda"]["inline"])), (before, had))
        self.assertIn(self.COPY, cloud.tables)
        self.assertIn(tool.COPY_LASTS, said)

    def test_how_long_is_what_the_floor_keeps_it_for(self):
        from factory import fields                       # noqa: PLC0415
        self.assertEqual((fields.ALONE, fields.DAYS), (14, 365))
        self.assertIn("14 days, or twelve months where its account was on the feed's list", tool.COPY_LASTS)
        cloud = self.cloud()
        run(cloud, "update", "shop", "--stored-copy", "on")
        self.assertIn(tool.COPY_LASTS, run(cloud, "delete", "shop")[1])

    def test_what_would_not_work_is_refused_before_anything_is_changed(self):
        on, theirs = ("--stored-copy", "on"), self.cloud()
        theirs.tables[self.COPY] = {"status": ["ACTIVE"], "keys": [{"AttributeName": "name", "KeyType": "HASH"}], "lapses": "until", "tags": []}
        for cloud, argv, words in ((self.cloud("0.151.0"), ("shop", *on), "that came with 0.155.0"), (theirs, ("shop", *on), "this tool did not make"),
                                   (Cloud(images=("0.155.0-lambda",)).function(version="0.155.0"), ("shop", *on), "only for a floor that serves"),
                                   (self.cloud(), ("--all", *on), "for floors you name, never for --all.")):
            code, said = run(cloud, "update", *argv)
            self.assertEqual((code, cloud.did), (2, []), (argv, said))
            self.assertIn(words, said)
        self.assertNotIn(tool.COPY_LEAVE, tool.LEAVES)   # `create` never gives it

    def test_back_on_a_list_it_goes(self):
        cloud = self.cloud()
        self.assertEqual(run(cloud, "update", "shop", "--stored-copy", "on")[0], 0)
        code, said = run(cloud, "update", "shop", "--projects", "list", "--repo", "example/shop")
        self.assertEqual(code, 0, said)
        self.assertNotIn("FACTORY_COPY", env_of(cloud))
        self.assertNotIn(tool.COPY_LEAVE, cloud.roles[FN + "-lambda"]["inline"])


class TheFeed(unittest.TestCase):
    """`update NAME --feed off|shadow --receiver FUNCTION` (FACTORY_FEED): the table and two leaves, the floor, and the
    receiver last. The receiver's image and its two copies are for a person, by the commands printed."""

    TABLE, FUNCTION, LEAVE = "factory-floor-shop-feed", "deliveries", ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"]
    ON = ("shop", "--feed", "shadow", "--receiver", "deliveries", "--feed-installations", "7001,7002", "--feed-accounts", "9001")
    OFF = ("shop", "--feed", "off", "--receiver", "deliveries")

    def cloud(self, version=tool.FEED_SINCE, receiver=tool.RECEIVER_SINCE, copies=2, seconds=60, copy=True, **more):
        cloud = stored(Cloud(images=("0.155.0-lambda", tool.FEED_SINCE + "-lambda")), version=version, **({"FACTORY_COPY": "dynamodb://factory-floor-shop-copy"} if copy else {}))
        env = {"FACTORY_HOSTED": env_of(cloud)["FACTORY_HOSTED"], "FACTORY_STORE": "dynamodb://factory-floor-shop", "FACTORY_GITHUB_NEWS": "dynamodb://factory-floor-shop-inbox", "FACTORY_GITHUB_APP": "42",
               "FACTORY_GITHUB_INSTALLATIONS": "7001", "FACTORY_GITHUB_SECRET_FROM": "factory-floor-shop/github-webhook", **more}
        cloud.functions[self.FUNCTION] = {"Configuration": {"FunctionName": self.FUNCTION, "PackageType": "Image", "State": "Active", "LastUpdateStatus": "Successful", "Role": f"arn:aws:iam::{ACCOUNT}:role/deliveries-role", "Timeout": seconds,
                                                            "Environment": {"Variables": {k: v for k, v in env.items() if v is not None}}},
                                          "Code": {"ImageUri": f"{ACCOUNT}.dkr.ecr.{REGION}.amazonaws.com/factory-app:{receiver}-lambda"}, "Tags": {}, **({"Concurrency": {"ReservedConcurrentExecutions": copies}} if copies else {})}
        cloud.roles["deliveries-role"] = {"trust": TRUST, "inline": {"read-secret": {}}, "attached": []}
        return cloud

    def test_on_and_off(self):
        cloud = self.cloud()
        before, theirs, had = dict(env_of(cloud)), dict(env_of(cloud, self.FUNCTION)), set(cloud.roles[FN + "-lambda"]["inline"])
        code, said = run(cloud, "update", *self.ON)
        self.assertEqual((code, did(cloud)), (0, ["dynamodb create-table", "dynamodb update-time-to-live", "iam put-role-policy", "iam put-role-policy", "iam put-role-policy", "lambda update-function-configuration",
                                                  "lambda update-function-configuration"]), said)
        self.assertEqual([flag(one, "--function-name") for one in cloud.did[-2:]], [FN, self.FUNCTION])      # the floor, and then the receiver
        self.assertEqual(env_of(cloud), {**before, "FACTORY_FEED": "shadow", "FACTORY_GITHUB_FEED": "dynamodb://" + self.TABLE, "FACTORY_FEED_ACCOUNTS": "9001"})
        self.assertEqual(env_of(cloud, self.FUNCTION), {**theirs, "FACTORY_FEED": "shadow", "FACTORY_GITHUB_FEED": "dynamodb://" + self.TABLE, "FACTORY_FEED_INSTALLATIONS": "7001,7002", "FACTORY_FEED_ACCOUNTS": "9001",
                                                        "FACTORY_COPY": env_of(cloud)["FACTORY_COPY"]})
        # On the stored copies the receiver may delete, and nothing else, nor be told what was there; and it is no leave of the floor's.
        self.assertEqual(cloud.roles["deliveries-role"]["inline"][tool.FORGET_LEAVE], {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "dynamodb:BatchWriteItem",
            "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/factory-floor-shop-copy", "Condition": {"ForAllValues:StringEquals": {"dynamodb:Attributes": ["name"]}, "Null": {"dynamodb:Attributes": "false"},
                          "StringEqualsIfExists": {"dynamodb:ReturnConsumedCapacity": "NONE"}}}]})      # (why not DeleteItem: `forget_leave`)
        self.assertEqual({name for name, said_ in cloud.roles["deliveries-role"]["inline"].items() if "-copy" in json.dumps(said_)}, {tool.FORGET_LEAVE})
        self.assertNotIn(tool.FORGET_LEAVE, cloud.roles[FN + "-lambda"]["inline"])
        for role in (FN + "-lambda", "deliveries-role"):
            self.assertEqual(cloud.roles[role]["inline"][tool.FEED_LEAVE]["Statement"], [{"Effect": "Allow", "Action": self.LEAVE, "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{self.TABLE}"}])
        self.assertIn("feed in shadow", run(cloud, "list")[1])
        for one in ("7001", "9001", "github-webhook"):   # a setting's value is not said
            self.assertNotIn(one, said)
        since = len(cloud.did)
        self.assertEqual((run(cloud, "update", *self.ON)[0], did(cloud, since)), (0, ["iam put-role-policy"] * 3))
        self.assertEqual(run(cloud, "update", "shop", "--decide", "on")[0], 0)            # any other change keeps it
        self.assertEqual(run(cloud, "update", "shop", "--decide", "off")[0], 0)
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--stored-copy", "off")
        self.assertEqual((code, did(cloud, since)), (2, []), said)
        code, said = run(cloud, "update", *self.OFF)
        self.assertEqual((code, did(cloud, since)), (0, ["lambda update-function-configuration", "lambda update-function-configuration", "iam delete-role-policy"]), said)
        self.assertEqual(flag(cloud.did[since], "--function-name"), self.FUNCTION)      # the receiver first
        self.assertEqual((env_of(cloud), set(cloud.roles[FN + "-lambda"]["inline"])), (before, had))
        self.assertEqual((env_of(cloud, self.FUNCTION)["FACTORY_FEED"], env_of(cloud, self.FUNCTION)["FACTORY_GITHUB_FEED"]), ("off", "dynamodb://" + self.TABLE))      # what is taken away still goes from it
        self.assertTrue({tool.FEED_LEAVE, tool.FORGET_LEAVE} <= set(cloud.roles["deliveries-role"]["inline"]))
        self.assertEqual(env_of(cloud, self.FUNCTION)["FACTORY_COPY"], "dynamodb://factory-floor-shop-copy")
        self.assertIn(f"THE TABLE {self.TABLE} IS LEFT", said)
        self.assertIn("twelve months", said)
        self.assertEqual(run(self.cloud(), "update", *self.OFF)[0], 0)      # never on: nothing to do

    def test_what_would_not_work_is_refused_before_anything_is_changed(self):
        on = self.ON
        swapped = lambda name, value: tuple(value if on[max(0, n - 1)] == name else one for n, one in enumerate(on))      # noqa: E731
        for cloud, argv, words in ((self.cloud(seconds=10), on, "--function-name deliveries --timeout 60"), (self.cloud(copies=None), on, "--reserved-concurrent-executions 2"), (self.cloud(copies=5), on, "held to 5 copies"), (self.cloud(receiver="0.155.0"), on, "aws lambda update-function-code --function-name deliveries"), (self.cloud(receiver="0.159.2"), on, "does not delete the stored copy"),
                                   (self.cloud(version="0.155.0"), on, f"that came with {tool.FEED_SINCE}"), (self.cloud(version="0.159.0"), on, "takes no list of the feed's accounts"), (self.cloud(copy=False), on, "keeps no stored copy"), (self.cloud(SOMETHING="x-value"), on, "(SOMETHING)"),
                                   (self.cloud(FACTORY_HOSTED="https://other.example"), on, "is not the function"), (self.cloud(FACTORY_GITHUB_NEWS="dynamodb://other"), on, "is not the function"),
                                   (self.cloud(), swapped("--receiver", "nobody"), "There is no function nobody"), (self.cloud(), swapped("--receiver", FN), "is not the function"),
                                   (self.cloud(), on[:3], "goes with --receiver"), (self.cloud(), on[:5], "goes with --feed-installations"), (self.cloud(), swapped("--feed-accounts", "all"), "GitHub's numbers"),
                                   (self.cloud(), swapped("--feed-installations", ""), "GitHub's numbers"), (self.cloud(), on[:-2], "goes with --feed-installations"), (self.cloud(), (*on[:5], *on[7:]), "goes with --feed-installations"), (self.cloud(), (*self.OFF, "--feed-accounts", "9001"), "without them"),
                                   (self.cloud(), ("--all", *on[1:]), "never for --all")):
            code, said = run(cloud, "update", *argv)
            self.assertEqual((code, cloud.did), (2, []), (argv, said))
            self.assertIn(words, said)
            self.assertNotIn("x-value", said)
        self.assertNotIn(tool.FEED_LEAVE, tool.LEAVES)
        self.assertRaises(SystemExit, run, self.cloud(), "update", *swapped("--feed", "on"))

    def test_the_reader_is_named_to_the_floor_and_the_receiver_and_taken_away(self):
        """`update NAME --reader FUNCTION|off [--receiver FUNCTION]`: a setting on each, no leave, and nothing else of either changed."""
        since, name = tool.READER_SINCE, FN + "-reader"
        made = lambda version=since, receiver=since, news=True: (cloud := self.cloud(version=version, receiver=receiver), news and env_of(cloud).update(FACTORY_GITHUB_NEWS="dynamodb://factory-floor-shop-inbox"))[0]      # noqa: E731
        cloud = made()
        floors, theirs = dict(env_of(cloud)), dict(env_of(cloud, self.FUNCTION))
        self.assertEqual(run(cloud, "update", "shop", "--reader", name)[0], 0)
        self.assertEqual((env_of(cloud), env_of(cloud, self.FUNCTION)), ({**floors, "FACTORY_READER": name}, theirs))
        self.assertEqual(run(cloud, "update", "shop", "--reader", name, "--receiver", self.FUNCTION)[0], 0)      # the floor has it: the receiver is told all the same
        self.assertEqual((env_of(cloud), env_of(cloud, self.FUNCTION)), ({**floors, "FACTORY_READER": name}, {**theirs, "FACTORY_READER": name}))
        self.assertEqual(run(cloud, "update", "shop", "--decide", "off")[0], 0)                                  # (and a later update is not refused, and keeps it)
        self.assertEqual(env_of(cloud)["FACTORY_READER"], name)
        self.assertEqual(run(cloud, "update", "shop", "--reader", "off", "--receiver", self.FUNCTION)[0], 0)
        self.assertEqual((env_of(cloud).get("FACTORY_READER"), env_of(cloud, self.FUNCTION)), (None, theirs))
        self.assertEqual(set(did(cloud)), {"lambda update-function-configuration"})
        both = made()
        self.assertEqual(run(both, "update", "shop", "--reader", name, "--receiver", self.FUNCTION)[0], 0)
        self.assertEqual([env_of(both, fn).get("FACTORY_READER") for fn in (FN, self.FUNCTION)], [name] * 2)
        for cloud, argv, words in ((made(), ("shop", "--reader", "x-example-reads"), "is called " + name), (made(), ("shop", "--reader", ""), "goes with the reader's name"), (made(news=False), ("shop", "--reader", name), "told by GitHub first"),
                                   (made(version=tool.FEED_SINCE), ("shop", "--reader", name), "knows no reader"), (made(receiver=tool.FEED_SINCE), ("shop", "--reader", name, "--receiver", self.FUNCTION), "knows no reader"),
                                   (made(), ("shop", "--reader", name, "--receiver", "nobody"), "There is no function nobody"), (made(), (*self.OFF, "--reader", name), "not with --feed"), (made(), ("--all", "--reader", name), "for one floor")):
            code, said = run(cloud, "update", *argv)
            self.assertEqual((code, cloud.did), (2, []), (argv, said))
            self.assertIn(words, said)

    def test_the_lists_are_changed_and_a_floor_is_never_left_unable_to_start(self):
        cloud = self.cloud()
        cloud.images.add("0.159.0-lambda")
        self.assertEqual(run(cloud, "update", *self.ON)[0], 0)
        code, said = run(cloud, "update", *self.ON[:-1], "9002,9003")
        self.assertEqual((code, env_of(cloud)["FACTORY_FEED_ACCOUNTS"], env_of(cloud, self.FUNCTION)["FACTORY_FEED_ACCOUNTS"]), (0, "9002,9003", "9002,9003"), said)
        self.assertIn("the 2 accounts listed alone", said)
        self.assertNotIn("9002", said)
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--version", "0.159.0")
        self.assertEqual((code, did(cloud, since)), (2, []), said)
        self.assertIn("takes no list of its accounts", said)
        env_of(cloud).update({"FACTORY_SIGN_UPS": "closed"})      # as 0.159.0 left one
        del env_of(cloud)["FACTORY_FEED_ACCOUNTS"]
        code, said = run(cloud, "update", "shop", "--decide", "on")
        self.assertEqual((code, did(cloud, since)), (2, []), said)
        self.assertIn("has no list of its accounts", said)
        self.assertEqual(run(cloud, "update", *self.ON)[0], 0)
        self.assertEqual((env_of(cloud).get("FACTORY_SIGN_UPS"), env_of(cloud)["FACTORY_FEED_ACCOUNTS"]), (None, "9001"))

    def test_the_two_know_the_same_settings(self):
        text = (ROOT / "factory" / "github_events.py").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r"^    (FACTORY_[A-Z_]+) ", text, re.M)), set(tool.RECEIVER_SETTINGS))

    def test_back_on_a_list_and_taken_away_what_is_left_is_said(self):
        cloud = self.cloud()
        run(cloud, "update", *self.ON)
        code, said = run(cloud, "update", "shop", "--projects", "list", "--repo", "example/shop")
        self.assertEqual(code, 0, said)
        self.assertFalse({"FACTORY_FEED", "FACTORY_GITHUB_FEED", "FACTORY_FEED_ACCOUNTS", "FACTORY_COPY"} & set(env_of(cloud)))
        self.assertNotIn(tool.FEED_LEAVE, cloud.roles[FN + "-lambda"]["inline"])
        for words in ("STILL KEEPS THEM", f"delete-table --table-name {self.TABLE}", "delete-table --table-name factory-floor-shop-copy", "twelve months"):
            self.assertIn(words, said)
        cloud = self.cloud()
        run(cloud, "update", *self.ON)
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        for words in (f"delete-table --table-name {self.TABLE}", "delete-table --table-name factory-floor-shop-copy", "twelve months"):
            self.assertIn(words, said)
        self.assertIn(tool.COPY_LASTS, said)


class AskingForRoles(unittest.TestCase):
    """`update NAME --roles on --service SERVICE | --roles off` (FACTORY_ROLES, from 0.154.0): never a name taken on
    trust, one leave more for the floor's role, given before the setting and taken after it."""

    SERVICE, OFFICE = "example-service", "example-service-roles"
    ON, OFF = ("update", "shop", "--roles", "on", "--service", SERVICE), ("update", "shop", "--roles", "off")

    def cloud(self, version="0.154.0"):
        cloud = stored(Cloud(images=("0.150.0-lambda", "0.151.0-lambda", "0.154.0-lambda")), version=version)
        for name, env in ((self.SERVICE, {"OWN_STORE": "dynamodb://" + self.SERVICE, "FLOOR_STORE": "dynamodb://" + TABLE, "MADE_UP": "never-said"}), (self.OFFICE, {"OWN_STORE": "dynamodb://" + self.SERVICE})):
            cloud.functions[name] = {"Configuration": {"PackageType": "Image", "Environment": {"Variables": env}}, "url": None, "policy": []}
        cloud.functions[self.OFFICE].update(policy=["Asks"], statements={"Asks": {
            "Sid": "Asks", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:role/{ROLE}"}, "Action": "lambda:InvokeFunction", "Resource": f"arn:aws:lambda:{REGION}:{ACCOUNT}:function:{self.OFFICE}"}})
        cloud.tables[self.SERVICE] = {"status": ["ACTIVE"], "keys": [{"AttributeName": "name", "KeyType": "HASH"}], "lapses": "until", "tags": []}
        return cloud

    def refused(self, cloud, *argv, words):
        env, inline = dict(env_of(cloud)), dict(cloud.roles[ROLE]["inline"])
        since = len(cloud.did)
        code, said = run(cloud, *argv)
        self.assertEqual((code, did(cloud, since), env_of(cloud), cloud.roles[ROLE]["inline"]), (2, [], env, inline), said)
        self.assertIn(words, said)
        self.assertNotIn("never-said", said)

    def test_on_kept_and_off(self):
        cloud = self.cloud()
        before, had = dict(env_of(cloud)), dict(cloud.roles[ROLE]["inline"])
        code, said = run(cloud, *self.ON)
        self.assertEqual((code, did(cloud)), (0, ["iam put-role-policy", "lambda update-function-configuration"]), said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_ROLES": self.OFFICE})
        self.assertEqual(cloud.roles[ROLE]["inline"], {**had, "read-role-marks": {"Version": "2012-10-17", "Statement": [
            {"Sid": "ReadRoleMarks", "Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{self.SERVICE}",
             "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["signup|roleson/*"]}, "Null": {"dynamodb:LeadingKeys": "false"}}}]}})                    # and no leave of its own to call the function
        self.assertIn(f"asks {self.OFFICE} what role", said)
        self.assertIn("asks " + self.OFFICE, run(cloud, "list")[1])
        self.assertEqual(run(cloud, "update", "shop", "--decide", "on", "--version", "0.151.0")[0], 0)      # every other change keeps it
        self.assertEqual(env_of(cloud)["FACTORY_ROLES"], self.OFFICE)
        self.assertEqual(run(cloud, "update", "shop", "--decide", "off")[0], 0)
        del cloud.functions[self.OFFICE], cloud.functions[self.SERVICE], cloud.tables[self.SERVICE]      # off needs nothing of the service
        since = len(cloud.did)
        code, said = run(cloud, *self.OFF)
        self.assertEqual((code, did(cloud, since)), (0, ["lambda update-function-configuration", "iam delete-role-policy"]), said)
        self.assertEqual((env_of(cloud), cloud.roles[ROLE]["inline"]), (before, had))
        self.assertNotIn(self.OFFICE, run(cloud, "list")[1])
        self.assertEqual(run(cloud, *self.OFF)[0], 0)

    def test_stopped_between_the_two_it_is_finished_or_undone(self):
        for then, argv in ((self.OFFICE, self.ON), (None, self.OFF)):
            cloud = self.cloud()
            cloud.stops_at = 1
            self.assertEqual(run(cloud, *self.ON)[0], 2)
            self.assertNotIn("FACTORY_ROLES", env_of(cloud))
            self.assertEqual(run(cloud, *argv)[0], 0)
            self.assertEqual((env_of(cloud).get("FACTORY_ROLES"), "read-role-marks" in cloud.roles[ROLE]["inline"]), (then, then is not None))

    def test_no_name_is_taken_on_trust(self):
        """The review of 0.151.0: a wrong name would read as "off" for everybody. Each thing it is held to, taken away in turn."""
        def of(cloud, name):
            return cloud.functions[name]["Configuration"]["Environment"]["Variables"]
        for words, change in (("no function example-service here", lambda c: c.functions.pop(self.SERVICE)), ("no function example-service-roles here", lambda c: c.functions.pop(self.OFFICE)),
                              ("not an account service that adds projects to shop", lambda c: of(c, self.SERVICE).update(FLOOR_STORE="dynamodb://factory-floor-till")),
                              ("not an account service that adds projects to shop", lambda c: of(c, self.SERVICE).update(OWN_STORE="dynamodb://another")),
                              ("not an account service that adds projects to shop", lambda c: of(c, self.SERVICE).clear()),
                              ("does not read example-service's own table", lambda c: of(c, self.OFFICE).update(OWN_STORE="dynamodb://another")),
                              ("does not read example-service's own table", lambda c: of(c, self.OFFICE).clear()),
                              ("table is not there", lambda c: c.tables.pop(self.SERVICE)), ("table is not there", lambda c: c.tables[self.SERVICE].update(status=["CREATING"])),
                              ("does not let shop's role", lambda c: c.functions[self.OFFICE].update(policy=[])),
                              ("does not let shop's role", lambda c: c.functions[self.OFFICE].update(policy=["Asks", "Other"]))):
            cloud = self.cloud()
            change(cloud)
            with self.subTest(words=words):
                self.refused(cloud, *self.ON, words=words)
        for wrong in ({"Principal": "*"}, {"Principal": {"AWS": f"arn:aws:iam::{ACCOUNT}:role/factory-floor-till-lambda"}}, {"Principal": {"AWS": [f"arn:aws:iam::{ACCOUNT}:role/{ROLE}"]}}, {"Condition": {}},
                      {"Action": "lambda:*"}, {"Effect": "Deny"}, {"Resource": "*"}):
            cloud = self.cloud()
            cloud.functions[self.OFFICE]["statements"]["Asks"].update(wrong)
            self.refused(cloud, *self.ON, words="does not let shop's role, and nothing else, call it")

    def test_what_else_would_not_work_is_refused(self):
        self.refused(self.cloud(version="0.150.0"), *self.ON, words="came with 0.151.0")
        given = self.cloud()
        given.function(version="0.154.0")
        self.refused(given, *self.ON, words="only for a floor that serves")
        self.refused(self.cloud(), "update", "--all", "--roles", "off", words="never for --all")
        for argv in (("update", "shop", "--roles", "on"), (*self.OFF, "--service", self.SERVICE), ("update", "shop", "--decide", "on", "--service", self.SERVICE), ("update", "shop", "--roles", "on", "--service", "a b"),
                     ("update", "shop", "--roles", "on", "--service", "")):
            self.refused(self.cloud(), *argv, words="--roles on goes with --service NAME")
        on = self.cloud()
        self.assertEqual(run(on, *self.ON)[0], 0)
        self.refused(on, "update", "shop", "--version", "0.150.0", words="Give --roles off as well")
        self.assertEqual(run(on, "update", "shop", "--version", "0.150.0", "--roles", "off")[0], 0)

    def test_the_floor_must_run_with_the_role_this_tool_makes(self):
        for argv in (self.ON, self.OFF):
            other = self.cloud()
            other.functions[FN]["Configuration"]["Role"] = f"arn:aws:iam::{ACCOUNT}:role/another"
            self.refused(other, *argv, words="does not run with the role this tool makes")
            gone = self.cloud()
            with mock.patch.object(tool, "role_there", return_value=None):
                self.refused(gone, *argv, words="does not run with the role this tool makes")
            wide = self.cloud()
            wide.roles[ROLE]["inline"]["something-else"] = {}
            self.refused(wide, *argv, words="that allows other things")

    def test_back_on_a_list_it_goes_too_with_its_leave(self):
        cloud = self.cloud()
        self.assertEqual(run(cloud, *self.ON)[0], 0)
        code, said = run(cloud, "update", "shop", "--projects", "list", "--repo", "example/shop")
        self.assertEqual(code, 0, said)
        self.assertNotIn("FACTORY_ROLES", env_of(cloud))
        self.assertNotIn("read-role-marks", cloud.roles[ROLE]["inline"])
        self.assertIn("loses FACTORY_ROLES", said)

    def test_it_is_the_apps_own_rule(self):
        from factory import roles
        self.assertEqual(roles.FUNCTION.pattern, f"({tool.SERVICE.pattern})-roles")
        self.assertEqual((roles.table_of(self.OFFICE), tool.MARKS), (self.SERVICE, roles.SPACE + "|roleson/"))
        self.assertEqual(set(tool.LEAVES) & {tool.ROLES_LEAVE}, set())                    # `create` never gives it


class KeepingAiKeys(unittest.TestCase):
    """`update NAME --ai-keys KEY | off` (FACTORY_AI_KEYS, from 0.160.31): a key a person made for this alone, and leave to use it in this floor's own name."""

    ALIAS = "alias/made-up-ai-keys"
    ON, OFF = ("update", "shop", "--ai-keys", ALIAS), ("update", "shop", "--ai-keys", "off")

    def cloud(self, version="0.160.31"):
        cloud = stored(Cloud(), version=version)
        meta = key_meta(90)
        cloud.made_keys[meta["KeyId"]] = cloud.keys[self.ALIAS] = meta
        return cloud

    def test_on_and_off(self):
        cloud = self.cloud()
        before, had, arn = dict(env_of(cloud)), dict(cloud.roles[ROLE]["inline"]), cloud.keys[self.ALIAS]["Arn"]
        code, said = run(cloud, *self.ON)
        self.assertEqual((code, did(cloud)), (0, ["iam put-role-policy", "lambda update-function-configuration"]), said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_AI_KEYS": arn})
        self.assertEqual(cloud.roles[ROLE]["inline"], {**had, "lock-ai-keys": tool.floor.key_leave(arn, before["FACTORY_HOSTED"])})
        self.assertIn("AI keys", run(cloud, "list")[1])
        since = len(cloud.did)
        code, said = run(cloud, *self.OFF)
        self.assertEqual((code, did(cloud, since)), (0, ["lambda update-function-configuration", "iam delete-role-policy"]), said)
        self.assertEqual((env_of(cloud), cloud.roles[ROLE]["inline"]), (before, had))

    def test_what_would_not_do_is_refused_before_anything_is_changed(self):
        def sign_ins(cloud):
            cloud.keys[self.ALIAS] = next(k for k in cloud.made_keys.values() if k["Arn"] == env_of(cloud)["FACTORY_SESSIONS_KEY"])
        for words, change in (("no key called", lambda c: c.keys.pop(self.ALIAS)), ("is not a key for this", lambda c: c.keys[self.ALIAS].update(KeyState="Disabled")), ("sign-ins are locked with", sign_ins),
                              ("is open to others", lambda c: setattr(c, "key_grants", {c.keys[self.ALIAS]["Arn"]: [{"GrantId": "g"}]}))):
            cloud = self.cloud()
            change(cloud)
            code, said = run(cloud, *self.ON)
            self.assertEqual((code, did(cloud)), (2, []), said)
            self.assertIn(words, said)
        for cloud, argv, words in ((self.cloud(version="0.160.29"), self.ON, "came with 0.160.31"), (self.cloud(), ("update", "--all", "--ai-keys", "off"), "never for --all"), (self.cloud(), ("update", "shop", "--ai-keys", "a b"), "--ai-keys takes")):
            code, said = run(cloud, *argv)
            self.assertEqual((code, did(cloud)), (2, []), said)
            self.assertIn(words, said)


class LettingAgentsIn(unittest.TestCase):
    """`update NAME --agent-routes`, then `--agents on|off` (FACTORY_AGENTS: docs/YOUR_AGENTS.md): two routes of their own,
    whose limits a person gives by hand, and nothing on until all of it is there."""

    ON, OFF, ROUTES = ("update", "shop", "--agents", "on"), ("update", "shop", "--agents", "off"), ("update", "shop", "--agent-routes")
    AGAIN = ("create", "shop", "--projects", "store", "--client-id", "Iv23abcdefgh", "--version", "0.160.0", "--address", ADDRESS, "--zone", ZONE)
    OTHER = "POST /api/v1/github/events"

    def setUp(self):
        self.really = tool.AGENTS_SINCE
        patch = mock.patch.object(tool, "AGENTS_SINCE", "0.160.0")
        patch.start()
        self.addCleanup(patch.stop)

    def cloud(self, *more):
        """A finished floor of the records' kind at an address of its own, signing in by one click."""
        cloud = Cloud(images=("0.159.0-lambda", "0.160.0-lambda", "0.161.0-lambda"))
        code, said = run(cloud, *self.AGAIN, "--secret", "floor/sign-in", *more)
        self.assertEqual(code, 0, said)
        return cloud

    def api(self, cloud):
        return next(iter(cloud.apis.values()))

    def by_hand(self, cloud, said):
        """The command the tool printed, run as a person would: AWS then has exactly the limits it was given, and no other."""
        (line,) = [one.strip() for one in said.splitlines() if one.strip().startswith("aws apigatewayv2 update-stage")]
        words = shlex.split(line)
        self.assertEqual(words[:7], ["aws", "apigatewayv2", "update-stage", "--api-id", self.api(cloud)["ApiId"], "--stage-name", "$default"])
        self.assertEqual((words[7], len(words)), ("--route-settings", 9))
        self.api(cloud)["stages"][0]["RouteSettings"] = json.loads(words[8])
        return json.loads(words[8])

    def ready(self):
        cloud = self.cloud()
        code, said = run(cloud, *self.ROUTES)
        self.assertEqual(code, 0, said)
        self.by_hand(cloud, said)
        return cloud

    def refused(self, cloud, *argv, words):
        since, before = len(cloud.did), cloud.state()
        code, said = run(cloud, *argv)
        self.assertEqual((code, did(cloud, since), cloud.state()), (2, [], before), said)
        self.assertIn(words, said)
        self.assertIn("othing was", said)

    def test_the_routes_then_their_limits_by_hand_then_on_and_off(self):
        cloud = self.cloud()
        before, since, target = dict(env_of(cloud)), len(cloud.did), self.api(cloud)["routes"][0]["Target"]
        self.refused(cloud, *self.ON, words="has no route `POST /mcp` and no route `GET /agent/{proxy+}`")
        code, said = run(cloud, *self.ROUTES)
        self.assertEqual((code, did(cloud, since)), (0, ["apigatewayv2 create-route"] * 2), said)
        self.assertEqual([(r["RouteKey"], r["Target"], r["AuthorizationType"]) for r in self.api(cloud)["routes"]], [(key, target, "NONE") for key in ("$default", "POST /mcp", "GET /agent/{proxy+}")])
        self.assertEqual(env_of(cloud), before)
        self.assertIn("may drop the limits of routes it is not given", said)
        self.refused(cloud, *self.ON, words="no limits of their own on shop")
        limits = self.by_hand(cloud, said)
        self.assertEqual(limits, {"POST /mcp": {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 5}, "GET /agent/{proxy+}": {"ThrottlingRateLimit": 1, "ThrottlingBurstLimit": 3}})
        with open(os.path.join(ROOT, "docs", "YOUR_AGENTS.md"), encoding="utf-8") as guide:
            self.assertIn("--route-settings '" + json.dumps(limits) + "'", guide.read())
        since = len(cloud.did)
        code, said = run(cloud, *self.ROUTES)            # all there: nothing more to make, and it says what is next
        self.assertEqual((code, did(cloud, since)), (0, []), said)
        self.assertIn("Next: update shop --agents on", said)
        self.assertNotIn("lets agents in", run(cloud, "list")[1])
        code, said = run(cloud, *self.ON)
        self.assertEqual((code, did(cloud, since), env_of(cloud)), (0, ["lambda update-function-configuration"], {**before, "FACTORY_AGENTS": "on"}), said)
        self.assertIn("lets agents in", run(cloud, "list")[1])
        since = len(cloud.did)
        self.assertEqual((run(cloud, *self.ON)[0], did(cloud, since)), (0, []))
        code, said = run(cloud, *self.OFF)
        self.assertEqual((code, did(cloud, since), env_of(cloud)), (0, ["lambda update-function-configuration"], before), said)
        self.assertIn(f"factory.agents --store dynamodb://{TABLE} --hosted {ADDRESS} off all", said)
        self.assertEqual(run(cloud, *self.OFF)[0], 0)
        self.assertNotIn("off all", run(cloud, *self.OFF)[1])

    def test_with_agents_on_every_other_change_goes_and_keeps_them(self):
        cloud = self.ready()
        self.assertEqual(run(cloud, *self.ON)[0], 0)
        env_of(cloud)["FACTORY_AGENTS_SINCE"] = "2027-01-31T09:00:00Z"      # put there by hand: kept, and sent back
        for argv in (("update", "shop", "--version", "0.161.0"), ("update", "shop", "--decide", "on"), ("update", "shop", "--version", "0.160.0", "--decide", "off"), self.AGAIN):
            code, said = run(cloud, *argv)
            self.assertEqual(code, 0, said)
            self.assertEqual((env_of(cloud)["FACTORY_AGENTS"], env_of(cloud)["FACTORY_AGENTS_SINCE"], len(self.api(cloud)["routes"])), ("on", "2027-01-31T09:00:00Z", 3))
        self.refused(cloud, "update", "shop", "--version", "0.159.0", words="Give --agents off as well")
        self.refused(cloud, "update", "shop", "--secret", "none", words="Give --agents off as well")
        self.assertEqual(run(cloud, "update", "shop", "--version", "0.159.0", "--agents", "off")[0], 0)

    def test_stopped_between_the_two_routes_the_same_words_carry_on(self):
        cloud = self.cloud()
        cloud.stops_at = len(cloud.did) + 1
        self.assertEqual(run(cloud, *self.ROUTES)[0], 2)
        self.assertEqual(len(self.api(cloud)["routes"]), 2)
        self.refused(cloud, *self.ON, words="has no route `GET /agent/{proxy+}`")
        self.refused(cloud, *self.AGAIN, words="POST /mcp")
        since = len(cloud.did)
        code, said = run(cloud, *self.ROUTES)
        self.assertEqual((code, did(cloud, since)), (0, ["apigatewayv2 create-route"]), said)
        self.by_hand(cloud, said)
        self.assertEqual(run(cloud, *self.ON)[0], 0)

    def test_the_printed_command_carries_every_limit_there_is(self):
        cloud = self.cloud()
        theirs = {self.OTHER: {"ThrottlingRateLimit": 20.0, "ThrottlingBurstLimit": 100, "DetailedMetricsEnabled": False}, "GET /it's": {"ThrottlingRateLimit": 1.0, "ThrottlingBurstLimit": 1}}
        self.api(cloud)["stages"][0]["RouteSettings"] = {**theirs, "POST /mcp": {"ThrottlingRateLimit": 1.0, "ThrottlingBurstLimit": 3}}
        limits = self.by_hand(cloud, run(cloud, *self.ROUTES)[1])
        self.assertEqual(limits, {**theirs, "POST /mcp": {"ThrottlingRateLimit": 1.0, "ThrottlingBurstLimit": 3}, "GET /agent/{proxy+}": {"ThrottlingRateLimit": 1, "ThrottlingBurstLimit": 3}})
        self.assertEqual(run(cloud, *self.ON)[0], 0)     # other routes with limits do not stand in its way

    def test_a_limit_is_both_numbers_and_under_the_whole_floors(self):
        good = {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 10}
        for wrong in (None, {}, {"ThrottlingRateLimit": 2}, {"ThrottlingBurstLimit": 10}, {**good, "ThrottlingRateLimit": 5.0}, {**good, "ThrottlingBurstLimit": 25}, {**good, "ThrottlingRateLimit": 0},
                      {**good, "ThrottlingBurstLimit": 0}, {**good, "ThrottlingRateLimit": True}, {**good, "ThrottlingRateLimit": "2"}, {**good, "DataTraceEnabled": True}):
            for key in tool.AGENT_ROUTES:
                cloud = self.ready()
                self.api(cloud)["stages"][0]["RouteSettings"][key] = wrong
                with self.subTest(wrong=wrong, key=key):
                    self.refused(cloud, *self.ON, words="no limits of their own on shop")
                    self.refused(cloud, *self.AGAIN, words="stage $default")

    def test_create_and_switch_take_exactly_the_two_and_no_other(self):
        fine = self.ready()
        self.assertEqual(run(fine, *self.AGAIN)[0], 0)
        code, said = run(fine, "switch", "shop", "--zone", ZONE)
        self.assertEqual(code, 0, said)
        self.assertIn("leads to the floor shop already", said)
        limits = {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 10}

        def with_route(key, **more):
            return lambda a: a["routes"].append({"RouteId": "r9", "RouteKey": key, "Target": a["routes"][0]["Target"], "AuthorizationType": "NONE", **more})
        for words, change in (("GET /admin", with_route("GET /admin")), (tool.VERSION_ROUTE, with_route(tool.VERSION_ROUTE)), ("POST /mcp", with_route("POST /mcp")),
                              ("POST /mcp", lambda a: a["routes"].pop()), ("GET /agent", lambda a: a["routes"].pop(1)),
                              ("GET /agent/{proxy+}", lambda a: a["routes"].pop(0)), ("POST /mcp", lambda a: a["routes"][1].update(Target="integrations/other")),
                              ("POST /mcp", lambda a: a["routes"][1].update(AuthorizationType="AWS_IAM")), ("ANY /mcp", lambda a: a["routes"][1].update(RouteKey="ANY /mcp")),
                              ("stage $default", lambda a: a["stages"][0]["RouteSettings"].update({"$default": limits})), ("stage $default", lambda a: a["stages"][0].update(RouteSettings={})),
                              ("stage $default", lambda a: a["stages"][0].update(AccessLogSettings={"DestinationArn": "x"}))):
            cloud = self.ready()
            change(self.api(cloud))
            for argv in (self.AGAIN, ("switch", "shop", "--zone", ZONE)):
                with self.subTest(words=words, argv=argv[0]):
                    self.refused(cloud, *argv, words=words if not words.startswith("stage") else "stage $default")
        bare = self.cloud()                              # without the routes, their limits are nothing this tool gives
        self.api(bare)["stages"][0]["RouteSettings"] = {key: limits for key in tool.AGENT_ROUTES}
        self.refused(bare, *self.AGAIN, words="stage $default")

    def test_a_route_that_is_there_and_leads_elsewhere_is_refused_and_not_made_again(self):
        for more in ({"Target": "integrations/other"}, {"AuthorizationType": "AWS_IAM"}, {"Target": None}):
            cloud = self.ready()
            self.api(cloud)["routes"][1].update(more)
            for argv in (self.ON, self.ROUTES):
                self.refused(cloud, *argv, words="not leading where $default leads")
        cloud = self.cloud()
        del self.api(cloud)["routes"][0]
        self.refused(cloud, *self.ROUTES, words="no one place where $default leads")

    def test_what_else_would_not_work_is_refused(self):
        def at_its_url():
            return stored(Cloud(images=("0.160.0-lambda",)), version="0.160.0", FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        given = Cloud(images=("0.160.0-lambda",)).function(version="0.160.0")
        by_code = self.ready()
        self.assertEqual(run(by_code, "update", "shop", "--secret", "none")[0], 0)
        self.refused(at_its_url(), *self.ON, words="no API in front of it")
        self.refused(at_its_url(), *self.ROUTES, words="no API in front of it")
        self.refused(given, *self.ON, words="only for a floor that serves")
        self.refused(by_code, *self.ON, words="signs people in with one click")
        self.refused(self.ready(), "update", "shop", "--secret", "none", "--agents", "on", words="signs people in with one click")
        cloud = self.ready()
        since, before = len(cloud.did), cloud.state()
        code, said = run(cloud, "update", "--all", "--agents", "on")
        self.assertEqual((code, did(cloud, since), cloud.state(), "never for --all" in said), (2, [], before, True), said)
        for argv in (("update", "--all", "--agent-routes"), ("update", "shop", "till", "--agent-routes"), (*self.ROUTES, "--agents", "on"), (*self.ROUTES, "--version", "0.161.0"), ("update", "--agent-routes")):
            self.refused(self.ready(), *argv, words="--agent-routes goes by itself")
        old = self.ready()
        self.assertEqual(run(old, "update", "shop", "--version", "0.159.0")[0], 0)
        self.refused(old, *self.ON, words="came with 0.160.0")
        self.refused(old, *self.ROUTES, words="came with 0.160.0")
        self.assertEqual(run(old, *self.ON, "--version", "0.160.0")[0], 0)

    def test_its_version_as_it_is_written(self):
        self.assertEqual(self.really, "0.157.0")
        with mock.patch.object(tool, "AGENTS_SINCE", self.really):
            cloud = Cloud(images=("0.156.0-lambda", "0.157.0-lambda"))
            again = [self.really if word == "0.160.0" else word for word in self.AGAIN]
            self.assertEqual(run(cloud, *again, "--secret", "floor/sign-in")[0], 0)
            self.by_hand(cloud, run(cloud, *self.ROUTES)[1])
            env_of(cloud)["FACTORY_AGENTS"] = "on"       # put there by hand: held to the same
            self.refused(cloud, "update", "shop", "--version", "0.156.0", words="Give --agents off as well")
            self.assertEqual(run(cloud, "update", "shop", "--version", "0.156.0", "--agents", "off")[0], 0)
            self.refused(cloud, *self.ON, words="came with 0.157.0")

    def test_limits_lost_later_are_said_by_list_and_by_every_update(self):
        good = {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 10}
        other = {self.OTHER: {"ThrottlingRateLimit": 20, "ThrottlingBurstLimit": 100}}
        changes = (("list",), ("update", "shop", "--decide", "on"), ("update", "shop", "--decide", "on"), ("update", "shop", "--version", "0.161.0"), ("update", "--all", "--version", "0.161.0"),
                   ("update", "shop", "--projects", "store"))
        for held in ({}, other, {"POST /mcp": good}, {"GET /agent/{proxy+}": good, **other}, {"POST /mcp": good, "GET /agent/{proxy+}": {**good, "ThrottlingRateLimit": 5}}):
            cloud = self.ready()
            for argv in (self.ON, *changes):             # all there: not a word
                code, said = run(cloud, *argv)
                self.assertEqual((code, "LOOK AT THIS" in said), (0, False), said)
            self.api(cloud)["stages"][0]["RouteSettings"] = held
            for argv in (*changes, ("update", "shop", "--version", "0.160.0"), ("update", "shop", "--decide", "off")):
                with self.subTest(held=held, argv=argv):
                    code, said = run(cloud, *argv)
                    self.assertEqual((code, said.count("LOOK AT THIS: shop lets agents in, but their two routes do not both have a limit")), (0, 1), said)
                    self.assertIn("may drop the limits of routes it is not given", said)
            whole = {key: held[key] if held.get(key) == good else tool.AGENT_LIMITS[key] for key in tool.AGENT_ROUTES}      # what was good is as it was
            self.assertEqual({**self.by_hand(cloud, said), **other}, {**whole, **other})
            self.assertTrue(set(held) <= set(self.api(cloud)["stages"][0]["RouteSettings"]))
            self.assertNotIn("LOOK AT THIS", run(cloud, "list")[1])
            self.api(cloud)["stages"][0]["RouteSettings"] = {}
            self.assertNotIn("LOOK AT THIS", run(cloud, *self.OFF)[1])     # no agent is let in: nothing to say
            self.assertNotIn("LOOK AT THIS", run(cloud, "list")[1])

    def test_a_route_lost_or_leading_elsewhere_is_said_and_stops_neither(self):
        for change, words in ((lambda a: a["routes"].pop(), "has no route `GET /agent/{proxy+}`, so"), (lambda a: a["routes"].__delitem__(slice(1, 3)), "has no route `POST /mcp` and no route `GET /agent/{proxy+}`, so"),
                              (lambda a: a["routes"][1].update(Target="integrations/other"), "cannot tell whether"), (lambda a: a["routes"].pop(0), "cannot tell whether")):
            cloud = self.ready()
            self.assertEqual(run(cloud, *self.ON)[0], 0)
            change(self.api(cloud))
            for argv in (("list",), ("update", "shop", "--decide", "on"), ("update", "shop", "--decide", "on")):
                with self.subTest(words=words, argv=argv):
                    code, said = run(cloud, *argv)
                    self.assertEqual((code, said.count("LOOK AT THIS")), (0, 1), said)
                    self.assertIn(words, said)
                    self.assertIn("update shop --agent-routes", said)

    def test_back_on_a_list_it_goes_too_and_says_what_is_left_to_end(self):
        cloud = self.ready()
        self.assertEqual(run(cloud, *self.ON)[0], 0)
        code, said = run(cloud, "update", "shop", "--projects", "list", "--repo", "example/shop")
        self.assertEqual(code, 0, said)
        self.assertNotIn("FACTORY_AGENTS", env_of(cloud))
        self.assertIn("loses FACTORY_AGENTS", said)
        self.assertIn("off all", said)

    def test_it_is_the_apps_own_and_the_list_of_asks_is_as_it_was(self):
        from factory import on_lambda
        self.assertEqual(sorted(tool.AGENT_ROUTES), sorted(on_lambda.AGENT_ROUTES))
        with open(os.path.join(ROOT, "docs", "YOUR_AGENTS.md"), encoding="utf-8") as guide:
            self.assertEqual(guide.read().count(self.really), 2, "the guide says the same version, where it starts and in the first step")
        self.assertNotIn("update-stage", tool.ASKS["apigatewayv2"])
        self.assertNotIn("delete-route", tool.ASKS["apigatewayv2"])


class TheListingsLinks(unittest.TestCase):
    """`update NAME --app-slug SLUG | --no-app-slug` and `--account ADDRESS | --no-account` (FACTORY_APP_SLUG,
    FACTORY_ACCOUNT, from 0.144.0): for floors named, never at create or for --all; each held to the app's own form;
    an empty value takes it away; shown by `list`; held by every other change; nothing else changed or said."""

    SLUG, PAGE = "factory-floor", "https://account.example.com/setup"

    def test_each_is_set_and_taken_away_for_one_floor_and_list_says_so(self):
        cloud = Cloud().function(FACTORY_SIGN_IN_SECRET_FROM=SECRET)
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--app-slug", self.SLUG, "--account", self.PAGE)
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration"]), said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_APP_SLUG": self.SLUG, "FACTORY_ACCOUNT": self.PAGE})     # those two, and nothing else changed
        self.assertIn("https://github.com/apps/factory-floor/installations/new", said)
        self.assertIn("hands over to " + self.PAGE, said)
        for value in before.values():
            if len(value) > 3:
                self.assertNotIn(value, said)                                            # no other setting's value is said
        self.assertIn("FACTORY_APP_SLUG", tool.SETTINGS)
        self.assertIn("FACTORY_ACCOUNT", tool.SETTINGS)                                  # so later updates are not refused
        line = " ".join(next(l for l in run(cloud, "list")[1].splitlines() if l.startswith("shop")).split())
        self.assertIn("app factory-floor", line)
        self.assertIn("sets up at " + self.PAGE, line)
        code, said = run(cloud, "update", "shop", "--decide", "on")
        self.assertEqual((code, env_of(cloud)["FACTORY_APP_SLUG"], env_of(cloud)["FACTORY_ACCOUNT"]), (0, self.SLUG, self.PAGE), said)      # every other change keeps them
        for argv in (("--no-app-slug",), ("--app-slug", "")):
            run(cloud, "update", "shop", "--app-slug", self.SLUG)
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertNotIn("FACTORY_APP_SLUG", env_of(cloud))
            self.assertIn("a plain sentence, with no link", said)
        for argv in (("--no-account",), ("--account", "")):
            run(cloud, "update", "shop", "--account", self.PAGE)
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertNotIn("FACTORY_ACCOUNT", env_of(cloud))
        self.assertNotIn("sets up at", run(cloud, "list")[1])

    def test_anything_the_app_would_refuse_is_refused_before_anything_is_touched(self):
        for argv, words in ((("--app-slug", "Factory Floor"), "--app-slug takes"), (("--app-slug=-x",), "--app-slug takes"), (("--app-slug", "a" * 101), "--app-slug takes"),
                            (("--account", "http://account.example.com/"), "--account takes"), (("--account", self.PAGE + "?x=1"), "--account takes"),
                            (("--account", self.PAGE + "#x"), "--account takes"), (("--account", "https://u@account.example.com/"), "--account takes")):
            cloud = Cloud().function()
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn(words, said)
            self.assertIn("Nothing was changed", said)
        cloud = Cloud().function()
        for argv, words in ((("--app-slug", self.SLUG), "slug is set or taken away for floors you name, never for --all."),
                            (("--account", self.PAGE), "setup page is set or taken away for floors you name, never for --all.")):
            code, said = run(cloud, "update", "--all", *argv)
            self.assertEqual((code, cloud.did), (2, []))
            self.assertIn(words, said)
        for flag in ("--app-slug", "--account"):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                run(Cloud(), "create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", flag, "x")

    def test_the_tools_rules_are_the_apps(self):
        from factory import app
        for slug in ("factory-floor", "a", "a1-b2", "", "-a", "a-", "a--b", "A", "a_b", "a" * 100, "a" * 101, "a/b"):
            app_takes = bool(slug) and len(slug) <= 100 and bool(app.APP_SLUG.fullmatch(slug))
            self.assertEqual(tool.slug_fits(slug), app_takes, slug)
        for address in (self.PAGE, "https://account.example.com", "https://account.example.com/setup?x", self.PAGE + "#", "http://a.example.com/", "https://", "https://a b.example.com/",
                        "https://u:p@a.example.com/", "https://a.example.com:x/", "https://a.example.com/" + "x" * 500, "https://a.example.com/\\x"):
            try:
                app_takes = bool(app.account_page(address))
            except ValueError:
                app_takes = False
            self.assertEqual(tool.account_fits(address), app_takes, address)


class BuilderCommits(unittest.TestCase):
    """`--builder-commits` (0.127.2; in the floor's own table since 0.160.28): the builder commits a floor's Request page may
    trust. Checked by the app's own rule before anything is changed, written to the table before the setting they were in
    is taken away, and kept by every other change."""

    ONE, TWO = "0123456789abcdef" * 2 + "01234567", "fedcba9876543210" * 2 + "76543210"
    IMAGES = ("0.127.1-lambda", "0.127.2-lambda", "0.160.28-lambda", "0.160.29-lambda")

    def kept(self, cloud):
        """The list as the floor reads it: the item's name, and what it says."""
        from factory import intake
        item = cloud.items[TABLE]
        self.assertEqual(item["name"]["S"], HERE[len("https://"):] + "|" + intake.COMMITS_ITEM)
        return json.loads(item["value"]["S"])["commits"]

    def test_it_is_set_kept_by_every_other_change_and_taken_away(self):
        cloud = Cloud(images=self.IMAGES).function(version="0.127.2", FACTORY_BUILDER_COMMITS=self.ONE)
        without = {k: v for k, v in env_of(cloud).items() if k != "FACTORY_BUILDER_COMMITS"}
        code, said = run(cloud, "update", "shop", "--version", "0.160.28", "--builder-commits", f"{self.ONE}, {self.TWO} {self.ONE}")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["dynamodb put-item", "lambda update-function-code", "lambda update-function-configuration"])      # the item, then the version that reads it, then the setting gone
        self.assertEqual((env_of(cloud), self.kept(cloud)), (without, [self.ONE, self.TWO]))      # each once
        self.assertIn(f"its Request page trusts the builder at 2 commits: {self.ONE},{self.TWO}", said)
        self.assertIn("FACTORY_BUILDER_COMMITS", tool.SETTINGS)          # a floor that still has the setting keeps it
        held = Cloud(images=self.IMAGES).function(version="0.127.2", FACTORY_BUILDER_COMMITS=f"{self.ONE},{self.TWO}")
        lines = {line.split()[0]: " ".join(line.split()) for line in run(held, "list")[1].splitlines()}
        self.assertTrue(lines["shop"].endswith("trusts 2 builder commits"), lines["shop"])
        for argv in (("--decide", "on"), ("--theme", "control-room"), ("--version", "0.160.29")):
            since = len(cloud.did)
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, said)
            self.assertNotIn("dynamodb put-item", did(cloud)[since:], argv)      # an update without it keeps it, in the table...
            self.assertEqual(run(held, "update", "shop", *argv)[0], 0)
            self.assertEqual(env_of(held)["FACTORY_BUILDER_COMMITS"], f"{self.ONE},{self.TWO}", argv)      # ...and in the setting
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--builder-commits", "none")
        self.assertEqual((code, did(cloud)[since:], self.kept(cloud)), (0, ["dynamodb put-item"], []))      # nothing but the item: no setting is there to change
        self.assertIn("trusts no builder commit, so it sends from no project", said)
        code, said = run(cloud, "update", "--all", "--builder-commits", self.ONE)              # the same set for every floor: --all is fine
        self.assertEqual((code, self.kept(cloud)), (0, [self.ONE]), said)

    def test_a_floor_that_would_not_read_the_table_is_left_as_it_is(self):
        for version, argv, words in (("0.127.2", (), "only 0.160.28 or later reads"), ("0.160.28", ("--version", "0.127.2"), "would run version 0.127.2"), ("dev", (), "cannot be told")):
            cloud = Cloud(images=self.IMAGES).function(version=version, FACTORY_BUILDER_COMMITS=self.ONE)
            code, said = run(cloud, "update", "shop", "--builder-commits", self.TWO, *argv)
            self.assertEqual((code, cloud.did), (2, []), version)
            self.assertIn(words, said)
            self.assertIn("Nothing was changed", said)
        code, said = run(Cloud(images=self.IMAGES).function(version="0.160.28"), "update", "shop", "--version", "0.127.2")      # moved back: said, since the table cannot be looked at
        self.assertEqual(code, 0)
        self.assertIn("does not read builder commits from the table", said)
        stopped = Cloud(images=self.IMAGES).function(version="0.160.28", FACTORY_BUILDER_COMMITS=self.ONE)
        stopped.refuses = {"dynamodb put-item"}
        self.assertEqual(run(stopped, "update", "shop", "--builder-commits", self.TWO)[0], 2)
        self.assertEqual(env_of(stopped)["FACTORY_BUILDER_COMMITS"], self.ONE)      # not written: the setting stays

    def test_the_tool_writes_that_one_item_in_a_floors_own_table_and_nothing_else(self):
        ran = []
        aws = tool.Aws(run=lambda *a, **k: ran.append(a) or Done({}), say=lambda text: None)
        host = HERE[len("https://"):]
        good = tool.commits_ask(TABLE, host, [self.ONE])
        item = json.loads(good[5])
        other = lambda **k: (*good[:5], json.dumps({**item, **k}))      # noqa: E731
        for asked in (good[:2], good[:4], tool.commits_ask("someone-elses", host, []), *(tool.commits_ask(TABLE + end, host, []) for end in ("-inbox", "-copy", "-feed")),
                      other(name={"S": host + "|project/example/shop"}), other(name={"S": "settings/builder-commits"}), other(name={"S": host + "|session/x|settings/builder-commits"}),
                      other(until={"N": "1"}), other(value={"S": json.dumps({"commits": ["main"]})}), other(value={"S": json.dumps({"commits": [self.ONE], "more": 1})}),
                      tool.commits_ask(TABLE, host, ["main"]), (*good, "--return-values", "ALL_OLD")):
            with self.assertRaises(tool.Stop, msg=asked):
                aws(*asked)
        self.assertEqual(ran, [])
        aws(*good)
        self.assertEqual(len(ran), 1)

    def test_anything_but_full_commit_ids_is_refused_before_anything_is_touched(self):
        for bad in ("", "main", "v0.127.0", self.ONE[:12], self.ONE.upper(), self.ONE + "0", f"{self.ONE},main", f"{self.ONE};{self.TWO}", ","):
            with self.subTest(bad=bad):
                cloud = Cloud(images=self.IMAGES).function(version="0.127.1")
                code, said = run(cloud, "update", "shop", "--builder-commits", bad)
                self.assertEqual((code, cloud.did), (2, []))
                self.assertIn("--builder-commits takes the full commit ids", said)
                self.assertIn("Nothing was changed", said)
                code, said = run(Cloud(images=self.IMAGES), *CREATE[:-1], "0.127.2", "--builder-commits", bad)
                self.assertEqual(code, 2)
                self.assertIn("Nothing was made", said)
        self.assertEqual(tool.builders_fit(f" {self.TWO},,{self.ONE} "), f"{self.TWO},{self.ONE}")
        from factory import intake
        for given in (self.ONE, f"{self.ONE} {self.TWO}", f"{self.ONE},{self.TWO}"):
            self.assertEqual(intake.Page("o/r", environ={intake.BUILDER_COMMITS: tool.builders_fit(given)}).trusted(), set(given.replace(",", " ").split()))   # the app reads it as given

    def test_a_floor_is_made_with_it(self):
        cloud = Cloud(images=self.IMAGES)
        made = (*CREATE[:-1], "0.160.28")
        code, said = run(cloud, *made, "--builder-commits", self.ONE)
        self.assertEqual(code, 0, said)
        self.assertEqual(self.kept(cloud), [self.ONE])
        self.assertNotIn("FACTORY_BUILDER_COMMITS", env_of(cloud))
        self.assertLess(did(cloud).index("dynamodb put-item"), did(cloud).index("lambda add-permission"))      # before anybody can call it
        code, said = run(cloud, *made, "--builder-commits", self.TWO)
        self.assertEqual(code, 0, said)
        self.assertIn("so --builder-commits was not used", said)
        self.assertEqual(self.kept(cloud), [self.ONE])


# A FLOOR THAT SERVES THE PROJECTS KEPT AS RECORDS IN ITS STORE (`create --projects store`).
STORED_IMAGES = ("0.98.0-lambda", "0.99.0-lambda", "0.100.0-lambda")
STORE_CREATE = ("create", "shop", "--projects", "store", "--client-id", "Iv23abcdefgh", "--version", "0.99.0")
STORED_WORDS = "the projects kept as records in its store"
PATTERN = f"shop0made0up.lambda-url.{REGION}.on.aws|project/*"


def stored(cloud, name="shop", version="0.99.0", **env):
    """A finished floor of the records' kind, as `create --projects store` leaves one: the setting, and no repository."""
    cloud.function(name, version=version, FACTORY_PROJECTS="store", **env)
    del env_of(cloud, "factory-floor-" + name)["GITHUB_REPOSITORY"]
    return cloud


def like(pattern: str, value: str) -> bool:
    """IAM's StringLike: `*` any run of characters (`/` and `|` among them), `?` any one, everything else itself, case and all."""
    return re.fullmatch("".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern), value, re.S) is not None


def written(cloud, name="shop"):
    """`writer NAME`: (code, what went to standard output, what went to standard error and was said)."""
    said, out, err = [], io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"AWS_REGION": REGION}):
        code = tool.main(["writer", name], tool.Aws(run=cloud, say=said.append, sleep=lambda s: None))
    return code, out.getvalue(), err.getvalue() + "\n".join(said)


class ServingTheRecords(unittest.TestCase):
    def test_a_floor_is_made_with_the_setting_and_no_repository_and_everything_else_as_for_any_floor(self):
        cloud, fixed = Cloud(images=STORED_IMAGES), Cloud(images=STORED_IMAGES)
        code, said = run(cloud, *STORE_CREATE, "--decide")
        self.assertEqual(code, 0, said)
        self.assertEqual(run(fixed, "create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", "0.99.0", "--decide")[0], 0)
        self.assertEqual(did(cloud), did(fixed))         # the same steps, in the same order
        self.assertEqual(env_of(cloud), {"FACTORY_SIGN_IN": "Iv23abcdefgh", "FACTORY_KEEP": f"s3://{BUCKET}/shop", "FACTORY_SESSIONS_KEY": key_meta(1)["Arn"], "FACTORY_STORE": f"dynamodb://{TABLE}",
                                         "FACTORY_DECIDE": "1", "FACTORY_PROJECTS": "store", "FACTORY_HOSTED": HERE})       # sign-in, store and address: all the app asks of such a floor
        self.assertEqual(cloud.roles[ROLE], fixed.roles[ROLE])
        self.assertFalse([d for d in cloud.did if any("example/" in str(part) or "GITHUB_REPOSITOR" in str(part) for part in d)])      # no repository in any name, tag, description or setting
        for words in (f"It serves {STORED_WORDS}, and there are none yet: until a project has a record, it serves nothing", "install the GitHub App on its repository",
                      "`gh api repos/OWNER/REPO --jq .id`", "give the repository its factory.yml, if it has none",
                      f"AWS_REGION={REGION} .venv/bin/python -m factory.served --store dynamodb://{TABLE} --hosted {HERE} put OWNER/REPO --repo NUMBER --show always|public [--decide]",
                      "`writer shop` prints a policy", f"Then open {HERE}/ and sign in.", "Deciding is on, on each project whose record says so (--decide).", f"The floor shop is at {HERE}/"):
            self.assertIn(words, said)
        self.assertNotIn("for .", said)
        self.assertNotIn("App on  (", said)

    def test_a_link_for_people_none_of_whose_projects_is_served_is_given_with_it(self):
        cloud = Cloud(images=STORED_IMAGES)
        code, said = run(cloud, *STORE_CREATE, "--not-served-link", "https://example.com/served/")
        self.assertEqual(code, 0, said)
        self.assertEqual((env_of(cloud)["FACTORY_PROJECTS"], env_of(cloud)["FACTORY_NOT_SERVED_LINK"]), ("store", "https://example.com/served/"))

    def test_at_an_address_of_its_own_it_is_made_as_any_such_floor_is(self):
        cloud, fixed = Cloud(images=STORED_IMAGES), Cloud(images=STORED_IMAGES)
        code, said = run(cloud, *STORE_CREATE, "--address", ADDRESS, "--zone", ZONE)
        self.assertEqual(code, 0, said)
        self.assertEqual(run(fixed, "create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", "0.99.0", "--address", ADDRESS, "--zone", ZONE)[0], 0)
        self.assertEqual(did(cloud), did(fixed))
        self.assertEqual((env_of(cloud)["FACTORY_PROJECTS"], env_of(cloud)["FACTORY_HOSTED"], "GITHUB_REPOSITORY" in env_of(cloud)), ("store", ADDRESS, False))
        self.assertIn(f"--hosted {ADDRESS} put OWNER/REPO", said)
        self.assertIn(f"The floor shop is at {ADDRESS}/", said)

    def test_run_again_it_makes_nothing_and_changes_nothing(self):
        cloud = Cloud(images=STORED_IMAGES)
        run(cloud, *STORE_CREATE, "--not-served-link", "https://example.com/served/")
        before, since = cloud.state(), len(cloud.did)
        code, said = run(cloud, *STORE_CREATE, "--not-served-link", "https://example.com/other/")
        self.assertEqual((code, cloud.state()), (0, before), said)
        self.assertEqual([one for one in did(cloud, since) if not one.startswith(("iam put-role-policy", "lambda put-function-"))], [])
        self.assertIn("shop is already there, so --not-served-link was not used", said)

    def test_what_cannot_be_is_refused_before_aws_is_asked_anything(self):
        for argv, words in (((*STORE_CREATE, "--repo", "example/shop"), "one of the two, not both. Nothing was made."),
                            (("create", "shop", "--client-id", "Iv23abcdefgh", "--version", "0.99.0"), "one of the two, not both"),
                            ((*CREATE, "--not-served-link", "https://example.com/served/"), "--not-served-link goes with --projects store"),
                            ((*STORE_CREATE[:-1], "0.98.0"), "shop would run version 0.98.0, which does not serve the projects kept as records in its store: that came with 0.99.0"),
                            ((*STORE_CREATE, "--not-served-link", "http://example.com/"), "--not-served-link takes the https address"),
                            ((*STORE_CREATE, "--not-served-link", "https://user@example.com/"), "no user name or password"),
                            ((*STORE_CREATE, "--not-served-link", "https://example.com/a page"), "plain ASCII with no spaces"),
                            ((*STORE_CREATE, "--not-served-link", ""), "--not-served-link takes the https address"),
                            (("create", "shop", "--projects", "list", "--client-id", "Iv23abcdefgh", "--version", "0.99.0"), "invalid choice")):
            cloud = Cloud(images=STORED_IMAGES)
            try:
                code, said = run(cloud, *argv)
            except SystemExit as e:                      # (argparse's own refusal, before anything)
                code, said = e.code, "invalid choice"
            self.assertEqual((code, cloud.asked), (2, []), argv)
            self.assertIn(words, said, argv)

    def test_a_floor_is_never_changed_from_one_kind_to_the_other_by_create(self):
        cloud = Cloud(images=STORED_IMAGES).function(version="0.99.0")
        code, said = run(cloud, *STORE_CREATE)
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("There is already a floor called shop, for example/shop. Nothing was changed: this tool does not change a floor from serving the projects given with --repo to "
                      "serving the projects kept as records in its store, or back, in this version. A new floor, by another name, is the way.", said)
        cloud = stored(Cloud(images=STORED_IMAGES))
        code, said = run(cloud, "create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", "0.99.0")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn(f"There is already a floor called shop, which serves {STORED_WORDS}. Nothing was changed", said)
        self.assertIn(".venv/bin/python -m factory.served", said)
        self.assertNotIn("for .", said)
        code, said = run(cloud, "create", "shop", "--projects", "store", "--client-id", "Iv23otherapp1", "--version", "0.99.0")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn(f"There is already a floor called shop, which serves {STORED_WORDS} with another GitHub App's client id. Choose another name.", said)

    def test_a_plan_prints_the_very_commands_a_first_run_makes_and_asks_nothing(self):
        for more in ((), ("--not-served-link", "https://example.com/served/"), ("--address", ADDRESS, "--zone", ZONE)):
            said, err = [], io.StringIO()

            def never(*a, **k):
                raise AssertionError("--plan ran a command")
            with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"AWS_REGION": REGION}), mock.patch.object(tool.subprocess, "run", never):
                code = tool.main([*STORE_CREATE, *more, "--plan"], tool.Aws(run=never, say=said.append, sleep=never))
            self.assertEqual((code, err.getvalue()), (0, ""), more)
            planned = [" ".join(line.split()[2:4]) for line in said if re.match(r"\s*\d+\. aws ", line)]
            cloud = Cloud(images=STORED_IMAGES)
            cloud.issue_after = 0                        # (the plan takes ACM to issue at once)
            self.assertEqual(run(cloud, *STORE_CREATE, *more)[0], 0)
            self.assertEqual(planned, [one for one in cloud.asked if one != "configure get"], more)
            whole = "\n".join(said)
            self.assertIn('"FACTORY_PROJECTS": "store"', whole)
            self.assertNotIn("GITHUB_REPOSITOR", whole)
            self.assertIn("python -m factory.served --store dynamodb://factory-floor-shop --hosted ", whole)
            if more[:1] == ("--not-served-link",):
                self.assertIn('"FACTORY_NOT_SERVED_LINK": "https://example.com/served/"', whole)


class MovingAFloorToTheRecordsAndBack(unittest.TestCase):
    MOVE, BACK = ("update", "shop", "--projects", "store"), ("update", "shop", "--projects", "list", "--repo", "example/shop")
    TWO = {"GITHUB_REPOSITORIES": "example/Shop,example/till"}

    def floor(self, version="0.146.1", **env):
        return Cloud(images=STORED_IMAGES).function(version=version, **{"FACTORY_DECIDE": "1", "FACTORY_SIGN_IN_SECRET_FROM": SECRET, "FACTORY_ACCOUNT": "https://account.example.com/setup", **env})

    def silent(self, cloud, said, before):
        """No setting's value is said but the address, the projects and where things are kept."""
        for name, value in before.items():
            if name not in ("FACTORY_HOSTED", "GITHUB_REPOSITORY", "GITHUB_REPOSITORIES", "FACTORY_DECIDE", "FACTORY_KEEP", "FACTORY_STORE", "FACTORY_PROJECTS"):
                self.assertNotIn(value, said, name)

    def test_the_move_is_one_change_of_the_settings_and_the_way_back_puts_them_as_they_were(self):
        for given in ({}, self.TWO):
            cloud = self.floor(**given)
            before, roles = dict(env_of(cloud)), json.dumps(cloud.roles)
            code, said = run(cloud, *self.MOVE, "--records-checked")
            self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration"]), said)
            self.assertEqual(env_of(cloud), {**{k: v for k, v in before.items() if not k.startswith("GITHUB_")}, "FACTORY_PROJECTS": "store"})
            self.silent(cloud, said, before)
            self.assertEqual(run(cloud, *self.MOVE, "--records-checked")[0], 0)      # again: harmless
            self.assertEqual(len(cloud.did), 1)
            back = said.split(" Back: ")[1].split()      # the very words it gives for the way back
            for more in (("--plan",), ()):
                code, said = run(cloud, *back, *more)
                self.assertIn("Every project named is served, and may be decided on where the floor decides, whatever its record says.", said)
            self.assertEqual((code, len(cloud.did), env_of(cloud), json.dumps(cloud.roles)), (0, 2, before, roles), said)
            self.silent(cloud, said, before)
            self.assertEqual(run(cloud, *back)[0], 0)
            self.assertEqual(len(cloud.did), 2)

    def test_without_the_flag_it_is_refused_and_says_how(self):
        cloud = self.floor()
        before = cloud.state()
        code, said = run(cloud, *self.MOVE)
        self.assertEqual((code, cloud.did, cloud.state()), (2, [], before))
        self.assertIn("--projects store --plan", said)
        self.assertIn("--records-checked", said)

    def test_the_plan_changes_nothing_and_its_commands_run_as_printed(self):
        for given, repos, olds in (({}, ["example/shop"], ["example__shop."]), (self.TWO, ["example/Shop", "example/till"], ["example/shop/", "example/till/"])):
            for decide in ("1", None):
                cloud = self.floor(**given)
                if decide is None:
                    del env_of(cloud)["FACTORY_DECIDE"]
                for back in (False, True):
                    if back:
                        run(cloud, *self.MOVE, "--records-checked")
                    before, since = dict(env_of(cloud)), len(cloud.did)
                    code, said = run(cloud, "update", "shop", "--projects", *(["list", *(w for r in repos for w in ("--repo", r))] if back else ["store"]), "--plan")
                    self.assertEqual((code, len(cloud.did), env_of(cloud)), (0, since, before), said)
                    self.silent(cloud, said, before)
                    lines = [line.strip() for line in said.splitlines() if line.startswith("   ")]
                    self.assertEqual(lines[0], f"export AWS_REGION={REGION}")
                    script = "gh() { echo 42; }; aws() { echo aws \"$@\"; }; served() { echo served \"$@\"; }\n" + "\n".join(lines).replace(".venv/bin/python", "served")
                    ran = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.splitlines()
                    wanted = []
                    for repo, old in zip(repos, olds):
                        start = f"served -m factory.served --store dynamodb://{TABLE} --hosted {HERE}"
                        if not back:
                            wanted += [f"{start} put {repo} --repo 42 --show always" + (" --decide" if decide else ""), f"{start} show {repo}"]
                        for file in ("history.json", "cost.json"):
                            pair = [f"s3://{BUCKET}/shop/{old}{file}", f"s3://{BUCKET}/shop/{repo.lower()}/42/{file}"]
                            wanted.append("aws s3 cp " + " ".join(reversed(pair) if back else pair))
                    self.assertEqual(ran, wanted)

    def test_a_number_that_cannot_be_had_runs_nothing_more(self):
        said = run(self.floor(), *self.MOVE, "--plan")[1]
        lines = [line.strip() for line in said.splitlines() if line.startswith("   n=")]
        ran = subprocess.run(["bash", "-c", "gh() { echo no; return 1; }; aws() { echo aws; }\n" + "\n".join(lines).replace(".venv/bin/python", "echo") + "\ntrue"], capture_output=True, text=True, check=True)
        self.assertEqual((len(lines), ran.stdout), (2, ""))

    def test_the_paths_are_the_ones_the_app_keeps_things_under(self):
        from factory import keep
        self.assertEqual(tool.kept_paths("shop", ["example/Shop"], "example/Shop")[0], "shop/" + keep.name_for("example/Shop"))
        with mock.patch.dict(os.environ, {"AWS_REGION": REGION}):
            place = keep.under(keep.keeper(f"s3://{BUCKET}/shop"), "example/Shop")
        self.assertEqual(tool.kept_paths("shop", ["example/Shop", "example/till"], "example/Shop")[0], f"{place.prefix}/{keep.SHARED_NAME}")

    def test_a_floor_without_what_the_records_need_is_left_alone(self):
        def without(name):
            return lambda cloud: env_of(cloud).pop(name)

        def role(change):
            return lambda cloud: change(cloud.roles[ROLE])
        for change, words in ((without("FACTORY_HOSTED"), "has no FACTORY_HOSTED"), (without("FACTORY_SIGN_IN"), "has no FACTORY_SIGN_IN"), (without("FACTORY_STORE"), "has no FACTORY_STORE"),
                              (without("FACTORY_KEEP"), "has no FACTORY_KEEP"), (without("FACTORY_SESSIONS_KEY"), "has no FACTORY_SESSIONS_KEY"), (without("GITHUB_REPOSITORY"), "names no project"),
                              (lambda c: env_of(c).update(FACTORY_KEEP="s3://elsewhere/shop"), "not as this tool gives it"), (lambda c: env_of(c).update(FACTORY_STORE="dynamodb://other"), "not as this tool gives it"),
                              (lambda c: env_of(c).update(BY_HAND="hidden-value"), "BY_HAND"), (role(lambda r: r["inline"].pop("share-own-table")), "role is not the one"),
                              (role(lambda r: r["inline"].pop("keep-own-folder")), "role is not the one"), (lambda c: c.roles.clear(), "role is not the one"),
                              (lambda c: c.functions[FN]["Configuration"].update(LastUpdateStatus="InProgress"), "Try again when it is ready")):
            for more in ("--plan", "--records-checked"):
                cloud = self.floor()
                change(cloud)
                before = cloud.state()
                code, said = run(cloud, *self.MOVE, more)
                self.assertEqual((code, cloud.did, cloud.state()), (2, [], before), words)
                self.assertIn(words, said)
                self.assertNotIn("hidden-value", said)
        code, said = run(self.floor(version="0.98.0"), *self.MOVE, "--records-checked")
        self.assertEqual(code, 2)
        self.assertIn("0.99.0", said)

    def test_an_address_a_role_or_a_project_that_is_not_plainly_the_floors_own_is_refused_and_never_printed(self):
        odd = "example/shop;echo${IFS}odd"
        for change, words in ((lambda c: env_of(c).update(FACTORY_HOSTED="https://floor.example.com:8443/odd"), "address, store or kept place is not"),
                              (lambda c: env_of(c).update(FACTORY_HOSTED="https://floor.example.com/$(odd)"), "address, store or kept place is not"),
                              (lambda c: c.functions[FN]["Configuration"].update(Role=f"arn:aws:iam::{ACCOUNT}:role/factory-floor-till-lambda"), "role is not the one this tool makes (factory-floor-shop-lambda)"),
                              (lambda c: env_of(c).update(GITHUB_REPOSITORY=odd), "--repo is OWNER/REPO")):
            for more in ("--plan", "--records-checked"):
                cloud = self.floor()
                change(cloud)
                before = cloud.state()
                code, said = run(cloud, *self.MOVE, more)
                self.assertEqual((code, cloud.did, cloud.state()), (2, [], before), words)
                self.assertIn(words, said)
                self.assertNotIn("odd", said)
        cloud = stored(Cloud(images=STORED_IMAGES))      # and a project given for the way back
        for more in ((), ("--plan",)):
            code, said = run(cloud, *self.BACK[:4], "--repo", odd, *more)
            self.assertEqual((code, cloud.did), (2, []))
            self.assertIn("--repo is OWNER/REPO", said)
            self.assertNotIn("odd", said)

    def test_it_is_held_to_the_apis_own_route_as_every_update_is(self):
        for version, code_wanted in (("0.146.1", 2), ("0.147.0", 0)):
            cloud = Cloud(images=(f"{version}-lambda",))
            self.assertEqual(run(cloud, "create", "shop", "--repo", "example/shop", "--client-id", "Iv23abcdefgh", "--version", version, "--address", ADDRESS, "--zone", ZONE)[0], 0)
            next(iter(cloud.apis.values()))["routes"].append({"RouteKey": tool.VERSION_ROUTE, "Target": "integrations/int1"})
            since = len(cloud.did)
            for argv in ((*self.MOVE, "--plan"), (*self.MOVE, "--records-checked"), (*self.BACK, "--plan"), self.BACK):
                code, said = run(cloud, *argv)
                self.assertEqual(code, code_wanted, said)
                if code_wanted:
                    self.assertIn("open pages would stop updating", said)
            self.assertEqual(did(cloud, since), [] if code_wanted else ["lambda update-function-configuration"] * 2)

    def test_it_goes_by_itself_for_one_floor(self):
        for argv, words in (((*self.MOVE, "--all"), "not both"), (("update", "--all", "--projects", "store"), "--projects moves one floor"),
                            (("update", "shop", "till", "--projects", "store"), "--projects moves one floor"), ((*self.MOVE, "--github-news", "on"), "--projects goes by itself"),
                            ((*self.MOVE, "--check-often", "on"), "--projects goes by itself"), ((*self.BACK, "--check-often", "off"), "--projects goes by itself"),
                            ((*self.BACK, "--version", "0.147.0"), "--projects goes by itself")):
            cloud = self.floor()
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.asked), (2, []), argv)      # before AWS is asked anything
            self.assertIn(words, said)
        for argv in ((*self.MOVE, "--decide", "on"), (*self.MOVE, "--app-slug", ""), (*self.MOVE, "--all"), ("update", "--all", "--projects", "store"), ("update", "shop", "till", "--projects", "store"),
                     self.BACK[:4], (*self.BACK, "--records-checked"), ("update", "shop", "--plan", "--decide", "on"), ("update", "shop", "--records-checked"), ("update", "nosuch", "--projects", "store")):
            cloud = self.floor()
            self.assertEqual((run(cloud, *argv)[0], cloud.did), (2, []), argv)
        cloud = self.floor()                             # --projects list is not a way to change a list
        self.assertEqual((run(cloud, *self.BACK[:4], "--repo", "example/till")[0], cloud.did), (2, []))

    def test_back_on_a_list_it_loses_what_only_the_records_have(self):
        cloud = stored(Cloud(images=STORED_IMAGES), version="0.146.1", FACTORY_NOT_SERVED_LINK="https://example.com/served/", FACTORY_GITHUB_NEWS="dynamodb://factory-floor-shop-inbox", FACTORY_CHECK_OFTEN="1")
        cloud.roles[ROLE]["inline"]["read-github-news"] = {}
        code, said = run(cloud, *self.BACK)
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration", "iam delete-role-policy"]), said)
        self.assertFalse({"FACTORY_PROJECTS", "FACTORY_NOT_SERVED_LINK", "FACTORY_GITHUB_NEWS", "FACTORY_CHECK_OFTEN"} & set(env_of(cloud)))
        self.assertNotIn("read-github-news", cloud.roles[ROLE]["inline"])
        self.assertIn("loses FACTORY_NOT_SERVED_LINK, FACTORY_GITHUB_NEWS, FACTORY_CHECK_OFTEN", said)
        self.assertNotIn("https://example.com/served/", said)

    def test_a_failure_does_not_repeat_what_aws_said(self):
        cloud, before = self.floor(), None

        def failing(cmd, **more):
            if cmd[1:3] == ["lambda", "update-function-configuration"]:
                return Done(code=254, err="An error occurred (ResourceConflictException) when calling it: " + cmd[cmd.index("--environment") + 1])
            return cloud(cmd, **more)
        before, err, said = dict(env_of(cloud)), io.StringIO(), []
        with contextlib.redirect_stderr(err), mock.patch.dict(os.environ, {"AWS_REGION": REGION}):
            code = tool.main([*self.MOVE, "--records-checked"], tool.Aws(run=failing, say=said.append, sleep=lambda s: None))
        self.assertEqual((code, env_of(cloud), said), (2, before, []))
        self.assertIn("ResourceConflictException", err.getvalue())
        self.silent(cloud, err.getvalue(), before)
        self.assertNotIn(before["FACTORY_KEEP"], err.getvalue())


class UpdatingAFloorServingTheRecords(unittest.TestCase):
    def test_repo_is_refused_before_anything_is_changed_and_says_why_and_what_to_do(self):
        for more in ((), ("--decide", "on", "--version", "0.100.0")):
            cloud = stored(Cloud(images=STORED_IMAGES))
            before = cloud.state()
            code, said = run(cloud, "update", "shop", "--repo", "example/shop", *more)
            self.assertEqual((code, cloud.did, cloud.state()), (2, [], before), more)
            for words in ("shop serves the projects kept as records in its store (FACTORY_PROJECTS), so it is given no projects at start: --repo would put repositories beside that setting, "
                          "and the floor would refuse to start. Nothing was changed.", ".venv/bin/python -m factory.served put|remove OWNER/REPO",
                          "give --projects list with --repo"):
                self.assertIn(words, said)

    def test_projects_store_is_nothing_to_change_on_a_floor_that_serves_the_records(self):
        cloud = stored(Cloud(images=STORED_IMAGES))
        code, said = run(cloud, "update", "shop", "--projects", "store")
        self.assertEqual((code, cloud.did), (0, []))
        self.assertIn("shop: already so, left alone.", said)
        code, said = run(cloud, "update", "shop", "--repo", "example/shop", "--projects", "store")
        self.assertEqual((code, cloud.did), (2, []))
        self.assertIn("not both", said)

    def test_with_neither_the_floor_keeps_its_kind_and_its_link(self):
        cloud = stored(Cloud(images=STORED_IMAGES), FACTORY_NOT_SERVED_LINK="https://example.com/served/")
        before = dict(env_of(cloud))
        for argv in (("--version", "0.100.0"), ("--decide", "on"), ("--theme", "control-room"), ("--secret", "floor/sign-in"), ("--shared-key",)):
            code, said = run(cloud, "update", "shop", *argv)
            self.assertEqual(code, 0, f"{argv}: {said}")
            self.assertEqual((env_of(cloud)["FACTORY_PROJECTS"], env_of(cloud)["FACTORY_NOT_SERVED_LINK"], "GITHUB_REPOSITORY" in env_of(cloud), "GITHUB_REPOSITORIES" in env_of(cloud)),
                             ("store", before["FACTORY_NOT_SERVED_LINK"], False, False), argv)
        code, said = run(cloud.function("till", version="0.99.0"), "update", "--all", "--version", "0.100.0")
        self.assertEqual(code, 0, said)
        self.assertEqual((env_of(cloud)["FACTORY_PROJECTS"], cloud.functions[FN]["Code"]["ImageUri"].rsplit(":", 1)[1]), ("store", "0.100.0-lambda"))

    def test_the_link_is_set_changed_and_taken_away_on_such_a_floor_only(self):
        cloud = stored(Cloud(images=STORED_IMAGES))
        before = dict(env_of(cloud))
        code, said = run(cloud, "update", "shop", "--not-served-link", "https://example.com/served/")
        self.assertEqual((code, did(cloud)), (0, ["lambda update-function-configuration"]), said)
        self.assertEqual(env_of(cloud), {**before, "FACTORY_NOT_SERVED_LINK": "https://example.com/served/"})
        self.assertIn("somebody none of whose projects is served is pointed to https://example.com/served/", said)
        since = len(cloud.did)
        code, said = run(cloud, "update", "shop", "--not-served-link", "https://example.com/served/")
        self.assertEqual((code, cloud.did[since:]), (0, []))
        self.assertIn("already so, left alone", said)
        run(cloud, "update", "shop", "--not-served-link", "https://example.com/other/")
        self.assertEqual(env_of(cloud)["FACTORY_NOT_SERVED_LINK"], "https://example.com/other/")
        code, said = run(cloud, "update", "shop", "--not-served-link", "none")
        self.assertEqual((code, env_of(cloud)), (0, before))
        self.assertIn("somebody none of whose projects is served is given no link", said)
        for setup, argv, words in ((lambda c: c.function(version="0.99.0"), ("update", "shop", "--not-served-link", "https://example.com/served/"),
                                    "shop serves the projects it was given, and --not-served-link is only for a floor that serves the projects kept as records"),
                                   (stored, ("update", "--all", "--not-served-link", "https://example.com/served/"), "never for --all"),
                                   (stored, ("update", "shop", "--not-served-link", "https://example.com/a b"), "--not-served-link takes the https address"),
                                   (stored, ("update", "shop", "--not-served-link", ""), "--not-served-link takes the https address")):
            cloud = setup(Cloud(images=STORED_IMAGES))
            before = cloud.state()
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did, cloud.state()), (2, [], before), argv)
            self.assertIn(words, said, argv)

    def test_a_version_that_does_not_serve_the_records_is_refused(self):
        for argv in (("update", "shop", "--version", "0.98.0"), ("update", "--all", "--version", "0.98.0")):
            cloud = stored(Cloud(images=STORED_IMAGES))
            code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn("shop would run version 0.98.0, which does not serve the projects kept as records in its store: that came with 0.99.0", said)


class EveryCommandOnAFloorServingTheRecords(unittest.TestCase):
    def test_list_says_it_serves_the_records(self):
        cloud = stored(Cloud(images=STORED_IMAGES)).function("till")
        code, said = run(cloud, "list")
        lines = {line.split()[0]: " ".join(line.split()) for line in said.splitlines()}
        self.assertEqual(lines["shop"], f"shop 0.99.0 running looks code own key {HERE} ({STORED_WORDS})")
        self.assertEqual(lines["till"], f"till 0.74.0 running looks code own key https://till0made0up.lambda-url.{REGION}.on.aws (example/till)")
        self.assertEqual(cloud.did, [])

    def test_delete_takes_it_away_and_says_its_records_are_left_in_the_table(self):
        cloud = stored(Cloud(images=STORED_IMAGES))
        code, said = run(cloud, "delete", "shop")
        self.assertEqual(code, 0, said)
        self.assertEqual(did(cloud), ["lambda delete-function-url-config", "lambda delete-function", *["iam delete-role-policy"] * 5, "iam delete-role"])
        self.assertIn(f"It also holds the records of the projects this floor served, which do not lapse unless they were put with a lease: a floor made again by this name, at the address {HERE}, "
                      "serves them again; at another address it does not see them.", said)
        self.assertNotIn("records of the projects", run(Cloud().function(), "delete", "shop")[1])

    def test_cost_is_worked_out_as_for_any_floor(self):
        cloud = stored(Cloud(images=STORED_IMAGES))
        cloud.metrics = {("AWS/Lambda", "Invocations"): [1000]}
        code, said = run(cloud, "cost", "shop")
        self.assertEqual((code, cloud.did), (0, []), said)
        self.assertIn("shop: the last 7 days, at list prices", said)

    def test_switch_takes_an_address_over_for_it_as_for_any_floor(self):
        cloud = Cloud(images=STORED_IMAGES).always_on()
        code, said = run(cloud, *STORE_CREATE, "--address", ADDRESS, "--zone", ZONE)
        self.assertEqual(code, 0, said)
        self.assertIn("NOT SWITCHED", said)
        code, said = run(cloud, "switch", "shop", "--zone", ZONE)
        self.assertEqual(code, 0, said)
        self.assertIn(f"Switched: {NAME} now leads to the floor shop on Lambda.", said)
        self.assertEqual(env_of(cloud)["FACTORY_PROJECTS"], "store")

    def test_create_with_the_same_words_carries_on_after_being_cut_short_at_any_step(self):
        whole = Cloud(images=STORED_IMAGES)
        run(whole, *STORE_CREATE)
        for at in range(len(whole.did)):
            cloud = Cloud(images=STORED_IMAGES)
            cloud.stops_at = at
            self.assertEqual(run(cloud, *STORE_CREATE)[0], 2, at)
            code, said = run(cloud, *STORE_CREATE)
            self.assertEqual((code, cloud.state()), (0, whole.state()), f"{at}: {said}")

    def test_the_image_is_made_without_looking_at_any_floor(self):
        code, said, ran, cloud = TheImage("test_the_lambda_image_is_built_for_arm64_from_the_tagged_commit_and_pushed_beside_the_other_under_its_own_name").build()
        self.assertEqual(code, 0, said)
        self.assertFalse([one for one in cloud.asked if one.startswith(("lambda ", "dynamodb ", "iam "))])      # it neither knows nor cares what kind of floor runs it

    def test_a_function_that_holds_the_secret_itself_is_not_touched_by_any_command(self):
        for argv in (("update", "shop", "--not-served-link", "https://example.com/served/"), ("writer", "shop"), STORE_CREATE):
            cloud = stored(Cloud(images=STORED_IMAGES), FACTORY_SIGN_IN_SECRET="made-up-client-secret-0123456789abcdef")
            if argv[0] == "writer":
                code, out, said = written(cloud)
                said += out
            else:
                code, said = run(cloud, *argv)
            self.assertEqual((code, cloud.did), (2, []), argv)
            self.assertIn("This tool does not handle secrets", said)
            self.assertNotIn("made-up-client-secret", said)


class TheWriter(unittest.TestCase):
    """`writer NAME`: the IAM policy that lets something else add and remove a floor's projects, and nothing more."""
    def test_it_prints_the_document_alone_on_standard_output_and_makes_and_attaches_nothing(self):
        cloud = stored(Cloud(images=STORED_IMAGES))
        code, out, err = written(cloud)
        self.assertEqual((code, cloud.did), (0, []), err)
        self.assertEqual(json.loads(out), {"Version": "2012-10-17", "Statement": [{
            "Sid": "AddAndRemoveProjects", "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"],
            "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{TABLE}",
            "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": [PATTERN]}, "Null": {"dynamodb:LeadingKeys": "false"}}}]})
        self.assertEqual(set(cloud.asked), {"sts get-caller-identity", "configure get", "lambda get-function"})      # asked, and only asked
        for words in ("Nothing was made or attached", "Whoever holds it can add any project to the floor, and remove any", "it never lets anybody in whom GitHub would not",
                      "It gives no leave to read sessions, or anything else in the table, to list or scan it, or to use the key"):
            self.assertIn(words, err)
        self.assertNotIn("Scan", out)
        self.assertNotIn("Query", out)
        self.assertNotIn("UpdateItem", out)
        self.assertEqual(out.count(ACCOUNT), 1)          # in the table's ARN, where AWS needs it, and nowhere else

    def test_it_is_refused_for_a_floor_given_its_projects_a_floor_not_finished_and_no_floor(self):
        for cloud, words in ((Cloud().function(), "shop serves the projects it was given (example/shop), and reads no record"), (Cloud(), "No such floor: shop. Nothing was printed.")):
            code, out, err = written(cloud)
            self.assertEqual((code, out, cloud.did), (2, "", []))
            self.assertIn(words, err)
        cloud = Cloud(images=STORED_IMAGES).function(version="0.99.0", public=False, FACTORY_PROJECTS="store")
        del env_of(cloud)["GITHUB_REPOSITORY"]
        code, out, err = written(cloud)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("shop has no address yet", err)

    def test_the_actions_are_exactly_what_the_served_command_asks_of_the_table(self):
        import sys                                       # noqa: PLC0415
        sys.path.insert(0, str(ROOT / "tests"))
        import made_up_aws                               # noqa: PLC0415
        from factory import served, store                # noqa: PLC0415
        table = made_up_aws.Table(name=TABLE, region=REGION)
        environ = {"FACTORY_STORE": f"dynamodb://{TABLE}", "FACTORY_HOSTED": HERE, "AWS_REGION": REGION}
        make = lambda where, env, space="": store.Dynamo(store.named(where, env, space).table, REGION, space, access=lambda: made_up_aws.ACCESS, opener=table)      # noqa: E731
        for argv in (("put", "Example/Shop", "--repo", "123456789", "--show", "public", "--decide", "--days", "30"), ("put", "example/till", "--repo", "42", "--show", "always"),
                     ("show", "EXAMPLE/SHOP"), ("remove", "example/shop"), ("remove", "example/nothing"), ("show", "example/nothing")):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                served.main(list(argv), environ=environ, make=make)
        self.assertEqual({"dynamodb:" + op for op, *_ in table.asked}, set(tool.RECORD_ACTIONS))      # each of the three is used, and nothing else is asked
        names = {name for _, name, _, _ in table.asked}
        self.assertEqual(names, {f"shop0made0up.lambda-url.{REGION}.on.aws|project/example/{p}" for p in ("shop", "till", "nothing")})
        policy = tool.writer_policy(ACCOUNT, REGION, "shop", HERE)["Statement"][0]
        for name in names:                               # every name the command really sends is let through
            self.assertTrue(like(policy["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"][0], name), name)

    def test_the_pattern_lets_through_this_floors_project_records_and_nothing_else(self):
        from factory import app, served                  # noqa: PLC0415
        pattern = tool.writer_policy(ACCOUNT, REGION, "shop", HERE)["Statement"][0]["Condition"]["ForAllValues:StringLike"]["dynamodb:LeadingKeys"][0]
        host = app.Site(HERE).host                       # the space the floor and the command put before every name: the app's own reading of the address
        self.assertEqual((pattern, host + "|" + served.PREFIX + "*"), (PATTERN, PATTERN))
        for project in ("example/shop", "Example/Shop", "a.b/c-d", "-x/_y", "0/9", "session/x", "room/x", "house/x", "job/reading", "project/project"):
            self.assertTrue(like(pattern, host + "|" + served.key(project)), project)
        # Every other family of names the floor keeps (docs/SERVERLESS.md, "What is in the table, exactly"), and the plain ones.
        others = ["house", "usual", "attempt/" + "a" * 64, "wrong/" + "b" * 64, "session/" + "c" * 64, "refused/" + "d" * 64, "caller/" + "e" * 64, "room/example/shop",
                  "room/example/shop#123456789", "asked/example/shop/" + "f" * 64, "turns/example/shop", "asking/" + "a" * 64, "renewing/" + "b" * 64, "acting/example/shop",
                  "job/reading/example/shop", "job/cost/example/shop#1", "made/example/shop", "begun/reading/example/shop/" + "c" * 64, "progress/example/shop",
                  "projects/example/shop", "project", "Project/example/shop", "PROJECT/example/shop", " project/example/shop"]
        for name in others:
            self.assertFalse(like(pattern, host + "|" + name), name)
        for name in (served.key("example/shop"), "other.example.com|project/example/shop", f"shop0made0up.lambda-url.{REGION}.on.aws.other.example.com|project/example/shop",
                     f"x{host}|project/example/shop", f"{host}project/example/shop", f"{host}/project/example/shop"):
            self.assertFalse(like(pattern, name), name)  # another floor's records, or this floor's without its address, are not
        # A project's name cannot be made to look like another family: its record's name always begins `project/`, has
        # exactly two `/`, and no name with `|`, a third `/`, or a start of its own is a project's at all.
        for project in ("session/x", "room/x", "house/x", "usual/x", "job/reading"):
            self.assertTrue(served.key(project).startswith(served.PREFIX) and served.key(project).count("/") == 2, project)
        for crafted in ("a|b/c", "x/y|project/z", "../x", "a/b/c", "session", "/x", "x/", "", "project/"):
            self.assertIsNone(served.key(crafted), crafted)

    def test_the_conditions_hold_the_request_to_a_key_and_to_this_floors_records(self):
        statement = tool.writer_policy(ACCOUNT, REGION, "shop", f"https://{NAME}")["Statement"][0]
        self.assertEqual(statement["Condition"], {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": [f"{NAME}|project/*"]}, "Null": {"dynamodb:LeadingKeys": "false"}})
        self.assertEqual(set(statement), {"Sid", "Effect", "Action", "Resource", "Condition"})
        self.assertEqual(statement["Resource"], f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{TABLE}")      # the table, not its indexes or streams (it has none)


class TheLinkIsCheckedAsTheAppChecksIt(unittest.TestCase):
    def test_the_tool_and_the_app_agree_on_every_address(self):
        from factory import app                          # noqa: PLC0415
        samples = ["https://example.com/served/", "https://example.com", "https://example.com:8443/x?y=1#z", "https://EXAMPLE.com/", "https://xn--bcher-kva.example/",
                   "http://example.com/", "ftp://example.com/", "https://", "https:///x", "https://user@example.com/", "https://user:pw@example.com/", "https://example.com/a b",
                   "https://example.com/\\x", "https://example.com/\tx", "https://example.com/\u00e9", "https://example.com:port/", "https://[::1]/", "https://[::1/", "example.com",
                   "https://example.com/" + "a" * 480, "https://example.com/" + "a" * 481, "", "none", "https://a/", "https://example.com/%20", "https://ex ample.com/", "HTTPS://example.com/",
                   "https://example.com\x7f", "https://example.com/~x", "https://@example.com/", "https://example.com:99999/"]
        for address in samples:
            try:
                app.not_served_link(address)
                app_says = bool(address)                 # ("" is no link at all to the app; to the tool it is no address)
            except ValueError:
                app_says = False
            self.assertEqual(tool.link_fits(address), app_says, repr(address))


class AnImageWhoseVersionCannotBeRead(unittest.TestCase):
    """A floor that serves the records, running an image tagged by hand (`dev-lambda`): this tool cannot tell what that
    image serves, so it says so and changes nothing, unless --version moves it to a version it can read."""
    WORDS = ("shop runs an image whose version this tool cannot read (its tag is not three numbers, such as 0.99.0), so it cannot tell whether that image serves "
             "the projects kept as records in its store. Nothing was changed: give --version 0.99.0 or later")

    def test_version_of_reads_three_numbers_and_nothing_else(self):
        self.assertEqual((tool.version_of("0.100.0"), tool.version_of("1.2.3")), ((0, 100, 0), (1, 2, 3)))
        for text in ("dev", "dev-lambda", "", None, "0.100", "0.100.0.1", "0.100.0-rc1", "v0.100.0", "0.1x.0"):
            self.assertIsNone(tool.version_of(text), text)

    def test_update_without_a_version_is_refused_in_plain_words(self):
        for argv in (("update", "shop", "--decide", "on"), ("update", "shop", "--projects", "store"), ("update", "shop", "--not-served-link", "https://example.com/served/"),
                     ("update", "--all", "--decide", "on")):
            cloud = stored(Cloud(images=(*STORED_IMAGES, "dev-lambda")), version="dev")
            before = cloud.state()
            code, said = run(cloud, *argv)
            if argv[1] == "--all":
                self.assertIn("never for --all", said)
                continue
            self.assertEqual((code, cloud.did, cloud.state()), (2, [], before), argv)
            self.assertIn(self.WORDS, said, argv)
            self.assertNotIn("Traceback", said)

    def test_update_with_a_version_moves_it(self):
        cloud = stored(Cloud(images=(*STORED_IMAGES, "dev-lambda")), version="dev")
        code, said = run(cloud, "update", "shop", "--version", "0.100.0")
        self.assertEqual(code, 0, said)
        self.assertTrue(cloud.functions["factory-floor-shop"]["Code"]["ImageUri"].endswith(":0.100.0-lambda"))
        code, said = run(stored(Cloud(images=(*STORED_IMAGES, "dev-lambda")), version="dev"), "update", "shop", "--version", "0.98.0")
        self.assertEqual(code, 2)
        self.assertIn("shop would run version 0.98.0, which does not serve", said)

    def test_a_floor_given_its_projects_is_not_asked_its_version(self):
        cloud = Cloud(images=(*STORED_IMAGES, "dev-lambda")).function(version="dev")
        code, said = run(cloud, "update", "shop", "--decide", "on")
        self.assertEqual(code, 0, said)

    def test_list_and_writer_say_nothing_of_its_version(self):
        cloud = stored(Cloud(images=(*STORED_IMAGES, "dev-lambda")), version="dev")
        self.assertEqual(run(cloud, "list")[0], 0)
        self.assertEqual(written(cloud)[0], 0)


class AWriterForAnAddressWithAPort(unittest.TestCase):
    def test_it_is_refused_and_nothing_is_printed(self):
        cloud = stored(Cloud(images=STORED_IMAGES), FACTORY_HOSTED="https://floor.example.com:8443")
        code, out, said = written(cloud)
        self.assertEqual((code, out), (2, ""))
        self.assertIn("'https://floor.example.com:8443' is not a floor's address. Nothing was printed.", said)


if __name__ == "__main__":
    unittest.main()
