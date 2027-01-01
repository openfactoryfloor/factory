"""THE READER'S SETTINGS IN AWS (docs/READER.md): what its function and its role must be, exactly.

IT MAKES NOTHING AND ASKS NOTHING: it has no command, runs no program and holds no credential. The reader is made by hand, as
docs/READER.md says, and tests/test_reader.py holds that page to what is said here."""
from __future__ import annotations

HANDLER = "factory.reader.handler"
MEMORY, TIMEOUT, COPIES = 1024, 180, 1                   # MB; seconds (it stops itself at 150); and never two at once
RETRIES, EVENT_AGE, LOG_DAYS = 0, 60, 30
ASK, OWN_LOG = "ask-the-read-office", "write-own-log"    # its role's two policies, and there is no third


def function_name(name: str) -> str:
    return f"factory-floor-{name}-reader"


def role_name(name: str) -> str:
    """The read office's own policy lets in a role of exactly this name, and nobody else: changed here alone, the reader is refused."""
    return function_name(name) + "-lambda"


def environment(office: str) -> dict:
    return {"FACTORY_READ_OFFICE": office}


def policies(account: str, region: str, name: str, office: str) -> dict:
    """It may call ONE function, the read office, and write its own log. It may read no table, no secret and no other function."""
    return {ASK: {"Version": "2012-10-17", "Statement": [{"Sid": "AskTheReadOffice", "Effect": "Allow", "Action": "lambda:InvokeFunction",
                                                          "Resource": f"arn:aws:lambda:{region}:{account}:function:{office}"}]},
            OWN_LOG: {"Version": "2012-10-17", "Statement": [{"Sid": "OwnLog", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
                                                              "Resource": f"arn:aws:logs:{region}:{account}:log-group:/aws/lambda/{function_name(name)}:*"}]}}
