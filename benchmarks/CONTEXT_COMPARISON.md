# OpenCode context comparison

From the repository root, use a new output directory for each campaign. With a signed-out free OpenCode model, use:

```sh
gatekeeper-graph/.venv/bin/python -u benchmarks/run_context_comparison.py \
  --output gatekeeper-graph/out/context-comparison-run \
  --free-model --model opencode/nemotron-3.5-lightning-free \
  --timeout 120 --turn-tokens 220000
```

Add `--smoke --repo cafe-management --arms C` for a one-turn smoke run in a separate output directory. The default campaign runs all three repositories in C, D, A, B order. It takes the stage order and journey lengths from `manifest.json`. A and C start a native session every turn. B and D reuse the first session. Each arm gets its own seed copy and run state. Diagnosis stays disabled.

This command runs the Parcel Dispatch OpenCode and hybrid comparisons in parallel over two Ollama SSH forwards.

```sh
gatekeeper-graph/.venv/bin/python -u benchmarks/run_context_comparison.py \
  --repo parcel-dispatch --arms AD --parallel --require-ssh-tunnel \
  --output out/parcel-dispatch-parallel \
  --base-url http://127.0.0.1:11435/v1 --model ollama/bonsai-2:27b \
  --context-limit 32768 --timeout 300 --turn-tokens 60000
```

`--parallel` assigns alternating arms to the primary endpoint and `http://127.0.0.1:11436/v1`. Each arm keeps its endpoint for the entire journey. Pass a URL after `--parallel` to choose the second endpoint. The combined report is `report.md` in the campaign output directory. Use the same command with `--resume` to continue from the worker checkpoints.

Add `--max-stages 4` to run stages 1 through 4 in each arm. `--max-stages 3` runs the first three. Keep the same stage limit when resuming a capped run.

Each arm's manifest records its comparison identity, configuration, seed and evaluator checksums, and initial graph measurements. `stages.jsonl` checkpoints raw stage results, native steps, sampled resources, and captured outgoing textual request parts. `progress.json` tracks completed and pending work. `steps.csv`, `summary.json`, and `report.md` consolidate the campaign and mark unavailable measurements. Local process tree RSS is sampled and includes shared pages. Remote provider hardware and memory remain unavailable without provider telemetry.

Use `--report-existing --output <campaign-directory>` to rebuild the tables from checkpoints after an interrupted campaign. The raw stage traces are preserved.

## Optional evaluator labels

Evaluator-only `evaluator_assets/<repo>/measurement_labels.json` may define:

- `tests`, a mapping from JUnit test identifiers such as `test_stage_01.py::test_example` to the requirement IDs the case verifies. The evaluator scores active requirements only when their mapped cases are present.
- `facts`, a mapping from stage IDs to a `required` list of prior fact IDs and a `catalog` of evaluator-defined regex alternatives for each fact, including relevant distractors. The score uses labeled facts in the rendered graph block and in outgoing textual context separately.

The current fixtures supply active requirement lists, stage suites, and relevant modules. They lack case-to-requirement and semantic fact annotations, so strict requirement success, retention, and semantic recall and precision are unavailable with those fixtures. The observed current, cumulative, and seed public test suites are recorded separately.
