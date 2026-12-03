#!/usr/bin/env python3
"""The project's two small static sites on AWS (S3 behind CloudFront), and the interest form's backend: set up,
published and taken away the same way every time. See docs/SITES.md.

    python3 hosting/aws_site.py create org --domain openfactoryfloor.org --zone ZONEID [--www] [--connect URL] [--plan]
    python3 hosting/aws_site.py publish org --from site/out/org [--bucket B --distribution ID] [--plan]
    python3 hosting/aws_site.py contact com --origin https://openfactoryfloor.com [--origin https://www.openfactoryfloor.com] [--plan]
    python3 hosting/aws_site.py publisher org --repo theaiengineers/factory [--make-provider] [--plan]
    python3 hosting/aws_site.py list
    python3 hosting/aws_site.py delete org [--yes]

It drives the `aws` command you are already signed in with (AWS_PROFILE and AWS_REGION choose the account and the
region the bucket and the form's function live in; the certificate is always in us-east-1, where CloudFront wants
it). It holds no secret and makes none. Everything it makes is named `factory-site-NAME…` and is tagged
project=factory and factory-site=NAME, or, where AWS gives a thing no tags (an origin access control, a CloudFront
function, a response-headers policy), says so in its description. A second run adopts only what is its own, and
puts it back as it makes it; anything of the same name that is not its own stops everything, and nothing is
changed.

`create NAME` makes a PRIVATE bucket (no public access of any kind, encrypted, versioned), a certificate for the
domain (and `www.` with --www) validated by DNS in the given Route 53 zone, and a CloudFront distribution that
alone may read the bucket. It serves HTTPS only (plain http is redirected), TLS 1.2 or later, HTTP/2 and 3,
compressed, with a response-headers policy (HSTS, nosniff, no framing, a referrer policy and a strict
Content-Security-Policy for what the sites load: their own files, and, with --connect, the form's address), a
CloudFront Function that serves /path/ from /path/index.html and sends www. to the bare name, and its own 404
page. Last, the A and AAAA records for the name (and www.) point at it. Stopped anywhere, it carries on when run
again.

`publish NAME --from DIR` puts the built files in the bucket (only those that changed), each with its content type
and how long it may be cached (fingerprinted files a year, everything else five minutes), removes what is no longer
there, and asks CloudFront to forget what it holds.

`contact NAME --origin …` makes the form's backend (hosting/contact/handler.py): an encrypted SNS topic only the
function may publish to, the function (arm64, 128 MB, 5 seconds, at most 2 at once, so a flood cannot run up a
bill or a mailbox), its role (publish to that topic and write its own log, nothing else), its log (kept a fortnight)
and its public address. It prints the address, and the one command with which the owner subscribes their own email
address to the topic. Nobody's address is ever given to this tool.

`publisher NAME --repo OWNER/REPO` makes the role GitHub Actions takes, by OIDC, to publish the site: only from that
repository's main branch, and only to list, put and delete files in that site's bucket and invalidate that
distribution.

`delete NAME` says what it would remove and removes nothing; `delete NAME --yes [--zone ZONEID]` removes it all, in a
safe order, and only if every part is this tool's own (with --zone, the A and AAAA records that point at it too). It leaves the log group, the DNS record that proved the certificate and
GitHub's OIDC provider, and says so.

`--plan` (create, publish, contact, publisher) asks AWS nothing at all and changes nothing: it prints every `aws`
command a first run would send, in order, as an account in which nothing of the site is there yet would answer.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.util
import json
import os
import pathlib
import re
import shlex
import sys
import tempfile
import zipfile

_spec = importlib.util.spec_from_file_location("aws_serverless", pathlib.Path(__file__).with_name("aws_serverless.py"))
serverless = importlib.util.module_from_spec(_spec)      # the floors' tools, beside this one: their `aws` command, its rules and its words are used, not copied
_spec.loader.exec_module(serverless)
floor = serverless.floor

Stop = floor.Stop
ROOT = pathlib.Path(__file__).resolve().parent.parent
PREFIX = "factory-site-"
NAME = re.compile(r"[a-z][a-z0-9-]{0,19}")
DOMAIN = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")
ORIGIN = re.compile(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]")
CONNECT = re.compile(r"https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]/?")
REPO = floor.REPO
ZONE = floor.ZONE
CERT_REGION = "us-east-1"                                # CloudFront takes certificates from here only
CLOUDFRONT_ZONE = "Z2FDTNDATAQYW2"                       # the hosted zone every CloudFront address is in, for an alias record (the same in every account)
CACHING_OPTIMIZED = "658327ea-f89d-4fab-a63d-7e88639e58f6"      # AWS's own cache policy that keeps what the bucket says (Cache-Control), and compresses
GITHUB_OIDC = "token.actions.githubusercontent.com"
CONTACT_MEMORY, CONTACT_TIMEOUT, CONTACT_COPIES, LOG_DAYS = 128, 5, 2, 14
RUNTIME = "python3.13"
PUBLIC = serverless.PUBLIC                               # the two leaves that make a function URL public, first the one that opens nothing by itself
TOPIC_LEAVE, LOG_LEAVE, SITE_LEAVE = "publish-own-topic", "write-own-log", "publish-own-site"
# EVERYTHING this tool ever asks of AWS, service by service. A command that is not here is refused by the tool's
# own hand before it is run, whatever is written further down. It cannot read an object, run a function, read a
# message, subscribe anybody to anything, or ask anything of a service that is not named. (Beside these it asks
# the `aws` command which version it is, once, as `contact` begins, and of nobody but the command itself.)
ASKS = {
    "sts": ("get-caller-identity",),
    "s3api": ("head-bucket", "get-bucket-tagging", "create-bucket", "put-public-access-block", "put-bucket-encryption", "put-bucket-versioning",
              "put-bucket-lifecycle-configuration", "put-bucket-tagging", "put-bucket-policy", "list-objects-v2", "put-object", "delete-objects",
              "list-object-versions", "delete-bucket"),
    "cloudfront": ("list-distributions", "get-distribution", "get-distribution-config", "list-tags-for-resource", "create-distribution-with-tags",
                   "update-distribution", "delete-distribution", "create-invalidation",
                   "list-origin-access-controls", "get-origin-access-control", "create-origin-access-control", "delete-origin-access-control",
                   "list-functions", "describe-function", "create-function", "update-function", "publish-function", "delete-function",
                   "list-response-headers-policies", "get-response-headers-policy", "create-response-headers-policy", "update-response-headers-policy",
                   "delete-response-headers-policy"),
    "acm": ("list-certificates", "describe-certificate", "list-tags-for-certificate", "request-certificate", "delete-certificate"),
    "route53": ("get-hosted-zone", "list-resource-record-sets", "change-resource-record-sets"),
    "sns": ("get-topic-attributes", "list-tags-for-resource", "create-topic", "set-topic-attributes", "list-subscriptions-by-topic", "delete-topic"),
    "lambda": ("get-function", "get-function-configuration", "create-function", "update-function-code", "update-function-configuration",
               "put-function-concurrency", "get-function-url-config", "create-function-url-config", "get-policy", "add-permission",
               "delete-function-url-config", "delete-function"),
    "iam": ("get-role", "list-role-policies", "list-attached-role-policies", "create-role", "put-role-policy", "update-assume-role-policy",
            "delete-role-policy", "delete-role", "list-open-id-connect-providers", "create-open-id-connect-provider"),
    "logs": ("describe-log-groups", "list-tags-for-resource", "create-log-group", "put-retention-policy"),
}
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".svg": "image/svg+xml",
         ".xml": "application/xml", ".txt": "text/plain; charset=utf-8", ".json": "application/json", ".png": "image/png", ".ico": "image/x-icon",
         ".woff2": "font/woff2", ".webmanifest": "application/manifest+json"}
FINGERPRINTED = re.compile(r"\.[0-9a-f]{10}\.[a-z0-9]+$")
LONG, SHORT = "public, max-age=31536000, immutable", "public, max-age=300"
BUCKET_RULE = {"ID": "old-copies", "Status": "Enabled", "Filter": {}, "NoncurrentVersionExpiration": {"NoncurrentDays": 30},
               "AbortIncompleteMultipartUpload": {"DaysAfterInitiation": 1}}


class NotOurs(Stop):
    """Something of the site's name is there, and this tool did not make it."""


class Aws(serverless.Aws):
    """The `aws` command, held to this tool's own list (ASKS) and to nothing else."""
    asks = ASKS


def tags(name: str) -> list[dict]:
    return [*floor.TAGS, {"Key": "factory-site", "Value": name}]


def ours(found, name: str) -> bool:
    """Whether a thing's tags say it is this tool's, for this site. Tags as a list of Key/Value or as a mapping."""
    if isinstance(found, dict):
        found = [{"Key": k, "Value": v} for k, v in found.items()]
    held = {t.get("Key"): t.get("Value") for t in found or [] if isinstance(t, dict)}
    return held.get("project") == "factory" and held.get("factory-site") == name


def marker(name: str) -> str:
    """What this tool writes as the description of a thing AWS gives no tags."""
    return f"Made by hosting/aws_site.py for the site {name}"


def bucket_name(name: str, account: str) -> str:
    return f"{PREFIX}{name}-{account}"


def thing_name(name: str) -> str:
    return PREFIX + name


def contact_name(name: str) -> str:
    return f"{PREFIX}{name}-contact"


def publisher_name(name: str) -> str:
    return f"{PREFIX}{name}-publisher"


def log_name(name: str) -> str:
    return "/aws/lambda/" + contact_name(name)


def names(domain: str, www: bool) -> list[str]:
    return [domain, "www." + domain] if www else [domain]


# The rules the sites are served with.

def csp(connect: str | None) -> str:
    """The Content-Security-Policy: what the built sites really load (site/build.py), and nothing else. Their own
    stylesheet, script and icon; no inline script or style; nothing framed, nothing framing them; no form posted
    anywhere (the form sends by script, to `connect`)."""
    to = " " + connect.rstrip("/") if connect else ""
    return ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; manifest-src 'self'; "
            f"connect-src 'self'{to}; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; upgrade-insecure-requests")


def headers_policy(name: str, connect: str | None) -> dict:
    return {"Name": thing_name(name), "Comment": marker(name),
            "SecurityHeadersConfig": {
                "StrictTransportSecurity": {"Override": True, "AccessControlMaxAgeSec": 63072000, "IncludeSubdomains": False, "Preload": False},
                "ContentTypeOptions": {"Override": True},
                "FrameOptions": {"Override": True, "FrameOption": "DENY"},
                "ReferrerPolicy": {"Override": True, "ReferrerPolicy": "strict-origin-when-cross-origin"},
                "ContentSecurityPolicy": {"Override": True, "ContentSecurityPolicy": csp(connect)}},
            "CustomHeadersConfig": {"Quantity": 2, "Items": [
                {"Header": "Permissions-Policy", "Value": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()", "Override": True},
                {"Header": "Cross-Origin-Opener-Policy", "Value": "same-origin", "Override": True}]}}


def function_code(domain: str) -> str:
    """The CloudFront Function, run on every request before the cache: www. goes to the bare name; /path/ is
    served from /path/index.html; /path with no dot in its last part goes to /path/. `domain` is written in, so
    no Host header can choose where anybody is sent."""
    return ("function handler(event) {\n"
            "  var request = event.request;\n"
            "  var host = request.headers.host ? request.headers.host.value.toLowerCase() : '';\n"
            "  var uri = request.uri;\n"
            f"  if (host.indexOf('www.') === 0) {{\n"
            f"    return {{statusCode: 301, statusDescription: 'Moved Permanently', headers: {{location: {{value: 'https://{domain}' + uri}}}}}};\n"
            "  }\n"
            "  if (uri.endsWith('/')) {\n"
            "    request.uri = uri + 'index.html';\n"
            "  } else if (uri.lastIndexOf('.') < uri.lastIndexOf('/')) {\n"
            f"    return {{statusCode: 301, statusDescription: 'Moved Permanently', headers: {{location: {{value: 'https://{domain}' + uri + '/'}}}}}};\n"
            "  }\n"
            "  return request;\n"
            "}\n")


def code_mark(name: str, code: str) -> str:
    return f"{marker(name)}, code {hashlib.sha256(code.encode()).hexdigest()[:12]}"


def bucket_policy(bucket: str, distribution_arn: str) -> dict:
    """The bucket's one reader: this distribution, through its origin access control. And nothing over plain http."""
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "OnlyThisDistributionReads", "Effect": "Allow", "Principal": {"Service": "cloudfront.amazonaws.com"}, "Action": "s3:GetObject",
         "Resource": f"arn:aws:s3:::{bucket}/*", "Condition": {"StringEquals": {"AWS:SourceArn": distribution_arn}}},
        {"Sid": "OnlyOverTLS", "Effect": "Deny", "Principal": "*", "Action": "s3:*", "Resource": [f"arn:aws:s3:::{bucket}", f"arn:aws:s3:::{bucket}/*"],
         "Condition": {"Bool": {"aws:SecureTransport": "false"}}}]}


def distribution_config(name: str, domain: str, www: bool, bucket: str, region: str, oac: str, cert: str, function_arn: str, policy: str, caller: str | None = None) -> dict:
    origin = f"{bucket}.s3.{region}.amazonaws.com"
    aliases = names(domain, www)
    errors = [{"ErrorCode": code, "ResponsePagePath": "/404.html", "ResponseCode": "404", "ErrorCachingMinTTL": 60} for code in (403, 404)]
    return {"CallerReference": caller or f"{PREFIX}{name}", "Comment": f"factory-site {name}", "Enabled": True,
            "Aliases": {"Quantity": len(aliases), "Items": aliases}, "DefaultRootObject": "index.html",
            "Origins": {"Quantity": 1, "Items": [{"Id": "site", "DomainName": origin, "OriginPath": "", "S3OriginConfig": {"OriginAccessIdentity": ""},
                                                  "OriginAccessControlId": oac, "CustomHeaders": {"Quantity": 0}}]},
            "DefaultCacheBehavior": {"TargetOriginId": "site", "ViewerProtocolPolicy": "redirect-to-https", "Compress": True, "CachePolicyId": CACHING_OPTIMIZED,
                                     "ResponseHeadersPolicyId": policy,
                                     "AllowedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"], "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]}},
                                     "FunctionAssociations": {"Quantity": 1, "Items": [{"EventType": "viewer-request", "FunctionARN": function_arn}]},
                                     "LambdaFunctionAssociations": {"Quantity": 0}, "FieldLevelEncryptionId": "", "SmoothStreaming": False},
            "CustomErrorResponses": {"Quantity": len(errors), "Items": errors},
            "ViewerCertificate": {"ACMCertificateArn": cert, "SSLSupportMethod": "sni-only", "MinimumProtocolVersion": "TLSv1.2_2021", "CloudFrontDefaultCertificate": False},
            "HttpVersion": "http2and3", "IsIPV6Enabled": True, "PriceClass": "PriceClass_100",
            "Logging": {"Enabled": False, "IncludeCookies": False, "Bucket": "", "Prefix": ""},
            "Restrictions": {"GeoRestriction": {"RestrictionType": "none", "Quantity": 0}}, "WebACLId": ""}


def shape(config: dict) -> dict:
    """What of a distribution's settings this tool sets and compares: AWS adds many of its own to what it answers."""
    def items(v):
        return sorted(json.dumps(i, sort_keys=True) for i in ((v or {}).get("Items") or []))
    behaviour = config.get("DefaultCacheBehavior") or {}
    origins = [(o.get("Id"), o.get("DomainName"), o.get("OriginAccessControlId"), o.get("OriginPath") or "") for o in (config.get("Origins") or {}).get("Items") or []]
    cert = config.get("ViewerCertificate") or {}
    return {"aliases": sorted((config.get("Aliases") or {}).get("Items") or []), "root": config.get("DefaultRootObject"), "origins": origins,
            "viewer": behaviour.get("ViewerProtocolPolicy"), "compress": behaviour.get("Compress"), "cache": behaviour.get("CachePolicyId"),
            "headers": behaviour.get("ResponseHeadersPolicyId"), "methods": sorted((behaviour.get("AllowedMethods") or {}).get("Items") or []),
            "functions": items(behaviour.get("FunctionAssociations")), "lambdas": items(behaviour.get("LambdaFunctionAssociations")),
            "errors": sorted((e.get("ErrorCode"), e.get("ResponsePagePath"), str(e.get("ResponseCode"))) for e in (config.get("CustomErrorResponses") or {}).get("Items") or []),
            "cert": (cert.get("ACMCertificateArn"), cert.get("SSLSupportMethod"), cert.get("MinimumProtocolVersion")), "http": config.get("HttpVersion"),
            "ipv6": config.get("IsIPV6Enabled"), "enabled": config.get("Enabled"), "comment": config.get("Comment"), "waf": config.get("WebACLId") or "",
            "behaviours": (config.get("CacheBehaviors") or {}).get("Quantity") or 0}


# Finding what is there. Each answers what it found, or None, and stops everything at a thing of the site's name
# that is not this tool's.

def account_and_region(aws: Aws) -> tuple[str, str]:
    return aws.account(), aws.region()


def bucket_state(aws: Aws, name: str, account: str) -> str:
    """"absent", "ours", or "unfinished" (made by this tool, and stopped before its tags went on: empty, untagged)."""
    bucket, owner = bucket_name(name, account), ("--expected-bucket-owner", account)
    if aws("s3api", "head-bucket", "--bucket", bucket, *owner, missing=("404", "Not Found", "NoSuchBucket")) is None:
        return "absent"
    held = (aws("s3api", "get-bucket-tagging", "--bucket", bucket, *owner, missing=("NoSuchTagSet",)) or {}).get("TagSet") or []
    if ours(held, name):
        return "ours"
    inside = aws("s3api", "list-object-versions", "--bucket", bucket, *owner, "--max-items", "1")
    if held or inside.get("Versions") or inside.get("DeleteMarkers"):
        raise NotOurs(f"There is already a bucket called {bucket} that this tool did not make (it is not tagged project=factory, factory-site={name}). Nothing was changed.")
    return "unfinished"


def find_oac(aws: Aws, name: str) -> dict | None:
    for one in (aws("cloudfront", "list-origin-access-controls").get("OriginAccessControlList") or {}).get("Items") or []:
        if one.get("Name") == thing_name(name):
            if one.get("Description") != marker(name) or one.get("OriginAccessControlOriginType") != "s3" or one.get("SigningBehavior") != "always":
                raise NotOurs(f"There is already an origin access control called {thing_name(name)} that this tool did not make. Nothing was changed.")
            return one
    return None


def find_function(aws: Aws, name: str) -> dict | None:
    """The site's CloudFront function: as it is being written (DEVELOPMENT), and the description of what runs (LIVE)."""
    found = aws("cloudfront", "describe-function", "--name", thing_name(name), missing=("NoSuchFunctionExists",))
    if found is None:
        return None
    summary = found.get("FunctionSummary") or {}
    comment = (summary.get("FunctionConfig") or {}).get("Comment") or ""
    if not comment.startswith(marker(name) + ", code "):
        raise NotOurs(f"There is already a CloudFront function called {thing_name(name)} that this tool did not make. Nothing was changed.")
    live = aws("cloudfront", "describe-function", "--name", thing_name(name), "--stage", "LIVE", missing=("NoSuchFunctionExists",))
    return {"etag": found.get("ETag"), "comment": comment, "arn": (summary.get("FunctionMetadata") or {}).get("FunctionARN"),
            "live": (((live or {}).get("FunctionSummary") or {}).get("FunctionConfig") or {}).get("Comment")}


def find_policy(aws: Aws, name: str) -> dict | None:
    for one in (aws("cloudfront", "list-response-headers-policies", "--type", "custom").get("ResponseHeadersPolicyList") or {}).get("Items") or []:
        policy = one.get("ResponseHeadersPolicy") or {}
        config = policy.get("ResponseHeadersPolicyConfig") or {}
        if config.get("Name") == thing_name(name):
            if config.get("Comment") != marker(name):
                raise NotOurs(f"There is already a response-headers policy called {thing_name(name)} that this tool did not make. Nothing was changed.")
            return {"id": policy.get("Id"), "config": config}
    return None


def find_cert(aws: Aws, name: str, domain: str | None) -> str | None:
    """This site's certificate in us-east-1: the one tagged as this site's. One for the domain that is not this
    tool's is left alone, and does not stop anything."""
    for one in aws("acm", "list-certificates", "--region", CERT_REGION).get("CertificateSummaryList") or []:
        if domain and one.get("DomainName") != domain:
            continue
        arn = one.get("CertificateArn")
        if ours(aws("acm", "list-tags-for-certificate", "--certificate-arn", arn, "--region", CERT_REGION).get("Tags"), name):
            return arn
    return None


def find_distribution(aws: Aws, name: str) -> dict | None:
    """This site's distribution, found by its comment, and only if its tags say it is this tool's."""
    for one in (aws("cloudfront", "list-distributions").get("DistributionList") or {}).get("Items") or []:
        if one.get("Comment") != f"factory-site {name}":
            continue
        held = (aws("cloudfront", "list-tags-for-resource", "--resource", one["ARN"]).get("Tags") or {}).get("Items") or []
        if not ours(held, name):
            raise NotOurs(f"There is already a CloudFront distribution ({one.get('Id')}) that says it is the site {name}, and is not tagged as this tool's. Nothing was changed.")
        return {"id": one["Id"], "arn": one["ARN"], "domain": one.get("DomainName"), "status": one.get("Status"), "enabled": one.get("Enabled"),
                "aliases": (one.get("Aliases") or {}).get("Items") or []}
    return None


def records(aws: Aws, zone: str, name: str) -> list[dict]:
    """The zone's records of exactly this name, of every type."""
    there = aws("route53", "list-resource-record-sets", "--hosted-zone-id", zone, "--start-record-name", name, "--max-items", "10").get("ResourceRecordSets") or []
    return [r for r in there if r.get("Name", "").rstrip(".").lower() == name.rstrip(".").lower()]


def alias_points(record: dict) -> str:
    return ((record.get("AliasTarget") or {}).get("DNSName") or "").rstrip(".").lower()


def zone_covers(aws: Aws, zone: str, domain: str) -> None:
    held = ((aws("route53", "get-hosted-zone", "--id", zone).get("HostedZone") or {}).get("Name") or "").rstrip(".").lower()
    if not held or not (domain == held or domain.endswith("." + held)):
        raise Stop(f"The zone {zone} is for {held or 'no name'}, not {domain}. Nothing was changed: give the zone that holds {domain}.")


def dns_free(aws: Aws, zone: str, domain: str, www: bool, target: str | None) -> None:
    """Before anything is made: the names the site will answer at either have no A or AAAA record, or one that
    already points at this site's distribution. Anything else is somebody's, and is never written over."""
    for host in names(domain, www):
        for record in records(aws, zone, host):
            if record.get("Type") in ("A", "AAAA", "CNAME") and not (record.get("Type") != "CNAME" and target and alias_points(record) == target.rstrip(".").lower()):
                raise Stop(f"The zone already has a {record.get('Type')} record for {host} that does not point at this site. Nothing was changed: remove it, or choose another name.")


# Making each part.

def ensure_bucket(aws: Aws, name: str, account: str, region: str, state: str) -> str:
    bucket, owner = bucket_name(name, account), ("--expected-bucket-owner", account)
    if state == "absent":
        aws("s3api", "create-bucket", "--bucket", bucket, "--object-ownership", "BucketOwnerEnforced",
            *(["--create-bucket-configuration", f"LocationConstraint={region}"] if region != "us-east-1" else []))
    # Private, encrypted, versioned, old copies kept a month: written whole every run, as this tool makes them.
    # The tags go on last: a run stopped before them is finished by the next.
    aws("s3api", "put-public-access-block", "--bucket", bucket, *owner, "--public-access-block-configuration",
        "BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true")
    aws("s3api", "put-bucket-encryption", "--bucket", bucket, *owner, "--server-side-encryption-configuration",
        json.dumps({"Rules": [{"ApplyServerSideEncryptionByDefault": {"SSEAlgorithm": "AES256"}, "BucketKeyEnabled": True}]}))
    aws("s3api", "put-bucket-versioning", "--bucket", bucket, *owner, "--versioning-configuration", "Status=Enabled")
    aws("s3api", "put-bucket-lifecycle-configuration", "--bucket", bucket, *owner, "--lifecycle-configuration", json.dumps({"Rules": [BUCKET_RULE]}))
    if state != "ours":
        aws("s3api", "put-bucket-tagging", "--bucket", bucket, *owner, "--tagging", json.dumps({"TagSet": tags(name)}))
        aws.say(f"Made the bucket {bucket}: private, encrypted, versioned." if state == "absent" else f"Finished the bucket {bucket}, which an earlier run made.")
    return bucket


def ensure_cert(aws: Aws, name: str, domain: str, www: bool, zone: str, cert: str | None, tries: int = 60) -> str:
    """The certificate, requested if there is none, proved by DNS records written to the zone, and waited for."""
    if cert is None:
        token = hashlib.sha256(f"{name} {domain} {www}".encode()).hexdigest()[:32]
        cert = aws("acm", "request-certificate", "--domain-name", domain, *(["--subject-alternative-names", "www." + domain] if www else []), "--validation-method", "DNS",
                   "--idempotency-token", token, "--tags", *(f"Key={t['Key']},Value={t['Value']}" for t in tags(name)), "--region", CERT_REGION)["CertificateArn"]
        aws.say(f"Asked for a certificate for {' and '.join(names(domain, www))}.")
    written = False
    for _ in range(tries):
        said = aws("acm", "describe-certificate", "--certificate-arn", cert, "--region", CERT_REGION).get("Certificate") or {}
        if said.get("Status") == "ISSUED":
            return cert
        if said.get("Status") not in ("PENDING_VALIDATION", None):
            raise Stop(f"The certificate {cert} is {said.get('Status')}, and cannot be used. Look at it in the ACM console (us-east-1); `delete {name} --yes` removes it with the rest.")
        proofs = [o.get("ResourceRecord") for o in said.get("DomainValidationOptions") or []]
        if not written and proofs and all(proofs):
            wanted = {(p["Name"], p["Type"], p["Value"]) for p in proofs}
            for record_name, kind, value in sorted(wanted):
                for there in records(aws, zone, record_name):
                    held = [v.get("Value", "").rstrip(".") for v in there.get("ResourceRecords") or []]
                    if there.get("Type") == kind and held != [value.rstrip(".")]:
                        raise Stop(f"The zone already has {record_name} saying something else. Nothing was written: remove it, and run this again.")
            aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Comment": marker(name), "Changes": [
                {"Action": "UPSERT", "ResourceRecordSet": {"Name": n, "Type": k, "TTL": 300, "ResourceRecords": [{"Value": v}]}} for n, k, v in sorted(wanted)]}))
            aws.say("Wrote the DNS record that proves the domain is yours. Waiting for the certificate (usually a few minutes)…")
            written = True
        aws.sleep(10)
    raise Stop(f"The certificate is not issued yet. Run `create` again with the same words in a few minutes: it carries on from here.")


def ensure_oac(aws: Aws, name: str, found: dict | None) -> str:
    if found:
        return found["Id"]
    made = aws("cloudfront", "create-origin-access-control", "--origin-access-control-config", json.dumps({
        "Name": thing_name(name), "Description": marker(name), "SigningProtocol": "sigv4", "SigningBehavior": "always", "OriginAccessControlOriginType": "s3"}))
    return made["OriginAccessControl"]["Id"]


def code_file(code: str) -> str:
    """The function's code, in a file of its own for the `aws` command to read (fileb://)."""
    handle, path = tempfile.mkstemp(prefix="factory-site-", suffix=".js")
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write(code)
    return path


def ensure_function(aws: Aws, name: str, domain: str, found: dict | None) -> str:
    code = function_code(domain)
    config = json.dumps({"Comment": code_mark(name, code), "Runtime": "cloudfront-js-2.0"})
    if found and found["live"] == code_mark(name, code):
        return found["arn"]                              # what runs is this code already
    path = code_file(code)
    try:
        if found is None:
            made = aws("cloudfront", "create-function", "--name", thing_name(name), "--function-config", config, "--function-code", f"fileb://{path}")
            etag = made.get("ETag")
        elif found["comment"] != code_mark(name, code):
            etag = aws("cloudfront", "update-function", "--name", thing_name(name), "--if-match", found["etag"], "--function-config", config, "--function-code", f"fileb://{path}").get("ETag")
        else:
            etag = found["etag"]
    finally:
        os.unlink(path)
    published = aws("cloudfront", "publish-function", "--name", thing_name(name), "--if-match", etag)
    return ((published.get("FunctionSummary") or {}).get("FunctionMetadata") or {}).get("FunctionARN") or (found or {}).get("arn")


def ensure_policy(aws: Aws, name: str, connect: str | None, found: dict | None) -> str:
    wanted = headers_policy(name, connect)
    if found is None:
        return aws("cloudfront", "create-response-headers-policy", "--response-headers-policy-config", json.dumps(wanted))["ResponseHeadersPolicy"]["Id"]
    held = found["config"]
    if (held.get("SecurityHeadersConfig"), held.get("CustomHeadersConfig")) != (wanted["SecurityHeadersConfig"], wanted["CustomHeadersConfig"]):
        etag = aws("cloudfront", "get-response-headers-policy", "--id", found["id"]).get("ETag")
        aws("cloudfront", "update-response-headers-policy", "--id", found["id"], "--if-match", etag, "--response-headers-policy-config", json.dumps(wanted))
        aws.say("Rewrote the site's response headers as this tool makes them" + (f" (the form's address: {connect})." if connect else "."))
    return found["id"]


def ensure_distribution(aws: Aws, name: str, wanted: dict, found: dict | None) -> dict:
    if found is None:
        made = aws("cloudfront", "create-distribution-with-tags", "--distribution-config-with-tags", json.dumps({"DistributionConfig": wanted, "Tags": {"Items": tags(name)}}))["Distribution"]
        aws.say(f"Made the CloudFront distribution {made['Id']} ({made['DomainName']}). It takes a few minutes to reach every edge.")
        return {"id": made["Id"], "arn": made["ARN"], "domain": made["DomainName"]}
    held = aws("cloudfront", "get-distribution-config", "--id", found["id"])
    config = held.get("DistributionConfig") or {}
    for origin in (config.get("Origins") or {}).get("Items") or []:
        if origin.get("DomainName") != wanted["Origins"]["Items"][0]["DomainName"]:
            raise NotOurs(f"The distribution {found['id']} reads from {origin.get('DomainName')}, not from this site's bucket. Nothing was changed.")
    if shape(config) != shape(wanted):
        aws("cloudfront", "update-distribution", "--id", found["id"], "--if-match", held["ETag"], "--distribution-config",
            json.dumps({**wanted, "CallerReference": config.get("CallerReference") or wanted["CallerReference"]}))
        aws.say(f"Put the distribution {found['id']} back as this tool makes it.")
    return found


def ensure_aliases(aws: Aws, zone: str, domain: str, www: bool, target: str) -> None:
    changes = []
    for host in names(domain, www):
        held = {r.get("Type"): r for r in records(aws, zone, host)}
        for kind in ("A", "AAAA"):
            if kind in held and alias_points(held[kind]) == target.rstrip(".").lower():
                continue
            changes.append({"Action": "UPSERT", "ResourceRecordSet": {"Name": host, "Type": kind,
                                                                       "AliasTarget": {"HostedZoneId": CLOUDFRONT_ZONE, "DNSName": target, "EvaluateTargetHealth": False}}})
    if changes:
        aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone, "--change-batch", json.dumps({"Comment": "factory-site", "Changes": changes}))


def create(aws: Aws, name: str, domain: str, zone: str, www: bool, connect: str | None) -> int:
    account, region = account_and_region(aws)
    zone_covers(aws, zone, domain)
    # EVERYTHING THAT CAN BE REFUSED IS ASKED FIRST, and only asked. A refusal leaves nothing half made.
    state = bucket_state(aws, name, account)
    oac, function, policy = find_oac(aws, name), find_function(aws, name), find_policy(aws, name)
    cert, there = find_cert(aws, name, domain), find_distribution(aws, name)
    if there and sorted(there["aliases"]) != sorted(names(domain, www)) and there["aliases"]:
        aws.say(f"The site {name} answered at {', '.join(there['aliases'])}; it is being put back to {', '.join(names(domain, www))}.")
    dns_free(aws, zone, domain, www, there["domain"] if there else None)
    # MADE FROM HERE ON, each only if it is not there (and put back as this tool makes it if it is).
    bucket = ensure_bucket(aws, name, account, region, state)
    cert = ensure_cert(aws, name, domain, www, zone, cert)
    oac_id = ensure_oac(aws, name, oac)
    function_arn = ensure_function(aws, name, domain, function)
    policy_id = ensure_policy(aws, name, connect, policy)
    dist = ensure_distribution(aws, name, distribution_config(name, domain, www, bucket, region, oac_id, cert, function_arn, policy_id), there)
    aws("s3api", "put-bucket-policy", "--bucket", bucket, "--expected-bucket-owner", account, "--policy", json.dumps(bucket_policy(bucket, dist["arn"])))
    ensure_aliases(aws, zone, domain, www, dist["domain"])
    aws.say(f"The site {name} is at https://{domain}/" + (f" (and https://www.{domain}/ sends people there)" if www else "") + ". It is empty until it is published:")
    aws.say(f"  python3 hosting/aws_site.py publish {name} --from site/out/{name} --bucket {bucket} --distribution {dist['id']}")
    aws.say(f"Its bucket is {bucket} and its distribution {dist['id']}: the workflow that publishes it is given these two (docs/SITES.md).")
    return 0


# Publishing.

def local_files(src: pathlib.Path) -> dict[str, dict]:
    if not (src / "index.html").is_file() or not (src / "404.html").is_file():
        raise Stop(f"{src} has no index.html and 404.html: it is not a built site. Build it with `python3 site/build.py` first.")
    found = {}
    for path in sorted(src.rglob("*")):
        if path.is_symlink():
            raise Stop(f"{path} is a symbolic link. Nothing was published: a built site has none.")
        if not path.is_file():
            continue
        key = path.relative_to(src).as_posix()
        kind = TYPES.get(path.suffix.lower())
        if kind is None:
            raise Stop(f"{key}: this tool does not know what kind of file a {path.suffix or 'file with no ending'} is, so it would be served wrongly. Nothing was published.")
        data = path.read_bytes()
        cache = LONG if FINGERPRINTED.search(key) else SHORT
        found[key] = {"path": str(path), "md5": hashlib.md5(data).hexdigest(), "type": kind, "cache": cache}
    return found


def publish(aws: Aws, name: str, src: pathlib.Path, bucket: str | None = None, distribution: str | None = None) -> int:
    files = local_files(src)
    account = aws.account()
    if bucket is None or distribution is None:
        if bucket_state(aws, name, account) != "ours":
            raise Stop(f"There is no site called {name} here yet: make it with `create {name} …`.")
        found = find_distribution(aws, name)
        if found is None:
            raise Stop(f"The site {name} has no distribution yet: run `create {name} …` again to finish it.")
        bucket, distribution = bucket_name(name, account), found["id"]
    owner = ("--expected-bucket-owner", account)
    held = {o["Key"]: o.get("ETag", "").strip('"') for o in aws("s3api", "list-objects-v2", "--bucket", bucket, *owner).get("Contents") or []}
    # The fingerprinted files first, the pages last: a page is never served before what it names is there.
    order = sorted(files, key=lambda k: (0 if FINGERPRINTED.search(k) else 2 if k.endswith(".html") else 1, k))
    sent = 0
    for key in order:
        one = files[key]
        if held.get(key) == one["md5"]:
            continue
        aws("s3api", "put-object", "--bucket", bucket, *owner, "--key", key, "--body", one["path"], "--content-type", one["type"], "--cache-control", one["cache"])
        sent += 1
    gone = sorted(set(held) - set(files))
    for start in range(0, len(gone), 1000):
        aws("s3api", "delete-objects", "--bucket", bucket, *owner, "--delete", json.dumps({"Objects": [{"Key": k} for k in gone[start:start + 1000]], "Quiet": True}))
    if sent or gone:
        aws("cloudfront", "create-invalidation", "--distribution-id", distribution, "--paths", "/*")
        aws.say(f"Published {name}: {sent} file{'' if sent == 1 else 's'} sent, {len(gone)} removed, {len(files) - sent} unchanged. CloudFront was told to forget what it held; "
                "people see the new pages within a few minutes.")
    else:
        aws.say(f"{name}: nothing has changed since it was last published. Nothing was sent.")
    return 0


# The form's backend.

def zipped() -> tuple[str, str]:
    """(a zip of hosting/contact/handler.py, the same bytes every time; its SHA-256 as Lambda writes it)."""
    code = (ROOT / "hosting" / "contact" / "handler.py").read_bytes()
    handle, path = tempfile.mkstemp(prefix="factory-site-contact-", suffix=".zip")
    os.close(handle)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        info = zipfile.ZipInfo("handler.py", date_time=(1980, 1, 1, 0, 0, 0))
        info.external_attr, info.compress_type = 0o644 << 16, zipfile.ZIP_DEFLATED
        z.writestr(info, code)
    return path, base64.b64encode(hashlib.sha256(pathlib.Path(path).read_bytes()).digest()).decode()


def lambda_trust(account: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole",
                                                    "Condition": {"StringEquals": {"aws:SourceAccount": account}}}]}


def topic_policy(topic: str, role_arn: str, account: str) -> dict:
    """Only the form's function may publish to the topic: nobody else in the account either. The account may still
    look after it (subscribe an address, read its settings, remove it)."""
    return {"Version": "2012-10-17", "Statement": [
        {"Sid": "TheFormPublishes", "Effect": "Allow", "Principal": {"AWS": role_arn}, "Action": "sns:Publish", "Resource": topic},
        {"Sid": "NobodyElsePublishes", "Effect": "Deny", "Principal": "*", "Action": "sns:Publish", "Resource": topic,
         "Condition": {"ArnNotEquals": {"aws:PrincipalArn": role_arn}}},
        {"Sid": "TheAccountLooksAfterIt", "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{account}:root"}, "Resource": topic,
         "Action": ["sns:GetTopicAttributes", "sns:SetTopicAttributes", "sns:Subscribe", "sns:ListSubscriptionsByTopic", "sns:DeleteTopic", "sns:TagResource", "sns:ListTagsForResource"]}]}


def role_leaves(topic: str, log_arn: str) -> dict:
    return {TOPIC_LEAVE: {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": "sns:Publish", "Resource": topic}]},
            LOG_LEAVE: {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"], "Resource": f"{log_arn}:*"}]}}


def role_there(aws: Aws, role: str, name: str, leaves: tuple) -> dict | None:
    found = aws("iam", "get-role", "--role-name", role, missing=("NoSuchEntity",))
    if found is None:
        return None
    inline = aws("iam", "list-role-policies", "--role-name", role).get("PolicyNames") or []
    attached = aws("iam", "list-attached-role-policies", "--role-name", role).get("AttachedPolicies") or []
    if not ours((found.get("Role") or {}).get("Tags"), name) or attached or set(inline) - set(leaves):
        raise NotOurs(f"There is already a role called {role} that this tool did not make, or that allows other things. Nothing was changed.")
    return {"arn": found["Role"]["Arn"], "inline": inline}


def topic_there(aws: Aws, topic: str, name: str) -> bool:
    if aws("sns", "get-topic-attributes", "--topic-arn", topic, missing=("NotFound",)) is None:
        return False
    if not ours(aws("sns", "list-tags-for-resource", "--resource-arn", topic).get("Tags"), name):
        raise NotOurs(f"There is already an SNS topic {topic} that this tool did not make. Nothing was changed.")
    return True


def log_there(aws: Aws, name: str, account: str, region: str) -> dict | None:
    log = log_name(name)
    found = next((g for g in aws("logs", "describe-log-groups", "--log-group-name-prefix", log).get("logGroups") or [] if g.get("logGroupName") == log), None)
    if found is None:
        return None
    if not ours(aws("logs", "list-tags-for-resource", "--resource-arn", f"arn:aws:logs:{region}:{account}:log-group:{log}").get("tags"), name):
        raise NotOurs(f"There is already a log group {log} that this tool did not make. Nothing was changed.")
    return found


def function_there(aws: Aws, name: str) -> dict | None:
    found = aws("lambda", "get-function", "--function-name", contact_name(name), missing=("ResourceNotFoundException",))
    if found is None:
        return None
    if not ours(found.get("Tags"), name) or (found.get("Configuration") or {}).get("PackageType", "Zip") != "Zip":
        raise NotOurs(f"There is already a function called {contact_name(name)} that this tool did not make. Nothing was changed.")
    return found


def wait_ready(aws: Aws, fn: str, tries: int = 60) -> dict:
    for _ in range(tries):
        config = aws("lambda", "get-function-configuration", "--function-name", fn)
        if config.get("State", "Active") in ("Active", "Inactive") and config.get("LastUpdateStatus", "Successful") == "Successful":
            return config
        if config.get("State") == "Failed" or config.get("LastUpdateStatus") == "Failed":
            raise Stop(f"Lambda could not make {fn} ready ({config.get('StateReasonCode') or config.get('LastUpdateStatusReasonCode') or 'no reason given'}).")
        aws.sleep(5)
    raise Stop(f"{fn} is still not ready. Run `contact` again in a moment: it carries on from here.")


def contact(aws: Aws, name: str, origins: list[str]) -> int:
    serverless.new_enough(aws)                           # first: can the `aws` command finish what it begins (the last step needs a recent one)?
    account, region = account_and_region(aws)
    fn, role = contact_name(name), contact_name(name)
    topic = f"arn:aws:sns:{region}:{account}:{contact_name(name)}"
    log_arn = f"arn:aws:logs:{region}:{account}:log-group:{log_name(name)}"
    env = {"TOPIC_ARN": topic, "ALLOWED_ORIGINS": ",".join(origins)}
    # Asked first, only asked: anything of these names that is not this tool's stops everything here.
    has_topic, log, held_role, there = topic_there(aws, topic, name), log_there(aws, name, account, region), role_there(aws, role, name, (TOPIC_LEAVE, LOG_LEAVE)), function_there(aws, name)
    address = aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) if there else None
    allowed = aws("lambda", "get-policy", "--function-name", fn, missing=("ResourceNotFoundException",)) if there else None
    # Made from here on.
    if not has_topic:
        aws("sns", "create-topic", "--name", contact_name(name), "--attributes", json.dumps({"KmsMasterKeyId": "alias/aws/sns"}),
            "--tags", *(f"Key={t['Key']},Value={t['Value']}" for t in tags(name)))
        aws.say(f"Made the topic {topic} (encrypted).")
    if log is None:
        aws("logs", "create-log-group", "--log-group-name", log_name(name), "--tags", ",".join(f"{t['Key']}={t['Value']}" for t in tags(name)))
    if not log or log.get("retentionInDays") != LOG_DAYS:
        aws("logs", "put-retention-policy", "--log-group-name", log_name(name), "--retention-in-days", str(LOG_DAYS))
    if held_role is None:
        role_arn = aws("iam", "create-role", "--role-name", role, "--description", f"The interest form of the site {name}: publish to its topic, write its log",
                       "--assume-role-policy-document", json.dumps(lambda_trust(account)), "--tags", json.dumps(tags(name)))["Role"]["Arn"]
    else:
        role_arn = held_role["arn"]
        aws("iam", "update-assume-role-policy", "--role-name", role, "--policy-document", json.dumps(lambda_trust(account)))
    for leave, document in role_leaves(topic, log_arn).items():
        aws("iam", "put-role-policy", "--role-name", role, "--policy-name", leave, "--policy-document", json.dumps(document))
    aws("sns", "set-topic-attributes", "--topic-arn", topic, "--attribute-name", "Policy", "--attribute-value", json.dumps(topic_policy(topic, role_arn, account)))
    path, sha = zipped()
    try:
        if there is None:
            asked = ["lambda", "create-function", "--function-name", fn, "--description", f"The interest form of the site {name} (hosting/contact/handler.py)",
                     "--runtime", RUNTIME, "--handler", "handler.lambda_handler", "--role", role_arn, "--zip-file", f"fileb://{path}", "--architectures", "arm64",
                     "--memory-size", str(CONTACT_MEMORY), "--timeout", str(CONTACT_TIMEOUT), "--environment", json.dumps({"Variables": env}),
                     "--tags", ",".join(f"{t['Key']}={t['Value']}" for t in tags(name))]
            for _ in range(6):                           # a role just made takes a moment before Lambda may take it
                if aws(*asked, missing=("InvalidParameterValueException",)) is not None:
                    break
                aws.sleep(10)
            else:
                raise Stop(f"Lambda would not make {fn}: it could not take the role {role} after a minute. Nothing answers anywhere. Run `contact` again in a minute.")
            aws.say(f"Made the function {fn}.")
        else:
            config = there.get("Configuration") or {}
            if config.get("CodeSha256") != sha:
                aws("lambda", "update-function-code", "--function-name", fn, "--zip-file", f"fileb://{path}")
                wait_ready(aws, fn)
                aws.say(f"Sent {fn} the code as it is now.")
            settings = ((config.get("Environment") or {}).get("Variables") or {})
            if settings != env or config.get("MemorySize") != CONTACT_MEMORY or config.get("Timeout") != CONTACT_TIMEOUT or config.get("Runtime") != RUNTIME:
                aws("lambda", "update-function-configuration", "--function-name", fn, "--environment", json.dumps({"Variables": env}), "--memory-size", str(CONTACT_MEMORY),
                    "--timeout", str(CONTACT_TIMEOUT), "--runtime", RUNTIME, "--role", role_arn)
    finally:
        os.unlink(path)
    wait_ready(aws, fn)
    aws("lambda", "put-function-concurrency", "--function-name", fn, "--reserved-concurrent-executions", str(CONTACT_COPIES))      # before it has an address
    if address is None:
        address = aws("lambda", "create-function-url-config", "--function-name", fn, "--auth-type", "NONE")
    endpoint = str(address.get("FunctionUrl") or "")
    if not CONNECT.fullmatch(endpoint):
        raise Stop(f"Lambda did not say what {fn}'s address is. Run `contact` again.")
    try:
        held = [one.get("Sid") for one in json.loads((allowed or {}).get("Policy") or "{}").get("Statement") or []]
    except ValueError:
        held = []
    for sid, how in PUBLIC:                              # last: until here the address answered nobody
        if sid not in held:
            aws("lambda", "add-permission", "--function-name", fn, "--statement-id", sid, *how)
    subscribed = aws("sns", "list-subscriptions-by-topic", "--topic-arn", topic).get("Subscriptions") or []
    aws.say(f"The form's address: {endpoint}")
    aws.say(f"It takes messages from {', '.join(origins)} only, at most {CONTACT_COPIES} at once, and passes each to the topic {topic}.")
    if subscribed:
        aws.say(f"The topic has {len(subscribed)} subscription{'' if len(subscribed) == 1 else 's'}. `aws sns list-subscriptions-by-topic --topic-arn {topic}` lists them.")
    else:
        aws.say("Nobody receives the messages yet. To have them sent to your own email address, run this once yourself (this tool is never given anybody's address):")
    aws.say(f"  aws sns subscribe --topic-arn {topic} --protocol email --notification-endpoint YOUR_ADDRESS")
    aws.say("AWS then emails that address a link to confirm: nothing is sent to it until the link is followed.")
    aws.say(f"Then build the site with `python3 site/build.py --contact-endpoint {endpoint}` (or set SITE_CONTACT_ENDPOINT for the workflow), and run `create` for the site "
            f"again with `--connect {endpoint}` so its pages may send to it.")
    return 0


# The role the publishing workflow takes.

def oidc_provider(aws: Aws, account: str, make: bool) -> str:
    for one in aws("iam", "list-open-id-connect-providers").get("OpenIDConnectProviderList") or []:
        if str(one.get("Arn", "")).endswith(f":oidc-provider/{GITHUB_OIDC}"):
            return one["Arn"]
    if not make:
        raise Stop("This account has no OpenID Connect provider for GitHub Actions yet, so no workflow can take a role in it. Nothing was made. "
                   "Add it once for the whole account (it is shared by every role that trusts GitHub), and run this again:\n"
                   f"  aws iam create-open-id-connect-provider --url https://{GITHUB_OIDC} --client-id-list sts.amazonaws.com\n"
                   "or give --make-provider and this tool adds exactly that.")
    made = aws("iam", "create-open-id-connect-provider", "--url", f"https://{GITHUB_OIDC}", "--client-id-list", "sts.amazonaws.com", "--tags", json.dumps(floor.TAGS))
    aws.say(f"Added GitHub Actions' OpenID Connect provider to the account ({GITHUB_OIDC}).")
    return made["OpenIDConnectProviderArn"]


def publisher_trust(provider: str, repo: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Federated": provider}, "Action": "sts:AssumeRoleWithWebIdentity",
                                                    "Condition": {"StringEquals": {f"{GITHUB_OIDC}:aud": "sts.amazonaws.com", f"{GITHUB_OIDC}:sub": f"repo:{repo}:ref:refs/heads/main"}}}]}


def publisher_leave(bucket: str, distribution_arn: str) -> dict:
    return {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": "s3:ListBucket", "Resource": f"arn:aws:s3:::{bucket}"},
        {"Effect": "Allow", "Action": ["s3:PutObject", "s3:DeleteObject"], "Resource": f"arn:aws:s3:::{bucket}/*"},
        {"Effect": "Allow", "Action": "cloudfront:CreateInvalidation", "Resource": distribution_arn}]}


def publisher(aws: Aws, name: str, repo: str, make_provider: bool) -> int:
    account = aws.account()
    if bucket_state(aws, name, account) != "ours":
        raise Stop(f"There is no site called {name} here yet: make it with `create {name} …` first.")
    dist = find_distribution(aws, name)
    if dist is None:
        raise Stop(f"The site {name} has no distribution yet: run `create {name} …` again to finish it.")
    role = publisher_name(name)
    held = role_there(aws, role, name, (SITE_LEAVE,))
    provider = oidc_provider(aws, account, make_provider)
    trust = json.dumps(publisher_trust(provider, repo))
    if held is None:
        arn = aws("iam", "create-role", "--role-name", role, "--description", f"Publishes the site {name}, from {repo}'s main branch only", "--max-session-duration", "3600",
                  "--assume-role-policy-document", trust, "--tags", json.dumps(tags(name)))["Role"]["Arn"]
    else:
        arn = held["arn"]
        aws("iam", "update-assume-role-policy", "--role-name", role, "--policy-document", trust)
    aws("iam", "put-role-policy", "--role-name", role, "--policy-name", SITE_LEAVE, "--policy-document", json.dumps(publisher_leave(bucket_name(name, account), dist["arn"])))
    upper = name.upper().replace("-", "_")
    aws.say(f"The role {arn} may be taken by GitHub Actions running on the main branch of {repo}, and by nothing else. It may list, put and delete files in "
            f"{bucket_name(name, account)} and invalidate the distribution {dist['id']}, and do nothing else.")
    aws.say(f"Set these as variables of {repo} (Settings, Secrets and variables, Actions, Variables). None is a secret:")
    aws.say(f"  SITE_{upper}_ROLE={arn}\n  SITE_{upper}_BUCKET={bucket_name(name, account)}\n  SITE_{upper}_DISTRIBUTION={dist['id']}\n  SITE_REGION={aws.region()}")
    return 0


# Seeing and taking away.

def survey(aws: Aws, name: str) -> dict:
    """Every part of a site, as it is now. A part of the site's name that is not this tool's stops everything."""
    account, region = account_and_region(aws)
    dist = find_distribution(aws, name)
    cert = find_cert(aws, name, None)
    domain = None
    if cert:
        domain = ((aws("acm", "describe-certificate", "--certificate-arn", cert, "--region", CERT_REGION).get("Certificate") or {}).get("DomainName"))
    topic = f"arn:aws:sns:{region}:{account}:{contact_name(name)}"
    return {"account": account, "region": region, "bucket": bucket_state(aws, name, account), "distribution": dist, "cert": cert, "domain": domain,
            "oac": find_oac(aws, name), "function": find_function(aws, name), "policy": find_policy(aws, name),
            "contact": function_there(aws, name), "contact_role": role_there(aws, contact_name(name), name, (TOPIC_LEAVE, LOG_LEAVE)),
            "topic": topic if topic_there(aws, topic, name) else None, "publisher": role_there(aws, publisher_name(name), name, (SITE_LEAVE,))}


def show(aws: Aws) -> int:
    found = []
    for one in (aws("cloudfront", "list-distributions").get("DistributionList") or {}).get("Items") or []:
        comment = one.get("Comment") or ""
        if comment.startswith("factory-site "):
            held = (aws("cloudfront", "list-tags-for-resource", "--resource", one["ARN"]).get("Tags") or {}).get("Items") or []
            name = comment[len("factory-site "):]
            if ours(held, name):
                found.append((name, one))
    if not found:
        aws.say("No sites here yet.")
    for name, one in sorted(found, key=lambda f: f[0]):
        form = aws("lambda", "get-function-url-config", "--function-name", contact_name(name), missing=("ResourceNotFoundException",))
        aliases = ", ".join((one.get("Aliases") or {}).get("Items") or []) or "(no name yet)"
        aws.say(f"{name:<12} {aliases:<44} {one['Id']:<16} {one.get('Status', ''):<11} {'on' if one.get('Enabled') else 'OFF'}"
                + (f"  form: {form.get('FunctionUrl')}" if form else ""))
    return 0


def delete(aws: Aws, name: str, yes: bool, zone: str | None = None, tries: int = 60) -> int:
    parts = survey(aws, name)
    account = parts["account"]
    bucket = bucket_name(name, account)
    held = [what for what, there in (("distribution", parts["distribution"]), ("certificate", parts["cert"]), ("bucket", parts["bucket"] != "absent"),
                                     ("origin access control", parts["oac"]), ("CloudFront function", parts["function"]), ("response-headers policy", parts["policy"]),
                                     ("form function", parts["contact"]), ("form role", parts["contact_role"]), ("form topic", parts["topic"]),
                                     ("publisher role", parts["publisher"])) if there]
    if not held:
        raise Stop(f"There is no site called {name} here. Nothing was removed.")
    if not yes:
        aws.say(f"The site {name} has: {', '.join(held)}. Every part is this tool's own.")
        aws.say(f"`delete {name} --yes` removes them all: its DNS records, the distribution (switched off first, which takes CloudFront some minutes), the bucket and EVERY file in it "
                "(every older copy too), the certificate, the form and its topic (its subscriptions go with it), and the publisher role. Nothing was removed.")
        return 0
    dist = parts["distribution"]
    if dist:
        # Its names first, so nothing points at a distribution that is going: only records that point at it.
        zone_hint = zone
        if zone_hint is None:
            aws.say(f"No --zone was given, so the DNS records for {', '.join(dist['aliases']) or 'the site'} were left: they point at nothing once the distribution is gone. "
                    "Give --zone to have those that point at it removed.")
        else:
            changes = []
            for host in dist["aliases"]:
                for record in records(aws, zone_hint, host):
                    if record.get("Type") in ("A", "AAAA") and alias_points(record) == (dist["domain"] or "").rstrip(".").lower():
                        changes.append({"Action": "DELETE", "ResourceRecordSet": record})
            if changes:
                aws("route53", "change-resource-record-sets", "--hosted-zone-id", zone_hint, "--change-batch", json.dumps({"Comment": "factory-site", "Changes": changes}))
                aws.say(f"Removed the DNS records that pointed at it ({', '.join(dist['aliases'])}).")
        config = aws("cloudfront", "get-distribution-config", "--id", dist["id"])
        if (config.get("DistributionConfig") or {}).get("Enabled"):
            aws("cloudfront", "update-distribution", "--id", dist["id"], "--if-match", config["ETag"], "--distribution-config", json.dumps({**config["DistributionConfig"], "Enabled": False}))
            aws.say(f"Switched the distribution {dist['id']} off. Waiting for CloudFront to finish (it can take a quarter of an hour)…")
        for _ in range(tries):
            now = aws("cloudfront", "get-distribution", "--id", dist["id"])
            if (now.get("Distribution") or {}).get("Status") == "Deployed":
                break
            aws.sleep(30)
        else:
            raise Stop(f"CloudFront has not yet finished switching {dist['id']} off. Run `delete {name} --yes` again later: it carries on from here.")
        aws("cloudfront", "delete-distribution", "--id", dist["id"], "--if-match", now["ETag"])
        aws.say(f"Removed the distribution {dist['id']}.")
    if parts["function"]:
        etag = aws("cloudfront", "describe-function", "--name", thing_name(name)).get("ETag")
        aws("cloudfront", "delete-function", "--name", thing_name(name), "--if-match", etag)
    if parts["policy"]:
        etag = aws("cloudfront", "get-response-headers-policy", "--id", parts["policy"]["id"]).get("ETag")
        aws("cloudfront", "delete-response-headers-policy", "--id", parts["policy"]["id"], "--if-match", etag)
    if parts["oac"]:
        etag = aws("cloudfront", "get-origin-access-control", "--id", parts["oac"]["Id"]).get("ETag")
        aws("cloudfront", "delete-origin-access-control", "--id", parts["oac"]["Id"], "--if-match", etag)
    if parts["cert"]:
        aws("acm", "delete-certificate", "--certificate-arn", parts["cert"], "--region", CERT_REGION)
    if parts["bucket"] != "absent":
        owner = ("--expected-bucket-owner", account)
        while True:
            inside = aws("s3api", "list-object-versions", "--bucket", bucket, *owner, "--max-items", "1000")
            objects = [{"Key": v["Key"], "VersionId": v["VersionId"]} for v in (inside.get("Versions") or []) + (inside.get("DeleteMarkers") or [])]
            if not objects:
                break
            aws("s3api", "delete-objects", "--bucket", bucket, *owner, "--delete", json.dumps({"Objects": objects, "Quiet": True}))
        aws("s3api", "delete-bucket", "--bucket", bucket, *owner)
        aws.say(f"Emptied and removed the bucket {bucket}.")
    if parts["contact"]:
        fn = contact_name(name)
        if aws("lambda", "get-function-url-config", "--function-name", fn, missing=("ResourceNotFoundException",)) is not None:
            aws("lambda", "delete-function-url-config", "--function-name", fn)      # first: from here on nobody can reach it
        aws("lambda", "delete-function", "--function-name", fn)
    for role, there in ((contact_name(name), parts["contact_role"]), (publisher_name(name), parts["publisher"])):
        if there:
            for leave in there["inline"]:
                aws("iam", "delete-role-policy", "--role-name", role, "--policy-name", leave, missing=("NoSuchEntity",))
            aws("iam", "delete-role", "--role-name", role, missing=("NoSuchEntity",))
    if parts["topic"]:
        aws("sns", "delete-topic", "--topic-arn", parts["topic"])
    aws.say(f"Removed the site {name}: {', '.join(held)}.")
    aws.say("Left, and how to remove each if you want to:")
    aws.say(f"  the form's log group {log_name(name)}, if it has one (its lines go by themselves after {LOG_DAYS} days): aws logs delete-log-group --log-group-name {log_name(name)}")
    aws.say("  the CNAME record in the zone that proved the domain for the certificate: harmless, and found in the Route 53 console under a name starting with an underscore.")
    aws.say(f"  GitHub Actions' OpenID Connect provider ({GITHUB_OIDC}), which other roles in the account may trust.")
    return 0


# --plan: nothing is asked of anybody.

class Ran(floor.Ran):
    pass


class Pretend:
    """AWS for --plan: every command a first run would send is printed, in order, and answered as an account would
    answer in which nothing of the site is there yet. What only AWS could say is written as a stand-in."""
    ACCOUNT = "000000000000"

    def __init__(self, say, region: str, domain: str = "DOMAIN"):
        self.say, self.region, self.domain, self.n = say, region, domain, 0

    def __call__(self, cmd, capture_output=True, text=True, input=None):
        args = list(cmd[1:-2] if cmd[-2:-1] == ["--output"] else cmd[1:])
        what = " ".join(args[:2])
        if what == "configure get":
            return Ran("")
        self.n += 1
        self.say(f"{self.n:>3}. aws {shlex.join(args)}")
        if what == serverless.CLI_ASK:
            return Ran("aws-cli/" + ".".join(str(n) for n in serverless.CLI_NEEDS))
        answers = {
            "sts get-caller-identity": self.ACCOUNT,
            "route53 get-hosted-zone": {"HostedZone": {"Name": self.domain + "."}},
            "route53 list-resource-record-sets": {"ResourceRecordSets": []},
            "cloudfront list-origin-access-controls": {}, "cloudfront list-response-headers-policies": {}, "cloudfront list-distributions": {},
            "acm list-certificates": {}, "logs describe-log-groups": {}, "iam list-open-id-connect-providers": {"OpenIDConnectProviderList": [{"Arn": f"arn:aws:iam::{self.ACCOUNT}:oidc-provider/{GITHUB_OIDC}"}]},
            "acm request-certificate": {"CertificateArn": f"arn:aws:acm:{CERT_REGION}:{self.ACCOUNT}:certificate/CERT-ID"},
            "cloudfront describe-function": None,
            "cloudfront create-origin-access-control": {"OriginAccessControl": {"Id": "OAC-ID"}},
            "cloudfront create-function": {"ETag": "ETAG"},
            "cloudfront publish-function": {"FunctionSummary": {"FunctionMetadata": {"FunctionARN": f"arn:aws:cloudfront::{self.ACCOUNT}:function/FUNCTION"}}},
            "cloudfront create-response-headers-policy": {"ResponseHeadersPolicy": {"Id": "POLICY-ID"}},
            "cloudfront create-distribution-with-tags": {"Distribution": {"Id": "DISTRIBUTION-ID", "ARN": f"arn:aws:cloudfront::{self.ACCOUNT}:distribution/DISTRIBUTION-ID", "DomainName": "DISTRIBUTION.cloudfront.net"}},
            "iam create-role": {"Role": {"Arn": f"arn:aws:iam::{self.ACCOUNT}:role/ROLE"}},
            "lambda create-function-url-config": {"FunctionUrl": f"https://url-id.lambda-url.{self.region}.on.aws/"},
            "lambda get-function-configuration": {"State": "Active", "LastUpdateStatus": "Successful"},
            "s3api list-objects-v2": {}, "sns list-subscriptions-by-topic": {},
        }
        if what == "acm describe-certificate":           # asked for the record that proves the domain, then issued
            self.certs = getattr(self, "certs", 0) + 1
            proof = {"Name": f"_PROOF.{self.domain}.", "Type": "CNAME", "Value": "_PROOF.acm-validations.aws."}
            return Ran({"Certificate": {"Status": "PENDING_VALIDATION", "DomainValidationOptions": [{"ResourceRecord": proof}]}} if self.certs == 1 else {"Certificate": {"Status": "ISSUED"}})
        if what in answers and answers[what] is not None:
            return Ran(answers[what])
        if args[1].startswith(("describe-", "get-", "list-", "head-")):
            return Ran(code=254, err="(--plan) NotFound NoSuchEntity ResourceNotFoundException NoSuchFunctionExists 404 Not Found NoSuchBucket NoSuchTagSet")
        return Ran({})


def planned(aws: Aws, domain: str = "DOMAIN") -> Aws:
    region = os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
    if not re.fullmatch(r"[a-z]{2}(?:-[a-z]+)+-\d", region):
        raise Stop("--plan asks AWS nothing, so it cannot ask your profile which region: set AWS_REGION.")
    say = aws.say
    say(f"REGION {region} (from AWS_REGION). NOTHING IS ASKED OF AWS AND NOTHING IS CHANGED. What a first run would send, in order, for an account in which nothing of the site is there "
        f"yet. The account is written {Pretend.ACCOUNT}, and what only AWS could say in capitals. A real run asks the first questions for real, and stops, changing nothing, at anything "
        "of the site's name that is not this tool's.")
    return Aws(run=Pretend(say, region, domain), say=lambda text: say("     (it would say: " + text.replace("\n", " ") + ")"), sleep=lambda seconds: None)


def main(argv: list[str] | None = None, aws: Aws | None = None) -> int:
    parser = argparse.ArgumentParser(description="The project's static sites on AWS (S3 behind CloudFront) and the interest form's backend: make, publish, list, take away.")
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("list", help="the sites in this account")
    new = sub.add_parser("create", help="make a site (bucket, certificate, distribution, DNS), or carry on making one")
    new.add_argument("name", help="short name for the site: lower-case letters, digits, dashes (org, com)")
    new.add_argument("--domain", required=True, help="the name it answers at, such as openfactoryfloor.org")
    new.add_argument("--zone", required=True, help="the Route 53 hosted zone id that holds the domain")
    new.add_argument("--www", action="store_true", help="answer at www. too, and send it to the bare name")
    new.add_argument("--connect", default="", help="the form's address (from `contact`): the site's pages may send to it")
    new.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing: print every aws command a first `create` would send")
    up = sub.add_parser("publish", help="put a built site in its bucket, remove what is gone, and refresh CloudFront")
    up.add_argument("name")
    up.add_argument("--from", dest="src", required=True, help="the built site, such as site/out/org")
    up.add_argument("--bucket", default="", help="the site's bucket (with --distribution: nothing else is looked up)")
    up.add_argument("--distribution", default="", help="the site's CloudFront distribution id")
    up.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing")
    form = sub.add_parser("contact", help="make the interest form's backend for a site")
    form.add_argument("name")
    form.add_argument("--origin", required=True, action="append", help="https://NAME the form's page is served from; give it again for each further one")
    form.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing")
    pub = sub.add_parser("publisher", help="make the role GitHub Actions takes to publish a site")
    pub.add_argument("name")
    pub.add_argument("--repo", required=True, help="OWNER/REPO whose main branch may publish")
    pub.add_argument("--make-provider", action="store_true", help="add GitHub Actions' OpenID Connect provider to the account if it has none")
    pub.add_argument("--plan", action="store_true", help="ask AWS nothing and change nothing")
    gone = sub.add_parser("delete", help="say what a site has; with --yes, remove it all")
    gone.add_argument("name")
    gone.add_argument("--yes", action="store_true", help="remove it, bucket and files and all")
    gone.add_argument("--zone", default="", help="the Route 53 hosted zone id its names are in: the A and AAAA records that point at its distribution are removed")
    args = parser.parse_args(argv)
    aws = aws or Aws()
    try:
        if args.what == "list":
            return show(aws)
        if not NAME.fullmatch(args.name):
            raise Stop("A site's name is lower-case letters, digits and dashes, starting with a letter, at most 20 long (org, com).")
        if args.what == "create":
            domain = args.domain.lower().rstrip(".")
            if not DOMAIN.fullmatch(domain) or domain.startswith("www."):
                raise Stop("--domain is the bare name, such as openfactoryfloor.org: no https://, no www., nothing after it.")
            if not ZONE.fullmatch(args.zone):
                raise Stop("--zone is a Route 53 hosted zone id, such as Z0123456789ABCDEFGHIJ.")
            if args.connect and not CONNECT.fullmatch(args.connect):
                raise Stop("--connect is an https address with nothing after the name, such as https://ID.lambda-url.REGION.on.aws/")
            if args.plan:
                aws = planned(aws, domain)
            return create(aws, args.name, domain, args.zone, args.www, args.connect or None)
        if args.what == "publish":
            if bool(args.bucket) != bool(args.distribution):
                raise Stop("Give --bucket and --distribution together, or neither.")
            if args.bucket and not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", args.bucket):
                raise Stop("--bucket is a bucket's name.")
            if args.distribution and not re.fullmatch(r"[A-Z0-9]{8,20}", args.distribution):
                raise Stop("--distribution is a CloudFront distribution id, such as E1ABCDEF2GHIJK.")
            if args.plan:
                aws = planned(aws)
            return publish(aws, args.name, pathlib.Path(args.src), args.bucket or None, args.distribution or None)
        if args.what == "contact":
            origins = []
            for origin in args.origin:
                if not ORIGIN.fullmatch(origin.rstrip("/")):
                    raise Stop(f"--origin {origin}: an origin is https://NAME, with nothing after the name.")
                origins.append(origin.rstrip("/"))
            if args.plan:
                aws = planned(aws)
            return contact(aws, args.name, origins)
        if args.what == "publisher":
            if not REPO.fullmatch(args.repo):
                raise Stop("--repo is OWNER/REPO.")
            if args.plan:
                aws = planned(aws)
            return publisher(aws, args.name, args.repo, args.make_provider)
        if args.zone and not ZONE.fullmatch(args.zone):
            raise Stop("--zone is a Route 53 hosted zone id, such as Z0123456789ABCDEFGHIJ.")
        return delete(aws, args.name, args.yes, args.zone or None)
    except Stop as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
