# Groq repair proposals and the small comparison

The `repair` command can use a Groq-hosted model for its unresolved source-edit proposals.
The original Codex route remains the default. Groq receives repository text and returns
structured edits; it has no shell/file tools. GateKeeper applies proposals only in its test copy.

For an already configured Groq credential, run from `gatekeeper-graph`:

```sh
export GATEKEEPER_LLM_PROVIDER=langchain_groq
export GATEKEEPER_LLM_MODEL=qwen/qwen3.8-27b
PYTHONPATH=src .venv/bin/gatekeeper repair \
  --root /path/to/app --baseline /path/to/healthy-app \
  --question 'The checkout behavior regressed' --strategy graph \
  --agent-provider groq --agent-model qwen/qwen3.8-27b \
  --out /tmp/groq-repair.json
```

`GROQ_API_KEY` must be available to the CLI process. The repair CLI does not automatically
source `.env`. The comparison script below can read only that key from the package's existing
`.env`, without executing it or printing the credential.

Both configurations in the controlled comparison receive the same current source, public
checks, requirement/design documents, and healthy reference source where available. The
baseline asks the Groq model for edits directly and applies a common evaluation gate;
GateKeeper adds intent analysis, graph retrieval, native restoration, and conditional fallback.
Extra evaluator checks remain outside the target repository and both model prompts.

```sh
PYTHONPATH=src .venv/bin/python benchmarks/focused/groq_compare.py \
  --out benchmarks/focused/groq-results-2026-11-25
```

The script uses five existing development reductions, two repeats, and two arms: 20 trials.
Only two cases have healthy references. It saves configuration, exact proposal prompts,
responses, token usage, timing, and scores. It does not execute the older benchmark corpus.
Completed observations are reused on resume. A rate-limited slot may be resumed explicitly
with `--resume-rate-limit`; the interruption remains in `interruptions.json` and the pacing
amendment is recorded. Other errors stop the run for inspection.

Provider quota pacing is measured separately: `seconds` is workflow time excluding recorded
throttle waits, and `wall_seconds` includes them. The order seed shuffles jobs; it does not
promise deterministic model responses. This is a small text-only proposal comparison, not a
repeat of the earlier Codex tool-agent experiment or evidence on full production repositories.

[Saved Groq study](../benchmarks/focused/groq-results-2026-11-25/README.md).

## Cluster Ollama proposals

The repair CLI also accepts `--agent-provider ollama`, with `--agent-model`,
`--agent-base-url` and `--agent-context` for the text-only proposer. Set the existing
`GATEKEEPER_LLM_PROVIDER=ollama_http`, `GATEKEEPER_LLM_MODEL` and
`GATEKEEPER_LLM_BASE_URL` environment variables for intent analysis. The proposer receives
the same source snapshot and passes through the same acceptance gate as the Groq route.
No Codex fallback is invoked when `ollama` is explicitly selected.

The [cluster comparison](../benchmarks/focused/ollama-results-2026-11-29/README.md) uses the
same model and 8,192 context for intent and proposal calls. On nine matched completed
attempts, both direct and GateKeeper-assisted approaches repaired 2/9. GateKeeper used
18.8% more tokens; timing is qualified by an interruption and resumed session. All 20 planned
slots, including the retained connection error, are preserved. The script
`benchmarks/focused/ollama_compare.py` and its fixed protocol reproduce this small study;
it is separate from the older benchmark and the four-case context-only smoke test.
