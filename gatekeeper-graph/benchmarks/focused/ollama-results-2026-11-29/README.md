# Cluster Ollama repair comparison: with and without GateKeeper

29 November 2026. All **20 planned slots are recorded**: 19 completed and one preserves an
SSH connection failure. On the **nine fully paired attempts**, both configurations achieved
**2/9 verified, evaluator-correct repairs**. GateKeeper did not improve correctness and used
more model tokens. Descriptive latency was also higher; interruption/session differences
limit timing interpretation.

## Matched results

The table includes only case/repeat pairs where both configurations completed. The interrupted
baseline slot and its unmatched GateKeeper counterpart are excluded together. All observations
remain in [trials.json](trials.json).

| Metric | Without GateKeeper: documented proposer | With GateKeeper |
| --- | ---: | ---: |
| Completed matched attempts | 9 | 9 |
| Verified and audit-correct repairs | **2/9** | **2/9** |
| False repair accepts observed | 0 | 0 |
| Top-three localization | 9/9 | 9/9 |
| Median workflow time | 4.039 s | 4.737 s |
| Total reported model tokens | 7,992 | 9,493 |
| Total model requests | 9 | 16 |
| Repair-proposal requests | 9 | 7 |

Across these matched observations, GateKeeper used **18.8% more tokens** and had a **17.3%
higher median workflow time**. It avoided two repair-proposal calls, but added nine intent
calls. These percentages are descriptive, not a stable GPU performance result: the study
spans interrupted/resumed sessions and node identity may differ. The baseline has three
original-session/six resumed trials, while GateKeeper has eight original/one resumed trial
within the paired subset. [Paired calculations](paired-summary.json).

Both configurations' only successful case was **flow-direction**, in both repeats. GateKeeper
returned a public-test-verified native restoration from healthy source; the direct model
proposed a passing source edit. Healthy reference source was available to both. This is a
Git-restoration routing result, not evidence that graph reasoning alone caused a gain.

## All planned slots, including the interruption

| Case | Without GateKeeper | With GateKeeper |
| --- | ---: | ---: |
| Optional base URL | 0/2 | 0/2 |
| Synchronous event ordering | 0/2 | 0/2 |
| Queue cancellation settlement | 0/1 completed; 1 connection failure | 0/2 |
| Value-flow direction | 2/2 | 2/2 |
| Receiver reference classification | 0/2 | 0/2 |

The complete-slot totals are 2/9 completed baseline repairs plus one infrastructure error,
and 2/10 GateKeeper repairs. These unequal denominators must not be presented as a balanced
20-successful-trial experiment. The matched table above supplies the comparable subset.

Eight rejected proposals could not be applied under the frozen exact-edit format; seven
applied but failed the public/linked-check gate. Examples include quoted source spacing or
string differences, incorrect promise state access, and treating a receiver name string as
an Array. [Updated failure analysis](failure-analysis.json) retains initial diagnostics and
classifies all 20 slots without new model calls or score changes. The original partial
analysis is retained as [failure-analysis-initial.json](failure-analysis-initial.json).
No false acceptance was observed, but both configurations share the same acceptance gate;
this protection is not unique to GateKeeper graph routing.

## Model, controls and limits

- Same cluster-hosted **qwen2.5-coder:7b Q4_K_M**, digest pinned in
  [configuration](config.json); 8,192 context, 2,048 maximum output, temperature zero,
  zero retries, 30-minute keep-alive. Warmup requests are recorded separately and excluded
  from trial metrics.
- Five existing development reductions, two repeats and two configurations. These are
  **five distinct cases**, not nine or twenty independent bugs; not unseen real repositories.
  The known queue prose/test ambiguity remains unchanged.
- Both arms receive the same complete source, public tests, design/requirement records and
  healthy reference access. Only optional-base and flow-direction have healthy source.
  Both use the same structured text proposer and public-regression/linked-check gate.
  The model has no shell/file tools. Evaluator-only checks stay outside model snapshots.
- GateKeeper adds intent analysis, graph expansion, bounded tested native restoration and
  conditional proposer fallback. Those extra requests and checks count in workflow cost.
  This comparison does not isolate graph expansion from native Git restoration.
- Workflow timing includes local routing, SSH requests and public acceptance checks;
  evaluator-only checks are outside timing. Tokens cover intent and repair calls. One
  interrupted request has unknown token usage; it is retained outside the paired table.
- This is a **text-proposal pilot**, not a production coding-agent study. The exact-old-text
  application format contributes to failures. Localization is especially easy in these
  single-component reductions and is not evidence of general root-cause accuracy.
- No Codex or paid API calls; no rerun of the original 144-trial corpus; no prompt, case,
  model-setting or package-engine tuning during the continuation.

## Interruption and append-only continuation

The original run stopped after twelve completed observations when localhost:11435 closed.
Slot thirteen retains `LLMUnavailable`. The implementation and
[protocol](../ollama-protocol.json) were committed as `4ce028f` before original measurement.

A later infrastructure check on replacement node gnode002 found Ollama CUDA discovery
crashing with a bus error and falling back to CPU. No scored trials ran under that fallback.
The guard added in `9847385` rejects missing/CPU/partial GPU placement, changed model digest
or changed context after warmup and before each new trial. Package engine and settings stayed
unchanged.

After GPU inference was restored, `--resume` appended **only the seven unrecorded slots**.
The original thirteen observations, including the connection error, were not changed or
retried. [Continuation metadata](resume-1.json), original [placement](placement.json), and
resumed [placement](placement-resume-1.json) are retained. Both placement snapshots report
8,192 context and full GPU residence. The resumed node identity is not available through
the Ollama API; possible node/driver/session effects limit latency comparisons.

## Verification and reproducibility

The deterministic preflight again confirmed intended repairs pass and original defects fail.
All eleven proposer/placement-guard tests passed after continuation. Model digest, engine,
protocol/case/audit hashes, original observations and final paired metrics were audited;
see [audit.json](audit.json). Earlier broader verification is preserved in the initial commit
history; it was not rerun for this results-only continuation.

From `gatekeeper-graph`, use the same source/settings and an available matching GPU model:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/focused/ollama_compare.py --out /tmp/new-repair-study
```

Existing outputs are preserved; do not rerun the saved completed slots. Raw prompts,
structured responses and usage remain under `runs/`; [summary.json](summary.json) describes
all slots, while [paired-summary.json](paired-summary.json) is the basis of the main table.

The observed conclusion remains **equal repair correctness with additional overall model
cost**. Tested native restoration avoids some generation requests, without an observed
accuracy improvement over the equally informed direct proposer.
