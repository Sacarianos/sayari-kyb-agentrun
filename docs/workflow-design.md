# Design: sayari-kyb as an AgentRun workflow

Status: **design only, 2026-12-02.** Nothing here is built or run yet.

## Why

What runs today (`templates/kyb-sayari`) is AgentRun's KYB template with Sayari added: one
agent reads everything and judges by a written rulebook. That is AgentRun's design, not
sayari-kyb's. This doc maps sayari-kyb's own design onto AgentRun instead: code makes the
verdict, models answer narrow questions with a probability, unsure answers go to a person,
and a bounded agent looks only at yellows.

The goal is a fair test of one question: **does AgentRun make sayari-kyb's design easier to
run, watch and operate, without changing its answers?** The verdicts should match
sayari-kyb's `summary.json` row for row, since the rules and decisions are the same.

## Terms

- **Workflow**: an AgentRun JSON document of typed steps ("nodes"), run as one agent
  revision. No agent loop, unless a step asks for one.
- **Node kinds used here**: `chain` (steps in order), `parallel`, `map` (one body per list
  item), `call` (one tool call, no model), `code` (a JavaScript function over the state),
  `decide`/`extract` (one model step that returns typed JSON), `judge`/`pick` (a typed
  question to a decision provider, answered with probabilities), `agent` (a bounded tool
  loop), `escalate` (stop and hand the case to a person).
- **D1 to D6**: sayari-kyb's narrow model questions. D1: which candidate is the supplier?
  D2: do the GLEIF and Sayari parents match? D3: does this article report wrongdoing by or
  against the company? D5: is this product of a UFLPA priority-sector material? D6: does this
  new evidence clear this yellow path?
- **R1 to R3, Y1 to Y8**: sayari-kyb's rules (`config/rules.yaml`). Red: blocking sanction
  (R1), 50% rule (R2), UFLPA Entity List (R3). Yellow: sanctioned owners (Y1, Y3), sanctioned
  or UFLPA-linked suppliers (Y2), other restricted lists (Y4), state ownership in a high-risk
  country (Y5), confirmed recent news (Y6), unverified identity (Y7), a check that didn't run
  (Y8).

## The workflow

One run screens one supplier row. A batch is many runs (or one outer `map`, see open
question 6).

```mermaid
flowchart TD
    input["Row: name, address, country"] --> resolve["call: sayari_resolve"]
    resolve --> d1["decide D1 (Sonnet)<br/>which candidate?"]
    d1 --> g1{"code: p ≥ 0.7?"}
    g1 -->|no| retry["extract (Haiku): legal name<br/>→ resolve again → D1 again"]
    retry --> g1b{"code: p ≥ 0.7?"}
    g1b -->|no| y7["no match: Y7"]
    g1 -->|yes| gather
    g1b -->|yes| gather
    subgraph gather ["parallel: gather"]
        e["call: sayari_entity"]
        o["call: sayari_owners"]
        w["call: sayari_watchlist"]
        u["call: sayari_supply_chain"]
        n["call: sayari_news"]
        l["call: GLEIF record + parents"]
    end
    gather --> d2["judge D2 (LingDT)<br/>→ decide (Sonnet) if unsure"]
    gather --> d3["map: decide D3 (Sonnet)<br/>per article, ≤ 20"]
    gather --> d5["map: judge D5 (LingDT)<br/>per HS code, ≤ 50"]
    d2 --> rules
    d3 --> rules
    d5 --> rules
    y7 --> rules
    rules["call: kyb rules (Python)<br/>R1–R3, Y1–Y8 → red / yellow / green"]
    rules --> color{"verdict"}
    color -->|green or red| out["output: evidence + verdict"]
    color -->|yellow| inv["agent (Haiku, ≤ 12 calls)<br/>looks up path entities"]
    inv --> d6["map: judge D6 (LingDT)<br/>→ decide (Sonnet) if unsure"]
    d6 --> rerun["call: kyb rules again"]
    rerun --> memo["extract (Haiku): memo"]
    memo --> idcheck{"code: every cited ID<br/>in the record?"}
    idcheck -->|yes| out
    idcheck -->|no| human["escalate: needs a person"]
    d1 -.->|"refused or interrupted"| human
```

## Mapping, piece by piece

| sayari-kyb | AgentRun node | Model or provider | Notes |
|---|---|---|---|
| `SayariClient` calls (resolve, entity, UBO, watchlist, upstream, news) | `call` | none | Through the existing `sayari-mcp` tools, if a `call` can reach an MCP tool (open question 1) |
| GLEIF record and parents | `call` | none | `web_fetch` on GLEIF's API, or a `gleif_*` tool added to `sayari-mcp` |
| D1, Sonnet alone, accept ≥ 0.7 | `decide` + `code` gate | Sonnet (agent tier) | `decide` returns `{choice, probabilities}`, as `backends/claude.py` asks today. The threshold lives in a `code` node, not the prompt |
| D1's one retry: Haiku suggests the legal name | `extract` (tier `fast`), then `call` + `decide` again | Haiku | Bounded: one retry, as today |
| D2, D5, D6 first line: LingDT, accept ≥ 0.9, reject ≤ 0.1 | `judge` / `pick` | `provider: openrouter`, model LingDT | Same free first line as `config/decisions.yaml` (open question 2) |
| D2, D6 escalation to Sonnet | `decide` | Sonnet | Runs only when the `code` gate after the `judge` says unsure |
| D3, Sonnet alone | `map` of `decide` | Sonnet | Newest 20 on-topic articles, as `rules.yaml` caps it |
| Rules engine (`rules.py`, `rules.yaml`) | `call` to a `kyb_rules` tool | none | Keep the rules in Python, one source of truth. A JS port into a `code` node would fork them (open question 4) |
| Investigator (Haiku, 12 calls) | `agent`, `max_turns` 12, `tier` fast, Sayari tools only | Haiku | Then D6 per path and the rules again, as today. The agent never sets the verdict |
| Memo with every cited ID checked | `extract` + `code` | Haiku | A memo citing an ID not in the record goes to `escalate`, never out |
| Unsure answer → `needs_human` (Y7) | `escalate` or a Y7 hit | none | AgentRun parks the run for a person; sayari-kyb writes Y7 and goes on. Decide which (open question 5) |
| Cache-only replay | `sayari-mcp` cache-only mode | none | Same disk cache, so verdicts can be compared row for row |
| Spend caps per provider | run `max_cost_usd`, node `budget_usd` | | AgentRun caps per run and per agent node, not per provider |
| HTML report, `kyb eval` | stay in sayari-kyb | | Read the workflow's outputs; not rebuilt |

## What AgentRun would add

- **Watching a run node by node** in the console, with every decision's probabilities and why
  a route was taken.
- **Durable runs.** A run that dies mid-batch resumes, and a finished step is never run again.
- **A person in the loop as a first-class state.** An escalated run waits in the console for
  an answer, where sayari-kyb writes `needs_human` into a file.
- **Triggers.** A new supplier list (webhook, schedule) starts runs on its own.

## What it would cost us

- **Two languages.** The workflow is JSON with JavaScript `code` nodes. The rules stay in
  Python only if a tool call can reach them (open question 4).
- **Probabilities are still self-reported.** A `decide` node on Sonnet reports a probability
  the way `backends/claude.py` does now. Nothing gets better calibrated by moving.
- **Learning doesn't apply.** AgentRun's compile-after-20 turns an *agent* into a workflow.
  This is a workflow already, so the learning claims are tested by the template track, not
  this one.

## Open questions, checked before building

Each is answered with `agentrun workflows validate` or `dry-run`, which call no model.

1. **Can a `call` node reach an MCP tool** (`mcp:sayari/sayari_resolve`)? Capabilities list
   workflow tools as `read`, `write`, `edit`, `web_fetch`, `web_search`, plus `runEffect`
   adapters. If MCP tools aren't callable, the options are a `call via executor` to a small
   CLI, or an `agent` step holding the MCP tools (slower, and a model in the loop).
2. **Does the `openrouter` decision provider take LingDT's slug**
   (`antdigital/lingdt-decision-fast-1.0:free`)? If not, D2, D5 and D6 go to Sonnet, which
   changes cost and answers.
3. **Can workflow tiers run on the Claude Code login**, or only on a model key? Capabilities
   show the server's default tiers on `openrouter/openai/gpt-6.1-sol`, which isn't approved.
   Each tier must be set to Claude explicitly.
4. **Rules in Python or JavaScript?** Recommended: a `kyb_rules` tool on `sayari-mcp` that
   takes the gathered record and returns `evaluate()`'s assessment. That needs question 1.
5. **Unsure means stop, or Y7 and go on?** sayari-kyb marks it Y7 and finishes the row.
   AgentRun's `escalate` parks the run for a person. Recommended: keep Y7 (same verdicts), and
   escalate only a rejected memo.
6. **One run per row, or one run per CSV** with an outer `map`? Per row gives one console
   page per supplier and isolates failures; per CSV is one run to watch. Recommended: per
   row, started by the sequential runner, as the template track does.

## Answers (2026-12-02, AgentRun 0.4.14)

Checked with `agentrun workflows validate` (`POST /v2/workflows/validate`): the server's own
save checks, no write, no model call. The test workflows are small JSON documents, one per
question.

| # | Question | Answer | Evidence |
|---|---|---|---|
| 1 | Can a workflow step reach the Sayari MCP tools? | **No.** No server-run route reaches Sayari | `call via tool` on `mcp:sayari/*`, and an `agent` step holding it: "a workflow's nodes don't bind MCP tools here yet; grant it to an agentic agent." `call via shell` or `executor`: "agentrun-serve runs a workflow's model nodes, code nodes and calls via tool". `web_fetch` to `127.0.0.1` validates, but `web_fetch` refuses private and loopback addresses when it runs |
| 2 | LingDT on the `openrouter` decision provider? | **Validates.** Not run | A `judge` with `provider: openrouter`, `model: antdigital/lingdt-decision-fast-1.0:free` passes. The provider checks its model list only when a run starts |
| 3 | Workflow tiers on the Claude Code login? | **No.** They need a model key | `model_tiers`: "A workflow revision keeps none." Tiers run on the host's `AGENT_MODEL_FAST` / `AGENT_MODEL_STRONG`, else the default, today `openrouter/openai/gpt-6.1-sol`. The Claude Code login belongs to the `claude-agent` harness, which runs agentic revisions |
| 4 | Rules in Python, as a tool? | **No**, follows from 1. A server-run workflow could only hold them in a JavaScript `code` node, a fork of `rules.py` | Code nodes also need the server started with `--allow-code-nodes` (`AGENTRUN_SERVE_CODE_NODES=1`): validate warns "This server runs no code nodes" |
| 5 | Unsure: stop or Y7? | Unchanged: keep Y7, escalate a rejected memo | A design choice; nothing to check |
| 6 | One run per row or per CSV? | Unchanged: per row | A design choice; nothing to check |

**What this means.** A faithful port can't run *on the AgentRun server* in 0.4.14: its
workflow steps can't reach Sayari or our Python rules, and its model steps can't use the
Claude login. The options:

- **A. Host the workflow ourselves** with `@parcha/agentrun-dsl`'s `runWorkflow`, in a small
  Node host. We supply the three adapters: `runEffect` for `call` steps (our Python: Sayari
  client, GLEIF, `kyb_rules`, so the rules stay in one place), `runJudge` for `judge`/`pick`
  (OpenRouter's Decisions API, LingDT) and `runNode` for `decide`/`extract`/`agent` (Sonnet and
  Haiku). `@parcha/agentrun-dsl/recovery` journals each run so it resumes. Runs could be
  reported to the console through `sdk-runs` for watching. `runNode` needs a model key, or a
  call out to the Claude Code CLI on the login (possible, untested).
- **B. Wait for MCP tools in workflow steps.** "Here yet" suggests it's planned. Worth asking
  Parcha when, and whether custom tools (`runEffect` on the server) are coming.
- **C. Stay with the agentic template** for AgentRun, and keep sayari-kyb's design in
  sayari-kyb. That is the comparison the template track already gives.

## Plan

1. ~~Answer the open questions with small workflows, validated (no model).~~ Done above.
2. **Row core:** resolve → D1 → gather → rules → verdict, cache-only, on `list_3`. Check the
   verdicts against sayari-kyb's `data/output/list_3/summary.json`.
3. Add D2, D3 and D5.
4. Add the investigator, D6, the second rules pass and the memo check.
5. Run all of `list_3` and compare: verdicts (should match), time and cost per row, and how
   watching, resuming and escalating felt against sayari-kyb's CLI.
