# Groq comparison: GateKeeper versus the same model with documentation

November 25, 2026. Twenty completed trials used **Qwen 3.8 27B on Groq**: five existing
development cases, two configurations, two repeats. No Codex/GPT-6.2-sol repair calls were
made. No frozen 144-trial benchmark observation was rerun.

**Finding:** GateKeeper did not improve repair success in this small comparison. Both arms
passed 8/10; GateKeeper used 21.1% more reported tokens and had a 23.6% higher median active
workflow time. Both failed the same cancellation case in both repeats.

## Results

| Configuration | Accepted and evaluator-passing | False accepts | Cause in top three | Median active seconds | Median tokens | Total tokens | Repair-model calls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Groq + documentation | 8/10 | 0/8 accepted | 10/10 | 1.430 | 925 | 9,274 | 10 |
| Groq + documentation + GateKeeper | 8/10 | 0/8 accepted | 10/10 | 1.767 | 1,299 | 11,234 | 8 |

All ten matched case/repeat pairs agreed on repair success. The direct Groq baseline was
faster on eight active-time pairs; GateKeeper was faster on two. Every completed trial has
known token usage. Totals include input and output for successful context and repair calls;
token usage is not a monetary-cost or energy measurement.

GateKeeper avoided two repair-model calls through native restoration, but added ten context
analysis calls. That means **18 successful model calls versus 10** overall, with 28 successful
calls across the experiment. A separate rate-limited request is retained as an interruption.

| Case | Groq + docs | Groq + GateKeeper | Healthy reference | GateKeeper route |
| --- | ---: | ---: | --- | --- |
| Optional base URL | 2/2 | 2/2 | Available | Agent fallback in both repeats |
| Event registration order | 2/2 | 2/2 | Unavailable | Agent fallback in both repeats |
| Queue cancellation settlement | 0/2 | 0/2 | Unavailable | Proposed edits rejected in both repeats |
| Value-flow direction | 2/2 | 2/2 | Available | Native verified restoration in both repeats |
| Receiver reference classification | 2/2 | 2/2 | Unavailable | Agent fallback in both repeats |

The five cases are the same [incident-derived reductions](../cases.json) used for development.
They are small independently authored examples, not complete Axios/Node/p-limit repository
runs. Two are JavaScript reductions of historical GateKeeper defects. Ten trials per arm do
not represent ten distinct bugs.

## Controlled configuration

- Both arms use `qwen/qwen3.8-27b`, temperature zero, a 2,048-token completion cap, a 45-second
  request timeout, and zero automatic API retries.
- Groq supplies structured JSON repair proposals through a bounded text-only adapter. It has
  no shell tools. This is a different agent interface from the earlier Codex CLI experiment;
  its timings must not be compared as a provider-only replacement of that study.
- Both receive identical current source, public behavioral tests, requirement/design records,
  and healthy reference source where available. No-history cases expose no healthy source.
- The direct baseline receives the same base repair prompt, without GateKeeper's retrieved
  IDs. The GateKeeper arm uses the current graph-based conditional repair pipeline, with the
  same Groq model for intent analysis and unresolved repairs.
- A common public/regression acceptance gate evaluates source edits in both arms. Thus the
  comparison isolates GateKeeper's retrieval, native search, and routing from the bounded
  Groq proposer; it is not an ablation of every verification component.
- The evaluator adds separate behavior assertions outside the target repository. These never
  appear in either model's input or acceptance gate. Healthy reference repairs pass and the
  original defects fail both public and evaluator checks in preflight.
- Fixture preparation and evaluator-only scoring are excluded from workflow timing. The
  baseline's model proposal and common gate are timed; GateKeeper's context, native search,
  fallback if needed, and acceptance checks are timed.
- Job order is shuffled with seed 83. This is an ordering seed, not a guarantee of deterministic
  model generation. There is no feedback/retry of rejected model repairs.

The live model-list endpoint confirmed the model was available. Structured-output integration
follows [Groq's API documentation](https://console.groq.com/docs/structured-outputs). The
adapter retains raw response usage so structured parsing does not discard token counts.

Implementation was frozen in `83d5a97`, then amended for pacing/client injection in `1d7d698`.
Both source hashes are preserved in the configuration amendment. Completed outcomes from
before pacing were retained; no completed trial was replaced.

## Failure investigation

**Queue cancellation: both configurations rejected, twice.** Each model proposal stored a
resolver and called `resolve()` from `clear()`. The prose requirement says cancellation must
settle the promise. The supplied public test uses `promise.catch(() => true)` and expects the
result to be `true`, effectively requiring rejection for this proposal shape. Resolving with
`undefined` settles the promise but fails that executable expectation.

This exposes an ambiguity between the prose and the rejection-oriented test. It should not
be presented as proof that settlement itself was unfixed or that the harness improved semantic
correctness. Both arms saw the same documents and test. The case and its checks stayed frozen;
these observations were not repaired or discarded to improve the score. A future iteration
should explicitly agree on cancellation policy and align the record and checks.

**Optional-base retrieval coverage:** a healthy reference was available, but the saved
GateKeeper fallback prompts contain an empty retrieved-ID list in both repeats. It therefore
called the repair model and used more tokens instead of returning a native restoration.
The lexical gap between the report and `fullPath`, with no generated summaries, is a plausible
explanation based on the search implementation; this experiment did not isolate that cause.

**Value-flow case:** GateKeeper found and verified the healthy source restoration in both
repeats, saving the repair calls. The baseline model also had that same healthy reference and
passed both times. This demonstrates conditional routing, without a correctness advantage.

## Provider interruption and timing limitations

After five completed trials, Groq returned HTTP 429 for its **1,000 output-tokens/minute**
account limit. The rejected slot was saved in [interruptions.json](interruptions.json).
The comparison resumed with the same cases, prompts, generation settings, and order, adding a
20-second minimum interval between requests. The five completed observations were reused.
The rate-limited slot then completed; there are 20 completed observations plus one separately
reported infrastructure interruption.

`seconds` records active workflow time after subtracting measured quota waiting.
`wall_seconds` records elapsed workflow time including that waiting. The aggregate forced
waiting was about 333 seconds. Overall wall medians were 19.923 seconds for docs and 10.872
seconds for GateKeeper, but **they are not a fair speed comparison**: four GateKeeper trials
and one docs trial completed before forced pacing. The headline table uses active times.
Provider load, connection/cache state, and this interruption still limit latency conclusions.

Zero observed false accepts applies only to the eight accepted repairs per arm and these
small evaluator checks. It does not establish a zero false-acceptance rate in general. This
is development evidence with two repeats, not a blind holdout or production effectiveness study.

## Engineering checks and decision

The isolated offline unit/regression suite passed **147 tests**, with one existing skip and
three live-provider tests deselected. Real Vitest integration, Ruff, and strict mypy passed.
Benchmark execution test modules were excluded. Tests cover Groq source/reference access,
credential-file exclusion, supplied-client reuse, retained usage statistics, and the existing
repair/reasoning behavior.

The native routing works, but this Groq run supplies no accuracy or aggregate efficiency
advantage over the documented proposer. Do not expand to the full benchmark on this evidence.
Clarify the cancellation contract and investigate general retrieval coverage within the small
working set, then use pinned full-repository reproductions for stronger validation.

## Saved evidence and reproduction

- [Configuration](config.json), [pacing amendment](pacing-amendment.json), and [interruption](interruptions.json).
- [All completed trials](trials.json), [summary](summary.json), and [paired analysis](analysis.json).
- `runs/<case>/<repeat>/<arm>/` contains exact proposal prompts, validated responses, and
  provider token statistics for every repair-model call. Native returns have no repair call.
- [Runner](../groq_compare.py) and [usage guide](../../../docs/groq-repair.md).

From `gatekeeper-graph`, with the configured Groq credential, reproduce into a **new** directory:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/focused/groq_compare.py \
  --out /tmp/gatekeeper-groq-new-comparison
```

This command makes API calls. Reading the saved JSON and this report does not.
