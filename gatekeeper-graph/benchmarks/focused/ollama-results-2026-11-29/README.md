# Cluster Ollama repair comparison — interrupted

29 November 2026. **This experiment is incomplete. Do not treat the current totals as a
finished with/without-GateKeeper comparison.** The SSH inference endpoint at localhost:11435
closed after twelve completed trials. The thirteenth slot records `LLMUnavailable`, and seven
slots remain unexecuted. All observations, including the interruption, are retained.

The original target is five existing development reductions × two repeats × two arms:
20 trials. The implementation and [protocol](../ollama-protocol.json) were committed as
`4ce028f` before measurement. Both arms use the cluster-hosted `qwen2.5-coder:7b` Q4_K_M,
8192 context, 2048 maximum output, temperature zero and zero retries. One recorded warmup
precedes the shuffled trials. Placement evidence confirms the model fully on GPU at that
context size: [placement.json](placement.json).

## Interim observations

- Documented direct proposer: three completed trials, zero accepted/audit-correct repairs;
  one additional slot interrupted by loss of the inference endpoint.
- GateKeeper-assisted routing: nine completed trials, one accepted/audit-correct native
  restoration; eight proposals rejected.
- These are **unequal subsets** after shuffled execution, so comparing their median latency,
  token totals, or success proportions would be misleading. Only three case/repeat pairs
  have completed both arms; neither arm fixed those three.
- No falsely accepted repair was observed. Both arms use the same public-regression and
  linked-requirement gate; that safeguard is shared rather than unique to graph routing.

Post-run diagnostics classify five rejected proposals as exact-edit application failures
and six as public/linked-check failures. For example, event-order proposals quote spaces
absent from the source, optional-base proposals alter a string in the quoted old code,
queue repairs access `this` in a plain ESM function, and receiver proposals test whether
a string is an Array. These categories describe the saved proposals, without changing
scores, prompts, cases or the acceptance rule. [Failure analysis](failure-analysis.json).

## Controls and limits

The same documented source, public checks, requirement records and healthy reference access
are supplied to both configurations. Only optional-base and flow-direction have healthy
references. The direct baseline proposes edits immediately; GateKeeper adds intent analysis,
graph expansion, verified native restoration and conditional model fallback. The model has
no shell or file tools. Evaluator-only checks remain outside model prompts and workflow timing.
This is a text-proposal pilot on previously used reductions, not unseen real repositories,
an independent repair benchmark, or an isolation of graph reasoning from Git restoration.
The existing queue settlement prose/test ambiguity is unchanged.

Workflow time includes local routing, SSH inference and acceptance checks. Reported model
tokens include intent and repair calls; warmup is separate. Tokens for the interrupted request
are unknown. Raw interim [trials](trials.json), [summary](summary.json), [configuration](config.json),
and per-request prompts/responses/usage under `runs/` are preserved. No Codex or paid API was used.

## Resume after restoring the tunnel

From `gatekeeper-graph`, with the same model available through localhost:11435:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/focused/ollama_compare.py \
  --out benchmarks/focused/ollama-results-2026-11-29 --resume
```

This runs only unrecorded slots, retains the original connection error and records the
manual continuation and warmup separately. It does not retry or replace failed model outputs.
The report must be updated after completion; an infrastructure failure must remain separate
from claims about model repair quality.

Verification: 175 offline checks initially passed; after restoring a missing temporary
Vitest installation, four integration checks passed separately (179 distinct passing checks
in total), with one existing skip and three live-provider tests deselected. Ruff and strict
mypy passed. Five-case deterministic preflight confirmed intended repairs pass and original
defects fail. No source changes or corpus corrections were made during the model study.

## Subsequent GPU infrastructure check

The replacement node `gnode002` exposed a GTX 1080 Ti through `nvidia-smi`, but its Ollama
CUDA discovery subprocess exited with `signal: bus error (core dumped)`. Ollama explicitly
fell back to CPU, and the forwarded endpoint reported `size_vram: 0`. This is an infrastructure
failure, not another scored repair outcome. No pending repair trials were run under CPU fallback.

The comparison runner now rejects missing, CPU-only, partially offloaded, changed-digest or
changed-context placement after warmup and before each new trial. Eleven offline guard/proposer
checks passed. The package engine, generation settings, case data, existing observations and
the append-only continuation rule are unchanged. Resume only after full GPU placement is
restored. Any change of node/driver between sessions must be disclosed in timing comparisons.
