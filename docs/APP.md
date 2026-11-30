# The factory app

See your factory: what it is, and what it is doing now. One command, on your own machine.

```
python3 -m factory.app --repo OWNER/REPO
```

Run it from a clone of the factory at the version you use, with its one dependency installed (as in step 2 of the [setup guide](SETUP.md)), signed in with `gh` (the GitHub command line). It starts a small web server that only this machine can reach, and opens the page in your browser. `--port` gives another port than 8787, and `--no-open` leaves the browser alone.

Without `--repo` it takes `GITHUB_REPOSITORY`, or the `origin` of the checkout it is started in. The project needs a `factory.yml` on its default branch.

## What you see

**The factory, drawn as a factory.** People know what one looks like, so the page shows one.

| On the floor | What it is |
|---|---|
| Funnels at the top left | The [hoppers](HOPPERS.md): where requests wait. Each holds its requests as outlined crates, with a count. A green valve opens by itself (an agent may start on these); an amber one waits for a person |
| The long belt | The front door every change passes. A change is a crate with its number on it (`#12`) |
| The two machines on the belt | The tests, then the review. Crates queue in front of the one they are waiting at |
| The lower belt, running the other way | Sent back: a change that failed its tests or its review goes round again to whoever built it |
| The platform at the end | Ready to merge |
| The skip under the belts | The [bin](HOPPERS.md): what is waiting for a person to decide |
| The belts below | One for each release line, with its stations as machines and its gate as a barrier. The arm is up when the line is flowing and down when a release is held. Held work queues at the barrier |
| The bay at the end of each line | What is live: the lamp is green when flowing, amber when held, red when stopped or undone |

A crate's colour says how it is doing: plain for on its way, amber for needs a person, red for sent back or failing, green for passed. The key under the drawing says so.

**Click anything** (a crate, a funnel, a machine, a gate, the bin, a bay) to see it in full: what it is, what is there, where a change stands and what its review said, with a link to it on GitHub.

**Play the history.** Press play once and the last week runs through by itself: crates ride the belts as the work did. A new change appears at the bench and rides to the tests; one that is sent back drops down the chute, rides the return belt round, comes up again at the bench and goes through once more; one that is accepted rides to the end of the belt, down the overhead belt to its line, and waits at the gate or goes through to the bay. Nothing jumps across the floor. Choose a speed (slow to very fast), drag the slider, or move one step at a time; "Back to now" returns to the present.

**The history, to read.** Under the drawing every step is written out in words, oldest first, with its time: "#20 “Add Fahrenheit to Kelvin” was sent back by review, by the automatic reviewer." The step being played is highlighted, and clicking any line sets the floor down as it was then.

The history goes back as far as the status report does, and does not yet include the hoppers and the bin: their crates are shown faded, as they are now.

**It fits the window.** The line is laid out to the width there is, and laid out again when the window changes: belts lengthen, machines spread out, queues hold more. Below about 900 pixels wide the whole drawing shrinks to fit.

The building is drawn at once, from the factory file. Today's work is then read from GitHub, which takes up to a minute on a busy project. The page reads when it opens and when you press "Read again", and not by itself ([why](#githubs-hourly-allowance)).

## What it does and does not do

- **It looks, and changes nothing.** There is no button that releases, approves, labels or starts anything. The API it uses has no request that writes.
- **It runs for you alone.** The server listens on this machine only (127.0.0.1) and reads GitHub with the access you already have: `GITHUB_TOKEN` if it is set, otherwise the one `gh` is signed in with. The token stays in the server; the page never sees it.
- **It keeps what GitHub said, on your machine, so that asking again is nearly free** (below). The file is in your own cache directory (`~/.cache/factory/`), readable by you alone, and holds what GitHub said about the project: for a private repository that is private text. Your token is never kept. Delete the file whenever you like; it is only a cache.
- **It shows one project.**

Titles and review notes are other people's words. The page shows them as text, exactly as written.

## GitHub's hourly allowance

GitHub gives each login 5,000 requests an hour, shared by everything that login does. One reading of a busy project is several hundred. Without care, a few people reading a few times would use it all, and then nothing else they do on GitHub works until the hour is up.

So the app pays for each answer once:

- **It keeps every answer with GitHub's tag for it, and next time asks only "has this changed?".** GitHub answers "not modified" when it has not, and does not count that against the allowance. A reading of a project where little has changed costs little: only what changed is paid for.
- **The kept answers survive a restart,** so the first reading after one is cheap too.
- **It reads when it opens and when you press "Read again",** never by itself. Between readings it hands out what it has for five minutes.
- **It will not spend the last tenth of the allowance.** When it is that low, the page says so and when it refills. It still asks whether things changed, which is free when they have not.
- **The page says what each reading cost** and how much of the hour's allowance is left, beside the time at the top.

Several people each running the app on their own machine each use their own allowance, and each pays only for what changed. A server shared by a team reads once for everybody who looks: that is one of the reasons to host it, when hosting is built.

## What to know

- **A line's releases are followed only when the line names its `workflow`** in the factory file, and only for releases the factory's own gate decided. A project that releases with its own tooling sees "no release seen yet" on that line.
- **"Releases by itself" is what the factory file says the gate may do.** Where a project's own tooling still decides releases, the factory file is a restatement of it.
- **Slow on a busy project.** Asking whether each thing changed is free, but it is still a question for each, so a reading takes up to a minute. Not asking at all about what cannot have changed is planned.

## What comes next

This is the start of a larger design: history that is kept and goes further back, the hoppers' own history, and for people who are allowed, deciding from the app (giving a go-ahead, releasing what is held). It is built so that the same app can later be hosted for a team. [The API](API.md) says how.
