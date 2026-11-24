# Comparative pilot results

On November 24, 2026, the benchmark ran 15 seeded bugs across four apps through three
approaches, for 45 complete coding-agent runs. All approaches reached 15/15 top-three
diagnoses and 15/15 patches passing the failing test. The complete GateKeeper-assisted agent
response took slightly longer than the documented baseline and used more reported tokens.
The predeclared stop rule returns **stop** for this combined workflow.

| Approach | Correct cause in top three | Patches passing test | Median response time | Median reported tokens |
| --- | --- | --- | --- | --- |
| Coding agent | 15/15 | 15/15 | 27.3 seconds | 77,540 |
| Agent with CLAUDE.md and decisions | 15/15 | 15/15 | 32.5 seconds | 95,408 |
| Documented agent with GateKeeper | 15/15 | 15/15 | 32.9 seconds | 104,309 |

All approaches used Codex CLI 0.166.0, GPT-6.2-sol, and medium reasoning effort. GateKeeper
used local qwen2.5-coder:3b for context analysis. The model was warmed with a successful
generation before the run. Jobs were shuffled with seed 42. Each approach received the same
source and Git revisions, symptom, and failing test. The documented and assisted approaches
also received the same behavior decisions. GateKeeper could restore source from the healthy
revision, which was available to every coding agent through Git.

The response clock covers GateKeeper preprocessing, when used, and the coding agent's final
ranking and patch proposal. Fixture creation and the evaluator's final patch check are outside
that clock. The combined workflow had equal accuracy and a higher median response time than
the documented baseline, so it fails the protocol's gain criterion. It was faster on 7 of the
15 paired cases, with a median paired time difference of about +0.04 seconds. These are
single-trial timings with substantial variation between cases.

Reported tokens include cached input and output tokens. The median of each case's added token
count was +9,871 relative to the documented agent. Token counts describe model usage and do
not estimate monetary cost, energy, or compute. Full accounting is in the saved trial records.

GateKeeper's retrieval-and-probe stage completed before the coding-agent response.

| Stage measurement | Result |
| --- | --- |
| Labelled cause in retrieved context | 13/15 |
| Labelled cause in its ranked top three | 13/15 |
| Repair verified by its rollback probe | 13/15 |
| Median stage time across all cases | 2.06 seconds |
| Median stage time for the 13 verified repairs | 2.09 seconds |
| Median reported local-model tokens | 349 |
| Model fallback runs | 0 |

The stage often had a verified suggestion available well before the final agent response.
That stage has lower coverage than the complete workflow. Its timing measures a component
of the assisted run. It is distinct from the three complete agent-response measurements.

Two cases needed the coding agent to recover a cause missing from GateKeeper's context.

- **Case 10, library.** The changed milliseconds-to-days conversion in
  `src/dates.mjs#daysBetween` was absent from the context. The retrieved overdue consumer
  did not reach the loan producer and its date helper through the constructed array argument.
  The graph reported missing value-flow edges. [Saved retrieval evidence](case-10-retrieval.json)
- **Case 15, shipping.** A bug report about free shipping below the advertised minimum was
  classified as a change request with empty key phrases. Retrieval returned no nodes, leaving
  `src/policy.mjs#FREE_OVER` outside the context. [Saved retrieval evidence](case-15-retrieval.json)

The corpus has five shop, three booking, three library, and four shipping cases. All are
seeded in small fixtures, with one source mutation per case and an explicit healthy Git revision.
This makes the changed location easy to discover from history. There are no real-world bug
cases in this pilot. The 45 returned patches were independently replayed against fresh seeded
copies and their scores and token totals were checked against the saved records.

An initial Ollama-connectivity calibration was excluded. The complete run began after local
inference was verified. Every recorded assisted run used Qwen without a rules fallback.
This pilot establishes workflow behavior and exposes two retrieval failures. Larger repositories,
real bugs, several plausible recent changes, and repeated trials remain part of the evaluation.

The case set and evaluation code are recorded in commit `fc14c34`.
The [protocol and commands](../../README.md), [run configuration](run.json),
[complete trial records](results.json), [combined-workflow summary](summary.json), and
[native-stage summary](native-stage.json) support reproducing and inspecting the results.
