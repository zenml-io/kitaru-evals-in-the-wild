# Run `databricks-genie-evals` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/databricks-genie-evals/` unless noted otherwise.

## What this runs

- **Agent (`databricks-genie-evals`):** PydanticAI agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`), querying a deterministic local SQLite enterprise warehouse (`dim_acct`, `fct_ord_ledger`, `dim_store_ops`, `hr_exec_comp`):
  - `v1` (`v1-raw-sql`): raw SQL chatbot with undocumented schema, no business-logic formulas (`is_test_acct = 0`, `stat_cd = 'SETTLED'`, cents-to-USD), guesses on ambiguous questions, and runs `run_sql` without Unity Catalog governance.
  - `v2` (`v2-governed-genie`): governed Genie Space with canonical metric definitions and few-shot SQL examples, explicit clarification/out-of-domain guardrails, and zero-trust Unity Catalog table ACLs + `EMEA` Row-Level Security enforced in Python inside `run_sql`.
- **Evaluators:**
  - `genie-sql-execution` (`evaluators/sql_execution.py`): deterministic SQL execution verifier running governed golden SQL against the exact same SQLite warehouse and comparing against the agent's executed `run_sql` rows (`exact_sql_match`, `sql_executable`, `guardrail_handled`, `governance_enforced`, `strict_enterprise_pass`).
  - `genie-answer-judge` (`evaluators/answer_judge.py`): cross-provider LLM-as-a-Judge (`anthropic:claude-haiku-4-5`, with automatic `openai:gpt-4.1-mini` fallback) scoring `llm_judge_looks_correct`, `explanation_clarity` (1–5), and `error_category` *without* hidden golden SQL results — directly measuring Databricks' LLM-judge positive bias against exact SQL execution.
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 18 representative queries in `data/queries.json` spanning `SIMPLE`, `MODERATE`, `COMPLEX`, `AMBIGUOUS`/`OUT-OF-DOMAIN`, and `SECURITY`/`RLS` workloads.
  - **Recommended fast live run:** `--limit 4` (~1 minute).
  - **Full live run:** omit `--limit` (all 18 queries).

## 0. Install case dependencies (and optional zero-key mock preview)

```bash
cd cases/databricks-genie-evals
uv sync
```

For a **key-free mock preview** (`--mock --no-record`):

```bash
uv run python run.py --mode v1-raw-sql --mock --no-record
uv run python run.py --mode v2-governed-genie --mock --no-record
```

## 1. Register `v1` and `v2` agent versions

```bash
CASE_DIR="$(pwd)"

uv run kitaru agent register databricks-genie-evals \
  --command "uv run python -m databricks_genie_evals.agent --mode v1-raw-sql" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-raw-sql" \
  --description "Databricks Genie reproduction (PydanticAI + KitaruAgent): v1 raw SQL chatbot vs. v2 governed Genie Space" \
  --tool list_schema \
  --tool run_sql \
  --output json
```

Capture `AGENT_ID` and `V1_VERSION_ID` from the JSON output, then register `v2`:

```bash
uv run kitaru agent version register databricks-genie-evals \
  --command "uv run python -m databricks_genie_evals.agent --mode v2-governed-genie" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-governed" \
  --description "v2 governed Genie Space: exact metric formulas, few-shot SQL examples, clarification guardrails, and Unity Catalog table ACL + EMEA RLS" \
  --tool list_schema \
  --tool run_sql \
  --output json
```

## 2. Register the two standalone evaluators

```bash
uv run kitaru evaluator register genie-sql-execution \
  --script evaluators/sql_execution.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register genie-answer-judge \
  --script evaluators/answer_judge.py \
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
) > /tmp/kitaru-genie-worker.log 2>&1 &
WORKER_PID=$!
```

## 4. Record baseline `v1` sessions and freeze a Cohort

```bash
uv run python run.py \
  --mode v1-raw-sql \
  --agent-version-id "$V1_VERSION_ID" \
  --sessions-out /tmp/genie-v1-sessions.txt

uv run kitaru cohort create genie-18-queries \
  --agent databricks-genie-evals \
  --sessions-file /tmp/genie-v1-sessions.txt \
  --description "Databricks Genie v1 raw SQL baseline across 18 queries (SIMPLE, MODERATE, COMPLEX, ambiguous/OOD, and Unity Catalog ACL/RLS)" \
  --output json
```

Capture `COHORT_VERSION_ID` from `item.version.id`.

## 5. Create and run the `v1` → `v2` Experiment

Pass `--tool-policy '{"default":{"type":"passthrough"}}'` so `v2` executes its governed `list_schema` and `run_sql` tools live during replay:

```bash
uv run kitaru experiment create genie-raw-vs-governed \
  --agent databricks-genie-evals \
  --evaluator genie-sql-execution@1 \
  --evaluator genie-answer-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --tool-policy '{"default":{"type":"passthrough"}}' \
  --description "Compare v1 raw SQL chatbot vs. v2 governed Genie Space on exact SQL accuracy, guardrails, Unity Catalog RLS/ACL, and LLM-judge positive bias" \
  --output json

uv run kitaru experiment run start genie-raw-vs-governed \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent databricks-genie-evals@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

## 6. Create the HITL Audit Investigation

Pick 4 contrasting `v2` sessions (e.g., `genie-06` May 2026 MoM revenue growth, `genie-12` ambiguous clarification, `genie-17` EMEA Row-Level Security, and any remaining edge case or judge-vs-SQL disagreement) and create an Investigation:

```bash
uv run kitaru investigation create genie-trust-audit \
  --agent databricks-genie-evals \
  --description "Human audit of Databricks Genie v2 governed SQL accuracy, clarification UX, Unity Catalog RLS, and LLM-judge calibration" \
  --session "$V2_SESSION_1" \
  --session-question "${V2_SESSION_1}:audit=..." \
  --output json
```

## 7. Clean up

```bash
kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/genie-v1-sessions.txt /tmp/kitaru-genie-worker.log
```
