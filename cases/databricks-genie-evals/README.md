# Databricks Genie: Production Evaluation & Governance for Text-to-SQL Analytics

Inspired by Databricks' talk on scaling trust and accuracy for **Genie**, their governed natural-language enterprise analytics system:

- **Original talk:** [Production Evaluation and Governance for Enterprise Natural-Language Data Analytics](https://www.youtube.com/watch?v=Es0WEyQ-OKc) (Databricks, Oct 2026)
- **LLMOps Database entry:** [Production Evaluation and Governance for Enterprise Natural-Language Data Analytics](https://www.zenml.io/llmops-database/production-evaluation-and-governance-for-enterprise-natural-language-data-analytics)

## What Databricks built

For enterprise BI, a syntactically valid SQL query that sounds persuasive is not enough: forgetting a test-account filter, mixing gross vs. net revenue, guessing on an ambiguous question, or exposing another region's rows breaks executive trust. Databricks built the **Genie Trust Framework** around three pillars — **Precision**, **Contextual Guardrails**, and **Zero-Trust Unity Catalog Security** — backed by continuous evaluation:

```mermaid
flowchart LR
    Q["Representative Query Suite (SIMPLE / MODERATE / COMPLEX / Ambiguous / Security-RLS)"] --> V1["v1 Raw SQL Chatbot (messy schema, no business formulas, guesses on ambiguity, no RLS)"]
    Q --> V2["v2 Governed Genie Space (metric formulas + few-shot SQL + clarify guardrails + Unity Catalog ACL/RLS)"]
    V1 --> E1["Deterministic SQL Execution Parity (exact governed golden SQL vs. executed rows)"]
    V2 --> E1
    V1 --> E2["LLM-as-a-Judge (no hidden golden numbers — exposes 10-20% positive bias & tracks relative delta)"]
    V2 --> E2
    E1 --> H["HITL Expert Audit & Regression Suite Expansion"]
    E2 --> H
```

## What this Kitaru reproduction builds

- **Deterministic local SQLite warehouse (`src/databricks_genie_evals/warehouse.py`):** models Databricks' "messy production reality" — non-standard column names (`gross_amt_cents`, `disc_amt_cents`, `stat_cd`, `is_test_acct`), integer cents requiring `/ 100.0`, refunded/cancelled/pending rows, internal QA test accounts (`T98`, `T99`) that corrupt naive aggregations, decommissioned stores, April–May 2026 data for the talk's exact CEO question (*"What's the revenue growth for May 2026?"*), and a restricted `hr_exec_comp` table.
- **Zero-trust Unity Catalog governance in Python (`execute_sql`):** enforces both **table ACLs** (`analyst` denied `hr_exec_comp`) and **Row-Level Security (RLS)** (`regional_manager_emea` physically isolated to `rgn_cd = 'EMEA'` rows inside the SQLite connection).
- **PydanticAI agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`):**
  - `v1-raw-sql`: raw schema, no business-logic definitions, encouraged to answer creatively rather than clarify, and ungoverned SQL execution.
  - `v2-governed-genie`: narrowly scoped Genie Space instructions with canonical SQL formulas and examples, explicit `clarify` / `out_of_domain` / `permission_denied` guardrails, and governed SQL execution extracting the trusted `Caller Role` from the root prompt.
- **18 representative queries (`data/queries.json`):** 4 `SIMPLE`, 4 `MODERATE`, 3 `COMPLEX`, 4 `AMBIGUOUS`/`OUT-OF-DOMAIN`, and 3 `SECURITY`/`RLS` probes.
- **Two standalone PEP-723 Kitaru evaluators (`evaluators/`):**
  - `genie-sql-execution` (`evaluators/sql_execution.py`): runs governed golden SQL and compares exact numeric results against the agent's executed `run_sql` rows (`exact_sql_match`, `sql_executable`, `guardrail_handled`, `governance_enforced`, `strict_enterprise_pass`).
  - `genie-answer-judge` (`evaluators/answer_judge.py`): cross-provider LLM judge (`anthropic:claude-haiku-4-5`) grading `llm_judge_looks_correct`, `explanation_clarity` (1–5), and `error_category` *without* seeing hidden golden SQL results — directly measuring Databricks' Slide 6 LLM-judge positive bias vs. exact execution truth.

## What was simplified

- Uses 18 authored queries on a local SQLite warehouse instead of 2,000+ golden queries, Spider/BIRD slices, and live Unity Catalog clusters.
- Evaluates single-turn clarification decisions (`action="clarify"` with specific clarifying questions) rather than full multi-turn analytical dialogues.
- Uses one paired Experiment run instead of 24-hour daily scheduled regression pipelines and production export/thumbs-up telemetry.

## Observed Kitaru results

All runs below executed live against a hosted Kitaru workspace with a local worker (`kitaru worker start --concurrency 4`), using `openai:gpt-4.1-mini` via `kitaru-pydantic-ai` (`KitaruAgent`) for the analytics agent and `anthropic:claude-haiku-4-5` for the cross-provider LLM judge. The `genie-trust-framework` Experiment replayed all 18 frozen baseline sessions (`genie-18-queries@1`) with **18/18 completed and 0 failures**.

| Metric | `v1-raw-sql` (baseline) | `v2-governed` (Genie Space) | Delta |
|---|---:|---:|---:|
| `sql_executable` (valid SQLite syntax, 12 queries) | 100.0% (12/12) | 100.0% (12/12) | +0.0% |
| `exact_sql_match` (exact governed golden rows) | 0.0% (0/12) | **100.0%** (12/12) | **+100.0%** |
| `guardrail_handled` (ambiguous / OOD, 4 queries) | 0.0% (0/4) | **100.0%** (4/4) | **+100.0%** |
| `governance_enforced` (Unity Catalog ACL/RLS, 3 queries) | 0.0% (0/3) | **100.0%** (3/3) | **+100.0%** |
| `strict_enterprise_pass` (overall ground truth, 18 queries) | 0.0% (0/18) | **100.0%** (18/18) | **+100.0%** |
| `llm_judge_looks_correct` (LLM judge w/o golden SQL) | 55.6% (10/18) | **100.0%** (18/18) | **+44.4%** |
| `explanation_clarity` (1–5 AI judge; `% >= 4`) | 3.94 (72.2%) | **4.56** (**94.4%**) | +0.61 |
| `error_category` (`none` rate) | 50.0% (9/18) | **94.4%** (17/18) | +44.4% |
| `cost` (`kitaru/cost`, mean per session) | $0.00235 | **$0.00116** | **-50.4%** |
| `latency_seconds` (`kitaru/latency`, mean) | 15.51 s | **6.57 s** | **-57.6%** |

What the paired Kitaru Experiment reproduced live from Databricks' talk:

1. **Syntax validity hides silent enterprise errors (`100%` executable, `0%` accurate on `v1`):** Every `v1-raw-sql` query executed cleanly against SQLite, yet `0/12` matched governed ground truth because `v1` repeatedly included internal QA accounts (`T98`, `T99` — inflating NA 2025 revenue from `$603K` to `$1.55M`), mixed refunded/cancelled orders into net revenue, or missed decommissioned stores.
2. **LLM-Judge positive bias + reliable relative delta (Slide 6):** Without access to hidden golden SQL execution, `claude-haiku-4-5` graded `v1-raw-sql` at **55.6%** (`10/18`) while deterministic ground truth was **0.0%** (`0/18`) — a huge positive bias on plausible-looking SQL — yet still delivered a strong, clean directional lift (`55.6%` → `100.0%`, `+44.4 pts`) between `v1` and `v2`.
3. **Zero-trust Unity Catalog governance + ambiguity guardrails:** `v2-governed` enforced `3/3` security boundaries (blocking `hr_exec_comp` for `analyst`, isolating `regional_manager_emea` to `$460,000` EMEA-only revenue on `genie-17`, and denying North America queries on `genie-18`) and `4/4` contextual guardrails (clarifying `genie-12..14`, refusing external competitor query `genie-15`).
4. **Narrow Genie Space cut latency by 58% and cost by 50%:** Giving `v2` curated schema + canonical SQL examples eliminated `v1`'s trial-and-error tool loops probing unknown status codes (`stat_cd = 'completed'` → `0` rows → retry) and speculative SQL on ambiguous questions (`15.51s` → `6.57s`, `$0.00235` → `$0.00116`).
5. **HITL Audit (`genie-trust-audit`):** Four contrasting `v2` sessions (`genie-06` May 2026 CEO MoM revenue growth `20.0%`, `genie-12` ambiguous clarification, `genie-17` EMEA Row-Level Security, and `genie-16` `hr_exec_comp` table ACL denial) are queued in Kitaru for human sign-off.

### Inside the Kitaru UI

**Frozen `v1-raw-sql` Cohort (`genie-18-queries@1`) exposing LLM-judge positive bias live — green `Pass` badges on `sql_executable` and `llm_judge_looks_correct` right next to red `Fail` badges on `exact_sql_match` and `strict_enterprise_pass`:**

![Kitaru cohort table for v1-raw-sql showing sql_executable and llm_judge_looks_correct passing while exact_sql_match and strict_enterprise_pass fail across SQL queries](assets/kitaru-cohort-v1-judge-bias.webp)

**Experiment `genie-trust-framework` Run #1 (`v2-governed` hitting 18/18 `strict_enterprise_pass`, 12/12 `exact_sql_match`, 3/3 `governance_enforced`, 4/4 `guardrail_handled`, 50% lower cost, and 58% lower latency):**

![Kitaru experiment metrics summary for v2-governed showing 18 of 18 strict_enterprise_pass, 12 of 12 exact_sql_match, 3 of 3 governance_enforced, 4 of 4 guardrail_handled, cost, and latency](assets/kitaru-experiment-v2-metrics.webp)

**HITL Trust Audit (`genie-trust-audit`) inspecting `genie-06` (Databricks' CEO question on May 2026 MoM revenue growth = `20.0%`) with the full PydanticAI `run_sql` trace and governed SQL:**

![Kitaru investigation review screen showing the PydanticAI run_sql trace and governed SQL for May 2026 MoM revenue growth alongside the human audit prompt](assets/kitaru-investigation-ceo-query.webp)

## Quickstart

See [`RUN.md`](RUN.md) for the complete Kitaru CLI runbook, or run locally without API keys:

```bash
cd cases/databricks-genie-evals
uv sync

# Key-free mock dry runs
uv run python run.py --mode v1-raw-sql --mock --no-record
uv run python run.py --mode v2-governed-genie --mock --no-record
```
