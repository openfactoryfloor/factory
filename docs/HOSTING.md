# Hosting the app for a team

On your own machine the [factory app](APP.md) is yours alone. Hosted, it is one always-on copy at a web address: each person on the team opens the address, signs in with GitHub, and sees and decides with **their own** access. Nobody installs anything.

One hosted copy serves one project. It holds no secret: no token of its own, no client secret, no private key, no database.

## What you need

1. **A GitHub App to sign in with**, registered once, with device flow on and installed on the project's repository. [Signing in with GitHub](APP.md#signing-in-with-github) says how. Its client id is public.
2. **An https address**, such as `https://floor.example.com`.
3. **Somewhere that runs a container** behind a proxy or load balancer which holds the certificate for that address, passes requests on over plain http, and adds the caller's address to `X-Forwarded-For`. Every ordinary container service does this.

## Running it

Build the container from the top of this repository, and run **one** copy of it:

```
docker build -f hosting/Dockerfile -t factory-app .

docker run -p 8080:8080 \
  -e FACTORY_HOSTED=https://floor.example.com \
  -e FACTORY_SIGN_IN=Iv23... \
  -e GITHUB_REPOSITORY=OWNER/REPO \
  factory-app
```

| Setting | What it is |
|---|---|
| `FACTORY_HOSTED` | The https address people will use. Nothing after the name. |
| `FACTORY_SIGN_IN` | The GitHub App's public client id. |
| `GITHUB_REPOSITORY` | The project, as `OWNER/REPO`. |
| `FACTORY_DECIDE` | `1` lets people decide from the page (merge, send back, release, go-ahead), each as themselves. Without it the app only looks. |
| `FACTORY_LET_IN` | `write` (the default) or `read`: see below. |
| `FACTORY_KEEP` | Where to keep the history across restarts: see [Keeping the history](#keeping-the-history). Optional. |

The container listens on port 8080. Point the proxy's health check at `/healthz`, which answers `ok` and nothing else. Without a container the same thing is `python3 -m factory.app --hosted https://floor.example.com --sign-in Iv23... --repo OWNER/REPO`.

## On AWS, the same way every time

[`hosting/aws_floor.py`](../hosting/aws_floor.py) sets a floor up on AWS App Runner by one command, and updates floors by another. It drives the `aws` command you are signed in with (`AWS_PROFILE` and `AWS_REGION` choose the account and region) and holds no secret.

```
python3 hosting/aws_floor.py image 0.57.0          # build and push the container, at a checkout of the commit tagged v0.57.0 (from any directory in it)
python3 hosting/aws_floor.py create shop --repo OWNER/REPO --address https://shop.floor.example.com \
                                         --client-id Iv23... --version 0.57.0 --zone ZONE_ID
python3 hosting/aws_floor.py list
python3 hosting/aws_floor.py update --all --version 0.58.0
python3 hosting/aws_floor.py update shop --decide on
```

- **`create`** makes what a floor needs and nothing more: one small service running one copy, a role that can read and write the floor's own folder of one private bucket in your own account (so one floor cannot read another's history, and a bucket of the same name in somebody else's account is never used), and the address. With `--zone` it writes the DNS records to that Route 53 zone, never over a name that already says something else; without, it prints them for you to add. A floor only looks unless you give `--decide`. Everything that can be refused is asked before anything is made: a role of the floor's name that allows other things, a bucket of the shared name that is not the tool's, and, with `--zone`, the address already in the zone. Run again, it carries on from where it stopped and makes nothing twice. It knows the bucket is its own by the tag `project=factory`, which it puts on last: a bucket without it that is empty, untagged and has no rule of anybody else's is one whose setting up was stopped part-way, and is finished. Any other bucket of that name is never taken over: `create` stops and changes nothing. So leave that tag on; if it is taken off a bucket in use, put it back.
- **`update`** changes the version, or whether a named floor lets people decide, and nothing else: every other setting is read from the running floor and sent back as it was. It looks at every floor before it touches one, and stops if any is not running. After each it reads the floor back, and stops if App Runner has put the old version back. Updating a floor restarts it, which signs everybody out of it.
- **After `create`** two things are left for a person: installing the GitHub App on the repository, and signing in.

It costs what one small always-on App Runner service costs, for each floor, and a few pence of storage.

## Who is let in

Signing in proves who somebody is. It does not make them one of the team, and anybody with a GitHub account can sign in to a GitHub App. So a hosted copy asks GitHub one more thing, with the person's own access: what may they do on this project?

- **`write` (the default).** Only people GitHub lets write to the project come in. Everybody else is told the factory is not open to them, and nothing of theirs is kept.
- **`read`.** Anybody GitHub lets read the project. They share the readings of people who can write, less the one thing in them that GitHub tells only to people who may write: whether work on a request waiting in a hopper an agent may start from may begin by itself. Somebody who may only read is not shown that, whoever made the reading. A reading made with a reader's own access is short (GitHub tells them nothing of other people's standing, so it has no hoppers and no bin), and is theirs alone: it is never handed to anybody else, and never takes the place of the reading kept for everybody. What it saw happen is still added to the shared history. For a private project that is the people it has been shared with. **For a public project it is everybody with a GitHub account.**

If GitHub says there is no such project for them (a private project they cannot see), they are told it is not open to them. If GitHub will not answer at all, nobody comes in on a guess: the person is asked to try again.

An archived project lets the same people in, to look. The page says it is archived, and nothing can be decided there by anybody: nobody can change an archived repository.

Being let in is checked at sign-in and again every few minutes while somebody is looking, with their own access. Somebody whose access is taken away on GitHub is shown nothing more, and can decide nothing: every decision is done on GitHub as them, and GitHub refuses it.

## Keeping the history

A container's disk goes when the container is replaced, so without more a hosted copy starts every time knowing nothing: the first person in after a restart or an update waits for, and pays for, a full reading of GitHub (several hundred requests on a busy project), and the history older than a week is gone.

`FACTORY_KEEP` (or `--keep`) names somewhere that outlives the container. The project's history, with the last reading whole and the short history of [the cost](COST.md#in-the-app), is kept there after each reading and read back at the start. Then the floor shows at once after a restart, and the first reading asks only about what has changed.

- **A directory on a disk that stays**: `FACTORY_KEEP=/var/factory`, a volume mounted into the container and writable by the user it runs as.
- **An S3 bucket**: `FACTORY_KEEP=s3://BUCKET/PREFIX`. The container uses the AWS access it was given as a container (its task or instance role); give that role `s3:GetObject` and `s3:PutObject` on `BUCKET/PREFIX/*` and nothing else. (Without leave to list the bucket, S3 answers "refused" where it would answer "not there", so the very first start, with nothing kept yet, says once in the log that S3 refused, and carries on.) `AWS_REGION` must say the bucket's region, and the bucket's name must have no dots. The access is read where a container is given it (ECS, Fargate, App Runner) or from the usual `AWS_…` environment variables; a plain EC2 instance profile and EKS pod identity are not read. Nothing else from AWS is used and no AWS library is needed.

**What is kept** is what GitHub said about the project (titles and review notes are other people's words), the notes of what people decided from the app, with their GitHub names, and a small dated summary of each cost report made (the day, the totals, and the figures by how each change ended: numbers only, one for a day, the last ninety). The cost report itself is held in memory for an hour and not kept: after a restart the first person to press "Cost" has it worked out again. For a private project that is private text: keep the bucket or the disk private and encrypted, as you would the repository, and **writable by the app alone**: whoever can write there can change what the floor shows. **No token is ever kept**, and sign-ins are not kept: a restart still signs everybody out. It is a cache: deleting it loses the steps older than a week and nothing more.

If the place cannot be read or written, the app says so once in its log and carries on without it.

## What a hosted copy does differently

- **It answers at its own address only.** A request that names it any other way is turned away, and deciding is accepted only from its own page at its https address.
- **The session cookie is for https and that one name only** (`__Host-`, `Secure`, `HttpOnly`, `SameSite=Strict`).
- **Beginning a sign-in is limited** to five in ten minutes from one caller. The caller is the address the proxy reports in `X-Forwarded-For`, believed only when the connection comes from inside the private network, where the proxy is. So the container must sit behind **one** proxy and not be reachable around it: a second proxy in front would make the whole team one caller.
- **Codes nobody typed in do not keep people out for long.** At most 200 people can be signed in or signing in at once. When that room is full, a new sign-in takes the place of the oldest one that was begun, never finished, and is at least two minutes old; whoever was part-way through that one is told their code has lapsed, and begins again. So filling the room with sign-ins that are never finished shuts a newcomer out for two minutes at most, not for the fifteen a code lasts. Nobody who is signed in is ever put out.
- **A sign-in is safe for its first two minutes,** which is enough to type the code and approve. However many sign-ins a crowd begins after yours, none of them puts yours out in that time. When the room is full and every unfinished sign-in in it is younger than two minutes, a newcomer is turned away and asked to try again in a couple of minutes, without GitHub being asked for a code; so is one who finds the room full of signed-in people.
- **The limits slow a crowd down; they do not stop one.** A crowd can no longer push out somebody who is in the middle of signing in. What it can still do is keep the room full, so that a newcomer cannot begin: every place not held by a signed-in person must be taken again as soon as it goes stale. With few people signed in that is close to 200 sign-ins begun every two minutes, and at five in ten minutes from one caller that takes some two hundred addresses, kept up for as long as people are to be kept out. If that matters to you, have the proxy admit only the addresses your team comes from.
- **The page cannot be shown inside another site's page.**
- **It never opens a browser**, and stops cleanly when the container is stopped.

## What to know

- **Run one copy.** Sign-ins are held in memory. Two copies behind one address would each know only their own.
- **Restarting it signs everybody out.** That includes every update. People sign in again with a new code.
- **At most 200 people** can be signed in or signing in at once; a sign-in left unfinished for two minutes gives up its place first (above).
- **The people let in share one reading.** Everybody the door lets in may read the project, so the newest reading any of them made, and the history built from the readings, is handed to all of them. Only the first person pays for a full reading of GitHub (several hundred requests on a busy project, from their own hourly allowance), and with [the history kept](#keeping-the-history) only the first person ever; the others are given it, and when it has aged whoever asks next reads only what has changed. Tokens, who somebody is and what they may do are never shared. "Read again" always reads with your own access.
- **The people let in share one cost report.** Pressing "Cost" works the report out with the access of whoever pressed first (several hundred requests from their own hourly allowance, more on a busy project), one at a time, and everybody let in is given that one for an hour. It carries nothing that depends on who asked ([why](COST.md#in-the-app)).
- **A decision made by one person is known to the others.** Pressing the same thing twice within a quarter of an hour is caught whoever pressed first, also when two people press at the same moment: what has been asked for is remembered once for everybody let in, and decisions are taken one at a time across all of them. After a restart the note in [the kept history](#keeping-the-history) still says it was asked.
- **Its log says nothing about who did what.** The record of every decision is on GitHub, under the name of the person who made it.
- **Updating** is building the container from a newer version and replacing the running copy.
