# Factory file

Draft 0.1. This will change.

Each building (repository) has one `factory.yml` at its root. It says which production lines the building has, what feeds each one, which stations a change passes through, and when a release must wait for a person.

A complete example is in [../examples/factory.yml](../examples/factory.yml).

The file is plain YAML, read as data only. Anchors, aliases and merge keys (`<<`) work. When a merge key and the mapping both give a key, the mapping's own value wins. With `<<: [*a, *b]`, `*a` wins over `*b`. When a mapping has two `<<` keys, the later one wins. The factory works merge keys out itself, by these rules (the ones PyYAML 6.0.3 follows), so the file reads the same whichever PyYAML release is installed. A file whose merge keys bring in more than 100,000 values in all is not read. A few lines that merge the line before them twice ask for billions of values, and no real factory file comes near the limit. Nor is a file nested hundreds of levels deep.

## Top level

```yaml
spec: factory/0.1
factory: example          # the factory this building belongs to
building: example/shop    # this repository
branch: main              # the branch that releases
merge: squash             # optional: how the app merges a change for a person
```

`merge` is `commit` (a merge commit), `squash` or `rebase`. It is read only by [the app](../docs/APP.md), when a person merges a change from it: the change is merged that way, and if the repository's settings on GitHub do not allow that kind, nothing is sent and the person is told. Left out, the app makes a merge commit where the repository allows one, otherwise the kind it does allow. Any other value is refused when the file is read.

## `intake`: the shared belt

Every change passes these stations, in order, before it can merge.

```yaml
intake:
  - station: testing
    uses: checks
    require: [unit, integration]
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    skip_when_only: [docs/**, "**/*.md"]
```

| Key | Meaning |
|---|---|
| `station` | The name used in events and on dashboards |
| `uses` | What performs the step. Built in: `checks` (named CI checks must pass) and `independent-review` (a reviewer other than the author must record a pass for the head commit) |
| `require` | For `checks`: the check names that must pass |
| `standard` | For `independent-review`: the document reviewers follow |
| `skip_when_only` | The station is skipped when a change touches nothing outside these paths, unless one of them is listed under `never_skip` |
| `judge` | For `independent-review`: the repository's own script that decides how much care a change needs, for what paths cannot say. `run` is the script, `with` the files it needs beside it, `contents` the changed files whose text it is handed. When it is named it decides the level of the whole change, and `risk` and `skip_when_only` are not used for that. The factory file, the standard and the judge's own files stay high risk, `never_skip` still holds, and a judge that fails makes the change high risk. From v0.8.0. See [a repository's own judge](../docs/JUDGE.md) |
| `never_skip` | For `independent-review`: paths that are reviewed even though `skip_when_only` matches them. For prose that steers the work, such as `AGENTS.md`. Such a path is judged like any other: it needs a review, and it is high risk if it is inside a risk area. From v0.5.0; an earlier gate ignores the key and skips the path |
| `automatic` | For `independent-review`: the automatic reviewer whose records count. `account` is the bot login it posts from, such as `github-actions[bot]`; a person's login is refused. `passes` lists the levels its pass counts for: `[code]` (the default) or `[code, high]`. Its findings always count. A record from that account counts only when it is signed with the repository's reviewer key. `credential_renewed` (optional, a day written `YYYY-MM-DD`) is when the model credential was last created; the reviewer health check uses it to warn that renewal is due, and the gate ignores it. See [the automatic reviewer](../docs/AUTOMATIC_REVIEWER.md) |

An `independent-review` station takes only the keys in this table (from version 0.17.0). Any other, a misspelt `Judge:` or `never-skip:` for instance, is refused: the review gate then reports an error and passes nothing, since a rule read as absent would quietly weaken the review. Everything that reads the factory file must be at a version that knows the keys in it.

## `hoppers` and `bin`: what waits to come in, and what came out unsorted

```yaml
hoppers:
  - id: bugs
    label: bug
bin:
  label: factory-bin
  held_after: 48
  sent_back: 3
  unanswered: 72
```

| Key | Meaning |
|---|---|
| `hoppers` | A list. Each hopper is an input: an `id` (letters, digits, `-` and `_`) and the `label` whose open issues are waiting in it. One hopper may say `leftovers: true`: the remarks a passing review leaves become one issue there (version 0.23.0). One other may say `lessons: true` (version 0.108.0, needs `lessons.file`): new send-backs become one request for a lesson there (weekly until 0.115.0, daily, two at a time, from 0.116.0). Its items wait for a person, except the factory's own request, which the builder starts by itself from 0.115.0 when it is unedited: `pick_up: agent` is refused on it, and unattended mode does not make it an agent's |
| `bin` | The output for work the line could not sort. `label` (optional) lets a person put an issue there by hand. `held_after` and `unanswered` are hours, `sent_back` a number of times: when a held release, or a sent-back change, counts as in the bin |

A hopper may also say `pick_up: agent` (the default is `person`), and a top-level `builder` mapping may give `at_once` (1 to 10, default 1) and `go` (a label): each hopper's rule for whether work may start without a person, from version 0.24.0; [the builder](../docs/BUILDER.md) acts on it from 0.25.0. Anything that says `agent`, or a `go` label, needs `bin.label`.

Both are optional. From version 0.22.0 they are read and reported, and `leftovers` is the one thing that writes ([hoppers and the bin](../docs/HOPPERS.md)). Any other key under them is refused.

## `risk`: what needs extra care

Risk is defined once and used twice: by QA, to decide how careful a review must be, and by release gates, to decide whether a shipment may leave unattended.

```yaml
risk:
  - area: payments
    why: moves money; a mistake charges real customers
    paths: [api/billing/**, scripts/*stripe*]
```

`why` is required. It is shown to the reviewer and to the person a release is held for.

Three rules decide how much care a change needs:

- **None:** it touches only paths in the review station's `skip_when_only`.
- **Code:** it touches anything else, outside every risk area. It needs a review.
- **High:** it touches a risk area. It needs a review, and a release gate with `hold_when: risk: high` holds the lines it feeds.

A skipped path never raises the level, even inside a risk area: a test beside sensitive code is still a test. A path listed under the review station's `never_skip` is not a skipped path, whatever `skip_when_only` says. There are two exceptions, both always high whatever the skip paths say: `factory.yml` itself, because it holds the rules that judge every change, and the file the review station names as its `standard`, because it is what reviewers follow. When `lessons` names a file, it is a third. The gate reads those rules from the default branch, so a pull request cannot loosen the rules that judge it.

### Path patterns

`*` and `?` match within one path segment. `**` matches across segments, and `**/` also matches no directory at all, so `**/*.md` matches `README.md` and `docs/a/b.md`.

## `lines`: the production lines

One entry for each place the building releases to.

```yaml
lines:
  - id: api
    feeds: [api/**, migrations/**]
    adapter: aws-lambda
    stations:
      - staging: { check: smoke }
      - gate:
          unattended: true
          hold_when:
            - risk: high
            - changed: [migrations/**]
            - changed_release_path: true
            - open_action: release-failed
          release_path: [.github/workflows/deploy.yml, scripts/release/**]
          wait_while: previous_watch_running
      - shipping
      - evaluate: { watch: 50m, compare: 7d, on_breach: rollback }
```

| Key | Meaning |
|---|---|
| `id` | The line's name in events |
| `feeds` | Paths that put a merged change on this line. A change can feed several lines, or none |
| `adapter` | The platform adapter that deploys, promotes, checks health and rolls back |
| `workflow` | The file name, under `.github/workflows/`, of the workflow that releases the line (`release.yml`). Optional. With it, the line's releases appear in the record and the status report. The release gate must be version 0.14.0 or later: earlier ones refuse the key |
| `watch` | The file name of the workflow [the watch](../docs/WATCH.md) runs in, when that is a workflow of its own and not a job of the release workflow (`release-watch.yml`). Optional, and only with `workflow`. With it, the gate waits for the previous release's watch before letting the next release go, and the record reads how each watch ended. Needs version 0.16.0 or later. Since 0.91.0 the release workflow starts that watch itself (`release-watch-start.yml`); the file gains nothing for it |
| `release_input` | The name of the release workflow's input that a person types `release` into to start a release by hand (`confirm`, say). `batch` typed into the same input asks for what waits on the line to go now ([batched releases](../docs/BATCHING.md)); the gate takes that as a merge. Optional, and only with `workflow`; `release` when left out, which is what the starter workflow calls it. [The app](../docs/APP.md) uses it when a person releases what the gate holds. A name of letters, digits, `-` and `_`. The release gate must be at version 0.64.0 or later: earlier ones refuse the key |
| `batch` | Lets merged changes on the line wait and be released together, in place of a release on every merge. Optional; left out, every merge is released as before. `at_most` (changes, 1 to 50, default 8), `no_longer_than` (hours, 1 to 168, default 4), `alone` (`code` or `high`, default `high`), `staging` (`together` or `each`, default `together`) and `hours` (`days`, `from`, `to` and `timezone`, all needed; left out, any time). See below. The release gate must be at version 0.85.0 or later: earlier ones refuse the key |
| `stations` | In order. A station is a name alone or a name with settings |

### The gate

| Key | Meaning |
|---|---|
| `unattended` | `true` lets a shipment leave without a person unless a `hold_when` rule matches. `false` holds every shipment |
| `hold_when: risk` | Hold when anything since the last shipment that feeds this line touches a `risk` area |
| `hold_when: changed` | Hold when anything since the last shipment touches these paths |
| `hold_when: changed_unless_removed` | As `changed`, except that a file which was only deleted does not hold: for paths where taking a file away is the tidy-up after a release. A rename still holds. From version 0.28.0 |
| `hold_when: changed_release_path` | Hold when the release's own machinery (the paths under `release_path`) or this file changed |
| `release_path` | The paths that are the release's own machinery: the workflow that releases, the scripts it runs. Used by `changed_release_path` |
| `not_in_release` | Workflows and local actions that take no part in a release: the one that runs the tests, one that publishes a site. Each is one workflow by its exact file name under `.github/workflows/`, or one local action under `.github/actions/` (a file in it, or its folder and `/**`); no other patterns. Where the gate runs in a workflow, a change to any workflow or local action holds unless it is named here. The release workflow itself, and the line's `watch` workflow, hold whatever is named. From version 0.19.0 |
| `hold_when: open_action` | Hold while an `action.needed` of this kind is open |
| `wait_while` | Wait, without holding, while the condition is true. Read and checked; nothing waits yet |

A gate judges everything since the last shipment on its line, not only the newest merge, because a shipment releases all of it.

`risk` holds for changes that feed this line. `changed` and `changed_release_path` hold wherever the path is, on the line or not. A change to this file, to the review standard, to the lessons file when `lessons` names one, or to the judge and its files always holds, whatever `hold_when` says. A line with no gate is never released unattended. When nothing since the last shipment feeds the line and no rule holds, there is nothing to ship. A shipment a person starts by hand is not judged: starting it is the approval. Anything the gate cannot work out is a hold. The rules are in `factory/release_gate.py` ([the release gate](../docs/RELEASE_GATE.md)); `factory/release.py` gathers the facts and tells a person ([running the release gate](../docs/RELEASE.md)), and there a change to any workflow file always holds as well.

A held shipment always raises an `action.needed` event naming what is held, why, and the one thing a person must do.

### Batch

```yaml
    batch:
      at_most: 8
      no_longer_than: 4
      alone: high
      staging: together
      hours:
        days: [mon, tue, wed, thu, fri]
        from: "08:00"
        to: "18:00"
        timezone: Europe/London
```

| Key | Meaning |
|---|---|
| `at_most` | A release starts once this many merged changes on the line are waiting. A whole number from 1 to 50. Default 8 |
| `no_longer_than` | A release starts once the oldest waiting change has waited this many hours. A whole number from 1 to 168. Default 4 |
| `alone` | A change at this level of risk or above is released straight away with whatever waits: `code` or `high`. Default `high` |
| `staging` | `together`: staging runs with the release. `each`: every merge goes to staging, and the batch waits before going live. Default `together` |
| `hours` | When a release may start: `days` (from `mon tue wed thu fri sat sun`, each once), `from` and `to` (times in quotes, `"08:00"`; `to` may be `"24:00"`; from `from` up to but not at `to`), `timezone` (a zone's name, such as `Europe/London`). All four are needed. A window that crosses midnight is refused. Left out, any time |

`batch: {}` takes every default; `batch:` with nothing after it is refused. Batching decides only when a release starts: what starts goes to the gate, which judges everything since the last release as always. A person's start by hand goes straight on, whatever waits and whatever the hour; anything the first step cannot work out starts the release, for the gate to judge. The answer is in `factory/batch.py`; `python -m factory.release start` asks it in the release workflow ([batched releases](../docs/BATCHING.md)).

### Evaluate

| Key | Meaning |
|---|---|
| `watch` | How long to watch after a shipment lands |
| `compare` | The earlier period used as the baseline |
| `on_breach` | `rollback` or `report` |

## `dangerously_unattended`: people out of the loop

```yaml
dangerously_unattended:
  acknowledged_by: alice
  acknowledged_on: 2026-12-04
  acknowledgement: "I understand that changes will be merged and released with no person checking them, and I accept the consequences."
```

Optional, and off when left out. With it, nothing waits for a person: the automatic reviewer's signed pass counts at every level of risk, the release gate's holds for a person's judgement are lifted, and a hopper with no `pick_up` lets an agent start. Every station still runs. `acknowledged_by` is a person's login, not a bot's; `acknowledged_on` is a day, not in the future; `acknowledgement` is exactly that sentence. Anything else is refused, and so is the block when the review station names no automatic reviewer. A change that adds or alters the block always needs a person's review. Versions before 0.84.0 do not read the key and behave as they always did. See [unattended mode](../docs/UNATTENDED.md).

## `lessons`: what send-backs taught

```yaml
lessons:
  file: docs/LESSONS.md
```

Optional, and off when left out: then nothing behaves differently. `file` names a short file in the repository of lessons learned from changes that were sent back. The automatic reviewer is given it on every review, after the standard, as a second part it trusts; only its first 8,000 characters are read, and when it is longer the review and the status report say it was cut. A file that is not there, or is empty, is not an error, and only an ordinary file at exactly that path is read: a directory or a link is taken as no file, and a file over 1 MB is not read at all (the review and the status report say so). The builder is told the file's name and to read it before the code (from 0.107.0), and a built change may not touch it: such an item goes to the bin as `off-limits`. The one exception, from 0.108.0, is an item from the hopper marked `lessons: true`, which may change the lessons file; `factory/lessons.py` opens one request there: run weekly for the last week's send-backs up to 0.115.0; from 0.116.0 run daily, opening a request when no request is open and at least two send-backs of the last 30 days are in no earlier request (each request's hidden mark lists the send-backs it quoted, `<change>.<comment>`, at most 30). From 0.109.0 such an item may change the lessons file and nothing else (any other file sends it to the bin as `beyond-lessons`), and a change of it taken up again after a send-back is let through only while its issue carries the `go` label. From 0.115.0 the factory's own request needs no go-ahead, first time or taken up again: an issue the workflow's own account opened (known by numeric id and type), with the program's exact title and mark, which GitHub says was never edited. Anything else still needs the `go` label. The status report says whether lessons are on, how many the file holds (its list items), when it last changed, whether it was cut, and where requests for lessons go. Because the reviewer trusts it, it is treated as the standard is: it is read from the default branch, never from the pull request; a change to it is always high risk, whatever `skip_when_only` says; and the release gate always holds for a change to it. `file` must be a plain path of letters, digits, `.`, `_`, `-` and `/`, each part starting with a letter, digit or `_` (so no hidden file or folder), at most 200 characters, and not `factory.yml` or the standard. Versions 0.106.0 and 0.107.0 accepted wider names (with a space, a letter outside A to Z, or a part starting with a dot); from 0.108.0 a factory file naming one is refused until it is renamed. See [learning from send-backs](../docs/LEARNING_FROM_SEND_BACKS.md). Versions before 0.106.0 do not read the key. From 0.117.0, `merge_when_clean: true` (off unless written; it needs the automatic reviewer) lets one exact case go in with no person: the factory's own request, built by the builder, touching the lessons file alone, passing the program's fixed checks, and carrying the lessons check's signed clean record for its head commit and difference, with no findings on it. The review gate then counts it as reviewed, the builder asks GitHub to auto-merge it, only where the gate's status is a required check on the branch (said plainly on the pull request when it is not, or GitHub will not), and the release gate does not hold for it. Every other change to the lessons file keeps its rule. See [letting clean lessons in with no person](../docs/LEARNING_FROM_SEND_BACKS.md#letting-clean-lessons-in-with-no-person).

## `people`

```yaml
people:
  action_needed: [octocat]
```

Who is told when a line stops for a person.

## `events`

```yaml
events:
  - sink_secret: FACTORY_SINK_OPS
    sign_with: FACTORY_SINK_OPS_KEY
    only: [action.needed, shipment.held, shipment.landed, shipment.rolled_back]
  - sink: https://events.example.com/factory
```

Where events are sent, each as it is written in the [event format](event-format.md). Read only by the sender (`factory.events send`, from version 0.110.0), which refuses an entry it cannot use and sends to the others; nothing else reads the key. See [sending events out](../docs/EVENTS.md#sending-events-out).

| Key | Meaning |
|---|---|
| `sink` | An `https://` address that is safe to publish |
| `sink_secret` | The name of a secret that holds the address, in place of `sink`. Use this for a webhook whose address lets anyone post to it |
| `sign_with` | Optional. The name of a secret holding a key of at least 32 characters: each message then carries `X-Factory-Signature-256`, the HMAC-SHA256 of its body |
| `only` | Optional. The event types this sink is sent; left out, every type |
| `as` | Optional. `json` (the default): the event itself. `text`: one plain sentence, `{"text": "..."}`, for a channel; with no `only`, a text sink is sent only what a person must act on or was waiting for. From version 0.111.0. See [plain words, for a channel](../docs/EVENTS.md#plain-words-for-a-channel) |

Each entry gives exactly one of `sink` and `sink_secret`. At most ten sinks. A secret named here is looked up in the sender's environment, or as a `NAME=value` line of the one secret `FACTORY_EVENTS`, which is how the starter workflows hand them over. The gate's and the reviewer's jobs send the events they made at once; a scheduled sweep sends the rest.

## `extensions`: third-party stations

```yaml
extensions:
  - station: licence-scan
    uses: acme/licence-scan@1
    "on": intake
    may: [send_back]
```

| Key | Meaning |
|---|---|
| `on` | `intake` or a line id |
| `may` | What the station is allowed to do: `send_back`, `hold`. A station cannot hold a release unless `hold` is listed |

Write `"on"` in quotes: YAML reads a bare `on` as true.

## Open questions

- **Rules that paths cannot express.** Answered for the review station by `judge` (above): the repository's own script decides. The release gates on a line have no such hook yet.
- **A reviewer who is not the author.** The gate checks that the account recording a review can write to the repository. It does not yet check that it is a different account from the author, because agents often share one login. An option to require that belongs on the review station.
- **Ordering between lines.** A change that feeds two lines may need one released before the other.
- **Several buildings.** Settings shared by a whole factory, such as `people`, should not have to be repeated in every repository.
