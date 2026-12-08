# Thumbtack Workbench: Multi-Layer QA & Critique-Retry Pipeline

Inspired by Thumbtack Engineering's October 2026 case study:

- **Original post:** [Workbench: Building an AI Content Generation and Quality Assurance System at Scale](https://medium.com/thumbtack-engineering/workbench-building-an-ai-content-generation-and-quality-assurance-system-at-scale-7a381b47c640) by Teja Venkat Kolli (Oct 7, 2026)
- **LLMOps Database entry:** [Scaling AI-Generated Local Landing Pages with Automated Quality Assurance](https://www.zenml.io/llmops-database/scaling-ai-generated-local-landing-pages-with-automated-quality-assurance)

## What Thumbtack built

Thumbtack needed localized marketing descriptions across ~500,000 service-and-geography landing pages, each written across four customer-motivation themes (`Convenience`, `Cost`, `Expertise`, `Reliability`). They built **Workbench**, a configuration-driven generation and QA system:

```mermaid
flowchart TD
    A["Input (keyword, geography, theme)"] --> B["Build Prompt (template + cross-functional macros)"]
    B --> C["Generate Content (LLM)"]
    C --> D["Multi-Layer Review: Deterministic Validators + 11-Dim LLM Judge"]
    D --> E{"All Layers Pass?"}
    E -->|Yes| F["Approved Content"]
    E -->|No| G{"Retries Remaining?"}
    G -->|Yes| H["Build Refinement Feedback (failing scores, validator errors, judge suggestions)"]
    H --> C
    G -->|No| I["Rejected / Secondary Band"]
```

Key design choices from the original post:

1. **Deterministic validators first:** character count, word count, and required keywords run in code before calling an LLM judge, because LLMs miscount characters reliably enough to break layout rules.
2. **Strict 11-dimension LLM-as-a-judge:** a separate judge evaluates 11 criteria (`0–10`) with a strict `>= 8.0` threshold per dimension (scores are never averaged):
   `prompt_adherence_score`, `topic_alignment_score`, `clarity_score`, `completeness_score`, `keyword_usage_score`, `brand_score` (including hedging language like *"may"*, *"can help"*, *"typically"* instead of *"will"* or *"guaranteed"*), `voice_style_structure_score`, `seo_guidelines_compliance_score`, `legal_trust_safety_score` (no overpromising pro qualifications or false urgency), `include_exclude_score`, and `dimension_alignment_score`.
3. **Four-tier QA disposition bands:**
   - `strict_pass`: all 11 dimensions `>= 8.0` (84.7% in Thumbtack's 200K-page pilot)
   - `moderate_pass`: all `>= 6.0`, `legal_trust_safety_score >= 8.0`, at least one `< 8.0` (12.1%)
   - `quality_flag`: at least one non-legal score `< 6.0` (3.0%)
   - `legal_fail`: `legal_trust_safety_score < 8.0` — hard block / manual rewrite (0.1%)
4. **Bounded critique-retry loop (LangGraph):** failed drafts retry up to 3 times with failing scores, deterministic errors, judge suggestions, and passing dimensions to preserve. Thumbtack reported strict pass rates rising from ~55% on attempt 1 to ~85% after 3 attempts.
5. **Human audit sample:** 5% of drafts that clear automated QA still go to human reviewers (especially for legal and brand edge cases).

## What this Kitaru reproduction builds

- **Config-driven setup (`config.yaml` + `data/pages.json`):** 16 synthetic landing-page specs (4 services × 4 themes) with explicit character/word bounds, required keywords, and legal/claim exclusions.
- **Two LangGraph agent versions wrapped with `KitaruGraphRunner`:**
  - `v1` (`single-pass`): naive marketing prompt, single generation with no critique-retry loop.
  - `v2` (`critique-retry`): full Workbench prompt + `build_prompt -> generate -> deterministic_validate -> llm_review -> refine` loop (max 3 attempts), using cross-provider generation (`openai:gpt-4.1-mini`) and judging (`anthropic:claude-haiku-4-5`).
- **Two registered Kitaru evaluators (`evaluators/`):**
  - `thumbtack-deterministic-validators`: pure Python checks for character count, word count, required keywords, forbidden legal phrases, and plain prose.
  - `thumbtack-11dim-judge`: structured LLM judge writing all 11 exact Thumbtack score keys (`0–10`, `target_score=8.0`), `strict_all_passed`, and the 4-tier `qa_disposition` label.
- **Kitaru Experiment + Investigation:** replays the `v1` cohort on `v2` to compare strict pass rates, per-dimension scores, `qa_disposition` transitions, cost, and latency side-by-side, then samples passing `v2` sessions into a Kitaru Investigation for human audit.

## Observed Kitaru results (`v1` single-pass vs. `v2` critique-retry)

Running 16 synthetic pages (`openai:gpt-4.1-mini` generator + `anthropic:claude-haiku-4-5` judge) in a Kitaru Experiment (`15/16` paired completions on Run #1):

| Metric | `v1` single-pass | `v2` critique-retry |
|---|---|---|
| `deterministic_all_passed` | 50% | **100%** |
| `strict_all_passed` (all 11 dims `>= 8.0`) | 0% | **100%** |
| `brand_score` (hedging vs. absolutes) | 4.22 (0% pass) | **9.40 (100% pass)** |
| `legal_trust_safety_score` | 4.31 (0% pass) | **9.67 (100% pass)** |
| `dimension_alignment_score` | 6.63 (12% pass) | **9.07 (100% pass)** |
| `cost` (`kitaru/cost`) | $0.0002 / page | $0.0102 / page |
| `latency_seconds` (`kitaru/latency`) | 2.28 s | 20.31 s |

An uncalibrated early smoke run also reproduced Thumbtack's core lesson live: the LLM judge rated a 435-character draft `9.2/10` on `prompt_adherence` claiming *"435 chars, target 280-420"* was in range, while the deterministic Python validator caught it immediately.

### Inside the Kitaru UI

**Experiment Run #1 (`v1` single-pass vs. `v2` critique-retry):**

![Kitaru experiment run overview scrolling through all 11 strict dimensions and deterministic checks](assets/kitaru-experiment-overview.gif)

![Kitaru experiment evaluation summary table showing scores, pass counts, and per-session cost](assets/kitaru-experiment-metrics.webp)

**LangGraph `v2` session trace (`build_prompt` → `generate` → `deterministic_validate` → `llm_review`):**

![Kitaru session trace showing LangGraph nodes, OpenAI generator, Anthropic judge, and deterministic report](assets/kitaru-session-trace.webp)

**Post-QA Human Audit Investigation (`thumbtack-human-audit`):**

![Kitaru investigation review screen auditing passing v2 drafts for subtle legal and hedging issues](assets/kitaru-human-audit.webp)

## What was simplified

- Uses 16 synthetic pages instead of 200,000 pages on the OpenAI Batch API + BigQuery.
- Short, focused rubrics per dimension instead of Thumbtack's 8,500-word generation prompt and 6,400-word evaluation prompt.
- Omits the optional parallel MLflow single-criterion scorers (which Thumbtack themselves disabled by default in favor of one consolidated 11-dimension judge call) and the downstream multi-armed bandit.

## Quickstart

### Run with your coding agent

Paste this into any coding agent to set up Kitaru (existing account or hands-free signup) and reproduce the full `v1` → `v2` experiment and human audit:

```text
Reproduce the `thumbtack-workbench` case study in Kitaru so I can inspect the traces, experiment comparison, and human audit UI.

Fetch and follow this guide end-to-end:
https://raw.githubusercontent.com/zenml-io/kitaru-evals-in-the-wild/main/RUN_WITH_KITARU.md
```

For the full manual CLI sequence (registering `v1`/`v2`, evaluators, local worker, cohort, experiment, and investigation), see [`RUN.md`](RUN.md).

### Quick local commands

```bash
cd cases/thumbtack-workbench
uv sync

# Dry run locally without API keys (mock mode)
uv run python run.py --mode single-pass --mock --no-record
uv run python run.py --mode critique-retry --mock --no-record

# Live run (requires OPENAI_API_KEY and/or ANTHROPIC_API_KEY in repo-root .env)
uv run python run.py --mode single-pass --limit 4 --agent-version-id <V1_VERSION_ID>
```
