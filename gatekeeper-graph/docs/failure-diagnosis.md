# Diagnose a public failure

Use `gatekeeper failure` after a public pytest check or application command fails. It reads the existing SQLite workspace graph and writes its diagnosis to a new run directory. The diagnosis CLI runs separately from the four-mode memory comparison.

## Run the Parcel Dispatch fixture

From `gatekeeper-graph`:

```bash
mkdir -p out/failure-runs
demo=$(mktemp -d "$PWD/out/failure-runs/parcel.XXXXXX")
uv run python benchmarks/failure/parcel.py "$demo/case" --case units

uv run gatekeeper failure diagnose \
  --root "$demo/case/workspace" --graph "$demo/case/workspace.sqlite3" \
  --known-good known-good --test 'tests/test_contracts.py::test_units' \
  --out "$demo/diagnosis"

uv run gatekeeper failure preview --run "$demo/diagnosis"
uv run gatekeeper failure verify --run "$demo/diagnosis"
uv run gatekeeper failure apply --run "$demo/diagnosis" --yes
```

The fixture commits a passing public baseline, then introduces a cents mismatch in pricing and an unrelated edit in dispatch. The first probe restores the dispatch edit and the failure persists. The second restores the pricing change. The repair keeps the dispatch edit and passes the target plus five public regressions. Use `--case ordering` or `--case interface` to exercise settlement ordering or zone normalization.

The archived [Parcel Dispatch comparison](../out/parcel-dispatch-ssh/report.md) is a read-only reference for the benchmark configuration and observed outcomes. The fixture results demonstrate the workflow. The top-three localization target requires a separate evaluation on real bugs.

### Use your own workspace

- Pass `--graph /path/to/memory.sqlite3`, or `--graph-run graph-only:dev --store /path/to/store` for an existing memory run. The graph must be for the same repository. Checkpoint a nonempty SQLite WAL before passing the database.
- Pass a pytest node ID, or a direct command such as `--command 'python repro.py' --expect 'invalid dispatch total'`. The latter matches a literal error substring on a nonzero exit. Without `--expect`, a Python exception name can identify the failing symptom. Commands are parsed as arguments. The application runner supports Python file and module entry points on macOS and Linux.
- By default, the snapshot includes conventional source and test directories, root Python scripts and packages, and project configuration. It includes uncommitted public files and omits links and common evaluator paths. Use repeatable `--public-path` to list the inputs explicitly in mixed public/private trees. If both types of data share a directory, name the individual public files. Keep secrets, evaluator labels, and hidden evidence out of the public inputs. Declare public assumptions by explicitly including `.gatekeeper/reasoning.json`.
- The default public regression suite selects each snapshot test file named `test_*.py` or `*_test.py` in the public snapshot. Use repeatable `--regression` to choose other public pytest files, directories, or node IDs. All selected tests must pass, including setup and teardown. Verification compares collected test identities before and after the change and rejects skips, xfails, and edits to tests and runner configuration.
- Optionally pass `--trace public-trace.txt`, repeatable `--recent path/to/changed.py`, or a known-good Git revision. Gatekeeper replays the current public pytest inputs against that revision before using it as a baseline. A public OpenCode runner outcome can also be supplied through `--trace`. Transport failures and timeouts are reported as infrastructure outcomes. A reproduction still has to confirm the application symptom.
- Without a passing baseline, use `--probe-patch public-control.diff` to substitute behavior in a single production dependency. A positive control changes the ranking. To submit a repair, run `gatekeeper failure verify --run PATH --patch candidate.diff`. The verifier accepts unified diffs that edit existing production Python files.

Each probe and verification check gets a fresh copy. The Python runner restricts filesystem access through audit hooks and disables sockets and child processes. On macOS it also restricts writes and networking at the OS level when `sandbox-exec` is available. Use the audit-only mode with trusted public code and installed dependencies because native extensions can bypass Python audit hooks. Reports identify the isolation used.

Live application requires `--yes`. Gatekeeper checks the diff and rechecks all public inputs against the verified snapshot before writing. Changes already in the snapshot and files outside the selected inputs are preserved. Pause other editors and processes writing to those public inputs while applying. Automated runs may apply only to a disposable workspace.

## Optional model

The model returns candidate source edits. Gatekeeper applies and tests them in copies of the failing workspace. The default endpoint is the SSH forward at `127.0.0.1:11435` and the default model is `qwen3:14b-8k`. Use `OLLAMA_HOST`, `GATEKEEPER_PROVIDER_URL`, or `GATEKEEPER_LLM_BASE_URL` to select either port 11435 or 11436. The runner checks the listener owner with `lsof` before making a request. Set `GATEKEEPER_LLM_MODEL` to choose a model on that tunnel.

```bash
OLLAMA_HOST=http://127.0.0.1:11435 GATEKEEPER_LLM_MODEL=qwen2.5-coder:14b \
  uv run gatekeeper failure diagnose \
    --root "$demo/case/workspace" --graph "$demo/case/workspace.sqlite3" \
    --test 'tests/test_contracts.py::test_units' --model --out "$demo/model"
```

Run this example before applying the offline patch. Leave out `--model` for offline diagnosis. Use `--expand-files`, `--expand-depth`, `--expand-nodes`, `--top-k`, `--probes`, `--test-seconds`, `--total-seconds`, `--model-retries`, and `--model-tokens` to set budgets. Missing provider token usage stops further model attempts.

The run directory contains `report.json`, `summary.md`, the public snapshot, a diagnosis SQLite database when expansion runs, and `proposed.diff` when a patch was proposed. Reports include test identities and outcomes, graph paths and provenance, probe evidence, timing, local peak RSS, and reported model usage. Remote GPU memory is unavailable.

## Compare repair workflows

From `gatekeeper-graph`, run the three-minute comparison on macOS with OpenCode 2.2.5
and the SSH forwards listening.

```bash
uv run python benchmarks/failure/compare.py \
  --out out/failure-runs/comparison-180s --timeout 180
```

The script runs OpenCode alone, OpenCode with retrieved dependencies and a declared assumption,
and full Gatekeeper on fresh copies of the same broken Parcel Dispatch fixture. It uses
`bonsai-2:27b` on port 11435 and `qwen3:14b` on port 11436, with a 38,000-token budget.
Pass `--fixture cafe-management` to compare the same workflows on a public checkout and tax
failure from the Café Management seed.
Use `--bonsai-port` and `--qwen-port` to choose the forwards, or `--model` to rerun one
model. Trials on the same forward run in sequence.

`comparison.md` and `results.json` record the outcome of each arm. Each trial directory
includes the observed stop reason, a diff when source code was proposed, and the verification
evidence. A verified repair derived from a baseline probe is recorded separately from
a verified patch produced by the model.

## Compare the Clinic Billing and Parcel Dispatch journeys

Both entry points run `full-gatekeeper`, `opencode`, and `gatekeeper-opencode` with the same controls. `benchmarks/run_synthetic_parallel.py` defaults to four stages and Bonsai. `benchmarks/run_synthetic_pipeline.py` defaults to ten stages on Bonsai followed by Qwen. Pass repeatable `--model` flags to select the exact installed model tags.

## Compare three workflows with two Ollama forwards

Use an Ollama tag that declares the same `num_ctx` on each inference server. The runner reads that setting for each model and requires exactly 8,192 for `qwen3:14b-8k`. For a 32K Bonsai tag, use this Modelfile:

```text
FROM bonsai-2:27b
PARAMETER num_ctx 32768
```

Save that as a Modelfile on each server and run `ollama create bonsai-2:27b-32k -f Modelfile`. Use Ollama with `/api/show` thinking metadata and OpenCode 2.2.5. Start the local Ollama SSH forwards and run from the repository root on macOS. Set the two shell variables to the actual GPU descriptions of the remote hosts.

```bash
uv run --project gatekeeper-graph python -u benchmarks/run_synthetic_parallel.py \
  --out gatekeeper-graph/out/synthetic-three-workflows \
  --model bonsai-2:27b-32k --ports 11435 11436 --trials 2 \
  --gpu "11435=${GK_GPU_11435:?set remote GPU model, count, and VRAM}" \
  --gpu "11436=${GK_GPU_11436:?set remote GPU model, count, and VRAM}"
```

Each endpoint runs one worker and starts its next assigned journey as soon as it is free. By default, `--trials` equals the number of ports, giving every dataset and workflow one run per endpoint. The runner checks that the model digest and Ollama version match across servers. Optional `--gpu PORT=DESCRIPTION` flags record operator-supplied hardware descriptions. Add `--stages 1` for a smoke test.

Thinking defaults to off. In that mode the native API sends `think: false` and OpenCode sends `reasoning_effort: "none"`. With `--thinking`, OpenCode sends `"medium"`. Native Gatekeeper sends `true` for boolean-only models or `"medium"` for models that advertise that named level. On models with named levels, Ollama can resolve a native `true` request to the model default. Setup checks Ollama metadata. The runner records outgoing settings during repair and checks the loaded context afterward when Ollama reports it. [Ollama compatibility mapping](https://docs.ollama.com/api/openai-compatibility)

The three workflows start from matching seed contents and get the same task descriptions and public test selectors at each stage. Later stages carry forward each workflow's accepted source changes. All three use the selected model's context limit (8,192 for `qwen3:14b-8k`), temperature 0, and up to 2,048 generated tokens per request. Repair time covers diagnosis, retrieval, inference, retries, public verification, and patch application under one 600-second stage deadline. Hidden evaluation runs separately on a fresh copy per suite using the same evaluator inputs.

The manifest records endpoint assignments, hardware labels, software versions, Git revision, and input fingerprints. `comparison.md` and `results.json` report public verification, current and cumulative hidden correctness, false acceptances, both timing measures, usage coverage, and termination. Cache and reasoning counts are subsets of input and output. Missing fields appear as `null` in JSON. Raw model traces and verifier artifacts are under `trial-NNN/<model>/<dataset>/<workflow>/stage_NN/`.
