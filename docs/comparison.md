# sayari-kyb vs AgentRun's KYB template

Compared on 2026-12-02: sayari-kyb at `main` f5ee427, and AgentRun's `kyb` template
(`packages/serve/templates/kyb`, version 0.1.0) on AgentRun 0.4.14.

## Terms

- **KYB** (know your business): checking who a company is, who owns it, and whether anything
  should stop you doing business with it.
- **Verdict**: the final call on one company. Ours is red, yellow or green. Theirs is
  `proceed`, `proceed_with_conditions` or `escalate`.
- **Decision (D1, D3, ...)**: in sayari-kyb, a short question a model answers with a
  probability. D1: is this Sayari entity the supplier on the CSV row? D2: do the GLEIF and
  Sayari parent companies match? D3: does this article report wrongdoing, sanctions or legal
  action by or against the company? D5: is this product made of a material in a UFLPA
  priority sector? D6: does this new evidence clear this yellow flag?
- **Red flag (RF01 to RF24)**: in the template, a row of a table the agent checks. Each row
  has a severity for each risk appetite (low, medium, high).
- **Harness**: the agent loop that runs the model and its tools. The template runs on `pi`,
  AgentRun's default.

## The short version

They answer the same question from opposite ends.

- **sayari-kyb** trusts one structured source, Sayari's graph. Code turns what the graph says
  into the verdict, and models only answer narrow yes/no questions. It is strong on network
  risk: owners several hops up, sanctioned owners, supply chains and forced-labour exposure.
  The public web can't show these.
- **The template** trusts nothing in advance. One agent reads public registries, the sanctions
  list owners' own sites, RDAP and the open web, then applies a written rulebook. It is strong
  on identity: does this company exist, is it active, does its website match the registry,
  is someone trying to steer the check.

Neither does the other's job well. Putting Sayari inside the template gives the template our
network view and keeps its identity checks.

## Side by side

| | sayari-kyb | AgentRun `kyb` template |
|---|---|---|
| Unit of work | A CSV of suppliers, batch | One company per run |
| Data | Sayari API: resolution, entity summary, owners (UBO) traversal, watchlist traversal, upstream supply chain, negative news, risk-factor ontology. GLEIF for parents | Public web: Companies House, EDGAR, OpenCorporates and other registries; OFAC, UN, EU and UK list owners' sites; RDAP; web search |
| Who makes the verdict | Code (`config/rules.yaml`) | The agent, following `RED-FLAGS.md`'s verdict rule. The rule is a floor: it may be stricter, never laxer |
| Where models are used | Narrow decisions D1, D2, D3, D5, D6, each with accept and reject thresholds, then a person. A bounded Haiku investigator on yellows only. Haiku memos with every cited ID checked | The whole run is one agent (balanced tier, medium effort) with `read`, `web_search`, `web_fetch`, `web_save`, `bash` (read-only) and `ask_person` |
| Ownership depth | Up to 2 hops (`max_hops`), 50% rule, sanctioned owners, state-owned owners | Directors, officers and beneficial owners where public; parents one level up |
| Supply chain | Upstream suppliers, UFLPA entities and priority-sector materials (D5) | None |
| Sanctions | Sayari's watchlist and risk codes, split into blocking and non-blocking | Screens the company and up to 10 people against the lists themselves. A list it can't reach is `not_checked`, never `no_hit` |
| Adverse media | Sayari negative news, last 24 months, D3 asks about each article | Web and court/regulator searches, each item dated, categorised and graded |
| Identity checks | Entity match (D1) and GLEIF parent match (D2) | Registry status, dissolution, insolvency, overdue filings, domain age, website vs registry, shell indicators |
| Prompt injection | Little exposure: inputs are structured API data | Explicit rules. An attempt on the company's own site is a red flag (RF19). One eval case tests it |
| Risk appetite | Fixed thresholds in config | A `risk_appetite` parameter changes each flag's severity |
| Evidence | Every finding cites Sayari entity IDs; evidence JSON per row; memos checked against the record | Every claim cites a source `S1`, `S2`, ... read in this run; JSON output schema (`kyb.schema.json`) |
| Repeatability | Offline from a committed cache: same input, same verdict, no network | Live web every run; answers can differ between runs |
| Cost | Cache replays are free; paid calls only for decisions and the investigator | Capped at $5 a run |
| Evaluation | 80 person-checked D1 and D3 cases with calibration, and 160 held-out cases | 13 end-to-end eval cases (sanctioned entity, name collision, injection in page, fuzzy alias, ...) graded by `template eval` |
| Learning | None at runtime. Thresholds and routing change through eval and PRs | Owner corrections become `corrections.md`. After 20 runs it can compile the job into a workflow that runs without the agent loop |
| Human in the loop | The cascade sends unsure answers to a person, and a person signs off the report | `ask_person` on a true tie between candidates. `escalate` verdicts go to a person |
| Operations | CLI, HTML report per batch | Console, durable runs that survive a restart, spend caps, API, triggers |

## What each could take from the other

From the template to sayari-kyb:

- Registry status checks (dissolved, insolvent, strike-off). Sayari shows status, but we don't
  act on it.
- Risk appetite as a parameter instead of fixed thresholds.
- Prompt-injection rules, once web pages come in (for example, if the investigator gets web
  access).
- `not_checked` as a separate result from `no_hit` when a source is unreachable.

From sayari-kyb to the template:

- The Sayari graph: multi-hop owners, the 50% rule, supply chain and UFLPA. This is the
  integration below.
- Code making the verdict. In a workflow, a `code` step applies the red-flag table, so the
  verdict no longer rests on the agent following a 68-line rulebook.
- Narrow decisions with thresholds (AgentRun's `judge` and `pick` steps) in place of one
  agent's judgment, measured on a checked eval set.
- Offline replay from a cache, so an eval run is free and gives the same answer every time.

## Integration plan: Sayari inside the template

1. **A Sayari MCP server** in this repo, in Python. It reuses `sayari-kyb`'s `SayariClient`
   and its cache. It exposes `sayari_resolve`, `sayari_entity`, `sayari_owners`,
   `sayari_watchlist`, `sayari_supply_chain` and `sayari_news`, each returning trimmed JSON
   with entity IDs. It listens on `127.0.0.1` behind a bearer token and reads Sayari
   credentials from its own `.env`, so AgentRun never holds the Sayari key. It is cache-only
   unless started with `--live`.
2. **AgentRun restarted with `AGENTRUN_MCP_ALLOW_LOOPBACK=1`**, then the server added in
   Settings → MCP servers.
3. **A fork of the template** (`templates/kyb-sayari/`, Apache-2.0, attribution kept), with:
   - a new rules file, `SAYARI.md`: which tool answers which step, and how to cite a Sayari
     entity ID as a source;
   - `SKILL.md` steps 1 (resolve), 3 (ownership), 4 (sanctions) and 5 (adverse media) go to
     Sayari first and fall back to the open web;
   - new red-flag rows for what only Sayari shows: a sanctioned owner 2 hops up, a UFLPA
     entity in the supply chain, a state-owned owner.
4. **Run it on the same `list_3` companies** and compare its verdicts with
   `data/output/list_3/summary.json`.

## Findings while building (2026-12-02, AgentRun 0.4.14)

- **The docs ran ahead of the CLI.** `docs/connect-tools.md` says to run
  `agentrun service install --env AGENTRUN_MCP_ALLOW_LOOPBACK=1`, but 0.4.14 refuses it:
  `--env` takes only the `AGENT_MODEL*` variables. A systemd drop-in
  (`~/.config/systemd/user/agentrun.service.d/mcp-loopback.conf`) works.
- **The template on GitHub `main` is ahead of the release.** It uses a `web_save` tool and a
  shell that 0.4.14 doesn't have, so `template validate` refuses it. The fork here starts from
  the copy bundled with 0.4.14.
- **Model names differ by harness.** pi wants `openrouter/anthropic/claude-sonnet-5.5` (with a
  dot). `claude-sonnet-5-5` is refused, with a helpful "did you mean".
- **The default model is not Claude.** With only an OpenRouter key, every tier defaults to
  `openrouter/openai/gpt-6.1-sol`. Apply's `overrides.model` sets another.
- **A low OpenRouter key limit fails the run at once.** pi asks for up to 32,000 output tokens a
  call, and OpenRouter refuses (402) when the key's remaining limit is below that. The run
  fails at its first call with no cost recorded, rather than pausing at its cap.
- **Templates install only from a public GitHub repo.** `template import` takes
  `github:owner/repo/path` alone, and there is no skills endpoint, so a local fork can't be
  installed without publishing it.
- **Their own rule meets our integration.** The template README says a package that holds
  `web_fetch` reads nothing through MCP: a hostile page could have the agent put private
  data in a URL it fetches. Adding Sayari (licensed data) to the web-reading KYB agent breaks
  that rule. `template validate` doesn't enforce it, so it's a design choice: accept the risk
  in a local prototype, or split the job into a web agent and a Sayari agent joined by a
  workflow.
- **Sayari needs the legal name.** Resolving "Bosch" returns four other entities. sayari-kyb
  resolves "Robert Bosch GmbH" (the legal name it finds first). The agent should take the
  legal name from the registry before asking Sayari.
- **On WSL, the Claude login check and the runs disagree.** The console said "signed in",
  because it found the Windows `claude` on the PATH. Runs use the Linux Claude Code AgentRun
  installs in `~/.agentrun/harnesses/claude-agent/`, which had no login, so every run failed
  as signed out until that binary ran `/login` in WSL.
- **Applying a template resets the harness.** Re-applying `kyb-sayari` to its agent set the
  harness back to the template's `pi`, though the docs say a host-set harness is kept.
- **A Claude Pro plan fits one or two KYB runs per 5-hour window.** A run takes 400k to 900k
  tokens. A run that hits the limit fails partway and its work is lost.
- **AgentRun keeps only 500-character previews of what a run read.** Checking a report's
  claims against its sources means fetching them again.
- **Corrections work as described.** A grade's words went into `corrections.md` word for
  word (commit `44f557a` in the agent's learning repo), and the next runs followed them.
