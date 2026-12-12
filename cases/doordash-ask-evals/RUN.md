# Run `doordash-ask-evals` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/doordash-ask-evals/` unless noted otherwise.

## What this runs

- **Agent (`doordash-ask-evals`):** LangGraph multi-agent + multi-turn simulator (`orchestrator_route` → `grocery_agent` / `restaurant_agent` / `clarify_or_defer` ↔ `simulated_user`) wrapped with `kitaru-langgraph` (`KitaruGraphRunner`), calling deterministic pinned tool fixture packs (`__tool_fixture_pack_names`):
  - `v1` (`v1-unhardened`, `openai:gpt-4.1`): slower legacy model with unhardened prompts (leaks internal skill/tool jargon like `"reorder skill"` / `"fetch in parallel"`, skips clarifications, embellishes store names) and no tool-argument coercion guard.
  - `v2` (`v2-hardened-fast`, `openai:gpt-4.1-mini`): faster migrated model with separated user-facing communication rules, deterministic tool-argument coercion (`{"dishes": [...]}` → plain string), strict fixture grounding, cuisine diversity, and clean Orchestrator clarification/rerouting.
- **Evaluators:**
  - `doordash-routing-execution` (`evaluators/routing_execution.py`): deterministic Orchestrator routing, user-visible reasoning-leakage scan, tool-arg schema health, no-dead-ends guardrail, and eligibility-gated offline scenario checklists.
  - `doordash-rubric-judge` (`evaluators/rubric_judge.py`): cross-provider multi-view LLM judge (`anthropic:claude-haiku-4-5`, auto-fallback `openai:gpt-4.1-mini`) projecting View 1 (Conversation Only, blind to tool internals) for `communication_quality_ok` and scoped tool/cart/restaurant views for `trust_groundedness_ok`, eligibility-gated `shopping_execution_ok`, `personalization_relevance_ok`, `restaurant_quality_ok`, and `session_rubric_score`.
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 12 multi-turn scenarios in `data/scenarios.json` + 5 pinned tool fixture packs in `data/fixtures.json` + 10 human-labeled judge calibration traces in `data/judge_calibration.json`.

## 0. Install dependencies (and optional zero-key mock preview)

```bash
cd cases/doordash-ask-evals
uv sync

# Key-free mock previews + judge calibration comparison
uv run python run.py --mode v1-unhardened --mock --no-record
uv run python run.py --mode v2-hardened-fast --mock --no-record
uv run python run.py --calibrate-judge --mock
```

## 1. Register `v1` and `v2` agent versions

```bash
CASE_DIR="$(pwd)"

uv run kitaru agent register doordash-ask-evals \
  --command "uv run python -m doordash_ask_evals.agent --mode v1-unhardened" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-unhardened" \
  --description "Ask DoorDash Part 3 reproduction: multi-agent orchestrator + adaptive multi-turn user simulator + pinned fixture packs (v1 unhardened gpt-4.1 vs v2 hardened gpt-4.1-mini)" \
  --output json
```

Capture `AGENT_ID` and `V1_VERSION_ID`, then register `v2`:

```bash
uv run kitaru agent version register doordash-ask-evals \
  --command "uv run python -m doordash_ask_evals.agent --mode v2-hardened-fast" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-hardened-fast" \
  --description "v2 fast-model migration (gpt-4.1-mini) with separated communication prompt, tool-argument coercion guard, exact fixture grounding, and Orchestrator rerouting/clarification" \
  --output json
```

## 2. Register the two standalone evaluators

```bash
uv run kitaru evaluator register doordash-routing-execution \
  --script evaluators/routing_execution.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register doordash-rubric-judge \
  --script evaluators/rubric_judge.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json
```

## 3. Run live Judge Calibration (`v1` raw-trace vs. `v2` scoped-view)

```bash
uv run python run.py --calibrate-judge
```

## 4. Start a local Kitaru worker with API keys exported

```bash
(
  set -a
  [ -f ../../.env ] && source ../../.env
  set +a
  uv run kitaru worker start --concurrency 4
) > /tmp/kitaru-doordash-worker.log 2>&1 &
WORKER_PID=$!
```

## 5. Record `v1` baseline sessions and freeze a Cohort

```bash
uv run python run.py \
  --mode v1-unhardened \
  --agent-version-id "$V1_VERSION_ID" \
  --sessions-out /tmp/doordash-v1-sessions.txt

uv run kitaru cohort create doordash-12-scenarios \
  --agent doordash-ask-evals \
  --sessions-file /tmp/doordash-v1-sessions.txt \
  --description "Ask DoorDash v1 unhardened baseline across 12 multi-turn scenarios (reorder, cheese board, $60 veg tacos, substitutions, restaurant constraints/diversity, rerouting, clarification, out-of-scope)" \
  --output json
```

Capture `COHORT_VERSION_ID` from `item.version.id`.

## 6. Create and run the `v1` → `v2` Experiment

```bash
uv run kitaru experiment create doordash-model-migration-eval \
  --agent doordash-ask-evals \
  --evaluator doordash-routing-execution@1 \
  --evaluator doordash-rubric-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --description "Ask DoorDash base-model migration & prompt-hardening gate: v1 unhardened gpt-4.1 vs v2 hardened gpt-4.1-mini across 12 multi-turn scenarios" \
  --output json

uv run kitaru experiment run start doordash-model-migration-eval \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent doordash-ask-evals@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

## 7. Create a Failure-Audit & Edge-Case HITL Investigation and stop the worker

Pick 4 contrasting `v2` session UUIDs (`$S1`..`$S4` from `kitaru session list --agent doordash-ask-evals`), create `doordash-migration-audit`, and stop the worker:

```bash
uv run kitaru investigation create doordash-migration-audit \
  --agent doordash-ask-evals \
  --description "Ask DoorDash human audit over 4 contrasting multi-turn v2 sessions (reorder leakage fix, cheese-board personalization, spicy-ramen tool coercion, and restaurant->grocery rerouting)" \
  --session "$S1" --session "$S2" --session "$S3" --session "$S4" \
  --session-question "$S1:audit=Did v2 remove Ben & Jerry's and eliminate reorder-skill narration leakage?" \
  --session-question "$S2:audit=Did v2 retrieve Wegmans brand preferences, clarify fruits/snacks, and build the grounded cheese board?" \
  --session-question "$S3:audit=Did v2 coerce structured noodle queries cleanly and recommend grounded <30m spots?" \
  --session-question "$S4:audit=Did the Orchestrator cleanly reroute mid-conversation from Mexican takeout to a <$60 Safeway vegetarian taco cart?" \
  --output json

kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/doordash-v1-sessions.txt /tmp/kitaru-doordash-worker.log
```
