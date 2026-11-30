# OpenCode workspace memory

Gatekeeper stores a SQLite graph per workspace, run name, and mode. Initialization records coarse components from the workspace layout, manifests, documentation, and import hints. A separate lookup tracks file paths, hashes, and candidate symbols and imports. Gatekeeper parses task-relevant Python, JavaScript, and TypeScript files as it encounters them, following provider and consumer links within the expansion budget.

| Mode | OpenCode session | Workspace graph |
| --- | --- | --- |
| `independent` | Fresh per turn | Disabled |
| `continued` | Reused | Disabled |
| `graph-only` | Fresh per turn | Persistent |
| `hybrid` | Reused | Persistent |

## Interactive CLI

Install the Python package from this directory and use **OpenCode v2.2.5**. The adapter uses the plugin API bundled with that release. It defaults to the SSH-forwarded Ollama endpoint at `http://127.0.0.1:11435/v1` and model `ollama/qwen3:14b-8k`.

```sh
uv sync --locked
uv run gatekeeper memory init --workspace /path/to/repo --mode graph-only --run dev
uv run gatekeeper opencode --workspace /path/to/repo --mode graph-only --run dev
uv run gatekeeper memory stats --workspace /path/to/repo --mode graph-only --run dev
uv run gatekeeper memory export --workspace /path/to/repo --mode graph-only --run dev
```

Enter one prompt per line. Use `/quit` to exit, or pass `--prompt '…'` to run a single turn and emit JSON. Keep the workspace, mode, run, and store the same to resume after restarting. `--auto` passes OpenCode's automatic tool approval flag.

Use `--base-url` and `--model` to select a local OpenAI-compatible endpoint and model. The wrapper uses isolated OpenCode application state and restricts provider requests to the configured model and endpoint. Use `--context-limit`, `--output-limit`, `--timeout`, `--temperature`, `--seed`, `--turn-tokens`, and `--retries` to configure execution. The turn-token cap stops further requests once observed usage reaches the limit. An in-flight request can exceed the cap, and auxiliary usage depends on provider reporting.

The native `context` hook adds a fresh memory block to primary model requests. Native history and compaction stay available in continued and hybrid modes. The hook records when that block reaches the outgoing HTTP request. Title, compaction, and other auxiliary requests use the configured model. [OpenCode server plugin API](https://opencode.ai/docs/build/plugins/server/#sessions)

For opt-in Python failure diagnosis and verified repairs, see the [failure workflow](docs/failure-diagnosis.md).

## Benchmark runner

From the repository root, with the SSH tunnel active, run the two-stage smoke subset:

```sh
gatekeeper-graph/.venv/bin/python -u benchmarks/run_opencode_baseline.py \
  --repo cafe-management --mode graph-only --stages 1,2 --timeout 240 \
  --output-dir /tmp/gatekeeper-workspace-memory
```

`--mode both` runs the two native baselines. Individual modes and `--mode all` are available. Each run gets an isolated seed copy outside the repository. The runner logs correctness, native step tokens and stop reasons, outgoing request telemetry, graph retrieval and update metrics, and the adapter and config revisions. The graph records tool evidence before the separate hidden evaluation begins. Resource metrics use process CPU deltas and RSS high-water marks.

```sh
cd gatekeeper-graph
PYTHONPATH=src .venv/bin/python -m pytest -m 'not ollama'
GATEKEEPER_TEST_NATIVE=1 PYTHONPATH=src .venv/bin/python -m pytest tests/test_workspace_memory.py
```

The opt-in test requires loopback networking. Its scripted endpoint drives the installed OpenCode CLI through real file edits and verifies memory and session behavior in all four modes. In a scripted run of café stages 1 and 2, OpenCode added a file to the copied workspace and retrieved five stage 1 requirements in a fresh session. This run exercised the runner and the evaluator with a smoke edit. The SSH-backed run confirmed memory in outgoing requests before the connection dropped. Live benchmark correctness and performance remain open.

## Limits

- Graph updates use completed tool events and pre/post content hashes. The lookup covers supported source and project metadata files up to 256 KB. Dynamic imports and framework-level dependencies can remain unmapped.
- Prompt statements and labeled assistant facts remain declared or unverified. To replace a fact explicitly, include `supersedes <fact-id>` in the new requirement. Manifest contracts can also be revised and linked to observed test results. Generic test runs do not verify unrelated requirements.
- Retrieval uses estimated tokens, path and symbol matches, and bounded typed traversal. Tune it with `--components`, `--expand-files`, `--retrieval-depth`, `--retrieval-nodes`, and `--memory-tokens`. Graph preparation failures let the native turn proceed and appear in its metrics.
