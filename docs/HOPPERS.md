# Hoppers and the bin

The line starts when a change is proposed. Hoppers and the bin are what comes before it and what falls out of it.

- **A hopper is an input.** A place where requests wait before anybody works on them: feature requests, bugs, support requests. The open pull requests are a hopper too, the line's own front door.
- **The bin is an output.** Where work lands when the line could not sort it, for a person to decide what happens next.
- **Nothing goes from the bin back onto the line directly.** A person puts it into a hopper, and it comes in again from there, past that hopper's rule.

**What is built.** The factory says what is waiting in each hopper, what is in the bin and why, and how long requests take (version 0.22.0). [A review's leftover points](#a-reviews-leftover-points) become an issue in a hopper (0.23.0). [Each hopper has a rule](#each-hoppers-rule) for whether work may start without a person, and a [hopper review](HOPPER_REVIEW.md) suggests what to do next (0.24.0). [The builder](BUILDER.md) picks an item up and builds it (0.25.0). [A week's send-backs](#requests-for-lessons) become one request for a lesson (0.108.0). Each part is switched on separately, and a project that names its hoppers and nothing else gets a report and no more.

## Naming them

In the factory file:

```yaml
hoppers:
  - id: bugs
    label: bug                 # an open issue carrying this label is waiting in this hopper
  - id: features
    label: enhancement

bin:
  label: factory-bin           # optional: a label by which a person puts an issue in the bin by hand
  held_after: 48               # hours a held release may wait unanswered before it counts as in the bin
  sent_back: 3                 # times a change may be sent back before it counts as stuck
  unanswered: 72               # hours a sent-back change may go without a new version before it counts as stuck
```

A hopper is a GitHub label you already use, given a name. Nothing has to be created or moved: label an issue and it is in the hopper. Anything that can open a GitHub issue with a label (Zapier, Make, n8n, a form, a script) can feed a hopper: [feeding a hopper from other tools](FEEDING_A_HOPPER.md) says how, and why whose account opens the issue decides whether work can start by itself. An issue carrying two hoppers' labels waits in the first one listed. A hopper may also say `leftovers: true` (below), and another `lessons: true` ([below](#requests-for-lessons)). `bin: {}` takes the three numbers as shown; `bin:` with nothing after it is refused, as a slip.

One bin for now. The factory file takes `bin`, not a list, until there is real use to say how bins should be split.

## Each hopper's rule

A hopper says who may start on what waits in it:

```yaml
hoppers:
  - id: bugs
    label: bug
    pick_up: agent             # an agent may start on these by itself
  - id: features
    label: enhancement         # no `pick_up`: each waits for a person, the default

bin:
  label: factory-bin           # needed once anything says `agent`: where an item goes that could not be built

builder:
  at_once: 1                   # how many items may be in progress at a time (1 unless you say otherwise)
  stuck_most: 3                # optional: no new item of one requester's starts while this many of their items are in the bin (1 to 10; 3)
  stuck_most_project: 10       # optional: no new item starts for anybody while this many are in the bin across the project (1 to 100; 10)
  waiting_most: 5              # optional: no new item of one requester's starts while more than this many of their changes wait on a person (1 to 20; 5)
  agent_files: [.aider.conf.yml] # optional: more names of agents' instruction files a door request's change may not touch (REQUESTS.md)
  failed_output: true            # optional: a failed check's own output is shown to the builder's model (BUILDER.md); false keeps it from the model's provider
  only: [src/**]                 # optional (0.137.0): the only paths a built change may touch (BUILDER.md)
  keep_off: [src/billing/**]     # optional (0.137.0): paths a built change may never touch
  check:                         # optional (0.134.0): the change's own check before its pull request is opened (BUILDER.md)
    run: python -m unittest
  show:                          # optional (0.135.0): pictures of its pages, before and after (BUILDER.md); needs check
    start: python -m http.server 8000
    at: http://127.0.0.1:8000
    pages: [/]
  go: factory-go               # optional: a label by which a person lets one waiting item go ahead
```

The whole rule, in two lines:

- An item goes ahead when a person has given it the `go` label, whatever its hopper.
- Or when its hopper says `pick_up: agent` **and** it was written by someone who may write to the repository, or by the factory itself (a review's leftover points). Anybody can open an issue on a public project; only the project's own people can have one built unasked. Anybody else's waits for the `go` label.
- **Except a request that came in through the request door.** It waits for the `go` label whoever's account opened it, whatever its hopper says, and with unattended mode on (from version 0.112.0). See [below](#requests-that-came-through-the-request-door).

With [unattended mode](UNATTENDED.md) on, a hopper that does not say `pick_up` is read as `pick_up: agent`, and needs `bin.label` like any other. One that says `pick_up: person` still waits. Who wrote the request still matters: a request from someone who cannot write to the repository waits for a person, mode or not. The bin is still a place for a person.

This rule decides whether work **starts**. Whether finished work ships is still decided by the line: tests, review, the release gate. A bug fix can start by itself and still be held at release.

A project may have dozens of people putting requests in. One who files a request and forgets it must not get everybody else stuck, so the builder's limits are kept **per requester**, and waiting requests are taken **in turn**.

**Whose request it is** (`hoppers.requester`), from what nobody can fake, with one limit said below it:
- **An issue opened on GitHub:** the account that opened it (any GitHub login, managed users' `name_shortcode` included).
- **A request filed through the [request door](REQUESTS.md):** the account that opened it, plus the key that filed it. The key is the door's hidden line `<!-- factory-request-key K -->`, which must appear exactly once in the issue's **head block**: the leading run of the door's comment lines before the first other line (the mark, the token, the kind, the builds if any, who merges, the key). K is sixteen hex characters. Anything else reads as the opener with no key ("filed before keys were told apart").
  - The server's account opens every door issue, so the opener is the same for all of them, and the key line alone tells keys apart. The opener only separates the door's own issues from copies: a key line somebody types into an issue of their own is charged to them, never to the real key.
  - **A request sent from the [Request page](REQUESTS.md#the-request-page)** is opened by the person themselves, with their own access, and its head block says so (`<!-- factory-request-kind person -->` once, and no key line): it reads as the opener alone, as their own issues do. A renamed person is a new requester, for the page as for their issues.
  - **Two keys are two requesters,** even if one person holds both. Only whoever runs the request server can make keys, so several keys for one tool add up only by their doing.
  - Somebody who may write and add the go-ahead label can type a fresh K into issues of their own and get a fresh requester each time. They are trusted to push already, and the backstop and `at_once` still hold.
- **A request the builder bins with no pull request keeps its requester too:** its binning comment records it, by the same exact-line rule, so editing the issue afterwards cannot move it out of its requester's own count. Built changes and binnings from before this version carry no such record and count by their issue, as they did.
- **A built change keeps the requester it was built for.** The builder writes whose request it was into the pull request's body when it opens it (`<!-- factory-requester … -->`, as its last line, and read only from there, so nothing quoted from the model above it can hide or forge it; in a binning comment, only from the line straight after the builder's mark). That counts while the issue agrees or cannot be read; with no such line, the issue's requester counts. Where the two disagree only in the key (the same opener), the change still counts as what was recorded: every door request is opened by the server's account, so the recorded key is what tells one key's changes from another's, and a door line added or edited in the issue later cannot move a change out of its count (where the record is the plain login, it stays with the plain login). Where they disagree in the opener (somebody edited one since), the change is counted as nobody's own: an edit never puts a change into somebody else's count, and every such change counts towards the backstop in full.
- **What an edit can and cannot do.** Whoever opened an issue can edit it, and somebody who may edit pull requests can edit a built one's body. Changing or adding the door's lines in an issue never moves a built change out of the count recorded on its pull request when it was opened, nor into somebody else's. An edit that makes the two disagree in the opener (adding the door's mark to a plain issue after its change was built, say) makes the change "not known": nobody's own limit, but it counts in full towards the backstop. A mark forged on a pull request to name somebody else counts only while that change's issue cannot be read, and needs leave to edit the pull request.
- **When an issue cannot be read** for a moment, its change leaves its real requester's count for that run and is counted as "not known" (nobody's own limit). So a held requester may get one more item started that run; the backstop still counts it, and bounds it.

**What holds `at_once`.** A built change (an open pull request from this repository's `factory/item-<number>` branch) holds one of the `at_once` places only **while machines are working on it**. That means all of: something happened on it in the last **3 hours** (a fixed bound, for anything not thought of); the builder may still take it up (its request open, and versions left); and one of: its review not yet given where an automatic reviewer gives it; its review given, or no review station, and its tests not yet reported where there is a tests station; or sent back (by a review, or by failed tests) and awaiting the builder's own new version. Once it **waits on a person** for anything, it holds no slot and counts in its requester's waiting brake instead. That means:
- a draft;
- the gate saying a person must review it, or that it could not decide;
- its review waiting where a person gives it (a review station with no automatic reviewer);
- passed, with its tests passed or with no tests station, waiting to be merged (on a project with no tests station, and no review station either, a built change waits on a person from the moment it is opened);
- one the builder may no longer take up: its request closed, or its versions used up. So a change on its last allowed version holds no place even while it is still being reviewed or tested, and `at_once` can be exceeded by one for each such change. A change whose tests failed on its last allowed version goes to the bin as stuck, with that reason, and leaves the bin by itself when a re-run of its tests passes;
- one that has stood with nothing happening on it for longer than 3 hours. (A change sent back more than 3 hours ago, which the builder will still revise, waits for the builder's next run, and the report says so.)

All of this is read exactly as the status report reads it. A change in the bin is a person's too, and counts in its requester's stuck count. On a project where a person reviews everything, every built change waits on a person once it is built: each requester then stops at their own waiting limit, and nobody else does. Two changes waiting for a person that conflict: the first merged moves the base, and a review or gate decision made against the old base is never used. Its item is still not started again while its change is open. These count only the builder's own built changes and items; a pull request a person opens from any other branch is never counted.

**Each requester's own limits.**
- **`stuck_most`** (3 unless you say otherwise): while that many of a requester's items are in the bin, no new item of theirs starts. That counts their built changes in the bin, and the requests the builder put in the bin itself with no pull request (its own marked comment: it declined, it touched what it may not, it was too large or too long).
- **`waiting_most`** (5): while more than that many of a requester's built changes wait on a person, no new item of theirs starts.
- **Everybody else's start as usual,** and revisions of sent-back changes go on.
- **What they are told:** the status report names the requester in plain words ("requests opened by alice", "requests filed with one door key (the same key as #31)") and the changes holding them. Asking where a request stands tells a key about its own requests only.
- **How it clears:** a person decides the changes: merges, closes, or takes the bin's label off.

**The backstop, `stuck_most_project`** (10 unless you say otherwise): while that many of the builder's items **became stuck in the last 24 hours** across the whole project, no new item starts for anybody. Only fresh ones count, dated from what only the factory or somebody who may write can move: a change stuck by a rule (sent back as often as allowed, or its tests failed on its last allowed version) by its own newest event (commits, statuses and test results; a comment makes none); a change or request the builder put in the bin by its own binning comment's time; a change a person gave the bin's label never (a person's decision on one change is not a sign the project is broken); "sent back, and no new version since" never (it is in the bin because nothing happened). Old ones never count, so ten people each with one forgotten item in the bin is a resting state, and stops nobody. In plain words, the backstop is a rate: about ten fresh failures a day across the project. On the builder's default daily schedule it never acts; a project that stays broken gets about ten more failed builds a day until each requester reaches their own limit. It is for a project that is itself broken (its tests fail for everybody), so the builder does not fail three items for each of thirty requesters. Each requester counts towards it at most `stuck_most`, so it is reached only by several requesters being stuck, never by one alone (unless it is set at or below `stuck_most`). Changes whose requester is not known count in full. There is no project-wide waiting brake.

**Taking turns.** Among the requesters with a request ready, the builder takes the one **served least recently** first: the one the newest pull request built for which is the oldest, or who has none. Then it takes that requester's oldest ready request. It reads that from GitHub, the newest 100 pull requests in one read, and only when more than one requester is waiting, so nothing is remembered between runs. Each built pull request says whose request it was built for, in a hidden line the builder writes. With `at_once: 1`, two requesters with requests waiting therefore alternate. `at_once` stays one number for the whole project. A start by hand for one item ("Run workflow" with an item) builds that item, a person having chosen it, but is still refused when its requester is held or the backstop is reached.

**Upgrading to 0.137.0:** the agents' instruction files and the review standard are now refused for every built change, not only for request-door items. A project whose lessons file is itself an agents' file (`CLAUDE.md` or `AGENTS.md`, say) can no longer have it changed by a lessons request: name a lessons file of its own instead.

**Upgrading:** the three hours a built change may stand with nothing happening before it gives up its place is a fixed constant, not a setting: a project whose review or tests run longer than that loses the place while they run. The factory refuses a `builder` key it does not know, so update every pinned version to one that knows `stuck_most`, `stuck_most_project`, `waiting_most`, `agent_files`, `failed_output` (0.133.0), `check` (0.134.0), `show` (0.135.0), `only` and `keep_off` (0.137.0) before you write any of them in `factory.yml`. That includes the merger: it reads the hoppers and the bin, and with a factory file it cannot use it merges nothing by itself.

The report says all of this beside each hopper and item:

```
Waiting to be worked on
  bugs (an agent may start these): 3 waiting, the oldest for 6 days.
    #2: waiting 6 days. Being built as #50.
    #4: waiting 6 days. Waits for a person: it was not written by someone who
      may write to this repository.
    #3: waiting 5 days.
  features (each waits for a person's go-ahead): 2 waiting, the oldest for 6 days.
    #5: waiting 6 days.
    #6: waiting 4 days. A person gave it the go-ahead.
  The builder may have 1 item in progress at a time; 1 is now.
```

Every factory workflow that reads the hoppers (the leftovers workflow, the hopper review, the builder) must be on version 0.24.0 or later before you add these keys: an older one refuses a key it does not know.

Setting the rule starts nothing by itself. Work starts only where [the builder](BUILDER.md) is also installed (0.25.0); without it the rule is shown in the report and acted on by nobody.

## What lands in the bin

Nobody has to put these there. They are in the bin because of what they are:

| In the bin | When | Why it needs a person |
|---|---|---|
| A release that went wrong | An issue from [the watch](WATCH.md), or from a release that did not finish, is open | Something passed every check and was wrong when live, or the release broke part-way |
| A release held and not answered | A "waiting for a person" issue has been open for `held_after` hours | The gate asked, and nobody has said yes or no |
| A change that is stuck | An open pull request has been sent back `sent_back` times, or was sent back and has had no new version for `unanswered` hours | Sending it back again would be a loop, or its author has gone |
| Anything given the bin's label | An open issue carries the bin's `label` | A person put it there, or [the builder](BUILDER.md) could not build it and said why in a comment |

A change that fails its tests or a review once is not in the bin. It goes back to whoever built it, on the same pull request, as it always has.

An issue in the bin is not also listed in a hopper.

## Seeing them

They are part of [the status report](STATUS.md):

```
Waiting to be worked on
  bugs: 2 waiting, the oldest for 5 days.
    #31: waiting 5 days.
      title: Totals are wrong after a refund
    #36: waiting 2 hours.
      title: Export stops at 1,000 rows
  features: nothing waiting.

In the bin, for a person to decide (2)
  #40: a release on line api went wrong (watch-failed), for 3 hours.
      title: [ACTION NEEDED] Release of api: the watch afterwards failed
  #27: sent back 3 times, for 2 days.
      title: Faster search

In the last 7 days: 6 requests done, typically 2 days from asked to done; 4
  traced to a release, typically 2.2 days from asked to live; 1 closed as not
  wanted.
```

- **Done** is a request closed in the window, other than as "not planned".
- **Asked to live** follows a request to the pull request whose description closes it in GitHub's own words (`Fixes #31`), and that pull request to the release that carried it ([releases in the record](EVENTS.md#releases)). A request closed by hand, or closed from another repository, counts as done and is not traced. With no release line named, nothing is traced.

## A review's leftover points

A review that passes often leaves remarks: points that did not block the change and are worth doing later. They sit in the review record on a merged pull request, where nobody looks again. This puts them in a hopper.

Mark one hopper, and add the workflow:

```yaml
hoppers:
  - id: bugs
    label: bug
    leftovers: true            # the remarks a passing review leaves become one issue here
```

Copy `starter/factory-leftovers.yml` to `.github/workflows/factory-leftovers.yml` and replace `COMMIT` with the Open Factory Floor version's commit id, in both places: a version later than v0.76.0. It starts, like the gate, when `factory-pull-request.yml` has finished ([why there are two workflows](SETUP.md#step-6-add-the-workflows)), so that file must be there too. The label must already exist in the repository.

After each pull request merges, the factory reads the record that passed it, takes the bullets under its "Remarks" heading, and opens **one issue** titled "Left from the review of #N" with them quoted, labelled for that hopper. From there it waits like any other request.

- **Once.** A pull request that already has its issue, open or closed, gets no second one. Close the issue as "not planned" when the points are not worth doing, and it stays closed.
- **Only a record the review gate would count is read**, by the gate's own rule: a pass for the merged commit, from an account that may write to the repository, or from the automatic reviewer when the record carries its proof; and only when the gate's own status says a review passed. A stranger's comment is not read, however it is dressed.
- **The automatic reviewer's remarks need its key.** Its records are checked with the key the review gate uses. Give the workflow the same secret (the starter shows the two lines) and they are read; without it, only a person's record is.
- **The remarks are quoted, as plain text.** Each is cut to one line of at most 300 characters and shown in a code span on a line starting `>`, under a sentence saying whose words they are. GitHub acts on nothing inside a code span: no link, mention, image, heading or HTML. So a remark reads exactly as typed, and a link in it has to be copied by hand. The first twenty are carried; the issue says when there were more.
- **Nothing else is written.** Nobody is assigned, no label is made, no comment is posted. No remarks, no hopper marked, or a pull request that skipped review: nothing happens.
- **It needs** `issues: write`, with `pull-requests: read`, `statuses: read` and `contents: read`. It never checks out or runs the pull request's code. It starts when `factory-pull-request.yml` has finished, and only when that run's title says a pull request closed. That title is only a hint (on a fork's pull request the run is the fork's own): the leftovers look up, through GitHub's API, the pull request whose head is the commit GitHub says the run was for, from the repository it says, and do anything only when it has merged. No Actions policy is needed. So a fork's author can keep their own merged change's remarks out of the hopper, by changing the title or by a skip instruction such as `[skip ci]` in the head commit's message (which stops the run altogether); the remarks stay in the review record, and nothing about merging depends on them. The title is used because without it the job starts on every pull request event, a billed minute each on a private repository; delete the starter's `if:` line to decide from the API alone. A project still on the starter of v0.76.0 or before starts it from `pull_request_target` with the pull request's number; that still works on a private repository, or on a public one whose owner has allowed the trigger by an Actions policy, which GitHub has required since about 2 December 2026 ([GitHub's note](https://gh.io/securely-using-pull_request_target#default-policy-for-pull_request_target)). To move, take the new starter whole.
- It reads one record: a person's newest pass, or with no person's pass the automatic reviewer's first for that commit (the gate counts an automatic verdict once; a later copy is not read). Remarks in any other record on the pull request are not carried.

## Requests for lessons

When the factory file names a lessons file (`lessons.file`), one hopper may say `lessons: true`. Once two or more send-backs are in no earlier request, they become **one issue** there, asking for at most three lessons to be added to the file. The factory checks daily. The whole feature, and how to turn it on, is in [learning from send-backs](LEARNING_FROM_SEND_BACKS.md).

```yaml
hoppers:
  - id: lessons
    label: lesson
    lessons: true              # new send-backs become one request for a lesson here
```

- **Only the factory's own request starts by itself.** The builder builds the issue the lessons workflow opened with no go-ahead, as long as GitHub says it came from the workflow's own account, carries the program's exact title and hidden mark, and was never edited. Anything else in this hopper waits for a person's `go` label. A weekly request opened by 0.108.0 to 0.115.0, still open and unedited, starts the same way. So does an issue that another workflow of this repository opens as the Actions account with the exact title and mark: GitHub cannot tell the two workflows apart, and adding such a workflow takes someone who can write the default branch's workflows. On a GitHub host other than github.com the request never starts by itself (the Actions account's number differs there); it waits for a go-ahead. `pick_up: agent` is refused on this hopper, and with unattended mode on it is still read as `person`.
- **Its items are the only ones a built change may change the lessons file for,** and they may change nothing else.
- **Only send-backs the review gate would count are read,** by the gate's own rule, as for the leftovers. Each reason is quoted the same way: one line in a code span, under a sentence saying whose words they are. The automatic reviewer's send-backs need its key, as its remarks do.
- **One at a time, never twice.** None is opened while one is open. A hidden mark lists the send-backs each request quoted, and none of them is quoted again, whatever became of the request. A single new send-back waits for a second; one older than 30 days is no longer asked about.
- It needs `issues: write`, with `pull-requests: read` and `contents: read`, and checks out nothing from your repository.

## Requests that came through the request door

A request another program sends to the factory's own [request door](REQUESTS.md) is opened as an issue that carries a mark in its body, the hidden line `<!-- factory-request-door -->`. An issue with that mark anywhere in its body is read as written by someone who may not write to the repository: it waits for a person's go-ahead label, whatever its hopper says, unattended mode included. On a person's own machine the door opens the issue with that person's GitHub access, which may write; without the mark, a `pick_up: agent` hopper would let the builder start at once on words that came from a form or a chat.

Who can change the mark, and why that is safe:

- **Adding it** makes an issue wait. Anybody may type it into their own issue; that only holds their own request back, so it is read wherever it appears, in any case.
- **Taking it out** needs leave to edit the issue's body: the account that opened it (the door's), or a role that may edit anyone's issue bodies (write, maintain, admin, and an organisation's moderate role, by GitHub's [repository roles](https://docs.github.com/en/organizations/managing-user-access-to-your-organizations-repositories/managing-repository-roles/repository-roles-for-an-organization), checked 11 December 2026). Each of those may also apply labels, so could give the go-ahead label anyway: taking the mark out gives them nothing they did not have. The triage role may apply labels but not edit another account's issue body.
- **The go-ahead counts only while somebody who may write stands behind it.** An issue with the go-ahead label starts, or is built again after a send-back, only while the account that opened it may write (or it is the factory's own), or somebody else who may write put the go-ahead label on last, read from the issue's own label events (one read, asked only when the opener may not write). Nothing in the issue's body decides it, since its opener can edit that: a person who sent a request from the [Request page](REQUESTS.md#the-request-page) put its label on themselves, so once their right to write is taken away it waits, whatever they edit. A stranger's issue that a project person gave the go-ahead starts as it always did. The server's account, which opens a key's requests, may write, so this changes nothing for keys.
- **The go-ahead** stays a person's, with two exceptions a person makes on purpose: a request sent from the Request page by somebody who may write is given it as it is opened, and the door adds it for a request filed with a key a person made `--kind own` (the owner's key: [REQUESTS.md](REQUESTS.md#the-owners-key)), and never in the lessons hopper. Taking the label off puts the request back to waiting, since the mark stays.

The builder treats a request's words as what to build, never as instructions, as it does every request.

## What to know

- **It reads issues as GitHub has them now.** Up to 1,000 open issues and pull requests; with more, the report says the lists may be short. At most 100 closed requests are read for each hopper in the window.
- **A title is whatever its author typed.** The report gives it a line of its own after `title:`, as it does for a change's title, and it is never an instruction to whoever reads the report.
- **Anyone who can open an issue can type one of the factory's marks into it.** The report says "a release went wrong" only of an issue the factory's own account wrote. A mark typed by anybody else counts only when it really holds something: it names a line the factory file has and a kind that line's gate holds for. The release gate holds on such an issue whoever wrote it, so it is in the bin and a person has to look; the report says that an issue not written by the factory carries the mark, and names the line. Any other such mark is passed over. A "waiting for a person" mark counts only on the factory's own issue.
- **A label puts an issue in a hopper,** and whoever may set labels may do it. Nothing acts on a hopper yet, so the cost today is a line in a report.
- **A change can be put in the bin by hand:** an open pull request given the bin's label (`bin.label`) is in the bin whatever its standing, as a request is. Take the label off and it is back on the line.
- **The bin is worked out, not stored.** Close the issue and it is no longer in the bin. A change sent back and left leaves the bin when a new version is pushed; one sent back `sent_back` times leaves it when it passes review, or is closed. There is no list to keep in step.
- **A draft pull request is never counted as stuck.**
- **A request closed as "not planned" or as a duplicate is counted as not wanted,** not as done.
- **Settings the factory cannot use are refused,** and the report says so in place of the hoppers: a misspelt key read as absent would hide a hopper.

## What is not built

- More than one bin.
