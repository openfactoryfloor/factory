# Several copies, one store

A [hosted floor](HOSTING.md) is one copy of the app that is always on. This page is about the first step away from that: a hosted copy that keeps what it must remember in **one store**, outside itself, so that any number of copies sharing that store behave as one server.

It is off unless you name a table (`--store`). Without it nothing here applies: the copy is exactly as [Hosting](HOSTING.md) describes, and none of this code is even loaded.

## Why

An always-on copy costs what an always-on machine costs, whether anybody opens the floor that day or not. The aim is to pay only when it is used: to run the floor on AWS Lambda, where a copy runs for the length of a request and costs nothing between.

Lambda changes what a copy may assume:

- **It is frozen between requests.** Nothing happens "behind the scenes" unless a request is being answered.
- **Several copies run at once**, and any of them may answer any request.
- **A copy may vanish at any moment**, with whatever was in its memory.

Until now the copy kept a great deal in its own memory: who is signed in, sign-ins part-way through, what was already asked of GitHub, whose turn it is to decide, the newest reading. That ties it to one process that never stops. So everything that must outlive one request, or be the same for every copy, now has a home outside the copy.

**This stage does not put anything on Lambda.** It makes the copy able to share. The entry point for Lambda and the setting-up on AWS are the next stage ([below](#what-comes-next)).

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

Give the copy's role `dynamodb:GetItem`, `PutItem`, `UpdateItem` and `DeleteItem` on that one table, and nothing else of DynamoDB. It already has `s3:GetObject` and `s3:PutObject` on its folder of the bucket, and `kms:Encrypt` and `kms:Decrypt` on its key. `AWS_REGION` says where the table is. [`hosting/aws_floor.py`](../hosting/aws_floor.py) does not set any of this up yet.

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
| One renewal at a time for a session | A lock in memory | `renewing/HASH`, a lease of 45 seconds, and `refused/HASH` while a refused renewal waits | The renewal | It lapses by itself |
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
| `session/HASH` | Under a hash of the session's id. The id is the cookie's value and is never kept, so nothing in the table can be used as a cookie. `login`, `how` (`click` or `code`), `began`, `until`, `token_until`, `renewable`, and `locked`: the access token, the refresh token and when the token lapses, together, **locked**. [What each field is trusted for](#what-each-part-of-a-sessions-record-is-trusted-for) is below |
| `refused/HASH` | When GitHub first refused to renew a session whose record had not changed, and which version that was: the wait before such a session is ended is one wait for all copies |
| `caller/HASH` | Under a hash of a caller's address: the times they began a sign-in in the last ten minutes |
| `usual` | How long the last sign-in was to last, and whether its token can be renewed |
| `room/PROJECT` | Which reading is newest and which version of the history holds it; when somebody last decided; what is left to be done, with a hash of the session that asked; why the last cost report failed, and why each person's last reading failed (under a hash of their session), in the app's own words; when the cost report was made and what it cost to ask; hashes of the sessions that have just decided |
| `asked/PROJECT/HASH` | Under a hash of what was asked (which line, change or request): when, whether sending it had begun, and whether it was sent |
| `turns/PROJECT` | A count |
| `asking/HASH`, `renewing/HASH`, `acting/PROJECT`, `job/KIND/PROJECT` | Leases: a random word for the owner, and when it lapses |

**Locked** means locked by AWS KMS with the floor's key, for words that tie it to this floor's address, this session or attempt, and when it began and must end ([as for kept sign-ins](HOSTING.md#staying-signed-in-across-a-restart)). Locked bytes moved to another record, another floor or a later ending do not open, and a record that will not open is removed.

No token, refresh token, device code, verifier, `state`, cookie, client secret or AWS access is in the table in the clear, and none of them, nor anything KMS locked, is ever in a log line, an error or an answer. The tests look for every one of them in the whole table after every case.

**The access token is now kept**, locked. Without a store it lives only in the memory of the running copy, and a floor that keeps sign-ins keeps only the refresh token. Copies cannot share a session without sharing its token, so this is what a store changes. Decide with that in mind.

And in the kept place, as before: each project's `history.json` (or `OWNER__REPO.history.json` for one project), and beside it `cost.json` (`OWNER__REPO.cost.json`), the last cost report whole.

## What each part of a session's record is trusted for

Somebody who can write the table can change any of it. So nothing a copy acts on is taken from outside the lock unless changing it is harmless.

| Field | Where | What rests on it |
|---|---|---|
| The access token, the refresh token | Inside the lock | Everything. They open only for this floor, this session's hash, `how`, `began` and `until` |
| When the token lapses, and how long before that it is renewed | Inside the lock | When a copy renews. A copy takes these from what it unlocked, never from beside it |
| `began`, `until` | Outside, and among the words the lock is tied to | **The session's ending.** KMS opens the tokens only for the very `began` and `until` they were locked for, so a changed one opens nothing and the record is removed. Once a copy has unlocked a record it compares that `until` with the clock on every request, and refuses and removes the session when it has passed. Every renewal locks the new pair for the same two, so the ending never moves |
| `how` | Outside, and among the words | Which way the session is renewed. A changed one opens nothing |
| The record's own time-to-live (DynamoDB's `until` attribute) | Outside | Nothing. It is tidying: moving it later keeps a dead record in the table and nobody signed in |
| `token_until` beside the lock | Outside | Only the house's count: which session may give up its place when all 200 are taken. Changing it can cost somebody their place (a table writer can sign people out anyway), never give anybody anything |
| `login` | Outside | Never believed by itself. A copy that has not seen the session asks GitHub whose the token is, and if that is not this name the session ends. Otherwise it is only what a reader of the table sees |
| `renewable` | Outside | Nothing. It is for a reader of the table |
| The version | Outside | Whether a copy must unlock again. Changing it costs a KMS request and the door being asked afresh |

## Who can do what with it

- **Somebody who can read the table and nothing else** learns who is signed in (their GitHub names), how and since when, which projects are being read, and what was decided when. A caller's address is kept as a hash, but there are few enough addresses that a determined reader could try them all. They cannot sign in as anybody: no cookie is there, and every token is locked by a key they cannot use.
- **Somebody who can also write the table** can sign people out; fill the house so nobody can sign in, or empty it; clear a caller's count; clear the note that something was already asked for (a person would still have to press the button again, the note in the kept history still refuses it, and GitHub still decides whether it happens); hold up decisions and readings by taking leases or writing marks; and leave a job that makes a copy read GitHub as a signed-in person, spending that person's hourly allowance, with the result shown only to people already let in. They cannot make a session that opens, move one to another cookie, or give one a later ending: a session is refused and removed once the clock passes the ending its tokens were locked for, whatever its record has been made to say ([below](#what-each-part-of-a-sessions-record-is-trusted-for)). So the table must be writable by the app alone.
- **Somebody who can write the table and also holds a person's cookie** can do two things more, both only until that session's own week is up. They can put back the record of a session that was signed out (they must have copied it before), and the cookie is good again: signing out removes the record, and nothing else in the table remembers it. A note of the sign-out kept in the same table would stop nothing, since whoever can put the record back can remove the note; so none is kept, and every request is spared a second read. And they can put back an older record of a session that has since been renewed: its refresh token is spent, GitHub refuses it, and the session ends for everybody a minute and a half later. If a cookie and the table may both have been taken, [revoke the tokens at GitHub](HOSTING.md#staying-signed-in-across-a-restart): that is the one thing that ends a session for certain.
- **Somebody who holds the copy's own role** (the table, the bucket and the key) can unlock every token in the table, and so can act on GitHub as each person who is signed in, within what the GitHub App may do for them. That was already so for refresh tokens on a floor that keeps sign-ins; with a store it is so for access tokens too, with no renewal needed. Keep the role to the copies alone. Every unlocking is in AWS's record (CloudTrail), with the floor's address and the session's hash.
- **AWS** is trusted with the tokens: KMS is sent each one to lock it.

## The rule, and how each part keeps it

**Two copies sharing one store cannot be told from one.**

**Signed in everywhere, signed out everywhere.** Every request asks the table whether its session is there: one read. A copy remembers the unlocked token of a session it has seen, so that KMS is not asked every time, but it uses what it remembers only after the table has answered for this request that the session is there and is the same version. Signing out removes the record, so the very next request to any copy is refused. A session's end is checked against the clock on every request. A cookie that matches nothing costs one read and asks nobody else.

**A copy that has not seen you asks the door afresh.** Before it shows anything, it unlocks your token and asks GitHub, with your own access, what you may do on each project: exactly what a copy does after a restart. GitHub's no on every project ends the session for every copy. If GitHub will not say, that copy lets nobody in on a guess; it tries again half a minute later.

**A sign-in begun on one copy is finished on another, once.** The attempt is in the table. The copy the browser comes back to marks it used by compare-and-set: of two copies handed the same way back at the same instant, one signs the person in and the other says the attempt was used. Wrong `state`s are counted in one step in the table, so the fifth spends the attempt wherever it arrives. For a code, one copy at a time asks GitHub (a lease), and no more often than GitHub said (the time of the last ask is in the table).

**A refresh token is never spent twice, and a renewal that worked is never thrown away.** GitHub's refresh token works once. The copy that renews takes a lease on the session (`renewing/HASH`, 45 seconds), looks again in case another copy has just renewed, asks GitHub, locks the new pair for the session's own first beginning and ending (so a week never grows by being renewed) and puts it in the old one's place only if the record is still the version it read. A copy that finds the lease taken waits up to four seconds for the new pair and otherwise carries on with the token it holds, which is still good for ten minutes. The lease only saves asking twice; it is not what keeps the tokens safe. A lease is a time, and a copy can stall or have a clock that is off, so two copies may both ask GitHub. GitHub answers one of them. The one it refuses reads the record again: if it has moved on, it takes the other's pair up and removes nothing. If it has not, the other copy may be holding the new pair and not yet have saved it, so the record is left alone for a minute and a half from the first such refusal (one wait for all copies, kept in the table) while the token held goes on being used for as long as it is good. Only then is the session ended, and only the version that was read is removed. Then:

| What happens | What comes of it |
|---|---|
| The copy dies before GitHub was asked | The lease lapses in 45 seconds. The next copy renews |
| The copy stalls for longer than its lease, before asking GitHub or after its answer | Another copy renews, or waits for it. Nobody is signed out, whichever finishes first |
| The copy dies after GitHub answered and before the new pair was saved | The lease lapses. The next copy offers the spent token and GitHub refuses. A minute and a half later, the record still unchanged, the session ends: the person signs in again, and nothing worse |
| GitHub answered and the table or KMS would not take the new pair | The save is tried again for about three seconds within the request, the lease taken again each time. If it still will not, that copy keeps the pair and saves it at the person's next request there. If another copy is asked first it is refused by GitHub and waits as above, which is the first copy's time to save. If that runs out, or the copy dies, the session ends for every copy alike and the person signs in again: no copy goes on alone with a pair the others do not have |
| The save was done and only its answer lost | The copy finds that what is kept opens to the pair it holds, and carries on |
| GitHub truly refuses the renewal (the person took the app's authorization away) | The session ends a minute and a half later, not at once; meanwhile GitHub refuses the token itself, so nothing is shown that should not be |
| Somebody signs out, on any copy, while a renewal is under way | The new pair has nowhere to go: nothing is brought back |

**The limits are counted once.** The 200 places are one thing in the table, changed by compare-and-set, so two copies cannot each let in 200. The two safe minutes and "the oldest unfinished sign-in gives up its place" are worked out from it exactly as before. Before a session is put out as "not used since its token lapsed", its own record is read: one whose token was renewed after all keeps its place, and only the version that was read is removed. A caller's five sign-ins in ten minutes are one list in the table, however many copies they come through. The list is only ever written back over the very version that was read, and an entry is left out only for being older than ten minutes by the clock of the copy that writes, never for seeming to come from the future (another copy's clock may be ahead, and a request that began later may have written first). So the count cannot leak, whatever the order things happen in: sixty at once from one address over three copies begin five.

**A decision is sent once, and only in its own turn.** Before anything is sent to GitHub, the copy writes down that it is being asked for, and only one copy can write that (put-if-absent): the same button pressed on two copies at the same instant is one request to GitHub and one "already asked for". Decisions are taken one at a time across all copies by a lease the deciding copy keeps taking again while it works; if it dies, the lease lapses in a minute. A decision that cannot have its turn in thirty seconds is refused, and says nothing was sent. **Immediately before each request to GitHub the copy confirms the turn is still its own**: it takes the lease again and checks that nobody's turn has come between. A copy that was frozen for longer than its lease, and wakes to find another decision was taken meanwhile, sends nothing and asks the person to look again and press again. Then it writes that sending is beginning, and only then sends. So a mark says one of three things, and the words a second person is shown say no more than is known. *Written down, sending not begun*: whoever wrote it died or was refused before anything was sent, so the next person in their own turn simply takes the mark over. *Sending begun, no ending recorded* (the copy died in the middle, or the answer was lost): "this may already have been asked for… it is not known whether it was sent", for a quarter of an hour, on every copy. *Sent*: "this was already asked for from here". Only a decision refused before anything was sent takes its mark back.

**One reading, one cost report, one history.** The newest reading anybody let in made is everybody's, on every copy; a reading begun before somebody decided is not. The history is one object in the bucket, as before. A copy that adds to it writes it back on the condition that nobody else wrote meanwhile (`If-Match`); if somebody did, it reads theirs, adds its own steps to that, and writes again. Two copies adding steps at the same instant both end up in it. (Read-change-write on a condition, and not a log to append to, because the app may only read and write an object by name: a log would need listing, and tidying.) An older reading never takes the place of a newer one another copy kept.

**Nothing happens behind the scenes that is not written down.** Without a store, the copy reads GitHub in a thread behind an older reading it has handed out, and works the cost out behind an answer that says `working`. With one, what would be done behind the scenes is written in the table as a **job** (what, which project, a hash of whose session asked, when), the answer says so honestly (`reading: true`, `working: true`), and the job is done by whichever copy next has the chance: [`SignIns.run_jobs()`](../factory/shared.py). It is done as the person who asked, with their own access, if they are still signed in and still let in; otherwise it is dropped and the next person to ask leaves it again as themselves. One copy does a job at a time (a lease it keeps taking again); one that dies leaves a lease that lapses in a minute, and the job is still there. A reading that nobody has begun after ten seconds is done by the next request that wants it, within that request.

In this stage a copy is still a long-lived process, and it calls `run_jobs()` itself, in a thread, as soon as a job is left. That thread is the one thing a later stage replaces, with its own way of running `run_jobs()`. No answer depends on it having run: the tests freeze it and have another copy do the work.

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
| `run_jobs()` doing that reading (and several hundred requests to GitHub) | 8 | 5 | 1 write | |
| `run_jobs()` with nothing to do | 2 for each project | 0 | | |
| The first reading ever, or "Read again" | 5 | 2 | 2 reads, 1 write | |
| Beginning a one-click sign-in (`/signin/start`), with the caller's count | 3 | 3 | | 1 |
| Coming back (`/signin/callback`) | 3 | 7 | | 2 |
| A request that renews the token (every eight hours for each person) | 3 | 5 | | 1 |
| …the next request on another copy, which takes the new token up | 1 | 0 | | 1 |
| A decision | 10 | 9 | 1 write | |
| The same decision pressed again (refused) | 7 | 4 | | |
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
- **A place can be held by nobody for a few minutes.** A place taken for a session counts as its own for two minutes, until the session's record is written and says when its token lapses. A copy that dies in between leaves a place that is nobody's two minutes later, and the first to go when the house is full. A sign-out while the house could not be told leaves a place too: before a full house turns a newcomer away it looks at ten of its places, picked at random, and gives up any whose session has no record. The one case that lasts longer: a session's record written by a copy that died before the browser was given its cookie holds a place until its token lapses (eight hours at most), and then goes like any other nobody has used.
- **What the copies' clocks are trusted for.** Nothing that keeps a token or a decision safe rests on two copies' clocks agreeing: a renewal is saved over a version, GitHub answers one of two that ask, a refused copy takes up the other's pair, and a decision is confirmed against a count of turns before it is sent. Clocks that differ cost time, not safety. A session ends by the clock of the copy that is asked, so it may end sooner or later by the difference; a caller's ten minutes and an attempt's ten minutes likewise; a lease may be taken early or late, so GitHub may be asked to renew twice (one is refused, nobody is signed out), and a turn may be taken while its holder still works (the holder then sends nothing). Tested with copies a hundred seconds apart. Lambda's clocks are kept right by AWS to well within a second.

## What it has been run against

Everything here is tested against a made-up DynamoDB, S3, KMS and GitHub (`tests/test_store.py`, `test_shared_sign_ins.py`, `test_shared_rooms.py`, `test_shared_start.py`), with two and three real copies of the server sharing one store, requests going to copies at random, the same request sent to several copies at the same instant many times over, copies with clocks a hundred seconds apart, copies stalled past a lease and frozen in the middle of a decision, copies killed in the middle of a renewal, a decision, a reading, a cost report and a history write, and the store refusing, failing, throttling and hanging. **It has not been run against AWS.** The first real run is a trial. What only AWS can confirm:

- **That DynamoDB takes the requests as written.** They are few and are in one place ([`factory/store.py`](../factory/store.py), under THE REQUESTS) so they can be read beside AWS's reference. Attribute names are never written into an expression, since `name`, `value`, `count`, `owner` and `until` are among the words DynamoDB reserves; each is given a stand-in. The counter's update is `ADD #count :by SET #until = if_not_exists(#until, :until)` with a condition, and makes the item when there is none.
- **That S3 keeps its conditions as documented**: `If-None-Match: *` and `If-Match: TAG` on a write answer 412 when the condition does not hold (409 when another write of the same object is under way, treated the same), a write answers with the new `ETag`, and `If-None-Match: TAG` on a read answers 304. The app assumes an object's tag changes whenever its content does, and nothing else about it. `If-Match` on a write needs `s3:GetObject` as well as `s3:PutObject`; the floor's role has both.
- **That DynamoDB's own removal of what has lapsed is only tidying.** The app never relies on it: every read and every condition checks `until` itself.
- How it behaves under real delays, real throttling, and a real freeze.

## What comes next

1. **The Lambda entry point**: one request in, one answer out, through the same handler, and `run_jobs()` called by Lambda itself (the function invoking itself without waiting, or a schedule) in place of this stage's thread.
2. **Setting it up**: the table, the function, its role and its address, by `hosting/aws_floor.py`, as App Runner is set up today.
3. **Sharing what is still each copy's own**, where it is worth it: the door's last yes (so that the grace is the same on every copy, and a new copy asks GitHub less), and GitHub's "has this changed?" answers for the shared reading.
4. **A first real run against AWS**, with the list above in hand.
