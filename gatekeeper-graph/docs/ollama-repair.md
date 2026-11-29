# Repairs with local or SSH-forwarded Ollama

`repair --agent-provider ollama` uses the existing structured Ollama client for unresolved
source-edit proposals. It supplies source, public tests, design records and any provided
healthy reference as text. The model has no shell/file tools. Proposals are applied and
checked only in temporary copies; the original checkout is unchanged.

From `gatekeeper-graph`, with the SSH tunnel and remote Ollama server running:

```sh
export GATEKEEPER_LLM_PROVIDER=ollama_http
export GATEKEEPER_LLM_MODEL=qwen2.5-coder:7b
export GATEKEEPER_LLM_BASE_URL=http://127.0.0.1:11435

PYTHONPATH=src uv run gatekeeper repair \
  --root /path/to/app --question 'Describe the failing behavior' \
  --agent-provider ollama --agent-model qwen2.5-coder:7b \
  --agent-base-url http://127.0.0.1:11435 --agent-context 8192 \
  --out /tmp/ollama-repair.json
```

Add `--baseline /path/to/healthy-app` when a healthy source tree is available. Verified
native restorations return directly; only unresolved cases invoke the proposer. Source edits
must match exactly, public regressions and linked requirements must pass, and original test
inventory must remain. The shared gate's static/runtime coverage limits still apply.

`--agent-base-url` defaults to the configured LLM base URL; `--agent-context` defaults to
8192 for the Ollama proposer. Context analysis uses the normal `[llm]` configuration.
The comparison runner below explicitly configures both clients identically. Keep complete
source snapshots within the chosen context window; this text-only adapter is intended for
bounded repositories, not unrestricted tool-agent tasks.

## Small matched comparison

```sh
PYTHONPATH=src .venv/bin/python benchmarks/focused/ollama_compare.py \
  --out /tmp/new-ollama-repair-comparison
```

The fixed [protocol](../benchmarks/focused/ollama-protocol.json) uses five existing development
reductions, two repeats and two arms (20 trials). The documented baseline requests a repair
directly. GateKeeper adds intent analysis, graph expansion, native test-verified restoration
and conditional proposer fallback. Both have the same information and common acceptance
gate; the baseline also receives the executable requirement checks. This isolates routing
and context assistance rather than removing all evaluator code or requirement enforcement.

Both use the same 7B model, 8192 context, 2048 maximum output, temperature zero and no retries.
One recorded warmup precedes the randomized sequential trials. Requests, responses, reported
usage, test outcomes and model placement are retained. Evaluator-only checks remain outside
prompts and measured workflow time. No Codex or paid API is used.

The script preserves errors and normally refuses an existing result directory. After an
infrastructure interruption, `--resume` appends only unrecorded slots with unchanged settings;
it retains the failed slot and never retries a recorded model result. A new warmup and
resumption record are saved separately. It never reruns the original 144-trial corpus.
These are small known reductions, not unseen production bugs.
Results are saved in [the cluster comparison report](../benchmarks/focused/ollama-results-2026-11-29/README.md).
