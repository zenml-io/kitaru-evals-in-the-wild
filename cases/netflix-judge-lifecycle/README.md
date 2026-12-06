# Netflix: Human-Grounded LLM-as-a-Judge Lifecycle (RART)

Inspired by Netflix TechBlog's September 2026 case study and arXiv paper:

- **Original post:** [The Lifecycle of LLM-as-a-Judge: Building, Aligning, and Monitoring at Scale](https://netflixtechblog.medium.com/the-lifecycle-of-llm-as-a-judge-building-aligning-and-monitoring-at-scale-c95bd8283508) by Emma Yanyang Kong, JJ Tan, Ishan Gupta, Lars Olds, Claire Campbell, David Fagnan, Ratna Kavuri, Rohan Gosain, Veli Balin, and Minsu Jang (Sep 4, 2026)
- **LLMOps Database entry:** [Human-Grounded LLM-as-a-Judge for Recommendation Explanations](https://www.zenml.io/llmops-database/human-grounded-llm-as-a-judge-for-recommendation-explanations)

## What Netflix built

Netflix generates short recommendation explanations connecting a recommended title to a title the member previously watched. Instead of treating an LLM judge as a one-off prompt, they built a 4-phase governed lifecycle:

```mermaid
flowchart LR
    P1["1. Benchmark Data Creation (seed rubrics + human labels & rationales + grey boundary cases)"] --> P2["2. LLM Judge Development via RART (Judge + Meta-Judge reasoning check + Reflector)"]
    P2 --> P3["3. Explanation Generation + Self-Reflection Revision (Judge gate + up to 3 retries, else Drop)"]
    P3 --> P4["4. Weekly HITL Alignment & Drift Monitoring (human raters vs judge spread)"]
    P4 -->|Drift > threshold| P2
    P4 -->|Augment benchmark| P1
```

Key design ideas reproduced here:

1. **"Right answer, wrong reason" catch (Meta-Judge):** Label agreement alone is not enough when the judge's rationale feeds back to the generator. If a draft misrepresents *both* cast and genre and the judge only flags cast, the generator removes the cast claim and still ships a broken explanation. Netflix uses a **Meta-Judge** to verify reasoning agreement on agreed-fail pairs.
2. **Reasoning-Aligned Rubric Tuning (RART):** A **Reflector** revises rubric text from both label mismatches and Meta-Judge rationale mismatches, optimizing **Specificity (fail recall)**, **Pass recall**, and **Reasoning agreement** on held-out validation data.
3. **Conservative generate-judge-revise-or-drop (max 3 retries):** The aligned judge acts as both guardrail and critic. Explanations that still fail after 3 revisions are dropped rather than served.
4. **Weekly HITL drift audit:** Stratified samples (served, revised, and dropped explanations) go back to human raters to catch rubric drift and expand the benchmark.

## What this Kitaru reproduction builds

- **Synthetic catalog & human-labeled benchmark (`data/benchmark.json`):** 18 title-pair explanations split into `dev` (10) and held-out `val` (8), covering attribute bleed (coastal town vs. city), double defects (cast + genre), overstated similarity, generic word soup, and clean passes.
- **RART tuning loop (`rart.py` + `judge.py`):** tunes `seed_rubric` (`v1`) into `rubrics/rart_tuned.yaml` (`v2`) using a Meta-Judge and Reflector, then updates and registers a versioned Kitaru evaluator (`netflix-explanation-judge@1` vs. `@2`).
- **PydanticAI agent wrapped with `KitaruAgent` (`agent.py`):**
  - `v1` (`single-shot`): generates one explanation with no judge gate.
  - `v2` (`judge-gated-revise`): uses a PydanticAI `judge_explanation` tool backed by the RART-aligned rubric, revising up to 3 times and conservatively returning `status="dropped"` if it still fails.
- **Two registered Kitaru evaluators (`evaluators/`):**
  - `netflix-serving-policy`: deterministic checks (`serving_decision`, `policy_contract_ok`, `revision_count`).
  - `netflix-explanation-judge`: 3 must-have criteria (`attribute_accuracy`, `comparison_validity`, `specificity_helpfulness`), `all_criteria_passed`, `safe_for_members`, plus `judge_agrees_with_human` and Meta-Judge `reasoning_aligned` on benchmark sessions.
- **Kitaru Experiment + HITL Investigation:** replays 14 fresh title pairs (`data/pairs.json`, including 4 mismatched trap pairs) from `v1` against `v2`, then samples contrasting `v2` outputs into a Kitaru Investigation (`netflix-weekly-hitl-audit`) for human review.

## What was simplified

- Uses 18 benchmark cases and 14 fresh title pairs instead of hundreds of thousands of weekly explanations and 300-item weekly multi-rater samples.
- Single human expert rationale per benchmark item rather than 3+ raters computing `mean - 2*std` drift bands.

## Observed Kitaru results

All runs below executed live against a hosted Kitaru workspace with a local worker (`kitaru worker start --concurrency 4`), using `openai:gpt-4.1-mini` as the explanation generator and `anthropic:claude-haiku-4-5` as the judge, Meta-Judge, and Reflector.

### Phase 2: Benchmark + RART judge alignment (`netflix-explanation-judge@1` vs. `@2`)

- **Seed rubric on `dev` (10 cases):** `specificity = 100%`, `pass_recall = 75%`, `reasoning_agreement = 67%` (and `50%` on an earlier run where the judge caught only half of double-defect explanations — reproducing Netflix's "right answer, wrong reason" catch).
- **Automated RART guard check:** Iteration 1 of the automated Reflector over-tightened the rubric (`pass_recall` dropped to `0%`) and was rejected by the held-out gate. We followed Netflix's human-governed workflow by reviewing the Reflector's defect findings and registering `v2-rart-reviewed` (`rubrics/rart_tuned.yaml`) as `netflix-explanation-judge@2`.
- **Held-out `val` split (8 benchmark sessions recorded in Kitaru):** both `@1` and `@2` achieved `8/8` (`100%`) judge-to-human label agreement; the Meta-Judge caught a partial-defect rationale mismatch on 1 of the 5 fail cases under `@2`.

### Phase 3: Kitaru Experiment (`v1-1shot` vs. `v2-revise`, 14 paired sessions, 0 failures)

| Metric | `v1-1shot` (baseline) | `v2-revise` (judge-gated) | Delta |
|---|---:|---:|---:|
| `safe_for_members` (passed all 3 criteria or dropped) | 57.1% (8/14) | **85.7%** (12/14) | **+28.6%** |
| `all_criteria_passed` (served & passed all 3 criteria) | 57.1% (8/14) | **78.6%** (11/14) | **+21.4%** |
| `attribute_accuracy` (served explanations) | 85.7% (12/14) | **92.3%** (12/13) | +6.6% |
| `comparison_validity` (served explanations) | 71.4% (10/14) | **92.3%** (12/13) | **+20.9%** |
| `specificity_helpfulness` (served explanations) | 92.9% (13/14) | **100.0%** (13/13) | +7.1% |
| `policy_contract_ok` (`<= 240` chars, ref title, clean drop) | **64.3%** (9/14) | 21.4% (3/14) | **-42.9%** |
| `revision_count` (mean / max) | 0.0 / 0 | 0.5 / 3 | +0.5 |
| `cost` (mean per session) | $0.00032 | $0.00211 | 6.5x |
| `latency_seconds` (mean per session) | 2.22s | 17.22s | 7.8x |

What the paired Kitaru Experiment surfaced beyond the headline quality lift:

1. **Five of six `v1` failures were fixed or safely gated:** `v2` repaired `pair-03` (removed generic fluff), `pair-05` (explicitly marked the recommended survival story as fictional vs. the reference documentary), `pair-13` (dropped slasher overstatement), and `pair-14` (2 revisions to honestly contrast a 1960s heist with a modern legal thriller), and conservatively dropped `pair-12` (F1 vs. junior tennis).
2. **Length drift caught by the deterministic evaluator:** Adding careful qualifiers to avoid attribute bleed pushed `v2` outputs to 243–308 chars, causing `policy_contract_ok` (`<= 240` chars) to drop from 64.3% to 21.4% because the in-agent `judge_explanation` tool did not enforce the UI character limit.
3. **Prompt-only drop enforcement leaked on `pair-11`:** On the hardest trap pair (solo stand-up special vs. ensemble sitcom), `v2` used all 3 revisions and still returned `status="served"` despite failing the judge — proving why production systems enforce the drop in code rather than asking the model to self-drop.
4. **Borderline judge variance on `pair-04`:** `v2` passed its in-agent judge call on revision 1, then failed the independent post-hoc Kitaru evaluator for omitting `"independent metro"` from the newsroom setting.

### Phase 4: Weekly HITL Drift Audit (`netflix-weekly-hitl-audit`)

Four contrasting `v2` sessions (`pair-14` revised-then-served, `pair-12` conservatively dropped, `pair-11` retry-budget leak, and `pair-04` judge-variance disagreement) were queued in a Kitaru Investigation with per-session review questions so a human reviewer can decide which cases belong in the next benchmark batch.

### Inside the Kitaru UI

**Experiment Run #1 (`v1-1shot` vs. `v2-revise`, with per-session baseline diff on `all_criteria_passed`):**

![Kitaru experiment comparison showing all 10 evaluators, baseline-vs-candidate lift on all_criteria_passed, cost, latency, and revision counts](assets/kitaru-experiment-comparison.webp)

**PydanticAI `v2` session trace (`model_request` → `judge_explanation` tool → `model_request`):**

![Kitaru session trace for a v2 PydanticAI run showing the judge_explanation tool call, inputs, structured output, and evaluator verdicts](assets/kitaru-session-trace.webp)

**Per-session evaluation breakdown (passing all 3 LLM judge criteria while deterministic `policy_contract_ok` catches `length=243 > 240`):**

![Kitaru session evaluations tab showing judge rationales for attribute accuracy, comparison validity, and specificity alongside the deterministic 240-char length failure](assets/kitaru-session-evaluations.webp)

## Quickstart

```bash
cd cases/netflix-judge-lifecycle
uv sync

# Key-free mock dry runs
uv run python run.py rart --mock
uv run python run.py generate --mode single-shot --mock --no-record
uv run python run.py generate --mode judge-gated-revise --mock --no-record

# Live RART rubric tuning + evaluator sync
uv run python run.py rart --sync-evaluator

# Record baseline v1 sessions to Kitaru (requires local worker + .env keys)
uv run python run.py generate --mode single-shot --version-id <v1-agent-version-id>
```
