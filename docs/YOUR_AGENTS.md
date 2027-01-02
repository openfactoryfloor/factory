# Your agents

Ask your own AI (Claude Code, Codex, a script) how your factory is doing, without opening the floor: what is waiting for you, why a change was sent back, what is ready to release. Where whoever runs the floor and you both let it, it can also send requests. **It can never merge, release, send back or cancel.**

From 0.157.0. **Off on every floor unless whoever runs it turns it on, and not yet run against a real GitHub or a real AWS.** Everything below is tested against made-up ones.

## Connect one

1. On your factory's page, open the menu beside your name, press **Settings**, and look under **Connect your AI assistant (MCP)**.
2. Name it (just a label) and press **Connect an agent**. GitHub is asked who you are, once.
3. Copy the key. It is shown once.
4. Give it to your assistant:
   - **Claude:** press **Connect to Claude**. Claude opens with the name and address filled in. Choose **API key**, sent as **Authorization: Bearer**, and paste the key. Where it is not offered, choose **No sign-in** and add a request header, `authorization`, with `Bearer` and the key. Use your own plan: on a Team or Enterprise plan only an owner can add it, and everybody there would use your key. A free plan has room for one.
   - **Claude Code:** paste the line shown. `claude mcp list` says whether it worked.

   ```
   claude mcp add --transport http --scope user factory https://YOUR-FLOOR/mcp --header "Authorization: Bearer $FACTORY_AGENT_KEY"
   ```

An agent that speaks [MCP](https://modelcontextprotocol.io) is given the address `https://YOUR-FLOOR/mcp` and the key as a header, `Authorization: Bearer KEY`. Anything else can ask by address: `/agent/...` answers what the page's own `/api/v1/...` answers.

```
curl -H "Authorization: Bearer $FACTORY_AGENT_KEY" https://YOUR-FLOOR/agent/projects
```

A few apps take an address and no key. Those cannot be connected yet. Connecting to Claude this way follows [its documentation](https://claude.com/docs/connectors/building/directory-vs-custom) and has not been tried against Claude itself.

## What it can do

It has the looks on [the one list](API.md#every-address-on-one-list): your projects, where every change stands, what happened, what it cost, your own requests. It sees what you see and no more. Its answers say what *it* may do, and never what you may decide.

It cannot merge, reject, release, send back, cancel or give a go-ahead. When something needs you, its answer has one link.

**Ask it how to add a factory** and it sends you to All projects on your floor, where each repository without one has an Add factory button.

**What it reads goes to whoever makes it.** If your project is private, that is private work going to them.

**It may use a tenth of your GitHub allowance: 500 questions in any hour**, for all your agents together, however many there are and however often they ask. GitHub gives you 5,000 for everything you do. Past the tenth an agent is told when to ask again, and your own page goes on. (From 0.159.0; from 0.159.1 also where the clocks of the floor's copies differ by a few minutes.)

**So what it is told may be older than your page.** It is given the newest reading there is, yours included. When that is old, one is made for it: five minutes after the last at the soonest, and later when the last one was dear. A project too big for the tenth is read for it only when you open its page. It never has the cost worked out: it is given what the page last showed.

**Titles and names are other people's words.** Each answer by MCP says so first. An agent that does as a title tells it is a risk of the agent's own, and looking is all it could do here.

## Let it send requests

**Off unless whoever runs the floor [switched it on](#for-whoever-runs-a-floor).** Then each of your agents has a box under it, **Let it send requests**, not ticked. Ticked, the agent has two more tools, by MCP only:

- `ask` sends a request for one project, as the Requests page does. The builder starts on it as soon as it is free.
- `talk` adds words to one of your own requests, for the builder's next version. One still being talked over on the page is yours to answer there.

It brings finished words, so this spends no AI key. The builder spends what it always does.

- **On GitHub** the request is opened by your account and says "This request was sent by `you`'s agent (Claude), for them". Words it adds say so too.
- **What comes of it always waits for a person to merge**, whatever `merge_by_itself` says.
- It shares the project's [limit on requests in operation](REQUESTS.md) with everybody else, and never takes the last place: that is kept for a person.
- Take the tick away, or turn the agent off, and its next try is refused.

## Keep it to some organisations

Under it, open "In all your organisations" and tick those it may look in. It then sees no other, nor any you join later. Only the box "All, and any you join later" lets it see all of them again.

## Turn one off

In the same place, **Turn off**. It stops at its next question. **It goes on when you sign out.** Losing a project on GitHub stops them seeing it, within five minutes.

One also ends by itself: after 30 days unused, or six months.

## For whoever runs a floor

| Setting | What it does |
|---|---|
| `FACTORY_AGENTS=on` (`--agents on`) | Lets people connect agents. Only on a floor [serving the records in its store](SERVERLESS.md#serving-the-records-factory_projectsstore) that signs people in with one click. Anything else: nothing is started |
| `FACTORY_AGENTS_SINCE=2027-01-31T09:00:00Z` | Refuses every agent made before then |

**To let agents send requests** on the floor, or to stop them, at once and for everybody. Nothing else changes, and nobody's agent sends any until its person ticks its box:

```
.venv/bin/python -m factory.agents --hosted https://YOUR-FLOOR --store dynamodb://TABLE asking on
```

The privacy notice people see must say first that an agent may send requests.

To turn off one person's, from your copy of Open Factory Floor (`gh api users/LOGIN --jq .id` says the number; they can connect again):

```
.venv/bin/python -m factory.agents --hosted https://YOUR-FLOOR --store dynamodb://TABLE off PERSON_NUMBER
```

**To switch agents off:** take `FACTORY_AGENTS` out ([on AWS](#switching-it-on-on-aws), `--agents off`), which refuses every agent at once. Then end the GitHub access kept for them, which would otherwise stay, locked, for up to six months: the same command with `off all`.

Without the client secret this command cannot tell GitHub: the access is no longer kept, and GitHub ends it within eight hours.

### Switching it on, on AWS

For a floor at [an address of its own](SERVERLESS.md#an-address-of-its-own). Agents come by two routes of their own, each with a limit under the whole floor's, so that they cannot use up what everybody may ask.

1. Move the floor to 0.157.0 or later.
2. Make the two routes:
   ```
   python3 hosting/aws_serverless.py update NAME --agent-routes
   ```
3. **Give them their limits, by hand, once.** The tool may not change a stage, so it prints the command. It looks like this:
   ```
   aws apigatewayv2 update-stage --api-id API --stage-name '$default' \
       --route-settings '{"POST /mcp": {"ThrottlingRateLimit": 2, "ThrottlingBurstLimit": 5}, "GET /agent/{proxy+}": {"ThrottlingRateLimit": 1, "ThrottlingBurstLimit": 3}}'
   ```
   So few at once because a floor runs five copies at most, and people's pages need some of them. Five lets an agent begin, which is about three quick questions.

   **Changing a stage may drop the limits of routes left out of it.** The command as printed carries every limit there is now: run it as printed, soon after it is printed. Then look that every route still has its limit: `aws apigatewayv2 get-stages --api-id API`. None of this has been tried on AWS: try it first on an API that does not matter.
4. Let agents in. It is refused until all of that is there:
   ```
   python3 hosting/aws_serverless.py update NAME --agents on
   ```

**Any later change of the stage by hand must carry every route's limits too**, these two among them. While agents are let in and a route or a limit is missing, `list` and every `update` say so, and print what puts it right.

No new table, key or permission is needed. Every other `update` goes on as before, and so do `create` and `switch`, unless the API has some other route as well.

**Off:** `update NAME --agents off`, then the `off all` command it prints. The two routes may stay: they lead to "nothing at that address". To take them off, `aws apigatewayv2 get-routes --api-id API` gives each one's `RouteId`, then `aws apigatewayv2 delete-route --api-id API --route-id ROUTE`.

### The checks, the first time

On a floor that does not matter first, then on your own. `HOST` is the floor's address (`https://…`).

**Before.** The privacy notice people see says what an agent is given. The floor is on 0.159.1 or later. Then keep a copy of the limits, and of nothing else, before step 2:

```
API=$(aws apigatewayv2 get-apis --query "Items[?Name=='factory-floor-NAME'].ApiId" --output text)
limits() { aws apigatewayv2 get-stages --api-id $API --query 'Items[].{stage: StageName, auto: AutoDeploy, all: DefaultRouteSettings, routes: RouteSettings}'; }
limits > before.json
```

**After step 3**, only the two routes may differ. Anything but `SAME`: stop, and put the limits back.

```
limits > after.json
rest() { jq -S '.[] | .routes //= {} | del(.routes["POST /mcp"], .routes["GET /agent/{proxy+}"])' "$1"; }
[ -n "$(rest before.json)" ] && diff <(rest before.json) <(rest after.json) && echo SAME
aws apigatewayv2 get-stages --api-id $API --query 'Items[].keys(@)'      # no AccessLogSettings
```

**After step 4**, `list` says `lets agents in` and no `LOOK AT THIS`. A made-up key is refused, as a header and in the address (401 twice), nothing can be sent to `/agent` (404), and a minute later no key is in the log (0). Without its `--filter-pattern` the last command says more than 0: if not, it is not looking at the right log. Look again once a real agent has asked.

```
FAKE=off_agent_$(printf 'A%.0s' {1..43})
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $FAKE" $HOST/agent/projects
curl -s -o /dev/null -w '%{http_code}\n' "$HOST/agent/projects?key=$FAKE"
curl -s -o /dev/null -w '%{http_code}\n' -X POST -H "Authorization: Bearer $FAKE" $HOST/agent/projects
aws logs filter-log-events --log-group-name /aws/lambda/factory-floor-NAME --start-time $(( ($(date +%s)-900)*1000 )) --filter-pattern '"off_agent_"' --query 'length(events)'
```

**With a real agent.** Whoever connects it does this alone: nobody else sees the key.

- Held to one organisation, it is told "This server does not answer for that project." of a project in another.
- After you sign out, it still answers. After **Turn off**, its next question is refused.
- **The next day**, more than eight hours after it was connected, it still answers: its GitHub access has been renewed by then.

**Off, once, on the floor that does not matter.** This counts the GitHub access kept for agents. While one is connected it says 1 or more: if it says 0, it is not looking at the right table.

```
aws dynamodb scan --table-name factory-floor-NAME --select COUNT --filter-expression 'contains(#n, :p)' \
    --expression-attribute-names '{"#n": "name"}' --expression-attribute-values '{":p": {"S": "|agentpass/"}}' --query Count
```

Then `--agents off`, and the `off all` it prints. The agent gets 404, and the count says 0. Let agents in again: the old key is still refused.

**Before other people's agents**, three more, with a throwaway GitHub account: the next day's answer above; which token GitHub drops past ten in an hour; and that taking the app's access away at GitHub ends in one "connect again".

### What is kept, and how it is held

| In the store | What it holds |
|---|---|
| `agent/HASH` | Under a hash of the key, which is never kept: whose it is (GitHub's number), its name, the organisations it is held to (`null` for all of them, never an empty list), whether its person lets it send requests, when it was made, the day it was last used, which `agentpass` it looks with |
| `agents/PERSON` | That person's agents, ten at most, and the name of their `agentpass` |
| `agentpass/PERSON.ID` | One pair of GitHub tokens for all of that person's agents, **locked** for words that name its kind and the person. It is kept and renewed as [a sign-in is](SERVERLESS.md), for six months at most, and only while it is used. Refused by GitHub, it ends, and its agents with it |
| `agentpass-renewing/…`, `agentpass-refused/…` | As `renewing/` and `refused/`, for it |
| `agentsall` | A hash and an ending for each agent: 1,000 at most on a floor |
| `agentspeople` | The number of everybody who connected one, for six months: 5,000 at most. `off all` goes by it |
| `agentspent/PERSON` | How many questions that person's agents had GitHub charge for, by the minute, for the last hour |
| `agenttrips/PERSON` | When GitHub made a token for this person in the last hour |
| `connecting/HASH`, `agentattempt/HASH` | An agent being connected, ten minutes at most: its name, and for a moment the pair and the verifier, both **locked** |
| `settings/agents-ask` | Whether agents may send requests on this floor. Not there: no |
| `agentfresh/PERSON/PROJECT` | For a minute: a new reading was asked for |

- **An agent never holds your GitHub access, only its key.** The floor looks with a pass of its own, apart from your sign-in.
- **The floor cannot write for an agent that looks.** What answers it holds a word in place of a token. The token is put on in one place, which sends a `GET` to `api.github.com` and refuses everything else, GraphQL and redirects included.
- **For an agent that asks, three exact writes to that one project, and no other:** an issue opened as a request a person merges; a request's issue given its words again with more at the end, or closed; and the builder started for one item. The floor's switch, the person's tick and the person's rights on GitHub are all asked afresh for each.
- **So two things differ from the page.** An agent is told whether there are pictures and given a link, never a picture: which ones the page showed *you* is written down with what you decide, and an agent's look must never pass for yours. And a reading made for an agent lacks what only GraphQL says, so it is kept apart (`agents.reading.json`), never shown to people and never put in the project's history. An agent is given a person's reading when that is the newer.
- **Connecting is held to three an hour**, and refused when GitHub has already made six tokens for the person in the hour. GitHub drops the oldest past ten, which would sign somebody out. Nothing an agent does begins a trip through GitHub.
- **An agent may ask 60 times a minute and 1,000 an hour**, and "Read again" once a minute for each project, if [the tenth](#what-it-can-do) allows it. The first two are counted by each copy of the function alone, so with several copies running the true limit is higher; the routes' own limits hold for all.
- **The tenth is counted in the floor's store, before GitHub is asked**, so it holds for every copy and every agent of that person. Readings leave a hundred of the 500 for the rest. An answer of "not modified" is free, as it is at GitHub. On a floor that asks an account service for people's roles (`--roles on`), each such question counts as two: an estimate, since GitHub is asked by that service and not by the floor. When the store cannot be asked, nothing is asked of GitHub.
- **A key and a sign-in in one request are refused**, and so is a request from another website's page.
- **Turning off a person's last agent** also ends that one token at GitHub, never their permission for the app.
