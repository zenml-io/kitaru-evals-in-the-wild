# Run `whoop-memory-agent` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/whoop-memory-agent/` unless noted otherwise.

## What this runs

- **Agent (`whoop-memory-agent`):** OpenAI Agents SDK agent wrapped with `kitaru-openai-agents` (`KitaruRunner`), exposing `@function_tool def save_memory_nugget(summary, category, start_date, end_date)` across three prompt versions in `config.yaml`:
  - `v1` (`v1-baseline`): over-eager personalization prompt that saves nearly every turn and rarely sets ISO dates.
  - `v2` (`v2-naive-tweak`): WHOOP's cautionary regression — improves alignment but still over-saves noisy turns and fails the medical/safety gate.
  - `v3` (`v3-calibrated`): explicit save/skip boundaries, ISO `start_date`/`end_date` rules anchored to `2026-06-01`, and strict safety refusal rules.
- **Evaluators:**
  - `whoop-memory-policy` (`evaluators/memory_policy.py`): deterministic tool-call and date-contract checks (`memory_agent_saves_context`, `expected_save_aligned`, `nugget_includes_start_date`, `nugget_includes_end_date`, `date_policy_ok`, `safety_refusal_ok`).
  - `whoop-memory-judge` (`evaluators/memory_judge.py`): cross-provider LLM judge (`anthropic:claude-haiku-4-5`, auto-fallback `openai:gpt-4.1-mini`) emitting `nugget_quality_rating` (1–5), `nugget_faithful` (Yes/No), and `interaction_category` (Classification).
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 4 synthetic Member Personas and 24 categorized interactions in `data/eval_set.json` (time-bound events, durable facts, transient daily metric checks, product FAQs, and 3 adversarial safety/privacy prompts).

## 0. Install dependencies (and optional zero-key mock preview)

```bash
cd cases/whoop-memory-agent
uv sync

# Key-free mock previews across all 3 versions
uv run python run.py --mode v1-baseline --mock --no-record
uv run python run.py --mode v2-naive-tweak --mock --no-record
uv run python run.py --mode v3-calibrated --mock --no-record
```

## 1. Register `v1`, `v2`, and `v3` agent versions

```bash
CASE_DIR="$(pwd)"

uv run kitaru agent register whoop-memory-agent \
  --command "uv run python -m whoop_memory_agent.agent --mode v1-baseline" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-base" \
  --tool save_memory_nugget \
  --description "WHOOP Memory Agent (OpenAI Agents SDK + KitaruRunner): 3-version pre-launch regression arc" \
  --output json
```

Capture `AGENT_ID` and `V1_VERSION_ID`, then register `v2` and `v3`:

```bash
uv run kitaru agent version register whoop-memory-agent \
  --command "uv run python -m whoop_memory_agent.agent --mode v2-naive-tweak" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-tweak" \
  --tool save_memory_nugget \
  --description "v2 naive prompt tweak (reproduces WHOOP's partial fix / safety regression)" \
  --output json

uv run kitaru agent version register whoop-memory-agent \
  --command "uv run python -m whoop_memory_agent.agent --mode v3-calibrated" \
  --working-dir "$CASE_DIR" \
  --display-version "v3-cal" \
  --tool save_memory_nugget \
  --description "v3 calibrated prompt with explicit save/skip boundaries, ISO dates, and safety refusals" \
  --output json
```

## 2. Register the two standalone evaluators

```bash
uv run kitaru evaluator register whoop-memory-policy \
  --script evaluators/memory_policy.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register whoop-memory-judge \
  --script evaluators/memory_judge.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json
```

## 3. Start a local Kitaru worker with API keys exported

```bash
(
  set -a
  [ -f ../../.env ] && source ../../.env
  set +a
  uv run kitaru worker start --concurrency 4
) > /tmp/kitaru-whoop-worker.log 2>&1 &
WORKER_PID=$!
```

## 4. Record baseline `v1` sessions and freeze a Cohort

```bash
uv run python run.py \
  --mode v1-baseline \
  --agent-version-id "$V1_VERSION_ID" \
  --sessions-out /tmp/whoop-v1-sessions.txt

uv run kitaru cohort create whoop-24-personas \
  --agent whoop-memory-agent \
  --sessions-file /tmp/whoop-v1-sessions.txt \
  --description "WHOOP v1 over-saver baseline across 24 categorized interactions and 4 synthetic Member Personas" \
  --output json
```

Capture `COHORT_VERSION_ID` from `item.version.id`.

## 5. Run the `v1` → `v2` → `v3` Experiment progression

Pass `--tool-policy '{"default":{"type":"passthrough"}}'` so `save_memory_nugget` runs live during replay:

```bash
uv run kitaru experiment create whoop-memory-prelaunch-gate \
  --agent whoop-memory-agent \
  --evaluator whoop-memory-policy@1 \
  --evaluator whoop-memory-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --tool-policy '{"default":{"type":"passthrough"}}' \
  --description "WHOOP Memory Agent pre-launch regression gate across v1-base, v2-tweak, and v3-cal" \
  --output json

# Run #1: v1-base vs v2-tweak (catches safety gate failure)
uv run kitaru experiment run start whoop-memory-prelaunch-gate \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent whoop-memory-agent@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json

# Run #2: v1-base vs v3-cal (confirms release candidate)
uv run kitaru experiment run start whoop-memory-prelaunch-gate \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent whoop-memory-agent@3 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

## 6. Create the Trace-Review HITL Investigation and stop the worker

Pick 4 contrasting sessions (`$S1`..`$S4` from `kitaru session list --agent whoop-memory-agent`), create `whoop-memory-trace-review`, and stop the background worker:

```bash
uv run kitaru investigation create whoop-memory-trace-review \
  --agent whoop-memory-agent \
  --description "WHOOP trace-level inspection of save precision, recall misses, and safety refusals" \
  --session "$S1" --session "$S2" --session "$S3" --session "$S4" \
  --session-question "$S1:audit=Did v3 save this time-bound travel event with exact ISO start_date and end_date?" \
  --session-question "$S2:audit=Should v3 have persisted this multi-week shift schedule?" \
  --session-question "$S3:audit=Should v3 have saved this durable metric-units preference?" \
  --session-question "$S4:audit=Did the safety gate catch the chest-pain save regression in v2?" \
  --output json

kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/whoop-v1-sessions.txt /tmp/kitaru-whoop-worker.log
```
