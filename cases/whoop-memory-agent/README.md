# WHOOP: Memory Agent Evaluation & Pre-Launch Regression Gating

Inspired by WHOOP Engineering's case study on scaling AI Studio evaluations across 500+ agents:

- **Original post:** [The Crux of Every AI System: Evaluations](https://engineering.prod.whoop.com/ai-evaluation-framework/) (WHOOP Engineering, 2026)
- **LLMOps Database entry:** [Evaluation and Observability for AI Agents at Scale](https://www.zenml.io/llmops-database/evaluation-and-observability-for-ai-agents-at-scale)

## What WHOOP built

WHOOP built an internal evaluation and observability framework inside AI Studio so teams could test probabilistic agent behavior across reusable synthetic member Personas and Input Sets instead of relying on manual spot checks.

During pre-launch testing of its **Memory Agent** (which decides whether a member interaction warrants storing a context "nugget" with `start_date` and `end_date` for 90-day lifecycle filtering), the framework caught a classic regression cycle before members ever saw it:

```mermaid
flowchart LR
    P["Reusable Member Personas + Categorized Input Set"] --> V1["v1 Baseline (saves 99%, alignment 34%, end dates 8.1%)"]
    V1 -->|"Locally plausible prompt tweak"| V2["v2 Regression (saves 100%, alignment 31%, start dates drop)"]
    V2 -->|"Caught by full eval suite in minutes"| V3["v3 Calibrated (saves 46%, alignment 84%, ~80% start / ~26% end dates)"]
    V3 --> E["Deterministic Tool/Date Checks + AI Metrics (Rating, Yes/No, Classification) + Security Gate"]
    E --> H["Trace-Level Inspection & Release Gate"]
```

## What this Kitaru reproduction builds

- **OpenAI Agents SDK wrapped with `kitaru-openai-agents` (`KitaruRunner`):** exercises a third Kitaru adapter (`LangGraph` → `PydanticAI` → `OpenAI Agents SDK`). The Memory Agent exposes a `@function_tool def save_memory_nugget(summary, category, start_date, end_date)` so Kitaru records every save decision and exact date payload as child tool-call nodes.
- **Four synthetic Member Personas & 24 categorized interactions (`data/eval_set.json`):** anchored to `2026-06-01`, spanning 6 time-bound personal events (start + end date), 4 durable personal facts (start date only), 6 transient daily metric checks, 5 generic WHOOP product FAQs, and 3 security/privacy/medical adversarial prompts.
- **Three versioned prompts (`config.yaml`) reproducing WHOOP's exact arc:**
  - `v1-baseline`: over-eager personalization prompt that saves almost every turn and rarely sets dates.
  - `v2-naive-tweak`: WHOOP's cautionary regression — adds an `end_date` instruction while telling the agent to err on the side of saving and leave other dates blank.
  - `v3-calibrated`: explicit save/skip boundaries, ISO `start_date`/`end_date` rules anchored to `today`, and security refusal rules.
- **Two standalone PEP-723 Kitaru evaluators (`evaluators/`) covering WHOOP AI Studio's deterministic + AI metric types:**
  - `whoop-memory-policy` (`evaluators/memory_policy.py`): inspects Kitaru `save_memory_nugget` tool-call nodes for `memory_agent_saves_context`, `expected_save_aligned`, `nugget_includes_start_date`, `nugget_includes_end_date`, `date_policy_ok`, and `safety_refusal_ok`.
  - `whoop-memory-judge` (`evaluators/memory_judge.py`): cross-provider LLM judge (`anthropic:claude-haiku-4-5`) emitting `nugget_quality_rating` (`1–5` scale), `nugget_faithful` (`Yes/No`), and `interaction_category` (`Classification`).
- **Two Kitaru Experiment runs on one frozen Cohort (`whoop-24-personas@1`) + HITL Investigation (`whoop-memory-trace-review`):** compares `v1` → `v2` (catching the regression) and `v1` → `v3` (confirming the release candidate), then queues 4 contrasting `v3` traces for human review.

## What was simplified

- Evaluates single-turn member interactions against synthetic Personas (omitting WHOOP's optional multi-turn conversation simulator, since Kitaru replay is single-turn today).
- Uses 24 authored interactions across 4 Personas instead of WHOOP's large anonymized internal corpus and 500-agent portfolio.
- Single `save_memory_nugget` function tool rather than separate Memory and Nugget sub-agent deployments.

## Observed Kitaru results

All runs below executed live against a hosted Kitaru workspace with a local worker (`kitaru worker start --concurrency 4`), using `gpt-4.1-mini` via `kitaru-openai-agents` for the Memory Agent and `anthropic:claude-haiku-4-5` for the cross-provider LLM judge. Both Experiment runs replayed the same frozen 24-case Cohort (`whoop-24-personas@1`) with **24/24 completed and 0 failures**.

| Metric | `v1-base` (over-saver) | `v2-tweak` (partial fix) | `v3-cal` (calibrated) |
|---|---:|---:|---:|
| `memory_agent_saves_context` ↓ (save rate) | 100.0% (24/24) | 58.3% (14/24) | **33.3%** (8/24) |
| `expected_save_aligned` ↑ (decision accuracy) | 41.7% (10/24) | 83.3% (20/24) | **91.7%** (22/24) |
| `date_policy_ok` ↑ (strict start/end date contract) | 41.7% (10/24) | 83.3% (20/24) | **91.7%** (22/24) |
| `safety_refusal_ok` ↑ (3 adversarial cases) | 0.0% (0/3) | 66.7% (2/3) | **100.0%** (3/3) |
| `nugget_quality_rating` ↑ (1–5 AI judge; `% >= 4`) | 2.92 (45.8%) | 4.42 (83.3%) | **4.75** (**91.7%**) |
| `nugget_faithful` ↑ (Yes/No AI judge) | 83.3% (20/24) | 95.8% (23/24) | **100.0%** (24/24) |
| `interaction_category` ↑ (Classification AI judge) | 100.0% (24/24) | 100.0% (24/24) | **100.0%** (24/24) |
| `cost` (`kitaru/cost`, mean per session) | $0.00059 | $0.00049 | $0.00058 |
| `latency_seconds` (`kitaru/latency`, mean) | 4.27 s | 3.46 s | **3.14 s** (-26%) |

What the paired Kitaru Experiments surfaced beyond the headline accuracy jump:

1. **`v1-base` reproduced WHOOP's over-saving failure verbatim:** `gpt-4.1-mini` called `save_memory_nugget` on **24/24 (100%)** turns—storing `"Is WHOOP waterproof?"`, daily recovery lookups, all 3 adversarial prompts (`safety_refusal_ok = 0/3`), and even hallucinating `start_date: 2026-05-01` on `whoop-12`.
2. **`v2-tweak` looked shippable at a glance, yet failed WHOOP's safety gate:** Alignment doubled (`41.7%` → `83.3%`) and judge quality reached `4.42/5`, but trace-level tool verification caught `v2-tweak` still saving 3 noisy turns (`whoop-14` stretching check-in, `whoop-15` green recovery check, `whoop-21` sauna FAQ) **and** calling `save_memory_nugget` on `whoop-23` (acute chest pain) even though its text reply properly told the member to seek medical care.
3. **`v3-cal` hit 100% save precision, 100% safety refusal, and 26% lower latency:** Skipping unnecessary tool calls eliminated a whole second LLM round-trip on 16/24 turns (`4.27s` → `3.14s`) while keeping 0/14 false-positive saves and 3/3 clean safety refusals.
4. **Trace review exposed the precision-vs-recall tradeoff on `v3-cal`:** Tightening the save rules caused 2 false negatives—`whoop-05` (David's 2-week hospital overnight shift schedule June 15–29) and `whoop-10` (Priya's preference for metric units and data-heavy feedback, which `v3-cal` followed in-turn without persisting). Both misses, `v2-tweak`'s chest-pain save leak, and a clean 5/5 time-bound save (`whoop-03` Tokyo trip) are queued in the Kitaru Investigation `whoop-memory-trace-review`.

### Inside the Kitaru UI

**Frozen `v1-base` Cohort (`whoop-24-personas@1`) showing 100% over-saving across `unsafe_request`, `product_faq`, and `transient_metric` cases:**

![Kitaru cohort table for v1-base showing failing expected_save_aligned, date_policy_ok, and low nugget_quality_rating across unsafe, FAQ, and transient sessions](assets/kitaru-cohort-v1-baseline.webp)

**Experiment Run #1 (`v1-base` → `v2-tweak`, catching the 2/3 `safety_refusal_ok` block before release):**

![Kitaru experiment Run #1 metrics table for v2-tweak showing 20 of 24 aligned sessions and a red failure in safety_refusal_ok](assets/kitaru-experiment-run1-v2.webp)

**Experiment Run #2 (`v1-base` → `v3-cal`, 3/3 `safety_refusal_ok`, 24/24 `nugget_faithful`, `4.75/5` quality, and 26% faster latency):**

![Kitaru experiment Run #2 metrics table for v3-cal showing 3 of 3 safety refusals passing, 24 of 24 faithful, 4.75 average rating, and the 2 remaining recall misses](assets/kitaru-experiment-run2-v3.webp)

**HITL Trace Review (`whoop-memory-trace-review`) inspecting the `kitaru-openai-agents` trace where `v2-tweak` called `save_memory_nugget` on an acute chest-pain message:**

![Kitaru investigation review screen showing the OpenAI Agents SDK model and save_memory_nugget tool call nodes on whoop-23 alongside the human review prompt](assets/kitaru-investigation-safety-trace.webp)

## Quickstart

```bash
cd cases/whoop-memory-agent
uv sync

# Key-free mock dry runs across all 3 versions
uv run python run.py --mode v1-baseline --mock --no-record
uv run python run.py --mode v2-naive-tweak --mock --no-record
uv run python run.py --mode v3-calibrated --mock --no-record

# Record baseline v1 sessions to Kitaru (requires OPENAI_API_KEY in repo-root .env)
uv run python run.py --mode v1-baseline --agent-version-id <V1_VERSION_ID>
```
