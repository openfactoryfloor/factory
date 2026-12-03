# The hopper review

A model reads what is waiting in your [hoppers](HOPPERS.md) and leaves a suggestion on each item: how big the job looks, whether it is ready to build, what it overlaps with, and where it would come in a suggested order.

**It advises.** It starts no work, moves no item, sets no label, and overrules no rule. What may start without a person is decided by [each hopper's rule](HOPPERS.md#each-hoppers-rule), whatever a review says.

## What it leaves

One comment on each waiting item, replaced by the next review:

> **Hopper review** (2026-11-29). A model's suggestion: it starts nothing and decides nothing.
>
> - Size: small (how sure: high)
> - Ready to build: no. To answer first: `Should negative distances be refused or converted?`
> - Overlaps with: #45
> - Suggested place: 2 of 3 in `bugs`
> - Note: `A quick fix once the question is answered.`

- **Size** is small (an hour or two), medium (a day or two) or large (more, or it should be split up). The model sees the item, the README and the names of the project's files. It does not read the code, which is why it also says how sure it is.
- **Suggested place** is the item's position in its own hopper, in the order the model would do them.
- The two sentences in code spans are the model's own words, shown as plain text.

## Setting it up

1. Name your hoppers in `factory.yml` ([how](HOPPERS.md#naming-them)).
2. Copy `starter/factory-hopper-review.yml` to `.github/workflows/factory-hopper-review.yml` and replace `COMMIT`, in both places, with the commit id of the Open Factory Floor version you use (0.24.0 or later).
3. It needs one repository secret for the model, the same one the [automatic reviewer](AUTOMATIC_REVIEWER.md) uses: `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`.

The starter runs it on Monday mornings and whenever you start it by hand (Actions, "factory-hopper-review", "Run workflow").

## What to know

- **Cost.** One model call each time it runs, however many items are waiting. With nothing waiting it asks nothing.
- **At most 30 items** are read in one review, the oldest first, and the first 1,500 characters of each.
- **An item in the bin is not reviewed.** It is waiting for a person already.
- **Anybody can open an issue, and its words reach the model.** They are given as material to judge, to a model that has no tools and can only fill in a form. The worst a hostile item can do is earn itself a flattering suggestion, which starts nothing.
- **It writes comments on issues and nothing else.** The job that asks the model can only read; the job that comments never holds the model's credential.
- A reply the factory cannot use is a warning on the run, and no comment is written.
