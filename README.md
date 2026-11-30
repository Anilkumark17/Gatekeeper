# Gatekeeper

Gatekeeper is a persistent, graph-guided reasoning harness for coding agents. It provides lazy graph construction, targeted context retrieval, failure diagnosis, and independent repair verification.

Gatekeeper gives coding agents repository context they can reuse across sessions. It also gives developers CLI tools to inspect dependencies, diagnose test failures, and verify repairs against public tests.

- **OpenCode workspace memory** stores dependencies, declared requirements, and observed tool and test evidence in SQLite. It retrieves relevant context for each turn across Python, JavaScript, and TypeScript workspaces.
- **JavaScript and TypeScript code graphs** index symbols, imports, calls, references, and value flow. Use a saved graph to trace a dependency or gather source snippets for a question.
- **Failure diagnosis and verification** reproduce Python failures in disposable copies and test candidate repairs against the original failure and public regressions. JavaScript and TypeScript projects have separate Node and Vitest workflows.

Gatekeeper supports two workflows:

1. **Gatekeeper + OpenCode:** Interactive coding with persistent graph memory.
2. **Standalone Gatekeeper:** Failure diagnosis and repair using Ollama directly, without OpenCode.

## Prerequisites

- Python 3.12 or later
- Git
- uv
- Ollama endpoint or SSH tunnel
- OpenCode 2.2.5 (only for Workflow A)

## Common Setup

### 1. Update Gatekeeper

```bash
cd /path/to/Gatekeeper
git switch wrapper
git pull origin wrapper
```

### 2. Install Dependencies

```bash
cd gatekeeper-graph
uv sync --locked --inexact
export PYTHONPATH="$PWD/src"
```

### 3. Configure Workspace and Model

```bash
export WORKSPACE="/path/to/your/project"
export STORE="$PWD/out/workspace-memory"
export OLLAMA_HOST=http://127.0.0.1:11435
export GATEKEEPER_LLM_MODEL=bonsai-2:27b
```

Replace `/path/to/your/project` with the absolute path to the repository you want to work on.

Change the model name and port according to your Ollama setup.

### 4. Verify Ollama Connection

```bash
curl "$OLLAMA_HOST/api/tags"
```

Ensure the Ollama server or SSH tunnel is running and the requested model is available.

### 5. Verify Gatekeeper Installation

```bash
uv run gatekeeper --help
```

## Cleaning Benchmark Run Artifacts

Preview failed or incomplete benchmark campaigns and suspected repeated timestamped
JSON outputs:

```bash
python clean_repo.py --dry-run
```

The script only deletes failed/incomplete campaign directories when explicitly run
with `--apply`. Suspected repeated timestamped result files are report-only and are
never deleted. Test failures recorded as benchmark measurements are preserved.

---

## Workflow A: Gatekeeper + OpenCode

This workflow provides an interactive coding assistant with persistent graph-based repository memory.

### Start Gatekeeper

```bash
uv run gatekeeper opencode \
  --workspace "$WORKSPACE" \
  --store "$STORE" \
  --mode hybrid \
  --run dev \
  --auto \
  --base-url "$OLLAMA_HOST/v1" \
  --model "ollama/$GATEKEEPER_LLM_MODEL"
```

An interactive prompt should appear:

```text
gatekeeper>
```

### Example Prompts

```text
Understand this repository and explain its architecture.
```

```text
Identify the main components and their dependencies.
```

```text
Investigate the failing tests and repair the underlying issue.
```

```text
Implement a new feature while preserving existing functionality.
```

Enter `/quit` to exit.

Reuse the same workspace, store, mode, and run name to retain persistent context across sessions.

The `--auto` flag permits automatic edits. Use a separate Git branch or disposable workspace when testing.

### Available Memory Modes

| Mode | Persistent Graph | Persistent OpenCode Session |
| --- | --- | --- |
| independent | No | No |
| continued | No | Yes |
| graph-only | Yes | No |
| hybrid | Yes | Yes |

Hybrid mode is recommended for general interactive development.

The interactive memory wrapper shares infrastructure with the failure-driven wrapper evaluated in the benchmark, but they are distinct execution workflows.

---

## Workflow B: Standalone Gatekeeper

This workflow uses Gatekeeper's own diagnosis, graph retrieval, model inference, and verification pipeline without OpenCode.

It requires a reproducible failure. The following instructions assume a Python project with pytest tests.

### 1. Initialize Persistent Graph Memory

```bash
uv run gatekeeper memory init \
  --workspace "$WORKSPACE" \
  --store "$STORE" \
  --mode graph-only \
  --run dev
```

### 2. Identify a Failing Test

Find a failing public pytest test and use its node ID for `--test`. Write the file path relative to `$WORKSPACE`, which you pass as `--root`. Gatekeeper rejects absolute paths and `..` segments. For `$WORKSPACE/tests/test_example.py`, use the following node ID.

```text
tests/test_example.py::test_example
```

### 3. Diagnose the Failure

From `gatekeeper-graph`, create `gatekeeper.toml` with the following settings or add `num_predict` to its existing `[llm]` section. The default cap of 256 output tokens per response can cut off a repair before the model finishes its JSON. `--model-tokens` limits total input and output tokens across attempts.

```toml
[llm]
num_predict = 1024
```

Replace the example node ID with your failing test. Run the entire block on each attempt so `--out` points to a fresh path. Gatekeeper creates the `run` directory, which must be outside `$WORKSPACE`.

```bash
mkdir -p "$PWD/out" &&
diagnosis_parent="$(mktemp -d "$PWD/out/diagnosis.XXXXXX")" &&
DIAGNOSIS="$diagnosis_parent/run" &&
uv run gatekeeper failure diagnose \
  --root "$WORKSPACE" \
  --graph-run graph-only:dev \
  --store "$STORE" \
  --test 'tests/test_example.py::test_example' \
  --model \
  --total-seconds 600 \
  --expand-files 20 \
  --expand-depth 3 \
  --expand-nodes 60 \
  --out "$DIAGNOSIS"
```

Gatekeeper will:

1. Try to reproduce the failure. The remaining steps require a reproduced failure.
2. Retrieve relevant repository context.
3. Lazily expand the dependency graph.
4. Rank relevant source locations.
5. Ask Ollama for a candidate repair.
6. Verify any usable patch in isolated workspace copies.

`reproduced` on the `Reproduction` line means Gatekeeper observed the failure. If the overall status is `unresolved`, inspect the [diagnosis results](#7-inspect-diagnosis-results) before proceeding. Continue to verification when a patch was proposed, and apply it only after a `verified` verdict.

### 4. Preview the Proposed Repair

```bash
uv run gatekeeper failure preview \
  --run "$DIAGNOSIS"
```

### 5. Verify the Repair

```bash
uv run gatekeeper failure verify \
  --run "$DIAGNOSIS"
```

### 6. Apply the Verified Repair

```bash
uv run gatekeeper failure apply \
  --run "$DIAGNOSIS" \
  --yes
```

Review the proposed changes before applying them.

### 7. Inspect Diagnosis Results

```bash
cat "$DIAGNOSIS/summary.md"
```

```bash
cat "$DIAGNOSIS/report.json"
```

For model failures, check `model_attempts` in `report.json`. If an attempt reports `invalid_model_output` with a JSON `EOF` error and its output token count equals `output_token_limit`, the response was cut off. Increase `[llm].num_predict` and rerun step 3.

If a patch was generated:

```bash
cat "$DIAGNOSIS/proposed.diff"
```

### Diagnosis Configuration

| Parameter | Description |
| --- | --- |
| --expand-files | Maximum selected files during graph expansion |
| --expand-depth | Dependency traversal depth |
| --expand-nodes | Node retrieval budget |
| --total-seconds | Total diagnosis and repair time budget |
| --model | Enable model-generated repair |
| --known-good | Optional known-good Git revision |
| --regression | Additional public regression tests |
| --recent | Recently modified source file |

Standalone Gatekeeper currently supports failure-driven repair rather than arbitrary conversational coding requests.

For JavaScript and TypeScript projects, inspect the separate Node/Vitest workflows:

```bash
uv run gatekeeper diagnose --help
uv run gatekeeper repair --help
```

---

## Inspecting the Persistent Graph

### Graph Statistics

For Workflow A in hybrid mode:

```bash
uv run gatekeeper memory stats \
  --workspace "$WORKSPACE" \
  --store "$STORE" \
  --mode hybrid \
  --run dev
```

For Workflow B in graph-only mode:

```bash
uv run gatekeeper memory stats \
  --workspace "$WORKSPACE" \
  --store "$STORE" \
  --mode graph-only \
  --run dev
```

### Export Graph

```bash
uv run gatekeeper memory export \
  --workspace "$WORKSPACE" \
  --store "$STORE" \
  --mode hybrid \
  --run dev
```

Use `--mode graph-only` to export the standalone workflow's memory.

---

## Testing Recommendations

Test Gatekeeper on tasks involving:

- Cross-component dependencies.
- Sequential feature implementations.
- Interface and behavioral contract changes.
- Regression failures.
- Changes requiring multiple files.
- Preservation of previously implemented functionality.

For fair comparisons with other coding agents, use identical starting repositories, tasks, models, time budgets, and evaluation tests.

Use separate Git branches or disposable workspace copies when testing automatic repairs.

---

## Troubleshooting

### ModuleNotFoundError: gatekeeper_graph

Run from the gatekeeper-graph directory:

```bash
export PYTHONPATH="$PWD/src"
uv sync --locked --inexact
```

### Ollama Connection Failed

```bash
curl "$OLLAMA_HOST/api/tags"
```

Ensure the Ollama endpoint or SSH tunnel is active.

The standalone model-assisted failure workflow requires a supported SSH-forwarded Ollama endpoint.

### Model Not Found

List available models:

```bash
OLLAMA_HOST="$OLLAMA_HOST" ollama list
```

Update the model variable:

```bash
export GATEKEEPER_LLM_MODEL=your-model-name
```

### OpenCode Not Found

```bash
opencode --version
```

Install OpenCode 2.2.5 for Workflow A. Workflow B does not require OpenCode.

### Check Available Commands

```bash
uv run gatekeeper --help
uv run gatekeeper opencode --help
uv run gatekeeper failure diagnose --help
uv run gatekeeper memory --help
```

---

## Workflow Comparison

| Feature | Gatekeeper + OpenCode | Standalone Gatekeeper |
| --- | --- | --- |
| Interactive coding | Yes | No |
| Persistent graph | Yes | Yes |
| Lazy graph construction | Yes | Yes |
| Direct Ollama inference | Through OpenCode | Yes |
| Requires OpenCode | Yes | No |
| General feature implementation | Yes | Limited |
| Failure diagnosis | Agent-driven | Dedicated pipeline |
| Independent repair verification | Benchmark wrapper | Dedicated pipeline |
| Best suited for | Continuous development | Targeted failure repair |
