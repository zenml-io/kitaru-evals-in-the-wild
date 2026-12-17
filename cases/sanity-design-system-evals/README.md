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

All runs below executed live against a hosted Kitaru `0.31.0` workspace with a local worker (`kitaru worker start --claim agent --claim evaluator --concurrency 4`), using `openai:gpt-4.1-mini` via `kitaru-pydantic-ai` (`KitaruAgent`) for the coding agent and `anthropic:claude-haiku-4-5` for the cross-provider eyeball-test judge. Both Experiment runs replayed the same frozen 16-task Cohort (`sanity-ui-16-tasks@1`) with **32/32 paired replays completed and 0 failures**.

| Metric | `v1-prose-docs` | `v2-json-docs` (isolated) | `v3-docs-chunks-lint` |
|---|---:|---:|---:|
| `build_passed` ↑ | 0.0% (0/16) | 31.2% (5/16) | **68.8% (11/16)** |
| `hallucinated_prop_count` ↓ (mean/task) | 7.88 | 2.75 | **1.19** (-85%) |
| `a11y_violation_count` ↓ (mean/task) | 0.44 | **0.06** | **0.06** (-86%) |
| `inline_style_count` ↓ (mean/task) | 2.88 | 0.94 | **0.38** (-87%) |
| `no_inline_styles` ↑ | 12.5% (2/16) | 56.2% (9/16) | **75.0% (12/16)** |
| `is_responsive` ↑ | 25.0% (4/16) | **100.0% (16/16)** | **100.0% (16/16)** |
| `no_fixes_needed` ↑ | 0.0% (0/16) | 31.2% (5/16) | **62.5% (10/16)** |
| `idiomatic_sanity_ui` ↑ (1–5 judge; `% >= 4`) | 2.69 (18.8%) | 3.44 (56.2%) | **3.81 (68.8%)** |
| `visual_consistency` ↑ (1–5 eyeball judge; `% >= 4`) | 3.31 (43.8%) | 3.75 (56.2%) | **4.06 (81.2%)** |
| `smoke_detector_clean` ↑ (LLM judge) | 6.2% (1/16) | 43.8% (7/16) | **56.2% (9/16)** |
| `cost` (`kitaru/cost`, mean per session) | **$0.00124** | $0.00282 (+127%) | $0.00332 (+168%) |
| `latency_seconds` (`kitaru/latency`, mean) | **12.21 s** | 17.31 s (+42%) | 17.42 s (+43%) |

What inspecting the live Kitaru traces surfaced beyond the headline progression:

1. **Sanity's token-cost paradox showed up verbatim:** Adding tool-delivered JSON schemas (`v2`, `$0.00282`, `+127%`) and MCP chunks + linting (`v3`, `$0.00332`, `+168%`) increased per-run token cost compared with legacy prose (`v1`, `$0.00124`) while eliminating **85%** of hallucinated props (`7.88 → 1.19`), **87%** of inline styles (`2.88 → 0.38`), and lifting eyeball visual consistency from `43.8%` to `81.2%`.
2. **All 5 remaining `v3` build failures happened when the agent skipped calling `lint_sanity_ui_tsx`:** Even with an explicit prompt rule to lint before returning, `gpt-4.1-mini` skipped the linter on `12/16` tasks (`7/12` built, `5/12` failed on `ui-07`, `ui-08`, `ui-09`, `ui-14`, `ui-15`). On the `4/16` tasks where it *did* call `lint_sanity_ui_tsx` (`ui-02`, `ui-03`, `ui-10`, `ui-16`), build success was **100% (4/4)**—directly mirroring PJ Onori's finding that agent-invoked linting is spotty unless enforced in code.
3. **Reading raw traces caught two real evaluator bugs (fixed after Run #2):** On `ui-15`, the model placed a JSX comment (`/* No onClick to keep card accessible */`) inside `<Card ...>`, which the original regex parsed as invalid props; and on `ui-01`/`ui-02`, Haiku 4.5 falsely penalized Sanity UI's official `<Button text="..." />` prop as `hallucinated_prop`. Both bugs are documented in the attached Experiment Insight Report (`kitaru-insights-sanity-ui-docs-chunks-lint`), queued in HITL Investigation `sanity-ui-eyeball-review`, and fixed in `linter.py`, `evaluators/design_system_static.py`, and `evaluators/design_system_judge.py`.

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
