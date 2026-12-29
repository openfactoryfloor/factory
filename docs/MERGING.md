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

`starter/factory-merger.yml` starts `.github/workflows/merger.yml` whenever your pull request workflow, your gate or your automatic reviewer finishes, a close or a merge included, and once a day as a sweep (hourly before 0.122.0). From 0.122.0 the starter's job does not start after a run that did nothing at all (skipped), such as a gate run for a comment with no record; [what each run costs, and why that skip is never a run safety depends on](COST.md#minutes). The sweep reads the list of open pull requests, which says which are on auto-merge: it looks after every one on auto-merge, and asks the gate about at most 10 of the others in one run, in turn, moving on by one with each sweep at whatever spacing the schedule has, so each has its turn. A run started when the pull request workflow finished looks at that one pull request. It sets at most 20 newly in one run, and never limits what it takes off. Its runs go one at a time for the whole repository: GitHub keeps at most one waiting behind the one running, and a later one replaces it, so a run for one pull request can be dropped behind a long sweep. That is why every run, whatever started it, first looks after every pull request on auto-merge: whichever run comes next takes off what a dropped run would have. The others come in turn. Just before asking, it reads the pull request again: still open, not a draft, into the default branch, from this repository, at the commit it judged. One sweep costs about 100 requests of the workflow's allowance, however many pull requests are open.

What the daily sweep covers, that no other run starts: the setting lowered, or the gate's rule taken away from the default branch, by anything but a merge (a merge is followed by a run), a run GitHub dropped from its queue with no run after it, and green changes beyond the few a run with no pull request of its own looks at. To have any of it done at once, run the merger by hand for any pull request (Actions, factory-merger, Run workflow): every run first looks after every pull request on auto-merge.

Each run first looks after what it has set, with the workflow's own token alone, and only then asks for anything new, with the builder's account.

It asks GitHub's own auto-merge, once for each head commit, and only when all of these are true:

- the setting allows it for this change's level of risk, as the gate itself judges it;
- the gate's decision for the head commit is a pass, and the head is still that commit when it asks (GitHub is told to expect that commit);
- the pull request is open, not a draft, into the default branch, and from a branch of this repository, never a fork;
- it is not set to merge by itself already;
- **it is not in the bin:** it does not carry the bin's label (`bin.label` in `factory.yml`), on the first read and again on the last read before asking. A change in the bin is a person's, whether the builder put it there (because something could not be known) or a person did;
- **a change built from a request door brief may merge by itself:** for a pull request from this repository's `factory/item-N` branch, what the builder recorded on the pull request when it opened it comes first (`<!-- factory-door-request merges=person -->` holds it for a person; from 0.127.0, [REQUESTS.md](REQUESTS.md#the-request-page)); without that record, issue N is read. Where it cannot be read, it waits for a person, whoever filed it. Where it came through the request door, it merges by itself only if its issue carries exactly the door's `<!-- factory-request-merges itself -->` line and nothing else about merging; otherwise it waits for a person to merge it, with one comment saying so ([REQUESTS.md](REQUESTS.md#the-owners-key)). And whatever its key says, it waits for a person when the files GitHub lists for it include a file whose name begins with README or CONTRIBUTING (any folder, any ending), or when that list cannot all be read. At every setting;
- **the factory file's `hoppers` and `bin` can be used.** Where either is there but cannot be used, whether a change is in the bin is not known, and nothing is merged by itself until the file is put right (the run says so for each change). A factory file with neither has no bin, and this asks nothing of it;
- the gate's status, `independent-review`, is a required check on the default branch, by an active ruleset that the builder's account cannot bypass, or by branch protection enforced for administrators. The check must be tied to GitHub Actions as its source, so no other app's status of the same name counts: in a ruleset's "Require status checks to pass", choose GitHub Actions as the source of `independent-review`; in branch protection, choose it beside the check's name. A rule that names no source is not enough, and the run says so. Where any of this cannot be read, nothing is asked. What this proves is set out in [What the hold test proves](#what-the-hold-test-proves).

GitHub then merges it only when every check the default branch requires has passed on that commit. Where the gate's status is not required, an auto-merge would not wait for any review, so nothing is asked, and the run says so in one line.

It never approves and never bypasses a rule. It asks GitHub's own auto-merge, or, when nothing is left to wait for, asks GitHub to merge at that exact commit (GitHub still requires every check). When GitHub will not switch on auto-merge for another reason, it says why in one comment, and a person merges as before. It merges the way `merge:` says (a merge commit when it says nothing).

It leaves one short comment for what it did: set to merge by itself, or waiting for a person to merge (a high-risk change with `ordinary`), or not set (GitHub's reason). Your factory status and the floor show a change set to merge by itself, and one waiting for a person to merge it, as such.

## What the hold test proves

Before it asks for anything, the merger checks that GitHub will hold the change for the gate. From 0.120.2 it decides from what the builder's account can see, because GitHub shows a ruleset's bypass list only to those who may administer rulesets. The builder's account is the one that asks GitHub to merge, and the one GitHub merges as.

It needs all of these:

- **The rule:** GitHub's list of the active rules on the default branch requires `independent-review`.
- **Its source:** the check is tied to GitHub Actions.
- **Active:** the ruleset that holds it is active.
- **The builder's account cannot bypass it:** read with the builder's own token, the ruleset says `current_user_can_bypass: "never"`, exactly. If the answer does not say, that is not taken as "never". Where the ruleset does show its bypass list, the list must also be empty.

Branch protection is judged as before: enforced for administrators, its check tied to GitHub Actions. Where GitHub does not show that, see [Classic branch protection](#classic-branch-protection).

Observed on 24 December 2026: GitHub does show `current_user_can_bypass: "never"` to an App installation token (a builder's pass) for a ruleset that token cannot bypass. GitHub's documentation does not say so. Observed the same day: GitHub refuses auto-merge on a pull request with nothing outstanding (see [When nothing is left to wait for](#when-nothing-is-left-to-wait-for)). Also observed on real GitHub, at v0.120.4:
- the workflow's token is shown `protection.enabled: false` for a branch held by rulesets alone;
- GitHub's `x-ratelimit-remaining` count comes with each answer;
- the builder's pass merges at the judged head (a change merged by itself two minutes after its new version was pushed, from a run started by a workflow finishing, nobody touching it).

A `refused` mark records that GitHub would not switch on auto-merge for that version, so auto-merge is never asked again for it. It does not stop a merge at once of that version once it is ready (from 0.120.5).

**What it proves:** the account that asks for the merge, and that GitHub merges as, cannot get past the gate. GitHub requires the gate's status on what it merges, so a change set to merge by itself merges only once its review has passed.

**What it does not prove:** that no other account can bypass the rule. Only those who administer the repository can see that. It is acceptable here because the merger's merge is made by the account that cannot bypass. Any other bypass is a person's own act, which they could make without the merger.

When it does not ask, its line names the one fact that was missing:

- the check is not required;
- the rule does not take it from GitHub Actions;
- the ruleset is not active;
- the builder's account may bypass it;
- whether the builder's account may bypass it could not be read;
- for classic branch protection, the fact the branch's own answer does not show (below).

### Classic branch protection

GitHub shows a branch's protection settings (`branches/BRANCH/protection`) only to a token with administration access. Neither the workflow's own token nor a builder's pass has that. Where the answer is shown, it is judged as before: enforced for administrators, its check tied to GitHub Actions.

From 0.120.6, where it is refused or cannot be read, the merger reads the branch's own answer (`branches/BRANCH`), which any reader is shown. That holds the change for the gate only if all of these are exactly so:

- `protection.enabled` is `true`;
- `protection.required_status_checks.enforcement_level` is `"everyone"`, so the required checks bind administrators too;
- `protection.required_status_checks.checks` lists `independent-review` with GitHub Actions' app id, `15368`.

Anything missing, of another type or different is not held, and the run names the first fact missing:

- the branch's own answer does not show branch protection switched on;
- the branch's own answer does not show the required checks enforced for everyone, administrators too;
- the branch's own answer does not show the review gate's status required from GitHub Actions;
- the branch protection could not be read, from its administrators' answer or from the branch's own.

Before a merge at once, the every-rule check reads the branch in the same way. So a project with ordinary branch protection does not have to turn it into a ruleset.

Observed on 26 December 2026, on a real project held by classic protection alone: required checks `unit-tests` and `independent-review`, both from GitHub Actions, enforced for administrators, no approving reviews required. Its protection settings were refused to the workflow's token and to the builder's pass, so every run said the protection "could not be read as enforced for administrators". The branch's own answer, trimmed, was:

```
"protected": true,
"protection": {"enabled": true, "required_status_checks": {"enforcement_level": "everyone", "contexts": ["unit-tests", "independent-review"], "checks": [{"context": "unit-tests", "app_id": 15368}, {"context": "independent-review", "app_id": 15368}]}}
```

**What the branch's answer does not show,** and why the guarantee still holds:

- **Who may skip required pull requests** ("allow specified actors to bypass required pull requests"). That lets those actors push without a pull request. It does not lift required status checks, and the merger only merges a pull request, through GitHub's merge, which checks them.
- **Push restrictions, "lock branch", linear history, signed commits, force pushes and deletions.** Each of these only narrows who may change the branch, or how. None lets a merge past a required check. The merger never pushes.
- **"Do not allow bypassing the above settings" itself** (`enforce_admins`). The branch's answer shows it only as `enforcement_level`. GitHub documents the values `off`, `non_admins` and `everyone`, but does not say in so many words that `everyone` is that setting. On the real project above, enforced for administrators, it read `everyone`. Observed again on 26 December 2026, on a trial project whose classic protection was added both ways and then removed: enforced for administrators OFF read `enforcement_level: "non_admins"`, ON read `"everyone"`, and no classic protection read `protection.enabled: false` with `"off"`. This one reading is what the classic case relies on: with `everyone`, neither an administrator nor a role allowed to bypass protection can merge past the check. `non_admins` is not enough, because the builder's account may be an administrator's token.
- **Required approving reviews.** Not read; the gate is the review that counts.

GitHub also checks required status checks itself when a pull request is merged with a token that cannot bypass them, such as a pass for an App that is not a bypass actor. That is a second line of defence, not what the merger relies on: the merger cannot tell from what it reads whether the builder's account is an administrator, so it asks for `everyone` whatever the account is.

The step that only looks after what is set has the workflow's own token alone. It judges the rule's own facts (required, tied, active) and leaves "who may bypass" to the step that sets, which reads it as the builder's account.

## When nothing is left to wait for

GitHub refuses to switch on auto-merge for a pull request that already meets every requirement. Its words, met on 24 December 2026, were "Pull request Pull request is in clean status". That is the usual case, because the merger runs when the gate has just gone green.

So, from 0.120.4, when the pull request it has just read again says `mergeable_state: clean`, the merger merges it at once. It does this with the builder's account, at exactly the head commit that was judged (`sha` on GitHub's merge), the way `merge:` says. If that state was not yet worked out when read, GitHub's refusal of auto-merge saying the pull request is clean is taken as the same signal.

Every check of the arming comes first:

- the setting;
- the judgment at this head and base;
- the hold test;
- the author;
- not a fork;
- the run's limit.

Two more checks come just before the merge:

- The pull request is read again, and must still be as judged: open, not a draft, into the default branch, from this repository, at the judged head, on no auto-merge, against the judged base.
- Every rule on the default branch must hold for the builder's account. Every ruleset that applies must be active and, read with the builder's account, say `current_user_can_bypass: "never"`. Where the branch is protected, the protection must be readable as enforced for administrators.

If either is not so, it is not merged directly, and a person merges it. A ruleset of the organisation's, which a repository's token cannot read, is such a case: the run says "ready to merge, but it is not merged directly: a ruleset on the default branch could not be read as the builder's account; a person merges it".

Your tests hold a merge only if they are required checks on the default branch: listing them under `testing` in `factory.yml` is not enough, because GitHub waits only for the checks your rules require. GitHub then checks the merge against every rule for the builder's account, which cannot bypass any of them. That is why every rule is read, and not only the one that requires the gate: GitHub's word "clean" is not documented to take bypass into account, so it is not relied on for that.

What differs from auto-merge:

- There is no waiting state to take off.
- Its mark on the pull request is `merged`, with the commit.
- If GitHub refuses the merge (not mergeable after all, a check not green, a conflict), the run says GitHub's reason in one line. It asks nothing more in that run, leaves no "refused" mark, and the next run looks again.

A run started by a workflow finishing with no pull request of its own (on the default branch's push, after a merge) looks at the candidates as the sweep does. It reads the gate's status for at most three of them, and judges at most one whose status, set by GitHub Actions, is already a success. It does this only while at least 600 of the workflow token's 1,000 requests an hour are left, as GitHub's own count says. So such a run adds at most about ten reads when it finds nothing to merge. A run that does merge makes about twenty reads of the workflow's token, and a few more with the builder's pass. Such runs stop once 400 of the hour's requests are spent. Each run in an hour starts at another place among the candidates, by the minute, so a green change beyond the first three is not left to the daily sweep. GitHub keeps one waiting run for each group, so such a run may have displaced one that had a pull request; this way nothing that run would have done waits for the next sweep.

## Who judges the review

The merger judges each change's review afresh, at its exact head commit, by the gate's own rules. It never relies on a status left from earlier.

The automatic reviewer's records count only with its proof checked, and that needs the reviewer key, `FACTORY_REVIEWER_KEY`. From 0.120.3 the merger's first step receives it as the secret `reviewer_key`. That step holds the workflow's own token and no builder's token or pass. It looks after what is set, judges each change the next step may set, and keeps what it decided in a file. The step that holds the builder's token or pass reads that file and judges nothing itself. It sets a change only at exactly the head commit that was judged.

Pass the key from your merger workflow:

```yaml
    secrets:
      reviewer_key: ${{ secrets.FACTORY_REVIEWER_KEY }}
```

Each judgment is for one head commit and one base: the base branch and its commit as read when it was judged. A change retargeted, or one whose base moved, between the judging and the setting of one run is not set by that run, and the next run judges it again. A base that moved after the review was recorded is judged by the gate's own rule: a record is for its head commit, and, where the gate checks it, for the difference it was made for. So a change reviewed before its default branch moved still counts if the gate says so, and the merger is never weaker than the gate.

Without the key, the automatic reviewer's records do not count for merging by itself, and the run says so: "the automatic reviewer's proof could not be checked: the reviewer key was not given to the merger". People's records count as before.

When a review does not count, the run says why, in plain words:

- there is no review record for this version;
- its review record is for another version;
- the change differs from what was reviewed;
- its review has open findings;
- the automatic reviewer's proof could not be checked: the reviewer key was not given to the merger.

## What it needs

1. `merge_by_itself:` in `factory.yml`, on the default branch.
2. The gate's status a required check on the default branch, and **Allow auto-merge** switched on (Settings, General, Pull Requests).
3. The builder's account: the `FACTORY_BUILDER_TOKEN` secret ([the builder](BUILDER.md)), or a token address with `starter/factory-merger-with-pass.yml`. Auto-merge is asked as that account, never as the workflow's own token: a merge made with the workflow's own token starts no other workflow, so your release would not follow it.

Without the builder's account the merger sets nothing new, and says so; what it has set already is still looked after, with the workflow's own token.

## When things change after it was set

The merger keeps one rule, on every run: a pull request it set to merge by itself never stays set unless the setting and the gate would set it now, for its present head commit. Whatever cannot be confirmed counts as not set.

What it set is told by its own comments alone. Before it asks GitHub, it writes one saying it is setting it (for that commit); once GitHub has switched it on, one saying so. While the latest of them says it is setting or set it, with none after saying it took it off, the auto-merge is its own. Who GitHub says switched it on is never what decides. So no order of failures leaves one it does not know: switched on and nothing written after, it is its own by its first comment, and the next run confirms it or takes it off; that comment written and nothing switched on, the next run tidies it. Deleting the merger's comment on a pull request hands its auto-merge to whoever deleted it: the merger then leaves it alone.

- **A new version is pushed.** GitHub keeps auto-merge on for a new commit from someone who can write, and merges once the required checks pass on it. The gate judges the new commit again, so an earlier pass never counts for it. The merger, started when the pull request workflow finishes for the new version, takes it off auto-merge until the new version's own review has passed, then sets it again (with `ordinary`, only if the new version is judged ordinary). The pull request workflow usually finishes long before a review of the new version can pass, but that is not a guarantee: a version that passed its review before the merger saw it would merge.
- **A finding is recorded.** The gate's status fails, so GitHub will not merge it; the merger also takes it off on its next run.
- **The setting is lowered** (to `nothing`, or to `ordinary` for a high-risk change): taken off on its next run, at the latest at the next daily sweep. To take it off at once, run the merger by hand.
- **The gate's status stops being required.** Taken off on its next run. Until then GitHub may merge it as soon as its other requirements are met: remove auto-merge from open pull requests yourself before you remove that rule.
- **Somebody else switched auto-merge on**: a person, or the builder for its own lessons edit. With no comment of the merger's saying it asked, it is theirs, and the merger leaves it as it is, at every setting.
- **The merger's workflow is deleted.** What it set stays set, and GitHub merges it when its checks pass. Take its pull requests off auto-merge first (each has its comment), or set `merge_by_itself: nothing` and let it run once.

Its comments count only from the workflow account, which no person can write as. A workflow that somebody who can write puts on the default branch could write as that account: such a comment could make the merger take somebody's own auto-merge off, and never make it keep or set one it would not set now.

Every failure counts as not set:

- A pull request set for another version is taken off before anything else is asked.
- One set for this version whose gate cannot be read is taken off.
- Taking off is done with the workflow's own token, and with the builder's where GitHub will not, and counts only when GitHub's answer says so and the pull request, read again, is off auto-merge. Otherwise the run fails, and the next one tries again.
- When its first comment cannot be written, nothing is asked. When GitHub's answer to switching it on cannot be read and it is on, it is taken off in that run.
- A run whose taking off failed goes no further: it does not set anything new in that run (in either workflow, the setting step comes after, and does not run).
- One pull request that cannot be looked at never stops the others: the run looks at the rest, then fails.
- With the token address unreachable, the with-pass workflow has looked after what it set before it asks for a pass; the run then fails. From 0.120.6, a token address that refuses the pass with 403 (the owner has not switched the merger's pass on) or 429 (asked too often) is not a failure (from 0.122.0 those two alone): the run ends green, sets nothing new, and says "Nothing new is set to merge by itself this run: the merger's pass was not given (refused, status 403). What was set already has been looked after." Any other refusal (a mistyped address, a rejected token, a malformed request), an answer of the wrong form, or a server error still fails the run, in the merger's own words, so that a broken setup never looks like a pass that is merely off.

Not proven against GitHub: that the workflow's own token, with `pull-requests: write`, may switch auto-merge off. GitHub documents that people with write access may disable auto-merge, not which tokens may. Where it may not, the builder's token is used; with neither, the run fails, and says so.

## What each setting means for safety

- **`everything`** with an automatic reviewer whose pass counts for high-risk changes (`passes: [code, high]`) means a change can reach your default branch with no person at all: on the automatic reviewer's pass and your tests. That includes a change to the factory's own files, and one that weakens the factory. A reviewer talked round by a change's own text now reaches the default branch unattended. What limits that: the reviewer reads the change as text and runs nothing from it; its standard and rules come from the default branch; only an author who can write is ever merged by itself; findings always count; and your tests must pass. Then your release line decides what goes live; its release gate still holds a high-risk release for a person unless [unattended mode](UNATTENDED.md) is on.
- **`ordinary`** keeps a person for every high-risk change: they merge it themselves.
- **`nothing`** keeps a person for every merge.

How long a taking-off can wait: behind the run that is going on, which is stopped after 10 minutes at most, and at the latest until the next daily sweep when no other run comes. Meanwhile GitHub still merges only when every required check has passed on the pull request's present commit.

What protects a project at every level: changes are held (a pull request, the required gate status and test checks); the gate needs a review record for the exact head commit, from somebody who can write (the automatic reviewer's signed by its key); the review standard and the rules come from the default branch, so a pull request cannot change what judges it; findings always count; adding or changing unattended mode always needs a person.

## Who can now cause a merge

Anybody who can write to the repository could already merge a reviewed change themselves. What is new is that nobody has to press: a reviewed change from anybody who can write merges by itself, under the builder's account, at whatever time its checks pass. A change from a fork, or from an author who cannot write, is never asked for. The merger's own comments, and the builder's pull requests, are judged like any other.

Raising the setting is a change to `factory.yml`, which the gate always treats as high risk. With `passes: [code]` it needs a person's review; with `passes: [code, high]` the automatic reviewer's pass is enough. A sole maintainer can confirm such a change that a tool wrote for them: see [the review standard](REVIEW_STANDARD.md#who-reviews).

## Hosting a token address for the merger

`starter/factory-merger-with-pass.yml` asks a token address for the builder's account, as the builder with a pass does ([the builder](BUILDER.md#a-token-from-a-token-address)). Before a host hands it anything, it checks, from GitHub's identity token alone:

- the calling workflow (`workflow_ref`) is the merger's starter file on the repository's default branch;
- the job's workflow (`job_workflow_ref`) is this project's `.github/workflows/merger-with-pass.yml`, at a release commit of it the host knows (`job_workflow_sha`);
- the event is `workflow_run`, `schedule` or `workflow_dispatch`, and the run is on the default branch.

A fork's pull request can start such a run (its pull request workflow finishing starts the merger), but that run is the default branch's own workflow and Open Factory Floor's own commit: nothing of the fork runs, and the merger never sets a fork's pull request.

## Asking for updates

From v0.123.0, `merger-with-pass.yml` takes one more input, `update_address`, which is optional and empty in the starter. Somebody who hosts a factory for you may give you one, as they give you a token address. When it is written in your workflow file, the scheduled sweep (daily in the starter) does one more thing, last, after the merger's own work: it sends the job's GitHub identity token to that address (its audience is the address itself) and asks whether an update of your factory's own files is waiting. `factory/update_ask.py` does it.

- **Only where every change merges by itself.** It first reads `factory.yml` on the default branch with the workflow's own token, and asks only when it says `merge_by_itself: everything`. A file that cannot be read asks nothing.
- **It rides the sweep you already have.** No schedule, job or run is added for it: it asks once per scheduled sweep, however often that is.
- **It is handed nothing.** If an update is waiting, the address itself opens it in your repository as an ordinary pull request. Your own review and tests judge it, and it merges, or waits for you, by your own rules (`merge_by_itself` and the branch's required checks). The workflow never writes anything for it.
- **It never fails the run.** The step runs only in the scheduled sweep, only where the address is written, with `continue-on-error` and a two-minute limit, and the command itself always exits 0. A refusal, no answer, or an answer of any other form is "nothing to do", and nothing is printed. Only exactly `{"update": "opened"}` prints one line saying an update is open.
- **Before a host does anything for it**, it checks GitHub's identity token as for the merger's token address (above), and in addition that the event is `schedule`. What a host may then do in your repository is for the host to say: an update changes your factory's workflows, so the host's own token for it needs to be able to write workflows. Leave `update_address` empty to never ask.

## Lessons that merge when clean

`lessons.merge_when_clean` ([learning from send-backs](LEARNING_FROM_SEND_BACKS.md)) is a rule of the gate: the factory's own lessons edit counts as reviewed in one exact case. The builder then asks auto-merge for that one pull request itself, as it always has. The merger leaves it alone at every setting: it carries no comment of the merger's. With `merge_by_itself: nothing`, or none, a clean lessons edit still merges by itself, as before.
