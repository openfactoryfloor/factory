"""THE READER'S SETTINGS IN AWS (docs/READER.md): what its function and its role must be, exactly.

IT MAKES NOTHING AND ASKS NOTHING: it has no command, runs no program and holds no credential. The reader is made by hand, as
docs/READER.md says, and tests/test_reader.py holds that page to what is said here."""
from __future__ import annotations

HANDLER = "factory.reader.handler"
MEMORY, TIMEOUT, COPIES = 1024, 180, 3                   # MB; seconds (it stops itself at 120); and three projects at once at most
RETRIES, EVENT_AGE, LOG_DAYS = 0, 60, 30
ASK, KEEP, OWN_LOG = "ask-the-read-office", "keep-its-readings", "write-own-log"      # its role's three policies, and there is no fourth


def function_name(name: str) -> str:
    return f"factory-floor-{name}-reader"


def role_name(name: str) -> str:
    """The read office's own policy lets in a role of exactly this name, and nobody else: changed here alone, the reader is refused."""
    return function_name(name) + "-lambda"


def environment(office: str, name: str, host: str) -> dict:
    """`host`: the floor's own address, without https://, which every name in its tables begins with."""
    return {"FACTORY_READ_OFFICE": office, "FACTORY_COPY": f"dynamodb://factory-floor-{name}-copy", "FACTORY_HOSTED": f"https://{host}", "FACTORY_GITHUB_NEWS": f"dynamodb://factory-floor-{name}-inbox"}


def policies(account: str, region: str, name: str, office: str, host: str) -> dict:
    """It may call ONE function, the read office; get, put and delete items of ITS OWN in the floor's table of stored copies, by how their names
    begin, and of the floor's only delete a copy; look at its switch in the table of marks; and write its own log. It may read no other item, no secret and no other function."""
    table = f"arn:aws:dynamodb:{region}:{account}:table/factory-floor-{name}-copy"

    def named(like: str) -> dict:                        # (`Null`: ForAllValues alone would also hold for a request that names no item)
        return {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": [f"{host}|{like}"]}, "Null": {"dynamodb:LeadingKeys": "false"}}
    forgets = named("copy/*")                             # and by the one request that deletes and is told nothing of what was there, as the receiver's (aws_serverless.forget_leave)
    forgets["ForAllValues:StringEquals"] = {"dynamodb:Attributes": ["name"]}
    forgets["Null"]["dynamodb:Attributes"] = "false"
    forgets["StringEqualsIfExists"] = {"dynamodb:ReturnConsumedCapacity": "NONE"}
    return {ASK: {"Version": "2012-10-17", "Statement": [{"Sid": "AskTheReadOffice", "Effect": "Allow", "Action": "lambda:InvokeFunction",
                                                          "Resource": f"arn:aws:lambda:{region}:{account}:function:{office}"}]},
            KEEP: {"Version": "2012-10-17", "Statement": [{"Sid": "ItsOwn", "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"],
                                                           "Resource": table, "Condition": named("reader/*")},
                                                          {"Sid": "ForgetTheFloorsCopy", "Effect": "Allow", "Action": "dynamodb:BatchWriteItem", "Resource": table, "Condition": forgets},
                                                          {"Sid": "LookAtTheSwitch", "Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": f"arn:aws:dynamodb:{region}:{account}:table/factory-floor-{name}-inbox",
                                                           "Condition": named("reader/on")}]},
            OWN_LOG: {"Version": "2012-10-17", "Statement": [{"Sid": "OwnLog", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                                                              "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/lambda/{function_name(name)}:*"}]}}
