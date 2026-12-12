# Run `netflix-judge-lifecycle` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/netflix-judge-lifecycle/` unless noted otherwise.

## What this runs

- **Agent (`netflix-judge-lifecycle`):** PydanticAI agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`):
  - `v1` (`single-shot`): generates one recommendation explanation with no judge gate (`status="served"`, `revision_count=0`).
  - `v2` (`judge-gated-revise`): calls the `judge_explanation` PydanticAI tool backed by the RART-aligned rubric (`rubrics/rart_tuned.yaml`), revising up to 3 times and conservatively dropping (`status="dropped"`) when a pair still fails.
- **Evaluators:**
  - `netflix-serving-policy` (`evaluators/serving_policy.py`): deterministic `serving_decision`, `policy_contract_ok` (`<= 240` chars, reference title present, clean drop), and `revision_count`.
  - `netflix-explanation-judge` (`evaluators/judge_netflix.py`): cross-provider LLM judge (`anthropic:claude-haiku-4-5`, auto-fallback `openai:gpt-4.1-mini`) grading `attribute_accuracy`, `comparison_validity`, `specificity_helpfulness`, `all_criteria_passed`, `safe_for_members`, plus Meta-Judge `reasoning_aligned` on benchmark sessions.
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 18 human-labeled benchmark explanations (`data/benchmark.json`, `dev`/`val` splits) for RART tuning + 14 fresh title pairs (`data/pairs.json`, including 4 mismatched trap pairs) for the `v1` → `v2` Experiment.

## 0. Install dependencies (and optional zero-key mock preview)

```bash
cd cases/netflix-judge-lifecycle
uv sync

# Key-free mock previews
uv run python run.py rart --mock
uv run python run.py generate --mode single-shot --mock --no-record
uv run python run.py generate --mode judge-gated-revise --mock --no-record
```

## 1. Register `v1` and `v2` agent versions

```bash
CASE_DIR="$(pwd)"

uv run kitaru agent register netflix-judge-lifecycle \
  --command "uv run python -m netflix_judge_lifecycle.agent --mode single-shot" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-1shot" \
  --description "Netflix recommendation-explanation agent (PydanticAI + KitaruAgent): v1 single-shot baseline vs v2 judge-gated revise-or-drop" \
  --output json
```

Capture `AGENT_ID` and `V1_VERSION_ID`, then register `v2` (declaring the `judge_explanation` tool):

```bash
uv run kitaru agent version register netflix-judge-lifecycle \
  --command "uv run python -m netflix_judge_lifecycle.agent --mode judge-gated-revise" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-revise" \
  --tool judge_explanation \
  --description "v2 judge-gated revise-or-drop (max 3 retries using RART-aligned rubric)" \
  --output json
```

## 2. Register the two standalone evaluators

```bash
uv run kitaru evaluator register netflix-serving-policy \
  --script evaluators/serving_policy.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register netflix-explanation-judge \
  --script evaluators/judge_netflix.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json
```

*(Optional Phase 2 RART tuning: run `uv run python run.py rart --sync-evaluator` to tune `rubrics/rart_tuned.yaml` on `dev` and sync it into `evaluators/judge_netflix.py`, then register a new evaluator version with `uv run kitaru evaluator version register netflix-explanation-judge --script evaluators/judge_netflix.py --entrypoint evaluate`.)*

## 3. Start a local Kitaru worker with API keys exported

```bash
(
  set -a
  [ -f ../../.env ] && source ../../.env
  set +a
  uv run kitaru worker start --concurrency 4
) > /tmp/kitaru-netflix-worker.log 2>&1 &
WORKER_PID=$!
```

## 4. Record baseline `v1` sessions and freeze a Cohort

```bash
uv run python run.py generate \
  --mode single-shot \
  --agent-version-id "$V1_VERSION_ID"

uv run kitaru session list --agent netflix-judge-lifecycle --limit 20 --output json \
  | uv run python -c 'import json, sys; items = json.load(sys.stdin).get("items", []); print("\n".join(str(s["id"]) for s in items[:14]))' \
  > /tmp/netflix-v1-sessions.txt

uv run kitaru cohort create netflix-14-pairs \
  --agent netflix-judge-lifecycle \
  --sessions-file /tmp/netflix-v1-sessions.txt \
  --description "Netflix v1 single-shot baseline across 14 title pairs (10 matched + 4 mismatched trap pairs)" \
  --output json
```

Capture `COHORT_VERSION_ID` from `item.version.id`.

## 5. Create and run the `v1` → `v2` Experiment

Pass `--tool-policy '{"default":{"type":"passthrough"}}'` so `v2` executes its `judge_explanation` tool live during replay:

```bash
uv run kitaru experiment create netflix-revise-or-drop \
  --agent netflix-judge-lifecycle \
  --evaluator netflix-serving-policy@1 \
  --evaluator netflix-explanation-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --tool-policy '{"default":{"type":"passthrough"}}' \
  --description "Netflix Phase 3 experiment: single-shot baseline vs judge-gated revise-or-drop across 14 title pairs" \
  --output json

uv run kitaru experiment run start netflix-revise-or-drop \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent netflix-judge-lifecycle@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

## 6. Create the Weekly HITL Drift Audit Investigation and stop the worker

Pick 4 contrasting `v2` session UUIDs (`$S1`..`$S4` from `kitaru session list --agent netflix-judge-lifecycle`), create `netflix-weekly-hitl-audit`, and stop the background worker:

```bash
uv run kitaru investigation create netflix-weekly-hitl-audit \
  --agent netflix-judge-lifecycle \
  --description "Netflix weekly HITL alignment & drift audit across 4 contrasting v2 sessions" \
  --session "$S1" --session "$S2" --session "$S3" --session "$S4" \
  --session-question "$S1:audit=Did v2 revise away attribute bleed accurately?" \
  --session-question "$S2:audit=Was the conservative drop on this mismatched pair justified?" \
  --session-question "$S3:audit=Did v2 respect the 3-retry budget and character-length policy?" \
  --session-question "$S4:audit=Does the post-hoc judge agree with human judgment on this borderline pair?" \
  --output json

kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/netflix-v1-sessions.txt /tmp/kitaru-netflix-worker.log
```
