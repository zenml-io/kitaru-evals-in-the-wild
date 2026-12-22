# Kitaru & SDK Gotchas

Concrete runtime quirks observed while building live case studies with Kitaru, Anthropic SDK `2.x`, LangGraph, and PydanticAI. Each case's `uv.lock` records the Kitaru version it ran on; recheck a quirk when your version differs.

## Anthropic SDK `2.x` (`anthropic>=2`)

- **No `temperature` parameter:** `Messages.create()` rejects `temperature`. Omit it on all Anthropic calls.
- **Use native `tool_choice` for structured outputs:** prompting Claude to emit raw JSON from a schema in system text can cause it to echo the JSON Schema (`{"properties": ...}`). Pass `tools=[{"name": tool_name, "input_schema": schema.model_json_schema(), ...}]` with `tool_choice={"type": "tool", "name": tool_name}` and `max_tokens >= 3000` (use `4096` for multi-criterion judges or reflectors). Forced `tool_choice` works on the `claude-haiku-4-5` judges used here but returns a 400 on Opus 5.5+, Sonnet 5.5+, and Fable 5.1+; on those models use structured outputs (`output_config.format`) instead.
- **Narrow content blocks for `ty`:** check `block.type == "tool_use"` or `block.type == "text"` directly (rather than `getattr(block, "type", "")`) so `ty` narrows the union and accepts `block.name`, `block.input`, and `block.text`.
- **Add 1 validation retry + tolerant validators:** catch `pydantic.ValidationError` (not bare `Exception`) and retry once; coerce scalar strings to `list[str]` on free-form suggestion fields when needed.

## Kitaru workers and standalone evaluators

- **Hosted Kitaru executes nothing locally:** always run `kitaru worker start --claim agent --claim evaluator --concurrency 4` with API keys exported in the shell when executing experiments or evaluators against a cloud workspace. **Kitaru `0.31.0+` change:** `kitaru worker start` defaults `--claim` to `evaluator`, `importer`, and `analyzer` only (`agent` replay claims are now opt-in), so always pass `--claim agent --claim evaluator` when running Experiments!
- **Isolated `uv` execution:** uploaded evaluator scripts must declare PEP-723 headers (`# /// script ... # ///`) and avoid importing from `src/<package>/`. Validate every script with `uv run kitaru evaluator test <script> --entrypoint evaluate`.
- **`str` evaluation aggregates bug (`zenml-io/kitaru#1667`):** `experiment_runs.get_evaluation_aggregates()` returns `value_counts: null` for `str` evaluations. Pair categorical `str` verdicts with `bool` pass metrics (or compute exact counts from per-session evaluations).

## Kitaru CLI & SDK specifics

- **Agent `@version` syntax:** `kitaru experiment run start --agent name@2` accepts `@version`, whereas `kitaru session list --agent name` and `kitaru evaluator register` expect the bare agent name (`zenml-io/kitaru#1669`).
- **Investigation questions:** `--session-question` requires `SESSION_UUID:KEY=TEXT` (not `SESSION_UUID=TEXT`).
- **Cohort creation response (`zenml-io/kitaru#1668`):** `kitaru cohort create` can return `cohort.latest_version: 0` when creating version 1; read the returned `cohort_version.id` directly instead of `latest_version`.
- **Zsh session ID lists:** pass `--sessions-file <path>` instead of unquoted `$IDS` so Zsh does not swallow whitespace splitting.
- **Programmatic session & evaluation queries:**
  - `KitaruAPIClient` (not `KitaruClient`) exposes `client.experiment_runs.get_evaluation_aggregates(run_id)`.
  - `SessionCreateRequest` requires `origin`, `status`, `inputs`, and `outputs` (no `tags` argument).
  - Filter evaluations via `EvaluationListParams(filter={"field": "session_id", "op": "eq", "value": str(sid)}, size=30)`.

## Agent adapters

- **`kitaru-langgraph`:**
  - Latest PyPI version tested: `kitaru-langgraph>=0.5.0`.
  - LangGraph requires the injected `RunnableConfig` parameter on node functions to be named `config`.
  - Direct compiled `StateGraph` wrappers record full node traces and support version-to-version cohort replay; in-experiment prompt/model overrides require `KitaruGraphRunner.from_agent_factory(...)`.
- **`kitaru-pydantic-ai`:**
  - Depend on `pydantic-ai>=2.0.0` (no `[anthropic,openai]` extras in `2.66+`).
  - Pass `--tool-policy '{"default":{"type":"passthrough"}}'` on `kitaru experiment create` when `v2` calls live tools (such as an in-agent judge tool) during replay.
  - Enforce hard safety rules (such as dropping after max retries or capping character length) in Python code or tool logic rather than relying solely on prompt instructions.
