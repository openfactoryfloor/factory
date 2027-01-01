# The reader

A small function that reads one project on GitHub while nobody is looking. Later, a floor will use it to be up to date when you open it.

**Today it only measures.** It shows nothing, keeps nothing and changes nothing. No floor uses it, and no tool here makes it. Nothing below has been run against a real GitHub or a real AWS yet.

## What it does

It is started by hand with a project's number. It reads the project four times, writes in its log what that took, and forgets it all.

| Reading | What it tells |
|---|---|
| `first` | What a reading costs with nothing held |
| `again, same pass` | That GitHub's free "not modified" works |
| `again, another pass` | Whether it still works with a new pass |
| `as a page does` | What a page's own reading takes |

**What it may do on GitHub:** read that one project, with a fixed list of questions (`QUESTIONS` in `factory/reader.py`). Of files, only `factory.yml` and `docs/LESSONS.md`. Of branches, only the one `factory.yml` names, for [how a batch stands](BATCHING.md). Anything else a reading wants is not asked, and the log says what it was: a lessons file kept elsewhere, or a branch with a `/` in its name.

**Where its access comes from.** A read office: a function beside an account service, which holds the GitHub App's key. It is asked for a project by number. It answers with a pass that can only read that project, for an hour at most, or with one word saying why not. The pass stays in the reader's memory. The open project has no read office of its own yet.

**When it stops:** at half of what GitHub allows in an hour, after 150 seconds, and at any "no" from the office.

## Making it by hand

`hosting/reader_settings.py` says the same settings, and a test holds this page to it.

### The words in capitals

| Word | What it is |
|---|---|
| `ACCOUNT` | The AWS account's number |
| `REGION` | The floor's region |
| `NAME` | The floor's short name |
| `OFFICE` | The read office's function name. It ends in `-reads` |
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

`write-own-log.json`:

```json write-own-log
{"Version": "2012-10-17", "Statement": [{"Sid": "OwnLog", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
  "Resource": "arn:aws:logs:REGION:ACCOUNT:log-group:/aws/lambda/factory-floor-NAME-reader:*"}]}
```

`environment.json`:

```json environment
{"Variables": {"FACTORY_READ_OFFICE": "OFFICE"}}
```

### The order

The read office is made first, all but the leave to call it.

**1. The image**, at a checkout of the commit tagged v0.160.19. The floor itself may stay on the version it runs.

```sh
python3 hosting/aws_serverless.py image 0.160.19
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

**4. The role, and its two policies.** The office lets in a role of exactly this name.

```sh
aws iam create-role --role-name factory-floor-NAME-reader-lambda --description "The reader of the factory floor NAME" \
  --assume-role-policy-document file://trust.json --tags Key=project,Value=factory
aws iam put-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name ask-the-read-office --policy-document file://ask-the-read-office.json
aws iam put-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name write-own-log --policy-document file://write-own-log.json
```

**5. The function, held to one copy.** If Lambda says the role cannot be used yet, wait a minute and run the first command again.

```sh
aws lambda create-function --function-name factory-floor-NAME-reader --description "The reader of the factory floor NAME" \
  --package-type Image --code ImageUri=ACCOUNT.dkr.ecr.REGION.amazonaws.com/factory-app:0.160.19-lambda \
  --image-config '{"Command": ["factory.reader.handler"]}' --role arn:aws:iam::ACCOUNT:role/factory-floor-NAME-reader-lambda \
  --architectures arm64 --memory-size 1024 --timeout 180 --environment file://environment.json --tags project=factory
aws lambda wait function-active-v2 --function-name factory-floor-NAME-reader
aws lambda put-function-concurrency --function-name factory-floor-NAME-reader --reserved-concurrent-executions 1
aws lambda put-function-event-invoke-config --function-name factory-floor-NAME-reader --maximum-retry-attempts 0 --maximum-event-age-in-seconds 60
```

**6. The office's leave** for this role, as the office's own page says.

### Moving it to a later version

Push that version's image, then:

```sh
aws lambda update-function-code --function-name factory-floor-NAME-reader --image-uri ACCOUNT.dkr.ecr.REGION.amazonaws.com/factory-app:0.160.19-lambda
aws lambda wait function-updated-v2 --function-name factory-floor-NAME-reader
```

Its settings, role and log stay as they are.

### Check, before it is started

| Ask | The right answer |
|---|---|
| `aws lambda get-function --function-name factory-floor-NAME-reader` | One copy (`ReservedConcurrentExecutions` 1), 180 seconds, no `VpcConfig`, `Layers` or `DeadLetterConfig` |
| `aws lambda get-policy --function-name factory-floor-NAME-reader` | Not there: it lets nobody in |
| `aws lambda get-function-url-config --function-name factory-floor-NAME-reader` | Not there |
| `aws iam get-role --role-name factory-floor-NAME-reader-lambda --query Role.AssumeRolePolicyDocument` | Exactly `trust.json`: Lambda, and nobody else, may take on this role. Whoever could would be given passes |
| `aws iam list-role-policies --role-name factory-floor-NAME-reader-lambda` | Exactly the two names above |
| `aws iam list-attached-role-policies --role-name factory-floor-NAME-reader-lambda` | None |

The one `*` in the policies is the log's own streams, which Lambda names.

Anybody in the account whose own permissions allow calling any function can start it. They get one word, and use up some of the hour's passes.

## Starting it once

```sh
AWS_MAX_ATTEMPTS=1 aws lambda invoke --function-name factory-floor-NAME-reader --payload '{"read": NUMBER}' \
  --cli-binary-format raw-in-base64-out --cli-read-timeout 0 answer.json
aws logs tail /aws/lambda/factory-floor-NAME-reader --since 10m
```

Keep `AWS_MAX_ATTEMPTS` and `--cli-read-timeout`. Without them the command line gives up after a minute and starts it again.

`answer.json` is `{"reader": "done"}`. It never holds more than a word or two.

**Then once at the floor's own size**, to see what a small function costs in time:

```sh
aws lambda update-function-configuration --function-name factory-floor-NAME-reader --memory-size 256
aws lambda wait function-updated-v2 --function-name factory-floor-NAME-reader
```

Start it again, as above. Then put `1024` back the same way.

## What a right answer looks like

Every line begins `Reader NUMBER:`. They hold numbers and fixed words, and never a name, a title or a pass.

| Line | What to look for |
|---|---|
| `a pass in … s` | Twice |
| `reading first: whole, … s, processor … s` | `whole`, four times over. Time beyond the processor's is spent waiting for GitHub |
| `questions first: … asked, … charged, … free, … failed` | Some `failed` are ordinary: GitHub answers "not there" to some questions |
| `questions again, same pass: …` | Nearly all `free` |
| `questions again, another pass: …` | **Nearly all `free`: "not modified" outlives a pass. Nearly all `charged`: it does not** |
| `… not on the list`, and `not on the list first: … of contents/*` | What the reading wanted and was not asked: how many, then each shape. `N` is a number, `SHA` a commit, `*` anything else. Nothing of the project's is in it |
| `… wanted graphql` | How often a reading wanted what the reader has no way to ask |
| `connections …: … opened, … s added up` | How much goes on opening connections |
| `kind …: …` | The same for each kind of question, the slowest first |
| `allowance …: … of … left` | Well above half |
| `author access: answered` | Such a pass may ask what access an author has. `github said 403`: it may not |
| `the reading`, `the copy`, `drawn again` | How long a stored one would take to open |
| `done: nothing was kept` | The last line |

"Added up" counts questions asked side by side, so it is more than the time that passed.

| Instead | What it means |
|---|---|
| `no pass, …` | The office said no: `not listed`, `not installed`, `suspended`, `too many` or `refused`. `unavailable`: it could not be asked, or its answer was not right |
| `stopped, half the allowance` | Half the hour's allowance is used. Try again in an hour |
| `stopped, time` | 150 seconds were not enough |
| `stopped, not on the list` | A fault: a question was refused at the last check. It was not sent |
| `stopped, github said …`, `stopped, github not reached` | GitHub's own code, or no answer |
| `stopped, factory file` | The project's `factory.yml` cannot be used |
| `stopped, a fault` | A fault in the reader |
| `Reader: stopped, its settings.` | `FACTORY_READ_OFFICE` is missing or wrong |
| `Reader: refused.` | It was started with something other than `{"read": NUMBER}` |

## Stopping it at once

```sh
aws lambda put-function-concurrency --function-name factory-floor-NAME-reader --reserved-concurrent-executions 0
```

## Taking it all away

This first, then the office.

```sh
aws lambda delete-function --function-name factory-floor-NAME-reader
aws iam delete-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name ask-the-read-office
aws iam delete-role-policy --role-name factory-floor-NAME-reader-lambda --policy-name write-own-log
aws iam delete-role --role-name factory-floor-NAME-reader-lambda
aws logs delete-log-group --log-group-name /aws/lambda/factory-floor-NAME-reader
```

Nothing else was changed, so nothing else is put back.
