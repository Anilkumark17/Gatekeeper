# GateKeeper project status

**November 29, 2026 · current working branch**

GateKeeper can take a bug report, find relevant JS/TS code, rank changed symbols, and check a suggested rollback against a failing test. This works end to end through the CLI on four planted bugs across four fixture apps. Requirements, assumptions, and design decisions persist through repository records and linked checks. The strongest demonstrated engineering contribution is now incremental maintenance of that graph: warm body-edit builds were 2.89× faster on UFO and 9.08× on Radash, with full-rebuild output equivalence across lifecycle checks. Cold builds and peak memory were slightly worse. General repair superiority remains unproven, and independent regression selection was slower on UFO. UI and editor integration are deferred. See the [contribution statement](gatekeeper-graph/docs/contribution.md).

## What works today

| Area | Current implementation |
| --- | --- |
| Code graph | Local parsers build a deterministic JSON graph of files, symbols, imports, calls, references, and some value flow. Edges carry source locations. The file watcher reuses unchanged file extractions by content hash, refreshes relationships/indexes, and can reuse summaries. A model-free mode is available. |
| Incremental updates | The 63-file Vitest 5.0.5 code tree reparsed one file per edit. Median-sized-file updates improved from 5.032 s to 0.369 s (13.65x); largest-file updates improved 2.71x. All 30 edited pairs and three no-op pairs matched the full graph bytes. [Report](gatekeeper-graph/benchmarks/incremental/results/2026-11-25/README.md). |
| Independent graph lifecycle validation | Frozen engine, two complete upstream projects, three paired sessions and eleven phases each: 60/60 successful graph pairs matched bytes, 6/6 invalid-manifest pairs failed consistently and recovered. Warm body edits: UFO 98.7→34.1 ms (2.89×), Radash 385.2→42.4 ms (9.08×); including serialization gives 2.53× and 6.54×. Both met the fixed warm improvement criterion on 9/9 phases. Cold builds were 2.9%/0.8% slower, peak RSS slightly higher. This isolates graph maintenance, not repair. [Report](gatekeeper-graph/benchmarks/incremental/lifecycle/results/2026-11-26/README.md). |
| Change-aware regression verification | Five changes in two pinned upstream repositories, three regression repeats and one benign control per configuration: impact mode detected 15/15 regressions, accepted 5/5 benign edits, and reduced median warm verification time by 19.3% vs full execution and 31.2% vs transitive file selection. Test-case executions fell from 1,122 to 267. The predeclared 30% gain on three cases was not met (0/5); configuration fallback was 11.9% slower. The repair gate remains unchanged. [Report](gatekeeper-graph/benchmarks/regression-selection/results/2026-11-25/README.md). |
| Independent historical-bug validation | Frozen verifier, UFO URL-base regression, 36 cold/warm observations. All configurations detected 3/3 bad edits and accepted 3/3 benign edits per cache state. Impact mode always ran all 489 tests and was 19.8% slower warm and 63.0% slower from a new CLI process. Earlier speed savings did not generalize; coverage guards forced full fallback. One historical bug, not six independent bugs. [Report](gatekeeper-graph/benchmarks/regression-selection/heldout/results/2026-11-26/README.md). |
| Context agent | R1 turns a report into structured intent with a rules fallback. R2 uses a weighted search index, a shortlist, optional Qwen selection, graph expansion, and a token budget to build a `ContextPack`. |
| Diagnosis | The CLI compares symbols in the pack with a supplied known-good source tree and ranks changed symbols by context score. It restores the top candidate's source lines in a temporary copy and reruns a supplied `node --test` file. When the test changes from failing to passing, the JSON report includes the suggested replacement. The source checkout is untouched by the replacement. |
| Demo | The shop discount, booking expiry, library overdue list, and shipping weight cases each ranked the planted cause first and passed the rollback probe in the offline tests. The Node cases run without dependencies. The additional Vitest integration uses installed dependencies in an isolated checkout. |
| Persistent reasoning | Versioned requirements, assumptions, and decisions link to code and tests. Input-bound evidence survives sessions and becomes stale after relevant changes. Repair and diagnosis enforce linked checks. Five reduced incident-derived cases matched an equally checked documentation control; no semantic accuracy gain was demonstrated. |
| Contract trace | The shop discount rule is stored as a typed graph node linked to checkout, the discount rate and function, and a dedicated test. Diagnosis reports declared, failing, or verified evidence, with a separate status for the temporary repair. |
| Vitest integration | The CLI reads a failure report, retrieves context from failed assertion names and errors, reruns the selected test file with local Vitest, and writes an atomic `suggestions.json` report. The discount assertion was reproduced failing and then passing after the repair. |
| Conditional repair | Public and regression suites gate direct return, with a coding-agent handoff only for unresolved cases. Node and Vitest are supported. Intent analysis preserves query terms and graph extraction links nested producers to consumers. |
| Groq follow-up | Five development reductions, two repeats and two arms produced 20 completed trials using Qwen 3.8 27B through Groq. Both arms passed 8/10; GateKeeper used 21.1% more tokens and had a 23.6% higher median active workflow time. One provider rate-limit interruption was preserved. [Results](gatekeeper-graph/benchmarks/focused/groq-results-2026-11-25/README.md). |
| Cluster Ollama repair comparison | Qwen2.5-Coder 7B through SSH, five development reductions/two repeats: 20 slots recorded, 19 completed, one retained connection failure. On nine fully paired attempts both arms repaired 2/9; zero false accepts observed. GateKeeper used 9,493 vs 7,992 model tokens (+18.8%) and had descriptive median workflow time 4.737 vs 4.039 s (+17.3%). It avoided two repair-proposal calls via verified native Git restoration. Sessions/node may differ, limiting timing comparisons. No Codex or paid API. [Results](gatekeeper-graph/benchmarks/focused/ollama-results-2026-11-29/README.md). |
| Controlled challenge study | Twenty-four newly authored cases across eight families, three strategies, and two repeats produced 144 trials. Graph achieved 45/48 oracle-correct repairs, flat retrieval 44/48, and Git rollback 45/48. Ten accepted repairs failed the private oracle. Graph reduced tokens against retrieval, while Git was faster with equal correctness. |
| Comparative pilot | Fifteen seeded bugs across four apps completed 45 agent runs. All three approaches achieved 15/15 top-three diagnoses and test-passing patches. The combined GateKeeper-assisted response had a median 32.9 seconds, versus 32.5 for the documented agent and 27.3 for the agent alone. The predeclared combined-workflow stop rule returns stop. GateKeeper's own probe verified 13/15 repairs at a median successful-stage time of 2.09 seconds. |
| Local model | The recorded local Qwen 3B run retrieved all four planted causes in the separate shop-only retrieval suite. The three model-assisted retrievals took 1.55–6.75 seconds and reported 331–674 model tokens each. The explicit stack-frame case used rules. These figures cover context retrieval. |

**Verification on November 25.** The offline pytest suite passed 176 tests, skipped one, and deselected three live-provider tests. Benchmark execution modules were excluded. The run included real Vitest 5.0.5 integration using the installed dependency directory. Ruff and strict mypy passed, and the built wheel includes the Node reporter. Checks ran in a temporary copy to preserve the existing README edit, generated graph, and untracked verification outputs. Local model figures come from the earlier [recorded demo results](README.md#diagnosis-demo).

## Phase 2 milestone status

| Milestone | Status | Work remaining |
| --- | --- | --- |
| **M1 · Graph correctness and updates** | Partial | Value-flow direction is corrected in reverse indexes, graph expansion, and ranked paths. Method calls on known array or object constants produce references. Folder-level module grouping is open. Add JSX render, prop, hook, and context edges. Per-file parsing reuse matches full-rebuild serialization in unit tests, 33 earlier indexing pairs and 60 new two-project lifecycle pairs; six invalid-manifest pairs also failed consistently and recovered. Resolution/indexing remain global. |
| **M2 · Context retrieval** | Implemented for the demo | Weighted BM25, identifier splitting, shortlist selection, graph expansion, and the versioned `ContextPack` are in place. The true cause was retrieved for all four cases in the shop-only retrieval suite. Broader recall and behavior when the cause is outside the graph remain to be evaluated. |
| **M3 · Contracts and assumptions** | Partial | Typed contract declarations, explicit code and test links, and test-backed trace states now work for the discount example. Manual requirement, assumption, and decision capture, code/test links, persistent evidence, and change detection are implemented. Automatic discovery and real-repository effectiveness remain open. Visual interfaces are deferred. The trace reports an unmapped contract area explicitly. |
| **M4 · Diagnosis and resolution** | Partial | Vitest JSON input, a local Vitest repair probe, and atomic `suggestions.json` output are implemented. Handle cases the current same-symbol rollback cannot represent, including added or renamed symbols and fixes requiring multiple changes. One test file and the top candidate are probed per invocation. |
| **M5 · Daemon and VS Code** | Open | Build the JSON-RPC daemon and sidebar, then demonstrate the full report-to-diagnosis workflow inside VS Code. The existing CLI is already a usable integration point for an external harness. Claude Code hooks and MCP were deferred in Phase 2. |
| **M6 · Comparative evaluation** | Seeded pilot complete | A 15-case pilot and a 24-case repeated challenge comparison are saved. The challenge includes eight interacting-defect cases and eight cases without healthy Git history. The combined workflow showed equal accuracy and no median time gain over the documented baseline. Two direct retrieval misses are recorded. Five reduced incident-derived cases now evaluate persistent context against documentation with the same checks. Detection was equal under matched execution. Full upstream reproductions, larger repositories, and warning precision remain open; full reruns are on hold. |

### Phase 2 issue details

- **Summary caching** already compares the source node's hash before reusing a summary. `summary_hash` remains a hash of the summary text. Check cache behavior after a failed regeneration and when a dependency changes before closing the issue.
- **Search** now splits identifiers and uses weighted BM25 in R2. R2 indexes symbols, so the per-file module duplication is a graph and general search issue.
- **Confidence and usage** remain partial. The model's intent confidence is still accepted directly. The LangChain adapter reads usage metadata when available, and local Ollama reported tokens in the recorded run. The Groq verification output in the worktree still contains missing token counts on model-assisted cases.
- **Runtime coverage** remains limited. The report's unresolved dynamic import and runtime-only links such as event buses illustrate why traces need to show coverage gaps.

## Phase 1 commitments still open

The proposal describes two workflows. The diagnosis workflow starts after a failure and now has a CLI demonstration. The build-time workflow starts from a vague feature request and remains open.

| Proposal objective | Remaining work |
| --- | --- |
| **O1 · Decompose a feature and record decisions** | Turn a feature request into subtasks and interfaces, capture the decisions and their confidence in the graph, and make the graph visible to the developer. |
| **O2 · Build in steps and warn before failures** | Guide one subtask at a time, run a smoke test after each, and flag cross-component risks before the build step. Measure how often warnings identify real failures. |
| **O3 · Explain and verify a failure** | Tie ranked hypotheses to the failed interface or prior decision, show confidence and map coverage on each trace, and update the graph when the developer confirms a fix. The current demo verifies a source rollback against one test. |

The objective numbers above follow the original proposal. Phase 2 reorganizes them around the context layer, failure ranking, and resolution. Brownfield mapping was deferred in the proposal, which also excluded production monitoring and improving code generation.

## Recommended order

The [two-project lifecycle study](gatekeeper-graph/benchmarks/incremental/lifecycle/results/2026-11-26/README.md) now supports a clear graph-maintenance claim with exact-output and failure-recovery checks. Use its [contribution statement](gatekeeper-graph/docs/contribution.md) and reproducible upstream demo as the engineering result. Preserve the [negative independent UFO regression-selection result](gatekeeper-graph/benchmarks/regression-selection/heldout/results/2026-11-26/README.md), equal repair accuracy and prior false accepts. Keep the full repair benchmark and UI on hold; broader runtime coverage, large-project scaling and semantic requirement verification remain separate future work. The original feature-to-guided-build proposal is still incomplete.

The discount contract milestone is complete. The rule is explicitly declared in `gatekeeper.contracts.json`; code structure comes from the parser. A failing checkout test marks the contract as failing, and a passing test after the isolated rollback verifies the probe. The graph carries the declaration and relationships; the diagnosis carries fresh test evidence.

The value-flow and false-call corrections are complete. Regression checks isolate the flow path, exercise CLI impact queries, and cover imported arrays through a barrel export alongside callable arrow functions. Loading an existing graph refreshes its reverse index. Building a graph applies the call classification correction.

The Vitest milestone is complete for the discount case. A real JSON report led to the correct candidate and a passing rerun, with assertion and contract evidence saved in `suggestions.json`. This adds an integration case alongside the four-app Node diagnosis suite.

The comparative pilot is complete. Its [results report](gatekeeper-graph/benchmarks/results/2026-11-24/README.md) records both the fast 13-case probe stage and the combined workflow's lack of improvement over the documented baseline.

1. **Investigate false acceptance and broader applicability.** General intent and value-flow fixes are implemented. In the repeated challenge study, ten repairs passed the public regression gate and failed hidden checks. Graph expansion improved efficiency over flat retrieval and did not beat the simple Git baseline. Real repositories and less complete revision histories remain open evaluation work.
2. **Wire the proven workflow into VS Code and decide how much of the Phase 1 build-time workflow goes into the final submission.** If it remains in scope, demonstrate one feature request through decomposition, a recorded decision, a pre-build warning, and a smoke test.

## Sources

- [Phase 1 project proposal](random/GateKeeper_Proposal_Final.pdf), page 1.
- [Phase 2 progress report](random/GateKeeper_Phase2_Progress_Report.pdf), pages 1–3.
- [Continuous Phase 2 report](random/GateKeeper_Phase2_Report_Continuous.pdf), pages 1–4. It includes the agent workflow diagram and repeats the same milestone plan.
- [Current CLI demo and recorded results](README.md#diagnosis-demo), [diagnosis implementation](gatekeeper-graph/src/gatekeeper_graph/diagnosis.py), and [end-to-end tests](gatekeeper-graph/tests/test_diagnosis.py).

The [controlled challenge report](gatekeeper-graph/benchmarks/challenge/results/2026-11-25/README.md) includes correctness, latency, token use, localization, false acceptance, budget changes, and corpus corrections.

**Latest iteration verification.** 144 offline unit/regression tests passed, one skipped, three live-provider tests deselected; benchmark execution modules were excluded. Real Vitest checks, Ruff, and strict mypy passed. No existing experimental trials or private oracles were replayed. See the [iteration report](gatekeeper-graph/benchmarks/focused/README.md).

**Groq follow-up verification.** 147 offline unit/regression tests passed, one skipped, three live-provider tests deselected. Ruff and strict mypy passed. No original 144-trial benchmark rerun was performed. The next work is contract/test alignment and general retrieval coverage, followed by pinned real-repository validation.

**Incremental-update verification.** 162 offline tests passed, one skipped, three live-provider tests deselected; Ruff and strict mypy passed. No model calls, Codex calls, or old repair benchmark reruns were needed. The cache is warm and session-local; global resolution and indexing still run after each event.

**Regression-selection verification.** 176 offline tests passed, one skipped, three live-provider tests deselected. The 60-observation upstream pilot used no models or hidden checks. The protocol and implementation were committed before measurements; all results, including full-suite fallback overhead and the missed success criterion, are retained.

**Independent validation, November 26.** Package source remained unchanged. All 14 verifier regression tests passed; evaluator lint/format and result/hash audits passed. All 36 new UFO observations are retained. No model calls, selector tuning, or old benchmark reruns were used. Full-suite fallback preserved detection on one historical regression but did not validate selective dependency coverage on a new repository.

**Graph lifecycle validation, November 26.** Package source remained unchanged. All 15 incremental-builder tests passed; evaluator/demo lint and formatting passed. All 66 comparisons and source/engine/protocol hashes were audited. Both fixture and real UFO demos produced identical graph bytes. No model calls or old benchmark reruns occurred. The existing full 176-test suite was not repeated for this graph-only evaluation.

**Cluster repair continuation, November 29.** The original thirteen saved observations were retained unchanged; seven unrecorded slots were appended with the same engine/settings and full-GPU placement guard. Eleven proposer/placement tests and the deterministic five-case preflight passed. Original and resumed model/engine/protocol/case/audit hashes were checked. The interrupted trial was not retried. No old benchmark rerun or repair tuning occurred; the resulting paired comparison again shows equal correctness with extra overall model cost.
