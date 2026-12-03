# Several copies, one store, and a floor that runs only when it is asked

A [hosted floor](HOSTING.md) is one copy of the app that is always on. This page is about the first step away from that: a hosted copy that keeps what it must remember in **one store**, outside itself, so that any number of copies sharing that store behave as one server.

It is off unless you name a table (`--store`). Without it nothing here applies: the copy is exactly as [Hosting](HOSTING.md) describes, and none of this code is even loaded.

## Why

An always-on copy costs what an always-on machine costs, whether anybody opens the floor that day or not. The aim is to pay only when it is used: to run the floor on AWS Lambda, where a copy runs for the length of a request and costs nothing between.

Lambda changes what a copy may assume:

- **It is frozen between requests.** Nothing happens "behind the scenes" unless a request is being answered.
- **Several copies run at once**, and any of them may answer any request.
- **A copy may vanish at any moment**, with whatever was in its memory.

Until now the copy kept a great deal in its own memory: who is signed in, sign-ins part-way through, what was already asked of GitHub, whose turn it is to decide, the newest reading. That ties it to one process that never stops. So everything that must outlive one request, or be the same for every copy, now has a home outside the copy.

The first half of this page is the store, which any hosted copy can be given. The second half is the floor [on Lambda](#on-aws-lambda), which needs it: the entry, [setting one up](#setting-one-up), and [what it costs](#what-a-floor-costs-a-month). **None of it has been run against AWS yet** ([what has and has not been run](#what-it-has-been-run-against)).

## Turning it on

```
python3 -m factory.app --hosted https://floor.example.com --sign-in Iv23... --repo OWNER/REPO \
    --keep s3://BUCKET/PREFIX --keep-sign-ins KEY --store dynamodb://TABLE
```

or `FACTORY_STORE=dynamodb://TABLE` beside the settings in [Hosting](HOSTING.md#running-it). It needs all of:

| | Why |
|---|---|
| `--hosted` | Only a hosted copy has anybody to share with. |
| `--keep s3://…` | Two things are too large for a table (the history with the last reading, and the cost report). They stay in the kept place, and it must be one every copy can reach: a bucket, not a directory. |
| `--keep-sign-ins KEY` | Sessions are then in the table, tokens and all. **Nothing that is or could become access is ever in the table unlocked**, and the only lock this app has is AWS KMS ([why](HOSTING.md#staying-signed-in-across-a-restart)). So no key, no store. |

A copy given a store without every one of those refuses to start, and says which is missing. So does one whose table is not there, or whose role may not use it. A table that only cannot be reached at that moment is said in the log and the copy starts: until the table answers, nobody is taken to be signed in.

**The table.** One DynamoDB table, with a partition key called `name` (a string) and no sort key, and time-to-live turned on for the attribute `until`:

```
aws dynamodb create-table --table-name factory-floor --billing-mode PAY_PER_REQUEST \
    --attribute-definitions AttributeName=name,AttributeType=S --key-schema AttributeName=name,KeyType=HASH
aws dynamodb update-time-to-live --table-name factory-floor --time-to-live-specification Enabled=true,AttributeName=until
```

Give the copy's role `dynamodb:GetItem`, `PutItem`, `UpdateItem` and `DeleteItem` on that one table, and nothing else of DynamoDB. It already has `s3:GetObject` and `s3:PutObject` on its folder of the bucket, and `kms:Encrypt` and `kms:Decrypt` on its key. `AWS_REGION` says where the table is. For a floor on Lambda, [`hosting/aws_serverless.py`](../hosting/aws_serverless.py) makes the table and the role ([below](#setting-one-up)); [`hosting/aws_floor.py`](../hosting/aws_floor.py), for a floor that is always on, does not.

Several floors may share one table: every name in it begins with the floor's own address. Turn on encryption at rest and point-in-time recovery as you would for any table; the app does not depend on either.

**Turning it on signs everybody out once**, as any restart without kept sign-ins does: sessions made before are in the old copy's memory, or in `sign-ins.json`, and not in the table. A copy with a store does not use `sign-ins.json` and empties it as it starts.

## What a copy remembered, and where it lives now

The whole list of what the server holds beyond one request. "Lost" means: the copy that held it vanished, or, for the store, the thing was deleted.

| What | Without a store | With a store | How long | If it is lost |
|---|---|---|---|---|
| A session: the person's token, refresh token, when each ends, their GitHub name, how they signed in | Memory (the refresh token also in `sign-ins.json`, locked, when sign-ins are kept) | The table: `session/HASH`, the two tokens locked together by KMS | Up to a week (twelve hours where tokens cannot be renewed) | They sign in again |
| A copy's own unlocked copy of a session's token, and the person's floors | Memory | Each copy's memory: **a saving only**, used only after the table has said, for this request, that the session is there and unchanged | Until the session changes or ends | KMS is asked once, and the door is asked afresh |
| A one-click sign-in part-way through: its `state`, its PKCE verifier | Memory | `attempt/HASH`: a hash of the `state`; the verifier locked by KMS | Ten minutes | "That sign-in cannot be finished": they begin again |
| A code sign-in part-way through: GitHub's device code, when GitHub was last asked | Memory | `attempt/HASH`: the device code locked by KMS; `asking/HASH`, a lease, so one copy asks GitHub at a time | Fifteen minutes | They begin again |
| How many wrong `state`s came back for an attempt | Memory | `wrong/HASH`, a counter | Ten minutes | The count begins again |
| Who has one of the 200 places, and since when (the house, the two safe minutes) | Memory | `house`: one small thing, changed by compare-and-set | As long as each place | Nobody is signed out. The count begins from nothing, so more than 200 could be in for a while |
| How often each caller has begun a sign-in | Memory (`Callers`) | `caller/HASH`, under a hash of their address | Ten minutes | They may begin five more |
| One renewal at a time for a session | A lock in memory | `renewing/HASH`, a lease of 45 seconds | The renewal | It lapses by itself |
| "GitHub could not be asked to renew a moment ago" (not again for half a minute) | Memory | Each copy's memory | Half a minute | GitHub is asked once more, by one copy at a time |
| What a person may do on each project, when the door last said yes, the grace while GitHub is down, a no not asked about again for a minute | Memory, for each person | **Each copy's memory, for each person.** A copy asks GitHub itself, with the person's own access, before it shows them anything. Nothing one copy learned lets anybody in on another | Five minutes; a quarter of an hour's grace | The door is asked again |
| What was already asked of GitHub from here (a release, a merge, a go-ahead…) | Memory, for everybody let in (`Room.asked`), and a note in the history | `asked/PROJECT/HASH`, written **before** anything is sent | A quarter of an hour | It could be asked for twice. The note in the history still says it was asked |
| One decision at a time, and how many have had their turn | A lock and a counter in memory | `acting/PROJECT`, a lease; `turns/PROJECT`, a counter | A decision | The lease lapses in a minute |
| "This person has just decided: read at once for them" | Memory | In `room/PROJECT` | A quarter of an hour | Their next look may wait a minute for a reading that failed just before |
| Everybody's newest reading, and when somebody last decided | Memory (`Room.newest`, `decided`) | `room/PROJECT` says which reading is newest; the reading itself is in the kept history | Five minutes | The next person reads GitHub with their own access |
| A person's own last reading, with what it cost them | Memory | Each copy's memory | Five minutes | They are given everybody's newest, which does not say what it cost; or GitHub is read again |
| A reading going on behind an older one that was handed out | A thread | A **job** in `room/PROJECT`, and `job/reading/PROJECT`, a lease | Until it is done | The job is still there for the next copy |
| Why a person's last reading failed (not tried again for five minutes) | Memory, for each person | In `room/PROJECT`, under a hash of that person's session: said to them on every copy, and to nobody else (it may speak of their own hourly allowance) | Five minutes | It is tried again sooner |
| The cost report | Memory, for an hour | An object in the kept place; `room/PROJECT` says when it was made | An hour | It is worked out again when somebody asks |
| "A cost report is being worked out", and why the last try failed | Memory | A job in `room/PROJECT`, and `job/cost/PROJECT`, a lease; the failure in `room/PROJECT` | Until it is done; a minute | The lease lapses in a minute and the next copy with the chance does it |
| The history, with the last reading whole and the short history of the cost | One object in the kept place, written whole by one writer, behind the scenes | The same object, written **on a condition**, in the request that changed it | Kept | Steps older than a week are lost, and nothing more |
| The kept sign-ins (`sign-ins.json`) and their one writer | The kept place, when sign-ins are kept | Not used: sessions are in the table | | |
| What GitHub answered last time, for each person, so as to ask only "has this changed?" | Memory, for each person | Each copy's memory, for each person | The session | A reading on a copy that has not made one for that person is paid for in full from their hourly allowance |
| Who a token is, as GitHub names them | Memory, for each person | Each copy's memory | The session | One request to GitHub |
| "The KMS key said no a moment ago" | Memory | Each copy's memory | Half a minute | KMS is asked once more |
| How long the last sign-in was to last (what the sign-in card tells a newcomer) | Memory | `usual`, read by each copy once a minute at most | Until the next sign-in | The card says seven days |

## What is in the table, exactly

Every name begins with the floor's address and `|`. A HASH is a SHA-256.

| Name | What it holds |
|---|---|
| `house` | For each sign-in part-way through and each session: a hash, and two times |
| `attempt/HASH` | Under a hash of what the browser holds while signing in. `web`, `began`, `until`; for one click, `state` (a hash of the state), `used`, and the PKCE verifier **locked**; for a code, `interval`, `asked`, and the device code **locked** |
| `wrong/HASH` | A count |
| `session/HASH` | Under a hash of the session's id. The id is the cookie's value and is never kept, so nothing in the table can be used as a cookie. `login`, `how` (`click` or `code`), `began`, `until`, `token_until`, `early`, `renewable`, and `locked`: the access token and the refresh token together, **locked** |
| `caller/HASH` | Under a hash of a caller's address: the times they began a sign-in in the last ten minutes |
| `usual` | How long the last sign-in was to last, and whether its token can be renewed |
| `room/PROJECT` | Which reading is newest and which version of the history holds it; when somebody last decided; what is left to be done, with a hash of the session that asked; why the last cost report failed, and why each person's last reading failed (under a hash of their session), in the app's own words; when the cost report was made and what it cost to ask; hashes of the sessions that have just decided |
| `asked/PROJECT/HASH` | Under a hash of what was asked (which line, change or request): when, and whether it was sent |
| `turns/PROJECT` | A count |
| `asking/HASH`, `renewing/HASH`, `acting/PROJECT`, `job/KIND/PROJECT` | Leases: a random word for the owner, and when it lapses |
| `begun/KIND/PROJECT/HASH` | How many times one job (under a hash of what it is) has been begun: a count, kept an hour |

**Locked** means locked by AWS KMS with the floor's key, for words that tie it to this floor's address, this session or attempt, and when it began and must end ([as for kept sign-ins](HOSTING.md#staying-signed-in-across-a-restart)). Locked bytes moved to another record, another floor or a later ending do not open, and a record that will not open is removed.

No token, refresh token, device code, verifier, `state`, cookie, client secret or AWS access is in the table in the clear, and none of them, nor anything KMS locked, is ever in a log line, an error or an answer. The tests look for every one of them in the whole table after every case.

**The access token is now kept**, locked. Without a store it lives only in the memory of the running copy, and a floor that keeps sign-ins keeps only the refresh token. Copies cannot share a session without sharing its token, so this is what a store changes. Decide with that in mind.

And in the kept place, as before: each project's `history.json` (or `OWNER__REPO.history.json` for one project), and beside it `cost.json` (`OWNER__REPO.cost.json`), the last cost report whole.

## Who can do what with it

- **Somebody who can read the table and nothing else** learns who is signed in (their GitHub names), how and since when, which projects are being read, and what was decided when. A caller's address is kept as a hash, but there are few enough addresses that a determined reader could try them all. They cannot sign in as anybody: no cookie is there, and every token is locked by a key they cannot use.
- **Somebody who can also write the table** can sign people out; fill the house so nobody can sign in, or empty it; clear a caller's count; clear the note that something was already asked for (a person would still have to press the button again, and GitHub still decides whether it happens); hold up decisions and readings by taking leases; and leave a job that makes a copy read GitHub as a signed-in person, spending that person's hourly allowance, with the result shown only to people already let in. They cannot make a session that opens, move one to another cookie, or give one a later ending. They can put back an older record of a session: its tokens are by then spent or lapsed, GitHub refuses them, and the session ends. So the table must be writable by the app alone.
- **Somebody who holds the copy's own role** (the table, the bucket and the key) can unlock every token in the table, and so can act on GitHub as each person who is signed in, within what the GitHub App may do for them. That was already so for refresh tokens on a floor that keeps sign-ins; with a store it is so for access tokens too, with no renewal needed. Keep the role to the copies alone. Every unlocking is in AWS's record (CloudTrail), with the floor's address and the session's hash.
- **AWS** is trusted with the tokens: KMS is sent each one to lock it.

## The rule, and how each part keeps it

**Two copies sharing one store cannot be told from one.**

**Signed in everywhere, signed out everywhere.** Every request asks the table whether its session is there: one read. A copy remembers the unlocked token of a session it has seen, so that KMS is not asked every time, but it uses what it remembers only after the table has answered for this request that the session is there and is the same version. Signing out removes the record, so the very next request to any copy is refused. A session's end is checked against the clock on every request. A cookie that matches nothing costs one read and asks nobody else.

**A copy that has not seen you asks the door afresh.** Before it shows anything, it unlocks your token and asks GitHub, with your own access, what you may do on each project: exactly what a copy does after a restart. GitHub's no on every project ends the session for every copy. If GitHub will not say, that copy lets nobody in on a guess; it tries again half a minute later.

**A sign-in begun on one copy is finished on another, once.** The attempt is in the table. The copy the browser comes back to marks it used by compare-and-set: of two copies handed the same way back at the same instant, one signs the person in and the other says the attempt was used. Wrong `state`s are counted in one step in the table, so the fifth spends the attempt wherever it arrives. For a code, one copy at a time asks GitHub (a lease), and no more often than GitHub said (the time of the last ask is in the table).

**A refresh token is never spent twice.** GitHub's refresh token works once. The copy that renews takes a lease on the session (`renewing/HASH`, 45 seconds), looks again in case another copy has just renewed, asks GitHub, locks the new pair and puts it in the old one's place only if the record is still the one it read. A copy that finds the lease taken waits up to four seconds for the new pair and otherwise carries on with the token it holds, which is still good for ten minutes. Then:

| What happens | What comes of it |
|---|---|
| The copy dies before GitHub was asked | The lease lapses in 45 seconds. The next copy renews |
| The copy dies after GitHub answered and before the new pair was saved | The lease lapses. The next copy offers the spent token, GitHub refuses, the session ends: the person signs in again, and nothing worse |
| GitHub answered and the table or KMS would not take the new pair | The copy keeps the pair in memory and saves it at that person's next request there. If it dies first: as the line above |
| Somebody signs out, on any copy, while a renewal is under way | The new pair has nowhere to go: nothing is brought back |

**The limits are counted once.** The 200 places are one thing in the table, changed by compare-and-set, so two copies cannot each let in 200. The two safe minutes and "the oldest unfinished sign-in gives up its place" are worked out from it exactly as before. Before a session is put out as "not used since its token lapsed", its own record is read: one whose token was renewed after all keeps its place. A caller's five sign-ins in ten minutes are one list in the table, however many copies they come through.

**A decision is sent once.** Before anything is sent to GitHub, the copy writes down that it is being asked for, and only one copy can write that (put-if-absent): the same button pressed on two copies at the same instant is one request to GitHub and one "already asked for". The mark stays for a quarter of an hour whether or not GitHub's answer came back, and whether or not the copy lived to see it: a lost answer, or a copy that died in the middle, holds everybody back on every copy. Only a decision refused before anything was sent takes its mark back. Decisions are taken one at a time across all copies by a lease the deciding copy keeps taking again while it works; if it dies, the lease lapses in a minute. A decision that cannot have its turn in thirty seconds is refused, and says nothing was sent.

**One reading, one cost report, one history.** The newest reading anybody let in made is everybody's, on every copy; a reading begun before somebody decided is not. The history is one object in the bucket, as before. A copy that adds to it writes it back on the condition that nobody else wrote meanwhile (`If-Match`); if somebody did, it reads theirs, adds its own steps to that, and writes again. Two copies adding steps at the same instant both end up in it. (Read-change-write on a condition, and not a log to append to, because the app may only read and write an object by name: a log would need listing, and tidying.) An older reading never takes the place of a newer one another copy kept.

**Nothing happens behind the scenes that is not written down.** Without a store, the copy reads GitHub in a thread behind an older reading it has handed out, and works the cost out behind an answer that says `working`. With one, what would be done behind the scenes is written in the table as a **job** (what, which project, a hash of whose session asked, when), the answer says so honestly (`reading: true`, `working: true`), and the job is done by whichever copy next has the chance: [`SignIns.run_jobs()`](../factory/shared.py). It is done as the person who asked, with their own access, if they are still signed in and still let in; otherwise it is dropped and the next person to ask leaves it again as themselves. One copy does a job at a time (a lease it keeps taking again); one that dies leaves a lease that lapses in a minute, and the job is still there. A reading that nobody has begun after ten seconds is done by the next request that wants it, within that request.

A copy that is a long-lived process (a container) calls `run_jobs()` itself, in a thread, as soon as a job is left. On Lambda there is no such thread: the function is run once more, for the jobs alone ([below](#what-is-left-to-be-done-later)). No answer depends on either having run: the tests freeze it and have another copy do the work.

A job that was begun three times and never ended (each copy that took it died, or was cut off for taking too long) is not begun a fourth time: it is said to have failed, to the person who asked, and a person may ask again.

**Fail closed where it matters, soft where it only saves.** When the table cannot be asked (refused, throttled, failing, or silent for three seconds): nobody is taken to be signed in, though the copy remembers them; no sign-in is begun or finished; a sign-out that could not be done says so; a decision is refused and says nothing was sent. What is only a saving fails soft: without the shared reading each person reads for themselves, and a history that could not be kept is said once in the log and stops no reading. One person's request waiting on the table holds up nobody else. The bucket is given eight seconds; while one request waits on it for a project's history, others on the same copy who want that history wait behind it, and no longer.

## What it costs to ask

Counted against the made-up table, for one project. A read is one `GetItem`; a write is one `PutItem`, `UpdateItem` or `DeleteItem`, whether or not its condition held.

| Request | Table reads | Table writes | Bucket | KMS |
|---|---|---|---|---|
| Any request from somebody signed in (`/me`, `/projects`, `describe`): is the session there? | 1 | 0 | | |
| …the first on a copy that has not seen them (and the door is asked: one request to GitHub for each project) | 1 | 0 | | 1 |
| `state` or `history`, when somebody's reading is young | 2 | 0 | a read only when the history has changed since this copy last looked | |
| **An ordinary page view**: `/me`, `/projects`, `describe`, `state`, `history` | 7 | 0 | | |
| `state` when the reading has aged: hands out the old one and leaves a job | 4 | 1 | | |
| `run_jobs()` doing that reading (and several hundred requests to GitHub) | 8 | 6 | 1 write | |
| `run_jobs()` with nothing to do | 2 for each project | 0 | | |
| The first reading ever, or "Read again" | 5 | 2 | 2 reads, 1 write | |
| Beginning a one-click sign-in (`/signin/start`), with the caller's count | 3 | 3 | | 1 |
| Coming back (`/signin/callback`) | 2 | 6 | | 2 |
| A request that renews the token (every eight hours for each person) | 3 | 4 | | 1 |
| …the next request on another copy, which takes the new token up | 1 | 0 | | 1 |
| A decision | 7 | 7 | 1 write | |
| The same decision pressed again (refused) | 6 | 4 | | |
| `cost`, a kept report | 2 | 0 | a read the first time on a copy | |
| `cost`, the first ask: leaves a job, then one read a second for up to twenty seconds while it waits | 4 or more | 1 | | |
| Signing out | 1 | 3 | | |

`house` is the one thing that grows with the floor: some hundred bytes for each person signed in or signing in, twenty kilobytes with all 200 places taken, read and written whole when somebody signs in or out. Everything else is a few hundred bytes. At DynamoDB's on-demand prices a floor a team uses all day costs cents a month; AWS's own price list is the word on it.

## Where two copies can still be told from one

Nothing here makes a copy more willing than one server would be. In these places it is less, or slower, and they are written down so that nobody has to find them:

- **While GitHub cannot be reached, a copy that has not seen you does not show you the floor.** One server goes on showing a floor for a quarter of an hour to somebody GitHub said yes to a short while ago. That grace is each copy's own: a copy that has never asked GitHub about you has no yes to go by, and shows the sign-in card until GitHub answers. Your cookie is left alone.
- **What a reading cost you is said only by the copy that made it.** On another copy you are given the same reading as everybody's newest, which has no `github`.
- **GitHub's "has this changed?" saving is each copy's own.** A reading made on a copy that has not made one for you before is paid in full from your hourly allowance. The shared reading means few readings are made at all.
- **Somebody who may only read** has readings of their own that are never shared ([why](HOSTING.md#who-is-let-in)), so each copy they reach may read GitHub for them once in five minutes.
- **A place can be held by nobody for a while.** A copy that dies between taking a place and writing the session leaves the place counted until the token it was for would have lapsed (eight hours at most). It matters only when all 200 are taken, and then such a place is the first to go.
- **The copies' clocks must agree to within a few seconds.** Leases and endings are times. Lambda's clocks are kept right by AWS.
- **A reading a copy made for you itself, before you decided something through another copy, is handed to you by that copy as if it were current** until the reading your decision started is kept (seconds, as a rule), or it is five minutes old. One server would have marked it `reading`. On Lambda this is closed: there a copy marks any reading `reading` while a newer one is left to be made. It is open on long-lived copies sharing a store, and is for the store's own stage to close (`shared.Projects._report`: compare the copy's own reading with `decided`).

## What the store has been run against

Everything above is tested against a made-up DynamoDB, S3, KMS and GitHub (`tests/test_store.py`, `test_shared_sign_ins.py`, `test_shared_rooms.py`, `test_shared_start.py`), with two and three real copies of the server sharing one store, requests going to copies at random, the same request sent to several copies at the same instant many times over, copies killed in the middle of a renewal, a decision, a reading, a cost report and a history write, and the store refusing, failing, throttling and hanging. **It has not been run against AWS.** The first real run is a trial. What only AWS can confirm:

- **That DynamoDB takes the requests as written.** They are few and are in one place ([`factory/store.py`](../factory/store.py), under THE REQUESTS) so they can be read beside AWS's reference. Attribute names are never written into an expression, since `name`, `value`, `count`, `owner` and `until` are among the words DynamoDB reserves; each is given a stand-in. The counter's update is `ADD #count :by SET #until = if_not_exists(#until, :until)` with a condition, and makes the item when there is none.
- **That S3 keeps its conditions as documented**: `If-None-Match: *` and `If-Match: TAG` on a write answer 412 when the condition does not hold (409 when another write of the same object is under way, treated the same), a write answers with the new `ETag`, and `If-None-Match: TAG` on a read answers 304. The app assumes an object's tag changes whenever its content does, and nothing else about it. `If-Match` on a write needs `s3:GetObject` as well as `s3:PutObject`; the floor's role has both.
- **That DynamoDB's own removal of what has lapsed is only tidying.** The app never relies on it: every read and every condition checks `until` itself.
- How it behaves under real delays, real throttling, and a real freeze.

## On AWS Lambda

A floor on Lambda is the same server, built from the same settings, with a store. One function, [`factory/on_lambda.py`](../factory/on_lambda.py), at a public address of its own (a Lambda *function URL*). It runs for the length of a request and is frozen, or gone, between. While nobody asks, nothing runs and nothing is paid for but the [key](#what-a-floor-costs-a-month).

**Nothing listens, and there is one handler.** Lambda hands the function one event for each request and takes one answer back. The entry writes the event out as the request it stands for and hands it to `app.py`'s own request handler, in the same process: the very class the HTTP server runs, reading from a buffer where it would read from a connection. What it wrote is read back and handed to Lambda. No server runs inside the function, nothing is added to the app (there is no adapter and no new dependency), and there is no second copy of any route, check or header to keep in step with the first.

That the two answer the same is tested, not taken on trust ([`tests/test_on_lambda_same.py`](../tests/test_on_lambda_same.py)): the same conversations are held over HTTP with the real server and through the entry, each with a world made afresh, and every answer is compared: the status, every header, every cookie, and the body byte for byte. They cover the page, every question of the API and every way each can fail, deciding and every way it is refused, signing in with a code and with one click and every way those go wrong, a hosted floor's own address, health check and limit on sign-ins, a floor with a shared store from sign-in to sign-out, `HEAD` and the other methods this server has no answer to, a 2.6 MB answer, a page that is not text, bodies that are not ASCII, and headers and cookies sent several at a time.

**Where the two differ**, all of it written down:

- `Date`, `Content-Length` and `Connection` are written by whoever holds the connection: the HTTP server there, AWS here. The entry leaves them to AWS.
- A header sent more than once reaches the function as one, joined by commas: AWS does that before the function sees it. The HTTP server reads the first. For a header this app compares with one value (`Origin`, `X-Factory`) a joined one matches nothing, so the request is refused where the first alone might have passed. `Sec-Fetch-Site` is the one the other way about (a joined value is not `cross-site`); a browser sends it once and a page cannot set it.
- Cookies sent as several `Cookie` headers are all read (AWS gathers them into a list); the HTTP server reads the first header.
- An answer whose body is over 4.4 MB cannot be carried by Lambda (6 MB for a whole answer, and the body goes as base64). It is answered 503, in words.
- Something the handler did not foresee is answered 500, in words, where the HTTP server would drop the connection. Only the kind of failure is logged.
- An event that could not have been a request (a path with a space or a line end in it, a header value with a line end) is answered 400 and never reaches the handler: nothing a caller sends can become a header they did not send.

**Who is calling** is what AWS states: `requestContext.http.sourceIp`. A container behind a proxy of ours believes the proxy's `X-Forwarded-For`; here anything in a header was, or could have been, written by the caller. So the handler built for Lambda never reads that header at all (`app.handler(…, proxied=False)`), not even when the address AWS states is a private one, where a proxy of ours would be. An address that cannot be read counts as one caller, as before. The limit on beginning sign-ins (five in ten minutes for each caller, counted in the table for all copies) rests on this.

`Host` is checked against the function's own address exactly as before: `FACTORY_HOSTED` is `https://ID.lambda-url.REGION.on.aws`. **A custom domain later, through CloudFront, is not built, and would change four things:** the function URL must then be reachable by CloudFront alone (signed requests from CloudFront, not a public URL), since everything below rests on that; `Host` would arrive as the function URL's while the page's `Origin` is the custom domain, so the entry would take the host from what CloudFront states and nobody else can; `sourceIp` would be CloudFront's, so the caller would be `CloudFront-Viewer-Address`, believed only because nothing but CloudFront can reach the function; and CloudFront gives an origin 30 seconds to answer, which is then the real limit on a request.

**Built once, and safe to freeze.** Everything is built as a copy starts, from the function's environment variables, and kept for as long as the copy lives. Nothing relies on a thread running between requests, on a timer, or on a connection kept open:

- No connection is used across a freeze. The app's calls to AWS each open their own. The one place that keeps a connection open (to GitHub, during a reading) is told at every event that the copy may have been frozen, and opens a new one.
- What a copy remembers by itself (how old a reading is, when GitHub last said yes to somebody) is timed by the wall's clock, never by one that counts only while the process runs.
- A copy that could not be built (a setting that cannot be, a secret that could not be read, a table that is not there) answers every request 503 and nothing else. It says why in its log once, and builds itself again at a request a quarter of a minute later.

### The sign-in secret

A container is handed the GitHub App's client secret by the platform, as an environment variable filled from Secrets Manager (`FACTORY_SIGN_IN_SECRET`). Lambda has no such thing: a function's environment variables are plain settings that anybody who may look at the function can read. So there is a second setting, for any hosted copy:

| Setting | What it is |
|---|---|
| `FACTORY_SIGN_IN_SECRET_FROM` | The name or ARN of a secret in AWS Secrets Manager that holds the client secret, as plain text. The copy reads it itself, once, as it starts, with its own role (`secretsmanager:GetSecretValue` on that one secret), and holds it exactly as the environment's is held: in memory, never printed. ([`factory/secret.py`](../factory/secret.py): one signed https request, no AWS library.) |

`FACTORY_SIGN_IN_SECRET` works as it always did. Both together are refused. With neither, people sign in with a code.

**If the secret cannot be read, nothing is started.** A container exits and says why. A copy on Lambda answers every request 503, the page and the health check among them, and tries again a quarter of a minute later. It never comes up signing people in with a code instead (a code can be begun by one person and typed in by another: [why a server has one way or the other](HOSTING.md#signing-in-with-one-click)), and never offers a click it could not finish. Nothing of the secret or of AWS's answer is ever in a log line or an error: only the one word AWS uses for the kind of refusal.

### What is left to be done later

On Lambda **a request never reads GitHub for a reading or a cost report**: not when the reading has aged, not the first reading of a project, not "Read again". Each is left as a [job](#the-rule-and-how-each-part-keeps-it), the answer says so, and the page asks again:

| Asked | Answered at once | And then |
|---|---|---|
| `state` or `history`, the reading has aged | The last reading, with `reading: true` | The page asks again every 8 seconds |
| "Read again" | The last reading, with `reading: true` | The same |
| `state` or `history`, there is no reading at all (a new floor) | 503 with `reading: true` and "This project is being read from GitHub for the first time here…" | The page keeps saying "Reading today's work from GitHub. A busy project takes up to a minute…" and asks again every 4 seconds, for up to two minutes |
| `cost`, none kept | `working: true` | The page asks again every 2 seconds |
| A reading that failed | Why, in `reading_failed`, beside the last reading; or 503 with why when there is none | Not tried again for five minutes, unless the person presses "Read again" |

**How a job gets done.** When a request has left a job in the store, the function asks Lambda, before it answers, to run *this same function* once more without waiting for it (the Lambda API's `Invoke`, invocation type `Event`, one signed https request), with a small event of our own, `{"factory": "jobs"}`. That run calls `run_jobs()` and ends.

- **A request is never failed by it.** If Lambda cannot be asked, the request is answered as it would have been. The job is still in the store, and the page's next ask finds it there and asks Lambda again. A try that never reached Lambda is made once more; Lambda's own no is not.
- **Jobs cannot multiply.** Each has a lease: of any number of runs started for one job, one does it and the others end at once. A run that finds nothing to do asks the store twice for each project and nobody else. (While a reading is being made, each ask from the page starts such a run: a few a minute, each a tenth of a second.)
- **Jobs cannot loop.** A run of the jobs never asks for another run, whatever it leaves. Lambda itself is told not to try a failed run again, and to drop a jobs event it could not hand over within a minute.
- **Jobs are bounded.** A run is cut off by the function's timeout. Its lease lapses within a minute and the job is still there, so the next ask has it begun again. That is safe: a reading adds to the history only what is not there already, and a cost report takes the last one's place. A job begun three times and never ended is not begun again: it is said to have failed, and nothing reads GitHub for it until a person asks.
- **Only the function can send the jobs event.** A request to the function's URL is always wrapped by AWS in an event of its own shape, whatever the caller sent. Anything that is neither is refused and does nothing.

### How long a request can take

The function has **one** timeout, for requests and jobs alike: 300 seconds, sized for a job (a reading or a cost report of a busy project). Lambda has no shorter one for requests; what bounds a request is what it may wait for:

| Request | What it waits for | As a rule | At the very worst |
|---|---|---|---|
| The page, `/healthz` | Nothing | Milliseconds | The same |
| `/api/v1/me`, signed out | One read of the table, once a minute | Tens of milliseconds | 3 s (then answered without it) |
| Any request from somebody signed in | One read of the table | Tens of milliseconds | 3 s, then they are taken not to be signed in |
| …the first on a copy that has not seen them | KMS once, and GitHub once for each project (eight at a time): the door | Under a second | KMS 5 s; GitHub, when it is failing, three tries of up to 60 s for each project |
| …when their token is due (every eight hours) | GitHub's token address, once | Under a second | 30 s, plus 4 s when another copy is renewing |
| `projects`, `describe`, `access` | One or two small questions to GitHub for each project, kept five minutes | Under a second | As the door |
| `state`, `history` | Two reads of the table; the history from the bucket when it has changed | Under a tenth of a second | 3 s a read, 8 s for the bucket. **Never a reading.** |
| `cost` | Two to four reads; the report from the bucket the first time | The same | The same. **Never the working out.** |
| A decision | The table (a lease: 30 s at most for somebody else's decision), the factory file, and what the decision itself asks of GitHub, sent once | One to three seconds | 30 s for the turn, then GitHub's 60 s for each of a handful of requests |
| `/signin/start` | The table and KMS | A tenth of a second | 5 s |
| `/signin/callback` | GitHub's token address, then the door | A second | 30 s, then as the door |
| A run of the jobs | Several hundred questions to GitHub | Ten seconds to a minute | The timeout: cut off, and begun again (above) |

Everything slow in that table is GitHub being slow, and is the same on a container. A later stage could give requests a short timeout of their own by running the jobs in a second function; that is two functions to keep in step, and is not done.

**Five copies at most** run at once (reserved concurrency), so a flood cannot run up a bill or ask more of GitHub than five copies can. When all five are busy AWS answers 429 itself; the app is not reached. The page says that ask failed (in the browser's words, since the answer is AWS's and not the app's), and an ask the page makes by itself is made again at its next turn.

## Setting one up

[`hosting/aws_serverless.py`](../hosting/aws_serverless.py) sets a floor up on Lambda by one command, in the manner of [`hosting/aws_floor.py`](../hosting/aws_floor.py), whose bucket, keys, images and rules it uses. It drives the `aws` command you are signed in with (`AWS_PROFILE` and `AWS_REGION` choose the account and region), and `docker` for `image`. It holds no secret.

```
python3 hosting/aws_serverless.py image 0.74.0          # at a checkout of the commit tagged v0.74.0
python3 hosting/aws_serverless.py create shop --repo OWNER/REPO --client-id Iv23... --version 0.74.0 --plan      # a dry look: asks AWS nothing
python3 hosting/aws_serverless.py create shop --repo OWNER/REPO --client-id Iv23... --version 0.74.0 [--decide] [--secret factory/shop-sign-in]
python3 hosting/aws_serverless.py list
python3 hosting/aws_serverless.py update shop --version 0.75.0        # or --all; --decide on|off; --repo …; --secret NAME|none
python3 hosting/aws_serverless.py cost shop --days 7
python3 hosting/aws_serverless.py delete shop
```

**The package is a container image**, [`hosting/lambda.Dockerfile`](../hosting/lambda.Dockerfile): AWS's own Python base image for Lambda, the one dependency installed by version and hash as the other image does, the app, and the handler as its command. It is built for arm64 (a fifth cheaper a second than x86; the base image and the dependency both come for it) and pushed to the same registry as the always-on image, under the version with `-lambda` after it. `image` is `aws_floor.py`'s own code with another file and another name: only from the commit tagged for the version, only from what git has, never over an image that is there.

Why an image and not a zip file: it is the same road the other image takes, so there is one way a version becomes something that runs, one registry whose names cannot be reused, and one place a dependency is pinned. A zip would start a cold copy some tenths of a second sooner and AWS would patch its Python by itself; against that, the dependency would have to be fetched for Lambda's kind of machine on whichever machine built the zip, and the version would be a label on the function and not the name of the thing it runs. The image costs a cent or two a month to keep, for all floors together. **The base image is named by its digest, and the digest in the file is not a real one yet (a row of noughts): `image` refuses to build until somebody has put the real one there**, in a reviewed pull request. An image is not patched by AWS: move the digest now and then.

**What `create NAME` makes.** First it asks, and only asks, everything that can be refused: is the image there; is there already a function, a role, a key, a bucket, a table or a log group of the floor's name that this tool did not make (each stops it, with nothing made); is the secret there. Then it makes, in this order, each only if it is not there already:

| | What | The `aws` commands |
|---|---|---|
| 1 | The floor's KMS key, found again by its alias `alias/factory-floor-NAME-sign-ins` | `kms create-key`, `kms create-alias` |
| 2 | The private bucket all floors keep their folders in | `s3api create-bucket`, `put-public-access-block`, `put-bucket-versioning`, `put-bucket-lifecycle-configuration`, `put-bucket-tagging` |
| 3 | The floor's own table, `factory-floor-NAME`: paid for by the request, key `name`, what has lapsed removed by `until` | `dynamodb create-table`, `dynamodb update-time-to-live` |
| 4 | The function's log group, kept 14 days | `logs create-log-group`, `logs put-retention-policy` |
| 5 | The role `factory-floor-NAME-lambda`, which only Lambda may take and only for this account, with six small policies of its own | `iam create-role`, `iam put-role-policy` × 5 or 6 |
| 6 | The function, **without its address**: 512 MB, 300 seconds, arm64 | `lambda create-function` |
| 7 | Its limits: five copies at once; a jobs event is not tried again and not kept beyond a minute | `lambda put-function-concurrency`, `lambda put-function-event-invoke-config` |
| 8 | Its address, with sign-in left to the app (`NONE`). Nobody can call it yet | `lambda create-function-url-config` |
| 9 | The address, told to the function (`FACTORY_HOSTED`) | `lambda update-function-configuration` |
| 10 | Last: leave for anybody to call the address | `lambda add-permission` × 2 |

A function only has an address once it is there, and the app must be told its address to know which requests are its own page's. So the function is made without one, and a function without one answers every request 503. It is public only after it has been told, and never without its limit on copies. **Stopped anywhere, `create` with the same words carries on and makes nothing twice**, with one exception it inherits: a key that was made and could not be given its alias is not found again, which is said, with what the key costs. Everything is tagged `project=factory`.

**The role may do exactly this**, and nothing else:

| Policy | Leave |
|---|---|
| `keep-own-folder` | `s3:GetObject`, `s3:PutObject` on `NAME/*` of the bucket, in this account |
| `share-own-table` | `dynamodb:GetItem`, `PutItem`, `UpdateItem`, `DeleteItem` on its own table. It cannot scan it, change it or delete it |
| `lock-sign-ins` | `kms:Encrypt`, `kms:Decrypt` with its own key |
| `run-own-jobs` | `lambda:InvokeFunction` on itself, and no other function |
| `write-own-log` | `logs:CreateLogStream`, `logs:PutLogEvents` in its own log group. Not AWS's broad policy for functions, and it cannot make a log group |
| `read-sign-in-secret` | With `--secret`: `secretsmanager:GetSecretValue` on that one secret |

**The table is a cache and a session store**, so it has no point-in-time recovery: everything in it lapses within a week, and none of it is anything that signing in again or reading GitHub again would not bring back. It is encrypted at rest as every table is.

**Memory** is 512 MB to begin with. How to decide: Lambda gives a function processor in step with its memory and charges for memory times time, so half the memory is cheaper only if a request does not then take twice as long. A page view is mostly waiting for the table and a reading is mostly waiting for GitHub, so less memory should cost less; `cost NAME` says how long a request takes and the function's log says how much memory it used (`Max Memory Used`). Try 256 with `create --memory 256` on a floor that does not matter, and compare.

- **`--secret NAME`** is as for an always-on floor ([how the secret is put into Secrets Manager](HOSTING.md#one-click-sign-in-on-a-floor)), with one difference: the function is told the secret's *name* and reads it itself. The tool asks only whether the secret is there. The GitHub App's callback URL is the floor's address and `/signin/callback`, which `create` prints.
- **`update`** changes the version, whether a named floor decides, its projects, or its secret, and nothing else: every other setting is read from the function and sent back as it was. A secret's leave is given before the setting and taken away after it. Updating signs nobody out: sessions are in the table.
- **`list`** shows each floor's version, whether it is running (`unfinished`: made, and not yet public; `asleep`: unused for weeks, and woken by the next request), whether it decides, how people sign in, its address and its projects.
- **`delete NAME`** removes the address, the function and the role. It **leaves, and says so**: the table, the floor's folder of the bucket, the key and the log group. They hold what was kept, and a key cannot be brought back. Nothing is ever removed that this tool did not make.
- **`cost NAME`** reads the function's own figures from CloudWatch (requests, time, how many were turned away, the table's read and write units, bytes of log) and prints what they come to at list prices, for the days asked and as a month of the same.

**What the tool will not do.** It never reads a secret's value and never prints one. By its own hand it refuses any `secretsmanager` command but `describe-secret`, any `kms` command but the four that find, make and name a key, and any `lambda`, `dynamodb`, `iam`, `logs` or `cloudwatch` command that is not on a short list written out at the top of the file: it cannot run a function, read or scan a table, read a log, or attach a policy. A function that somebody has given the secret itself, in its settings, is not touched.

**A floor of the same name as an always-on one** keeps its history in the same folder and locks with the same key. That is what moving a floor from App Runner to Lambda wants. Do not run both at once: the always-on one writes the history whole, over whatever is there.

## What a floor costs a month

**How often the page asks.** Nothing ticks: a page left open all day asks nothing. It asks when it is opened (seven requests: the page, `me`, `projects`, `describe`, `access`, `state`, `history`), when somebody presses a button, and in three bounded waits: every 8 seconds while a reading is being made (36 times at most), every 2 seconds while a cost report is (60 at most), and for up to twelve minutes after a decision (below). An ask costs so little (a request, a twentieth of a second of the function, two reads) that none of these is worth changing: a whole wait is a few thousandths of a cent. **What costs is the readings**, each some tens of seconds of the function waiting on GitHub. So the one thing in the page worth looking at again is the watch after a decision: every 30 seconds it asks for a *new* reading until what was decided shows, up to twelve minutes. In the busy case below that is nearly half of all readings. It is left as it is here (it is what makes a decision show promptly); asking every minute, or stopping the first time the reading shows no change, would be a small change to make after a real floor has been watched.

**How the handler was measured.** On this machine (an Apple arm64 laptop, Python 3.13), with AWS and GitHub made up and in the same process, 200 times each: the page 0.2 ms; a signed-in question 0.1 ms; a run of the jobs with nothing to do 0.05 ms; building a copy 1 ms. So the app's own work is next to nothing, and **the time a request takes on Lambda will be the time it waits for AWS**, which this cannot measure: each ask of the table, the bucket or KMS opens a connection of its own. The figures below take 25 ms for each such ask, 5 ms for the app's own work on Lambda's smaller processor, and 1.5 s for a cold start. Lambda will differ; `cost NAME` says by how much.

**What is counted for each thing that happens** (the table and bucket counts are [measured](#what-it-costs-to-ask), and measured again with the jobs done by runs of their own):

| | Requests to the function | Seconds of it | Table reads | Table writes | Bucket | KMS |
|---|---|---|---|---|---|---|
| A view of the page | 7 | 7 × 0.005 + 8 × 0.025 | 8 | 0 | | |
| A reading (the ask that leaves it, the run that makes it, `p` asks while it is made, the history after) | 2 + 2p | the reading itself + 0.4 + 0.135p | 12 + 4p | 7 + p | 1 write, 2 reads | |
| A cold start | | 1.5 | 1 | | 1 read | 1 |
| A decision | 1 | 1.9 | 7 | 7 | 1 write | |
| A sign-in | 2 | 1.4 | 5 | 9 | | 3 |

**The formula**, with prices `P`, for a floor with `MB` of memory:

```
a month = requests × P.request
        + seconds × MB/1024 × P.gb_second
        + reads × P.read + 2 × writes × P.write        (a write is taken as two units: most of what is written is over 1 kB)
        + bucket writes × P.s3_write + bucket reads × P.s3_read
        + KMS requests × P.kms
        + requests × 450 bytes × P.log_gb              (the three lines Lambda writes for each run)
        + views × 174 kB × P.out_gb                    (the page is sent whole, uncompressed, at every view)
        + P.key_month                                  (the floor's own key)
```

**Two floors**, at 512 MB:

| | Quiet: three people, four looks a day each | Busy: twenty people, twenty looks a day each, twenty decisions a day |
|---|---|---|
| Taken as | 264 views a month; every view finds the reading aged (264 readings of 15 s) and the function cold; 10 decisions; 12 sign-ins | 8,800 views; 3,872 readings of 40 s (one every five minutes through the working day, and four after each decision); 400 cold starts; 440 decisions; 80 sign-ins |
| Lambda requests | 3,466 = $0.0007 | 108,664 = $0.02 |
| Lambda time | 5,035 s = 2,517 GB-seconds = $0.03 | 162,766 s = 81,383 GB-seconds = **$1.09** |
| DynamoDB reads | 8,050 = $0.001 | 198,184 = $0.02 |
| DynamoDB writes | 5,108 units = $0.003 | 100,528 units = $0.06 |
| S3 requests | 274 writes, 1,056 reads = $0.002 | 4,312 writes, 8,144 reads = $0.02 |
| KMS requests | 564 = $0.002 | 640 = $0.002 |
| CloudWatch Logs | 2 MB = $0.001 | 49 MB = $0.02 |
| Sent to browsers | 46 MB = $0.004 | 1,531 MB = $0.14 |
| **By use** | **$0.05** | **$1.38** |
| The floor's own KMS key | $1.00 | $1.00 |
| **A month** | **$1.05** | **$2.38** |
| …at 256 MB, if requests take no longer for it | $1.03 | $1.84 |
| …with one key between a hundred floors | $0.06 | $1.39 (256 MB: $0.85) |

So a quiet floor costs what its key costs and almost nothing else, and a busy one is **not** well under two dollars as it stands. What moves it, largest first:

- **One KMS key for every floor, not one each.** At a dollar a key a month this is nearly the whole cost of a quiet floor. Nothing in the app needs a key of its own: everything it locks is locked for words that include the floor's own address, so one floor cannot open another's with the same key, and each role's leave can be held to its own address (`kms:EncryptionContext:server`). The tool makes a key for each floor today, as `aws_floor.py` does. **This is the first thing to change for a hosted product.**
- **Memory.** Lambda's time is four fifths of a busy floor's use, and nearly all of that time is a reading waiting for GitHub. At 256 MB it is half, if a reading takes no longer; that wants measuring ([above](#setting-one-up)).
- **The readings after a decision** (above): nearly half the busy floor's readings.
- **The page is 171 kB and is sent whole each time**, with `Cache-Control: no-store`. Compressed it would be about a quarter of that. A tenth of a dollar a month on a busy floor.
- **One table for every floor saves nothing**: a table paid for by the request costs nothing by being there. (The app can share one: every name in it begins with the floor's address.)
- **A secret in Secrets Manager is 40 cents a month** and is not in the table above: one GitHub App, and so one secret, serves every floor that signs in with it.
- **AWS's free allowance is not counted.** Lambda's alone (a million requests and 400,000 GB-seconds a month, for a whole account) covers a few busy floors or very many quiet ones. A product with many floors in one account outgrows it.

**The prices used**, in US dollars, for US East (N. Virginia). They are from memory, as of December 2026. **Every one needs checking against AWS's own price list for your region before it is relied on**, and `cost` takes each as a flag:

| | Price | Check at |
|---|---|---|
| Lambda, a request | $0.20 a million | aws.amazon.com/lambda/pricing |
| Lambda, a GB-second on arm64 | $0.0000133334 (x86: $0.0000166667) | the same |
| DynamoDB on demand, a read unit (a consistent read of up to 4 kB) | $0.125 a million | aws.amazon.com/dynamodb/pricing/on-demand |
| DynamoDB on demand, a write unit (up to 1 kB) | $0.625 a million | the same |
| S3, a write; a read | $0.005 a thousand; $0.0004 a thousand | aws.amazon.com/s3/pricing |
| KMS, a request; a key | $0.03 for ten thousand; $1 a month | aws.amazon.com/kms/pricing |
| CloudWatch Logs, taken in | $0.50 a GB | aws.amazon.com/cloudwatch/pricing |
| Sent out to the internet | $0.09 a GB | aws.amazon.com/ec2/pricing/on-demand (data transfer) |
| Secrets Manager, a secret | $0.40 a month | aws.amazon.com/secrets-manager/pricing |

They are list prices and not a bill. The way to know what a floor really costs is to run one and ask: `python3 hosting/aws_serverless.py cost NAME`.

## What it has been run against

**Nothing on this page has been run against AWS.** Not the store, not the function, not the tool: no `aws` or `docker` command was run in writing any of it. It is tested against a made-up AWS, which is this project's account of how AWS behaves, written from AWS's documentation: [`tests/test_on_lambda_same.py`](../tests/test_on_lambda_same.py) (it answers as the HTTP server does), [`tests/test_on_lambda.py`](../tests/test_on_lambda.py) (who is calling, the jobs, the secret, a copy that cannot be built, a freeze), [`tests/test_secret.py`](../tests/test_secret.py), and [`tests/test_hosting_serverless.py`](../tests/test_hosting_serverless.py) (the tool, command by command). The first real floor is a trial. Begin with `create … --plan`, which prints every command and runs none, and read it beside AWS's own reference.

What only AWS can confirm, beyond [the store's own list](#what-the-store-has-been-run-against):

- **The shape of a function URL's event.** `as_event`, in the tests, is this project's account of it: header names in small letters, a repeated header joined by a comma, cookies in a list of their own, a body as text or as base64, `rawPath` as the caller sent it. Whether `rawPath` arrives with its `%` escapes or without is the one thing the documentation left unsure; either way the path is checked before anything is done with it.
- **What AWS does with the answer**: that a body sent as base64 always arrives byte for byte; that each of `cookies` becomes a `Set-Cookie`; what it does with a `Server` header (it may rename it); that it writes its own `Content-Length` and `Date`.
- **That `sourceIp` is always the caller's own address**, and what it is for a caller on IPv6.
- **That Lambda will take a role whose trust is held to this account** (`aws:SourceAccount`), as it is documented to. If it will not, `create-function` fails saying the role cannot be assumed, six times, and stops.
- **The two leaves that make a function URL public.** AWS has asked for both `lambda:InvokeFunctionUrl` and, since late 2025, `lambda:InvokeFunction` held to calls that come through the URL (`--invoked-via-function-url`). An `aws` command too old to know that flag fails there, with the function made and still closed to everybody.
- **That an account will set five copies aside.** A new account may run too few functions at once to set any aside; `create` then stops before the function has an address, and says so.
- **That Lambda can fetch the image**: it gives itself leave on the registry when the function is made, if whoever runs the tool may change the registry's policy.
- **The image itself**: that it builds for arm64 on the machine used, and the base image's real digest.
- **The function's own access.** The app reads it from the environment once (Lambda puts it there for the life of a copy) and never asks for it again.
- **That the function may run itself** with the leave it is given (its own name, with no version after it), and is answered 202.
- **Clocks**: that the wall's clock in a copy is right after a freeze.
- **That the function can write to a log group it did not make**, with leave for streams and lines only.
- **What it costs**, and how long a cold start and a request really take.
- **The figures `cost` reads**: the names of CloudWatch's measures and what they are filed under.

## What comes next

1. **A first real run against AWS**, with the lists above in hand: `--plan`, then a floor that does not matter.
2. **One key for many floors**, and each role's leave held to its own address: it is most of what a quiet floor costs.
3. **Memory, measured**; and the readings after a decision.
4. **A custom domain through CloudFront**, and what that changes ([above](#on-aws-lambda)).
5. **Sharing what is still each copy's own**, where it is worth it: the door's last yes (so that the grace is the same on every copy, and a new copy asks GitHub less), and GitHub's "has this changed?" answers for the shared reading.
