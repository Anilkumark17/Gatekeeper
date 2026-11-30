# Gatekeeper

Gatekeeper gives coding agents repository context they can reuse across sessions. It also gives developers CLI tools to inspect dependencies, diagnose test failures, and verify repairs against public tests.

- **OpenCode workspace memory** stores dependencies, declared requirements, and observed tool and test evidence in SQLite. It retrieves relevant context for each turn across Python, JavaScript, and TypeScript workspaces.
- **JavaScript and TypeScript code graphs** index symbols, imports, calls, references, and value flow. Use a saved graph to trace a dependency or gather source snippets for a question.
- **Failure diagnosis and verification** reproduce Python failures in disposable copies and test candidate repairs against the original failure and public regressions. JavaScript and TypeScript projects have separate Node and Vitest workflows.

## Quickstart

Use Python 3.12 or later and `uv` on macOS or Linux. Run the following commands from the repository root. After installation, this example runs without a model or Node.js.

```sh
cd gatekeeper-graph
uv sync --locked --inexact

uv run gatekeeper build ../sample-js --out out/quickstart/sample-js.graph.json
uv run gatekeeper search out/quickstart/sample-js.graph.json checkout
uv run gatekeeper show out/quickstart/sample-js.graph.json --node 'src/main.js#checkout'
uv run gatekeeper context out/quickstart/sample-js.graph.json 'explain `checkout`' --root ../sample-js --md
```

`show` prints the checkout symbol and its graph relationships. `context` prints ranked nodes and source snippets, then saves a JSON pack under `out/quickstart/packs/`. Use `--json` for machine-readable output or `--out FILE` to save the pack at a specific path. Keep graph output outside the directory you scan.

For all commands, run `uv run gatekeeper --help`. If an editable install on macOS reports `ModuleNotFoundError: No module named 'gatekeeper_graph'`, prefix the `uv run` commands with `PYTHONPATH=src` from `gatekeeper-graph`. [Editable-install troubleshooting](gatekeeper-graph/docs/llm.md#macos-local-package-cannot-be-imported)

## OpenCode workspace memory

Install **OpenCode 2.2.5** and make a compatible model endpoint available. The wrapper defaults to `http://127.0.0.1:11435/v1` with `ollama/qwen3:14b-8k`. Override those defaults with `--base-url` and `--model`.

From `gatekeeper-graph`, replace `/path/to/app` with the workspace you want to use.

```sh
uv run gatekeeper memory init --workspace /path/to/app --mode graph-only --run dev
uv run gatekeeper opencode --workspace /path/to/app --mode graph-only --run dev
uv run gatekeeper memory stats --workspace /path/to/app --mode graph-only --run dev
```

Enter one prompt per line and use `/quit` to exit. Supply `--prompt '…'` for a single turn with JSON output. Reuse the same workspace, mode, run name, and store to resume. Use `memory export` to inspect the saved graph.

| Mode | OpenCode session | SQLite memory |
| --- | --- | --- |
| `independent` | Fresh each turn | Off |
| `continued` | Reused | Off |
| `graph-only` | Fresh each turn | Persistent |
| `hybrid` | Reused | Persistent |

[Workspace memory usage, retrieval limits, and benchmark runner](gatekeeper-graph/README.md)

## JavaScript and TypeScript workflows

```sh
uv run gatekeeper watch ../sample-js --out out/quickstart/sample-js.graph.json --no-summaries
```

`watch` publishes an initial graph and refreshes it after file changes. It reuses extraction results for unchanged files and resolves cross-file relationships again on each update. Press Ctrl+C to stop. Omit `--no-summaries` to generate summaries through the configured provider. [Incremental updates](gatekeeper-graph/docs/incremental.md) · [Model configuration](gatekeeper-graph/docs/llm.md)

| Task | Commands |
| --- | --- |
| Classify a question or retrieve a context pack | `analyse`, `context` · [Context guide](gatekeeper-graph/docs/context.md) |
| Record requirements, assumptions, and decisions linked to code and tests | `reasoning add`, `reasoning inspect`, `reasoning check` · [Reasoning records](gatekeeper-graph/docs/persistent-reasoning.md) |
| Rerun affected tests after an edit, with full-suite fallback when coverage is uncertain | `verify --prime`, then `verify --mode impact` · [Regression verification](gatekeeper-graph/docs/regression-selection.md) |
| Investigate a failing Node test or Vitest report and check a candidate fix in a copy | `diagnose`, `repair` · [Repair workflows](gatekeeper-graph/benchmarks/challenge/README.md) |

Test workflows require Node.js. For Vitest, install the target project's dependencies first.

## Diagnose a Python failure

`failure diagnose` takes an existing workspace SQLite graph and a failing pytest test or Python command. It reproduces the symptom, ranks candidate causes, and runs probes in fresh copies. A repair earns a verified verdict when the original check and selected regressions pass with the expected tests still present.

Try the bundled Parcel Dispatch fixture from `gatekeeper-graph` with Git installed. This example runs without a model.

```sh
mkdir -p out/failure-runs
demo_dir=$(mktemp -d "$PWD/out/failure-runs/parcel.XXXXXX")
uv run python benchmarks/failure/parcel.py "$demo_dir/case" --case units

uv run gatekeeper failure diagnose \
  --root "$demo_dir/case/workspace" --graph "$demo_dir/case/workspace.sqlite3" \
  --known-good known-good --test 'tests/test_contracts.py::test_units' \
  --out "$demo_dir/diagnosis"

uv run gatekeeper failure preview --run "$demo_dir/diagnosis"
```

The run directory holds `report.json`, `summary.md`, and the candidate diff when one is available. Use `failure verify` to recheck a saved or supplied diff. Applying a verified patch to the target workspace requires `failure apply --yes`. [Failure diagnosis and repair guide](gatekeeper-graph/docs/failure-diagnosis.md)

## Development and benchmarks

Use the terminal walkthrough to make and verify edits in Clinic Billing or another repository. [Clinic Billing demo](gatekeeper-graph/docs/clinic-billing-demo/README.md)

Run the package tests from `gatekeeper-graph`. Install Node.js to exercise the JavaScript test workflows.

```sh
uv run pytest -m 'not ollama'
```

| Directory | Contents |
| --- | --- |
| [`gatekeeper-graph/`](gatekeeper-graph/) | Python CLI, graph and memory implementations, tests, and feature guides |
| [`sample-js/`](sample-js/) | Dependency-free JavaScript checkout example |
| [`gatekeeper-data/`](gatekeeper-data/) | Saved example graph and context packs |
| [`benchmarks/`](benchmarks/) | Staged application fixtures, OpenCode runners, and evaluator assets |

The incremental graph study found byte-identical output in all 60 successful comparisons with full rebuilds across two TypeScript projects. Its warm body-edit runs were faster on both projects. The report includes cold-start costs and scope. [Incremental graph study](gatekeeper-graph/benchmarks/incremental/lifecycle/results/2026-11-26/README.md)

For the benchmark setups and evaluation limits, see the [OpenCode context comparison](benchmarks/CONTEXT_COMPARISON.md), the [seeded JavaScript repair pilot](gatekeeper-graph/benchmarks/results/2026-11-24/README.md), and the [Python failure diagnosis guide](gatekeeper-graph/docs/failure-diagnosis.md).
