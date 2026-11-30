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

## Demos

Run either demo from the Gatekeeper repository root after installing the dependencies in [Quickstart](#quickstart). Both demos use disposable workspaces and require Git.

```sh
export PYTHONPATH="$PWD/gatekeeper-graph/src:$PWD${PYTHONPATH:+:$PYTHONPATH}"
```

### With OpenCode

Use Gatekeeper's OpenCode wrapper to change surcharge rounding in Clinic Billing. Install OpenCode 2.2.5 and start a tool-capable model on an OpenAI-compatible endpoint. The command below uses `bonsai-2:27b` on port `11435`. Set `--base-url` and `--model` for your setup.

```sh
demo_dir=$(mktemp -d "${TMPDIR:-/tmp}/gatekeeper-clinic.XXXXXX")
workspace="$demo_dir/workspace"
cp -R benchmarks/seed_repos/clinic-billing "$workspace"
git -C "$workspace" init -q
git -C "$workspace" add .
git -C "$workspace" -c user.name="Gatekeeper Demo" \
  -c user.email="demo@example.invalid" -c commit.gpgsign=false \
  commit -qm "Clinic Billing seed"

uv run --project gatekeeper-graph gatekeeper opencode \
  --workspace "$workspace" --store "$demo_dir/memory" \
  --run clinic-demo --mode graph-only --auto \
  --base-url http://127.0.0.1:11435/v1 --model ollama/bonsai-2:27b
```

At the `gatekeeper>` prompt, enter the following request.

```text
Edit Clinic Billing so the 10% surcharge rounds down to a whole cent. Keep the function signature and run the public tests.
```

After the turn, enter `/quit`, review the changes, and score the repair. The evaluator prints JSON with `"status": "PASS"` when the surcharge check passes. [Two-stage Clinic Billing walkthrough](gatekeeper-graph/docs/clinic-billing-demo/README.md)

```sh
git -C "$workspace" diff
uv run --project gatekeeper-graph python benchmarks/evaluator/run_evaluator.py \
  --workspace "$workspace" --repo clinic-billing --stage stage_01
```

### Without OpenCode

Use standalone Gatekeeper to diagnose and repair a pricing failure in Parcel Dispatch. This offline demo uses a SQLite workspace graph, a failing public test, and a known-good Git revision. Gatekeeper reproduces the failure, probes candidate causes, and verifies a repair in a fresh copy.

```sh
mkdir -p gatekeeper-graph/out/failure-runs
demo_dir=$(mktemp -d "$PWD/gatekeeper-graph/out/failure-runs/parcel.XXXXXX")
uv run --project gatekeeper-graph python \
  gatekeeper-graph/benchmarks/failure/parcel.py "$demo_dir/case" --case units

uv run --project gatekeeper-graph gatekeeper failure diagnose \
  --root "$demo_dir/case/workspace" --graph "$demo_dir/case/workspace.sqlite3" \
  --known-good known-good --test 'tests/test_contracts.py::test_units' \
  --out "$demo_dir/diagnosis"

uv run --project gatekeeper-graph gatekeeper failure preview --run "$demo_dir/diagnosis"
```

After reviewing the verified diff, apply it to the demo copy and rerun the public tests.

```sh
uv run --project gatekeeper-graph gatekeeper failure apply --run "$demo_dir/diagnosis" --yes
uv run --project gatekeeper-graph python -m pytest -q "$demo_dir/case/workspace/tests"
```

The diagnosis directory holds `report.json`, `summary.md`, and `proposed.diff`. Use `failure verify` to recheck a saved or supplied diff. Standalone Gatekeeper also supports model-generated repairs through an Ollama SSH forward. [Failure diagnosis and repair guide](gatekeeper-graph/docs/failure-diagnosis.md) · [Optional model setup](gatekeeper-graph/docs/failure-diagnosis.md#optional-model)

## Parallel repair benchmark

From the repository root on macOS, compare Full Gatekeeper, OpenCode, and Gatekeeper wrapped around OpenCode on the first four stages of Clinic Billing and Parcel Dispatch. Use the same Ollama tag configured for 32K context on each forward. Set `GK_GPU_11435` and `GK_GPU_11436` to the actual GPU descriptions on the inference hosts.

```sh
uv run --project gatekeeper-graph python -u benchmarks/run_synthetic_parallel.py \
  --out gatekeeper-graph/out/synthetic-three-workflows \
  --model bonsai-2:27b-32k --ports 11435 11436 --trials 2 \
  --gpu "11435=${GK_GPU_11435:?set remote GPU model, count, and VRAM}" \
  --gpu "11436=${GK_GPU_11436:?set remote GPU model, count, and VRAM}"
```

Each stage has a shared 600-second repair deadline and a 2,048-token maximum per provider request. The runner tracks token usage across requests without an aggregate cap. Use `--thinking` to enable thinking in every workflow, or `--stages 1` for a smoke test. [Benchmark setup and results](gatekeeper-graph/docs/failure-diagnosis.md#compare-three-workflows-with-two-ollama-forwards)

## Development and benchmarks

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

For the benchmark setups and evaluation limits, see the [OpenCode context comparison](benchmarks/CONTEXT_COMPARISON.md), the [seeded JavaScript repair pilot](gatekeeper-graph/benchmarks/results/2026-11-24/README.md), and the [Python failure diagnosis study](gatekeeper-graph/docs/failure-diagnosis-report.md).
