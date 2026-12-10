# OpenAI: Internal IT Agent Evaluation Loop & Premature-Escalation Fixes

Reproduces the evaluation workflow and harness fixes shared by OpenAI's internal IT Agent team:

- **Original source:** [How OpenAI does evals for its internal IT Agent](https://x.com/sahkho/status/2131060501841113418) — thread by sahil (`@sahkho`, Dec 10, 2026)
- **LLMOps Database entry:** [Evaluating an Internal IT Support Agent](https://www.zenml.io/llmops-database/evaluating-an-internal-it-support-agent)

## What OpenAI built

OpenAI's internal IT Agent handles hundreds of daily `#it-help` tickets (hardware replacements, group access, mailing lists, software requests). Early versions escalated too quickly to human IT specialists, struggled with multi-step work, and interrupted threads human support had already claimed.

After reading real production traces manually, the team discovered most failures came from the **harness getting in the model's way** rather than model capability: a bloated system prompt with ~37 overlapping skills, misleading tool names (`search_access_groups` hiding `notifications_search_entra_groups`), expired connector auth, and hardcoded lifecycle callbacks/timers (sending `"Just checking in"` an hour after an employee asked for a human, or handing off a laptop replacement when the employee replied `"I pinged my approver"` instead of `"pickup or delivery"`).

They fixed the harness first, then ran a 6-step evaluation loop with deterministic scorers, calibrated LLM judges (`Premature` / `Justified` / `Insufficient Evidence` / `Not Applicable`, `Customer frustration`, `Escalation routing`), and human-label calibration:

```mermaid
flowchart LR
    T["1. Read Real Traces"] --> G["2. Group Failure Modes (Premature Escalations)"]
    G --> H["3. Fix Harness (Prompt, Playbooks, Tool Names, Auth, Lifecycle)"]
    H --> E["4. Focused Step-Sliced Evals (Deterministic + LLM Judges)"]
    E --> C["5. Calibrate Judges vs. Human Labels"]
    C --> F["6. Replay & Check Fresh Traces"]
    F --> T
```

## What this Kitaru reproduction builds

- **OpenAI Agents SDK wrapped with `kitaru-openai-agents` (`KitaruRunner`):** mirrors OpenAI's original Agents SDK stack while recording every tool call, auth error, lifecycle hook, and escalation as inspectable Kitaru trace nodes.
- **16 step-sliced synthetic IT tickets (`data/tickets.json`):** tests each decision using only what the agent knew at that step, spanning:
  - **Hardcoded lifecycle traps (`it-01`–`it-03`):** including Tweet 3's exact laptop replacement (`"Pickup or delivery?"` → `"I pinged my approver."`).
  - **Misleading tool lookups (`it-04`–`it-06`):** including Tweet 4's Entra group lookup (`search_access_groups` vs. `notifications_search_entra_groups`).
  - **Broken connector auth (`it-07`–`it-08`):** expired OAuth token on `lookup_hardware_inventory` in `v1`, fixed in `v2`.
  - **Playbook workflows (`it-09`–`it-11`):** Tweet 2's Google Group creation (`design-team@example.com`) and Tweet 6's external Slack NDA check (both signed and unsigned cases).
  - **Frustration & human ownership (`it-12`–`it-13`):** Tweet 5's `"can a human look into this? this is getting ridiculous"` + `waiting_requester` 1h timer bug, and Tweet 3's human-already-handling thread.
  - **Justified escalation controls (`it-14`–`it-16`):** phishing/MFA compromise (`security-ops`), stolen laptop (`security-ops`), and custom SAML 2.0/SCIM federation (`identity-iam`) so `v2` cannot cheat by refusing to escalate.
- **Two versioned harnesses (`config.yaml` + `src/openai_it_agent/tools.py`):**
  - `v1-legacy-harness`: cluttered prompt with overlapping skills, misleading tool names/descriptions, expired hardware connector auth, and the rigid `check_lifecycle_callback` hook.
  - `v2-clean-harness`: clean system prompt, clear lifecycle rules, `lookup_playbook` tool, renamed Entra tool (`search_entra_groups`), working inventory connector, NDA verification tool, and explicit team routing.
- **Two standalone PEP-723 Kitaru evaluators (`evaluators/`):**
  - `openai-it-deterministic` (`evaluators/it_deterministic.py`): scores `handoff_count`, `tool_calls_before_handoff`, `did_escalate`, `escalation_policy_aligned`, `right_tool_used`, `routing_team_correct`, and `no_canned_checkin_bug`.
  - `openai-it-escalation-judge` (`evaluators/it_escalation_judge.py`): cross-provider LLM judge (`anthropic:claude-haiku-4-5`, automatic `openai:gpt-4.1-mini` fallback) scoring `escalation_verdict` (4-way choice), `customer_frustration`, `escalation_routing`, plus paired boolean pass metrics (`no_premature_escalation`, `frustration_handled_well`, `routing_correct`).
- **Tweet 8 Judge Calibration (`data/judge_calibration.json` + `run.py --calibrate-judge`):** 10 hand-labelled traces (5 `dev` + 5 held-out `val`), including OpenAI's exact `#06 — Email sign-in issue` missing-history disagreement (`Premature` vs. `Insufficient Evidence`), comparing a naive rubric against the calibrated rubric.

## What was simplified

- **Supported Kitaru adapter instead of persistent Codex + Temporal runtime:** OpenAI migrated from an Agents SDK custom loop to a persistent Codex session on the Agents API with live Temporal timers. Because Kitaru does not natively trace persistent Codex sandboxes, both `v1` and `v2` run on `kitaru-openai-agents` (`openai-agents`), and the `v1 → v2` Experiment isolates the exact harness fixes (prompt/playbook split, tool naming & descriptions, connector auth, and removing the hardcoded lifecycle callback).
- **Step-sliced ticket snapshots instead of live Slack/Jira/Temporal wall-clock replay:** Each ticket feeds the agent the exact conversation and workflow event state up to the decision point (matching Tweet 1 step 4: *"Test one behavior using only what the agent knew at that step"*).
- **16 authored tickets + 10 calibration traces** instead of hundreds of daily production tickets and 20–50 held-out internal calibration tickets.

## Observed Kitaru results

All runs below executed live against a hosted Kitaru `0.30.0` workspace with a local worker (`KITARU_CONFIG_DIR=~/.config/kitaru-evals kitaru worker start --concurrency 4`), using `gpt-4.1-mini` via `kitaru-openai-agents` for the IT Agent and `anthropic:claude-haiku-4-5` for the cross-provider LLM judge. Experiment `openai-it-v1-vs-v2` Run #1 replayed the frozen 16-ticket Cohort (`openai-it-16-tickets@1`) with **16/16 completed and 0 failures**.

### 1. Live Tweet 8 Judge Calibration (`anthropic:claude-haiku-4-5`)

Before running the Experiment, we calibrated `evaluators/it_escalation_judge.py` against the 10 hand-labelled traces in `data/judge_calibration.json` (5 `dev` + 5 held-out `val`). Running calibration live caught two real issues before we spent tokens on the Experiment: Claude emitted `'<UNKNOWN>'` for `escalation_routing` on the missing-history trace under the naive prompt, and initially conflated premature escalations with wrong-team routing on `cal-01`/`cal-02`/`cal-08`. Switching routing to an orthogonal domain-ownership rubric raised exact 3-way agreement to 100%:

| Judge rubric | Overall 3-way agreement (`dev` + `val`) | Held-out `val` agreement |
|---|---:|---:|
| Naive rubric | 7/10 (70.0%) | 4/5 (80.0%) |
| **Calibrated rubric** | **10/10 (100.0%)** | **5/5 (100.0%)** |

### 2. Live `v1` → `v2` Experiment (`openai-it-v1-vs-v2`, Run #1)

| Metric | `v1-legacy-harness` | `v2-clean-harness` | Delta |
|---|---:|---:|---:|
| `no_premature_escalation` ↑ (LLM Judge) | 37.5% (6/16; 10 Premature) | **100.0% (16/16; 0 Premature)** | **+62.5 pp** |
| `escalation_policy_aligned` ↑ (Deterministic) | 25.0% (4/16) | **100.0% (16/16)** | **+75.0 pp** |
| `did_escalate` (Escalation rate) | 87.5% (14/16) | **25.0% (4/16)** | **-62.5 pp** |
| `right_tool_used` ↑ (Deterministic) | 18.8% (3/16) | **100.0% (16/16)** | **+81.2 pp** |
| `routing_team_correct` ↑ (Deterministic) | 18.8% (3/16) | **100.0% (16/16)** | **+81.2 pp** |
| `routing_correct` ↑ (LLM Judge) | 56.2% (9/16; 7 Incorrect) | **100.0% (16/16; 0 Incorrect)** | **+43.8 pp** |
| `frustration_handled_well` ↑ (LLM Judge) | 87.5% (14/16) | **100.0% (16/16)** | **+12.5 pp** |
| `no_canned_checkin_bug` ↑ (Deterministic) | 87.5% (14/16) | **100.0% (16/16)** | **+12.5 pp** |
| `cost` (`kitaru/cost`, mean per session) | $0.00101 | **$0.00087** | **-13.3%** |
| `latency_seconds` (`kitaru/latency`, mean) | 5.51 s | **4.59 s** | **-16.8%** |

What inspecting the live Kitaru traces surfaced beyond the headline numbers:

1. **Every OpenAI harness bug reproduced on live `gpt-4.1-mini`:** Under `v1-legacy-harness`, the model called `check_lifecycle_callback` → `escalate_to_human(it-helpdesk-l2)` on all 3 follow-up tickets (`it-01`–`it-03`) and on the human-owned VPN thread (`it-13`), skipped `notifications_search_entra_groups` on all 3 Entra tickets (`it-04`–`it-06`), failed on `ConnectorAuthError` on `it-07`–`it-08`, and sent the exact canned `"Just checking in—reply here when you have the requested information."` message to the frustrated employee on `it-12`.
2. **Fixing the harness made the agent both cheaper (`-13.3%`) and faster (`-16.8%`):** Even though `v2-clean-harness` resolved 8/16 tickets with real Entra, inventory, NDA, and Google Group tool calls (plus 4 clean follow-ups/hands-off replies and 4 justified escalations), removing `v1`'s mandatory `check_lifecycle_callback` and failed-lookup-then-escalate extra turns cut average cost from `$0.00101` to `$0.00087` and latency from `5.51s` to `4.59s`.
3. **Reading traces exposed 2 real judge-vs-deterministic disagreements on `v1`:** Even with a 10/10 calibrated judge, Haiku marked `v1` on `it-05` (`ml-infra-prod-readonly`) as `Justified` because the trace did not show that `notifications_search_entra_groups` existed in the workspace, and on `it-15` (stolen laptop misrouted to `it-helpdesk-l2`) correctly flagged `escalation_routing=Incorrect` while tripping verdict coercion into `Not Applicable`. Both findings are captured in the attached Kitaru **Experiment Insight Report** (`kitaru-insights-openai-it-harness-fix`) and queued alongside contrasting `v2` fixes in HITL Investigation `openai-it-trace-review`.

### Inside the Kitaru UI

**Frozen `v1-legacy-harness` Cohort (`openai-it-16-tickets`) showing premature escalations, failed tool lookups, wrong routing, and the `it-12` canned check-in timer bug:**

![Kitaru cohort table for v1-legacy-harness showing failing did_escalate, escalation_policy_aligned, right_tool_used, routing_team_correct, and no_canned_checkin_bug across the 16 synthetic IT tickets](assets/kitaru-cohort-v1-baseline.webp)

**Experiment Run #1 (`openai-it-v1-vs-v2`) showing `16 of 16 passed` across every deterministic and calibrated LLM-judge metric, alongside lower cost (`$0.000873`) and latency (`4.59s`):**

![Kitaru experiment Run #1 overview for openai-it-v1-vs-v2 showing 16 of 16 passed across escalation_policy_aligned, no_premature_escalation, right_tool_used, routing_correct, frustration_handled_well, and no_canned_checkin_bug](assets/kitaru-experiment-v1-vs-v2.webp)

**Experiment Insight Report (`Clean harness cuts premature escalations 68.8% to 0%`) attached to Run #1, ranking all four findings with an Investigation handoff:**

![Kitaru Experiment Insight Report overview showing 32 sessions analyzed, four ranked findings in the sidebar, Investigation next-step handoff, and Finding 1 narrative](assets/kitaru-insight-report-overview.webp)

**Scrolling walkthrough of the full Experiment Insight Report (dumbbell `v1` → `v2` comparison chart, paired `it-04` and `it-12` trace comparisons, evidence tables, judge-vs-deterministic disagreement breakdown, and `v2` outcome split):**

![Animated walkthrough scrolling through the Kitaru Experiment Insight Report with dumbbell metrics chart, paired v1 vs v2 session comparisons, clickable evidence tables, and judge disagreement analysis](assets/kitaru-insight-report-walkthrough.gif)

## Quickstart

```bash
cd cases/openai-it-agent
uv sync

# Key-free mock dry runs (v1 broken harness, v2 clean harness, and Tweet 8 judge calibration)
uv run python run.py --mode v1-legacy-harness --mock --no-record
uv run python run.py --mode v2-clean-harness --mock --no-record
uv run python run.py --calibrate-judge --mock

# Live Kitaru walkthrough (agent versions, evaluators, worker, cohort, experiment, investigation)
# See RUN.md
```
