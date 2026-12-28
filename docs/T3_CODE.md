# Using Open Factory Floor with T3 Code

Write with whatever tool you like: the factory reviews every change its rules send for review, before it merges.

A change written with [T3 Code](https://github.com/pingdotgg/t3code) reaches your repository as an ordinary pull request. The factory reviews it as it does any other change and, where the project is set to [merge by itself](MERGING.md), merges it once the review and the checks pass, unless it is a change a person must merge. Nothing has to be set up in T3 Code for the factory.

## The one thing to do

Have the factory's paragraph for agents in your project's `AGENTS.md`. Setting up through the hosted service adds it for you. Setting up by hand, paste it in, as [step 7 of the setup guide](SETUP.md#step-7-arrange-the-reviewer-and-tell-the-agents-that-work-here) says:

```markdown
<!-- open-factory-floor:agents:begin -->
## Open Factory Floor

This project uses Open Factory Floor. After you open a pull request, wait for the factory's review, which is posted on the pull request as a comment; a change the rules need no review for passes its checks without one. If the review sends the change back, fix what it says and push again; the new version is reviewed again. Do not merge the pull request yourself unless you are asked to. Where the project is set to merge by itself, the factory merges it once the review and the checks have passed, unless it is a change a person must merge.
<!-- open-factory-floor:agents:end -->
```

Keep the two marker lines: they let the block be found and replaced later, never written twice. Do not change what is between the marker lines; write your own notes outside them. Claude Code's own documentation ([Claude Code memory: AGENTS.md](https://code.claude.com/docs/en/memory)) says it reads `AGENTS.md` by itself only when the project has no `CLAUDE.md`; a project that has a `CLAUDE.md` should add the line `@AGENTS.md` to it, so that Claude reads the note too.

## What you then see

- The agent opens the pull request, then waits for the factory's review.
- It reads the review when it is posted. If the review sends the change back, it fixes what the review says and pushes again.
- The factory reviews the new version. Once the review and the checks pass, a person merges it, or, where the project is set to merge by itself, the factory does, unless it is a change a person must merge.

## What was tried

This was tried in December 2026 with T3 Code's desktop app, with Claude as the agent, on a project set to merge by itself: a change was opened, sent back by the review, fixed and pushed by the agent, reviewed again and merged by the factory. Without the paragraph, that agent stopped once it had opened the pull request, and offered to merge it itself.

Open Factory Floor is not affiliated with T3 Code.
