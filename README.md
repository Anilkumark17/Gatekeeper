# GateKeeper

This folder has three pieces. `sample-js` is a small till app. `gatekeeper-graph` reads that app and answers questions about it. `gatekeeper-data` holds the graph file. The scanner does not write into `sample-js`.

Run every `uv` command from `gatekeeper-graph`. That directory is the Python project. Running them from `gatekeeper-data` makes `uv` miss the environment and makes relative paths point at the wrong place.

On November 18, 2026, the offline suite passed 98 tests, skipped one, and deselected three live-provider tests.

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

Prerequisites: Python 3.12 or newer and [uv](https://docs.astral.sh/uv/). Node.js is needed only to run the sample app. The watcher uses `watchdog` and supports Windows, macOS, and Linux.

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
| `watch <root> --out <graph>` | Rebuild on file events and fill summaries. |
| `show <graph> [--kind KIND] [--node ID]` | Print nodes, or one node's edges and dependents. |
| `search <graph> <query>` | Print node ids from the in-graph term index. |
| `llm-check` | Call the configured model once and print `CallStats`. |
| `analyse <graph> "<question>" [--file PATH] [--json]` | Return an `Intent`. |
| `context <graph> "<question>" --root <repo> [--md \| --json] [--budget N] [--out FILE]` | Return a `ContextPack`. |
| `diagnose <pack> --root <repo> --baseline <known-good repo> --test <relative JS test>` | Rank changed symbols from the pack and print a JSON diagnosis. |
| `eval-intent <graph> [--set PATH] [--json]` | Score the labelled shop questions. |
| `eval-context <fixture> [--json]` | Plant bugs in a temp copy and print recall. |

Config precedence for the model is built-in defaults, then `[llm]` in `./gatekeeper.toml`, then `GATEKEEPER_LLM_PROVIDER`, `GATEKEEPER_LLM_MODEL`, and `GATEKEEPER_LLM_BASE_URL`. The default provider is local Ollama with `qwen2.5-coder:3b`. This project uses Groq through the same client. More detail is in `gatekeeper-graph/docs/llm.md` and `gatekeeper-graph/docs/context.md`.

## What is implemented

```mermaid
flowchart TB
  subgraph done [Implemented]
    parse["JS and TS parser"]
    graph["Schema v2 graph, references, flows, search terms"]
    watch["Watch and full rebuild"]
    summaries["Summaries on watch"]
    context["Intent and ContextPack"]
    diagnosis["Baseline-backed CLI diagnosis"]
  end
  subgraph later [Not implemented]
    jsx["JSX render, prop, hook, context, and test edges"]
    incremental["Rebuild only the changed file"]
  end
  done --> graphFile["sample-js.graph.json"]
  later --> graphFile
```

Implemented in `gatekeeper-graph`:

- Parser for `.js`, `.jsx`, `.mjs`, `.cjs`, `.ts`, `.mts`, `.cts`, and `.tsx`. `.d.ts` is skipped. Line numbers outside the parser are 1-based.
- Extractor and resolver for files, modules, symbols, imports, re-exports, calls, references, and value flow. Relative imports, `jsconfig` aliases, and barrel re-exports resolve. Unresolved dynamic imports stay on an `unresolved` edge.
- Atomic graph writes, a reverse index, and `gatekeeper search` over names, paths, summaries, tokens, and literals.
- Summaries on watch: symbols first, then file nodes, then module nodes. A failed model call keeps the previous summary and sets `stale`.
- Context agent under `src/gatekeeper_graph/context/`. Tests live in `tests/context/` and use `tests/fixtures/shop`, not the live `sample-js` path.

Not implemented:

- JSX render, prop, hook, context, and test edges. `react_mini` is only a fixture. The edge type names exist, and the resolver does not emit those edges.
- Incremental rebuilds. `incremental.py` is empty. `watch` rebuilds the whole repo.
- Typed requirement, contract, and assumption nodes, the JSON-RPC daemon, and the VS Code sidebar.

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

The four fixtures cover discount rate, discount formula, receipt capitalization, and a receipt
line throwing on an empty name. They demonstrate diagnosis from existing code and executable
contracts expressed as tests. The Phase 1 build-time workflow, including prompt decomposition,
decision capture, per-step smoke tests, and warnings, remains open.

A local `qwen2.5-coder:3b` context evaluation retrieved the planted cause in all four cases.
The three model-assisted cases took 1.55–6.75 seconds for context retrieval and reported
331–674 model tokens per case. The explicit stack-frame case used the rule-based route.
The token count sums the usage reported by successful provider responses. The diagnosis test
suite separately verifies ranking and probes with the offline fallback.

For the next evaluation, expand to 15–20 labeled system failures. On each case, run the same
symptom and failing test against GateKeeper, the coding agent alone, and the agent with
`CLAUDE.md`, decision files, and Git history. Give each run the same available revision history,
start from fresh copies, and record the top three causes before revealing the label. Record time
to root cause, test-verified fixes, model tokens, and added runtime per case. Use the proposal's
stop rule of below 50% top-three accuracy or no gain over the `CLAUDE.md` baseline.

## sample-js

Vanilla ESM, no dependencies. `checkout` sums the prices, takes 10% off (`DISCOUNT_RATE`), then adds 8% tax (`TAX_RATE`). The receipt header greets Ada Lovelace. `titleCase` is re-exported through `src/utils/index.js`. `loadExtra` dynamically imports `./math.js`, and that import stays unresolved in the graph.

Source files:

- `src/main.js`
- `src/constants.js`, `src/math.js`, `src/format.js`
- `src/receipt.js`, `src/customer.js`, `src/summary.js`
- `src/utils/string.js`, `src/utils/join.js`, `src/utils/index.js`
- `src/kmp.js`
