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
    V1 --> V2["v2: Structured JSON Docs + System Guidance"]
    V2 --> V3["v3: JSON Docs + MCP Chunks + Tree-Sitter TSX Linter"]
    V3 --> E["Tree-Sitter TSX AST Grader (Spec Conformance, A11y, Inline Styles, Responsive, Checklists) + Blind Eyeball-Test Judge"]
    E --> H["Smoke-Detector Failure Taxonomy & Human Eyeball Review"]
```

## What this Kitaru reproduction builds

- **PydanticAI coding agent wrapped with `kitaru-pydantic-ai` (`KitaruAgent`):** exposes versioned toolsets so every docs lookup, chunk fetch, and lint pass appears as an inspectable Kitaru trace node:
  - `v1-prose-docs`: legacy Markdown prose prompt only (no tools).
  - `v2-json-docs`: `lookup_component_docs` serving a synthetic Sanity UI structured JSON schema (`kind: "use-cases"`, modeled on Sanity's published `button-use-case.json` and `empty-state.json` examples) paired with explicit design-system system guidance, with chunks and linting disabled.
  - `v3-docs-chunks-lint`: adds MCP-style `get_design_chunk` (`kind: "chunk"` with `agentDocumentBlocks` checklists) and `lint_sanity_ui_tsx` deterministic tree-sitter TSX AST linter.
- **16 Sanity UI interface tasks (`data/tasks.json`):** spans empty states (`empty-state.json`), navigation semantics (`button-use-case.json`), responsive 1/2/3-column card grids, accessible settings forms, icon-only filter toolbars, destructive dialogs (`tone="critical"`), `TabList`/`Tab`/`TabPanel` inspectors, and 2 tasks with *no matching chunk* (`ui-15`, `ui-16`) to verify schema generalization.
- **Two standalone PEP-723 Kitaru evaluators (`evaluators/`):**
  - `sanity-design-system-static` (`evaluators/design_system_static.py`): deterministic `tree-sitter` TSX AST evaluator scoring `spec_conformant` (valid TSX syntax, `@sanity/ui` imports, zero unsupported props or invalid enum values against the case's synthetic Sanity UI spec), `hallucinated_prop_count`, `a11y_violation_count`/`a11y_clean`, `inline_style_count`/`no_inline_styles`, `is_responsive`, `placeholder_replaced`, `lint_rounds_used`, and `no_fixes_needed` (requires first-pass clean output with zero failed lint rounds).
  - `sanity-design-system-judge` (`evaluators/design_system_judge.py`): **blind** cross-provider LLM judge (`anthropic:claude-haiku-4-5`, automatic `openai:gpt-4.1-mini` fallback) that sees only the task prompt and extracted TSX (never tool calls or agent feedback prose), scoring `idiomatic_sanity_ui` (1–5), `visual_consistency` (1–5 eyeball test), `task_completeness`, and `smoke_detector_category` + `smoke_detector_clean`.
- **Two Kitaru Experiment runs on one frozen Cohort (`sanity-ui-16-tasks@1`) + Experiment Insight Report + HITL Investigation (`sanity-ui-eyeball-review-v2`):** compares `v1 → v2` (combined prompt guidance + structured JSON docs) and `v1 → v3` (adding MCP chunks + optional TSX linting), tracking quality gains alongside real `kitaru/cost@1` and `kitaru/latency@1` measurements.

## What was simplified

- **Synthetic Sanity UI spec + `tree-sitter` TSX AST validator** instead of pinning an unpublished `@sanity/ui` v-next npm package and spinning up a Node/Vite + Playwright + axe-core browser build per run. Because Sanity's post describes an unreleased next version of `@sanity/ui`, `spec_conformant` measures valid TSX syntax and conformance to the case's synthetic Sanity UI specification (modeled directly on Sanity's published `button-use-case.json` and `empty-state.json` examples), not a TypeScript compilation against published `@sanity/ui` `3.x`/`4.x`.
- **Combined `v1 → v2` intervention:** `v2-json-docs` adds both the `lookup_component_docs` tool and explicit design-system rules in its system prompt (compared with `v1-prose-docs`), so `v1 → v2` reflects the combined prompt-and-documentation upgrade rather than pure documentation isolation alone; `v2 → v3` isolates adding MCP chunks and optional linting on top of `v2`.
- **PydanticAI tool-calling coding agent (`kitaru-pydantic-ai`)** instead of Sanity's experimental Claude-only sandboxed coding-agent harness.
- **16 diverse UI tasks (1 run each)** instead of Sanity's 30 repeated stochastic runs of a single dashboard prompt across Haiku/Sonnet/Opus.

## Observed Kitaru results

All runs below executed live against a hosted Kitaru `0.31.0` workspace (`sanity-ui-spec-and-blind-judge`) with a local worker (`kitaru worker start --claim agent --claim evaluator --claim importer --claim analyzer --concurrency 4`), using `openai:gpt-4.1-mini` via `kitaru-pydantic-ai` (`KitaruAgent`) for the coding agent and the shipped `@2` tree-sitter static evaluator + blind `anthropic:claude-haiku-4-5` judge. Both Experiment runs replayed the same frozen 16-task Cohort (`sanity-ui-16-tasks@1`) with **32/32 paired replays completed and 0 failures**.

| Metric | `v1-prose-docs` | `v2-json-docs` (docs + prompt) | `v3-docs-chunks-lint` |
|---|---:|---:|---:|
| `spec_conformant` ↑ | 0.0% (0/16) | 37.5% (6/16) | **75.0% (12/16)** |
| `hallucinated_prop_count` ↓ (mean/task) | 6.81 | 2.00 (-71%) | **0.50 (-93%)** |
| `a11y_clean` ↑ (`a11y_violation_count` ↓) | 87.5% (0.44) | **100.0% (0.00)** | 93.8% (0.06) |
| `no_inline_styles` ↑ (`inline_style_count` ↓) | 12.5% (2.88) | 56.2% (0.56) | **93.8% (0.00)** |
| `is_responsive` ↑ | 25.0% (4/16) | 93.8% (15/16) | 93.8% (15/16) |
| `placeholder_replaced` ↑ | **100.0% (16/16)** | **100.0% (16/16)** | 93.8% (15/16) |
| `lint_rounds_used` (mean/task) | 0.00 | 0.00 | 0.31 (5/16 tasks) |
| `no_fixes_needed` ↑ | 0.0% (0/16) | 37.5% (6/16) | **75.0% (12/16)** |
| `idiomatic_sanity_ui` ↑ (blind 1–5; `% >= 4`) | 2.94 (25.0%) | 3.56 (56.2%) | **4.00 (75.0%)** |
| `visual_consistency` ↑ (blind 1–5; `% >= 4`) | 3.38 (43.8%) | 3.88 (**87.5%**) | **4.00** (81.2%) |
| `task_completeness` ↑ (blind judge) | 93.8% (15/16) | **100.0% (16/16)** | 87.5% (14/16) |
| `smoke_detector_clean` ↑ (blind judge) | 12.5% (2/16) | 37.5% (6/16) | **75.0% (12/16)** |
| `cost` (`kitaru/cost`, mean per session) | **$0.00124** | $0.00316 (+154%) | $0.00281 (+126% vs `v1`; **-11% vs `v2`**) |
| `latency_seconds` (`kitaru/latency`, mean) | **12.21 s** | 19.35 s (+58%) | 16.01 s (+31% vs `v1`; **-17% vs `v2`**) |

What inspecting the live Kitaru traces surfaced beyond the headline progression:

1. **Chunks doubled spec conformance and blind cleanliness over `v2` while *lowering* cost `-11%`:** Adding tool-retrieved JSON docs (`v1 → v2`) raised per-run cost (`$0.00124 → $0.00316`, `+154%`) and latency (`12.21 s → 19.35 s`) because `v2` queried `lookup_component_docs` component by component. Adding MCP reusable chunks + linting (`v2 → v3`) then *cut* cost (`-11%`) and latency (`-17%`) because a single chunk replaced multiple schema lookups, while doubling `spec_conformant` (`37.5% → 75.0%`), doubling blind `smoke_detector_clean` (`37.5% → 75.0%`), and dropping inline styles to **0.00/task** across all generated TSX. (In Sanity's own post, moving to the new docs system kept cost flat or slightly lower while adding chunks/linting introduced a small cost tradeoff—our reproduction shows how tool-call counts drive which step carries the token overhead.)
2. **Optional linting stayed spotty, matching PJ Onori's observation that linter *"results are still spotty"*:** Even with an explicit prompt instruction, `gpt-4.1-mini` invoked `lint_sanity_ui_tsx` on only `5/16` tasks (`ui-01`, `ui-02`, `ui-03`, `ui-04`, `ui-16`). On `ui-04`, it called the linter once, saw `<Link> unsupported prop underline`, and still shipped the prop unfixed; on `ui-07`, skipping lint let `<Select options={[...]}>` slip through. Both tasks with *no matching chunk* (`ui-15`, `ui-16`) passed `spec_conformant`.
3. **One planning-only response (`ui-10`) accounted for every `v3` regression on a11y, inline styles, responsiveness, and placeholders:** On `ui-10`, `gpt-4.1-mini` fetched `filter-toolbar`, wrote a prose paragraph explaining how it would adapt the chunk, and exited without outputting a TSX code block. Both the `@2` tree-sitter static evaluator (empty-output guard) and the blind Haiku 4.5 judge (`1/5`, `task_completeness=false`) flagged it immediately, alongside `ui-11` where the blind judge scored `5/5` while the strict synthetic spec rejected `<Button autoFocus>`. All 4 failing `v3` traces are documented in the Experiment Insight Report (`kitaru-insights-sanity-ui-spec-and-blind-judge`) and queued for human review in HITL Investigation `sanity-ui-eyeball-review-v2`.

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
