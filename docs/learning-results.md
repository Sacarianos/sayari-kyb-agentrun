# Learning test: 25 runs, one at a time

Run on 2026-12-02 with AgentRun 0.4.14: the `kyb-sayari` agent (Claude harness, Sonnet 5.5
on a Claude Pro login, Sayari live), `list_3` rows 1 to 25 through
`scripts/run_sequential.py`. Per-run records are in `data/runs/` (gitignored: they hold
Sayari data).

## AgentRun's two claims

**1. Corrections: works as described.** After run 1 (Bosch), one grade said to raise RF26 and
RF27 for every supplier Sayari flags, and to name screening methods honestly. AgentRun
wrote it to `corrections.md` word for word, and runs 2 to 25 got it. Runs that had flagged
suppliers raised RF26/RF27 from run 2 on, where Bosch had skipped them. It may have worked
too literally: Denso got 18 RF26 flags, one per supplier.

**2. Learned workflow after 20 runs: tried, refused, stopped.** Nothing was promoted, and no
run got faster or cheaper.

| Run | What learning did | Tokens | Time |
|---|---|---|---|
| 1 to 19 | "Nothing new to keep" | about 520k (median) | about 3 min |
| 20 | Compiled the job into a workflow. **Refused by the checker**: `SHAPE_INVALID at /root/steps/5/otherwise: … must be a string` | 1,400,657 | 9.5 min |
| 21 | The one allowed revision. **Refused**: its dry run's answer missed the output schema's required fields (`subject.input.company`, `rejected_candidates[].name, why_not, sources`, …) | 1,427,809 | 8 min |
| 22 to 25 | "Nothing new to keep". Held twice, so it stops | about 470k | 2 to 7 min |

The agent's learning record ends at `merged: 1` (the correction), `dropped: checker 2,
empty 24`, `workflows: []`. Per AgentRun's rules, it compiles again only after a new
correction merges, or after 20 more runs.

What it cost: the two compile turns added about 1.8 million tokens, more than three ordinary
runs, for nothing kept. Token use per ordinary run didn't move: about 572k across the first
10 runs, 513k across the last 10.

Why it likely failed: the template's output schema is large (275 lines, many required
nested fields), and the compiler had two tries to write a workflow whose dry run fills all of
it. AgentRun's case studies show compiles on smaller jobs (merchant codes). A KYB report with
cited sources may be too big a target. There is also a second wall behind the first: the job
calls Sayari through MCP, and workflow steps can't bind MCP tools in 0.4.14
(`docs/workflow-design.md`, question 1). A draft that passed the checker would probably have
been refused there.

## Verdicts against sayari-kyb

| sayari-kyb → template | Rows |
|---|---|
| yellow → proceed_with_conditions | 15 |
| yellow → escalate | 5 |
| green → proceed_with_conditions | 4 |
| green → escalate | 1 |

- **The template never said "proceed".** Its floor is conditions. RF25 (a sanctioned party
  anywhere in Sayari's network paths) fired in 23 of 25 runs. For large groups, Sayari's
  watchlist nearly always finds a path, so RF25 at medium severity forces conditions on its
  own: Lear, Faurecia and Plastic Omnium are green in sayari-kyb and conditions here on RF25
  alone. sayari-kyb only counts sanctioned owners and listed suppliers on the paths it
  judges (Y1 to Y3), which is the tighter rule.
- **The identity calls agree.** All four rows sayari-kyb marked Y7 (unverified identity) were
  escalated here: Valeo, Panasonic Automotive and Benteler on RF06 (conflicting particulars),
  Hyundai Mobis on RF13. Different routes, mostly the same doubt.
- **The web found what Sayari's news didn't** for Bosch: the June 2026 BIS penalty (RF13).
  sayari-kyb's own report notes its run missed Huawei-related BIS listings.
- **Continental** is green in sayari-kyb and escalated here (RF06, RF15): worth a person's
  look at which is right.

## What this says about AgentRun, for this job

- Corrections are cheap, immediate and visible. That part delivers.
- The compile step is the expensive part, and on a job with a large output schema it failed
  both tries, at about three runs' cost. The "fewer tokens with every run" claim didn't hold
  here.
- RF25 needs tightening before more runs: count only current ownership within two hops, or
  sanctioned parties Sayari ties to the subject directly. A correction can say that, and a
  merged correction also restarts compiling.
