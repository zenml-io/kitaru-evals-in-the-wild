# Run `glean-enterprise-search-evals` in Kitaru

Case-specific runbook referenced by [`RUN_WITH_KITARU.md`](../../RUN_WITH_KITARU.md). Run all commands from `cases/glean-enterprise-search-evals/` unless noted otherwise.

## What this runs

- **Agent (`glean-enterprise-search-evals`):** LangGraph `StateGraph` (`document_retrieval` → `context_selection` → `synthesize_answer` → conditional `refine_query`) wrapped with `kitaru-langgraph` (`KitaruGraphRunner`), searching an 18-document multi-connector enterprise corpus (`gdoc`, `slack`, `confluence`, `jira`):
  - `v1` (`v1-legacy-search`): lexical-only search with dropped Slack child-thread citation logging, no `app:`/`from:` operator support, no per-user ACL enforcement, whole-document context dumps, and raw `DOC-XX` citations.
  - `v2` (`v2-enterprise-search`): enterprise-signal ranking (IDF + freshness + popularity + restored Slack child-thread citation signals + `app:`/`from:` operators + strict per-user ACL filtering), rank-coupled compact snippet selection (`<= 2200` chars), and grounded inline `[1]` citations.
- **Evaluators:**
  - `glean-retrieval-context` (`evaluators/retrieval_context.py`): deterministic Search + Context Selection + ACL + UX_FORMATTING + Loop Count checks (`recall_at_4`, `average_precision`, `slack_slice_recall`, `snippet_recall`, `context_size_ok`, `acl_enforced`, `citation_format_ok`, `loop_count`).
  - `glean-chat-judge` (`evaluators/chat_judge.py`): cross-provider Judge V2 evaluator (`anthropic:claude-haiku-4-5`, automatic `openai:gpt-4.1-mini` fallback) scoring `answer_quality_pass` (Correctness on synthetic / Completeness on historical / Refusal on ACL), `answer_quality_score` (1–5), `citation_precision_ok`, and `citation_recall_ok` (inspecting uncited retrieved snippets).
  - Built-ins: `kitaru/cost@1`, `kitaru/latency@1`.
- **Dataset:** 16 queries in `data/eval_set.json` (8 historical & slice-based including `app:slack` and `from:Manav`, 5 synthetic Q&A with canonical answers, and 3 per-user ACL probes).

## 0. Install case dependencies (and optional zero-key mock preview)

```bash
cd cases/glean-enterprise-search-evals
uv sync
```

For a **key-free mock preview** (`--mock --no-record`):

```bash
uv run python run.py --mode v1-legacy-search --mock --no-record
uv run python run.py --mode v2-enterprise-search --mock --no-record
```

## 1. Register `v1` and `v2` agent versions

```bash
CASE_DIR="$(pwd)"

uv run kitaru agent register glean-enterprise-search-evals \
  --command "uv run python -m glean_enterprise_search_evals.agent --mode v1-legacy-search" \
  --working-dir "$CASE_DIR" \
  --display-version "v1-legacy" \
  --description "Glean 3-tier enterprise RAG evaluation reproduction (LangGraph + KitaruGraphRunner): v1 legacy search vs. v2 enterprise-signal search + compact context selection" \
  --output json
```

Capture `AGENT_ID` and `V1_VERSION_ID`, then register `v2`:

```bash
uv run kitaru agent version register glean-enterprise-search-evals \
  --command "uv run python -m glean_enterprise_search_evals.agent --mode v2-enterprise-search" \
  --working-dir "$CASE_DIR" \
  --display-version "v2-enterprise" \
  --description "v2 enterprise search: ACLs, app:/from: operators, freshness/popularity/Slack signals, rank-coupled compact snippets, and inline [n] citations" \
  --output json
```

## 2. Register the two standalone evaluators

```bash
uv run kitaru evaluator register glean-retrieval-context \
  --script evaluators/retrieval_context.py \
  --entrypoint evaluate \
  --agent-id "$AGENT_ID" \
  --display-version "1" \
  --output json

uv run kitaru evaluator register glean-chat-judge \
  --script evaluators/chat_judge.py \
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
) > /tmp/kitaru-glean-worker.log 2>&1 &
WORKER_PID=$!
```

## 4. Record baseline `v1` sessions and freeze a Cohort

```bash
uv run python run.py \
  --mode v1-legacy-search \
  --agent-version-id "$V1_VERSION_ID" \
  --sessions-out /tmp/glean-v1-sessions.txt

uv run kitaru cohort create glean-16-queries \
  --agent glean-enterprise-search-evals \
  --sessions-file /tmp/glean-v1-sessions.txt \
  --description "Glean v1 legacy search baseline across 16 queries (historical/app:slack/from:author slices, synthetic Q&A, and per-user ACL probes)" \
  --output json
```

Capture `COHORT_VERSION_ID` from `item.version.id`.

## 5. Create and run the `v1` → `v2` Experiment

```bash
uv run kitaru experiment create glean-new-search-launch \
  --agent glean-enterprise-search-evals \
  --evaluator glean-retrieval-context@1 \
  --evaluator glean-chat-judge@1 \
  --evaluator kitaru/cost@1 \
  --evaluator kitaru/latency@1 \
  --description "Glean New Search Architecture launch gate: compare v1 legacy search vs. v2 enterprise-signal search + compact context selection across 16 queries" \
  --output json

uv run kitaru experiment run start glean-new-search-launch \
  --cohort-version "$COHORT_VERSION_ID" \
  --agent glean-enterprise-search-evals@2 \
  --baseline-evaluation-mode if-missing \
  --wait \
  --timeout 900 \
  --output json
```

## 6. Create the Launch-Doc Win/Loss Review Investigation

Glean requires every ranking launch doc to inspect contrasting queries (wins, losses, Slack slice recoveries, ACL guardrails). Pick 4 contrasting `v2` session UUIDs (`$S1`..`$S4` from `kitaru session list --agent glean-enterprise-search-evals`), create a Kitaru Investigation (`glean-launch-doc-review`), and stop the background worker:

```bash
uv run kitaru investigation create glean-launch-doc-review \
  --agent glean-enterprise-search-evals \
  --description "Glean mandatory launch-doc human review over 4 contrasting v2 sessions" \
  --session "$S1" --session "$S2" --session "$S3" --session "$S4" \
  --session-question "$S1:launch_review=Did v2 combine Launch Doc + Slack thread within compact snippet budget?" \
  --session-question "$S2:launch_review=Did v2 honor app:slack and recover the Slack thread participants?" \
  --session-question "$S3:launch_review=Did restoring Slack child-thread weighting recover SEARCH-402?" \
  --session-question "$S4:launch_review=Did v2 enforce per-user ACL filtering with zero data leakage?" \
  --output json

kill "$WORKER_PID" 2>/dev/null || true
rm -f /tmp/glean-v1-sessions.txt /tmp/kitaru-glean-worker.log
```
