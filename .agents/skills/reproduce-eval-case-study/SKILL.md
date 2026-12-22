---
name: reproduce-eval-case-study
description: Build or refresh a runnable production-eval case study in `kitaru-evals-in-the-wild` from an LLMOps Database entry, engineering blog post, or paper — covering visual inspection, Kitaru fit check, self-contained scaffolding, live Kitaru Cohort/Experiment/Investigation runs, UI screenshot compression, and Kitaru friction reporting.
---

End-to-end procedure for adding a new reproduction under `cases/<slug>/` (or refreshing an existing case with live Kitaru runs and UI visuals). Keep every case faithful to the source team's evaluation loop while staying cheap, reproducible, and honest about real model behavior.

When writing Anthropic `2.x` judge calls, standalone PEP-723 Kitaru evaluators, LangGraph/PydanticAI adapter wrappers, or Kitaru CLI/SDK scripts, read [`KITARU-GOTCHAS.md`](KITARU-GOTCHAS.md) first.

## 1. Inspect the full primary source and visuals first

Start every new case study on a fresh branch off `origin/main`. Read the ZenML LLMOps Database entry **and the complete original blog post, paper, or talk** before proposing a design — never rely on the LLMOps Database summary alone, which often condenses exact rubric schemas, fixture payloads, tool names, thresholds, and failure examples. Check every architecture diagram, rubric table, score threshold, and worked failure/revision example.

If the original blog post or paper cannot be fetched directly (for example HTTP `403`, paywall, or JS-only rendering), or if images/charts cannot be fetched directly, **always ask the user to paste or share the full primary text and key diagrams** before designing or writing code. For YouTube talks or recorded presentations, **always ask the user for both key slide/diagram screen grabs and the spoken transcript** before designing — slides alone often omit thresholds, speaker details, and failure anecdotes, while auto-transcripts may have typos or misspellings to cross-check against the slides.

**Done when:** you are on a fresh branch off `origin/main` and you have read the full primary source text plus every diagram, rubric dimension, threshold, and worked example (or explicitly deferred gaps with the user).

## 2. Check Kitaru fit and align on scope

Before writing code, align with the user on four decisions:

1. **Agent framework:** vary frameworks across cases (e.g., LangGraph, PydanticAI, OpenAI Agents SDK, Claude Agent SDK) so the repo exercises different Kitaru adapters.
2. **Model pairing:** use cheap live models by default, plus a key-free `--mock` mode. Most existing cases pair an `openai:gpt-4.1-mini` generator with an `anthropic:claude-haiku-4-5` judge; when refreshing a case, keep the models its `config.py` sets so results stay comparable. For a new case, check which cheap models are current before proposing a pair. Split generator and judge when the original team does.
3. **Experiment comparison:** name the exact `v1` baseline vs. `v2` candidate change (or multi-version progression) the Kitaru Experiment measures.
4. **Kitaru capability gate:** if the source architecture depends on capabilities Kitaru does not yet natively support — such as adaptive multi-turn user simulation that cannot run inside the agent's own graph (`cases/doordash-ask-evals` runs its simulated shopper as a LangGraph node), repeated stochastic pass@k trials, cross-session memory replay, or coding-agent harnesses without a Kitaru adapter/trace capture (e.g., Codex, OpenCode, or Pi, unlike Claude Agent SDK) — stop and discuss the trade-off with the user before writing code.

**Done when:** the user has confirmed scope, framework, model pairing, and the Experiment hypothesis.

## 3. Scaffold `cases/<slug>/`

Create a self-contained project under `cases/<slug>/` with its own `pyproject.toml` and `uv.lock` so framework dependencies never clash across cases:

- `pyproject.toml` — case dependencies (`kitaru[cli,worker]`, Kitaru adapter, framework, `ruff`, `ty` in dev deps).
- `config.yaml` — declarative rubrics, thresholds, and model defaults (when the source setup is config-driven).
- `data/` — synthetic inputs crafted around the source's concrete failure modes and boundary cases (no third-party tracing account required).
- `src/<package>/` — agent instrumented with a Kitaru adapter, worktree-aware `.env` loading (repo root, falling back to main checkout via `.git` `commondir`), and shared logic.
- `evaluators/` — standalone PEP-723 Python scripts (`# /// script ... # ///`) with zero local package imports so Kitaru workers can run them in isolated `uv` environments.
- `run.py` — batch CLI running live models by default and `--mock --no-record` without API keys.
- `RUN.md` — concise case-specific Kitaru CLI runbook (registering versions, evaluators, local worker, cohort, experiment, and investigation) paired with the shared repo-root `RUN_WITH_KITARU.md`.
- `README.md` — original setup (source + LLMOps DB links + Mermaid architecture diagram), what is covered vs. simplified, observed Kitaru results, and quickstart commands.

**Done when:** `uv sync` succeeds inside `cases/<slug>/` and every file matches the layout above.

## 4. Verify small, then run live on Kitaru

Run cheap local gates first, then scale up to a full live Kitaru run:

1. **Local gates (all must exit 0):**
   - `uv run ruff check src evaluators run.py`
   - `uv run ty check --python .venv src evaluators run.py`
   - `uv run kitaru evaluator test <script> --entrypoint evaluate` on every file in `evaluators/`
   - Key-free mock runs (`uv run python run.py ... --mock --no-record`)
2. **Start a local Kitaru worker:** verify `kitaru status` targets the user's workspace, then run a background worker with repo-root `.env` exported (`set -a && source <repo-root>/.env && set +a && uv run kitaru worker start --concurrency 4`).
3. **Register agent versions and evaluators:** register `v1` and `v2` agent versions (declaring any tools `v2` calls) and upload each evaluator script.
4. **Live smoke test first (`--limit 4`):** record a small `v1` batch and run evaluators via the worker to verify judge calibration, token limits, and trace shape before paying for the full cohort.
5. **Full Cohort, Experiment, and HITL Investigation:**
   - Record the full `v1` batch and freeze it into a Kitaru Cohort.
   - Create and run the `v1` vs. `v2` Experiment (`--baseline-evaluation-mode if-missing`, plus `--tool-policy '{"default":{"type":"passthrough"}}'` when `v2` invokes live tools), including `kitaru/cost@1` and `kitaru/latency@1`.
   - Fetch exact before/after aggregates via `KitaruAPIClient.experiment_runs.get_evaluation_aggregates(run_id)` and inspect per-session outcomes.
   - Create a 4-session Kitaru Investigation covering contrasting `v2` outcomes (fixed, conservatively dropped, edge-case failure, or judge disagreement) with one concrete review question per session.
6. **Stop the local worker daemon** once all Experiment and evaluator tasks settle.

**Done when:** the Experiment completes with verified aggregates, the Investigation is populated with 4 contrasting sessions, and the local worker is stopped.

## 5. Document honest results, visuals, and Kitaru friction

1. **Write observed results in `cases/<slug>/README.md`:** include exact before/after metric tables and surface real surprises (length drift, prompt-only rule leaks, judge variance, cost/latency tradeoffs) rather than cherry-picking.
2. **Curate and compress UI visuals (when the user provides screenshots or recordings):** pick 3–4 non-overlapping Kitaru UI views (e.g., Experiment comparison drawer, session trace, per-session evaluation breakdown, HITL Investigation). Compress images to **WebP** (GitHub Markdown does not render `.avif` inline) under `cases/<slug>/assets/`:
   - Screenshots: `magick <in.png> -resize '1600x>' -quality 82 -define webp:method=6 cases/<slug>/assets/<name>.webp`
   - Recordings: `gifsicle -O3 --lossy=80 --colors 128 <in.gif> -o cases/<slug>/assets/<name>.gif`
3. **Update the root index:** add the completed case to the table in root `README.md`.
4. **Report Kitaru friction:** share direct Kitaru UI links for the Cohort, Experiment Run, and Investigation alongside a list of any Kitaru CLI, SDK, API, adapter, or UI bugs found so they can be filed in `zenml-io/kitaru` or `zenml-io/zenml-frontend-monorepo`.
5. **Commit cleanly:** stage only intended files (`git add <paths>`), wrap code identifiers in backticks in commit subjects, and keep `.env`, `.venv/`, and `design/` out of git history.

**Done when:** root `README.md` and `cases/<slug>/README.md` reflect the verified run, local lint/type/evaluator/mock checks pass on the final files, and the user has the UI links and friction summary.
