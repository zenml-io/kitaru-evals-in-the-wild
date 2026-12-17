# Sanity: Evaluating and Improving Design-System Use by Coding Agents

Reproduces the design-system evaluation loop, structured JSON documentation schema, MCP code chunks, and quality markers shared by Sanity:

- **Original post:** [How well do agents use your design system?](https://www.sanity.io/engineering/design-system-evals) — PJ Onori (with Lauren Ashpole, Cole Peters, and Knut Melvær at Sanity, Aug 2026)
- **LLMOps Database entry:** [Evaluating and Improving Design-System Use by Coding Agents](https://www.zenml.io/llmops-database/evaluating-and-improving-design-system-use-by-coding-agents)

## What Sanity built

Sanity found that coding agents repeatedly fumbled Sanity UI (`@sanity/ui`): hallucinating props, ignoring prose guidance, abusing inline styles, dropping accessibility attributes, and failing to build responsive layouts. Adding more Markdown prose hit a ceiling—extra text turned into noise.

Instead, Sanity built a repeatable evaluation loop that tests agents on identical UI prompts across three stages:

1. **Structured JSON documentation (`kind: "use-cases"`):** replacing loose Markdown with explicit use-cases, `recommended`/`discouraged` stances, alternatives (e.g., use `<Link>` instead of `<Button>` for navigation), and exact allowed props.
2. **Isolating documentation tests from protective tools:** running doc-only tests *without* chunks or linting first so helper tools don't hide confusing component docs.
3. **MCP assistance tools (`kind: "chunk"` + linter):** serving reusable code chunks (like `empty-state.json` with mandatory `agentDocumentBlocks` checklists) plus deterministic lint/autofix checks, and measuring build success, fixes per iteration, a11y violations, inline styles, responsiveness, token cost, and human eyeball quality.

```mermaid
flowchart LR
    T["16 Sanity UI Tasks"] --> V1["v1: Legacy Markdown Prose Docs"]
    V1 --> V2["v2: Structured JSON Docs Only (isolates doc quality)"]
    V2 --> V3["v3: JSON Docs + MCP Chunks + Deterministic TSX Linter"]
    V3 --> E["Deterministic TSX Grader (Build, A11y, Inline Styles, Responsive, Checklists) + Eyeball-Test Judge"]
    E --> H["Smoke-Detector Agent Feedback & Human Eyeball Review"]
```

## What this Kitaru reproduction builds

- **PydanticAI coding agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`):** exposes versioned toolsets so every docs lookup, chunk fetch, and lint pass appears as an inspectable Kitaru trace node:
  - `v1-prose-docs`: legacy Markdown prose prompt only (no tools).
  - `v2-json-docs`: `lookup_component_docs` serving Sanity's structured JSON schema (`kind: "use-cases"`, exact props, enums, stances, alternatives) with chunks and linting intentionally disabled.
  - `v3-docs-chunks-lint`: adds MCP-style `get_design_chunk` (`kind: "chunk"` with `agentDocumentBlocks` checklists) and `lint_sanity_ui_tsx` deterministic TSX linter.
- **16 Sanity UI interface tasks (`data/tasks.json`):** spans empty states (`empty-state.json`), navigation semantics (`button-use-case.json`), responsive 1/2/3-column card grids, accessible settings forms, icon-only filter toolbars, destructive dialogs (`tone="critical"`), `TabList`/`Tab`/`TabPanel` inspectors, and 2 tasks with *no matching chunk* (`ui-15`, `ui-16`) to verify schema generalization.
- **Two standalone PEP-723 Kitaru evaluators (`evaluators/`):**
  - `sanity-design-system-static` (`evaluators/design_system_static.py`): deterministic TSX parser scoring `build_passed`, `hallucinated_prop_count`, `a11y_violation_count`/`a11y_clean`, `inline_style_count`/`no_inline_styles`, `is_responsive`, `placeholder_replaced`, `lint_rounds_used`, and `no_fixes_needed`.
  - `sanity-design-system-judge` (`evaluators/design_system_judge.py`): cross-provider LLM judge (`anthropic:claude-haiku-4-5`, automatic `openai:gpt-4.1-mini` fallback) scoring `idiomatic_sanity_ui` (1–5), `visual_consistency` (1–5 eyeball test), `task_completeness`, and `smoke_detector_category` + `smoke_detector_clean`.
- **Two Kitaru Experiment runs on one frozen Cohort (`sanity-ui-16-tasks@1`) + Experiment Insight Report + HITL Investigation (`sanity-ui-eyeball-review`):** compares `v1 → v2` (doc isolation) and `v1 → v3` (chunks + lint), tracking quality gains alongside real `kitaru/cost@1` and `kitaru/latency@1` token tradeoffs.

## What was simplified

- **Deterministic Python TSX prop/a11y/responsiveness validator** instead of spinning up a full Node/Vite + Playwright + axe-core browser build per run.
- **PydanticAI tool-calling coding agent (`kitaru-pydantic-ai`)** instead of Sanity's experimental Claude-only sandboxed coding-agent harness.
- **16 diverse UI tasks (1 run each)** instead of Sanity's 30 repeated stochastic runs of a single dashboard prompt across Haiku/Sonnet/Opus.

## Observed Kitaru results

> Live Kitaru `0.31.0` run in progress — observed tables will be populated immediately after Experiment Runs #1 and #2 complete.

## Quickstart

```bash
cd cases/sanity-design-system-evals
uv sync

# Key-free mock dry runs across all 3 versions
uv run python run.py --mode v1-prose-docs --mock --no-record
uv run python run.py --mode v2-json-docs --mock --no-record
uv run python run.py --mode v3-docs-chunks-lint --mock --no-record

# Full live Kitaru walkthrough (see RUN.md)
```
