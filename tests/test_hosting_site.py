"""hosting/aws_site.py: the two static sites and the form's backend, made, published and taken away the same way
every time. AWS itself is made up here: nothing in this file reaches AWS."""
import contextlib
import hashlib
import importlib.util
import io
import json
import pathlib
import shlex
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("aws_site", ROOT / "hosting" / "aws_site.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

ACCOUNT, REGION, ZONE = "123456789012", "eu-west-2", "Z0123456789ABCDEFGHIJ"
BUCKET = f"factory-site-org-{ACCOUNT}"
OURS = [{"Key": "project", "Value": "factory"}, {"Key": "factory-site", "Value": "org"}]
CREATE = ("create", "org", "--domain", "openfactoryfloor.org", "--zone", ZONE, "--www")
CONTACT = ("contact", "org", "--zone", ZONE)
OWNER = "owner@example.net"
IDS = "repo:openfactoryfloor@365155074/factory@1474493726"          # GitHub's subject prefix that carries numeric ids
ALLOWED = {"configure get", tool.serverless.CLI_ASK, *(f"{service} {ask}" for service, asks in tool.ASKS.items() for ask in asks)}
ASKING = ("describe-", "get-", "list-", "head-")


class Done:
    def __init__(self, out="", code=0, err=""):
        self.stdout, self.returncode, self.stderr = out if isinstance(out, str) else json.dumps(out), code, err


def no(kind):
    return Done(code=254, err=f"An error occurred ({kind}) when calling an operation: no")


def untagged(part: dict) -> dict:
    """A log delivery part as AWS's get-/describe- answers give it: without its tags (only list-tags-for-resource says them)."""
    return {k: v for k, v in part.items() if k != "tags"}


def as_aws_answers(where: dict) -> dict:
    """A delivery's S3 settings as AWS gives them back: its own path in front of the suffix asked for, written with
    {account-id}; enableHiveCompatiblePath left out when it is off."""
    held = {"suffixPath": "AWSLogs/{account-id}/CloudFront/" + where["suffixPath"]}
    if where.get("enableHiveCompatiblePath"):
        held["enableHiveCompatiblePath"] = True
    return held


class Cloud:
    """As much of AWS as the tool asks of, and no more: a command it does not know fails the test. It remembers
    every command (`asked`), and those that change something (`did`)."""

    def __init__(self):
        self.asked, self.did = [], []
        self.buckets, self.objects, self.versions = {}, {}, {}
        self.oacs, self.functions, self.policies, self.dists, self.certs = {}, {}, {}, {}, {}
        self.records = {}
        self.roles, self.lambdas, self.logs, self.providers = {}, {}, {}, []
        self.identities, self.production, self.ses_sees = {}, True, True
        self.tables = {}
        self.sources, self.destinations, self.deliveries = {}, {}, {}      # CloudWatch Logs' log delivery, in us-east-1
        self.tags_unreadable = set()                     # delivery parts' ARNs whose tags AWS will not say
        self.echo = ()                                   # commands for which `aws` fails with an error line that repeats every argument it was given
        self.zone_name = "openfactoryfloor.org."
        self.cert_status = "ISSUED"
        self.cli = "aws-cli/2.43.1 Python/3.13.9 Darwin/25.1.0 exe/arm64"
        self.n = 0

    def ids(self, kind):
        self.n += 1
        return f"{kind}{self.n:012d}"

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        assert cmd[0] == "aws"
        args = list(cmd[1:-2] if cmd[-2:-1] == ["--output"] else cmd[1:])
        what = " ".join(args[:2])
        if what == "configure get":
            return Done(REGION)
        if what == tool.serverless.CLI_ASK:
            return Done(self.cli)
        assert what in ALLOWED, f"the tool asked {what}, which is not on its list"
        self.asked.append(args)
        if not args[1].startswith(ASKING):
            self.did.append(args)
            if what in self.echo:
                return Done(code=255, err="An error occurred (Made-up) when given: " + " ".join(args))

        def arg(flag, default=None):
            return args[args.index(flag) + 1] if flag in args else default
        name = what.replace(" ", "_").replace("-", "_")
        return getattr(self, name)(arg, args)

    # STS, Route 53.
    def sts_get_caller_identity(self, arg, args):
        return Done(ACCOUNT)

    def route53_get_hosted_zone(self, arg, args):
        return Done({"HostedZone": {"Id": arg("--id"), "Name": self.zone_name}})

    def route53_list_resource_record_sets(self, arg, args):
        start = arg("--start-record-name").rstrip(".").lower()
        return Done({"ResourceRecordSets": [r for (n, t), r in sorted(self.records.items()) if n >= start][:10]})

    def route53_change_resource_record_sets(self, arg, args):
        for change in json.loads(arg("--change-batch"))["Changes"]:
            record = change["ResourceRecordSet"]
            key = (record["Name"].rstrip(".").lower(), record["Type"])
            if change["Action"] == "DELETE":
                del self.records[key]
            else:
                self.records[key] = record
        return Done({"ChangeInfo": {"Status": "PENDING"}})

    # S3.
    def s3api_head_bucket(self, arg, args):
        if arg("--bucket") == "elsewhere":
            return no("403 Forbidden")
        return Done({}) if arg("--bucket") in self.buckets else no("404 Not Found")

    def s3api_get_bucket_tagging(self, arg, args):
        held = self.buckets[arg("--bucket")].get("tags")
        return Done({"TagSet": held}) if held else no("NoSuchTagSet")

    def s3api_create_bucket(self, arg, args):
        self.buckets[arg("--bucket")] = {}
        return Done({})

    def _set(key):
        def put(self, arg, args):
            self.buckets[arg("--bucket")][key] = args[-1]
            return Done({})
        return put
    s3api_put_public_access_block = _set("public")
    s3api_put_bucket_encryption = _set("encryption")
    s3api_put_bucket_versioning = _set("versioning")
    s3api_put_bucket_lifecycle_configuration = _set("lifecycle")
    s3api_put_bucket_policy = _set("policy")

    def s3api_put_bucket_tagging(self, arg, args):
        self.buckets[arg("--bucket")]["tags"] = json.loads(arg("--tagging"))["TagSet"]
        return Done({})

    def s3api_list_objects_v2(self, arg, args):
        held = self.objects.get(arg("--bucket"), {})
        return Done({"Contents": [{"Key": k, "ETag": f'"{v["md5"]}"'} for k, v in sorted(held.items())]} if held else {})

    def s3api_put_object(self, arg, args):
        data = pathlib.Path(arg("--body")).read_bytes()
        self.objects.setdefault(arg("--bucket"), {})[arg("--key")] = {"md5": hashlib.md5(data).hexdigest(), "type": arg("--content-type"), "cache": arg("--cache-control")}
        self.versions.setdefault(arg("--bucket"), []).append(arg("--key"))
        return Done({})

    def s3api_delete_objects(self, arg, args):
        for one in json.loads(arg("--delete"))["Objects"]:
            if "VersionId" in one:
                self.versions[arg("--bucket")].remove(one["Key"])
            else:
                self.objects[arg("--bucket")].pop(one["Key"], None)
        return Done({})

    def s3api_list_object_versions(self, arg, args):
        held = self.versions.get(arg("--bucket"), [])
        return Done({"Versions": [{"Key": k, "VersionId": f"v{i}"} for i, k in enumerate(held)]} if held else {})

    def s3api_get_bucket_lifecycle_configuration(self, arg, args):
        held = self.buckets[arg("--bucket")].get("lifecycle")
        return Done(json.loads(held)) if held else no("NoSuchLifecycleConfiguration")

    def s3api_delete_bucket(self, arg, args):
        assert not self.versions.get(arg("--bucket")), "a bucket is emptied before it is removed"
        del self.buckets[arg("--bucket")]
        return Done({})

    # CloudFront.
    def cloudfront_list_origin_access_controls(self, arg, args):
        return Done({"OriginAccessControlList": {"Items": list(self.oacs.values())}})

    def cloudfront_create_origin_access_control(self, arg, args):
        config = json.loads(arg("--origin-access-control-config"))
        one = {"Id": self.ids("OAC"), **config}
        self.oacs[one["Id"]] = one
        return Done({"OriginAccessControl": {"Id": one["Id"]}, "ETag": "E1"})

    def cloudfront_get_origin_access_control(self, arg, args):
        return Done({"ETag": "E1", "OriginAccessControl": {"Id": arg("--id")}})

    def cloudfront_delete_origin_access_control(self, arg, args):
        del self.oacs[arg("--id")]
        return Done({})

    def cloudfront_describe_function(self, arg, args):
        held = self.functions.get(arg("--name"))
        if held is None or (arg("--stage") == "LIVE" and held.get("live") is None):
            return no("NoSuchFunctionExists")
        comment = held["live"] if arg("--stage") == "LIVE" else held["comment"]
        return Done({"ETag": held["etag"], "FunctionSummary": {"FunctionConfig": {"Comment": comment}, "FunctionMetadata": {"FunctionARN": held["arn"]}}})

    def cloudfront_create_function(self, arg, args):
        code = pathlib.Path(arg("--function-code")[len("fileb://"):]).read_text()
        self.functions[arg("--name")] = {"etag": "F1", "comment": json.loads(arg("--function-config"))["Comment"], "live": None, "code": code,
                                         "arn": f"arn:aws:cloudfront::{ACCOUNT}:function/{arg('--name')}"}
        return Done({"ETag": "F1"})

    def cloudfront_update_function(self, arg, args):
        held = self.functions[arg("--name")]
        assert arg("--if-match") == held["etag"]
        held.update(etag=held["etag"] + "x", comment=json.loads(arg("--function-config"))["Comment"], code=pathlib.Path(arg("--function-code")[len("fileb://"):]).read_text())
        return Done({"ETag": held["etag"]})

    def cloudfront_publish_function(self, arg, args):
        held = self.functions[arg("--name")]
        assert arg("--if-match") == held["etag"]
        held["live"] = held["comment"]
        return Done({"FunctionSummary": {"FunctionMetadata": {"FunctionARN": held["arn"], "Stage": "LIVE"}}})

    def cloudfront_delete_function(self, arg, args):
        del self.functions[arg("--name")]
        return Done({})

    def cloudfront_list_response_headers_policies(self, arg, args):
        return Done({"ResponseHeadersPolicyList": {"Items": [{"Type": "custom", "ResponseHeadersPolicy": {"Id": i, "ResponseHeadersPolicyConfig": c}} for i, c in self.policies.items()]}})

    def cloudfront_create_response_headers_policy(self, arg, args):
        pid = self.ids("POL")
        self.policies[pid] = json.loads(arg("--response-headers-policy-config"))
        return Done({"ResponseHeadersPolicy": {"Id": pid}, "ETag": "P1"})

    def cloudfront_get_response_headers_policy(self, arg, args):
        return Done({"ETag": "P1", "ResponseHeadersPolicy": {"Id": arg("--id"), "ResponseHeadersPolicyConfig": self.policies[arg("--id")]}})

    def cloudfront_update_response_headers_policy(self, arg, args):
        self.policies[arg("--id")] = json.loads(arg("--response-headers-policy-config"))
        return Done({})

    def cloudfront_delete_response_headers_policy(self, arg, args):
        del self.policies[arg("--id")]
        return Done({})

    def cloudfront_list_distributions(self, arg, args):
        return Done({"DistributionList": {"Items": [{"Id": i, "ARN": d["arn"], "DomainName": d["domain"], "Comment": d["config"]["Comment"], "Status": d["status"],
                                                     "Enabled": d["config"]["Enabled"], "Aliases": d["config"]["Aliases"]} for i, d in self.dists.items()]}})

    def cloudfront_list_tags_for_resource(self, arg, args):
        d = next(d for d in self.dists.values() if d["arn"] == arg("--resource"))
        return Done({"Tags": {"Items": d["tags"]}})

    def cloudfront_create_distribution_with_tags(self, arg, args):
        given = json.loads(arg("--distribution-config-with-tags"))
        did = self.ids("E")
        self.dists[did] = {"config": given["DistributionConfig"], "tags": given["Tags"]["Items"], "arn": f"arn:aws:cloudfront::{ACCOUNT}:distribution/{did}",
                           "domain": f"d{did.lower()}.cloudfront.net", "status": "InProgress", "etag": "D1"}
        return Done({"Distribution": {"Id": did, "ARN": self.dists[did]["arn"], "DomainName": self.dists[did]["domain"]}})

    def cloudfront_get_distribution_config(self, arg, args):
        d = self.dists[arg("--id")]
        extra = {"OriginGroups": {"Quantity": 0}, "ContinuousDeploymentPolicyId": "", "Staging": False}      # AWS answers with more than it was given
        return Done({"ETag": d["etag"], "DistributionConfig": {**d["config"], **extra}})

    def cloudfront_get_distribution(self, arg, args):
        d = self.dists[arg("--id")]
        d["status"] = "Deployed"
        return Done({"ETag": d["etag"], "Distribution": {"Id": arg("--id"), "Status": d["status"]}})

    def cloudfront_update_distribution(self, arg, args):
        d = self.dists[arg("--id")]
        assert arg("--if-match") == d["etag"]
        d.update(config=json.loads(arg("--distribution-config")), etag=d["etag"] + "x", status="InProgress")
        return Done({})

    def cloudfront_delete_distribution(self, arg, args):
        d = self.dists[arg("--id")]
        assert not d["config"]["Enabled"] and d["status"] == "Deployed" and arg("--if-match") == d["etag"]
        del self.dists[arg("--id")]
        return Done({})

    def cloudfront_create_invalidation(self, arg, args):
        return Done({"Invalidation": {"Id": "I1"}})

    # ACM.
    def acm_list_certificates(self, arg, args):
        assert arg("--region") == "us-east-1"
        return Done({"CertificateSummaryList": [{"CertificateArn": a, "DomainName": c["domain"]} for a, c in self.certs.items()]})

    def acm_list_tags_for_certificate(self, arg, args):
        return Done({"Tags": self.certs[arg("--certificate-arn")]["tags"]})

    def acm_request_certificate(self, arg, args):
        assert arg("--region") == "us-east-1"
        arn = f"arn:aws:acm:us-east-1:{ACCOUNT}:certificate/{self.ids('C')}"
        given = args[args.index("--tags") + 1:args.index("--region")]
        held = [dict(p.split("=", 1) for p in t.split(",")) for t in given]
        self.certs[arn] = {"domain": arg("--domain-name"), "tags": held, "asked": 0}
        return Done({"CertificateArn": arn})

    def acm_describe_certificate(self, arg, args):
        c = self.certs[arg("--certificate-arn")]
        c["asked"] += 1
        status = self.cert_status if c["asked"] > 1 else "PENDING_VALIDATION"
        proof = {"Name": f"_abc.{c['domain']}.", "Type": "CNAME", "Value": "_xyz.acm-validations.aws."}
        return Done({"Certificate": {"Status": status, "DomainName": c["domain"], "DomainValidationOptions": [{"DomainName": c["domain"], "ResourceRecord": proof}]}})

    def acm_delete_certificate(self, arg, args):
        assert not self.dists, "a certificate is removed after the distribution that uses it"
        del self.certs[arg("--certificate-arn")]
        return Done({})

    # SES, Lambda, IAM, logs.
    def sesv2_get_account(self, arg, args):
        return Done({"ProductionAccessEnabled": self.production, "SendingEnabled": True})

    def sesv2_get_email_identity(self, arg, args):
        held = self.identities.get(arg("--email-identity"))
        if held is None:
            return no("NotFoundException")
        if self.ses_sees and all((t + "._domainkey." + arg("--email-identity")).lower() in {n for n, _ in self.records} for t in held["tokens"]):
            held["verified"] = True
        return Done({"VerifiedForSendingStatus": held["verified"], "Tags": held["tags"], "DkimAttributes": {"Tokens": held["tokens"]}})

    def sesv2_create_email_identity(self, arg, args):
        given = args[args.index("--tags") + 1:]
        self.identities[arg("--email-identity")] = {"verified": False, "tags": [dict(p.split("=", 1) for p in t.split(",")) for t in given], "tokens": ["tok1", "tok2", "tok3"]}
        return Done({"VerifiedForSendingStatus": False, "DkimAttributes": {"Tokens": ["tok1", "tok2", "tok3"]}})

    def dynamodb_describe_table(self, arg, args):
        held = self.tables.get(arg("--table-name"))
        if held is None:
            return no("ResourceNotFoundException")
        return Done({"Table": {"TableArn": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/{arg('--table-name')}", "TableStatus": "ACTIVE",
                               "KeySchema": held["keys"], "BillingModeSummary": {"BillingMode": "PAY_PER_REQUEST"}}})

    def dynamodb_list_tags_of_resource(self, arg, args):
        return Done({"Tags": self.tables[arg("--resource-arn").rsplit("/", 1)[1]]["tags"]})

    def dynamodb_describe_time_to_live(self, arg, args):
        held = self.tables[arg("--table-name")]
        return Done({"TimeToLiveDescription": {"TimeToLiveStatus": "ENABLED", "AttributeName": held["ttl"]} if held.get("ttl") else {"TimeToLiveStatus": "DISABLED"}})

    def dynamodb_create_table(self, arg, args):
        assert arg("--billing-mode") == "PAY_PER_REQUEST"
        given = args[args.index("--tags") + 1:]
        self.tables[arg("--table-name")] = {"keys": [{"AttributeName": "window", "KeyType": "HASH"}], "tags": [dict(p.split("=", 1) for p in t.split(",")) for t in given]}
        return Done({})

    def dynamodb_update_time_to_live(self, arg, args):
        self.tables[arg("--table-name")]["ttl"] = "until"
        return Done({})

    def dynamodb_delete_table(self, arg, args):
        del self.tables[arg("--table-name")]
        return Done({})

    def logs_describe_log_groups(self, arg, args):
        return Done({"logGroups": [{"logGroupName": n, **g} for n, g in self.logs.items() if n.startswith(arg("--log-group-name-prefix"))]})

    def logs_list_tags_for_resource(self, arg, args):
        """Tags, as AWS gives them: only here, never in a log group's or a delivery part's own answer. A delivery part
        is found by its ARN, as AWS finds it, in us-east-1."""
        arn = arg("--resource-arn")
        if ":log-group:" in arn:
            return Done({"tags": self.logs[arn.rsplit(":log-group:", 1)[1]]["tags"]})
        assert arg("--region") == "us-east-1"
        if arn in self.tags_unreadable:
            return no("AccessDeniedException")
        for part in (*self.sources.values(), *self.destinations.values(), *self.deliveries.values()):
            if part.get("arn") == arn:
                return Done({"tags": dict(part.get("tags") or {})})
        return no("ResourceNotFoundException")

    def logs_create_log_group(self, arg, args):
        self.logs[arg("--log-group-name")] = {"tags": dict(p.split("=", 1) for p in arg("--tags").split(","))}
        return Done({})

    def logs_put_retention_policy(self, arg, args):
        self.logs[arg("--log-group-name")]["retentionInDays"] = int(arg("--retention-in-days"))
        return Done({})

    # CloudWatch Logs' delivery: always asked of us-east-1, whatever the region.
    def logs_get_delivery_source(self, arg, args):
        assert arg("--region") == "us-east-1"
        held = self.sources.get(arg("--name"))
        return Done({"deliverySource": untagged(held)}) if held else no("ResourceNotFoundException")

    def logs_get_delivery_destination(self, arg, args):
        assert arg("--region") == "us-east-1"
        held = self.destinations.get(arg("--name"))
        return Done({"deliveryDestination": untagged(held)}) if held else no("ResourceNotFoundException")

    def logs_describe_deliveries(self, arg, args):
        assert arg("--region") == "us-east-1"
        return Done({"deliveries": [untagged(d) for d in self.deliveries.values() if d["deliverySourceName"] == arg("--delivery-source-names")]})

    def logs_put_delivery_source(self, arg, args):
        assert arg("--region") == "us-east-1" and arg("--log-type") == "ACCESS_LOGS"
        self.sources[arg("--name")] = {"name": arg("--name"), "arn": f"arn:aws:logs:us-east-1:{ACCOUNT}:delivery-source:{arg('--name')}",
                                       "resourceArns": [arg("--resource-arn")], "service": "cloudfront", "logType": "ACCESS_LOGS",
                                       "tags": dict(p.split("=", 1) for p in arg("--tags").split(","))}
        return Done({"deliverySource": untagged(self.sources[arg("--name")])})

    def logs_put_delivery_destination(self, arg, args):
        assert arg("--region") == "us-east-1"
        where = arg("--delivery-destination-configuration")
        assert where.startswith("destinationResourceArn=")
        self.destinations[arg("--name")] = {"name": arg("--name"), "arn": f"arn:aws:logs:us-east-1:{ACCOUNT}:delivery-destination:{arg('--name')}",
                                            "deliveryDestinationType": "S3", "outputFormat": arg("--output-format"),
                                            "deliveryDestinationConfiguration": {"destinationResourceArn": where.split("=", 1)[1]},
                                            "tags": dict(p.split("=", 1) for p in arg("--tags").split(","))}
        return Done({"deliveryDestination": untagged(self.destinations[arg("--name")])})

    def logs_create_delivery(self, arg, args):
        assert arg("--region") == "us-east-1"
        assert arg("--delivery-source-name") in self.sources
        assert any(d["arn"] == arg("--delivery-destination-arn") for d in self.destinations.values())
        fields = args[args.index("--record-fields") + 1:args.index("--s3-delivery-configuration")]
        where = json.loads(arg("--s3-delivery-configuration"))
        did = self.ids("dlv")
        self.deliveries[did] = {"id": did, "arn": f"arn:aws:logs:us-east-1:{ACCOUNT}:delivery:{did}", "deliverySourceName": arg("--delivery-source-name"),
                                "deliveryDestinationArn": arg("--delivery-destination-arn"), "deliveryDestinationType": "S3", "recordFields": fields,
                                "s3DeliveryConfiguration": as_aws_answers(where),
                                "tags": dict(p.split("=", 1) for p in arg("--tags").split(","))}
        return Done({"delivery": untagged(self.deliveries[did])})

    def logs_update_delivery_configuration(self, arg, args):
        held = self.deliveries[arg("--id")]
        held["recordFields"] = args[args.index("--record-fields") + 1:args.index("--s3-delivery-configuration")]
        held["s3DeliveryConfiguration"] = as_aws_answers(json.loads(arg("--s3-delivery-configuration")))
        return Done({})

    def logs_delete_delivery(self, arg, args):
        del self.deliveries[arg("--id")]
        return Done({})

    def logs_delete_delivery_source(self, arg, args):
        assert not any(d["deliverySourceName"] == arg("--name") for d in self.deliveries.values()), "the delivery goes first"
        del self.sources[arg("--name")]
        return Done({})

    def logs_delete_delivery_destination(self, arg, args):
        held = self.destinations[arg("--name")]
        assert not any(d["deliveryDestinationArn"] == held["arn"] for d in self.deliveries.values()), "the delivery goes first"
        del self.destinations[arg("--name")]
        return Done({})

    def iam_get_role(self, arg, args):
        role = self.roles.get(arg("--role-name"))
        return Done({"Role": {"Arn": role["arn"], "Tags": role["tags"], "AssumeRolePolicyDocument": role["trust"]}}) if role else no("NoSuchEntity")

    def iam_list_role_policies(self, arg, args):
        return Done({"PolicyNames": sorted(self.roles[arg("--role-name")]["inline"])})

    def iam_list_attached_role_policies(self, arg, args):
        return Done({"AttachedPolicies": self.roles[arg("--role-name")].get("attached", [])})

    def iam_create_role(self, arg, args):
        self.roles[arg("--role-name")] = {"arn": f"arn:aws:iam::{ACCOUNT}:role/{arg('--role-name')}", "tags": json.loads(arg("--tags")),
                                          "trust": json.loads(arg("--assume-role-policy-document")), "inline": {}}
        return Done({"Role": {"Arn": self.roles[arg("--role-name")]["arn"]}})

    def iam_update_assume_role_policy(self, arg, args):
        self.roles[arg("--role-name")]["trust"] = json.loads(arg("--policy-document"))
        return Done({})

    def iam_put_role_policy(self, arg, args):
        self.roles[arg("--role-name")]["inline"][arg("--policy-name")] = json.loads(arg("--policy-document"))
        return Done({})

    def iam_delete_role_policy(self, arg, args):
        del self.roles[arg("--role-name")]["inline"][arg("--policy-name")]
        return Done({})

    def iam_delete_role(self, arg, args):
        assert not self.roles[arg("--role-name")]["inline"]
        del self.roles[arg("--role-name")]
        return Done({})

    def iam_list_open_id_connect_providers(self, arg, args):
        return Done({"OpenIDConnectProviderList": [{"Arn": a} for a in self.providers]})

    def iam_create_open_id_connect_provider(self, arg, args):
        arn = f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com"
        self.providers.append(arn)
        return Done({"OpenIDConnectProviderArn": arn})

    def lambda_get_function(self, arg, args):
        fn = self.lambdas.get(arg("--function-name"))
        return Done({"Configuration": fn["config"], "Tags": fn["tags"]}) if fn else no("ResourceNotFoundException")

    def lambda_get_function_configuration(self, arg, args):
        if arg("--function-name") not in self.lambdas:
            return no("ResourceNotFoundException")
        return Done({**self.lambdas[arg("--function-name")]["config"], "State": "Active", "LastUpdateStatus": "Successful"})

    def lambda_create_function(self, arg, args):
        data = pathlib.Path(arg("--zip-file")[len("fileb://"):]).read_bytes()
        import base64
        self.lambdas[arg("--function-name")] = {"config": {"FunctionName": arg("--function-name"), "Runtime": arg("--runtime"), "MemorySize": int(arg("--memory-size")),
                                                           "Timeout": int(arg("--timeout")), "Architectures": [arg("--architectures")], "PackageType": "Zip", "Role": arg("--role"),
                                                           "Environment": json.loads(arg("--environment")), "CodeSha256": base64.b64encode(hashlib.sha256(data).digest()).decode()},
                                                "tags": dict(p.split("=", 1) for p in arg("--tags").split(",")), "url": None, "policy": [], "copies": None, "zip": data}
        return Done({})

    def lambda_update_function_code(self, arg, args):
        import base64
        data = pathlib.Path(arg("--zip-file")[len("fileb://"):]).read_bytes()
        self.lambdas[arg("--function-name")]["config"]["CodeSha256"] = base64.b64encode(hashlib.sha256(data).digest()).decode()
        return Done({})

    def lambda_update_function_configuration(self, arg, args):
        self.lambdas[arg("--function-name")]["config"]["Environment"] = json.loads(arg("--environment"))
        for flag, key in (("--memory-size", "MemorySize"), ("--timeout", "Timeout")):
            if arg(flag):
                self.lambdas[arg("--function-name")]["config"][key] = int(arg(flag))
        return Done({})

    def lambda_put_function_concurrency(self, arg, args):
        self.lambdas[arg("--function-name")]["copies"] = int(arg("--reserved-concurrent-executions"))
        return Done({})

    def lambda_get_function_url_config(self, arg, args):
        fn = self.lambdas.get(arg("--function-name"))
        return Done({"FunctionUrl": fn["url"]}) if fn and fn["url"] else no("ResourceNotFoundException")

    def lambda_create_function_url_config(self, arg, args):
        assert arg("--auth-type") == "NONE" and "--cors" not in args
        fn = self.lambdas[arg("--function-name")]
        assert fn["copies"] == tool.CONTACT_COPIES, "never public without its limit"
        fn["url"] = f"https://form0made0up.lambda-url.{REGION}.on.aws/"
        return Done({"FunctionUrl": fn["url"]})

    def lambda_get_policy(self, arg, args):
        fn = self.lambdas.get(arg("--function-name"))
        return Done({"Policy": json.dumps({"Statement": [{"Sid": s} for s in fn["policy"]]})}) if fn and fn["policy"] else no("ResourceNotFoundException")

    def lambda_add_permission(self, arg, args):
        self.lambdas[arg("--function-name")]["policy"].append(arg("--statement-id"))
        return Done({})

    def lambda_delete_function_url_config(self, arg, args):
        self.lambdas[arg("--function-name")]["url"] = None
        return Done({})

    def lambda_delete_function(self, arg, args):
        assert not self.lambdas[arg("--function-name")]["url"], "its address goes first"
        del self.lambdas[arg("--function-name")]
        return Done({})


class Typed(io.StringIO):
    def isatty(self):
        return False


def run(cloud, *argv, env=None, stdin=""):
    out, err = io.StringIO(), io.StringIO()
    aws = tool.Aws(run=cloud, say=lambda t: print(t, file=out), sleep=lambda s: None)
    with mock.patch.dict("os.environ", {"AWS_REGION": REGION, **(env or {})}), contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
        code = tool.main(list(argv), aws=aws, stdin=Typed(stdin))
    return code, out.getvalue(), err.getvalue()


def made(cloud):
    cloud.records[("openfactoryfloor.org", "MX")] = {"Name": "openfactoryfloor.org.", "Type": "MX", "ResourceRecords": [{"Value": "10 mail.example"}]}
    code, out, err = run(cloud, *CREATE)
    assert code == 0, err
    return out


class Create(unittest.TestCase):
    def test_a_first_create_makes_everything_private_and_narrow(self):
        cloud = Cloud()
        out = made(cloud)
        bucket = cloud.buckets[BUCKET]
        self.assertEqual(bucket["public"], "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
        self.assertEqual(bucket["versioning"], "Status=Enabled")
        self.assertIn("AES256", bucket["encryption"])
        self.assertEqual(bucket["tags"], OURS)
        (did, dist), = cloud.dists.items()
        policy = json.loads(bucket["policy"])
        reader, tls = policy["Statement"]
        self.assertEqual(reader["Principal"], {"Service": "cloudfront.amazonaws.com"})
        self.assertEqual(reader["Action"], "s3:GetObject")
        self.assertEqual(reader["Condition"], {"StringEquals": {"AWS:SourceArn": dist["arn"]}})
        self.assertEqual((tls["Effect"], tls["Condition"]), ("Deny", {"Bool": {"aws:SecureTransport": "false"}}))
        config = dist["config"]
        self.assertEqual(config["Aliases"]["Items"], ["openfactoryfloor.org", "www.openfactoryfloor.org"])
        self.assertEqual(config["ViewerCertificate"]["MinimumProtocolVersion"], "TLSv1.2_2021")
        self.assertEqual(config["DefaultCacheBehavior"]["ViewerProtocolPolicy"], "redirect-to-https")
        self.assertTrue(config["DefaultCacheBehavior"]["Compress"])
        self.assertEqual(config["HttpVersion"], "http2and3")
        self.assertEqual(config["DefaultRootObject"], "index.html")
        self.assertEqual({e["ErrorCode"]: e["ResponsePagePath"] for e in config["CustomErrorResponses"]["Items"]}, {403: "/404.html", 404: "/404.html"})
        self.assertEqual(config["Origins"]["Items"][0]["DomainName"], f"{BUCKET}.s3.{REGION}.amazonaws.com")
        self.assertEqual(dist["tags"], OURS)
        self.assertIn("openfactoryfloor.org", out)
        # The DNS: the proof for the certificate, then A and AAAA for both names, at the distribution; the MX left alone.
        self.assertIn(("_abc.openfactoryfloor.org", "CNAME"), cloud.records)
        for host in ("openfactoryfloor.org", "www.openfactoryfloor.org"):
            for kind in ("A", "AAAA"):
                self.assertEqual(cloud.records[(host, kind)]["AliasTarget"]["DNSName"], dist["domain"])
        self.assertIn(("openfactoryfloor.org", "MX"), cloud.records)

    def test_the_headers_and_the_function(self):
        cloud = Cloud()
        made(cloud)
        (policy,) = cloud.policies.values()
        security = policy["SecurityHeadersConfig"]
        self.assertEqual(security["FrameOptions"]["FrameOption"], "DENY")
        self.assertTrue(security["ContentTypeOptions"]["Override"])
        self.assertGreaterEqual(security["StrictTransportSecurity"]["AccessControlMaxAgeSec"], 31536000)
        self.assertEqual(security["ReferrerPolicy"]["ReferrerPolicy"], "strict-origin-when-cross-origin")
        csp = security["ContentSecurityPolicy"]["ContentSecurityPolicy"]
        for rule in ("default-src 'none'", "script-src 'self'", "style-src 'self'", "frame-ancestors 'none'", "form-action 'none'", "base-uri 'none'", "connect-src 'self';"):
            self.assertIn(rule, csp)
        self.assertNotIn("lambda-url", csp)
        self.assertEqual(csp, "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; media-src 'self'; font-src 'self'; manifest-src 'self'; "
                              "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; upgrade-insecure-requests")
        self.assertNotIn("unsafe", csp)
        (fn,) = cloud.functions.values()
        self.assertEqual(fn["live"], fn["comment"])                      # published, not only written
        self.assertIn("'https://openfactoryfloor.org' + uri", fn["code"])
        self.assertIn("uri + 'index.html'", fn["code"])
        self.assertLess(fn["code"].index("'/api/'"), fn["code"].index("index.html"))      # /api/… is left alone, first
        self.assertEqual(fn["code"].count("+ query(request.querystring)"), 2)               # both redirects keep the query string

    def test_create_twice_changes_nothing(self):
        cloud = Cloud()
        made(cloud)
        before = len(cloud.did)
        def held():
            certs = {a: {k: v for k, v in c.items() if k != "asked"} for a, c in cloud.certs.items()}
            return json.dumps([cloud.buckets, cloud.dists, cloud.policies, cloud.functions, cloud.oacs, certs, sorted(cloud.records)], sort_keys=True, default=str)
        state = held()
        code, out, err = run(cloud, *CREATE)
        self.assertEqual(code, 0, err)
        changing = [" ".join(a[:2]) for a in cloud.did[before:]]
        for what in changing:                            # the bucket's settings are written again, as this tool makes them; nothing is made again
            self.assertTrue(what.startswith("s3api put-"), what)
        self.assertEqual(state, held())
        self.assertEqual(len(cloud.dists), 1)
        self.assertEqual(len(cloud.certs), 1)

    def test_a_distribution_changed_by_hand_is_put_back(self):
        cloud = Cloud()
        made(cloud)
        (dist,) = cloud.dists.values()
        dist["config"]["DefaultCacheBehavior"]["ViewerProtocolPolicy"] = "allow-all"
        code, out, err = run(cloud, *CREATE)
        self.assertEqual(code, 0, err)
        self.assertEqual(dist["config"]["DefaultCacheBehavior"]["ViewerProtocolPolicy"], "redirect-to-https")
        self.assertEqual(dist["config"]["CallerReference"], "factory-site-org")

    def test_a_certificate_not_yet_issued_is_carried_on_with(self):
        cloud = Cloud()
        cloud.cert_status = "PENDING_VALIDATION"
        code, out, err = run(cloud, *CREATE)
        self.assertEqual(code, 2)
        self.assertIn("run `create` again", err.lower().replace("run `create` again", "run `create` again"))
        self.assertEqual(cloud.dists, {})
        cloud.cert_status = "ISSUED"
        code, out, err = run(cloud, *CREATE)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(cloud.certs), 1)                            # the same one, not another

    def refused(self, cloud, words):
        before = len(cloud.did)
        code, out, err = run(cloud, *CREATE)
        self.assertEqual(code, 2)
        self.assertIn(words, err)
        self.assertEqual(cloud.did[before:], [], "nothing is changed when something is refused")

    def test_what_is_not_its_own_is_never_taken_over(self):
        cloud = Cloud()
        cloud.buckets[BUCKET] = {"tags": [{"Key": "owner", "Value": "someone"}]}
        self.refused(cloud, "did not make")
        cloud = Cloud()
        cloud.oacs["X"] = {"Id": "X", "Name": "factory-site-org", "Description": "somebody's", "OriginAccessControlOriginType": "s3", "SigningBehavior": "always"}
        self.refused(cloud, "origin access control")
        cloud = Cloud()
        cloud.functions["factory-site-org"] = {"etag": "1", "comment": "mine", "live": "mine", "arn": "x"}
        self.refused(cloud, "CloudFront function")
        cloud = Cloud()
        cloud.policies["P"] = {"Name": "factory-site-org", "Comment": "mine"}
        self.refused(cloud, "response-headers policy")
        cloud = Cloud()
        cloud.dists["E9"] = {"config": {"Comment": "factory-site org", "Enabled": True, "Aliases": {"Items": []}}, "tags": [], "arn": "arn:x", "domain": "x.cloudfront.net", "status": "Deployed", "etag": "1"}
        self.refused(cloud, "not tagged as this tool's")

    def test_dns_records_that_are_somebody_elses_stop_it(self):
        cloud = Cloud()
        cloud.records[("www.openfactoryfloor.org", "CNAME")] = {"Name": "www.openfactoryfloor.org.", "Type": "CNAME", "ResourceRecords": [{"Value": "elsewhere.example"}]}
        self.refused(cloud, "does not point at this site")
        cloud = Cloud()
        cloud.records[("openfactoryfloor.org", "A")] = {"Name": "openfactoryfloor.org.", "Type": "A", "ResourceRecords": [{"Value": "192.0.2.1"}]}
        self.refused(cloud, "does not point at this site")

    def test_the_wrong_zone_stops_it(self):
        cloud = Cloud()
        cloud.zone_name = "example.org."
        self.refused(cloud, "not openfactoryfloor.org")

    def test_words_are_checked_before_anything_is_asked(self):
        for argv in (("create", "Org", "--domain", "openfactoryfloor.org", "--zone", ZONE), ("create", "org", "--domain", "https://x.org", "--zone", ZONE),
                     ("create", "org", "--domain", "www.x.org", "--zone", ZONE), ("create", "org", "--domain", "x.org", "--zone", "nope"),
                     ("contact", "org", "--zone", "nope")):
            cloud = Cloud()
            code, _, err = run(cloud, *argv)
            self.assertEqual(code, 2, argv)
            self.assertEqual(cloud.asked, [], argv)

    def test_plan_asks_nothing(self):
        cloud = Cloud()
        for argv in (CREATE, CONTACT, ("publisher", "org", "--repo", "openfactoryfloor/factory"), ("publish", "org", "--from", str(ROOT / "site" / "src"), "--plan")):
            code, out, err = run(cloud, *argv, *(("--plan",) if "--plan" not in argv else ()))
            self.assertEqual(cloud.asked, [], argv)
        code, out, err = run(cloud, *CREATE, "--plan")
        self.assertEqual(code, 0, err)
        self.assertIn("NOTHING IS ASKED OF AWS", out)
        self.assertIn("aws cloudfront create-distribution-with-tags", out)
        self.assertIn("aws acm request-certificate", out)
        for line in out.splitlines():
            if line.strip()[:4].rstrip(".").isdigit():
                words = shlex.split(line.split(". aws ", 1)[1])
                self.assertIn(" ".join(words[:2]), ALLOWED)


    def test_only_a_site_that_plays_a_clip_may_load_media_and_only_its_own(self):
        org, com = tool.csp("org"), tool.csp("com")
        self.assertEqual(tool.PLAYS_CLIPS, {"org"})
        self.assertIn("media-src 'self';", org)
        self.assertNotIn("media-src", com)
        self.assertEqual(org.replace("media-src 'self'; ", ""), com, "nothing else differs, and nothing else is loosened")
        for rule in ("default-src 'none'", "img-src 'self'", "script-src 'self'", "connect-src 'self'"):
            self.assertIn(rule, com)
        for site in ("org", "com", "anything"):
            self.assertNotIn("*", tool.csp(site))
            self.assertNotIn("http", tool.csp(site).replace("upgrade-insecure-requests", ""))
        self.assertEqual(tool.headers_policy("com")["SecurityHeadersConfig"]["ContentSecurityPolicy"]["ContentSecurityPolicy"], com)

    def test_create_again_rewrites_the_headers_of_a_site_made_before_clips(self):
        # A site made before the .org played a clip has the policy without media-src; `create` run again puts it right
        # in place, and that is the one step publishing cannot do (docs/SITES.md).
        cloud = Cloud()
        made(cloud)
        (pid,) = cloud.policies
        old = tool.csp("org").replace("media-src 'self'; ", "")
        cloud.policies[pid]["SecurityHeadersConfig"]["ContentSecurityPolicy"]["ContentSecurityPolicy"] = old
        code, out, err = run(cloud, *CREATE)
        self.assertEqual(code, 0, err)
        self.assertIn("Rewrote the site's response headers as this tool makes them.", out)
        self.assertEqual(cloud.policies[pid]["SecurityHeadersConfig"]["ContentSecurityPolicy"]["ContentSecurityPolicy"], tool.csp("org"))
        before = len([a for a in cloud.did if a[:2] == ["cloudfront", "update-response-headers-policy"]])
        code, out, err = run(cloud, *CREATE)
        self.assertNotIn("Rewrote", out)                                  # as it should be: left alone
        self.assertEqual(len([a for a in cloud.did if a[:2] == ["cloudfront", "update-response-headers-policy"]]), before)

    @unittest.skipUnless(shutil.which("node"), "needs node to run the CloudFront function")
    def test_the_function_leaves_a_clip_alone(self):
        # A clip's address ends in a file's name: the function neither adds index.html nor redirects it, and passes the
        # request (with any Range header, which CloudFront and S3 answer themselves) on as it came.
        code = tool.function_code("openfactoryfloor.org") + """
const out = handler({request: {uri: process.argv[process.argv.length - 1], querystring: {}, headers: {host: {value: 'openfactoryfloor.org'}, range: {value: 'bytes=0-'}}}});
console.log(JSON.stringify(out));"""
        for uri in ("/clips/transit-light.0123456789.mp4", "/clips/transit-light.0123456789.webm"):
            got = json.loads(subprocess.run(["node", "-e", code, "--", uri], capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1])
            self.assertEqual(got["uri"], uri)
            self.assertEqual(got["headers"]["range"]["value"], "bytes=0-")
            self.assertNotIn("statusCode", got)


    @unittest.skipUnless(shutil.which("node"), "needs node to run the CloudFront function")
    def test_the_function_leaves_the_markdown_and_llms_files_alone(self):
        # /llms.txt and a page's Markdown version (/guides/setup.md) end in a file's name: served as they are, never
        # sent to /guides/setup.md/ or given index.html. The page itself still is.
        code = tool.function_code("openfactoryfloor.org") + """
const out = handler({request: {uri: process.argv[process.argv.length - 1], querystring: {}, headers: {host: {value: 'openfactoryfloor.org'}}}});
console.log(JSON.stringify(out));"""
        for uri in ("/llms.txt", "/llms-full.txt", "/index.md", "/guides.md", "/guides/setup.md"):
            got = json.loads(subprocess.run(["node", "-e", code, "--", uri], capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1])
            self.assertEqual(got["uri"], uri)
            self.assertNotIn("statusCode", got)
        got = json.loads(subprocess.run(["node", "-e", code, "--", "/guides/setup"], capture_output=True, text=True, check=True).stdout.strip().splitlines()[-1])
        self.assertEqual(got["statusCode"], 301)


class Publish(unittest.TestCase):
    def site(self, files):
        where = tempfile.TemporaryDirectory()
        self.addCleanup(where.cleanup)
        root = pathlib.Path(where.name)
        for name, data in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)
        return root

    def test_publish_sends_what_changed_with_the_right_headers_and_removes_what_is_gone(self):
        cloud = Cloud()
        made(cloud)
        (did,) = cloud.dists
        root = self.site({"index.html": b"<h1>home</h1>", "404.html": b"lost", "style.0123456789.css": b"body{}", "guides/setup/index.html": b"setup",
                          "favicon.svg": b"<svg/>", "sitemap.xml": b"<x/>", "robots.txt": b"ok", "llms.txt": b"# x", "guides/setup.md": b"# Setup",
                          "clips/transit-light.0123456789.mp4": b"mp4", "clips/transit-light.0123456789.webm": b"webm"})
        code, out, err = run(cloud, "publish", "org", "--from", str(root))
        self.assertEqual(code, 0, err)
        held = cloud.objects[BUCKET]
        self.assertEqual(held["index.html"]["type"], "text/html; charset=utf-8")
        self.assertEqual(held["index.html"]["cache"], tool.SHORT)
        self.assertEqual(held["style.0123456789.css"]["cache"], tool.LONG)
        self.assertEqual(held["style.0123456789.css"]["type"], "text/css; charset=utf-8")
        self.assertEqual(held["favicon.svg"]["type"], "image/svg+xml")
        # The files for agents are text, and named the same whatever they hold: cached as pages are, never for a year.
        self.assertEqual(held["llms.txt"]["type"], "text/plain; charset=utf-8")
        self.assertEqual(held["guides/setup.md"]["type"], "text/markdown; charset=utf-8")
        for name in ("llms.txt", "guides/setup.md", "robots.txt"):
            self.assertEqual(held[name]["cache"], tool.SHORT, name)
        for clip, kind in (("clips/transit-light.0123456789.mp4", "video/mp4"), ("clips/transit-light.0123456789.webm", "video/webm")):
            self.assertEqual(held[clip]["type"], kind)
            self.assertEqual(held[clip]["cache"], tool.LONG)               # fingerprinted: a year, and never asked again
        puts = [a[a.index("--key") + 1] for a in cloud.did if a[:2] == ["s3api", "put-object"]]
        self.assertEqual(set(puts[:3]), {"style.0123456789.css", "clips/transit-light.0123456789.mp4", "clips/transit-light.0123456789.webm"})   # what pages name goes first...
        self.assertTrue(all(k.endswith(".html") for k in puts[-3:]))     # ...and the pages last
        self.assertEqual(sum(1 for a in cloud.did if a[:2] == ["cloudfront", "create-invalidation"]), 1)
        # Again, with one page changed and one gone: only that is sent, and the other removed.
        (root / "guides/setup/index.html").unlink()
        (root / "index.html").write_bytes(b"<h1>new</h1>")
        before, asked = len(cloud.did), len(cloud.asked)
        code, out, err = run(cloud, "publish", "org", "--from", str(root), "--bucket", BUCKET, "--distribution", did)
        self.assertEqual(code, 0, err)
        now = [" ".join(a[:2]) for a in cloud.did[before:]]
        self.assertEqual(now, ["s3api put-object", "s3api delete-objects", "cloudfront create-invalidation"])
        self.assertNotIn("guides/setup/index.html", cloud.objects[BUCKET])
        # With the two ids given, nothing else is looked up: the publisher role may do nothing else.
        looked = [" ".join(a[:2]) for a in cloud.asked[asked:] if a[1].startswith(ASKING)]
        self.assertEqual(looked, ["sts get-caller-identity", "s3api get-bucket-tagging", "s3api list-objects-v2"])      # (who is asking needs no leave)
        before = len(cloud.did)
        code, out, _ = run(cloud, "publish", "org", "--from", str(root), "--bucket", BUCKET, "--distribution", did)
        self.assertEqual(cloud.did[before:], [])
        self.assertIn("nothing has changed", out)

    def test_publish_writes_only_to_the_sites_own_bucket(self):
        cloud = Cloud()
        made(cloud)
        (did,) = cloud.dists
        com = f"factory-site-com-{ACCOUNT}"
        cloud.buckets[com] = {"tags": [{"Key": "project", "Value": "factory"}, {"Key": "factory-site", "Value": "com"}]}
        cloud.buckets["somebody-elses"] = {"tags": [{"Key": "owner", "Value": "someone"}]}
        cloud.objects["somebody-elses"] = {"keep.txt": {"md5": "x"}}
        root = self.site({"index.html": b"x", "404.html": b"x"})
        for other in (com, "somebody-elses"):
            before = len(cloud.did)
            code, _, err = run(cloud, "publish", "org", "--from", str(root), "--bucket", other, "--distribution", did)
            self.assertEqual(code, 2, other)
            self.assertIn("Nothing was written or removed", err)
            self.assertEqual(cloud.did[before:], [])
        self.assertEqual(cloud.objects["somebody-elses"], {"keep.txt": {"md5": "x"}})
        cloud.buckets[BUCKET]["tags"] = []                                    # its own name, but no longer tagged as the site's
        self.assertEqual(run(cloud, "publish", "org", "--from", str(root), "--bucket", BUCKET, "--distribution", did)[0], 2)

    def test_publish_refuses_what_is_not_a_built_site(self):
        cloud = Cloud()
        made(cloud)
        for files in ({"page.html": b"x"}, {"index.html": b"x", "404.html": b"x", "thing.exe": b"x"}):
            code, _, err = run(cloud, "publish", "org", "--from", str(self.site(files)))
            self.assertEqual(code, 2, files)
        self.assertFalse(cloud.objects)

    def test_publish_before_create_stops(self):
        cloud = Cloud()
        code, _, err = run(cloud, "publish", "org", "--from", str(self.site({"index.html": b"x", "404.html": b"x"})))
        self.assertEqual(code, 2)
        self.assertIn("no site called org", err)


def with_form(cloud=None):
    cloud = cloud or Cloud()
    made(cloud)
    code, out, err = run(cloud, *CONTACT)
    assert code == 0, err
    return cloud, out


def the_secret(cloud):
    return cloud.lambdas["factory-site-org-contact"]["config"]["Environment"]["Variables"]["ORIGIN_SECRET"]


class Contact(unittest.TestCase):
    def test_the_form_backend_is_exactly_as_narrow_as_said(self):
        cloud, out = with_form()
        role = cloud.roles["factory-site-org-contact"]
        fn = cloud.lambdas["factory-site-org-contact"]
        self.assertEqual(sorted(role["inline"]), ["count-own-messages", "send-as-contact", "write-own-log"])
        self.assertEqual(role["inline"]["count-own-messages"]["Statement"], [{"Effect": "Allow", "Action": "dynamodb:UpdateItem",
                                                                              "Resource": f"arn:aws:dynamodb:{REGION}:{ACCOUNT}:table/factory-site-org-contact"}])
        self.assertEqual(role["inline"]["send-as-contact"]["Statement"], [{"Effect": "Allow", "Action": "ses:SendEmail",
                                                                           "Resource": f"arn:aws:ses:{REGION}:{ACCOUNT}:identity/openfactoryfloor.org",
                                                                           "Condition": {"StringEquals": {"ses:FromAddress": "contact@openfactoryfloor.org"}}}])
        self.assertEqual(role["inline"]["write-own-log"]["Statement"], [{"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                                                                         "Resource": f"arn:aws:logs:{REGION}:{ACCOUNT}:log-group:/aws/lambda/factory-site-org-contact:*"}])
        self.assertEqual(role["trust"]["Statement"][0]["Principal"], {"Service": "lambda.amazonaws.com"})
        self.assertEqual(role["trust"]["Statement"][0]["Condition"], {"StringEquals": {"aws:SourceAccount": ACCOUNT}})
        config = fn["config"]
        self.assertEqual((config["Architectures"], config["MemorySize"], config["Timeout"], config["Runtime"]), (["arm64"], 256, 10, "python3.13"))
        self.assertEqual(fn["copies"], 3)
        env = config["Environment"]["Variables"]
        self.assertEqual(set(env), {"ORIGIN_SECRET", "SITE_DOMAIN", "TABLE_NAME", "PER_HOUR", "PER_DAY"})      # no recipient: the tool is never given one
        self.assertEqual((env["TABLE_NAME"], env["PER_HOUR"], env["PER_DAY"]), ("factory-site-org-contact", "20", "100"))
        table = cloud.tables["factory-site-org-contact"]
        self.assertEqual((table["tags"], table["ttl"]), (OURS, "until"))
        self.assertIn("at most 20 emails an hour and 100 a day", out)
        self.assertNotIn("neither", out)
        self.assertEqual(env["SITE_DOMAIN"], "openfactoryfloor.org")
        self.assertGreaterEqual(len(env["ORIGIN_SECRET"]), 60)
        self.assertEqual(fn["policy"], ["FunctionURLAllowInvokeAction", "FunctionURLAllowPublicAccess"])
        self.assertEqual(cloud.logs["/aws/lambda/factory-site-org-contact"]["retentionInDays"], 90)
        self.assertIn("python3 hosting/aws_site.py recipient org", out)
        import zipfile
        self.assertEqual(zipfile.ZipFile(io.BytesIO(fn["zip"])).namelist(), ["handler.py"])

    def test_ses_identity_and_its_dkim_records(self):
        cloud, out = with_form()
        identity = cloud.identities["openfactoryfloor.org"]
        self.assertEqual(identity["tags"], OURS)
        self.assertTrue(identity["verified"])
        for token in identity["tokens"]:
            record = cloud.records[(f"{token}._domainkey.openfactoryfloor.org", "CNAME")]
            self.assertEqual(record["ResourceRecords"], [{"Value": f"{token}.dkim.amazonses.com"}])
        self.assertNotIn("SANDBOX", out)

    def test_not_yet_verified_and_the_sandbox_are_said_plainly(self):
        cloud = Cloud()
        cloud.ses_sees, cloud.production = False, False
        made(cloud)
        code, out, err = run(cloud, *CONTACT)
        self.assertEqual(code, 0, err)
        self.assertIn("has not yet verified openfactoryfloor.org", out)
        self.assertIn("SANDBOX", out)
        self.assertIn("Request production access", out)

    def test_the_distribution_sends_only_api_contact_to_it_with_the_secret(self):
        cloud, _ = with_form()
        (dist,) = cloud.dists.values()
        config = dist["config"]
        origin = next(o for o in config["Origins"]["Items"] if o["Id"] == "contact")
        self.assertEqual(origin["DomainName"], f"form0made0up.lambda-url.{REGION}.on.aws")
        self.assertEqual(origin["CustomOriginConfig"]["OriginProtocolPolicy"], "https-only")
        self.assertEqual(origin["CustomHeaders"]["Items"], [{"HeaderName": "x-origin-secret", "HeaderValue": the_secret(cloud)}])
        (behaviour,) = config["CacheBehaviors"]["Items"]
        self.assertEqual(behaviour["PathPattern"], "/api/contact")
        self.assertEqual(behaviour["TargetOriginId"], "contact")
        self.assertEqual(behaviour["ViewerProtocolPolicy"], "https-only")
        self.assertIn("POST", behaviour["AllowedMethods"]["Items"])
        self.assertEqual(behaviour["CachePolicyId"], tool.CACHING_DISABLED)
        self.assertEqual(behaviour["OriginRequestPolicyId"], tool.ALL_BUT_HOST)          # every header but Host
        self.assertEqual(behaviour["FunctionAssociations"], {"Quantity": 0})          # the page function never runs on it
        site = next(o for o in config["Origins"]["Items"] if o["Id"] == "site")
        self.assertNotIn("CustomHeaders", {k: v for k, v in site.items() if v != {"Quantity": 0}})

    def test_the_secret_is_never_shown(self):
        cloud, out = with_form()
        secret = the_secret(cloud)
        texts = [out]
        for argv in (CONTACT, ("list",), CREATE, ("delete", "org")):
            texts.extend(run(cloud, *argv)[1:])
        code, out2, err = run(cloud, "recipient", "org", stdin=OWNER + "\n")
        texts += [out2, err]
        # A failure on the way: AWS's own words repeat what it was given, and the tool's message still does not.
        original = cloud.cloudfront_update_distribution

        def failing(arg, args):
            return Done(code=255, err=f"An error occurred (InvalidArgument): bad header value {the_secret(cloud)}")
        cloud.cloudfront_update_distribution = failing
        (dist,) = cloud.dists.values()
        dist["config"]["CacheBehaviors"] = {"Quantity": 0, "Items": []}              # so contact has something to put back
        code, out3, err3 = run(cloud, *CONTACT)
        self.assertEqual(code, 2)
        texts += [out3, err3]
        cloud.cloudfront_update_distribution = original
        for text in texts:
            self.assertNotIn(secret, text)
        self.assertIn("(not shown)", err3)
        code, out4, err4 = run(cloud, *CONTACT, "--plan")
        self.assertNotIn(secret, out4 + err4)

    def test_contact_twice_keeps_the_secret_and_the_recipient(self):
        cloud, _ = with_form()
        run(cloud, "recipient", "org", stdin=OWNER + "\n")
        secret = the_secret(cloud)
        before = len(cloud.did)
        code, out, err = run(cloud, *CONTACT)
        self.assertEqual(code, 0, err)
        self.assertEqual(the_secret(cloud), secret)
        self.assertEqual(cloud.lambdas["factory-site-org-contact"]["config"]["Environment"]["Variables"]["RECIPIENT"], OWNER)
        again = sorted({" ".join(a[:2]) for a in cloud.did[before:]})
        self.assertEqual(again, ["iam put-role-policy", "iam update-assume-role-policy", "lambda put-function-concurrency"])
        self.assertEqual(len(cloud.tables), 1)
        self.assertIn("The recipient is set.", out)
        self.assertNotIn(OWNER, out + err)

    def test_create_again_repairs_the_distributions_copy_of_the_secret(self):
        cloud, _ = with_form()
        (dist,) = cloud.dists.values()
        origin = next(o for o in dist["config"]["Origins"]["Items"] if o["Id"] == "contact")
        origin["CustomHeaders"]["Items"][0]["HeaderValue"] = "an-old-secret-that-differs"
        code, out, err = run(cloud, *CREATE)
        self.assertEqual(code, 0, err)
        origin = next(o for o in dist["config"]["Origins"]["Items"] if o["Id"] == "contact")
        self.assertEqual(origin["CustomHeaders"]["Items"][0]["HeaderValue"], the_secret(cloud))
        self.assertIn("with the form's secret as the function holds it", out)
        self.assertNotIn(the_secret(cloud), out + err)

    def test_create_again_keeps_the_form(self):
        cloud, _ = with_form()
        before = len(cloud.did)
        code, _, err = run(cloud, *CREATE)
        self.assertEqual(code, 0, err)
        self.assertNotIn(["cloudfront", "update-distribution"], [a[:2] for a in cloud.did[before:]])
        (dist,) = cloud.dists.values()
        self.assertEqual(dist["config"]["CacheBehaviors"]["Items"][0]["PathPattern"], "/api/contact")

    def test_what_is_not_its_own_stops_it(self):
        cloud = Cloud()
        made(cloud)
        cloud.roles["factory-site-org-contact"] = {"arn": "x", "tags": [], "trust": {}, "inline": {}}
        before = len(cloud.did)
        self.assertEqual(run(cloud, *CONTACT)[0], 2)
        self.assertEqual(cloud.did[before:], [])
        cloud = Cloud()
        made(cloud)
        cloud.identities["openfactoryfloor.org"] = {"verified": False, "tags": [], "tokens": ["a", "b", "c"]}
        cloud.ses_sees = False
        before = len(cloud.did)
        code, _, err = run(cloud, *CONTACT)
        self.assertEqual(code, 2)
        self.assertIn("SES identity", err)
        self.assertEqual(cloud.did[before:], [])

    def test_somebody_elses_verified_identity_is_used_and_not_changed(self):
        cloud = Cloud()
        made(cloud)
        cloud.identities["openfactoryfloor.org"] = {"verified": True, "tags": [], "tokens": ["a", "b", "c"]}
        code, _, err = run(cloud, *CONTACT)
        self.assertEqual(code, 0, err)
        self.assertNotIn(("a._domainkey.openfactoryfloor.org", "CNAME"), cloud.records)
        self.assertEqual(cloud.identities["openfactoryfloor.org"]["tags"], [])

    def test_no_site_no_form(self):
        cloud = Cloud()
        code, _, err = run(cloud, *CONTACT)
        self.assertEqual(code, 2)
        self.assertIn("create org", err)

    def test_an_old_aws_command_stops_it_before_anything(self):
        cloud = Cloud()
        cloud.cli = "aws-cli/2.15.0 Python/3.11"
        code, _, err = run(cloud, *CONTACT)
        self.assertEqual(code, 2)
        self.assertEqual(cloud.asked, [])


class Capped(unittest.TestCase):
    def test_per_hour_and_per_day_change_the_caps_and_are_kept_after(self):
        cloud, _ = with_form()
        code, _, err = run(cloud, *CONTACT, "--per-hour", "5", "--per-day", "30")
        self.assertEqual(code, 0, err)
        env = cloud.lambdas["factory-site-org-contact"]["config"]["Environment"]["Variables"]
        self.assertEqual((env["PER_HOUR"], env["PER_DAY"]), ("5", "30"))
        run(cloud, *CONTACT)
        env = cloud.lambdas["factory-site-org-contact"]["config"]["Environment"]["Variables"]
        self.assertEqual((env["PER_HOUR"], env["PER_DAY"]), ("5", "30"))        # a run without them keeps what was set
        for bad in ("0", "-1", "100000"):
            self.assertEqual(run(cloud, *CONTACT, "--per-hour", bad)[0], 2)

    def test_a_table_that_is_not_its_own_stops_it(self):
        cloud = Cloud()
        made(cloud)
        cloud.tables["factory-site-org-contact"] = {"keys": [{"AttributeName": "window", "KeyType": "HASH"}], "tags": []}
        before = len(cloud.did)
        code, _, err = run(cloud, *CONTACT)
        self.assertEqual(code, 2)
        self.assertIn("table", err)
        self.assertEqual(cloud.did[before:], [])

    def test_plan_makes_the_table_and_asks_nothing(self):
        cloud = Cloud()
        code, out, err = run(cloud, *CONTACT, "--plan")
        self.assertEqual(code, 0, err)
        self.assertEqual(cloud.asked, [])
        self.assertIn("aws dynamodb create-table --table-name factory-site-org-contact --billing-mode PAY_PER_REQUEST", out)
        self.assertIn("count-own-messages", out)


class Scrubbed(unittest.TestCase):
    """Whatever the `aws` command says when it fails, the secret and the recipient are never shown."""

    def test_an_aws_that_repeats_its_arguments_shows_neither(self):
        cloud, _ = with_form()
        run(cloud, "recipient", "org", stdin=OWNER + "\n")
        secret = the_secret(cloud)
        (dist,) = cloud.dists.values()
        dist["config"]["DefaultCacheBehavior"]["ViewerProtocolPolicy"] = "allow-all"                       # so create has one too
        cloud.echo = ("cloudfront update-distribution", "lambda update-function-configuration")
        for argv in (CREATE, (*CONTACT, "--per-hour", "9"), ("delete", "org", "--yes", "--zone", ZONE)):
            code, out, err = run(cloud, *argv)
            self.assertEqual(code, 2, argv)
            self.assertIn("(not shown)", err, argv)
            self.assertNotIn(secret, out + err, argv)
            self.assertNotIn(OWNER, out + err, argv)
        code, out, err = run(cloud, "recipient", "org", stdin="another@example.net\n")
        self.assertEqual(code, 2)
        self.assertNotIn("another@example.net", out + err)
        self.assertNotIn(secret, out + err)


class Recipient(unittest.TestCase):
    def test_the_address_is_read_from_standard_input_merged_and_never_said(self):
        cloud, _ = with_form()
        secret = the_secret(cloud)
        code, out, err = run(cloud, "recipient", "org", stdin=OWNER + "\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "recipient set")
        env = cloud.lambdas["factory-site-org-contact"]["config"]["Environment"]["Variables"]
        self.assertEqual(env, {"ORIGIN_SECRET": secret, "SITE_DOMAIN": "openfactoryfloor.org", "TABLE_NAME": "factory-site-org-contact", "PER_HOUR": "20", "PER_DAY": "100",
                               "RECIPIENT": OWNER})
        self.assertNotIn(OWNER, out + err)
        code, out, _ = run(cloud, "list")
        self.assertIn("recipient: yes", out)
        self.assertNotIn(OWNER, out)

    def test_never_from_an_argument(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            tool.main(["recipient", "org", OWNER], aws=tool.Aws(run=Cloud()))

    def test_a_bad_address_is_refused_and_not_said_back(self):
        cloud, _ = with_form()
        for bad in ("", "not an address", "a@b", "x\nBcc: y@example.org"):
            before = len(cloud.did)
            code, out, err = run(cloud, "recipient", "org", stdin=bad + "\n")
            self.assertEqual(code, 2, bad)
            self.assertEqual(cloud.did[before:], [])
            for words in ("not an address", "a@b", "Bcc"):
                self.assertNotIn(words, err)

    def test_plan_masks_the_address(self):
        cloud = Cloud()
        code, out, err = run(cloud, "recipient", "org", "--plan", stdin=OWNER + "\n")
        self.assertEqual(code, 0, err)
        self.assertEqual(cloud.asked, [])
        self.assertIn("(the address, not shown)", out)
        self.assertNotIn(OWNER, out + err)

    def test_without_a_form(self):
        cloud = Cloud()
        made(cloud)
        code, _, err = run(cloud, "recipient", "org", stdin=OWNER + "\n")
        self.assertEqual(code, 2)
        self.assertIn("no form yet", err)


class Publisher(unittest.TestCase):
    def test_the_role_is_held_to_main_and_to_this_site(self):
        cloud = Cloud()
        made(cloud)
        cloud.providers.append(f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com")
        code, out, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory")
        self.assertEqual(code, 0, err)
        role = cloud.roles["factory-site-org-publisher"]
        (did, dist), = cloud.dists.items()
        (statement,) = role["trust"]["Statement"]
        self.assertEqual(statement["Action"], "sts:AssumeRoleWithWebIdentity")
        self.assertEqual(statement["Principal"], {"Federated": cloud.providers[0]})
        self.assertEqual(statement["Condition"], {"StringEquals": {"token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
                                                                   "token.actions.githubusercontent.com:sub": "repo:openfactoryfloor/factory:ref:refs/heads/main"}})
        self.assertEqual(list(role["inline"]), ["publish-own-site"])
        self.assertEqual(role["inline"]["publish-own-site"]["Statement"], [
            {"Effect": "Allow", "Action": ["s3:ListBucket", "s3:GetBucketTagging"], "Resource": f"arn:aws:s3:::{BUCKET}"},
            {"Effect": "Allow", "Action": ["s3:PutObject", "s3:DeleteObject"], "Resource": f"arn:aws:s3:::{BUCKET}/*"},
            {"Effect": "Allow", "Action": "cloudfront:CreateInvalidation", "Resource": dist["arn"]}])
        self.assertIn(f"SITE_ORG_DISTRIBUTION={did}", out)
        self.assertIn(f"SITE_ORG_BUCKET={BUCKET}", out)

    def test_no_provider_is_made_unless_asked(self):
        cloud = Cloud()
        made(cloud)
        code, _, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory")
        self.assertEqual(code, 2)
        self.assertIn("aws iam create-open-id-connect-provider", err)
        self.assertEqual(cloud.providers, [])
        self.assertNotIn("factory-site-org-publisher", cloud.roles)
        code, _, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--make-provider")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(cloud.providers), 1)

    def ready(self):
        cloud = Cloud()
        made(cloud)
        cloud.providers.append(f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com")
        return cloud

    def subject(self, cloud):
        (statement,) = cloud.roles["factory-site-org-publisher"]["trust"]["Statement"]
        self.assertEqual(list(statement["Condition"]), ["StringEquals"])
        return statement["Condition"]["StringEquals"]["token.actions.githubusercontent.com:sub"]

    def test_a_subject_prefix_with_ids_is_used(self):
        cloud = self.ready()
        code, out, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", IDS)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.subject(cloud), IDS + ":ref:refs/heads/main")
        self.assertIn(IDS + ":ref:refs/heads/main", out)

    def test_the_plain_prefix_and_another_case_are_accepted(self):
        for prefix in ("repo:openfactoryfloor/factory", "repo:OpenFactoryFloor@365155074/Factory@1474493726"):
            cloud = self.ready()
            code, _, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", prefix)
            self.assertEqual(code, 0, err)
            self.assertEqual(self.subject(cloud), prefix + ":ref:refs/heads/main")

    def test_a_bad_prefix_is_refused_before_aws_is_asked(self):
        for bad in ("repo:someoneelse@365155074/factory@1474493726", "repo:openfactoryfloor@365155074/other@1474493726",
                    "repo:openfactoryfloor@*/factory@*", "repo:openfactoryfloor@365155074/factory@147449372?", "repo:*",
                    "repo:openfactoryfloor@365155074/factory@1474493726:ref:refs/heads/x", "repo:openfactoryfloor/factory:ref:refs/heads/main",
                    "repo:openfactoryfloor@365155074/factory@1474493726:environment:x",
                    " repo:openfactoryfloor/factory", "repo:openfactoryfloor/factory ", "repo:openfactoryfloor@365155074 /factory@1474493726",
                    "repo:openfactoryfloor@365155074/factory", "repo:openfactoryfloor/factory@1474493726",
                    "openfactoryfloor/factory", "repo:openfactoryfloor@/factory@", "repo:openfactoryfloor@١٢/factory@١٢", ""):
            for plan in ((), ("--plan",)):
                cloud = self.ready()
                before = len(cloud.asked)
                code, _, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", bad, *plan)
                self.assertEqual(code, 2, bad)
                self.assertIn("--subject-prefix", err)
                self.assertEqual(cloud.asked[before:], [], bad)

    def test_an_existing_role_has_its_trust_brought_up_to_date(self):
        cloud = self.ready()
        run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory")
        self.assertEqual(self.subject(cloud), "repo:openfactoryfloor/factory:ref:refs/heads/main")
        before = len(cloud.did)
        code, out, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", IDS)
        self.assertEqual(code, 0, err)
        self.assertEqual(self.subject(cloud), IDS + ":ref:refs/heads/main")
        self.assertEqual(sorted({" ".join(a[:2]) for a in cloud.did[before:]}), ["iam put-role-policy", "iam update-assume-role-policy"])
        self.assertEqual(sum("Updated who may take the role" in line for line in out.splitlines()), 1)

    def test_an_unchanged_role_keeps_its_trust(self):
        cloud = self.ready()
        run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", IDS)
        before = len(cloud.did)
        code, out, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", IDS)
        self.assertEqual(code, 0, err)
        self.assertNotIn("iam update-assume-role-policy", {" ".join(a[:2]) for a in cloud.did[before:]})
        self.assertNotIn("Updated who may take the role", out)

    def test_a_role_not_its_own_is_still_refused(self):
        cloud = self.ready()
        run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory")
        cloud.roles["factory-site-org-publisher"]["attached"] = [{"PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess"}]
        before = len(cloud.did)
        code, _, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", IDS)
        self.assertEqual(code, 2)
        self.assertIn("did not make", err)
        self.assertEqual(cloud.did[before:], [])

    def test_plan_shows_the_subject(self):
        cloud = Cloud()
        code, out, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory", "--subject-prefix", IDS, "--plan")
        self.assertEqual(code, 0, err)
        self.assertEqual(cloud.asked, [])
        self.assertIn("aws iam create-role", out)
        self.assertIn(IDS + ":ref:refs/heads/main", out)


class Delete(unittest.TestCase):
    def everything(self):
        cloud = Cloud()
        made(cloud)
        root = pathlib.Path(tempfile.mkdtemp())
        self.addCleanup(lambda: [p.unlink() for p in root.iterdir()] and None)
        (root / "index.html").write_bytes(b"x")
        (root / "404.html").write_bytes(b"x")
        run(cloud, "publish", "org", "--from", str(root))
        cloud.providers.append(f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com")
        run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory")
        run(cloud, *CONTACT)
        return cloud

    def test_without_yes_nothing_is_removed(self):
        cloud = self.everything()
        before = len(cloud.did)
        code, out, err = run(cloud, "delete", "org")
        self.assertEqual(code, 0, err)
        self.assertEqual(cloud.did[before:], [])
        self.assertIn("--yes", out)

    def test_delete_removes_everything_in_a_safe_order_and_says_what_is_left(self):
        cloud = self.everything()
        start = len(cloud.did)
        code, out, err = run(cloud, "delete", "org", "--yes", "--zone", ZONE)
        self.assertEqual(code, 0, err)
        for held in (cloud.buckets, cloud.dists, cloud.oacs, cloud.functions, cloud.policies, cloud.certs, cloud.roles, cloud.lambdas, cloud.tables):
            self.assertEqual(held, {} if isinstance(held, dict) else [], held)
        self.assertNotIn(("openfactoryfloor.org", "A"), cloud.records)
        self.assertIn(("openfactoryfloor.org", "MX"), cloud.records)
        self.assertEqual(len(cloud.providers), 1)                        # shared: left
        self.assertIn("/aws/lambda/factory-site-org-contact", cloud.logs)
        self.assertIn("openfactoryfloor.org", cloud.identities)                   # SES identity: left, and said
        self.assertIn("aws sesv2 delete-email-identity", out)
        order = [" ".join(a[:2]) for a in cloud.did[start:]]
        self.assertLess(order.index("route53 change-resource-record-sets"), order.index("cloudfront update-distribution"))
        self.assertLess(order.index("cloudfront delete-distribution"), order.index("acm delete-certificate"))
        self.assertIn("Left", out)

    def test_delete_refuses_unless_everything_is_its_own(self):
        cloud = self.everything()
        cloud.roles["factory-site-org-publisher"]["attached"] = [{"PolicyArn": "arn:aws:iam::aws:policy/AdministratorAccess"}]
        before = len(cloud.did)
        code, _, err = run(cloud, "delete", "org", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("did not make", err)
        self.assertEqual(cloud.did[before:], [])

    def test_nothing_there(self):
        code, _, err = run(Cloud(), "delete", "org", "--yes")
        self.assertEqual(code, 2)
        self.assertIn("no site called org", err)


LOGS = f"factory-site-org-logs-{ACCOUNT}"


def logged(cloud=None, *more):
    cloud = cloud or Cloud()
    if not cloud.dists:
        made(cloud)
    code, out, err = run(cloud, "logs", "org", *more)
    assert code == 0, err
    return cloud, out


class Logs(unittest.TestCase):
    def test_the_logs_bucket_is_private_and_only_the_delivery_may_write_to_it(self):
        cloud, out = logged()
        bucket = cloud.buckets[LOGS]
        self.assertEqual(bucket["public"], "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
        self.assertIn("AES256", bucket["encryption"])
        self.assertNotIn("versioning", bucket)
        self.assertEqual(bucket["tags"], OURS + [{"Key": "factory-site-part", "Value": "logs"}])
        (rule,) = json.loads(bucket["lifecycle"])["Rules"]
        self.assertEqual((rule["Status"], rule["Filter"], rule["Expiration"]), ("Enabled", {}, {"Days": 90}))
        self.assertEqual(rule["AbortIncompleteMultipartUpload"], {"DaysAfterInitiation": 1})
        write, tls = json.loads(bucket["policy"])["Statement"]
        self.assertEqual((write["Effect"], write["Principal"], write["Action"]), ("Allow", {"Service": "delivery.logs.amazonaws.com"}, "s3:PutObject"))
        self.assertEqual(write["Resource"], f"arn:aws:s3:::{LOGS}/AWSLogs/{ACCOUNT}/*")
        self.assertEqual(write["Condition"], {"StringEquals": {"s3:x-amz-acl": "bucket-owner-full-control", "aws:SourceAccount": ACCOUNT},
                                              "ArnLike": {"aws:SourceArn": f"arn:aws:logs:us-east-1:{ACCOUNT}:delivery-source:*"}})
        self.assertEqual((tls["Effect"], tls["Condition"]), ("Deny", {"Bool": {"aws:SecureTransport": "false"}}))
        create = next(a for a in cloud.did if a[:2] == ["s3api", "create-bucket"] and LOGS in a)
        self.assertEqual(create[create.index("--object-ownership") + 1], "BucketOwnerEnforced")      # ACLs off
        self.assertIn("kept about 90 days", out)
        self.assertIn(f"aws s3 ls s3://{LOGS}/", out)

    def test_cloudfront_delivers_every_standard_field_but_cookies(self):
        cloud, _ = logged()
        (dist,) = cloud.dists.values()
        source = cloud.sources["factory-site-org"]
        self.assertEqual(source["resourceArns"], [dist["arn"]])
        self.assertEqual(source["tags"], {"project": "factory", "factory-site": "org"})
        destination = cloud.destinations["factory-site-org-logs"]
        self.assertEqual(destination["deliveryDestinationConfiguration"], {"destinationResourceArn": f"arn:aws:s3:::{LOGS}"})
        self.assertEqual(destination["outputFormat"], "json")
        (delivery,) = cloud.deliveries.values()
        self.assertEqual(delivery["deliveryDestinationArn"], destination["arn"])
        fields = delivery["recordFields"]
        self.assertNotIn("cs(Cookie)", fields)
        for wanted in ("date", "time", "c-ip", "cs(User-Agent)", "cs(Referer)", "cs-uri-stem", "cs-uri-query", "sc-status"):
            self.assertIn(wanted, fields)
        self.assertEqual(len(fields), 32)
        self.assertFalse(delivery["s3DeliveryConfiguration"].get("enableHiveCompatiblePath"))      # AWS leaves it out of its answer when it is off
        self.assertTrue(delivery["s3DeliveryConfiguration"]["suffixPath"].endswith("{DistributionId}/{yyyy}/{MM}/{dd}/{HH}"))
        self.assertEqual(dist["config"]["Logging"], {"Enabled": False, "IncludeCookies": False, "Bucket": "", "Prefix": ""})      # the old way stays off, cookies never

    def test_logs_twice_changes_nothing(self):
        cloud, _ = logged()
        before = len(cloud.did)
        state = json.dumps([cloud.buckets, cloud.sources, cloud.destinations, cloud.deliveries, cloud.dists], sort_keys=True)
        code, out, err = run(cloud, "logs", "org")
        self.assertEqual(code, 0, err)
        for what in (" ".join(a[:2]) for a in cloud.did[before:]):      # the bucket's settings are written again, as this tool makes them; nothing is made again
            self.assertTrue(what.startswith("s3api put-"), what)
        self.assertEqual(state, json.dumps([cloud.buckets, cloud.sources, cloud.destinations, cloud.deliveries, cloud.dists], sort_keys=True))
        self.assertNotIn("Made the bucket", out)
        self.assertNotIn("back to the fields", out)                     # AWS's own form of the path and fields is the same delivery: not "changed by hand"
        (source,), (destination,), (delivery,) = cloud.sources.values(), cloud.destinations.values(), cloud.deliveries.values()
        tagged = [a[a.index("--resource-arn") + 1] for a in cloud.asked[before:] if a[:2] == ["logs", "list-tags-for-resource"]]
        self.assertEqual(tagged, [source["arn"], destination["arn"], delivery["arn"]])      # each part's tags asked for by its own ARN

    def test_the_tags_of_a_delivery_part_that_cannot_be_read_stop_everything(self):
        for part in ("sources", "destinations", "deliveries"):
            cloud, _ = logged()
            cloud.tags_unreadable.add(next(iter(getattr(cloud, part).values()))["arn"])
            with self.subTest(part):
                self.left_alone(cloud, "list-tags-for-resource failed")

    def test_create_again_keeps_the_logs_and_puts_cookie_logging_back_off(self):
        cloud, _ = logged()
        (dist,) = cloud.dists.values()
        dist["config"]["Logging"]["IncludeCookies"] = True
        code, _, err = run(cloud, *CREATE)
        self.assertEqual(code, 0, err)
        self.assertFalse(dist["config"]["Logging"]["IncludeCookies"])
        self.assertEqual(len(cloud.deliveries), 1)
        self.assertIn(LOGS, cloud.buckets)

    def test_a_delivery_changed_by_hand_is_put_back(self):
        cloud, _ = logged()
        (delivery,) = cloud.deliveries.values()
        delivery["recordFields"] = list(tool.LOG_FIELDS) + ["cs(Cookie)"]
        code, out, err = run(cloud, "logs", "org")
        self.assertEqual(code, 0, err)
        self.assertNotIn("cs(Cookie)", delivery["recordFields"])
        self.assertIn("log delivery back to the fields", out)

    def test_plan_asks_nothing(self):
        cloud = Cloud()
        for more in ((), ("--off",), ("--days", "30")):
            code, out, err = run(cloud, "logs", "org", "--plan", *more)
            self.assertEqual(code, 0, err)
            self.assertEqual(cloud.asked, [])
        code, out, err = run(cloud, "logs", "org", "--plan")
        self.assertIn("NOTHING IS ASKED OF AWS", out)
        for asked in ("aws s3api create-bucket --bucket factory-site-org-logs-000000000000", "aws logs put-delivery-source", "aws logs put-delivery-destination",
                      "aws logs create-delivery"):
            self.assertIn(asked, out)
        self.assertNotIn("cs(Cookie)", out)
        for line in out.splitlines():
            if line.strip()[:4].rstrip(".").isdigit():
                self.assertIn(" ".join(shlex.split(line.split(". aws ", 1)[1])[:2]), ALLOWED)

    def refused(self, cloud, words):
        before = len(cloud.did)
        code, out, err = run(cloud, "logs", "org")
        self.assertEqual(code, 2)
        self.assertIn(words, err)
        self.assertEqual(cloud.did[before:], [], "nothing is changed when something is refused")

    def test_what_is_not_its_own_is_never_taken_over(self):
        cloud = Cloud()
        made(cloud)
        cloud.buckets[LOGS] = {"tags": [{"Key": "owner", "Value": "someone"}]}
        self.refused(cloud, "did not make")
        cloud = Cloud()
        made(cloud)
        cloud.buckets[LOGS] = {"tags": OURS}                         # a site's tags, not the logs': a site called "org-logs" would have its own name
        cloud.versions[LOGS] = ["somebody's"]
        self.refused(cloud, "did not make")
        cloud = Cloud()
        made(cloud)
        cloud.sources["factory-site-org"] = {"name": "factory-site-org", "arn": "x", "resourceArns": ["arn:x"], "tags": {}}
        self.refused(cloud, "delivery source")
        cloud = Cloud()
        made(cloud)
        cloud.destinations["factory-site-org-logs"] = {"name": "factory-site-org-logs", "arn": "y", "outputFormat": "json", "tags": {"project": "factory", "factory-site": "org"},
                                                       "deliveryDestinationConfiguration": {"destinationResourceArn": "arn:aws:s3:::somewhere-else"}}
        self.refused(cloud, "somewhere other than")

    def left_alone(self, cloud, words):
        """`logs`, `logs --off` and `delete --yes` all stop, saying `words`, and change nothing at all."""
        state = json.dumps([cloud.buckets, cloud.versions, cloud.sources, cloud.destinations, cloud.deliveries, cloud.dists, cloud.roles], sort_keys=True)
        before = len(cloud.did)
        for argv in (("logs", "org"), ("logs", "org", "--off"), ("delete", "org", "--yes", "--zone", ZONE)):
            code, out, err = run(cloud, *argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(words, err, argv)
        self.assertEqual(cloud.did[before:], [], "nothing is changed when something is refused")
        self.assertEqual(state, json.dumps([cloud.buckets, cloud.versions, cloud.sources, cloud.destinations, cloud.deliveries, cloud.dists, cloud.roles], sort_keys=True))

    def test_a_logs_bucket_that_is_not_this_sites_logs_is_left_alone(self):
        for held in ([{"Key": "project", "Value": "factory"}, {"Key": "factory-site", "Value": "com"}, {"Key": "factory-site-part", "Value": "logs"}],      # another site's logs
                     [],                                                                                                                                   # untagged, with logs in it
                     OURS):                                                                                                                                # this site's, but not its logs'
            cloud = Cloud()
            made(cloud)
            cloud.buckets[LOGS] = {"tags": held} if held else {}
            cloud.versions[LOGS] = ["AWSLogs/somebody/one.log"]
            self.left_alone(cloud, "did not make")
            self.assertEqual(cloud.versions[LOGS], ["AWSLogs/somebody/one.log"])
        cloud = Cloud()                                          # untagged and empty: an earlier run stopped before its tags, as for the site's own bucket, and finished
        made(cloud)
        cloud.buckets[LOGS] = {}
        logged(cloud)
        self.assertEqual(cloud.buckets[LOGS]["tags"], OURS + [{"Key": "factory-site-part", "Value": "logs"}])

    def test_a_delivery_part_that_is_not_its_own_or_leads_elsewhere_stops_everything(self):
        def source_untagged(c): c.sources["factory-site-org"]["tags"] = {}
        def source_elsewhere(c): c.sources["factory-site-org"]["resourceArns"] = [f"arn:aws:cloudfront::{ACCOUNT}:distribution/ESOMEBODY"]
        def destination_untagged(c): c.destinations["factory-site-org-logs"]["tags"] = {"project": "factory", "factory-site": "com"}
        def destination_elsewhere(c): c.destinations["factory-site-org-logs"]["deliveryDestinationConfiguration"]["destinationResourceArn"] = "arn:aws:s3:::somebody-elses-bucket"
        def delivery_untagged(c): next(iter(c.deliveries.values()))["tags"] = {}
        def delivery_elsewhere(c): next(iter(c.deliveries.values()))["deliveryDestinationArn"] = f"arn:aws:logs:us-east-1:{ACCOUNT}:delivery-destination:somebody-elses"
        for change, words in ((source_untagged, "delivery source"), (source_elsewhere, "another distribution"), (destination_untagged, "delivery destination"),
                              (destination_elsewhere, "somewhere other than"), (delivery_untagged, "did not set up"), (delivery_elsewhere, "did not set up")):
            cloud, _ = logged()
            change(cloud)
            with self.subTest(change.__name__):
                self.left_alone(cloud, words)

    def test_no_site_no_logs(self):
        code, _, err = run(Cloud(), "logs", "org")
        self.assertEqual(code, 2)
        self.assertIn("no site called org", err)

    def test_off_stops_new_logs_and_keeps_what_is_kept(self):
        cloud, _ = logged()
        cloud.versions[LOGS] = ["AWSLogs/x/CloudFront/E1/2026/12/07/10/one.log.gz"]
        code, out, err = run(cloud, "logs", "org", "--off")
        self.assertEqual(code, 0, err)
        self.assertEqual((cloud.sources, cloud.destinations, cloud.deliveries), ({}, {}, {}))
        self.assertIn(LOGS, cloud.buckets)
        self.assertEqual(len(cloud.versions[LOGS]), 1)
        self.assertIn("stay in", out)
        self.assertIn("90 days", out)
        before = len(cloud.did)
        code, out, err = run(cloud, "logs", "org", "--off")
        self.assertEqual(code, 0, err)
        self.assertEqual(cloud.did[before:], [])
        self.assertIn("already off", out)
        logged(cloud)                                            # and on again
        self.assertEqual(len(cloud.deliveries), 1)

    def test_days(self):
        for bad in ("0", "401", "-1"):
            cloud = Cloud()
            code, _, err = run(cloud, "logs", "org", "--days", bad)
            self.assertEqual(code, 2, bad)
            self.assertIn("--days", err)
            self.assertEqual(cloud.asked, [], bad)
        cloud = Cloud()
        code, _, err = run(cloud, "logs", "org", "--off", "--days", "30")
        self.assertEqual(code, 2)
        self.assertEqual(cloud.asked, [])
        for days in ("1", "400"):
            logged(None, "--days", days)
        cloud, out = logged(None, "--days", "30")
        self.assertEqual(json.loads(cloud.buckets[LOGS]["lifecycle"])["Rules"][0]["Expiration"], {"Days": 30})
        self.assertIn("site/src/com-privacy.html", out)              # the page says 90: told to change it
        cloud, out = logged(cloud)                                    # a later run without --days keeps what was set
        self.assertEqual(json.loads(cloud.buckets[LOGS]["lifecycle"])["Rules"][0]["Expiration"], {"Days": 30})
        cloud, out = logged(cloud, "--days", "90")
        self.assertIn("now kept about 90 days (they were kept about 30)", out)
        self.assertNotIn("com-privacy", out)

    def test_the_publisher_is_given_nothing_of_the_logs(self):
        cloud, _ = logged()
        cloud.providers.append(f"arn:aws:iam::{ACCOUNT}:oidc-provider/token.actions.githubusercontent.com")
        code, _, err = run(cloud, "publisher", "org", "--repo", "openfactoryfloor/factory")
        self.assertEqual(code, 0, err)
        for statement in cloud.roles["factory-site-org-publisher"]["inline"]["publish-own-site"]["Statement"]:
            for resource in [statement["Resource"]] if isinstance(statement["Resource"], str) else statement["Resource"]:
                self.assertNotIn("-logs-", resource)
                self.assertNotEqual(resource, "*")
        for statement in json.loads(cloud.buckets[LOGS]["policy"])["Statement"]:      # and nobody is let read them
            if statement["Effect"] == "Allow":
                self.assertEqual(statement["Action"], "s3:PutObject")

    def test_no_secret_is_said(self):
        cloud, _ = with_form()
        secret = the_secret(cloud)
        run(cloud, "recipient", "org", stdin=OWNER + "\n")
        code, out, err = run(cloud, "logs", "org")
        self.assertEqual(code, 0, err)
        code, listed, err2 = run(cloud, "list")
        for said in (out, err, listed, err2):
            self.assertNotIn(secret, said)
            self.assertNotIn(OWNER, said)
        self.assertIn("logs: on, kept about 90 days", listed)

    def test_list_says_whether_logs_are_on(self):
        cloud = Cloud()
        made(cloud)
        self.assertIn("logs: off", run(cloud, "list")[1])
        logged(cloud)
        self.assertIn("logs: on, kept about 90 days", run(cloud, "list")[1])
        run(cloud, "logs", "org", "--off")
        self.assertIn("logs: off (earlier ones kept, kept about 90 days)", run(cloud, "list")[1])

    def test_delete_says_and_then_removes_the_logs_and_their_bucket(self):
        cloud, _ = logged()
        cloud.versions[LOGS] = ["AWSLogs/x/CloudFront/E1/2026/12/07/10/one.log.gz", "AWSLogs/x/CloudFront/E1/2026/12/07/11/two.log.gz"]
        before = len(cloud.did)
        code, out, err = run(cloud, "delete", "org")
        self.assertEqual(code, 0, err)
        self.assertEqual(cloud.did[before:], [])
        self.assertIn(f"their bucket {LOGS} with EVERY log in it", out)
        self.assertIn("access-log delivery", out)
        start = len(cloud.did)
        code, out, err = run(cloud, "delete", "org", "--yes", "--zone", ZONE)
        self.assertEqual(code, 0, err)
        self.assertEqual((cloud.buckets, cloud.sources, cloud.destinations, cloud.deliveries, cloud.dists), ({}, {}, {}, {}, {}))
        self.assertFalse(cloud.versions.get(LOGS))
        order = [" ".join(a[:2]) for a in cloud.did[start:]]
        self.assertEqual(order[:3], ["logs delete-delivery", "logs delete-delivery-source", "logs delete-delivery-destination"])      # logging stops first
        self.assertIn(f"Emptied and removed the bucket {LOGS}, and every access log in it.", out)

    def test_delete_of_a_site_whose_logs_were_switched_off(self):
        cloud, _ = logged()
        run(cloud, "logs", "org", "--off")
        code, out, err = run(cloud, "delete", "org", "--yes")
        self.assertEqual(code, 0, err)
        self.assertEqual(cloud.buckets, {})


class Listing(unittest.TestCase):
    def test_list(self):
        cloud = Cloud()
        made(cloud)
        code, out, _ = run(cloud, "list")
        self.assertEqual(code, 0)
        self.assertIn("openfactoryfloor.org", out)
        self.assertEqual(run(Cloud(), "list")[1].strip(), "No sites here yet.")


class Allowed(unittest.TestCase):
    def test_a_command_not_on_the_list_is_never_sent(self):
        cloud = Cloud()
        aws = tool.Aws(run=cloud, say=lambda t: None, sleep=lambda s: None)
        for asked in (("s3api", "get-object"), ("lambda", "invoke"), ("sesv2", "send-email"), ("sns", "publish"), ("iam", "attach-role-policy"), ("s3", "sync"),
                      ("sesv2", "delete-email-identity")):
            with self.assertRaises(tool.Stop):
                aws(*asked)
        self.assertEqual(cloud.asked, [])

    def test_the_list(self):
        self.assertNotIn("sns", tool.ASKS)
        self.assertEqual(tool.ASKS["sesv2"], ("get-account", "get-email-identity", "create-email-identity"))
        self.assertNotIn("invoke", tool.ASKS["lambda"])
        self.assertNotIn("get-object", tool.ASKS["s3api"])
        self.assertNotIn("attach-role-policy", tool.ASKS["iam"])


if __name__ == "__main__":
    unittest.main()
