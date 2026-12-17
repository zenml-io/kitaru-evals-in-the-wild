# kitaru-evals-in-the-wild

Small, runnable reproductions of production LLM evaluation setups from the [ZenML LLMOps Database](https://www.zenml.io/llmops-database), built with [Kitaru](https://github.com/zenml-io/kitaru).

Each case study lives in its own self-contained folder under `cases/` with its own `pyproject.toml`, synthetic dataset, agent, Kitaru evaluators, and README comparing what the original engineering team built against what this reproduction covers.

## Case studies

| Case study | Original team & date | Eval pattern | Status |
|---|---|---|---|
| [thumbtack-workbench](cases/thumbtack-workbench/README.md) | Thumbtack Engineering (Oct 2026) | Deterministic validators + 11-dimension strict LLM judge (`>= 8.0`, 4-tier QA bands) + LangGraph critique-retry + human audit | Done |
| [netflix-judge-lifecycle](cases/netflix-judge-lifecycle/README.md) | Netflix TechBlog (Sep 2026) | Human-grounded LLM judge lifecycle: benchmark `dev`/`val` + RART Meta-Judge & Reflector + PydanticAI judge-gated revise-or-drop + weekly HITL drift audit | Done |
| [whoop-memory-agent](cases/whoop-memory-agent/README.md) | WHOOP Engineering (2026) | Synthetic member Personas + OpenAI Agents SDK tool-call verification (`save_memory_nugget`, start/end dates) + AI metrics (1–5 Rating, Yes/No, Classification) + safety gate across 3 versions | Done |
| [openai-it-agent](cases/openai-it-agent/README.md) | OpenAI Internal IT Agent (`@sahkho`, Dec 2026) | Step-sliced `#it-help` tickets + OpenAI Agents SDK harness fixes (`v1` broken callbacks/tools/auth → `v2` clean playbooks/tools) + deterministic handoff/routing scorers + calibrated 3-judge dashboard + Experiment Insight Report | Done |
| [databricks-genie-evals](cases/databricks-genie-evals/README.md) | Databricks Genie (Oct 2026) | Local SQLite execution parity (`v1` raw SQL vs. `v2` governed Genie Space) + Unity Catalog table ACL & EMEA Row-Level Security + ambiguity/OOD guardrails + LLM-judge positive bias measurement (`kitaru-pydantic-ai`) | Done |
| [glean-enterprise-search-evals](cases/glean-enterprise-search-evals/README.md) | Glean Search Quality (Nov 2026) | 3-tier enterprise RAG evals (Document Retrieval `Recall@4`/`mAP`/`app:slack` slice + rank-coupled Context Selection + Judge V2 Correctness/Completeness/Citation Precision & uncited Recall) + per-user ACL probes + launch-doc HITL review (`kitaru-langgraph`) | Done |
| [doordash-ask-evals](cases/doordash-ask-evals/README.md) | DoorDash Engineering (June 2026) | Multi-agent Orchestrator + adaptive multi-turn LLM user simulator + pinned tool fixtures (`__tool_fixture_pack_names`) + criterion-specific Transcript View Builder + eligibility-gated rubrics + judge calibration + 3-version model-migration arc (`kitaru-langgraph`) | Done |
| [sanity-design-system-evals](cases/sanity-design-system-evals/README.md) | Sanity — PJ Onori (Aug 2026) | Design-system coding-agent evals: `v1` prose docs → `v2` structured JSON docs + system guidance → `v3` MCP chunks + `tree-sitter` TSX AST linter + spec/a11y/inline-style/responsiveness graders + blind eyeball-test judge (`kitaru-pydantic-ai`) | Done |

## Setup

### Run with your coding agent (recommended)

Paste this prompt into your coding agent (Claude Code, Codex, Gemini CLI, Cursor, OpenCode, Pi, etc.) and replace `<case-slug>` with a case from the table above (for example `thumbtack-workbench`):

```text
Reproduce the `thumbtack-workbench` case study in Kitaru so I can inspect the traces, experiment comparison, and human audit UI.

Fetch and follow this guide end-to-end:
https://raw.githubusercontent.com/zenml-io/kitaru-evals-in-the-wild/main/RUN_WITH_KITARU.md
```

The agent will install `kitaru`, connect to an existing workspace or set up a free Kitaru workspace for you, clone this repo, and follow the case's `RUN.md`.

### Manual setup

1. Copy `.env.example` to `.env` at the repository root and add `OPENAI_API_KEY` and/or `ANTHROPIC_API_KEY` (all case studies load credentials from the root `.env` automatically).
2. Connect Kitaru to your workspace (`kitaru login --output text` or `kitaru login --local`).
3. Follow `RUN.md` (or `README.md`) inside any `cases/<name>/` folder.
