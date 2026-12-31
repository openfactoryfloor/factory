# Documents: policies, articles and other work that is not code

The line does not care whether a change is code. Policies, articles and guides kept as files in a repository can go down it like code: tested, reviewed, released by your rules, watched, and recorded. This page is for a project whose product is, or includes, documents.

It assumes stage 1 is set up ([setup guide](SETUP.md)), and for releasing, the release half ([setup guide: the release half](SETUP_RELEASE.md)).

## What each station does for a document

| Station | For a document |
|---|---|
| Your tests | Check its **form**: the details at the top are there, dates are real dates, required sections are present, links lead somewhere. The factory supplies no checker for this: you write a small script and run it like any other test |
| Independent review | Checks its **meaning**: what no script can, such as whether a policy says one clear thing, or whether an article's sources support it |
| Release gate | Decides which documents may be **published without a person**, and which wait for one |
| The watch | After publishing, keeps asking your own check whether **what was published is there and well**, as for any [release](WATCH.md) |

Do not be put off by the gate's words: a document outside every risk area is a "code change, not high risk" to it, because anything the review does not skip counts as code.

## The three things to set

### 1. Keep your documents reviewed

**This is the one that matters most.** The starter `factory.yml` reviews every change, Markdown too, so there is nothing to add. If your `factory.yml` skips Markdown (`skip_when_only: ["**/*.md"]`), as one made from an older starter does, nothing you publish as Markdown is reviewed. Take that line out. Or, to go on skipping other Markdown, list your document folders under `never_skip`:

```yaml
  - station: qa
    uses: independent-review
    standard: docs/REVIEW_STANDARD.md
    skip_when_only: ["**/*.md"]
    # Markdown, but these are the product here, so they are always reviewed.
    never_skip: ["**/AGENTS.md", "policies/**", "articles/**"]
```

A path under `never_skip` is judged as if the skip list did not name it ([the factory file](../spec/factory-file.md)). It needs v0.5.0 or later.

### 2. Tell the reviewer what your checks do not cover

[The review standard](REVIEW_STANDARD.md) already says that for prose the reviewer checks it says what is true. Add a short section saying what to look for beyond what your checker catches. The trial used:

- **A policy:** it says one clear thing; it does not contradict another policy; the owner it names could own it; a change of substance has a new version and approval date.
- **An article:** each statement about the outside world is supported by a listed source the reviewer has opened; the summary matches the text.

### 3. Optionally, make one kind of document wait for a person

Name the folder as a risk area, and have the line's gate hold high-risk changes:

```yaml
risk:
  - area: policies
    why: staff are held to a published policy; a mistake publishes a rule nobody approved
    paths: [policies/**]

lines:
  - id: pages
    feeds: [sitegen/**, data/**, policies/**, articles/**]
    # workflow, watch and the rest as in the release half's setup guide
    stations:
      - gate:
          unattended: true
          hold_when:
            - risk: high
```

A policy then waits for a person to start its release; an article releases by itself. **The risk area works only if the review does not skip the folder**: a skipped path is never high risk. And `feeds` must list every folder the line publishes ([the release gate](RELEASE_GATE.md#what-to-know)).

## What was run

On 6 December 2026, on Open Factory Floor v0.92.4, a trial project that publishes a small website through a release gate, with a watch afterwards, was set up as above. Its documents were Markdown files with a few details at the top: a policy's title, owner, version, approved date and review-by date; an article's title, author, date and summary. Its own checker looked at those details, the dates, the required sections and their order, links, leftover placeholders, and for an article a Sources section, length limits and a house-style list of phrases and misspellings.

| Change | What happened |
|---|---|
| A good policy | Tests passed. The gate said "No independent review recorded … (high risk: policies)" until a reviewer passed it. After merging, the release gate held it for a person, with the one reason "high risk: policies"; the public page kept the old version until a person started the release. Then it was published and the watch began |
| A bad policy (no owner, review date before approval, sections missing and out of order, a link to nothing, a placeholder) | The tests failed with nine plain messages. It could not merge |
| A good article | Tests passed. The gate called it "code change, not high risk". The reviewer opened the source, checked every date and passed it. After merging it was released without a person, and the watch began |
| A bad article (no sources, title too long, two house-style phrases, a misspelling, an insecure link, a link to nothing) | The tests failed with eight plain messages. It could not merge |

## What it does not do

- **It does not check your documents.** The tests station catches exactly what your own checker checks. The trial's did not catch a review date that had already passed, or a banned phrase wrapped in emphasis.
- **The automatic reviewer was not tried on documents.** The trial's reviews were done by fresh agents started by hand, and posted from the author's login. A review record is a process control, not proof that a review happened ([review standard](REVIEW_STANDARD.md#what-this-is-and-is-not)).
- **Undoing a bad document release was not tried.**
- **This project's own sites are only a partial case.** Both are built from this repository, and the tests build them and stop at a link that leads nowhere: to a guide that is not there, to a heading a guide does not have, to a file that is not in the repository, or between pages of the sites (links to other sites are not followed). A change to the sites' pages or code is reviewed, and so is a change only to a guide's text: this repository's own `skip_when_only` names no Markdown. Each site is published when a change merges, with no release gate and no watch ([the two sites](SITES.md)).
- **It fits badly** where the work is not kept as files in the repository (video, designs held in a design tool); where a release cannot be undone (a sent email, a print run: the watch can raise the alarm, not take it back); and where nothing can be checked automatically (the review and the record still help, but the tests station has nothing to do).

Other work with the same shape has **not been tried**: instructions and prompts for AI agents, data and recurring reports, translations, training material, product catalogues and price lists.
