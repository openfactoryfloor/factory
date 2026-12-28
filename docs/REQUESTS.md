# The request door

Another program can file a request into a [hopper](HOPPERS.md) through the app, with a key of its own: a form, a chat tool, a support desk, Zapier, Make or n8n. The app opens one GitHub issue with the hopper's label, and answers with its number and link. That issue never starts work by itself: it waits for a person's go-ahead, whatever its hopper says.

If the tool can open a GitHub issue itself, [feeding a hopper from other tools](FEEDING_A_HOPPER.md) needs no app and no key. The door is for a tool that should not hold a GitHub token at all, and for requests that must always wait for a person.

## Opening it

The door is on a server on your own machine (or on a machine of the team's) that runs the app, from version 0.113.0. It is off unless the server is started with `--intake`:

```
cd "$FACTORY" && .venv/bin/python -m factory.app --intake
```

It opens issues with the GitHub access the server already runs with, and with nothing else.

**Reaching it from outside.** The server listens on its own machine only (127.0.0.1). A tool on the same machine can call it there. A tool on the internet (Zapier, Make, a hosted form) needs something in front of it that it can reach: a tunnel (such as Cloudflare Tunnel or ngrok) or a reverse proxy on a machine of yours. That front must:

- **Use HTTPS.** The key travels in the `Authorization` header; over plain HTTP anyone on the way can read it and use it.
- **Pass the request through as it is:** the path `/api/v1/projects/OWNER/REPO/requests`, the `Authorization` header, `Content-Type` and `Content-Length`, and the body.
- **Add nothing that lets a web page in:** no `Access-Control-Allow-*` headers, and no answer of its own to `OPTIONS`. The door gives no website permission to call it, and the front must not either.
- **Expose only this path,** if it can: the rest of the app is the floor, for the people who run it. A hosted floor answers that it cannot take requests yet: a hosted floor has no person's access for such a call, and the way it would open issues instead is not built.

## Keys

A key belongs to one project and does one thing: file requests there. It is not a GitHub token.

```
cd "$FACTORY" && .venv/bin/python -m factory.intake key new --project example-org/web-app --label zapier-form
```

prints the key, once, on a line of its own: `off_intake_` and 43 more characters. Put it in the tool that will send requests, as a secret, and nowhere else. The prefix lets secret scanners (GitHub's among them) recognise a key that was pasted somewhere public by mistake.

| Command | What it does |
|---|---|
| `key new --project OWNER/REPO --label NAME` | Makes a key and prints it once. Only its SHA-256 hash is kept |
| `key new ... --kind agent --per-day N --builds N` | The same, with what the key may do (below) |
| `key list --project OWNER/REPO` | The keys' labels, kinds, limits, and when they were made. Never a key |
| `key revoke --project OWNER/REPO --label NAME` | Removes it. It is refused from the next request on |

Give `--keep PLACE` to each if the app is started with `--keep`. Keys are kept in the app's cache directory, or the place `--keep` names, through the same interface as everything else the app keeps.

**What a key may do** is set when it is made, and only then: to change it, revoke the key and make another. `key list` and `key revoke` refuse these three options.

- `--kind`: `ordinary` (a program's: the default) or `agent` (an agent's). Both file requests that wait for a person's go-ahead, and nothing more.
- `--per-day`: how many requests it may file in a day, 1 to 100; 10 unless said. A request refused for what it sent does not count. A key made before keys had this has no day's allowance, only the hour's, as before; `key list` says so.
- `--builds`: how many builds the builder may spend on one of its requests, the first and each new version after a send-back, 1 to 20. Without it, the project's own `bin.sent_back`. It can only make that number smaller: the door writes it in the issue as a hidden line (even when it is no lower than `bin.sent_back` today, so that raising that later gives the request no more than its key allowed), and the builder takes the smallest of that line and `bin.sent_back`, so a line typed or edited in can only stop builds sooner. A change sent back after its last allowed build is given the bin's label, with a comment saying the key's limit was reached and what a person can do: close it, build on it by hand, or file the request again. The run that finds it goes on to build what it otherwise would.

A key's record is read strictly, never as more than it says: a kind other than exactly `ordinary`, `agent` or `own` is ordinary (`own` files and builds as an ordinary key does: in this version nothing that files or builds acts on it, as `key list` shows); a `per_day` or `builds` that is there but not a whole number in range is the default; and a record with no `per_day` at all is a key made before keys had one (above). **Whoever can write where the keys are kept can now change what a key may do, not only add one:** keep that place as you keep the keys.

A key is 256 random bits, so nobody can guess one, and its SHA-256 hash is all that is kept: a slow hash protects passwords people choose, and adds nothing here. A key is compared in constant time, and the keys are read afresh on every request, so a revoked key stops working at once.

## Filing a request

```
POST https://requests.example.com/api/v1/projects/example-org/web-app/requests
Authorization: Bearer off_intake_...
Content-Type: application/json

{"hopper": "outside", "title": "Export orders as a spreadsheet", "body": "Asked for through the help pages.", "from": "example-form", "id": "form-1042"}
```

| Field | What it is |
|---|---|
| `hopper` | The hopper's `id` in `factory.yml` |
| `title` | One line, 1 to 200 characters |
| `body` | Up to 40,000 characters, in at most 1,000 rows once quoted: a row holds about 280 characters of a line, fewer where the line has many `@` or `#` (each takes two places). May be left out |
| `from` | A short name for where it came from: letters, digits, spaces, `.`, `_` and `-`, 40 at most |
| `id` | Your own id for this request: letters, digits, `.`, `_`, `:` and `-`, 100 at most |

Every answer is JSON:

| Status | Words (`error`) or body | When |
|---|---|---|
| 201 | `{"number": 31, "url": "..."}` | The issue was opened |
| 201 | `{"number": 31, "url": "...", "mark_checked": false}` | The issue was opened with the mark, and could not be read back to check it, twice. It is left open |
| 200 | `{"number": 31, "url": "...", "already": true}` | This key has sent this `id` before: the issue opened then, whatever has happened to it since. Nothing more is opened |
| 400 | What is wrong with what was sent, in words | Not JSON, or a field missing, too long or not plain. A body that would not be shown whole in the issue is refused, never filed cut short: the answer says the limit |
| 401 | This key is not one this project accepts. | No key, a malformed header, another project's key, an unknown project, or a revoked key: the same answer for each |
| 404 | No such hopper. | The factory file names no such hopper |
| 409 | This server only looks: it was not started to take requests (--intake). | The server was started without `--intake` |
| 409 | Requests cannot be filed on a hosted floor yet: it has no access of its own to open them with. | A hosted floor, or one people sign in to |
| 409 | The project is archived on GitHub: it takes no requests. | |
| 409 | The project's factory file cannot be read just now, so nothing was opened. | |
| 413 | The request is too large, or does not say its size. | More than 512 KiB, or no `Content-Length`. Refused before it is read |
| 408 | The request's body did not all arrive in time, so nothing was opened. Send it again. | The body must all arrive within 30 seconds of the request, however it is sent. The key is read again once it has: a key revoked meanwhile is refused |
| 429 | This key has made its allowance of requests for the hour. Try again later. | 30 a key an hour. `Retry-After` says in how many seconds |
| 429 | This key has made its allowance of requests for the day. Try again later. | The key's `--per-day` requests filed in the last 24 hours. `Retry-After` says in how many seconds |
| 429 | Too many refused requests. Try again in a minute. | More than 60 refused keys in a minute |
| 503 | The request door cannot read or write down what it keeps just now, so it opened nothing. Try again shortly. | What the door keeps beside the keys could not be read, or understood, or written. Read as nothing, or not written down, neither allowance would hold, and what was kept would be written over; so nothing is checked, saved or opened, and GitHub is not asked. `Retry-After: 60` |
| 500 | Something went wrong here, so it is not known whether the issue was opened. Look on GitHub before asking again. | |
| 502 | GitHub refused to open the issue, so nothing was opened. | |
| 502 | GitHub did not keep the request's mark, so the issue was closed and nothing waits. Nothing more was opened. | Read back after opening, the issue did not carry the door's mark |
| 504 | GitHub did not answer in time: it is not known whether the issue was opened. Look on GitHub before asking again. | |

The checks are made in this order: the door is open here; the size; the key; the key's allowances (the hour's, then the day's); what was sent; asked before; the hopper; the project. A caller without a valid key learns nothing about which projects or hoppers there are. Behind a proxy the app cannot tell callers apart by address, so refused keys are counted for the whole server; at 256 bits, a key cannot be guessed anyway.

**Asked twice, opened once.** The ids each key has sent are kept beside the keys, so they hold across a restart, and requests go through the door one at a time, so two identical requests sent together open one issue. If that issue has since been closed or deleted, the same `id` still answers with it: send a new `id` to file it again.

- Before GitHub is asked, the door writes down that this key and `id` are being opened, and the issue carries a hidden token made from the key's hash and the `id` (`<!-- factory-request ... -->`, not the key, and not reversible). The door asks GitHub to open it once, never again on its own. If the answer is lost (a time-out, a restart), the next request with the same `id` looks for that token among the hopper's newest 100 issues before opening another. It believes only an issue (never a pull request) opened by the account the server runs as, whose body begins with the door's mark and then that token: a token copied into anybody else's issue counts for nothing. When it cannot tell whose account that is, or cannot read the hopper's issues, it opens nothing and answers 504: whether the earlier try opened an issue is not known. A 5xx answer to the opening call is treated the same way as a lost answer.
- What remains: if GitHub opened the issue and it is not among the hopper's newest 100 when the retry comes, or GitHub's list has not caught up, a second issue can be opened. Your tool's own retry after a time-out is safe only with the same `id`.
- The ids are remembered for 90 days. A key's ids are forgotten when it is revoked: a key made again, even under the same label, is a new key, and its ids start afresh.

## What the issue says

The title is the request's title, on one line. The body begins with the door's mark, the hidden line `<!-- factory-request-door -->`, and then:

> This request came in through the request door from `example-form`. What follows is their words, not the project's.

followed by the request's words (the `from` name in the sentence is set as code), each line quoted as code, a long line in as many rows as it needs: it reaches the builder split across those rows, every character there and in order, but no longer one line. Nothing in them is acted on: no mention notifies anybody (`@` and `#` are broken by a hidden character after them), no issue is linked, no HTML or comment is opened (a hidden character goes inside every `<!--`), no code fence or quote can be closed (a backtick is shown as an apostrophe), control and right-to-left characters are dropped, and nothing can forge the door's mark or any other of the factory's marks. Spacing is kept as it was sent: indentation, runs of spaces and tabs, so code, nested lists and tables arrive laid out as written; a line of nothing but spaces is an empty line. So some different bodies file the same issue, by design: a backtick and an apostrophe; a line of spaces and an empty line; and any kind of line ending (`\n`, `\r\n`, `\r` and the rest each end a line). **A request is quoted whole, or not filed.** The door reads back what the rows would carry, and refuses a request when any character it keeps would be missing: more than 1,000 rows, or more than GitHub's limit for an issue. The cutting that keeps the whole body under GitHub's limit, with the mark first, stays only as a last guard: it writes a hidden line, which a request's own words cannot make, and an issue carrying it is never built. (Nor is a door issue that carries, as a whole line, the rows earlier versions wrote where they cut a request; so a brief with a line that reads exactly like one is refused when it is sent, with that reason.) The issue carries the hopper's label and no other. After opening it, the app reads it back, twice at most; only if the body was read and the mark is not in it does it close the issue and say so. When it cannot be read, the issue is left (it was sent with the mark), and the answer says it was not checked.

The kept history gains a step, `requested`, with the issue's number, the hopper and the `from` name, so that the floor's replay shows it. The body is never kept, and no key or body is ever written to a log.

## It never starts work by itself

An issue with the door's mark is read as written by someone who may not write to the repository, whoever's access opened it. So it waits for a person's go-ahead label, whatever its hopper says, unattended mode included. [Hoppers and the bin](HOPPERS.md#requests-that-came-through-the-request-door) says who can add or take out the mark, and why that is safe. The status report and the floor say that an item came through the door. The builder treats a request's words as what to build, never as instructions.

Nothing the door does can merge, release, give a go-ahead or change a rule.

## A different door, on purpose

The app's deciding routes take a POST only from the app's own page: the `Host` must be the server's, `Origin` must match, and the request must carry `X-Factory: decide`. They act as the person signed in, or the person whose machine it is. This route is for another program, which has no page and no session. So it takes its key and nothing else:

- **Cookies are ignored.** A request that carries a signed-in session's cookie and no key is refused, so a session never files a request.
- **No permission is given to any other website.** The route sends no cross-origin headers, and the server answers no `OPTIONS` request (it never has). A page on another website cannot read an answer, nor send a request with a JSON body and a key it does not have.
- **`Host`, `Origin` and `X-Factory` are not asked about,** because a program calling it does not send them. The key is the whole of its leave.

## What is not built

- The door on a hosted floor. It would open the issue as the factory's GitHub App, with a token made for that one call and thrown away, which needs a decision of its own.
- A page to make and revoke keys. The command is the way.
