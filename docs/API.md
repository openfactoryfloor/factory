# The factory's API

How a factory describes itself, its state and its history, as plain data. [The app](APP.md) is built on it and on nothing else, and so can anything else be: a script, an agent, another page.

Version 1, read only, served by `python3 -m factory.app` on your own machine (`http://127.0.0.1:8787` unless you say otherwise). Every answer is JSON.

## The three questions

| Question | Request | Answered from |
|---|---|---|
| What are you? | `GET /api/v1/projects/OWNER/REPO/describe` | The factory file alone. The same until the file changes |
| What are you doing now? | `GET /api/v1/projects/OWNER/REPO/state` | GitHub, as the [status report](STATUS.md) reads it. Kept for five minutes; `?fresh=1` reads again, paying only for what changed ([how](APP.md#githubs-hourly-allowance)) |
| What has happened? | `GET /api/v1/projects/OWNER/REPO/history` | The [event record](EVENTS.md) of the same reading, as steps a picture can replay |

And two about the server itself:

| | Request |
|---|---|
| Who is asking, and what may they do? | `GET /api/v1/me` |
| Which projects do you answer for? | `GET /api/v1/projects` |

## Describe

The factory's shape. `version` is 1; a reader should check it before drawing anything.

| Key | What it is |
|---|---|
| `project`, `factory`, `branch` | Which repository, the name of the group it belongs to, and the branch it releases from |
| `front_door` | The intake stations in order. Each has `id` and `kind`: `checks` (with `requires`, the check names), `review` (with `standard`, `automatic_reviewer`, `automatic_passes`, `judged_by_the_repository`) or `other` |
| `risk_areas` | Each named area of risk and why it matters |
| `lines` | Each release line: `id`, `feeds`, `workflow`, `watch`, `has_gate`, `unattended`, and `stations` in order. A station is `{id, kind: station}` or `{id: gate, kind: gate, gate}` |
| a `gate` | `unattended` (may it release without a person), `holds_when` (each rule: `when`, plain `text`, and `paths` or `kind`), `always_holds_when` (what holds whatever the settings say), `not_in_release` |
| `hoppers` | Each [hopper](HOPPERS.md): `id`, `label`, `pick_up` (`person` or `agent`), `takes_leftovers` |
| `bin`, `builder` | The bin's settings and the builder's, or null |
| `lines_error`, `hoppers_error` | When that part of the factory file cannot be used: why, in the factory's words. The rest is still described |
| `told_when_a_person_is_needed` | The accounts named for a hold |

The same answer on its own: `python3 -m factory.describe`.

## State

Everything the status report says, as data (`python3 -m factory.status --json` gives the same), plus `stands`: the words for each place an open change can stand, in order.

| Key | What it is |
|---|---|
| `as_of`, `days` | When it was read, and how far back "lately" goes |
| `open` | Each open change: `number`, `title`, `url`, `stands`, `waited`, `tests`, `tests_failed`, `sent_back`, `by`, `in_short` (the review's summary), `draft`, `item` (the request the builder built it for) |
| `accepted`, `closed`, `summary` | What merged or closed lately, and the counts |
| `lines` | For each line that names its workflow: `now`, `last_released`, `recent`, `stopped_by`, and counts. Null when the releases could not be read |
| `hoppers` | What waits in each hopper, what is in the bin and why, and how long requests take |
| `github` | What this reading cost: `last_reading` (`asked`, `free`, `paid`) and `allowance` (`limit`, `remaining`, `resets`), or null when not known |

## History

What happened in the last seven days, oldest first, as steps.

| Key | What it is |
|---|---|
| `from`, `to`, `days` | The first step's time, when it was read, and how far back it looks |
| `steps` | Each has `when` and `step`. For a change: `change` (its number), `step` one of `opened`, `new_version`, `tests_passed`, `tests_failed`, `review_passed`, `sent_back`, `merged`, `closed`, and `by` (`a person`, `the automatic reviewer`, or null). For a release: `line`, `step` one of `held`, `released`, `undone`, `failed`, `carries` (the changes in it), `by`, `why` |
| `changes` | For each change named in a step: its `title`, `url`, and `item` (the request the builder built it for) |
| `kept` | False: nothing is stored between readings yet, so this goes back only as far as one reading does, and says nothing of the hoppers or the bin |

One reading of GitHub answers both `state` and `history`.

## When it cannot answer

| Status | Meaning |
|---|---|
| 403 | You may not look at this |
| 404 | Nothing at that address, or a project this server does not answer for |
| 503 | A fair question that could not be answered now: GitHub refused or could not be reached, or the factory file cannot be used. `error` says which, in words safe to show |

## Built to be hosted later

It runs on your own machine today. Four rules are kept so that running it for a team, or as a service, adds to this and does not replace it.

1. **The app only talks to the API.** The page reads no file and borrows no login from the machine it is shown on.
2. **Every request names its project.** There is one today, and nothing assumes there always will be.
3. **Who is asking is its own step.** Today it is you, with the GitHub access you already have, and you may `look`. A hosted server puts a sign-in there and gives each person what they may do. Every route asks it.
4. **Anything kept is kept behind one interface.** Today that is memory for five minutes, and a file of what GitHub said. Later it can be a database.

Deciding from the app (giving a go-ahead, releasing what is held) will arrive as a small, fixed list of actions, each naming its project, the thing acted on and who is asking, and each one something the factory already does another way. There are none yet: **version 1 has no request that writes.**

Other people's words (a title, a review's summary, an issue's title) are handed on exactly as written. Show them as text.
