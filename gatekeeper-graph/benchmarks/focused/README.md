# GateKeeper verification and persistent-context iteration

November 25, 2026. The original 144 observations were analyzed from saved JSON only.
No old trial, repair, private oracle, or model call was rerun. Implementation: `3181111`.

The graph has no demonstrated correctness advantage over Git. Persistent reasoning now
provides automatic test scheduling, change detection, and traceability. In the small study,
ordinary documentation with the same checks scheduled explicitly was equally accurate.
The full benchmark remains on hold.

## Analysis of the existing 144 trials

Source: [frozen trials](../challenge/results/2026-11-25/trials.json).
[Read-only analysis script](analyze_saved.py) recomputes summaries and paired comparisons;
[saved analysis](saved-analysis.json) includes the input checksum and all ten false patches.

| Configuration | Correct | Median seconds | Total reported tokens | Full top-three localization | False accepts |
| --- | ---: | ---: | ---: | ---: | ---: |
| Git rollback + fallback | 45/48 | 0.70 | 339,766 | 48/48 | 3/48 |
| Flat retrieval + fallback | 44/48 | 16.32 | 1,124,739 | 48/48 | 4/48 |
| Graph + fallback | 45/48 | 3.96 | 436,076 | 46/48 | 3/48 |

Graph used 61.2% fewer reported tokens than retrieval and was faster in 40/48 matched
case/repeat pairs. Graph alone was correct in four pairs, retrieval alone in three;
41 had equal correctness. Against Git, graph alone and Git alone were correct once each,
with 46 ties. Git was faster in **all 48 pairs** and used 22.1% fewer total tokens.

| Case category | Git correct | Retrieval correct | Graph correct |
| --- | ---: | ---: | ---: |
| Cross-component assumption | 16/16 | 13/16 | 16/16 |
| Interacting defects | 14/16 | 15/16 | 14/16 |
| No healthy Git revision | 15/16 | 16/16 | 15/16 |

Graph helped relative to retrieval on assumption cases, but underperformed retrieval on
interacting and no-history correctness. With no healthy revision all configurations invoked
the coding agent in all 16 trials. Graph's two incomplete localizations were both repeats of
challenge-20. A complete suspect list still did not guarantee a complete repair.

All configurations accepted all 48 proposals. The false acceptance rate among accepted
proposals was 6.25%, 8.33%, and 6.25%, respectively. Eight of the ten false accepts had complete
localization. The saved study uses two repeats, related synthetic families, shared execution
history, and uncontrolled provider/cache conditions; these are descriptive comparisons,
not evidence of a statistically established graph advantage.

## Investigation of all ten false accepts

Repeat numbers below are the saved zero-based identifiers. These are observations of saved
patches and existing scoring, not new oracle executions.

| Case | Configuration | Repeat | Route | Failure |
| --- | --- | --- | --- | --- |
| challenge-01 | retrieval | 0 | agent | Boundary drift |
| challenge-01 | retrieval | 1 | agent | Boundary drift |
| challenge-02 | retrieval | 1 | agent | Boundary drift |
| challenge-03 | Git | 1 | agent | Boundary drift |
| challenge-22 | retrieval | 1 | agent | Boundary drift |
| challenge-20 | Git | 0 | native | Partial interacting repair |
| challenge-20 | Git | 1 | native | Partial interacting repair |
| challenge-20 | graph | 0 | native | Partial interacting repair |
| challenge-20 | graph | 1 | native | Partial interacting repair |
| challenge-21 | graph | 0 | agent | Unsupported branch change |

**Five boundary errors:** repairs changed `>= THRESHOLD` to `> THRESHOLD`, sometimes alongside
an otherwise correct unit-scale or arithmetic fix. Public/regression checks missed equality.

**Four partial repairs:** challenge-20 restored the nonnegative allowance calculation while
leaving the unit-scale defect. The tested low-value branch masked the remaining error.
Git fully localized both defects; graph localized only one. The gate accepted both.

**One unsupported branch:** challenge-21 multiplied a clamped allowance by `RATE`. Existing
checks exercised the zero branch, which hid the added multiplier.

These failures expose incomplete behavioral specifications and weak test coverage. More
confident localization or another passing public rerun cannot establish the missing behavior.
No old private assertions, thresholds, case identifiers, or domain-specific repair rules were
added to the verification engine. This iteration does **not** claim to eliminate those ten
failures: their frozen trials were not replayed with the new implementation.

## Implemented changes

- Repair acceptance requires named executed tests, preserves the pre-repair executed test
  inventory, rejects increased skips, and requires the post-repair regression suite to pass.
  Node TAP and Vitest JSON supply execution evidence. Diagnosis uses the same gate.
- A versioned `.gatekeeper/reasoning.json` stores requirements, assumptions, and decisions:
  statement, rationale, symbol links, executable test links, and Node/Vitest runner.
- Records become typed graph nodes with governing-code and test edges. Relevant declarations
  enter context packs through existing graph expansion.
- Evidence in `.gatekeeper/evidence.json` survives process restarts and is bound to hashes of
  the record, linked source, reachable dependencies, tests, and their graph dependencies.
  Inspection invalidates changed evidence; explicit checks establish verified/violated state.
  Missing links and checks remain visible as unresolved states.
- Relevant linked checks run in the isolated proposed repair before acceptance. An unrelated
  unchecked record does not block an edit. Inputs changed during a check cannot remain green.

[Usage and limitations](../../docs/persistent-reasoning.md). Records are authored from developer
requirements and known public behavior; declarations are not automatically inferred truths.

## Five-case development study

[Cases and provenance](cases.json), [controlled script](evaluate.py), [raw results](results.json).
These are independently authored **reduced reproductions**, not full upstream repository runs:

1. Optional base URL: [Axios issue 6832](https://github.com/axios/axios/issues/6832).
2. Event registration order: [documented Node event race](https://nodejs.org/api/events.html#awaiting-multiple-events-emitted-on-processnexttick).
3. Queue cancellation settlement: [p-limit issue 25](https://github.com/sindresorhus/p-limit/issues/25).
   The adapter explicitly requires rejection on cancellation; this is not a claim that
   p-limit's default behavior violates its contract.
4. Value-flow direction: JavaScript reduction of GateKeeper's reverse-index defect before `8c8b3ea`.
5. Receiver classification: JavaScript reduction of GateKeeper's constant-receiver defect before `8c8b3ea`.

Each case provides the same statement, rationale, symbols, executable checks, and source to
three arms. Ordinary `DESIGN.md` embeds the identical record as JSON. All arms have the same
smoke suite and behavioral check file; the check file is outside default test discovery.
The scripted documentation scheduler reads its test links without graph traversal.

Each arm evaluates one known-bad proposal and one benign comment edit, three times on fresh
directories. Seed 71 shuffles the 90 small checks. There are **five distinct cases**, not 90
independent bugs. There are no model calls, private tests, generated agent repairs, or extra
synthetic families. Timings cover acceptance only; initial setup and subsequent diagnosis
trace retrieval are excluded.

| Arm | Bad proposals rejected | Benign edits accepted | Linked failure identified | Median gate seconds | Model tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| Documentation + default suite | 0/15 | 15/15 | 0/15 | 0.212 | 0 |
| Documentation + listed checks explicitly scheduled | 15/15 | 15/15 | 15/15 | 0.318 | 0 |
| Persistent reasoning + automatic linked checks | 15/15 | 15/15 | 15/15 | 0.326 | 0 |

All five lifecycle checks observed `verified → stale → violated`, retained the violation in
a new Python process, and returned to verified after restoring correct code.

**Interpretation:** automatic enforcement improved prevention relative to documentation that
was merely available. It did not improve detection over executing the same documentation
checks. Persistent context was slightly slower in this run. Diagnostic identification here
means returning the violated declared record and its linked component; it is not independent
root-cause localization or an LLM diagnosis study. There is no demonstrated semantic reasoning,
agent-token, or production-correctness advantage. The benign edits are simple, and manually
authored checks target known requirements, so this is development evidence, not a holdout study.

## Validation and next decision

Ruff and strict mypy passed. The isolated offline unit/regression suite passed **144 tests**,
skipped one existing test, and deselected three live-provider tests, including real Vitest
integration. Benchmark execution test modules were excluded explicitly to avoid replaying
old corpora. These 144 unit tests are separate from the 144 frozen experimental trials.
The new tests cover persistence, dependency/test/record invalidation, missing mappings,
unchecked records, disappearing/skipped tests, changed inputs during checks, CLI operation,
shared diagnosis acceptance, and linked Vitest checks.

Do not run the full benchmark yet. The next useful validation is to replace the reductions
with pinned real repository reproductions while keeping the working set at five cases, and
measure diagnosis with equally scheduled documentation checks. A broader run needs a
predeclared benefit beyond attaching more tests, with no benign-change regression. Keep
UI, editor integration, and additional architectural layers deferred.

Reproduce only the small analysis/study from `gatekeeper-graph`:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/focused/analyze_saved.py
PYTHONPATH=src .venv/bin/python benchmarks/focused/evaluate.py
```
