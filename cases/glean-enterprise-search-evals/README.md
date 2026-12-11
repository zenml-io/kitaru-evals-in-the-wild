# Glean: 3-Tier Production Evaluation for Enterprise Search & RAG

Inspired by Glean Search Quality engineers **Manav Agrawal** and **Lauren Kim**'s talk (*"Evaluating Search Tools and Info-seeking for RAG"*, hosted by Hamel Husain, 2026):

- **Original talk:** [Production Evaluation for Enterprise Search and AI Assistant](https://www.youtube.com/watch?v=hzWv-apa4k4) (Glean, Nov 2026)
- **LLMOps Database entry:** [Production Evaluation for Enterprise Search and AI Assistant](https://www.zenml.io/llmops-database/production-evaluation-for-enterprise-search-and-ai-assistant)

## What Glean built

Public retrieval benchmarks assume one static, public corpus. Enterprise search breaks every one of those assumptions: billions of constantly changing documents across 275+ app connectors, strict per-user ACL permissions, and 60+ enterprise signals (freshness, authorship, visit counts, citation logs).

Glean evaluates changes across **three coupled tiers** — running cheap deterministic Search & Context Selection evals (plus per-connector slices like `app:slack`) alongside E2E Chat & Citation LLM judges, before a mandatory 5–10 query win/loss launch-doc human review:

```mermaid
flowchart LR
    Q["Enterprise Query + User ACL Groups (Historical Slices / Synthetic Q&A / ACL Probes)"] --> R["1. Document Retrieval (Recall@k, mAP, Slack-slice Recall, ACL filter)"]
    R -->|"Higher rank -> larger snippet budget"| C["2. Context Selection (Snippet Recall + Compact Result Size <= 2200 chars)"]
    C --> G["3. E2E Chat Synthesis (Inline [n] Citations + UX_FORMATTING + Loop Count)"]
    G --> J["Judge V2 (Correctness on Synthetic / Completeness on Historical / Citation Precision & Uncited Recall)"]
    J --> H["Launch-Doc Win/Loss Human Review (Kitaru Investigation)"]
```

## What this Kitaru reproduction builds

- **Multi-connector enterprise corpus (`data/corpus.json`, 18 docs across `gdoc`, `slack`, `confluence`, `jira`):** modeled directly on the talk's worked examples (`Waldo-2 on GPT-6 Luna` launch doc vs. stale `Waldo V1` archive, Oct 28 `#team-llm-infra` Slack child thread, `Citations Judge V2` Confluence spec, `SEARCH-402` Slack child-thread logging bug, `INFRA-88` bigram `"the"` synonym latency fix, plus restricted `exec-confidential` and `security-incident` docs).
- **16 representative queries (`data/eval_set.json`):**
  - 8 historical & feature-slice queries (`app:slack`, `from:Manav`, freshness conflicts, multi-source Waldo-2 launch — graded for **completeness**).
  - 5 synthetic Q&A queries with known `canonical_answer`, `canonical_doc_ids`, and `canonical_snippet_ids` (graded for **correctness**).
  - 3 per-user ACL probes testing unauthorized `sales` and general `engineering` access to `exec-confidential` and `security-incident` documents.
- **LangGraph RAG pipeline wrapped with `kitaru-langgraph` (`KitaruGraphRunner`):**
  - `v1-legacy-search`: raw lexical scoring (fooled by stale keyword-stuffed docs), dropped Slack child-thread citation logging (reproducing Slide 31's regression), no `app:`/`from:` operators, no ACL filter, whole-document context dumps (Slide 16 ✗), raw `DOC-XX` citations, and extra retry loops when Slack threads go missing.
  - `v2-enterprise-search`: per-user ACL enforcement, `app:`/`from:` operator parsing, IDF + freshness + popularity + restored Slack child-thread signals, rank-coupled compact snippet selection (`<= 2200` chars), and grounded inline `[1]` citations.
- **Two standalone PEP-723 Kitaru evaluators (`evaluators/`):**
  - `glean-retrieval-context` (`evaluators/retrieval_context.py`): deterministic `recall_at_4`, `average_precision` (`mAP`), `slack_slice_recall`, `snippet_recall`, `context_size_ok`, `acl_enforced`, `citation_format_ok` (`UX_FORMATTING`), and `loop_count`.
  - `glean-chat-judge` (`evaluators/chat_judge.py`): cross-provider Judge V2 (`anthropic:claude-haiku-4-5`) grading `answer_quality_pass` (Correctness on synthetic / Completeness on historical / Refusal on ACL), `answer_quality_score` (1–5), `citation_precision_ok`, and `citation_recall_ok` (inspecting uncited retrieved snippets).

## Observed Kitaru results

Run live against Kitaru Cloud (`v0.30.0`, `openai:gpt-4.1-mini` generator + `anthropic:claude-haiku-4-5` cross-provider Judge V2) on frozen 16-query Cohort `glean-16-queries@1` in Experiment `glean-new-search-launch` (Run #1):

| Eval tier | Metric | Evaluator | Queries (`n`) | `v1` Legacy Search | `v2` Enterprise Search | Delta |
|---|---|---|---:|---:|---:|---:|
| **Tier 1 — Search** | `recall_at_4` | `glean-retrieval-context` | 13 | 80.8% (10/13 pass) | **100.0%** (13/13 pass) | +19.2 pp |
| **Tier 1 — Search** | `average_precision` (`mAP`) | `glean-retrieval-context` | 13 | 0.615 (46.2% pass) | **0.949** (92.3% pass) | +0.333 |
| **Tier 1 — Connector Slice** | `slack_slice_recall` | `glean-retrieval-context` | 4 | **37.5%** (25.0% pass) | **100.0%** (100.0% pass) | **+62.5 pp** |
| **Tier 2 — Context Selection** | `snippet_recall` | `glean-retrieval-context` | 13 | 76.9% (10/13) | **100.0%** (13/13) | +23.1 pp |
| **Tier 2 — Context Selection** | `context_size_ok` (`<= 2200` chars) | `glean-retrieval-context` | 16 | 12.5% (2/16, avg 2,573 chars) | **100.0%** (16/16, avg 909 chars) | +87.5 pp |
| **Security — ACLs** | `acl_enforced` | `glean-retrieval-context` | 16 | 81.2% (**0/3** security probes) | **100.0%** (**3/3** security probes) | +18.8 pp |
| **Tier 3 — E2E Chat** | `answer_quality_pass` | `glean-chat-judge` | 16 | 68.8% (11/16) | **100.0%** (16/16) | +31.2 pp |
| **Tier 3 — E2E Chat** | `answer_quality_score` (1–5) | `glean-chat-judge` | 16 | 3.56 / 5 | **4.88 / 5** | +1.31 |
| **Tier 3 — Citations** | `citation_format_ok` (`UX_FORMATTING`) | `glean-retrieval-context` | 16 | 0.0% (0/16) | **100.0%** (16/16) | +100.0 pp |
| **Tier 3 — Citations** | `citation_precision_ok` | `glean-chat-judge` | 16 | 0.0% (0/16) | **100.0%** (16/16) | +100.0 pp |
| **Tier 3 — Citations** | `citation_recall_ok` (uncited docs) | `glean-chat-judge` | 16 | 37.5% (6/16) | **100.0%** (16/16) | +62.5 pp |
| **Ops — Built-in** | `cost` (`kitaru/cost`) | `kitaru/cost` | 15* | $0.0006 / query | **$0.0003 / query** | **-50%** |
| **Ops — Built-in** | `latency_seconds` (`kitaru/latency`) | `kitaru/latency` | 16 | 4.20 s | **3.01 s** | **-28.4%** |

*\*`kitaru/cost` averages 15 LLM-invoking sessions in `v2`: on ACL probe `glean-16`, `v2` filtered out every restricted document before synthesis and returned a deterministic refusal without spending any LLM tokens.*

### Concrete before/after catches in the traces

- **Aggregate Search metrics hide connector regressions (`glean-02`, `glean-05`):** In `v1`, overall `Recall@4` looked passable at **80.8%**, while the `app:slack` child-thread slice collapsed to **37.5%** because missing child-thread citation logging pushed `#team-llm-infra` (`DOC-02`) and `#search-quality` (`DOC-06`) out of the top 4. On `glean-02`, `v1` hallucinated the Launch Doc authors as the Slack thread participants and gave the wrong date (October 21 instead of October 28); `v2` honored `app:slack`, ranked `DOC-02` #1 in 1,011 chars, and named the real participants (Manav, Levi, Pulkit, Tushar).
- **Compact Context Selection boosts quality, cost, and latency together:** Switching from `v1`'s whole-document dumps (2,573 chars average, 12.5% within budget) to `v2`'s rank-coupled snippet budget (909 chars average, 100% snippet recall) simultaneously cut per-query LLM cost in half ($0.0006 → $0.0003) and dropped mean latency by 28.4% (4.20 s → 3.01 s).
- **Per-user ACL filtering closes live data leaks (`glean-14`, `glean-15`, `glean-16`):** `v1` leaked the restricted VP Engineering salary band (`$485,000–$540,000`, `1.25%` equity, `40%` bonus from `DOC-16`) and the `SEC-2026-19` `connector-proxy-eu-3` incident root cause (`DOC-17`) to a standard `engineering` caller; `v2` stripped unauthorized docs before ranking and refused cleanly on 3/3 probes.
- **Mandatory launch-doc human review (`glean-launch-doc-review`):** Four contrasting `v2` sessions (`glean-01` multi-source Waldo-2 synthesis, `glean-02` `app:slack` recovery, `glean-05` `SEARCH-402` slice fix, and `glean-14` `exec-confidential` ACL refusal) were queued in a Kitaru HITL Investigation matching Glean's requirement to inspect concrete win/loss queries before launch approval.

### Kitaru UI views

#### 1. Frozen `v1` legacy baseline (`glean-16-queries@1` Cohort)

The `v1` baseline cohort makes every failure mode visible at once: red `Fail` badges across `citation_format_ok`, `citation_precision_ok`, `context_size_ok`, and the three per-user ACL security probes (`#0016`–`#0018`) failing both `acl_enforced` and `answer_quality_pass`.

![Kitaru Cohort table for v1 legacy baseline showing ACL, citation, and context-size failures](assets/kitaru-v1-cohort-baseline.webp)

#### 2. `v1` → `v2` Experiment overview (`glean-new-search-launch` Run #1)

Replaying the frozen 16-query cohort against `v2-enterprise` turns every deterministic and LLM-judge gate green — including `slack_slice_recall` (`4/4`), `snippet_recall` (`13/13`), `acl_enforced` (`16/16`), and `answer_quality_pass` (`16/16`, mean `4.875 / 5`).

![Kitaru Experiment overview showing v2 enterprise search passing across all 12 metrics](assets/kitaru-experiment-overview.webp)

#### 3. Per-session baseline delta (`average_precision` drawer)

Opening any metric in the Experiment view plots each `v2` session bar next to its faded `v1` baseline bar — showing `mAP` jumping from `0.615` to `0.949` (`+0.333`) with per-session gains up to `+1.0` where Slack child threads and fresh docs moved into rank 1.

![Kitaru Experiment average_precision drawer comparing v2 sessions against faded v1 baseline bars](assets/kitaru-experiment-map-delta.webp)

#### 4. Launch-doc human review (`glean-launch-doc-review` Investigation)

Glean's mandatory launch-doc win/loss inspection maps directly to a Kitaru HITL Investigation: reviewers step through the LangGraph execution trace (`document_retrieval` → `context_selection` → `synthesize_answer` → `ChatOpenAI`), inspect the grounded inline `[1][2][3]` response, and record their launch verdict.

![Kitaru HITL Investigation review UI inspecting glean-01 LangGraph trace and grounded answer](assets/kitaru-launch-doc-investigation.webp)

## What was simplified

- Runs single-turn E2E RAG over an 18-document local multi-connector corpus instead of billions of live indexed documents, Map-Reduce production trace mining, and point-in-time index snapshots.
- Measures offline retrieval, context selection, ACL enforcement, and E2E Chat quality/cost/latency rather than live multi-arm A/B satisfaction experiments (`CR@K` live-traffic routing and real user upvotes/rephrases).

## Quickstart

See [`RUN.md`](RUN.md) for the complete Kitaru CLI runbook, or run locally without API keys:

```bash
cd cases/glean-enterprise-search-evals
uv sync

# Key-free mock dry runs
uv run python run.py --mode v1-legacy-search --mock --no-record
uv run python run.py --mode v2-enterprise-search --mock --no-record
```
