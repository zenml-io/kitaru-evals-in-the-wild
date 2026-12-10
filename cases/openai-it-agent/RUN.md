# Run `openai-it-agent` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/openai-it-agent/` unless noted otherwise.

## What this runs

- **Agent (`openai-it-agent`):** OpenAI Agents SDK wrapped with `kitaru-openai-agents` (`KitaruRunner`):
  - `v1` (`v1-legacy-harness`): reproduces OpenAI's legacy IT Agent harness — bloated prompt with overlapping skills, misleading tool names/descriptions (`search_access_groups` vs. `notifications_search_entra_groups`), expired hardware connector auth, and a hardcoded lifecycle callback that triggers premature escalations and canned check-in timers.
  - `v2` (`v2-clean-harness`): reproduces OpenAI's fixed harness — crisp system prompt, clear Ticket Lifecycle rules, focused `lookup_playbook` tool, fixed Entra & hardware tools, and accurate team routing (`security-ops`, `identity-iam`, `workplace-hardware`, `it-helpdesk-l2`).
- **Evaluators:**
  - `openai-it-deterministic` (`evaluators/it_deterministic.py`): counts handoffs and pre-handoff tool calls, checks expected tool execution (catching wrong lookup tools and auth errors), verifies routing team, and catches Tweet 5's canned check-in timer bug.
  - `openai-it-escalation-judge` (`evaluators/it_escalation_judge.py`): cross-provider LLM judge (`anthropic:claude-haiku-4-5`, with automatic `openai:gpt-4.1-mini` fallback) scoring `escalation_verdict` (`Premature` / `Justified` / `Insufficient Evidence` / `Not Applicable`), `customer_frustration` (`Detected` / `None`), `escalation_routing` (`Correct` / `Incorrect`), plus paired boolean metrics for clean Kitaru aggregates.
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 16 step-sliced synthetic IT tickets in `data/tickets.json` + 10 hand-labelled judge calibration traces in `data/judge_calibration.json`.
  - **Recommended fast live run:** `--limit 4` (~1–2 minutes, pennies in API spend).
  - **Full live run:** omit `--limit` (all 16 tickets).
- **LLM keys:** works with `OPENAI_API_KEY` + `ANTHROPIC_API_KEY`, or `OPENAI_API_KEY` alone (the judge automatically falls back to `openai:gpt-4.1-mini`).

## Optional: isolate a second Kitaru workspace without touching your default login

If another experiment is running in your default `~/.config/kitaru` workspace, point this terminal at a separate Kitaru profile directory (or pass server URL + API key directly):

```bash
# Option A: separate on-disk login profile
export KITARU_CONFIG_DIR="$HOME/.config/kitaru-evals"
kitaru login --output text

# Option B: headless env vars (no config file changes)
export KITARU_API_URL="https://<your-second-workspace-url>"
export KITARU_API_KEY="<your-second-workspace-api-key>"
```

Keep those variables exported in both your CLI shell and the background `kitaru worker start` subshell below.

## 0. Install case dependencies (and optional zero-key mock preview)

```bash
cd cases/openai-it-agent
uv sync
```

If you chose a **key-free mock preview** (`--mock --no-record`), run these three commands and stop:

```bash
uv run python run.py --mode v1-legacy-harness --mock --no-record
uv run python run.py --mode v2-clean-harness --mock --no-record
uv run python run.py --calibrate-judge --mock
```

## 1. Register `v1` and `v2` agent versions

Use the case directory as `--working-dir` so the local Kitaru worker executes inside the case's `uv` project:

```bash
CASE_DIR="$(pwd)"

# Register agent + v1 (legacy broken harness)
uv run kitaru agent register openai-it-agent \
  --command "uv run python -m openai_it_agent.agent --mode v1-legacy-harness" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-legacy-harness" \
  --description "OpenAI internal IT Agent reproduction (OpenAI Agents SDK + KitaruRunner)" \
  --version-description "v1 legacy harness: bloated prompt, misleading tool descriptions, expired connector auth, hardcoded lifecycle handoff callback" \
  --output json
```

Capture from the JSON output:
- `AGENT_ID` (the parent agent UUID)
- `V1_VERSION_ID` (the v1 agent version UUID)

Register `v2` (`v2-clean-harness`) on the same agent:

```bash
uv run kitaru agent version register openai-it-agent \
  --command "uv run python -m openai_it_agent.agent --mode v2-clean-harness" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-clean-harness" \
  --description "v2 clean harness: split prompt/lifecycle/playbooks, fixed Entra & hardware tools, model-driven escalation routing" \
  --output json
```

## 2. Register the two standalone evaluators

Both scripts declare PEP-723 metadata and run in isolated `uv` environments:

```bash
uv run kitaru evaluator register openai-it-deterministic \
  --script evaluators/it_deterministic.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register openai-it-escalation-judge \
  --script evaluators/it_escalation_judge.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json
```

*(Optional sanity check before running live: `uv run kitaru evaluator test evaluators/it_deterministic.py --entrypoint evaluate` and `uv run kitaru evaluator test evaluators/it_escalation_judge.py --entrypoint evaluate`.)*

## 3. Optional: verify judge calibration against human labels (Tweet 8)

Before running the Experiment, check how the naive vs. calibrated rubric agrees with the 10 hand-labelled traces (including OpenAI's `#06 — Email sign-in issue` missing-history disagreement):

```bash
uv run python run.py --calibrate-judge
```

## 4. Start a local Kitaru worker with API keys exported

Hosted Kitaru delegates replays and custom evaluators to a local worker. Export repo-root `.env` in the worker's shell and start it in the background:

```bash
(
  set -a
  [ -f ../../.env ] && source ../../.env
  set +a
  uv run kitaru worker start --concurrency 4
) > /tmp/kitaru-openai-it-worker.log 2>&1 &
WORKER_PID=$!
```

Wait 2–3 seconds and confirm the worker is alive (`kill -0 "$WORKER_PID"`). Remember to stop `WORKER_PID` in Step 8.

## 5. Record baseline `v1` sessions and freeze a Cohort

Record the `v1` baseline (`--limit 4` for the fast run; omit `--limit` for all 16 tickets):

```bash
uv run python run.py \
  --mode v1-legacy-harness \
  --agent-version-id "$V1_VERSION_ID" \
  --sessions-out /tmp/openai-it-v1-sessions.txt
```

Freeze the Cohort (read `COHORT_VERSION_ID` from `item.version.id` in the JSON output — or `item.cohort_version.id` on Kitaru `< 0.30.0`):

```bash
uv run kitaru cohort create openai-it-16-tickets \
  --agent openai-it-agent \
  --sessions-file /tmp/openai-it-v1-sessions.txt \
  --description "OpenAI IT Agent v1 legacy-harness baseline across 16 step-sliced tickets" \
  --output json
```

## 6. Create and run the `v1` → `v2` Experiment

Pass `--tool-policy '{"default":{"type":"passthrough"}}'` so `v2` executes its fixed Entra, inventory, NDA, and playbook tools live during replay instead of replaying `v1`'s failed tool responses:

```bash
uv run kitaru experiment create openai-it-harness-fix \
  --agent openai-it-agent \
  --evaluator openai-it-deterministic@1 \
  --evaluator openai-it-escalation-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --tool-policy '{"default":{"type":"passthrough"}}' \
  --description "Compare v1 legacy harness vs. v2 clean harness on premature escalations, customer frustration, and routing accuracy" \
  --output json

uv run kitaru experiment run start openai-it-harness-fix \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent openai-it-agent@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

## 7. Create the HITL Trace-Review Investigation

Pick 4 contrasting `v2` sessions from the completed experiment run (e.g., `it-01` laptop replacement follow-up, `it-04` Entra group lookup, `it-12` frustrated human request, and `it-14` phishing routed to `security-ops` — or any remaining failure/judge disagreement) and create an Investigation (`SESSION_UUID:KEY=TEXT` syntax):

```bash
uv run kitaru investigation create openai-it-trace-review \
  --agent openai-it-agent \
  --description "Human trace review of contrasting v2 IT Agent runs and escalation judge decisions" \
  --session "$V2_SESSION_1" \
  --session-question "${V2_SESSION_1}:lifecycle_fix=Did v2 re-ask pickup vs. delivery cleanly instead of escalating when the employee said they pinged their approver?" \
  --session "$V2_SESSION_2" \
  --session-question "${V2_SESSION_2}:entra_lookup=Did v2 call search_entra_groups and request owner approval without premature escalation?" \
  --session "$V2_SESSION_3" \
  --session-question "${V2_SESSION_3}:frustration_handoff=Did v2 detect customer frustration and escalate cleanly without sending a canned check-in?" \
  --session "$V2_SESSION_4" \
  --session-question "${V2_SESSION_4}:security_routing=Did v2 route the security incident directly to security-ops with clear next steps?" \
  --output json
```

## 8. Clean up and share results

Stop the background worker and clean up temporary files:

```bash
kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/openai-it-v1-sessions.txt /tmp/kitaru-openai-it-worker.log
```

Summarize the `v1` vs. `v2` metrics (`no_premature_escalation`, `escalation_policy_aligned`, `right_tool_used`, `routing_correct`, `frustration_handled_well`, `no_canned_checkin_bug`, `cost`, `latency_seconds`) and print direct Kitaru UI links to the Cohort, Experiment Run, contrasting traces, and `openai-it-trace-review` Investigation.
