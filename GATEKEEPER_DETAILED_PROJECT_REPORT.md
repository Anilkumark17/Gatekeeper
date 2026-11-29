# GateKeeper: contributions, architecture, decisions, and user journeys

**Report date:** 25 November 2026  
**Implementation snapshot:** `debug`, through commit `72ad3fc`  
**Purpose:** explain what Anil built, what the subsequent work added, how GateKeeper operates, and what its evidence establishes.

## 1. Project overview

GateKeeper is a reasoning harness around a JavaScript/TypeScript codebase and its tests. It builds a code graph, retrieves relevant components from a developer's report, checks proposed repairs, and retains explicit requirements and design reasoning across sessions.

The current implementation is a Python CLI. Its strongest completed path is failure investigation and test-backed repair verification. The broader proposal also described generating a development plan from a vague feature request, guiding implementation, and showing decisions in a visual editor. Those parts are not complete.

The project has progressed through three stages:

```mermaid
flowchart LR
    A["Anil's foundation<br/>Parse code, build graph,<br/>summarize, retrieve context"]
    B["Your implementation work<br/>Diagnose, probe, verify repairs,<br/>record contracts and reasoning"]
    C["Your evaluation work<br/>Compare baselines, inspect failures,<br/>report benefits and negative results"]
    A --> B --> C
    C --> D["Current priority<br/>Validate on complete real repositories<br/>against equally checked documentation"]
```

The results support a working verification and traceability prototype. They do not establish that a reasoning graph is generally more accurate than Git rollback or ordinary documentation with the same executable checks.

## 2. How contributions were attributed

This report uses the reachable Git history, the present implementation, saved experimental results, and the PDFs in `random/`.

- **Anil:** Git author `Anilkumark17`; three foundational commits on 6 November 2026.
- **Your subsequent work — Khooshi Asmi:** seventeen implementation, evaluation, and documentation commits recorded under that Git author, from 18–25 November 2026, through the implementation snapshot above. You confirmed that Khooshi Asmi is the name to use for your contributions.
- Work completed through the coding assistant was AI-assisted under your direction. Git authorship identifies the recorded contribution stream; it does not establish who manually typed each line.

Commit counts are an audit aid, not a measure of effort or ownership percentage. The PDFs name Srividya, Khooshi, and Anil jointly; they do not provide an individual allocation of every planning or report-writing task. This report therefore does not assign sole ownership of the proposal or shared conceptual design.

There is one important historical distinction: the Phase 2 PDF describes graph retrieval as partly planned, while Anil's `ae0c880` commit contains the initial retrieval implementation. The PDF is a progress snapshot; the code history establishes that the initial R2 pipeline was already present before your later changes.

### Evidence used

| Evidence | What it establishes |
| --- | --- |
| [Original proposal](random/GateKeeper_Proposal_Final.pdf), page 1 | Motivation, original objectives, example workflow, quality criteria, and stop rule |
| [Phase 2 progress report](random/GateKeeper_Phase2_Progress_Report.pdf), pages 1–3 | Bottom-up architecture, local-model strategy, milestones, and known gaps at mid-submission |
| Git commits `f317c3b`, `e67aeb6`, `ae0c880` | Anil's initial indexer, summary/model layer, and context agent |
| Git commits `62e7e14` through `72ad3fc` | Subsequent diagnosis, correctness, verification, persistence, and evaluation work |
| [Project status](PROJECT_STATUS.md) | Current milestone status and remaining scope |
| [Frozen challenge results](gatekeeper-graph/benchmarks/challenge/results/2026-11-25/README.md) | The existing 144-trial comparison |
| [Latest focused report](gatekeeper-graph/benchmarks/focused/README.md) | False-accept investigation and matched-information persistence study |

## 3. What Anil implemented

### 3.1 Codebase indexer and graph foundation

**Commit:** `f317c3b` — `codebase indexer`.

Anil created the foundation that converts repository files into a deterministic graph:

1. Discover supported JavaScript/TypeScript files while ignoring generated and dependency directories.
2. Parse files with Tree-sitter.
3. Extract files, symbols, source ranges, hashes, imports, calls, references, literals, and identifiers.
4. Resolve relative imports, configured aliases, and re-exports into relationships between real symbols.
5. Build the graph and its reverse dependency index.
6. Save it as JSON and expose CLI operations for inspecting it.
7. Watch file events and rebuild after a debounce interval.

The initial work also included fixture repositories, parser/build/watch tests, the sample application, and the Python package/tool configuration.

**Why it matters:** later reasoning and diagnosis need reliable component identities and relationships. This layer supplies those identities instead of asking a model to invent a dependency map.

**Primary implementation:** [builder.py](gatekeeper-graph/src/gatekeeper_graph/builder.py), [parser](gatekeeper-graph/src/gatekeeper_graph/parser/core.py), [extractor](gatekeeper-graph/src/gatekeeper_graph/extractor/core.py), [resolver](gatekeeper-graph/src/gatekeeper_graph/resolver/core.py), [models.py](gatekeeper-graph/src/gatekeeper_graph/models.py), [watcher.py](gatekeeper-graph/src/gatekeeper_graph/watcher.py).

### 3.2 Summaries and the model abstraction

**Commit:** `e67aeb6` — `storing the summary the graph.json`.

Anil added the provider-neutral model layer, structured output handling, call statistics, model configuration, fake clients for tests, and summary generation stored on graph nodes.

The model layer supports local Ollama and LangChain-backed providers, including Groq. Summaries are generated with dependency ordering and reused when the relevant source identity/hash permits reuse.

**Why it matters:** natural-language summaries help connect a vague symptom to code, while a shared client interface allows the model backend to change without rewriting graph construction.

**Primary implementation:** [llm](gatekeeper-graph/src/gatekeeper_graph/llm/base.py), [summarizer.py](gatekeeper-graph/src/gatekeeper_graph/summarizer.py).

### 3.3 Initial context agent: R1 and R2

**Commit:** `ae0c880` — `context agent v0`.

Anil's initial context-agent commit includes both prompt analysis and graph retrieval:

| Stage | Initial responsibility |
| --- | --- |
| Pre-pass | Extract explicit filenames, names in backticks, quoted text, and stack frames |
| R1 intent analysis | Produce a typed description of the problem, observations, expectations, and useful search terms |
| Search and shortlist | Search symbol fields and preserve explicit references as pinned candidates |
| Anchor selection | Optionally let the model select from a bounded list of real candidates |
| Graph expansion | Follow relevant relationships around the selected code |
| Ranking and budget | Order context and fit snippets into the configured budget |
| ContextPack | Return a versioned object containing code, relationships, paths, gaps, and timing information |
| Handoff | Store the pack or deliver it to a registered handler |

The context agent supplies evidence for a later diagnosis. Its initial presence should not be confused with a complete diagnosis or repair engine.

**Primary implementation:** [context/agent.py](gatekeeper-graph/src/gatekeeper_graph/context/agent.py), [context/analyse.py](gatekeeper-graph/src/gatekeeper_graph/context/analyse.py), [context/search.py](gatekeeper-graph/src/gatekeeper_graph/context/search.py), [context/pack.py](gatekeeper-graph/src/gatekeeper_graph/context/pack.py).

## 4. What your subsequent work added

### 4.1 Diagnosis and executable repair probes

Commits `72fd403` and `f9af374` added the diagnosis CLI and verified its loop on planted bugs. The diagnosis compares relevant symbols with a supplied healthy source tree, ranks changed symbols, restores a candidate in an isolated copy, and checks whether the failing test becomes successful.

Commit `2d92b59` tightened retrieval validation around the actual planted discount cause. Commit `c6c2b68` measured local retrieval and documented the evaluation.

**Result:** GateKeeper progressed from “here is relevant context” to “here is a concrete source replacement that was checked against the failure.”

### 4.2 Independent applications and graph correctness

Commit `da63257` extended diagnosis validation across four independent fixture applications: shop, booking, library, and shipping.

Commit `8c8b3ea` corrected two structural issues:

- Value-flow edges and impact traversal must respect the provider-to-consumer direction.
- A method call on a known array/object receiver must not classify that receiver as a callable function. Actual function calls retain call edges.

**Result:** the work tested different domains and repaired graph semantics that could otherwise mislead retrieval and localization.

### 4.3 Contracts and Vitest integration

Commit `9d2cf75` linked explicit behavior contracts to code and tests. The shop example records the discount rule and reports whether the relevant test evidence is declared, failing, or verified.

Commit `43f4cf5` added Vitest JSON failure-report input, local reruns, and atomic repair suggestions. Commit `b7fddaf` completed Node/Vitest regression-gated repair paths.

**Result:** the workflow can start from a real test-runner artifact instead of requiring the developer to rewrite the failure as a prompt.

### 4.4 Conditional repair and retrieval robustness

Commit `f853b47` introduced conditional repair routing and the challenge corpus. The repair engine tries bounded source restorations, returns an accepted repair directly, and invokes the coding agent only when those attempts remain unresolved and an agent is configured.

The subsequent implementation also improved intent/retrieval coverage through general mechanisms: retaining useful query phrases when model output is empty, capping unsupported confidence, splitting identifiers for search, and improving nested producer/consumer extraction.

**Result:** a successful native repair no longer needs an additional coding-agent response merely to repeat the fix. The graph and retrieval still have coverage limits.

### 4.5 Evaluation and correction of the experimental corpus

Commits `fc14c34` and `97de0d2` introduced and reported a 15-case comparison against an agent and a documented agent. Commits `d37abb2` and `925e676` corrected the challenge generator and recorded the 24-case, 144-trial study.

Your work included preserving configuration, trial records, token accounting, correctness, latency, localization, false accepts, corpus corrections, and negative results. The final challenge study includes interacting defects and cases without healthy history.

**Result:** the project now has evidence that can challenge its own claims. This is a substantive contribution even when a baseline performs as well or better.

### 4.6 Persistent reasoning and stronger verification

Commit `3181111` added persistent requirements, assumptions, and design decisions, plus stronger shared acceptance checks. Commit `72ad3fc` analyzed the existing trials without rerunning them and reported a five-case persistence evaluation.

The new capability records what should remain true, why it matters, which symbols it governs, and which tests check it. Evidence survives a new process and becomes stale when relevant tracked inputs change.

**Result:** reasoning is now repository data linked to executable checks, rather than information available only in a chat session.

### Contribution boundary in one table

| Area | Anil's recorded contribution | Your recorded contribution |
| --- | --- | --- |
| Repository graph | Initial parser, extractor, resolver, storage, reverse index, watcher | Direction/reference corrections, additional extraction fixes, contract/reasoning attachment |
| Models and summaries | Initial model interface, providers, statistics, summary generation/cache | Later integration and usage handling; experimental accounting |
| Context retrieval | Initial R1/R2, search, shortlist, expansion, ranking, ContextPack | Retrieval validation, robustness fixes, broader diagnosis integration |
| Diagnosis | Initial handoff boundary | Changed-symbol ranking, rollback probe, concrete checked suggestions |
| Verification | Foundational unit tests | Public/regression acceptance, assertion preservation, Node/Vitest integration, linked reasoning checks |
| Persistent intent | Conceptual proposal is joint; initial graph was primarily code structure | Explicit requirements, assumptions, decisions, evidence persistence, change detection |
| Evaluation | Initial fixtures and context tests | Four-app diagnosis checks, 15-case pilot, 144-trial study, false-accept analysis, five-case matched-information study |

## 5. Current architecture

```mermaid
flowchart TB
    Repo["Target JS/TS repository"] --> Index["Parser, extractor, resolver"]
    Watch["File watcher<br/>debounced cached parsing"] --> Index
    Index --> Graph["Code graph<br/>nodes, edges, reverse index"]
    Graph --> Store["Saved graph JSON"]
    Model["LLMClient<br/>local Ollama or configured provider"] -.-> Summary["Optional summaries"]
    Summary --> Graph

    Records["Requirement, assumption,<br/>decision manifest"] --> Attach["Attach governing and test links"]
    Attach --> Graph

    Question["Developer report"] --> Context["Context pipeline<br/>intent, search, selection,<br/>expansion, ranking, budget"]
    Store --> Context
    Model -.-> Context
    Context --> Pack["ContextPack JSON"]
    Pack --> Diagnose["diagnose<br/>rank changes and probe top candidate"]
    Vitest["Vitest failure JSON"] --> Diagnose
    Healthy["Supplied healthy source tree"] --> Diagnose

    Question --> Repair["repair<br/>strategy-specific candidates<br/>and bounded restorations"]
    Graph --> Repair
    Healthy --> Repair
    Repair --> Gate["Shared repair acceptance gate"]
    Diagnose --> Gate
    Tests["Public suite, regression suite,<br/>linked reasoning checks"] --> Gate
    Gate --> Result["Accepted edits or unresolved/rejected result"]
    Records --> ReasonChecks["Explicit reasoning check"]
    ReasonChecks --> Evidence["Evidence cache<br/>bound to tracked input hashes"]
    Repair --> Fallback["Coding agent<br/>only if native search is unresolved<br/>and agent is configured"]
    Fallback --> Gate
```

This diagram groups responsibilities. It does not imply every command executes every stage. In particular, the full `context` command and the lighter candidate-retrieval path inside `repair` are separate implementations.

### 5.1 Core components and responsibilities

| Component | Input | Output | Main implementation |
| --- | --- | --- | --- |
| Discovery/parser | Repository files | Syntax trees and file identities | `builder.py`, `parser/` |
| Extractor/resolver | Syntax and project import configuration | Symbols and resolved relationships | `extractor/`, `resolver/` |
| Graph/store | Nodes and edges | Deterministic graph JSON and reverse relationships | `models.py`, `store.py`, `reverse_index.py` |
| Model layer | Text plus schema/configuration | Structured response and usage statistics | `llm/` |
| Context pipeline | Question, saved graph, source root | ContextPack | `context/` |
| Diagnosis | ContextPack or Vitest report, source, healthy baseline | Ranked candidates and an isolated repair probe | `diagnosis.py` |
| Conditional repair | Symptom, strategy, source, optional baseline/agent | Accepted edits or unresolved result | `repair.py` |
| Shared verification | Exact proposed edits and tests | Acceptance/rejection evidence | `verification.py`, `repair.check_patch` |
| Reasoning persistence | Explicit declarations and code/test links | Typed graph records and fresh/stale/violated findings | `reasoning.py` |
| Experiment harness | Case definitions, configuration, strategies | Per-trial observations and aggregate metrics | `benchmark.py`, `challenge.py`, `benchmarks/focused/` |

### 5.2 What the graph actually contains

A symbol has a stable identity such as `src/math.js#applyDiscount`, plus a file, kind, line range, and source hash. Files, modules, external packages, contracts, requirements, assumptions, and decisions also have typed representations.

Relationships include imports, calls, references, value flow, containment, governing declarations, and test links. The schema contains additional relationship types, but their presence in the schema does not establish complete extraction coverage. React render/prop/hook/context coverage remains incomplete.

```mermaid
flowchart LR
    Rule["Requirement<br/>discount before tax"] -->|GOVERNS| Checkout["checkout"]
    Rule -->|GOVERNS| Discount["applyDiscount"]
    Rule -->|TESTED_BY| Check["discount behavior test"]
    Checkout -->|CALLS| Discount
    Rate["DISCOUNT_RATE"] -->|FLOWS_INTO| Discount
    Decision["Design decision<br/>preserve configured rate"] -->|GOVERNS| Discount
```

This example illustrates how structure and declared reasoning connect. The parser establishes code relationships; a developer-authored record establishes the intended rule; test execution establishes bounded evidence about behavior.

## 6. Architecture and design choices

The first five choices below are explicitly reflected in the proposal/Phase 2 design. Later choices are visible in the implemented verification and evaluation work.

| Choice | Why it was made | Benefit | Cost or limit |
| --- | --- | --- | --- |
| Build code structure before reasoning records | Requirements need real symbols and source locations to attach to | Grounded links and inspectable evidence | Static structure cannot explain every runtime interaction |
| Use local parsers for the graph | Code structure should come from source analysis | Deterministic construction without a model call per relationship | Resolver and extraction rules need correctness work |
| Keep models behind `LLMClient` | Local Qwen is a target; alternative providers support iteration | Backend flexibility and common schemas/statistics | Results depend on the actual configured model and provider |
| Split analysis, retrieval, and diagnosis | A small model can interpret text and choose supplied candidates | Bounded model responsibility; dependency traversal stays in code | Several stages can add overhead or lose useful context |
| Constrain selection to real shortlist entries | A model response should not invent a code identity | Supplied candidate IDs remain grounded | A missed shortlist cause cannot be recovered merely by selecting better |
| Preserve explicit frames/files and report gaps | Explicit evidence should survive ranking and budgets | Better traceability and clearer incomplete coverage | Confidence remains heuristic rather than calibrated probability |
| Use JSON/Pydantic contracts | Stages need inspectable, versioned inputs and outputs | Easier replay, validation, CLI integration, and testing | Schemas require maintenance as capabilities expand |
| Use a temporary repair copy | A probe should test a proposal without applying it to the checkout | Reviewable source edits and bounded experiment isolation | Copying dependencies and rerunning tests add latency; this is not an OS security sandbox |
| Try source restorations before coding-agent fallback | Healthy history can already contain a valid repair | Avoids unnecessary agent calls when a proposal verifies | Same-symbol restoration is limited; healthy reference history may not exist |
| Require regression and executed-test evidence | A passing process alone may hide missing or skipped checks | Rejects some vacuous or regressive repairs | Missing assertions and untested branches can still produce false acceptance |
| Separate declarations from evidence | A recorded requirement is not proof that code satisfies it | Clear declared/stale/verified/violated states | Test quality and static dependency coverage bound the claim |
| Compare persistent context with equally checked docs | More executed tests can masquerade as better reasoning | Isolates scheduling from reasoning benefits | Current small study demonstrates automation, not a semantic accuracy gain |
| Defer UI, daemon work, and full reruns | Current priority is evidence of benefit at low cost | Concentrates work on correctness and evaluation | Proposed editor experience remains unfinished |

The watcher now reuses per-file parsing and extraction by content hash, then refreshes all relationships and indexes. The cache is memory-resident within a watch session; restarting is cold. Summary reuse is a separate capability. See the [incremental design](gatekeeper-graph/docs/incremental.md).

## 7. User journey A: initialize and ask about a failure

The user is a developer working on a target JS/TS repository. GateKeeper itself runs from the Python package directory; the target repository is the code being analyzed.

1. Select the target repository and an output location outside it.
2. Build a graph. Optionally configure a model and use watching/summaries.
3. Describe the symptom or provide explicit file/frame/name evidence.
4. Receive a ContextPack with relevant code, relationships, source snippets, confidence, and coverage gaps.
5. Use `diagnose` or `repair` to test an actual repair proposal.
6. Review the returned edits and evidence before applying a change to the real checkout.

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant CLI as GateKeeper CLI
    participant Graph as Graph builder/store
    participant Context as Context pipeline
    participant Probe as Diagnosis/repair verifier
    Dev->>CLI: Build graph for target repository
    CLI->>Graph: Parse, resolve, save graph
    Graph-->>Dev: Graph location and build statistics
    Dev->>CLI: Describe symptom and provide graph/root
    CLI->>Context: Analyze and retrieve context
    Context-->>Dev: ContextPack, paths, snippets, gaps
    Dev->>CLI: Request diagnosis or repair
    CLI->>Probe: Test proposed edits in a copy
    Probe-->>Dev: Accepted suggestion or unresolved result
    Note over Dev,Probe: A returned suggestion is not automatically applied to the checkout
```

Example commands, from `gatekeeper-graph`:

```sh
uv run gatekeeper build /path/to/app --out /tmp/gatekeeper-app.graph.json
uv run gatekeeper context /tmp/gatekeeper-app.graph.json \
  "The discount is too small" --root /path/to/app \
  --out /tmp/gatekeeper-context.json --json
```

The `context` command's default handoff saves a timestamped pack beside the graph when no handler is registered. Creating that pack does not by itself run diagnosis.

## 8. User journey B: diagnose a reported test failure

### 8.1 With a saved ContextPack

The developer supplies the pack, a failing test, the current source tree, and a healthy baseline directory. The baseline is an actual source tree; the CLI does not automatically discover every useful Git revision.

```sh
uv run gatekeeper diagnose /tmp/gatekeeper-context.json \
  --root /path/to/app --baseline /path/to/healthy-app \
  --test tests/discount.test.mjs --out /tmp/diagnosis.json
```

The diagnosis path ranks changed symbols that appear in the retrieved context and probes its top candidate. It first requires reproduction of the selected failure, then checks the replacement, then uses the shared regression/acceptance gate.

### 8.2 With a Vitest JSON report

```sh
uv run gatekeeper diagnose \
  --vitest-report /tmp/vitest-failures.json \
  --graph /tmp/gatekeeper-app.graph.json \
  --root /path/to/app --baseline /path/to/healthy-app \
  --out /tmp/suggestions.json
```

The workflow extracts failed assertion names/messages, normalizes paths, retrieves context, reproduces the failure with the locally installed Vitest, and tests the proposed restoration. Multiple failing test files require selecting a file with `--test`.

The JSON output contains ranked candidates, probe outcomes, applicable contract traces, and a suggested replacement only when verification succeeds. Diagnosis handles one selected test file and the top candidate per invocation; it is not a general multi-change search.

### 8.3 Concrete example: discount regression

For a cart worth 100, the shop's declared rule applies a 10% discount followed by 8% tax, producing **97.20**. If the discount constant changes from `0.1` to `0.01`, the behavior becomes wrong even though checkout still executes.

The expected investigation is:

```mermaid
flowchart LR
    Symptom["Developer: discount too small"] --> Relevant["Retrieve checkout,<br/>discount function, rate, contract"]
    Relevant --> Difference["Compare relevant symbols<br/>with healthy baseline"]
    Difference --> Suspect["Rank changed discount rate"]
    Suspect --> Copy["Restore rate in temporary copy"]
    Copy --> Test["Reproduce failure,<br/>then check repaired behavior"]
    Test --> Regress["Regression and linked checks"]
    Regress --> Suggestion["Return source replacement<br/>and test evidence"]
```

Finding the rate in the context and verifying a source change are separate outcomes. A good context pack is useful, but a test is still needed to check the actual proposal.

## 9. User journey C: conditional repair and agent fallback

The `repair` command supports three strategies:

| Strategy | Candidate information |
| --- | --- |
| `git` | Changed source symbols from the supplied baseline, without graph-based retrieval ranking |
| `retrieval` | Intent analysis and flat symbol shortlist, without graph expansion |
| `graph` | Intent analysis, shortlist, and dependency/value-flow expansion |

The conditional repair path uses its own candidate retrieval; it does not execute every full ContextPack stage such as optional anchor selection and snippet budgeting.

For native proposals, the current implementation considers single-symbol and two-symbol restorations among up to six ordered changed symbols, with at most twelve proposals. These bounds make the search manageable and comparable across configurations.

```mermaid
flowchart TD
    Start["Symptom and current source"] --> Candidates["Build candidates for chosen strategy"]
    Candidates --> History{"Healthy baseline supplied?"}
    History -->|Yes| Native["Try bounded symbol restorations"]
    Native --> Check{"Shared acceptance gate passes?"}
    Check -->|Yes| Return["Return accepted edits directly"]
    Check -->|No, proposals remain| Native
    Check -->|No, search exhausted| Config{"Coding agent configured?"}
    History -->|No| Config
    Config -->|No| Unresolved["Return unresolved"]
    Config -->|Yes| Agent["Ask coding agent for exact edits"]
    Agent --> AgentCheck{"Same acceptance gate passes?"}
    AgentCheck -->|Yes| AgentReturn["Return agent-verified edits"]
    AgentCheck -->|No| Rejected["Return rejected result"]
```

Example with native repair and optional agent fallback:

```sh
uv run gatekeeper repair --root /path/to/app \
  --question "The discount is too small" \
  --baseline /path/to/healthy-app --strategy graph \
  --runner node --agent-model gpt-6.2-sol --out /tmp/repair.json
```

Omitting `--agent-model` leaves unresolved native cases unresolved. Without healthy history, native restoration cannot supply a repair; a configured agent can attempt a new change, which still must pass the acceptance gate.

## 10. What happens inside repair acceptance

Acceptance is shared by direct repair and the diagnosis workflow. The verifier:

1. Copies the target repository into a temporary working directory, excluding Git metadata.
2. Runs the original public suite to record the executed test inventory.
3. Applies exact replacements in allowed source files; the expected old text must match once.
4. Runs the repaired public/regression suite.
5. Requires successful execution of named tests, preserves previously executed tests, and rejects an increase in skipped checks.
6. Evaluates linked reasoning checks and rejects a proposal if a relevant record is not verified.
7. Returns a decision without applying the source edits to the developer's checkout.

Node TAP output and Vitest JSON provide execution evidence. Missing, failing, or incomplete execution cannot establish verification. The private benchmark oracle is a separate evaluator-only path and is not an input to normal repair acceptance.

These checks reduce specific acceptance mistakes. They cannot establish behaviors that no available test or requirement describes, nor do they prove that a natural-language statement is universally true.

## 11. User journey D: persistent requirements, assumptions, and decisions

### 11.1 What the developer records

A reasoning item contains an ID, kind, statement, rationale, source symbols, test paths, and a test runner. For example:

```json
{
  "id": "optional-base",
  "kind": "assumption",
  "statement": "A request path remains usable when the optional base URL is absent.",
  "rationale": "Callers can configure URL policy independently of a base URL.",
  "symbols": ["src/component.mjs#fullPath"],
  "tests": ["checks/contract.mjs"],
  "runner": "node"
}
```

The developer must use real symbol IDs and provide checks appropriate to the repository. Capturing reasoning is currently explicit; GateKeeper does not automatically infer every requirement or record every conversation as a design decision.

```sh
uv run gatekeeper reasoning add --root /path/to/app --item /path/to/item.json
uv run gatekeeper reasoning inspect --root /path/to/app
uv run gatekeeper reasoning check --root /path/to/app
```

### 11.2 Where it persists

- `.gatekeeper/reasoning.json` contains the versioned declarations. Commit it with its tests.
- `.gatekeeper/evidence.json` contains local execution evidence and fingerprints. It survives sessions on disk but is ignored as generated state in the GateKeeper repository.
- Rebuilt code graphs contain typed reasoning nodes and links to governed symbols and tests.
- Context expansion can include reasoning records when their governed code is retrieved.

A fingerprint includes the declaration and the tracked linked files, reachable static dependencies, and tests/dependencies. Inspection recomputes it. Relevant source changes invalidate old evidence rather than inheriting an earlier green result.

### 11.3 State transitions

```mermaid
stateDiagram-v2
    [*] --> declared: Record added
    declared --> verified: Executable checks pass
    declared --> violated: Checks fail or do not execute
    declared --> unmapped: Linked symbol missing
    verified --> stale: Tracked input changes
    violated --> stale: Tracked input changes
    stale --> verified: Checks pass on new inputs
    stale --> violated: Checks fail on new inputs
    stale --> needs_review: Checks unavailable or absent
    unmapped --> declared: Links repaired
    needs_review --> verified: Mapping and checks completed
```

This diagram shows the main lifecycle, not every possible error transition. `inspect` does not execute tests. `check` runs and persists them. Repair acceptance runs checks against the proposed temporary source and requires verified relevant findings.

There is no new background violation monitor. Explicit CLI checks and repair verification provide enforcement; static coverage, external services, dependency environment changes, and runtime-only relationships remain limits.

The original `gatekeeper.contracts.json` contract format also remains supported. It supplies declared behavior and diagnosis traces. The newer reasoning manifest adds requirement/assumption/decision kinds, rationale, persistent evidence, and change detection. These two formats coexist; they have not been fully consolidated.

## 12. Data flow and artifacts

### 12.1 End-to-end data movement

```mermaid
flowchart LR
    Source["Source files"] --> Parse["Local syntax and resolution"]
    Parse --> Graph["Graph JSON"]
    Prompt["Symptom, file, stack frame"] --> Intent["Typed intent"]
    Graph --> Retrieve["Retrieve relevant components"]
    Intent --> Retrieve
    Retrieve --> Context["ContextPack or repair candidates"]
    Context --> Proposal["Source restoration or agent proposal"]
    Proposal --> Exec["Temporary source plus executable checks"]
    Public["Available public tests"] --> Exec
    Records["Reasoning declarations and linked tests"] --> Exec
    Exec --> Decision["Accepted, rejected, or unresolved"]
    Decision --> Output["Repair/diagnosis JSON"]
    Exec --> Cache["Explicit persistent checks save evidence"]
```

The public tests and developer records enter verification. Hidden experiment checks do not enter intent analysis, retrieval, or repair generation.

### 12.2 Artifact inventory

| Artifact | Contains | Producer | Consumer / persistence |
| --- | --- | --- | --- |
| Saved graph JSON | Nodes, edges, hashes, summaries where available, reverse/search data | Graph build/watch | Search, context, diagnosis; saved across sessions |
| Intent | Problem classification, observations/expectations, names/files, phrases, confidence | R1 analysis | Shortlisting and expansion |
| ContextPack JSON | Relevant nodes, source snippets, edges, paths, mapped tests, gaps, budgets, timings | Full context pipeline | Developer, diagnosis CLI, or external handler |
| `gatekeeper.contracts.json` | Explicit behavior-to-code/test links | Developer | Graph attachment and diagnosis traces |
| `.gatekeeper/reasoning.json` | Requirements, assumptions, decisions, rationale, links, runner | Developer / `reasoning add` | Graph builder and reasoning checks |
| `.gatekeeper/evidence.json` | Status, fingerprint, detail, tracked files | Explicit persistent checks | Later sessions and stale-evidence inspection |
| Diagnosis / `suggestions.json` | Ranked candidates, failure reproduction, repaired execution, proposed replacement | Diagnosis | Developer or external integration |
| `repair.json` | Accepted edits, route, candidates, attempts, agent usage, latency/tokens | Conditional repair | Developer or external harness |
| Experiment trials/configuration | Per-case outcomes, metrics, repeats, conditions, corpus checksums | Experiment harness | Offline analysis; not runtime repair context |

The “harness” is the orchestration around the code/model: preparing inputs, choosing an action, running tests, measuring outcomes, and preserving results. The experiment harness measures GateKeeper; it is distinct from the code graph and from the coding model.

## 13. What the evaluations show

### 13.1 Four-app diagnosis validation

The fixture work covers shop discount, booking expiry, library overdue loans, and shipping weights. These demonstrate that the CLI diagnosis path works across separate small applications. They are planted fixtures, not a production benchmark.

### 13.2 Fifteen-case pilot

The pilot compared an agent alone, an agent with documentation/decisions, and a documented agent assisted by GateKeeper.

| Configuration | Top-three diagnosis | Test-passing patch | Median combined response |
| --- | ---: | ---: | ---: |
| Agent | 15/15 | 15/15 | 27.3 s |
| Agent with documentation | 15/15 | 15/15 | 32.5 s |
| Documented agent with GateKeeper | 15/15 | 15/15 | 32.9 s |

GateKeeper's separate native retrieval/probe stage verified 13/15 cases, but the combined workflow did not improve median response time over documentation. The saved protocol's stop rule returned **stop**. That negative result must remain visible.

### 13.3 Existing 144-trial challenge comparison

Twenty-four synthetic cases × three configurations × two repeats produced 144 observations.

| Configuration | Correct repairs | False accepts | Median latency | Total reported tokens | Full localization |
| --- | ---: | ---: | ---: | ---: | ---: |
| Git rollback + fallback | 45/48 | 3/48 | 0.70 s | 339,766 | 48/48 |
| Flat retrieval + fallback | 44/48 | 4/48 | 16.32 s | 1,124,739 | 48/48 |
| Graph + fallback | 45/48 | 3/48 | 3.96 s | 436,076 | 46/48 |

Graph used 61.2% fewer reported tokens than flat retrieval and was faster in 40/48 matched pairs. Git was faster than graph in every matched pair and achieved the same overall correctness. No-history cases required an agent in every trial for every strategy.

The latest iteration analyzed these saved observations only. It did not rerun the repairs or private oracle. The false accepts divide into:

- Five boundary-condition changes missed by the available checks.
- Four partial repairs that left an interacting unit-scale defect.
- One unsupported change in a branch the checks did not exercise.

Eight of the ten falsely accepted repairs had complete localization. This shows why locating the right code and verifying the complete repair are different problems.

### 13.4 Five-case persistent-context study

The development set consists of five independently authored reductions inspired by Axios optional-base handling, a Node event-order race, queue cancellation settlement, and two historical GateKeeper defects. It does not run the complete upstream repositories.

Each case supplied the same declarations, code, and executable checks to documentation and persistent-context configurations. Three repeats tested a known-bad proposal and a benign edit: ninety small observations across five distinct cases, not ninety bugs.

| Configuration | Bad proposals rejected | Benign edits accepted | Linked failure identified | Median gate latency |
| --- | ---: | ---: | ---: | ---: |
| Documentation available; default tests only | 0/15 | 15/15 | 0/15 | 0.212 s |
| Documentation; listed checks explicitly scheduled | 15/15 | 15/15 | 15/15 | 0.318 s |
| Persistent reasoning; automatic linked checks | 15/15 | 15/15 | 15/15 | 0.326 s |

All five persistence lifecycle checks detected stale evidence after edits, retained a violation in a fresh process, and returned to verified after restoring correct code. No model calls were used.

The positive result is automatic enforcement and persistent traceability. The matched documentation control was equally accurate and slightly faster in this run. Diagnostic identification means finding the violated declared record and its link; it is not an independent root-cause or model-reasoning comparison.

### 13.5 Engineering verification at the original snapshot

The last implementation iteration passed 144 offline unit/regression tests, with one existing skip and three live-provider tests deselected. Ruff and strict mypy passed, including real Vitest integration. Benchmark execution modules were excluded to avoid replaying older corpora.

Those **144 unit tests are separate from the 144 experimental trials**. This report-writing task did not rerun either study.

### 13.6 Groq follow-up: latest conditional repair versus documented proposer

A follow-up on 25 November used Qwen 3.8 27B through Groq for both configurations: five development reductions, two repeats, and twenty completed observations. The direct documented proposer and the GateKeeper-assisted workflow both passed 8/10. GateKeeper used 11,234 reported tokens versus 9,274 and had a median active workflow time of 1.767 seconds versus 1.430 seconds. It avoided two repair calls but added ten context calls, so the run demonstrated no overall accuracy or efficiency gain.

Both arms failed the cancellation case's rejection-oriented test; the prose only explicitly requires settlement, exposing a specification/test ambiguity. One rate-limit interruption was preserved, and forced waiting was measured separately. These are text-only API proposals, not a rerun of the earlier Codex tool-agent study or full production repositories. The [Groq report](gatekeeper-graph/benchmarks/focused/groq-results-2026-11-25/README.md) contains the complete setup, failure analysis, timing qualifications, and raw evidence. Implementation and saved-study additions after the original snapshot are tracked separately in Git.

### 13.7 Incremental indexing: a measured engineering improvement

The later incremental implementation caches file extraction facts by path/content hash and reuses them across watch events. All 30 measured edited-file pairs and three unchanged-update pairs produced graph bytes identical to full rebuilding. Each edit parsed one file; unchanged updates parsed none. Tests cover file lifecycle, aliases, re-exports, declarations, parser eligibility, failed updates, and cache isolation from mutable graph nodes.

On Vitest 5.0.5's 63-file distributed JavaScript tree, median-sized-file updates decreased from 5.032 seconds to 0.369 seconds (13.65x), and largest-file updates decreased from 5.009 seconds to 1.852 seconds (2.71x). Two smaller existing fixtures improved by 1.35–1.72x, saving only milliseconds. These are warm indexing measurements over five repeats per workload, not improvements to repair accuracy or API token use. The cache is in memory and global resolution/indexing still execute. A general illegal receiver self-reference was fixed in both compared builders during preflight. No models were needed; 162 offline tests, Ruff, and strict mypy passed. [Results and limitations](gatekeeper-graph/benchmarks/incremental/results/2026-11-25/README.md).

### 13.8 Change-aware regression verification: bounded efficiency gain

Khooshi Asmi added an opt-in Node/Vitest verifier that records the last passing suite's test names/counts and input hashes, then selects affected test entry files using function-body changes, graph dependencies, and existing requirement links. Unaffected passing evidence survives sessions. Structural changes use file dependencies; uncertain coverage or configuration changes trigger full discovery. Skips, missing original tests, unstable inputs, and missing declaration links block acceptance. Failures preserve the prior passing checkpoint. The existing repair acceptance gate remains unchanged.

The implementation and five-case protocol were committed as `c842378` before measurement. Sixty observations compared direct full execution, transitive file selection, and graph impact selection: five regressions in two complete pinned upstream D3 repositories, three regression repeats and one benign control per configuration. Upstream tests were unchanged. Four changes were seeded and one partially reintroduced a historical sine-endpoint fix; these are development cases, not blind holdouts. All configurations detected 15/15 regression observations and accepted 5/5 benign controls.

Median warm verification time was 0.532 seconds for full execution, 0.624 seconds for file selection, and 0.429 seconds for impact selection: **19.3% less than full execution and 31.2% less than file selection**. Impact selection executed 18 test files/267 test cases versus 126/1,122. Four function edits selected one file instead of ten. The configuration case used the full suite and was **11.9% slower** with impact planning. Initial priming cost a median 0.747 seconds and was excluded from those timings.

The fixed criterion required a 30% median time reduction against full execution on at least three cases, with no missed regressions or unnecessary benign rejections. **Zero cases met that timing threshold.** The result supports reduced warm verification work under bounded static assumptions, without proving general repair improvement, novelty, arbitrary-JavaScript soundness, or elimination of the old ten false accepts. No models or full repair benchmark reruns were used. Fourteen new regression tests brought the offline suite to 176 passed, one existing skip and three live-provider tests deselected; Ruff, strict mypy and wheel packaging checks passed. See the [report and raw data](gatekeeper-graph/benchmarks/regression-selection/results/2026-11-25/README.md) and [architecture/usage](gatekeeper-graph/docs/regression-selection.md).

### 13.9 Independent UFO validation: speedup did not generalize

On 26 November, Khooshi Asmi evaluated the unchanged `c842378` verifier against one historical URL-base regression in UFO, a third repository outside the D3 development set. The case restores the two functional lines preceding upstream fix `5cd9e676…`, keeping the complete upstream runtime suite unchanged. Protocol and evaluator were committed as `2f075ee` before preflight or measurements; source hashes match the original study. Three repeats, regression/benign edits, cold/warm states and three configurations produced 36 observations. These are repeated observations of one bug.

All configurations detected 3/3 bad edits and accepted 3/3 benign edits per cache state. Every impact run used full-suite fallback and executed all 13 files/489 tests. Median warm time was 0.621 seconds with impact selection versus 0.518 seconds direct execution (**19.8% slower**). From a new CLI process it was 0.917 versus 0.563 seconds (**63.0% slower**). File selection was 0.614 seconds warm and 0.962 seconds cold. Priming cost a median 0.808 seconds, excluded from these comparisons. Star exports, dynamic calls and JSON fixture loading triggered the frozen coverage guards.

The fixed 30% timing criterion failed. This independently selected TypeScript project provides negative performance evidence, not proof of general selective coverage: no selective route occurred. Although larger by test count, its runtime suite remained subsecond, so effectiveness on costly suites remains untested. Fourteen verifier regression checks and evaluator/result audits passed. No model calls, source changes, case substitution or old benchmark reruns occurred. The [report, protocol and all observations](gatekeeper-graph/benchmarks/regression-selection/heldout/results/2026-11-26/README.md) preserve the failure to generalize.

### 13.10 Independent graph-maintenance lifecycle evaluation

Khooshi Asmi froze the package source at `c842378` and committed the contribution boundary, two-project protocol and evaluator as `6e7338b` before measurement. Three paired sessions on complete pinned UFO and Radash checkouts exercised cold/no-op builds, function edits, additions, renames, alias introduction/remapping, deletion, declaration edits, invalid manifests and recovery. Worker order was randomized and memory measured in fresh processes. All **60/60 successful graph pairs matched actual serialized bytes**, and both builders rejected all **6/6 invalid-manifest pairs** before recovering correctly. Component links, unresolved imports, declaration hashes and parse counts also passed explicit checks.

Median warm body-edit build time fell from 98.7 to 34.1 ms on UFO (**2.89×**) and 385.2 to 42.4 ms on Radash (**9.08×**), parsing one file rather than 22/23. Both repositories exceeded the fixed 25% warm reduction criterion on all nine warm phases; at least five were required. Including serialization gives smaller gains of **2.53× and 6.54×**. Cold builds were **2.9% and 0.8% slower**. Median process-lifetime peak RSS increased slightly: 63.56→63.88 MiB and 76.08→76.34 MiB. These peaks include imports, earlier phases and serialization, not just cache allocation.

This supports the engineering contribution of maintaining the existing code-and-requirement-declaration graph efficiently while preserving full-rebuild output on the measured projects. It does not demonstrate a new parsing algorithm, better repairs, behavioral requirement satisfaction or complete runtime coverage. Both projects are small TypeScript utility libraries; UFO was already used in another evaluation, so this is not blind validation. The full and incremental builders share parser/resolver limitations. Global relationships/indexes still rebuild and the cache remains session-local.

All 15 existing incremental-builder tests and evaluator/demo lint/format checks passed. The demo now accepts an upstream repository and source file; its UFO run parsed 22 files initially, zero after no change and one after an edit, with full-rebuild graph equivalence. Source/engine/protocol hashes and all observations were audited. No model calls, engine fixes or old repair benchmark reruns occurred. See the [contribution statement](gatekeeper-graph/docs/contribution.md), [report and raw evidence](gatekeeper-graph/benchmarks/incremental/lifecycle/results/2026-11-26/README.md) and [demo instructions](gatekeeper-graph/docs/incremental.md).

### 13.11 Cluster-hosted 7B repair comparison

The local harness now supports Ollama text-only repair proposals through an SSH-forwarded GPU endpoint. A five-case, two-repeat comparison with the documented direct proposer recorded all 20 planned slots: 19 completed and one retains an earlier connection failure. The continuation appended only seven previously unrun slots, preserving the initial thirteen observations, failed slot, engine, prompts, cases and generation settings. Both runs used pinned Qwen2.5-Coder 7B Q4_K_M, 8,192 context, temperature zero and zero retries. Full-GPU placement is checked after warmup and before each new trial; a prior CPU fallback was excluded before scoring.

On the **nine fully paired completed attempts**, both configurations produced **2/9 accepted, evaluator-correct repairs**, with zero observed false accepts and 9/9 top-three localization. GateKeeper used **9,493 vs 7,992 model tokens (+18.8%)**, 16 vs 9 total model requests, and 7 vs 9 repair-proposal requests. Descriptive median workflow time was **4.737 vs 4.039 seconds (+17.3%)**. The sessions are unevenly represented across arms and resumed node identity may differ, so these timings are not a stable GPU efficiency result.

Both approaches fixed only the value-flow case in both repeats. GateKeeper used tested native restoration from healthy source; the direct model proposed passing edits with the same healthy-source access. Eight proposals failed exact-edit application and seven applied but failed the common public/linked-check gate. This pilot therefore shows neither improved repair correctness nor a graph-specific advantage; it also reflects a strict text-edit interface and the retained queue prose/test ambiguity. These are five previously used development reductions, not independent real-repository bugs. Eleven proposer/GPU-guard tests, deterministic preflight and saved-row/hash audits passed. No Codex, paid API or original 144-trial rerun was used. See [results and all evidence](gatekeeper-graph/benchmarks/focused/ollama-results-2026-11-29/README.md).

## 14. Status against the original scope

| Original objective / milestone | Current state | What remains |
| --- | --- | --- |
| Code graph and context retrieval | Implemented for the prototype | Broader static/runtime coverage, folder-level grouping, incremental relationship resolution; per-file parsing reuse is implemented |
| Efficient graph maintenance | Warm speedup with exact full-rebuild equivalence on two upstream lifecycle evaluations | Cold overhead, slightly higher memory, large-project scaling; not a repair-quality or novelty claim |
| Persist requirements, assumptions, and decisions | Implemented through explicit records and executable links | Automatic capture/decomposition, stronger real-repository evidence, possible format consolidation |
| Rank and probe a failure | Implemented through CLI | Added/renamed symbols, more complex multi-change repairs, stronger confidence/coverage calibration |
| Return checked repairs and use agent only if unresolved | Implemented with shared acceptance | Missing-specification errors and false acceptance under incomplete checks |
| Reuse unaffected regression evidence | Opt-in verifier; D3 warm gain, independent UFO fallback slower | Wider static/runtime coverage and costly-suite evidence; fixed 30% targets unmet; independent selective coverage unvalidated |
| Feature request to guided build plan | Incomplete | Automated decomposition, interfaces, stepwise execution, measured pre-build warnings |
| Visual reasoning graph and VS Code workflow | Deferred | Daemon, sidebar, user confirmation interaction |
| Show advantage over documented baseline | Not demonstrated generally | Equally checked real-repository comparisons and a predeclared useful benefit |

The Phase 1 proposal's three objectives and the Phase 2 report's milestone labels organize the work differently. This report distinguishes implemented features from the original user experience rather than treating the labels as equivalent.

## 15. Recommended next work

The two-project graph lifecycle study now validates a specific engineering contribution: faster warm graph maintenance with full-rebuild equivalence across source/configuration/declaration changes and recovery. Use the contribution statement and reproducible upstream demo to present that result. Keep the negative D3/UFO regression-selection and repair comparisons alongside it; they do not establish general repair benefit. Larger-project scaling, runtime coverage and semantic requirement verification remain future work. Keep the full repair benchmark and UI on hold, and distinguish this achieved contribution from the incomplete feature-to-guided-build proposal.

Do not claim that the ten old false accepts have been eliminated: they were investigated, not replayed with the new implementation. Do not run the full benchmark until a useful improvement appears in the small matched study without rejecting valid changes. Keep UI and additional architectural layers deferred while this evidence is developed.

## 16. Key source locations and audit commands

| Topic | Source |
| --- | --- |
| Current status | [PROJECT_STATUS.md](PROJECT_STATUS.md) |
| Context contract and behavior | [context.md](gatekeeper-graph/docs/context.md), [ContextPack implementation](gatekeeper-graph/src/gatekeeper_graph/context/pack.py) |
| Diagnosis | [diagnosis.py](gatekeeper-graph/src/gatekeeper_graph/diagnosis.py) |
| Repair routing | [repair.py](gatekeeper-graph/src/gatekeeper_graph/repair.py) |
| Shared test execution evidence | [verification.py](gatekeeper-graph/src/gatekeeper_graph/verification.py) |
| Reasoning persistence | [reasoning.py](gatekeeper-graph/src/gatekeeper_graph/reasoning.py), [usage guide](gatekeeper-graph/docs/persistent-reasoning.md) |
| Fifteen-case pilot | [saved report](gatekeeper-graph/benchmarks/results/2026-11-24/README.md) |
| Repeated challenge study | [saved report](gatekeeper-graph/benchmarks/challenge/results/2026-11-25/README.md) |
| Latest false-accept and persistence analysis | [focused report](gatekeeper-graph/benchmarks/focused/README.md), [analysis JSON](gatekeeper-graph/benchmarks/focused/saved-analysis.json), [small-study results](gatekeeper-graph/benchmarks/focused/results.json) |

Read-only commands for checking the contribution boundary:

```sh
git log --reverse --format='%h %an %ad %s' --date=short
git show --stat f317c3b
git show --stat e67aeb6
git show --stat ae0c880
git show --stat 72fd403 9d2cf75 43f4cf5 3181111 72ad3fc
```

All diagrams in this document use Mermaid. They render in compatible Markdown viewers; otherwise the fenced diagram text remains available for inspection.
