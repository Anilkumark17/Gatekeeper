# Frozen challenge experiment

The suite contains 24 newly authored bugs across eight domain families.
Each family has a unit or assumption violation, interacting defects, and a case whose Git
history begins with broken code. Policies include caps, partial-pack rounding, overtime,
surcharges, started-block billing, allowances, and discount eligibility.

The cases were authored after the retrieval and acceptance changes. The recorded SHA-256
freezes their content before comparative runs. These are synthetic holdout cases with related
templates, not independently sampled production bugs.

Three configurations share source, public tests, regression checks, Git history availability,
repair-agent model, and a bounded search over one- and two-symbol reversions.

- Git orders changed symbols lexically.
- Retrieval uses a flat BM25 shortlist and the shared intent analyser.
- Graph extends that same shortlist through dependency and value-flow edges.

All configurations return a native repair immediately when public and regression tests pass.
Only unresolved cases call the same coding agent. Native search examines at most six changed
symbols and twelve proposals. All use parser symbols for edit boundaries. Git ignores search
scores and graph edges. The coding agent can read the full source and available history in
every configuration. The prompt includes the source and public tests to reduce tool calls.

The private oracle is outside the agent repository. It is run only by the evaluator after
acceptance. A false acceptance means a proposed repair passed the public acceptance gate but
failed this oracle. Test-file edits are rejected. In no-history cases, the healthy source copy
is deleted and the repository contains only the broken initial revision.

Each case/configuration pair runs twice after the user requested a lower token budget. Jobs are shuffled with a fixed seed.
Timing includes intent analysis, proposal search, any coding-agent fallback, and regression
gating. Fixture preparation and private scoring are excluded. Token totals use reported input
plus output, including cached input, with local intent-model usage added. Unknown local usage
remains null. Successful local-response statistics can omit failed retries.

Run from the Python project directory with Codex authenticated and local Ollama running.

```sh
GATEKEEPER_LLM_PROVIDER=ollama_http GATEKEEPER_LLM_MODEL=qwen2.5-coder:3b GATEKEEPER_LLM_BASE_URL=http://127.0.0.1:11434 uv run gatekeeper challenge --agent-model gpt-6.2-sol --repeats 2 --out /tmp/gatekeeper-challenge
```

Completed trials are checkpointed atomically. Restarting the same command resumes the run.
The output directory rejects different suite or model configurations.

The corrected corpus is frozen in commit `d37abb2`. Only byte-equivalent prior case records were reused. See [results](results/2026-11-25/README.md).
