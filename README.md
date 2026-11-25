# GateKeeper

This folder has three pieces. `sample-js` is a small till app. `gatekeeper-graph` reads that app and answers questions about it. `gatekeeper-data` holds the graph file. The scanner does not write into `sample-js`.

Run every `uv` command from `gatekeeper-graph`. That directory is the Python project. Running them from `gatekeeper-data` makes `uv` miss the environment and makes relative paths point at the wrong place.

On November 25, 2026, the offline suite passed 174 tests, skipped one, and deselected three live-provider tests.

## Layout

```mermaid
flowchart LR
  sampleJs["sample-js source"] --> graphPkg["gatekeeper-graph"]
  graphPkg --> graphFile["gatekeeper-data/sample-js.graph.json"]
  graphFile --> contextAgent["context agent"]
  sampleJs --> contextAgent
  contextAgent --> pack["ContextPack JSON"]
  pack --> diagnosis["diagnose CLI"]
```

## Build and watch

```mermaid
flowchart TD
  files["JS and TS files"] --> parse["tree-sitter parse"]
  parse --> extract["symbols, imports, exports, calls, references, flows"]
  extract --> resolve["relative paths, jsconfig aliases, barrels"]
  resolve --> graph["schema v2 graph.json"]
  events["Filesystem events"] --> debounce["300ms debounce"]
  debounce --> parse
  graph --> summaries["symbol, file, then module summaries"]
  summaries --> save["atomic replace of the graph file"]
```

`gatekeeper build` walks the repo once and does not call a model. `gatekeeper watch` writes the graph immediately, then rebuilds the whole repo when the operating system reports a `created`, `modified`, `deleted`, or `moved` event. After each rebuild it fills summaries through `LLMClient` and keeps a summary when the content hash is unchanged. One save can emit several events; they are grouped for 300ms. Changes under `node_modules`, `dist`, `build`, `.git`, `coverage`, `.next`, `.turbo`, and `out` are ignored. `--out` inside the scanned repo exits 2.

The graph is schema version 2. Node ids look like `src/main.js#checkout`, `module:src/main.js`, and `external:react`. Symbol nodes carry `tokens`, `literals`, `summary`, and `summary_hash`. Edges include `contains`, `imports`, `calls`, `references`, `flows_into`, and `unresolved`. JSON is sorted and has no timestamps.

## Context agent

The context agent does two things and then stops. It does not diagnose, rank root causes, write an answer, or edit code.

```mermaid
flowchart TD
  question["Question"] --> prepass["Pre-pass: quotes, files, frames, error types"]
  prepass --> router{"Backtick, file, or frame, and a known type?"}
  router -->|yes| rules["Keyword rules"]
  router -->|no| model["LLMClient structured JSON"]
  model -->|unavailable or invalid JSON| rules
  rules --> intent["Intent"]
  model --> intent
  intent --> shortlist["Pin names and frames, BM25 search"]
  shortlist --> select["Pick anchors"]
  select --> expand["Walk calls, references, and flows"]
  expand --> rank["Score by relevance, hops, and edge type"]
  rank --> budget["3000 token budget and source snippets"]
  budget --> pack["gatekeeper.context.v1 pack"]
  pack --> handoff["packs/timestamp.pack.json"]
```

An explicit question, one that names `checkout` in backticks or includes a file or stack frame, is classified with keywords and does not call the model. A vague question goes to the model. If Groq is down, keyword rules are used and `fallback_reason` says why. The model may only pick numbers from the shortlist. It never invents node ids.

Missing summaries, literals, `references` edges, `flows_into` edges, `search_index.json`, `changes.jsonl`, or `tests.json` do not crash the agent. Each gap is listed on the pack.

## How to run

Prerequisites: Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). Node.js is needed to run the sample app and diagnosis probes. The watcher uses `watchdog` and supports Windows, macOS, and Linux.

From the repository root, enter the Python project. The relative paths in the examples below work from this directory on Windows, macOS, and Linux:

```sh
cd gatekeeper-graph
uv sync --extra langchain
```

Groq is selected only by the environment. The key is not stored in config, source, or logs. Set these variables in your shell:

```sh
# macOS / Linux
export GATEKEEPER_LLM_PROVIDER=langchain_groq
export GATEKEEPER_LLM_MODEL=qwen/qwen3.8-27b
export GROQ_API_KEY="<your key>"
```

```powershell
# Windows PowerShell
$env:GATEKEEPER_LLM_PROVIDER = "langchain_groq"
$env:GATEKEEPER_LLM_MODEL = "qwen/qwen3.8-27b"
$env:GROQ_API_KEY = "<your key>"
```

Then run:

```sh
uv run gatekeeper llm-check
```

`llm-check` exits 0 when Groq answers, 2 when it is unavailable, and 3 when the JSON does not match the schema.

Build the live graph without a model:

```sh
uv run gatekeeper build ../sample-js --out ../gatekeeper-data/sample-js.graph.json
```

Watch the till app and store summaries:

```sh
uv run gatekeeper watch ../sample-js --out ../gatekeeper-data/sample-js.graph.json
```

Ctrl+C stops `watch`.

Inspect and search that file:

```sh
uv run gatekeeper show ../gatekeeper-data/sample-js.graph.json --kind function
uv run gatekeeper show ../gatekeeper-data/sample-js.graph.json --node src/receipt.js#lineFor
uv run gatekeeper search ../gatekeeper-data/sample-js.graph.json titleCase
```

Classify a question. `--json` prints one `gatekeeper.analyse.v1` document. A bad path prints `{"ok": false, "error": "..."}` and exits 2.

```sh
uv run gatekeeper analyse ../gatekeeper-data/sample-js.graph.json "the receipt shows customer names in the wrong case" --json
```

Build a context pack. `--md` prints ranked nodes, paths, snippets, and gaps. `--json` prints one `gatekeeper.context.v1` document. `--root` is the repo the snippets are read from, and it is required.

```sh
uv run gatekeeper context ../gatekeeper-data/sample-js.graph.json "the receipt shows customer names in the wrong case" --root ../sample-js --md
```

The same command also writes `../gatekeeper-data/packs/<timestamp>.pack.json`. `--out pack.json` writes a second copy. `--budget 3000` is the default token budget. `--file src/receipt.js` adds that file when it exists in the graph. `--write-index` stores `search_index.json` beside the graph.

The shop fixture is the copy tests use. It does not require the live `sample-js` tree. Put questions that contain backticks in single quotes so the command works in PowerShell and POSIX shells:

```sh
uv run gatekeeper analyse tests/fixtures/golden/shop.graph.json 'explain `checkout`' --json
uv run gatekeeper context tests/fixtures/golden/shop.graph.json 'explain `checkout`' --root tests/fixtures/shop --md
```

Run the till app itself:

```sh
node ../sample-js/src/main.js
```

Check the package:

```sh
uv run ruff check .
uv run mypy
uv run pytest -q
```

## Commands

| Command | What it does |
| --- | --- |
| `build <root> --out <graph>` | Parse the repo and write the graph. No model call. |
| `watch <root> --out <graph> [--no-summaries]` | Reuse unchanged file facts and refresh graph links on file events; optionally generate summaries. |
| `show <graph> [--kind KIND] [--node ID]` | Print nodes, or one node's edges and dependents. |
| `search <graph> <query>` | Print node ids from the in-graph term index. |
| `llm-check` | Call the configured model once and print `CallStats`. |
| `analyse <graph> "<question>" [--file PATH] [--json]` | Return an `Intent`. |
| `context <graph> "<question>" --root <repo> [--md \| --json] [--budget N] [--out FILE]` | Return a `ContextPack`. |
| `diagnose <pack> --root <repo> --baseline <known-good repo> --test <relative JS test> [--out FILE]` | Rank changed symbols from the pack and probe with Node. |
| `diagnose --vitest-report <report> --graph <graph> --root <repo> --baseline <known-good repo> [--test FILE] [--out FILE]` | Retrieve context from failed tests, probe with local Vitest, and write suggestions. |
| `eval-intent <graph> [--set PATH] [--json]` | Score the labelled shop questions. |
| `eval-context <fixture> [--json]` | Plant bugs in a temp copy and print recall. |

Config precedence for the model is built-in defaults, then `[llm]` in `./gatekeeper.toml`, then `GATEKEEPER_LLM_PROVIDER`, `GATEKEEPER_LLM_MODEL`, and `GATEKEEPER_LLM_BASE_URL`. The default provider is local Ollama with `qwen2.5-coder:3b`. This project uses Groq through the same client. More detail is in `gatekeeper-graph/docs/llm.md` and `gatekeeper-graph/docs/context.md`.

## What is implemented

```mermaid
flowchart TB
  subgraph done [Implemented]
    parse["JS and TS parser"]
    graph["Schema v2 graph, references, flows, search terms"]
    watch["Watch with cached extraction"]
    incremental["Reparse changed files; refresh relationships"]
    summaries["Summaries on watch"]
    context["Intent and ContextPack"]
    diagnosis["Baseline-backed CLI diagnosis"]
    contracts["Declared contracts with code and test links"]
  end
  subgraph later [Not implemented]
    jsx["JSX render, prop, hook, context, and test edges"]
  end
  done --> graphFile["sample-js.graph.json"]
  later --> graphFile
```

Implemented in `gatekeeper-graph`:

- Parser for `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.mts`, `.cts`, and `.tsx`. `.d.ts` is skipped. Line numbers outside the parser are 1-based.
- Extractor and resolver for files, modules, symbols, imports, re-exports, calls, references, and value flow. Relative imports, `jsconfig` aliases, and barrel re-exports resolve. Unresolved dynamic imports stay on an `unresolved` edge.
- Atomic graph writes, a reverse index, and `gatekeeper search` over names, paths, summaries, tokens, and literals.
- Summaries on watch: symbols first, then file nodes, then module nodes. A failed model call keeps the previous summary and sets `stale`.
- Incremental parsing on watch: content hashes reuse unchanged extraction facts; links and indexes refresh from current inputs. `--no-summaries` runs without a model. See the [design and demo](gatekeeper-graph/docs/incremental.md) and [measured results](gatekeeper-graph/benchmarks/incremental/results/2026-11-25/README.md).
- Typed requirements, assumptions, and decisions with code/test links, persistent evidence, and stale-input detection. See [persistent reasoning](gatekeeper-graph/docs/persistent-reasoning.md).
- Change-aware Node/Vitest regression verification: reuse unaffected passing checks, select affected tests through symbol dependencies, and fall back to the full suite when coverage is uncertain. See [usage and limits](gatekeeper-graph/docs/regression-selection.md).
- Context agent under `src/gatekeeper_graph/context/`. Tests live in `tests/context/` and use `tests/fixtures/shop`, not the live `sample-js` path.

Not implemented:

- JSX render, prop, hook, context, and test edges. `react_mini` is only a fixture. The edge type names exist, and the resolver does not emit those edges.
- Fully incremental relationship resolution and persistent on-disk extraction caching. Watch reuses file facts in memory while still scanning/hashing files and rebuilding links/indexes.
- The JSON-RPC daemon and VS Code sidebar.

## Diagnosis demo

From `gatekeeper-graph`, run the four planted scenarios with Node installed.

```sh
uv run pytest tests/test_diagnosis.py -v
```

Each scenario builds a graph from a broken copy, sends the bug report through `context`,
and passes the resulting pack to `diagnose`. The diagnosis compares symbols in the pack with
a known-good source tree and orders changed symbols by their context scores. Node runs the
specified test before and after replacing the top symbol's source lines in a temporary copy.
The JSON report includes the candidate list, graph gaps, test output, and a suggested replacement
when the test changes from failing to passing. Exit codes are `0` for verified, `1` for
unverified, and `2` for a command error. The probe expects tests that run with `node --test`
without installed dependencies.

The diagnosis suite covers one bug in each of four fixture apps.

| App | Bug |
| --- | --- |
| Shop | The discount is too small. |
| Booking | A reservation stays held when it expires. |
| Library | Returned books appear in the overdue list. |
| Shipping | A light parcel gets the heavy-parcel price. |

The cases demonstrate diagnosis from existing code and executable contracts expressed as tests. The Phase 1 build-time workflow, including prompt decomposition,
decision capture, per-step smoke tests, and warnings, remains open.

A separate local `qwen2.5-coder:3b` context evaluation retrieved the planted cause in all four shop-only retrieval cases.
The three model-assisted cases took 1.55–6.75 seconds for context retrieval and reported
331–674 model tokens per case. The explicit stack-frame case used the rule-based route.
The token count sums the usage reported by successful provider responses. The diagnosis test
suite separately verifies ranking and probes with the offline fallback.

Value-flow edges are stored from the value to its consumer. Impact queries follow that direction,
and diagnosis walks back toward the value. Loading a saved graph refreshes its reverse index.
Graph builds classify method calls on known array or object constants as references.
Direct calls to arrow functions retain their call edges.

## Discount contract trace

The shop fixture includes a hand-written `gatekeeper.contracts.json` declaration and
`tests/discount.test.mjs`. The contract states that checkout applies 10% discount before 8% tax,
so a cart worth 100 totals 97.20. Its `symbols` list links the rule to checkout, the discount
function, and the discount rate. Its `tests` list names the test file that checks that behavior.

```mermaid
flowchart LR
  rule["10% discount before tax"] -->|governs| checkout["checkout"]
  rule -->|governs| rate["DISCOUNT_RATE"]
  rule -->|tested_by| test["discount.test.mjs"]
  checkout -->|references| rate
```

`build` stores a typed contract node and the declared edges in the graph.
`context` includes that contract and its linked tests when retrieval reaches a governed symbol.
`diagnose` runs the selected test and adds a `contracts` trace to its JSON report.
A trace is `declared` until its mapped tests have results, `failing` when a mapped test fails,
and `verified` when all mapped tests pass. Results apply to the whole declared test file.
`probe_status` records the result after the isolated source replacement.
An unrelated test leaves the contract declared. Rebuilding and checking again refreshes the
evidence. The declaration in the stored graph remains independent of the test result.

Run the passing and failing contract scenarios from `gatekeeper-graph`.

```sh
uv run pytest tests/test_contracts.py -v
```

For an inspectable CLI example, create a broken copy using the following POSIX-shell commands.
They store all demo output in the new temporary directory.

```sh
demo_dir=$(mktemp -d)
cp -R tests/fixtures/shop "$demo_dir/shop"
sed -i.bak 's/DISCOUNT_RATE = 0.1;/DISCOUNT_RATE = 0.01;/' "$demo_dir/shop/src/constants.js"
uv run gatekeeper build "$demo_dir/shop" --out "$demo_dir/graph.json"
uv run gatekeeper context "$demo_dir/graph.json" "the discount is too small" --root "$demo_dir/shop" --out "$demo_dir/context.json" --json
uv run gatekeeper diagnose "$demo_dir/context.json" --root "$demo_dir/shop" --baseline tests/fixtures/shop --test tests/discount.test.mjs > "$demo_dir/diagnosis.json"
cat "$demo_dir/diagnosis.json"
```

The discount contract's `status` is `failing`, its `probe_status` is `verified`, and the
suggested fix restores `DISCOUNT_RATE` to 0.1.
With a passing checkout, the contract is verified and diagnosis exits 1 because it has no
verified replacement to suggest. `contract_mapping` is `not_mapped` when no relevant
declaration exists.

For the next evaluation, expand to 15–20 labeled system failures. On each case, run the same
symptom and failing test against GateKeeper, the coding agent alone, and the agent with
`CLAUDE.md`, decision files, and Git history. Give each run the same available revision history,
start from fresh copies, and record the top three causes before revealing the label. Record time
to root cause, test-verified fixes, model tokens, and added runtime per case. Use the proposal's
stop rule of below 50% top-three accuracy or no gain over the `CLAUDE.md` baseline.

## Vitest diagnosis

Vitest report input starts the workflow from failed assertion names, error messages, and stack
traces. GateKeeper normalizes paths, retrieves context and contracts, ranks changed symbols,
and runs the selected test file before and after restoring the top candidate.
The probe uses the repository's installed `node_modules/vitest/vitest.mjs` and copies dependencies
into the temporary checkout. Test and configuration files are copied with the app.

A verified repair requires the original failed assertions to fail before the replacement and
pass afterward. Skipped or missing assertions and unhandled errors leave the repair unverified.
One test file is diagnosed per invocation. If several files failed, select one with `--test`.
A report containing only collection errors is rejected because it has no failed assertions.

Vitest input writes `suggestions.json` in the working directory by default. `--out` selects
another path. The file is written atomically and includes ranked candidates, contract states,
the suggested replacement, and the before and after assertion results under `vitest.runs`.
Pack input writes a file when `--out` is supplied. Both modes also print JSON to stdout.

The `shop_vitest` fixture overlays the existing shop source with a Vitest test, contract
mapping, and a package manifest pinned to Vitest 5.0.5. From `gatekeeper-graph`, reproduce the
discount failure and diagnosis with the following POSIX-shell commands. The initial test run
exits 1 and writes the failure report.

```sh
demo_dir=$(mktemp -d)
cp -R tests/fixtures/shop "$demo_dir/shop"
cp -R tests/fixtures/shop_vitest/. "$demo_dir/shop/"
npm install --prefix "$demo_dir/shop"
sed -i.bak 's/DISCOUNT_RATE = 0.1;/DISCOUNT_RATE = 0.01;/' "$demo_dir/shop/src/constants.js"
node "$demo_dir/shop/node_modules/vitest/vitest.mjs" run tests/discount.vitest.test.mjs --root "$demo_dir/shop" --reporter=json --outputFile="$demo_dir/vitest.json"
uv run gatekeeper build "$demo_dir/shop" --out "$demo_dir/graph.json"
uv run gatekeeper diagnose --vitest-report "$demo_dir/vitest.json" --graph "$demo_dir/graph.json" --root "$demo_dir/shop" --baseline tests/fixtures/shop --out "$demo_dir/suggestions.json"
cat "$demo_dir/suggestions.json"
```

The verified fix restores `DISCOUNT_RATE` from 0.01 to 0.1. The Vitest assertion then observes
97.20 instead of 106.92, and the discount contract's probe status is verified.
To run the integration regression check using those installed dependencies:

```sh
GATEKEEPER_TEST_VITEST_MODULES="$demo_dir/shop/node_modules" uv run pytest tests/test_vitest.py -v
```

The integration test skips when that environment variable is absent. Report parsing and probe
safeguard tests run without a Vitest installation. The runner and JSON options follow the
[Vitest reporters documentation](https://vitest.dev/guide/reporters).

## Seeded comparison benchmark

The 15-case pilot completed 45 coding-agent runs. Every approach found the correct cause in
its top three and produced a patch passing the failing test. Median complete-response times
were 27.3 seconds for the coding agent, 32.5 seconds with documentation, and 32.9 seconds
with documentation plus GateKeeper. The combined workflow met the accuracy threshold and
triggered the protocol's stop rule through its lack of median speed gain.

GateKeeper's earlier retrieval-and-probe stage verified 13/15 repairs with a median successful
stage time of 2.09 seconds. The two retrieval misses were recovered by the coding agent.
The pilot uses small seeded cases with one changed location and a healthy Git revision.

See the [results and limitations](gatekeeper-graph/benchmarks/results/2026-11-24/README.md)
and [benchmark protocol](gatekeeper-graph/benchmarks/README.md).

## Conditional repair and challenge study

`repair` returns a candidate as soon as the public and regression suites pass. Only unresolved
cases invoke the coding agent when `--agent-model` is configured. Tests run in copies with
installed dependencies. Node and Vitest are supported.

```sh
uv run gatekeeper repair --root /path/to/app --baseline /path/to/reference --question "describe the failure" --strategy graph --runner node --agent-model gpt-6.2-sol --out repair.json
```

Omit `--baseline` when no healthy revision exists. Select `--runner vitest` for Vitest projects.
The `git`, `retrieval`, and `graph` strategies share proposal limits, regression gating, and
the fallback agent. A public-test acceptance still needs developer review.

The new 24-case study ran two repeats per strategy, producing 144 trials. Graph expansion
used 61.2% fewer reported tokens than flat retrieval, with 45/48 oracle-correct repairs versus
44/48. Git rollback also reached 45/48 and was faster than graph expansion. Ten accepted
repairs failed the hidden oracle across the three configurations.

See the [challenge protocol](gatekeeper-graph/benchmarks/challenge/README.md) and
[complete results](gatekeeper-graph/benchmarks/challenge/results/2026-11-25/README.md).

## sample-js

Vanilla ESM, no dependencies. `checkout` sums the prices, takes 10% off (`DISCOUNT_RATE`), then adds 8% tax (`TAX_RATE`). The receipt header greets Ada Lovelace. `titleCase` is re-exported through `src/utils/index.js`. `loadExtra` dynamically imports `./math.js`, and that import stays unresolved in the graph.

Source files:

- `src/main.js`
- `src/constants.js`, `src/math.js`, `src/format.js`
- `src/receipt.js`, `src/customer.js`, `src/summary.js`
- `src/utils/string.js`, `src/utils/join.js`, `src/utils/index.js`
- `src/kmp.js`
