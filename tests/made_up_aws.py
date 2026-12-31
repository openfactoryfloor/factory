"""AWS, made up, for the tests of the shared store: a DynamoDB table and an S3 bucket that answer over the same
wire the real ones do (the request a test's server sends is the request AWS would be sent), and nothing real.

`Table` understands the handful of DynamoDB requests factory/store.py makes, and checks them as DynamoDB does: a
condition is read and worked out (not matched as a string), a stand-in name or value that is given and not used
is refused, as is one that is used and not given. It can be told to refuse, fail, throttle, answer slowly or not
at all, for everything or for one kind of request. `Bucket` is S3 with its conditions (`If-Match`,
`If-None-Match`)."""
import hashlib

import made_up_http as httperror
import io
import json
import re
import threading
import urllib.error
import urllib.parse

ACCESS = {"id": "AKIAIOSFODNN7EXAMPLE", "secret": "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "token": "MADE-UP-SESSION-TOKEN", "until": None}      # AWS's own published example
AWS_WORDS = "words of AWS's own that nobody should repeat"


class Resp:
    def __init__(self, body, headers=None, status=200):
        self.body, self.headers, self.status = json.dumps(body).encode() if not isinstance(body, bytes) else body, headers or {}, status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, most=-1):
        return self.body if most is None or most < 0 else self.body[:most]


class Invalid(Exception):
    pass


TOKEN = re.compile(r"\s*(attribute_not_exists|if_not_exists|AND\b|OR\b|<=|>=|<>|<|>|=|\(|\)|,|#[A-Za-z_]+|:[A-Za-z_]+)")


class Condition:
    """A DynamoDB condition, worked out against one item (or none)."""

    def __init__(self, text, names, values):
        self.tokens, self.names, self.values, self.used = [], names or {}, values or {}, set()
        at = 0
        while at < len(text):
            found = TOKEN.match(text, at)
            if not found:
                raise Invalid(f"cannot read the condition at {at}")
            self.tokens.append(found.group(1))
            at = found.end()

    def holds(self, item):
        self.item, self.at = item or {}, 0
        answer = self._or()
        if self.at != len(self.tokens):
            raise Invalid("the condition goes on after its end")
        return answer

    def _next(self):
        self.at += 1
        return self.tokens[self.at - 1]

    def _peek(self):
        return self.tokens[self.at] if self.at < len(self.tokens) else None

    def _or(self):
        answer = self._and()
        while self._peek() == "OR":
            self._next()
            answer = self._and() or answer
        return answer

    def _and(self):
        answer = self._term()
        while self._peek() == "AND":
            self._next()
            answer = self._term() and answer
        return answer

    def _name(self, token):
        if token not in self.names:
            raise Invalid(f"{token} is used and was not given")
        self.used.add(token)
        return self.names[token]

    def _value(self, token):
        if token not in self.values:
            raise Invalid(f"{token} is used and was not given")
        self.used.add(token)
        return self.values[token]

    def _term(self):
        token = self._next()
        if token == "(":
            answer = self._or()
            if self._next() != ")":
                raise Invalid("a bracket is not closed")
            return answer
        if token == "attribute_not_exists":
            if self._next() != "(":
                raise Invalid("attribute_not_exists wants a bracket")
            name = self._name(self._next())
            if self._next() != ")":
                raise Invalid("a bracket is not closed")
            return name not in self.item
        if not token.startswith("#"):
            raise Invalid("a comparison begins with a name")
        name, how, value = self._name(token), self._next(), self._value(self._next())
        held = self.item.get(name)
        if held is None or set(held) != set(value):      # not there, or of another kind: a comparison with it does not hold
            return False
        (kind, mine), = held.items()
        theirs = value[kind]
        if kind == "N":
            mine, theirs = float(mine), float(theirs)
        return {"=": mine == theirs, "<=": mine <= theirs, ">": mine > theirs, "<": mine < theirs, ">=": mine >= theirs, "<>": mine != theirs}[how]


class Table:
    """One DynamoDB table, made up. Every request is written down (`asked`: the operation, the item's name, the
    whole body, the timeout it was given)."""

    def __init__(self, name="factory-floor", region="eu-west-2"):
        self.name, self.region, self.items, self.asked, self.lock = name, region, {}, [], threading.Lock()
        self.how = None              # "down", "hang", or one of AWS's refusals by name: for every request
        self.only = None             # ...or only for these operations ("GetItem", ...), or for requests this says yes to
        self.gate, self.hung = threading.Event(), threading.Event()
        self.slow = None             # an Event: every request waits for it (a deliberately slow answer), at most `slow_for` seconds
        self.slow_for = 5
        self.busy = 0                # how many of a batch it leaves undone
        self.before = None           # called with (operation, name) before each request is done: to make things happen in between

    def no(self, req, code, kind):
        return httperror.HTTPError(req.full_url, code, "no", {}, io.BytesIO(json.dumps({"__type": "com.amazonaws.dynamodb.v20120810#" + kind,
                                                                                           "message": f"{AWS_WORDS}: {ACCESS['secret']}"}).encode()))

    def reads(self):
        return [one for one in self.asked if one[0] == "GetItem"]

    def writes(self):
        return [one for one in self.asked if one[0] != "GetItem"]

    def texts(self):
        """Everything in the table, as text: to look for what must never be there."""
        with self.lock:
            return json.dumps(self.items)

    def __call__(self, req, timeout):
        headers = {k.lower(): v for k, v in req.header_items()}
        assert req.full_url == f"https://dynamodb.{self.region}.amazonaws.com/", req.full_url
        assert req.get_method() == "POST" and headers["content-type"] == "application/x-amz-json-1.0"
        assert headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=") and f"/{self.region}/dynamodb/aws4_request" in headers["authorization"]
        target, body = headers["x-amz-target"].split(".", 1)[1], json.loads(req.data)
        assert headers["x-amz-target"].startswith("DynamoDB_20120810.")
        many = [one["DeleteRequest"]["Key"]["name"]["S"] for one in (body.get("RequestItems") or {}).get(self.name, ())]      # BatchWriteItem: written down under the first
        name = many[0] if many else (body.get("Key") or body.get("Item"))["name"]["S"]
        self.asked.append((target, name, body, timeout))
        if self.before is not None:
            self.before(target, name)
        if self.slow is not None:
            self.slow.wait(min(self.slow_for, timeout))
            if not self.slow.is_set():
                raise TimeoutError("timed out")
        struck = self.how is not None and (self.only is None or (target in self.only if not callable(self.only) else self.only(target, name)))
        if struck:
            if self.how == "down":
                raise urllib.error.URLError("no route, and " + ACCESS["secret"])
            if self.how == "hang":                       # says nothing until it is let go, or the asker's patience runs out
                self.hung.set()
                self.gate.wait(timeout)
                raise TimeoutError("timed out")
            raise self.no(req, 500 if self.how in ("InternalServerError", "ServiceUnavailable") else 400, self.how)
        if body.get("TableName", next(iter(body.get("RequestItems") or {}), None)) != self.name:
            raise self.no(req, 400, "ResourceNotFoundException")
        try:
            with self.lock:
                return Resp(getattr(self, "_" + target)(name, body))
        except Invalid as e:
            raise httperror.HTTPError(req.full_url, 400, "no", {}, io.BytesIO(json.dumps({"__type": "com.amazon.coral.validate#ValidationException", "message": str(e)}).encode()))
        except KeyError:
            raise self.no(req, 400, "ConditionalCheckFailedException") from None

    def _check(self, name, body, more=""):
        """The condition, if there is one: KeyError when it does not hold. Every stand-in given must be used."""
        names, values = body.get("ExpressionAttributeNames"), body.get("ExpressionAttributeValues")
        text = body.get("ConditionExpression")
        if text is None:
            if (names or values) and not more:
                raise Invalid("stand-ins were given and there is no expression")
            return
        if names == {} or values == {}:
            raise Invalid("an empty set of stand-ins is refused")
        condition = Condition(text, names, values)
        holds = condition.holds(self.items.get(name))
        used = condition.used | set(re.findall(r"[#:][A-Za-z_]+", more))
        unused = (set(names or {}) | set(values or {})) - used
        if unused:
            raise Invalid(f"given and not used: {sorted(unused)}")
        if not holds:
            raise KeyError(name)

    def _GetItem(self, name, body):
        if body.get("ConsistentRead") is not True:
            raise Invalid("this app reads consistently")
        return {"Item": self.items[name]} if name in self.items else {}

    def _PutItem(self, name, body):
        self._check(name, body)
        if len(json.dumps(body["Item"])) > 400_000:
            raise Invalid("Item size has exceeded the maximum allowed size")
        self.items[name] = body["Item"]
        return {}

    def _DeleteItem(self, name, body):
        self._check(name, body)
        self.items.pop(name, None)
        return {}

    def _BatchWriteItem(self, name, body):
        """For deleting alone. `busy`: how many of them are left undone, as AWS may."""
        (names,) = body["RequestItems"].values()
        if set(body) != {"RequestItems"} or not 0 < len(names) <= 25 or len({json.dumps(one) for one in names}) != len(names) or any(set(one) != {"DeleteRequest"} or set(one["DeleteRequest"]) != {"Key"} for one in names):
            raise Invalid("not a batch this table knows")
        for one in names[self.busy:]:
            self.items.pop(one["DeleteRequest"]["Key"]["name"]["S"], None)
        return {"UnprocessedItems": {self.name: names[:self.busy]} if self.busy else {}}

    def _UpdateItem(self, name, body):
        update = body["UpdateExpression"]
        found = re.fullmatch(r"ADD (#[a-z]+) (:[a-z]+)(?: SET (#[a-z]+) = if_not_exists\((#[a-z]+), (:[a-z]+)\))?", update)
        if not found or body.get("ReturnValues") != "UPDATED_NEW":
            raise Invalid("not an update this table knows")
        self._check(name, body, more=update)
        names, values = body["ExpressionAttributeNames"], body["ExpressionAttributeValues"]
        item = self.items.setdefault(name, {"name": {"S": name}})
        count = names[found.group(1)]
        item[count] = {"N": str(int(item.get(count, {"N": "0"})["N"]) + int(values[found.group(2)]["N"]))}
        if found.group(3):
            if names[found.group(3)] != names[found.group(4)]:
                raise Invalid("not an update this table knows")
            item.setdefault(names[found.group(3)], values[found.group(5)])
        return {"Attributes": {count: item[count]}}

    def remove_what_has_lapsed(self, now):
        """DynamoDB's own time-to-live, which runs when it likes: here, when a test says."""
        with self.lock:
            for name in [name for name, item in self.items.items() if "until" in item and int(item["until"]["N"]) <= now]:
                del self.items[name]


class Bucket:
    """One S3 bucket, made up, with S3's conditions. `held`: {path: text}. Every request is written down."""

    def __init__(self, name="factory-kept", region="eu-west-2"):
        self.name, self.region, self.held, self.asked, self.lock = name, region, {}, [], threading.Lock()
        self.how, self.only, self.before = None, None, None      # "down" or an HTTP status, for every request or only for these methods
        # As S3 answers a role that may read and write objects and may not list the bucket (what the hosting tools
        # give a floor): an object that is not there is "refused" (403), not "not found". `missing_write`: what a
        # write on the condition "still this version" answers when the object is gone (404 as AWS documents it;
        # nobody here has seen what such a role is told). `unreadable`: objects that are there and refuse every
        # read (403), as one locked with a key the role may not use would.
        self.no_list, self.missing_write, self.unreadable = False, 404, set()

    @staticmethod
    def tag(text):
        return '"' + hashlib.md5(text.encode()).hexdigest() + '"'

    def texts(self):
        with self.lock:
            return json.dumps(self.held)

    def __call__(self, req, timeout):
        url, method = urllib.parse.urlsplit(req.full_url), req.get_method()
        headers = {k.lower(): v for k, v in req.header_items()}
        assert url.netloc == f"{self.name}.s3.{self.region}.amazonaws.com", url.netloc
        assert headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=")
        self.asked.append((method, url.path, {k: v for k, v in headers.items() if k.startswith("if-")}))
        if self.before is not None:
            self.before(method, url.path)
        if self.how is not None and (self.only is None or method in self.only):
            if self.how == "down":
                raise urllib.error.URLError("no route, and " + ACCESS["secret"])
            raise httperror.HTTPError(req.full_url, self.how, "no", {}, io.BytesIO(AWS_WORDS.encode()))
        no = lambda code: httperror.HTTPError(req.full_url, code, "no", {}, io.BytesIO(b""))      # noqa: E731
        with self.lock:
            there = self.held.get(url.path)
            if method == "GET":
                if there is None:
                    raise no(403 if self.no_list else 404)
                if url.path in self.unreadable:
                    raise no(403)
                if headers.get("if-none-match") == self.tag(there):
                    raise no(304)
                return Resp(there.encode(), {"ETag": self.tag(there)})
            assert method == "PUT", method
            if headers.get("if-none-match") == "*" and there is not None:
                raise no(412)
            if "if-match" in headers and there is None:
                raise no(self.missing_write)             # as AWS documents it, 404: nothing there to match
            if "if-match" in headers and headers["if-match"] != self.tag(there):
                raise no(412)
            self.held[url.path] = req.data.decode()
            return Resp(b"", {"ETag": self.tag(self.held[url.path])})


class Secrets:
    """AWS Secrets Manager, made up: GetSecretValue and nothing else. `held`: {a secret's name or ARN: its value}.
    Every request is written down. It can be told to refuse (one of AWS's refusals by name) or to be out of reach
    ("down"), for every request or for the next `times` of them."""

    def __init__(self, held=None, region="eu-west-2"):
        self.held, self.region, self.asked, self.how, self.times = dict(held or {}), region, [], None, None

    def __call__(self, req, timeout):
        headers = {k.lower(): v for k, v in req.header_items()}
        assert req.full_url == f"https://secretsmanager.{self.region}.amazonaws.com/", req.full_url
        assert req.get_method() == "POST" and headers["content-type"] == "application/x-amz-json-1.1" and headers["x-amz-target"] == "secretsmanager.GetSecretValue", headers
        assert headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=") and f"/{self.region}/secretsmanager/aws4_request" in headers["authorization"]
        body = json.loads(req.data)
        assert sorted(body) == ["SecretId"], body
        self.asked.append((body["SecretId"], timeout))
        how = self.how if self.times is None or self.times > 0 else None
        if self.times:
            self.times -= 1
        if how == "down":
            raise urllib.error.URLError("no route, and " + ACCESS["secret"])
        if how is None and body["SecretId"] not in self.held:
            how = "ResourceNotFoundException"
        if how is not None:
            raise httperror.HTTPError(req.full_url, 500 if how == "InternalServiceError" else 400, "no", {}, io.BytesIO(json.dumps(
                {"__type": how, "Message": f"{AWS_WORDS}: {' '.join(str(v) for v in self.held.values())}"}).encode()))
        value = self.held[body["SecretId"]]
        return Resp({"ARN": "arn:aws:secretsmanager:eu-west-2:123456789012:secret:made-up-AbCdEf", "Name": "made-up", "VersionId": "made-up",
                     **({"SecretString": value} if isinstance(value, str) else {"SecretBinary": "bWFkZS11cA=="})})


class Functions:
    """AWS Lambda's own API, made up: Invoke without waiting (invocation type Event), and nothing else. Every
    event it was handed is written down, with the function it was for. `how`: an HTTP status to refuse with, or
    "down", for every request or for the next `times` of them."""

    def __init__(self, region="eu-west-2"):
        self.region, self.invoked, self.asked, self.how, self.times = region, [], 0, None, None

    def __call__(self, req, timeout):
        headers = {k.lower(): v for k, v in req.header_items()}
        found = re.fullmatch(rf"https://lambda\.{self.region}\.amazonaws\.com/2015-03-31/functions/([A-Za-z0-9_-]+)/invocations", req.full_url)
        assert found, req.full_url
        assert req.get_method() == "POST" and headers["x-amz-invocation-type"] == "Event", headers
        assert headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=") and f"/{self.region}/lambda/aws4_request" in headers["authorization"]
        assert "x-amz-invocation-type" in headers["authorization"].split("SignedHeaders=")[1].split(",")[0].split(";")       # signed, so it cannot be changed on the way
        self.asked += 1
        how = self.how if self.times is None or self.times > 0 else None
        if self.times:
            self.times -= 1
        if how == "down":
            raise urllib.error.URLError("no route, and " + ACCESS["secret"])
        if how is not None:
            raise httperror.HTTPError(req.full_url, how, "no", {}, io.BytesIO(json.dumps({"Message": f"{AWS_WORDS}: {ACCESS['secret']}"}).encode()))
        self.invoked.append((found.group(1), json.loads(req.data), timeout))
        return Resp(b"", status=202)
