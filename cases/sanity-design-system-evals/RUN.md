# Run `sanity-design-system-evals` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/sanity-design-system-evals/` unless noted otherwise.

## What this runs

- **Agent (`sanity-design-system-evals`):** PydanticAI agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`):
  - `v1` (`v1-prose-docs`): legacy Markdown prose documentation (no tools).
  - `v2` (`v2-json-docs`): structured JSON docs (`lookup_component_docs`, `kind: "use-cases"`) + schema guidance (no chunks or linting).
  - `v3` (`v3-docs-chunks-lint`): structured JSON docs + MCP-style reusable code chunks (`get_design_chunk`, `kind: "chunk"` with mandatory `agentDocumentBlocks` checklists) + deterministic `tree-sitter` TSX linter (`lint_sanity_ui_tsx`).
- **Evaluators:**
  - `sanity-design-system-static` (`evaluators/design_system_static.py`): standalone PEP-723 `tree-sitter` TSX AST validator scoring `spec_conformant`, `hallucinated_prop_count`, `a11y_violation_count`, `a11y_clean`, `inline_style_count`, `no_inline_styles`, `is_responsive`, `placeholder_replaced`, `lint_rounds_used`, and `no_fixes_needed`.
  - `sanity-design-system-judge` (`evaluators/design_system_judge.py`): blind cross-provider LLM judge (`anthropic:claude-haiku-4-5`, configurable via `SANITY_JUDGE_MODEL` or evaluator param `judge_model`, with automatic `openai:gpt-4.1-mini` fallback) scoring `idiomatic_sanity_ui` (1–5), `visual_consistency` (1–5 "eyeball test"), `task_completeness`, and `smoke_detector_category` + `smoke_detector_clean`.
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 16 realistic Sanity UI interface tasks in `data/tasks.json`.
  - **Recommended fast live run:** `--limit 4` (~1–2 minutes, pennies in API spend).
  - **Full live run:** omit `--limit` (all 16 tasks across two Experiment runs on one frozen Cohort: `v1 → v2` docs isolation, then `v1 → v3` docs + chunks + lint).
- **LLM keys:** works with `OPENAI_API_KEY` + `ANTHROPIC_API_KEY`, or `OPENAI_API_KEY` alone (the judge automatically falls back to `openai:gpt-4.1-mini`).

## 0. Install case dependencies (and optional zero-key mock preview)

```bash
cd cases/sanity-design-system-evals
uv sync
```

If you chose a **key-free mock preview** (`--mock --no-record`), run these three commands and stop:

```bash
uv run python run.py --mode v1-prose-docs --mock --no-record
uv run python run.py --mode v2-json-docs --mock --no-record
uv run python run.py --mode v3-docs-chunks-lint --mock --no-record
```

## 1. Register `v1`, `v2`, and `v3` agent versions

```bash
CASE_DIR="$(pwd)"

# Register agent + v1 (legacy Markdown prose docs)
uv run kitaru agent register sanity-design-system-evals \
  --command "uv run python -m sanity_design_system_evals.agent --mode v1-prose-docs" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-prose-docs" \
  --description "Sanity UI coding agent evaluation loop (PydanticAI + KitaruAgent)" \
  --version-description "v1 legacy Markdown prose docs (no MCP tools)" \
  --output json
```

Capture `AGENT_ID` and `V1_VERSION_ID` from the JSON output, then register `v2` and `v3`:

```bash
uv run kitaru agent version register sanity-design-system-evals \
  --command "uv run python -m sanity_design_system_evals.agent --mode v2-json-docs" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-json-docs" \
  --description "v2 structured JSON docs only (lookup_component_docs; chunks & linting disabled to isolate doc quality)" \
  --output json

uv run kitaru agent version register sanity-design-system-evals \
  --command "uv run python -m sanity_design_system_evals.agent --mode v3-docs-chunks-lint" \
  --working-dir "$CASE_DIR" \
  --display-version "v3-docs-chunks-lint" \
  --description "v3 structured JSON docs + MCP reusable code chunks + deterministic TSX linter" \
  --output json
```

## 2. Register the two standalone evaluators

```bash
uv run kitaru evaluator register sanity-design-system-static \
  --script evaluators/design_system_static.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register sanity-design-system-judge \
  --script evaluators/design_system_judge.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json
```

## 3. Start a local Kitaru worker with API keys exported

```bash
(
  MAIN_ROOT="$(cd "$(git rev-parse --git-common-dir)/.." && pwd)"
  set -a
  [ -f ../../.env ] && source ../../.env
  [ -f "$MAIN_ROOT/.env" ] && source "$MAIN_ROOT/.env"
  set +a
  uv run kitaru worker start --claim agent --claim evaluator --concurrency 4
) > /tmp/kitaru-sanity-worker.log 2>&1 &
WORKER_PID=$!
```

## 4. Record baseline `v1` sessions and freeze a Cohort

Choose either the **fast 4-task run** (`--limit 4`, cohort `sanity-ui-4-tasks`) or the **full 16-task run** (omit `--limit`, cohort `sanity-ui-16-tasks`). Pass `--origin recorded` and `--limit "$RUN_COUNT"` so replays from earlier experiments never contaminate the baseline cohort:

```bash
# Fast run: RUN_COUNT=4 and add `--limit 4` to run.py; Full run: RUN_COUNT=16 and omit `--limit`
RUN_COUNT=16
COHORT_NAME="sanity-ui-${RUN_COUNT}-tasks"

uv run python run.py \
  --mode v1-prose-docs \
  --agent-version-id "$V1_VERSION_ID" \
  --limit "$RUN_COUNT"

uv run kitaru session list \
  --agent sanity-design-system-evals \
  --origin recorded \
  --limit "$RUN_COUNT" \
  --output json \
  | uv run python -c 'import json, sys; items = json.load(sys.stdin)["items"]; print("\n".join(str(s["id"]) for s in items))' \
  > /tmp/sanity-v1-sessions.txt

uv run kitaru cohort create "$COHORT_NAME" \
  --agent sanity-design-system-evals \
  --sessions-file /tmp/sanity-v1-sessions.txt \
  --description "Sanity UI v1 prose-docs baseline across ${RUN_COUNT} content-interface tasks" \
  --output json
```

Capture `COHORT_VERSION_ID` from `item.version.id` in the JSON output.

## 5. Create and run the 3-version Experiment (`v1 → v2` docs + prompt guidance, then `v1 → v3` chunks + lint)

Pass `--tool-policy '{"default":{"type":"passthrough"}}'` so `v2` and `v3` execute their docs, chunk, and linter tools live during replay:

```bash
uv run kitaru experiment create sanity-ui-docs-chunks-lint \
  --agent sanity-design-system-evals \
  --evaluator sanity-design-system-static@1 \
  --evaluator sanity-design-system-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --tool-policy '{"default":{"type":"passthrough"}}' \
  --description "Compare v1 prose docs vs. v2 structured JSON docs + system guidance vs. v3 docs + MCP chunks + TSX lint" \
  --output json

# Run #1: v1 -> v2 (structured JSON docs + system guidance without chunks/lint)
uv run kitaru experiment run start sanity-ui-docs-chunks-lint \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent sanity-design-system-evals@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json

# Run #2: v1 -> v3 (add MCP reusable chunks + deterministic linter)
uv run kitaru experiment run start sanity-ui-docs-chunks-lint \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent sanity-design-system-evals@3 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

## 6. Create the HITL "Eyeball Test" & Smoke-Detector Investigation

Sanity emphasizes that agent feedback is a smoke detector (not a dentist) and human eyeball review catches visual/copy issues automated checks miss. Queue 4 contrasting sessions from `v2`/`v3` (the questions below work for both the fast 4-task run `ui-01`–`ui-04` and the full 16-task run):

```bash
uv run kitaru investigation create sanity-ui-eyeball-review \
  --agent sanity-design-system-evals \
  --description "Human eyeball-test & agent-feedback review of contrasting Sanity UI generations" \
  --session "$SESSION_1" \
  --session-question "${SESSION_1}:empty_state=Did v3 replace all empty-state chunk placeholders with editorial-drafts copy?" \
  --session "$SESSION_2" \
  --session-question "${SESSION_2}:zero_results=Did v3 build a responsive zero-results media state without inline styles?" \
  --session "$SESSION_3" \
  --session-question "${SESSION_3}:nav_semantics=Did the component use semantic Link for /posts and /media rather than Button?" \
  --session "$SESSION_4" \
  --session-question "${SESSION_4}:responsive_stack=Did the header bar stack cleanly across mobile and desktop using responsive array props?" \
  --output json
```

## 7. Clean up

```bash
kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/sanity-v1-sessions.txt /tmp/kitaru-sanity-worker.log
```
