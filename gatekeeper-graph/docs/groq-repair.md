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
