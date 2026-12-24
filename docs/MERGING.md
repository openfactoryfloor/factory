# Merging by itself

Once a change's review has passed and its tests have passed, somebody merges it. By default that is a person, as it always was. One line in `factory.yml` lets GitHub merge reviewed changes by themselves instead:

```yaml
merge_by_itself: everything     # or: ordinary, or: nothing (the default)
```

| Setting | What merges by itself | What waits for a person to merge |
|---|---|---|
| `everything` | Every change, once its review and its required checks have passed | Nothing |
| `ordinary` | Ordinary changes: those the gate judges code changes | High-risk changes: the factory's own files, the areas `factory.yml` marks as risky, and very large changes |
| `nothing` | Nothing | Everything, as before |

A `factory.yml` that does not name it is `nothing`, and everything works exactly as it did. From 0.120.0.

## How it works

`starter/factory-merger.yml` starts `.github/workflows/merger.yml` whenever your pull request workflow, your gate or your automatic reviewer finishes, and once an hour as a sweep. For one pull request it does at most one thing.

It asks GitHub's own auto-merge, once for each head commit, and only when all of these are true:

- the setting allows it for this change's level of risk, as the gate itself judges it;
- the gate's decision for the head commit is a pass, and the head is still that commit when it asks (GitHub is told to expect that commit);
- the pull request is open, not a draft, into the default branch, and from a branch of this repository, never a fork;
- it is not set to merge by itself already;
- the gate's status, `independent-review`, is a required check on the default branch.

GitHub then merges it only when every check the default branch requires has passed on that commit. Where the gate's status is not required, an auto-merge would not wait for any review, so nothing is asked, and the run says so in one line.

It never merges anything itself, never approves, and never bypasses a rule. When GitHub will not switch on auto-merge, it says why in one comment, and a person merges as before. It merges the way `merge:` says (a merge commit when it says nothing).

It leaves one short comment for what it did: set to merge by itself, or waiting for a person to merge (a high-risk change with `ordinary`), or not set (GitHub's reason). Your factory status and the floor show a change set to merge by itself, and one waiting for a person to merge it, as such.

## What it needs

1. `merge_by_itself:` in `factory.yml`, on the default branch.
2. The gate's status a required check on the default branch, and **Allow auto-merge** switched on (Settings, General, Pull Requests).
3. The builder's account: the `FACTORY_BUILDER_TOKEN` secret ([the builder](BUILDER.md)), or a token address with `starter/factory-merger-with-pass.yml`. Auto-merge is asked as that account, never as the workflow's own token: a merge made with the workflow's own token starts no other workflow, so your release would not follow it.

Without the builder's account the merger asks nothing, and says so.

## When things change after it was set

The merger keeps one rule, on every run: a pull request it set to merge by itself (its auto-merge switched on by the builder's account) never stays set unless the setting and the gate would set it now, for its present head commit. Whatever cannot be confirmed counts as not set.

- **A new version is pushed.** GitHub keeps auto-merge on for a new commit from someone who can write, and merges once the required checks pass on it. The gate judges the new commit again, so an earlier pass never counts for it. The merger, started when the pull request workflow finishes, takes it off auto-merge until the new version's own review has passed, then sets it again (with `ordinary`, only if the new version is judged ordinary). The pull request workflow usually finishes long before a review of the new version can pass, but that is not a guarantee: a version that passed its review before the merger saw it would merge.
- **A finding is recorded.** The gate's status fails, so GitHub will not merge it; the merger also takes it off on its next run.
- **The setting is lowered** (to `nothing`, or to `ordinary` for a high-risk change): taken off on its next run, at the latest within the hour.
- **The gate's status stops being required.** Taken off on its next run. Until then GitHub may merge it as soon as its other requirements are met: remove auto-merge from open pull requests yourself before you remove that rule.
- **A person switched auto-merge on themselves.** That is theirs, and the merger leaves it as it is, but only when nothing of the merger's shows that it switched it on: its auto-merge is the merger's when it was enabled by the builder's account, or by the account the merger's own comment says it asked with, or (whatever GitHub says of who enabled it) when the merger asked and has not since taken it off.

The merger's comments count only from the workflow account, which no person can write as. A comment could only ever make it take a pull request off auto-merge, never keep or set one it would not set now.

Every failure counts as not set. A pull request set for another version is taken off before anything else is asked; one set for this version whose gate cannot be read is taken off. When GitHub does not confirm that a pull request is off auto-merge, the run fails and the next one tries again. When the answer to switching it on cannot be read, or its comment cannot be written, it is taken off again. When the builder's account cannot be told, nothing is set. One pull request that cannot be looked at never stops the others: the run looks at the rest, then fails.

## What each setting means for safety

- **`everything`** with an automatic reviewer whose pass counts for high-risk changes (`passes: [code, high]`) means a change can reach your default branch with no person at all: on the automatic reviewer's pass and your tests. That includes a change to the factory's own files, and one that weakens the factory. Then your release line decides what goes live; its release gate still holds a high-risk release for a person unless [unattended mode](UNATTENDED.md) is on.
- **`ordinary`** keeps a person for every high-risk change: they merge it themselves.
- **`nothing`** keeps a person for every merge.

What protects a project at every level: changes are held (a pull request, the required gate status and test checks); the gate needs a review record for the exact head commit, from somebody who can write (the automatic reviewer's signed by its key); the review standard and the rules come from the default branch, so a pull request cannot change what judges it; findings always count; adding or changing unattended mode always needs a person.

## Who can now cause a merge

Anybody who can write to the repository could already merge a reviewed change themselves. What is new is that nobody has to press: a reviewed change from anybody who can write merges by itself, under the builder's account, at whatever time its checks pass. A change from a fork, or from an author who cannot write, is never asked for. The merger's own comments, and the builder's pull requests, are judged like any other.

Raising the setting is a change to `factory.yml`, which the gate always treats as high risk. With `passes: [code]` it needs a person's review; with `passes: [code, high]` the automatic reviewer's pass is enough. A sole maintainer can confirm such a change that a tool wrote for them: see [the review standard](REVIEW_STANDARD.md#who-reviews).

## Lessons that merge when clean

`lessons.merge_when_clean` ([learning from send-backs](LEARNING_FROM_SEND_BACKS.md)) is a rule of the gate: the factory's own lessons edit counts as reviewed in one exact case. The builder then asks auto-merge for that one pull request itself, as it always has. The two work together: the merger sees such a pull request is set to merge by itself already, and does nothing. With `merge_by_itself: nothing`, a clean lessons edit still merges by itself, as before.
