# The release gate

After a change is accepted it has still to be released. The release gate answers one question for a line: **may what has been merged since the last release go out without a person?**

**What is built is the decision alone** (`factory/release_gate.py`). It is handed the gate's settings and the facts of the moment, and answers. Nothing yet gathers those facts from GitHub, runs in a workflow, or tells a person about a hold: that is the next piece. So today this is a set of rules with tests, and no repository's releases depend on it.

## The settings

```yaml
lines:
  - id: api
    feeds: [api/**, migrations/**]
    stations:
      - gate:
          unattended: true
          hold_when:
            - risk: high
            - changed: [migrations/**]
            - changed_release_path: true
            - open_action: release-failed
          release_path: [.github/workflows/deploy.yml, scripts/release/**]
          wait_while: previous_watch_running
```

| Key | Meaning |
|---|---|
| `feeds` | The paths that are released by this line |
| `unattended` | `false` holds every release for a person. `true` lets one go unless a rule below holds it |
| `hold_when: risk: high` | Hold when a change that feeds this line touches a risk area |
| `hold_when: changed` | Hold when any of these paths changed, on this line or not |
| `hold_when: changed_release_path` | Hold when the factory file, or anything under `release_path`, changed |
| `release_path` | The release's own machinery: the workflow that releases and what it runs |
| `hold_when: open_action` | Hold while an action of this kind is open (an earlier release that went wrong) |
| `wait_while` | Read and checked, not yet acted on |

A `lines` section the gate cannot use is refused with the reason. It never stops the review gate, which does not read `lines`.

## The answer

One of three, with every reason:

- **release**: nothing holds it.
- **hold**: a person must decide. Every rule that matched is given, with the files.
- **nothing**: nothing merged since the last release is on this line, and no rule holds.

## How it decides

In this order; the first that applies is the answer.

1. **A person started this release by hand: release.** Starting it is the approval, and nothing below is looked at. The caller must be sure it was a person.
2. Started by anything but a merge or a person: hold.
3. The repository's switch for unattended releases is off, or cannot be read: hold.
4. The gate says `unattended: false`: hold.
5. No record of the last release on this line: hold. (The first release on a line is always started by hand.)
6. The last release is not in the history being released, or that cannot be told: hold.
7. The open actions cannot be read, or one of a kind named by `open_action` is open: hold.
8. What changed since the last release cannot be worked out, or the list is cut short: hold.
9. Any `hold_when` rule about what changed matches: hold, giving all that match.
10. Nothing feeds this line: nothing.
11. Otherwise: release.

**Every unknown is a hold.** There is no path from "not known" to "release" but the first, a person's own start.

## What to know

- **It judges everything since the last release**, not the newest merge: a release sends all of it. While a hold stands, later merges are judged together with what is held.
- **A renamed file is judged under both its names.**
- **Risk comes from the factory file's `risk` list**, or, when the caller hands it one, from the answer of the repository's own [judge](JUDGE.md) for the same files. A file the review station skips (prose) has no risk.
- **`risk` holds only for what feeds the line; `changed` and `changed_release_path` hold wherever the file is.** A database migration or a release script should hold a release even if it is not itself what is released.
- **The factory file is always on the release path** when `changed_release_path` is on.

## What is not built

- Gathering the facts: the record of the last release and how it is trusted, the changes since, the open actions, the switch.
- Running in a workflow, and telling a person: the one issue that says what is held, why, and the one thing to do.
- Waiting while the previous release is watched.
- Events for holds and releases.
- A repository's own judge deciding holds directly (it can already supply the risk).
