# The reader

A small function that reads a project on GitHub while nobody is looking, and keeps what it read.

The floor opens from it, for the projects [it is switched on for](#the-switch). It is off for every project until then, and no tool here makes it.

## What it does

It is given a project's number. It reads the project as a page does, and keeps the reading in the floor's table of [stored copies](SERVERLESS.md#the-stored-copy), under names of its own. Nothing is decided from it. It cannot write to GitHub.

- **One reading at a time** for a project, and four a minute at most. Asked meanwhile, it reads once more at the end.
- **If any answer is missing, nothing is kept.** The last reading stays.
- Kept for 14 days after the last reading.

**When it is started:** when GitHub says something happened at the project; and by the floor, when somebody opens the page and something came since the last reading, or nothing was checked for 15 minutes.

**Who is shown it:** somebody GitHub says may write to the project, asked with their own sign-in before anything is opened. Everybody else's page reads GitHub as it always did.

**When the page does not use it,** and reads GitHub as the person: there is no reading, something was decided on the floor since it, the person pressed Refresh, or the reader was started and made no newer one within a minute. Once a day the page also has a reading of the person's own made behind it, which is what the floor's history is kept from.

**A press never goes by it.** Every deciding press reads GitHub at that moment ([what is decided on](APP.md#what-is-decided-on)).

**What it may do on GitHub:** read that one project, with a fixed list of questions (`QUESTIONS` in `factory/reader.py`). Of files, only `factory.yml` and `docs/LESSONS.md`. Of branches, only the one `factory.yml` names, for [how a batch stands](BATCHING.md). A reading that wants anything else is not kept, and the log says what it was: a lessons file kept elsewhere, or a branch with a `/` in its name.

**Where its access comes from.** A read office: a function beside an account service, which holds the GitHub App's key. It is asked for a project by number. It answers with a pass that can only read that project, for an hour at most, or with one word saying why not. The pass stays in the reader's memory, for 50 minutes at most. The open project has no read office of its own yet.

**When it stops:** at half of what GitHub allows in an hour, after two minutes, and at any "no" from the office.

**When it forgets:** at `not installed` or `suspended` it deletes what it kept, and the floor's own copy. At `not listed`, only what it kept. At any other "no", nothing. Taking a project off with [the command](SERVERLESS.md#the-command), given `--copy`, deletes both. So does [what hears from GitHub](SERVERLESS.md#told-by-github), when GitHub says a project was taken away and it was given the table.

## What it keeps

Of a reading, these and nothing else (`PARTS` and `OF_A_CHANGE` in `factory/copied.py`). GitHub shows all of it to anybody who may read the project, but for who may write to it, which only people who may write can ask.

| Of | Fields |
|---|---|
| The reading | `repository`, `as_of`, `days`, `rules`, `note`, `open_cut_short`, `closed_cut_short`, `review_station`, `unattended`, `numbers`, `summary` |
| Each change, in `open`, `accepted` and `closed` | `number`, `title`, `url`, `draft`, `labels`, `opened`, `updated`, `head`, `author`, `events`, `review_skipped`, `sent_back`, `item`, `requester`, `commit_authors`, `builder_pushed`, `lessons_alone`, `tests`, `tests_failed`, `test_failures`, `versions`, `last`, `stands`, `since`, `waited`, `by`, `in_short`, `passed_alone`, `clashes`, `merges_by_itself`, `ended`, `took`, `minutes` |
| Releases, requests and the rest | `lines`, `hoppers`, `lessons`, `sending`: numbers, titles, names, times, states and links. Never the words of a description, a comment or a file |

Beside it, GitHub's own answers cut to the fields of [the stored copy](SERVERLESS.md#the-stored-copy), so that the next reading asks only what moved. With both go the project's number, its name and whether it is private.

## Making it by hand

`hosting/reader_settings.py` says the same settings, and a test holds this page to it.

### The words in capitals

| Word | What it is |
|---|---|
| `ACCOUNT` | The AWS account's number |
| `REGION` | The floor's region |
| `NAME` | The floor's short name |
| `OFFICE` | The read office's function name. It ends in `-reads` |
| `HOST` | The floor's address, without `https://`: what its `FACTORY_HOSTED` says |
| `NUMBER` | The project's number on GitHub: `gh api repos/OWNER/PROJECT --jq .id` |

Put the real values in before running anything. None is secret.

### The files

`trust.json`:

```json trust
{"Version": "2012-10-17", "Statement": [{"Effect": "Allow", "Principal": {"Service": "lambda.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
```

`ask-the-read-office.json`:

```json ask-the-read-office
{"Version": "2012-10-17", "Statement": [{"Sid": "AskTheReadOffice", "Effect": "Allow", "Action": "lambda:InvokeFunction",
  "Resource": "arn:aws:lambda:REGION:ACCOUNT:function:OFFICE"}]}
```

`keep-its-readings.json`:

```json keep-its-readings
{"Version": "2012-10-17", "Statement": [
  {"Sid": "ItsOwn", "Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:DeleteItem"], "Resource": "arn:aws:dynamodb:REGION:ACCOUNT:table/factory-floor-NAME-copy", "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["HOST|reader/*"]}, "Null": {"dynamodb:LeadingKeys": "false"}}},
  {"Sid": "ForgetTheFloorsCopy", "Effect": "Allow", "Action": "dynamodb:BatchWriteItem", "Resource": "arn:aws:dynamodb:REGION:ACCOUNT:table/factory-floor-NAME-copy", "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["HOST|copy/*"]}, "ForAllValues:StringEquals": {"dynamodb:Attributes": ["name"]}, "Null": {"dynamodb:LeadingKeys": "false", "dynamodb:Attributes": "false"}, "StringEqualsIfExists": {"dynamodb:ReturnConsumedCapacity": "NONE"}}},
  {"Sid": "LookAtTheSwitch", "Effect": "Allow", "Action": "dynamodb:GetItem", "Resource": "arn:aws:dynamodb:REGION:ACCOUNT:table/factory-floor-NAME-inbox", "Condition": {"ForAllValues:StringLike": {"dynamodb:LeadingKeys": ["HOST|reader/on"]}, "Null": {"dynamodb:LeadingKeys": "false"}}}]}
```

`write-own-log.json`:

```json write-own-log
{"Version": "2012-10-17", "Statement": [{"Sid": "OwnLog", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
  "Resource": "arn:aws:logs:REGION:ACCOUNT:log-group:/aws/lambda/factory-floor-NAME-reader:*"}]}
```

`environment.json`:

```json environment
{"Variables": {"FACTORY_READ_OFFICE": "OFFICE", "FACTORY_COPY": "dynamodb://factory-floor-NAME-copy", "FACTORY_HOSTED": "https://HOST", "FACTORY_GITHUB_NEWS": "dynamodb://factory-floor-NAME-inbox"}}
```

### The order

The read office is made first, all but the leave to call it. The floor must keep [the stored copy](SERVERLESS.md#the-stored-copy) and be [told by GitHub](SERVERLESS.md#told-by-github): both tables are used.

**1. The image**, at a checkout of the commit tagged v0.160.21. The floor and the function GitHub's deliveries come to move to the same version before it is switched on.

```sh
python3 hosting/aws_serverless.py image 0.160.21
```

**2. Look first.** Each must answer that it is not there. **If either is there, stop.**

```sh
aws lambda get-function --function-name factory-floor-NAME-reader
aws iam get-role --role-name factory-floor-NAME-reader-lambda
```

**3. The log.**

```sh
aws logs create-log-group --log-group-name /aws/lambda/factory-floor-NAME-reader --tags project=factory
aws logs put-retention-policy --log-group-name /aws/lambda/factory-floor-NAME-reader --retention-in-days 30
```

**4. The role, and its three policies.** The office lets in a role of exactly this name.

```sh
aws iam create-role --role-name factory-floor-NAME-reader-lambda --description "The reader of the factory floor NAME" \
  --assume-role-policy-document file://trust.json --tags Key=project,Value=factory
aws iam put-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name ask-the-read-office --policy-document file://ask-the-read-office.json
aws iam put-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name keep-its-readings --policy-document file://keep-its-readings.json
aws iam put-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name write-own-log --policy-document file://write-own-log.json
```

**5. The function, held to three copies.** If Lambda says the role cannot be used yet, wait a minute and run the first command again.

```sh
aws lambda create-function --function-name factory-floor-NAME-reader --description "The reader of the factory floor NAME" \
  --package-type Image --code ImageUri=ACCOUNT.dkr.ecr.REGION.amazonaws.com/factory-app:0.160.21-lambda \
  --image-config '{"Command": ["factory.reader.handler"]}' --role arn:aws:iam::ACCOUNT:role/factory-floor-NAME-reader-lambda \
  --architectures arm64 --memory-size 1024 --timeout 180 --environment file://environment.json --tags project=factory
aws lambda wait function-active-v2 --function-name factory-floor-NAME-reader
aws lambda put-function-concurrency --function-name factory-floor-NAME-reader --reserved-concurrent-executions 3
aws lambda put-function-event-invoke-config --function-name factory-floor-NAME-reader --maximum-retry-attempts 0 --maximum-event-age-in-seconds 60
```

**6. The office's leave** for this role, as the office's own page says.

### Moving it to a later version

Push that version's image, then:

```sh
aws lambda update-function-code --function-name factory-floor-NAME-reader --image-uri ACCOUNT.dkr.ecr.REGION.amazonaws.com/factory-app:0.160.21-lambda
aws lambda wait function-updated-v2 --function-name factory-floor-NAME-reader
```

Its settings, role and log stay as they are.

**From a version before 0.160.21**, run these first, with the two files above:

```sh
aws iam put-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name keep-its-readings --policy-document file://keep-its-readings.json
aws lambda update-function-configuration --function-name factory-floor-NAME-reader --environment file://environment.json
aws lambda wait function-updated-v2 --function-name factory-floor-NAME-reader
aws lambda put-function-concurrency --function-name factory-floor-NAME-reader --reserved-concurrent-executions 3
```

### Check, before it is started

| Ask | The right answer |
|---|---|
| `aws lambda get-function --function-name factory-floor-NAME-reader` | Three copies (`ReservedConcurrentExecutions` 3), 180 seconds, no `VpcConfig`, `Layers` or `DeadLetterConfig` |
| `aws lambda get-policy --function-name factory-floor-NAME-reader` | Not there, until [the floor opens from it](#having-the-floor-open-from-it). Then exactly the floor's role and the receiver's |
| `aws lambda get-function-url-config --function-name factory-floor-NAME-reader` | Not there |
| `aws iam get-role --role-name factory-floor-NAME-reader-lambda --query Role.AssumeRolePolicyDocument` | Exactly `trust.json`: Lambda, and nobody else, may take on this role. Whoever could would be given passes |
| `aws iam list-role-policies --role-name factory-floor-NAME-reader-lambda` | Exactly the three names above |
| `aws iam list-attached-role-policies --role-name factory-floor-NAME-reader-lambda` | None |

The `*`s in the policies are the log's own streams, which Lambda names, and the projects' numbers.

Anybody in the account whose own permissions allow calling any function can start it. They get one word, and use up some of the hour's passes.

## Having the floor open from it

`RECEIVER` is the function GitHub's deliveries come to, and `RECEIVER-ROLE` its role.

**1. Who may start it:** those two, and nobody else.

```sh
aws lambda add-permission --function-name factory-floor-NAME-reader --statement-id the-floor --action lambda:InvokeFunction \
  --principal arn:aws:iam::ACCOUNT:role/factory-floor-NAME-lambda
aws lambda add-permission --function-name factory-floor-NAME-reader --statement-id the-receiver --action lambda:InvokeFunction \
  --principal arn:aws:iam::ACCOUNT:role/RECEIVER-ROLE
aws lambda get-policy --function-name factory-floor-NAME-reader
```

**2. Tell both its name.** Add `FACTORY_READER`, `factory-floor-NAME-reader`, to the settings of the floor's function and of `RECEIVER`, in the Lambda console, and change no other. Until it is switched on, nothing is different.

### The switch

One item says which projects it is on for, by their numbers. It is looked at every time.

```sh
aws dynamodb put-item --table-name factory-floor-NAME-inbox --item \
  '{"name": {"S": "HOST|reader/on"}, "value": {"S": "{\"projects\": [NUMBER]}"}, "version": {"S": "1"}}'
```

**Off, for every project at once:**

```sh
aws dynamodb delete-item --table-name factory-floor-NAME-inbox --key '{"name": {"S": "HOST|reader/on"}}'
```

Nothing starts the reader then, one that is warm reads nothing more, and every page reads GitHub as the person. A reading already under way ends, within two minutes, and is shown to nobody. What was kept ends within 14 days.

## Starting it once

It must be switched on for the project.


```sh
AWS_MAX_ATTEMPTS=1 aws lambda invoke --function-name factory-floor-NAME-reader --payload '{"read": NUMBER}' \
  --cli-binary-format raw-in-base64-out --cli-read-timeout 0 answer.json
aws logs tail /aws/lambda/factory-floor-NAME-reader --since 10m
```

Keep `AWS_MAX_ATTEMPTS` and `--cli-read-timeout`. Without them the command line gives up after a minute and starts it again.

`answer.json` is `{"reader": "done"}`. It never holds more than a word or two. `busy`: a reading was going on, and it reads once more.

## What a right answer looks like

Every line begins `Reader NUMBER:`. They hold numbers and fixed words, and never a name, a title or a pass.

| Line | What to look for |
|---|---|
| `reading first: whole, … s, processor … s` | `whole`: read and kept. `first`: everything was asked. `as a page does`: only what had moved. Time beyond the processor's is spent waiting for GitHub |
| `questions …: … asked, … charged, … free, … failed` | Started again within 50 minutes, nearly all `free`. Some `failed` are ordinary: GitHub answers "not there" |
| `allowance …: … of … left`, twice | The most and the least GitHub said was left. Well above half. It need not agree with what was `charged` |

| Instead | What it means |
|---|---|
| `busy` | One was reading already. It reads once more |
| `not on the list …: … of contents/*` | What the reading wanted and was not asked: how many, then each shape. `N` is a number, `SHA` a commit, `*` anything else. Nothing of the project's is in it. It is then not kept |
| `… wanted graphql`, more than 0 | It wanted what the reader has no way to ask: whether the weekly request for lessons was edited. It is then not kept |
| `forgotten` | What was kept of the project is deleted (above) |
| `no pass, …` | The office said no: `not listed`, `not installed`, `suspended`, `too many` or `refused`. `unavailable`: it could not be asked, or its answer was not right |
| `stopped, half the allowance` | Half the hour's allowance is used. Try again in an hour |
| `stopped, switched off` | [The switch](#the-switch) is not on for the project. Nothing was asked |
| `stopped, time` | Two minutes were not enough |
| `stopped, an answer is missing` | Something could not be read, or not asked. Nothing was kept |
| `stopped, whose it is was not said` | The project has no change and no workflow run yet, where GitHub says whether it is private |
| `stopped, another project` | GitHub's answers were of another project. Nothing was kept |
| `stopped, not kept` | Too large, or the project was forgotten meanwhile |
| `stopped, the table` | The table would not answer |
| `stopped, not on the list` | A fault: a question was refused at the last check. It was not sent |
| `stopped, github said …`, `stopped, github not reached` | GitHub's own code, or no answer |
| `stopped, factory file` | The project's `factory.yml` cannot be used |
| `stopped, a fault` | A fault in the reader |
| `Reader: stopped, its settings.` | `FACTORY_READ_OFFICE`, `FACTORY_COPY`, `FACTORY_HOSTED` or `FACTORY_GITHUB_NEWS` is missing or wrong |
| `Reader: refused.` | It was started with something other than `{"read": NUMBER}` |

## Taking it all away

Switch it off, take `FACTORY_READER` off both functions, then this, then the office.

```sh
aws lambda delete-function --function-name factory-floor-NAME-reader
aws iam delete-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name ask-the-read-office
aws iam delete-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name keep-its-readings
aws iam delete-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name write-own-log
aws iam delete-role --role-name factory-floor-NAME-reader-lambda
aws logs delete-log-group --log-group-name /aws/lambda/factory-floor-NAME-reader
```

What it kept in the table ends by itself within 14 days.
