# sayari-kyb-agentrun

[sayari-kyb](../sayati-takehome)'s supplier due diligence (KYB, know your business),
rebuilt on [AgentRun](https://github.com/Parcha-ai/agentrun) to learn how AgentRun works and
to test its claim that an agent gets cheaper and faster as it repeats a job.

sayari-kyb screens a CSV of suppliers in batch: code makes the verdict from Sayari's graph,
and small models answer narrow questions. This repo takes the opposite approach AgentRun
ships with: one agent per company, following a written rulebook. It adds Sayari's graph to
that agent and runs the companies one at a time so AgentRun's learning can see each run.

## What's here

| Path | What it is |
|---|---|
| `src/sayari_mcp/` | Sayari's graph as six MCP tools, built on sayari-kyb's client and cache |
| `templates/kyb-sayari/` | AgentRun's `kyb` template (Apache-2.0, Parcha Labs) with Sayari added: `rules/SAYARI.md`, Sayari steps in the skill, red flags RF25 to RF27, and an `address` input |
| `scripts/run_sequential.py` | Runs a supplier CSV through one agent, one company at a time, with a log line per run |
| `docs/comparison.md` | sayari-kyb vs the template, the integration plan, and what building this turned up |
| `tests/` | The MCP tools against the committed cache, and the runner's session-limit handling |

## How a run works

```mermaid
flowchart LR
    csv["Supplier CSV<br/>name, address, country"] --> runner["run_sequential.py<br/>one company at a time"]
    runner -->|"runs start / wait"| server["AgentRun server<br/>127.0.0.1:7340"]
    server --> harness["Claude harness<br/>Claude Code on your plan<br/>Sonnet 5.5"]
    harness --> skill["kyb-sayari skill<br/>SKILL.md, SAYARI.md,<br/>RED-FLAGS.md ..."]
    harness -->|"web_search, web_fetch"| web["Open web<br/>GLEIF, registries,<br/>sanctions lists, news"]
    harness -->|"mcp:sayari/*"| mcp["sayari-mcp<br/>127.0.0.1:7350<br/>bearer token"]
    mcp --> client["sayari-kyb's<br/>SayariClient"]
    client --> cache[("Disk cache<br/>this repo's, then<br/>sayari-kyb's")]
    client -->|"--live, on a miss"| api["Sayari API"]
    harness --> report["JSON report<br/>verdict, red flags,<br/>every claim cited"]
    report --> log[("data/runs/<br/>log.jsonl")]
```

Each run gets one company. The agent:

1. finds the legal entity, from GLEIF or the registry first, then in Sayari
   (`sayari_resolve`), keeping the Sayari entity only when its LEI, register number or
   address agrees;
2. reads identity and status from registries;
3. reads owners several levels up (`sayari_owners`) and the suppliers behind its imports
   (`sayari_supply_chain`);
4. screens sanctions on the list owners' sites, with Sayari's entity and watchlist paths
   beside them;
5. searches adverse media, with `sayari_news` as one more search;
6. checks every row of the red-flag table and gives a verdict: `proceed`,
   `proceed_with_conditions` or `escalate`.

The Sayari tools are:

| Tool | Answers |
|---|---|
| `sayari_resolve` | up to 5 candidate entities for a name, country (alpha-3) and address |
| `sayari_entity` | an entity's identifiers, whether it is sanctioned, Sayari's risk flags |
| `sayari_owners` | ownership paths upward, with stakes |
| `sayari_watchlist` | paths to sanctioned or watchlisted entities |
| `sayari_supply_chain` | suppliers up to 2 tiers back that Sayari flags (forced labour, sanctions, export controls) |
| `sayari_news` | negative news, newest first, with Sayari's topics |

## How the agent learns

AgentRun claims two kinds of learning. Running the companies one at a time is what tests them.

```mermaid
flowchart TD
    run["A run ends"] --> grade{"Graded with<br/>a correction?"}
    grade -->|yes| corr["The words go into<br/>corrections.md"]
    corr --> next["Every later run<br/>gets them under # Learned"]
    grade -->|no| count{"20 completed<br/>runs so far?"}
    count -->|no| nothing["Nothing new to keep"]
    count -->|yes| compile["Compile the job<br/>into one workflow"]
    compile --> replay["Replay it on the<br/>last 20 inputs"]
    replay --> check{"Agrees on 80% of verdicts<br/>and answers 70% alone?"}
    check -->|yes| serve["Promoted: later runs call<br/>the workflow as one tool"]
    check -->|no| held["Held: one revision,<br/>then it stops"]
```

- **Corrections.** After run 1 (Bosch), a grade said to raise RF26/RF27 for every supplier
  Sayari flags and to name screening methods honestly. It went into `corrections.md` word
  for word, and the next runs (Denso, ZF, Aisin, Continental) raise those flags.
- **Learned workflow.** After 20 completed runs, AgentRun compiles the job into a workflow,
  replays it on the past inputs, and promotes it only if it agrees with the agent's own
  verdicts. The runner logs `learned_workflow_calls` per run to show when it starts serving.

**Result (25 runs, 2026-12-02):** corrections worked. The learned workflow didn't: AgentRun
compiled at run 20 and revised at run 21, the checker refused both drafts, and it stopped,
having spent about 1.8 million extra tokens. Details and a verdict comparison with sayari-kyb
are in [docs/learning-results.md](docs/learning-results.md). Rebuilding sayari-kyb's own
design as an AgentRun workflow is in [docs/workflow-design.md](docs/workflow-design.md).

## Run it

You need AgentRun running locally (`npx @parcha/agentrun`, here 0.4.14 as a systemd user
service) and sayari-kyb checked out beside this repo.

1. **Let AgentRun reach a local MCP server.** The service needs
   `AGENTRUN_MCP_ALLOW_LOOPBACK=1`. `agentrun service install --env` refuses it in 0.4.14, so
   use a drop-in:

   ```sh
   mkdir -p ~/.config/systemd/user/agentrun.service.d
   printf '[Service]\nEnvironment="AGENTRUN_MCP_ALLOW_LOOPBACK=1"\n' \
     > ~/.config/systemd/user/agentrun.service.d/mcp-loopback.conf
   systemctl --user daemon-reload && ~/.agentrun/bin/agentrun service restart
   ```

2. **Start the Sayari server.**

   ```sh
   uv sync
   uv run pytest -q          # offline, against sayari-kyb's committed cache
   uv run sayari-mcp         # cache-only, http://127.0.0.1:7350/mcp
   uv run sayari-mcp --live  # cache misses go to Sayari; needs SAYARI_CLIENT_ID and
                             # SAYARI_CLIENT_SECRET in this repo's .env (gitignored)
   ```

   The bearer token is made on first start, in `~/.config/sayari-mcp/token` (mode 600).
   Live answers are cached in this repo's `data/cache/sayari` (gitignored), never in
   sayari-kyb's.

3. **Add it in the console** (http://127.0.0.1:7340): Settings → MCP servers, URL
   `http://127.0.0.1:7350/mcp`, toolkit `sayari`, that bearer token.

4. **Give it a model.** Under Settings → Model keys, either sign in with Claude Code's login or
   add a key. On WSL, the login must be in WSL itself: run the `claude` binary AgentRun
   installed in `~/.agentrun/harnesses/claude-agent/` with `/login`.

5. **Install and apply the template.**

   ```sh
   agentrun template install github:Sacarianos/sayari-kyb-agentrun/templates/kyb-sayari --trust
   ```

   Apply it from the console's Templates page (tick the six Sayari tools), or with
   `agentrun template apply`. Applying resets the harness to the template's `pi`; set
   `claude-agent` again with `agentrun agents update` to run on Claude Code.

6. **Run the list.**

   ```sh
   uv run python scripts/run_sequential.py AGENT_ID ../sayati-takehome/data/input/list_3.csv \
     --until-completed 25 --wait-on-limit
   ```

   One company at a time. Each run's record goes to `data/runs/`, and one line per run to
   `data/runs/log.jsonl`: seconds, tokens, verdict, red flags, what learning did. It stops at
   the first failed run. With `--wait-on-limit`, a run that hit the Claude plan's session
   limit is retried after the limit resets. Rerunning resumes from the log.

## Things to know

- **Usage.** A run takes about 400,000 to 900,000 tokens, mostly cached input. On a Claude
  Pro plan that is one or two runs per 5-hour window. A model key costs about $1 a run on
  Sonnet 5.5, and each run is capped at $5.
- **Security.** AgentRun's own template rules say an agent that reads web pages should not
  also read private data through MCP: a hostile page could have it put that data in a URL it
  fetches. This template does both. `SAYARI.md` tells the agent never to put Sayari data in a
  URL or search, but that is an instruction, not a guard. The cleaner design is two agents,
  one on the web and one on Sayari, joined by a workflow.
- **Sayari data stays local.** `data/` and `.env` are gitignored. Nothing Sayari returns is
  committed.
- **Findings.** What building this showed about AgentRun (docs ahead of the CLI, a WSL login
  bug, model naming, the 402 on a low OpenRouter limit) is in
  [docs/comparison.md](docs/comparison.md).
