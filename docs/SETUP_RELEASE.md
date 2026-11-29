# Setup guide: the release half

[Stage 1](SETUP.md) stops a change merging until it is tested and reviewed. This guide adds what comes after a merge: **a decision on whether the change may be released without a person, the release, a watch afterwards that can undo it, and a record of it all.**

It is written for an agent setting it up with the repository's owner. A person can follow it too. Do stage 1 first: this guide builds on its `factory.yml`.

Read [the parts that are yours](YOUR_OWN_PARTS.md) before you start. The factory decides, watches and records. **The release itself, the trial run before it, and the two commands that look at and undo the live system are the project's own**, and most of the work here is writing them.

## Rules for whoever runs it

1. **The owner decides; you propose.** Marked **Owner decides** below: which rung to start on, what always waits for a person, and switching unattended releases on.
2. **Everything goes in by pull request.**
3. **Do not weaken anything already there.** If the repository already releases by automation, do not replace it: run the factory's gate [beside it](RELEASE.md#beside-a-release-process-you-already-have) first.
4. **Start with every release waiting for a person.** `unattended: false` until step 7.
5. **Never handle a credential.** If the release or the check needs a cloud role or a secret, the owner adds it; you say which and where.
6. **Say what you did not do** in the hand-over.

## Step 1. Which rung

**Owner decides.** Ask what exists today:

| The project has | Start on | You will add |
|---|---|---|
| Nothing live | Stage 1 only. Stop here | Nothing yet |
| One live environment (or one pre-production environment and no customers yet) | One environment | Steps 2 to 8, without the trial run |
| A test copy and a live system | The whole line | Steps 2 to 8 |

With one environment there is no rehearsal, so two things matter more: an undo that works (step 5), and holding risky changes for a person (step 2).

## Step 2. Describe the line in `factory.yml`

A line is one place the repository releases to, and the paths that feed it. Add to `factory.yml`:

```yaml
lines:
  - id: app                          # letters, digits, - and _
    feeds: [src/**, migrations/**]   # every path whose change should cause a release
    workflow: release.yml            # the release workflow's file name (step 3)
    watch: release-watch.yml         # the watch workflow's file name (step 5)
    stations:
      - gate:
          unattended: false          # every release waits for a person, until step 7
          hold_when:
            - risk: high             # the risk areas stage 1 already names
            - changed: [migrations/**]            # paths that always wait for a person
            - changed_release_path: true
            - open_action: release-failed         # a release that did not finish holds the next
            - open_action: watch-failed           # so does one the watch found unwell
          release_path: [scripts/release/**, scripts/live_check.sh, scripts/undo_release.sh]   # what your release runs, and the watch's two scripts
          not_in_release: [.github/workflows/tests.yml]   # workflows that take no part in a release

people:
  action_needed: [the-owners-login]  # who is assigned, and so emailed, when a line stops
```

**Owner decides** what goes under `changed`. What each key means: [the factory file](../spec/factory-file.md). What the rules do with them: [the release gate](RELEASE_GATE.md).

Use factory version 0.20.0 or later for everything in this guide (the starter files for the release half arrived in it), and the same version in every workflow that reads `factory.yml`, stage 1's included: an older version refuses keys it does not know.

## Step 3. The release workflow

Copy `starter/factory-release.yml` to `.github/workflows/release.yml`. Replace `COMMIT` everywhere with the full commit id of the factory version, and `CHANGE-line-id` with the line's `id`.

Then write the two jobs that are yours:

- **`production`**: replace the placeholder step with your release. See [the release](YOUR_OWN_PARTS.md#the-release) for what it must do. Leave its `if:` and the factory steps after it as they are.
- **`staging`**: on the whole line, replace the placeholder with your trial run ([what a good one proves](YOUR_OWN_PARTS.md#the-trial-run-optional)). On one environment, delete the job and the line `needs: staging`.

Both placeholders fail on purpose until you replace them, so a half-finished copy releases nothing and says so.

## Step 4. The live check

Copy `starter/scripts/live_check.sh` to `scripts/live_check.sh` and write it: exit `0` when the live system is well, `10` when it is not, anything else when it could not tell. Run it by hand against the live system and see `0`.

## Step 5. The undo, and the watch

Copy `starter/scripts/undo_release.sh` to `scripts/undo_release.sh` and write it. Copy `starter/factory-release-watch.yml` to `.github/workflows/release-watch.yml` and replace `COMMIT` and `CHANGE-line-id`.

If the two scripts need to reach the live system, the watch workflow needs the same access your release has. **The owner adds it.**

**Try the undo before you rely on it**, somewhere a mistake costs little.

How the watch decides, and every setting: [the watch](WATCH.md).

## Step 6. Merge, and release once by hand

Open one pull request with steps 2 to 5. It changes workflows and the factory file, so it needs a person's or a fresh agent's review.

After it merges, its own run **holds**: every release on this line waits for a person (`unattended: false`). That is right. An issue titled "[ACTION NEEDED] Release of ... is waiting for a person" is opened and assigned to the people you named.

**The owner releases once by hand**: Actions, the release workflow, "Run workflow" on the releasing branch, type `release`. That run is the first release on record; the issue closes when it succeeds. Then the watch starts by itself and runs for its 30 minutes.

While `unattended` is `false`, every merge to the releasing branch is held, a change to prose included, and each adds a comment to the same waiting issue. A release by hand sends out everything merged so far and closes it.

## Step 7. See each thing happen

Do these on changes that do not matter, one at a time, and look at the result before the next:

| Do this | Expect |
|---|---|
| Merge a small change to a path under `feeds` | Held (every release waits). Release it by hand |
| **Owner decides:** set `unattended: true`, merge that change (it holds: the rules changed), release by hand | The line is now unattended |
| Merge another small change under `feeds` | Released with nobody starting it; the watch runs and ends well. If the watch after the release before is still going, the gate waits for it first (up to 75 minutes): leave it, do not cancel the run |
| Merge a change to a path under `changed` | Held, with the reason in the issue |
| Make the live check answer `10` for one release (on a system where that is safe) | The undo runs, an issue is opened, and the next merge is held until a person closes it |

Then ask the factory how it went:

```
cd "$FACTORY" && GITHUB_REPOSITORY=OWNER/REPO GITHUB_TOKEN=$(gh auth token) .venv/bin/python -m factory.status
```

`$FACTORY` is the copy of the factory from [stage 1's step 2](SETUP.md), at the version you are using now. Make it again if it has gone or is older; the command is run from inside it.

The report has a section for the line: what was released, held and undone.

## Step 8. Hand over

Tell the owner, in plain words:

- which rung the project is on, and what it has no net for (on one environment: no rehearsal);
- what always waits for a person, and how to release by hand;
- what the undo puts back and what it does not;
- the switch: the repository variable `FACTORY_UNATTENDED_RELEASES` set to `off` makes every release wait for a person;
- what you could not check.

## Keeping it running

- **An alert means a line is stopped.** An issue about a release that went wrong holds the line until a person closes it. An issue about a release waiting for a person closes by itself when that release, or a later one, goes out. Each says what to do.
- **Moving up a rung** (adding a test copy) is adding the `staging` job back and `needs: staging` under `gate`. Nothing else changes.
- **A new factory version**: change `COMMIT` in every workflow at once.
- **A new workflow** holds releases when it changes, until you name it under `not_in_release` (only if it takes no part in a release).

## What the release half does not do

- It does not release. Your `production` job does.
- It does not know whether your trial run is any good, or whether there is one.
- It does not undo anything your undo command does not undo.
- It works on GitHub only.
