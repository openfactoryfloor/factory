# Using Open Factory Floor with T3 Code

Write with whatever tool you like: the factory makes sure it is good.

[T3 Code](https://github.com/pingdotgg/t3code) is an open-source app for working with coding agents on your own machine. A change written with it reaches your repository as an ordinary pull request. The factory reviews it, as it does any other change, and, where the project is set to [merge by itself](MERGING.md), merges it once the review and the checks pass. Nothing has to be set up in T3 Code.

## The one thing to do

Have the factory's paragraph for agents in your project's `AGENTS.md`. Setting up through the hosted service adds it for you. Setting up by hand, paste it in, as [step 7 of the setup guide](SETUP.md#step-7-arrange-the-reviewer-and-tell-the-agents-that-work-here) says:

```markdown
<!-- open-factory-floor:agents:begin -->
## Open Factory Floor

This project uses Open Factory Floor. After you open a pull request, wait for the factory's review: it is posted on the pull request as a comment. If the review sends the change back, fix what it says and push again; the new version is reviewed again. Do not merge the pull request yourself unless you are asked to. Where the project is set to merge by itself, it merges once the review and the checks have passed.
<!-- open-factory-floor:agents:end -->
```

Keep the two marker lines: they let the block be found and replaced later, never written twice. A project that keeps its agents' notes in `CLAUDE.md`, or in another file its agents read, can paste the same block there.

## What you then see

- The agent opens the pull request, then waits for the factory's review.
- It reads the review when it is posted. If the review sends the change back, it fixes what the review says and pushes again.
- The factory reviews the new version. Once the review and the checks pass, a person merges it, or, where the project is set to merge by itself, it merges by itself.

Without the paragraph, the agent stops once it has opened the pull request, and offers to merge it itself.

## What was tried

This was tried in December 2026 with T3 Code's desktop app, with Claude as the agent: a change was opened, sent back by the review, fixed and pushed by the agent, reviewed again and merged by the factory.

Open Factory Floor is not affiliated with T3 Code.
