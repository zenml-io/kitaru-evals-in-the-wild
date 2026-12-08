# Run `thumbtack-workbench` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/thumbtack-workbench/` unless noted otherwise.

## What this runs

- **Agent (`thumbtack-workbench`):** LangGraph `StateGraph` wrapped with `KitaruGraphRunner`:
  - `v1` (`single-pass`): naive marketing prompt, 1 generation attempt, no retry loop.
  - `v2` (`critique-retry`): Thumbtack Workbench guardrailed prompt + bounded 3-attempt `generate → deterministic_validate → llm_review → refine` loop.
- **Evaluators:**
  - `thumbtack-deterministic-validators` (`evaluators/deterministic.py`): Python checks for char count, word count, required keywords, forbidden legal phrases, and plain prose.
  - `thumbtack-11dim-judge` (`evaluators/judge_11dim.py`): strict 11-dimension LLM judge (`>= 8.0` per dimension, never averaged) + `strict_all_passed` + 4-tier `qa_disposition`.
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 16 synthetic landing-page specs in `data/pages.json`.
  - **Recommended fast live run:** `--limit 4` (~1–2 minutes, pennies in API spend).
  - **Full live run:** omit `--limit` (all 16 pages).
- **LLM keys:** works with `OPENAI_API_KEY` + `ANTHROPIC_API_KEY` (cross-provider default: `openai:gpt-4.1-mini` generator + `anthropic:claude-haiku-4-5` judge), or with either single key alone (automatic fallback).

## 0. Install case dependencies (and optional zero-key mock preview)

```bash
cd cases/thumbtack-workbench
uv sync
```

If the user chose a **key-free mock preview** (`--mock --no-record`), run these two commands and stop:

```bash
uv run python run.py --mode single-pass --mock --no-record
uv run python run.py --mode critique-retry --mock --no-record
```

## 1. Register `v1` and `v2` agent versions

Use the case directory as `--working-dir` so the local Kitaru worker executes inside the case's `uv` project:

```bash
CASE_DIR="$(pwd)"

# Register agent + v1 (single-pass baseline)
uv run kitaru agent register thumbtack-workbench \
  --command "uv run python -m thumbtack_workbench.agent --mode single-pass" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-single-pass" \
  --description "Thumbtack Workbench landing-page generator (LangGraph)" \
  --version-description "v1 single-pass naive marketing prompt (1 attempt, no critique-retry)" \
  --output json
```

Capture from the JSON output:
- `AGENT_ID` (the parent agent UUID)
- `V1_VERSION_ID` (the v1 agent version UUID)

Register `v2` (`critique-retry`) on the same agent:

```bash
uv run kitaru agent version register thumbtack-workbench \
  --command "uv run python -m thumbtack_workbench.agent --mode critique-retry" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-critique-retry" \
  --description "v2 Workbench guardrailed prompt + 3-attempt deterministic & 11-dim critique-retry loop" \
  --output json
```

*(If `thumbtack-workbench` already exists in the workspace, inspect it with `uv run kitaru agent get thumbtack-workbench --output json` and reuse its existing `v1`/`v2` version IDs or register a fresh agent name.)*

## 2. Register the two standalone evaluators

Both scripts use PEP-723 metadata and run in isolated `uv` environments:

```bash
uv run kitaru evaluator register thumbtack-deterministic-validators \
  --script evaluators/deterministic.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register thumbtack-11dim-judge \
  --script evaluators/judge_11dim.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json
```

*(Optional sanity check before running live: `uv run kitaru evaluator test evaluators/deterministic.py --entrypoint evaluate` and `uv run kitaru evaluator test evaluators/judge_11dim.py --entrypoint evaluate`.)*

## 3. Start a local Kitaru worker with API keys exported

Hosted Kitaru delegates replays and custom evaluators to a local worker. Export repo-root `.env` (or whichever env vars hold `OPENAI_API_KEY` / `ANTHROPIC_API_KEY`) in the worker's shell and start it in the background:

```bash
(
  set -a
  [ -f ../../.env ] && source ../../.env
  set +a
  uv run kitaru worker start --concurrency 4
) > /tmp/kitaru-thumbtack-worker.log 2>&1 &
WORKER_PID=$!
```

Wait 2–3 seconds and confirm the worker is alive (`kill -0 "$WORKER_PID"`). Remember to stop `WORKER_PID` in Step 7.

## 4. Record baseline `v1` sessions and freeze a Cohort

Record the `v1` baseline (`--limit 4` for the fast run; omit `--limit` for all 16 pages):

```bash
uv run python run.py --mode single-pass --limit 4 --agent-version-id "$V1_VERSION_ID"
```

List the recorded `v1` session IDs (note: `kitaru session list --agent` expects the bare agent name, not `@1`), write them one-per-line to a file (avoids Zsh word-splitting), and freeze the Cohort:

```bash
uv run kitaru session list --agent thumbtack-workbench --output json \
  | uv run python -c 'import json, sys; data = json.load(sys.stdin); items = data.get("items", data) if isinstance(data, dict) else data; print("\n".join(str(s["id"]) for s in items))' \
  > /tmp/thumbtack-v1-sessions.txt

uv run kitaru cohort create thumbtack-v1-baseline \
  --agent thumbtack-workbench \
  --sessions-file /tmp/thumbtack-v1-sessions.txt \
  --description "Thumbtack Workbench v1 single-pass baseline pages" \
  --output json
```

**Important (`kitaru#1668`):** read `COHORT_VERSION_ID` directly from `cohort_version.id` in the JSON output above (do not rely on `cohort.latest_version`).

## 5. Create and run the `v1` → `v2` Experiment

```bash
uv run kitaru experiment create thumbtack-v1-vs-v2 \
  --agent thumbtack-workbench \
  --evaluator thumbtack-deterministic-validators@1 \
  --evaluator thumbtack-11dim-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --description "Compare v1 single-pass vs. v2 critique-retry across deterministic validators and Thumbtack's 11-dim strict judge" \
  --output json

uv run kitaru experiment run start thumbtack-v1-vs-v2 \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent thumbtack-workbench@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

Capture `EXPERIMENT_ID` and `EXPERIMENT_RUN_ID` from the JSON responses, and collect the before/after aggregates (note: `qa_disposition` is a string metric, so rely on `strict_all_passed` and the 11 numeric dimensions for aggregate pass rates).

## 6. Create the HITL Human-Audit Investigation

Thumbtack audits a sample of drafts that pass automated QA for subtle brand/legal phrasing. Pick 2–4 passing `v2` session UUIDs from the completed experiment run and create an Investigation (note the required `SESSION_UUID:KEY=TEXT` syntax on `--session-question`):

```bash
uv run kitaru investigation create thumbtack-human-audit \
  --agent thumbtack-workbench \
  --description "Post-QA human audit of passing v2 drafts for subtle legal, hedging, and local-relevance issues" \
  --session "$V2_SESSION_1" \
  --session-question "${V2_SESSION_1}:legal_hedging=Does this passing v2 draft avoid implied warranties, licensing guarantees, or false urgency?" \
  --session "$V2_SESSION_2" \
  --session-question "${V2_SESSION_2}:theme_fit=Does the copy clearly reflect its target theme and city context without sounding generic?" \
  --output json
```

## 7. Clean up and share results

Stop the background worker and clean up temp files:

```bash
kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/thumbtack-v1-sessions.txt /tmp/kitaru-thumbtack-worker.log
```

Summarize the `v1` vs. `v2` metrics (`deterministic_all_passed`, `strict_all_passed`, `brand_score`, `legal_trust_safety_score`, `dimension_alignment_score`, `cost`, `latency_seconds`) and print direct Kitaru UI links to the workspace, Experiment Run, contrasting `v1`/`v2` sessions, and `thumbtack-human-audit` Investigation.
