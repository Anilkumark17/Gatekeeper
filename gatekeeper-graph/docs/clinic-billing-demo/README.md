# Make changes with Gatekeeper from the terminal

This demo uses Gatekeeper to make two changes in a disposable copy of Clinic Billing. Give it a task at the `gatekeeper>` prompt, then review the files it changed and check the result with tests.

## 1. Prepare the demo repository

Start in the Gatekeeper checkout root on macOS or Linux. You need Python 3.12 or later, `uv`, Git, OpenCode 2.2.5, and a tool-capable model served through an OpenAI-compatible endpoint. The example uses a local Ollama endpoint on port 11435. Set `model_url` and `model` to match your endpoint and the model it serves.

```sh
gatekeeper_root="$(pwd -P)"
uv sync --project "$gatekeeper_root/gatekeeper-graph" --locked --inexact
export PATH="$gatekeeper_root/gatekeeper-graph/.venv/bin:$PATH"
export PYTHONPATH="$gatekeeper_root/gatekeeper-graph/src:$gatekeeper_root${PYTHONPATH:+:$PYTHONPATH}"

model_url="http://127.0.0.1:11435/v1"
model="ollama/qwen3:14b-8k"
```

Use a checkout that contains the Clinic Billing seed and evaluator assets under `benchmarks/`. Copy only the seed into the workspace and commit it as a baseline so the diff shows what Gatekeeper changed. Keep this terminal open for the rest of the demo.

```sh
demo_dir="$(mktemp -d "${TMPDIR:-/tmp}/gatekeeper-clinic.XXXXXX")"
workspace="$demo_dir/workspace"
store="$demo_dir/memory"
cp -R "$gatekeeper_root/benchmarks/seed_repos/clinic-billing" "$workspace"

git -C "$workspace" init -q
git -C "$workspace" add .
git -C "$workspace" -c user.name="Gatekeeper Demo" \
  -c user.email="demo@example.invalid" -c commit.gpgsign=false \
  commit -qm "Clinic Billing seed"

printf 'Demo workspace %s\n' "$workspace"
```

## 2. Ask Gatekeeper to edit the code

```sh
gatekeeper opencode --workspace "$workspace" --store "$store" \
  --run clinic-demo --mode graph-only --auto \
  --base-url "$model_url" --model "$model"
```

`--auto` lets OpenCode approve tool calls and edit the workspace copy. If OpenCode is installed outside your `PATH`, append `--opencode-bin /absolute/path/to/opencode`.

When `gatekeeper>` appears, paste this as one line and press Enter. Ask for an edit explicitly so the agent knows to change the workspace and test it.

```text
Update Clinic Billing so the 10% surcharge rounds down to a whole cent. Edit the production code, keep the current function signature, run the public tests, and tell me which files changed.
```

Wait for the result, then type `/quit` to return to the shell.

## 3. Review and score the change

```sh
git -C "$workspace" status --short
git -C "$workspace" diff
(cd "$workspace" && pytest -q)

uv run --no-sync --project "$gatekeeper_root/gatekeeper-graph" \
  "$gatekeeper_root/benchmarks/evaluator/run_evaluator.py" \
  --workspace "$workspace" --repo clinic-billing --stage stage_01
```

The first change should appear in `src/clinic_billing/pricing.py`. The public tests check the edited copy. The evaluator separately prints a JSON report for the stage, with `"status": "PASS"` if its acceptance tests pass.

## 4. Make a follow-up change in the same workspace

Rerun the `gatekeeper opencode` command from step 2 and enter this prompt.

```text
Edit policy.normalize_tier to accept mixed case and trim surrounding whitespace. Treat runs of whitespace or hyphens as a single underscore so specialist urgent aliases resolve to SPECIALIST_URGENT. Preserve canonical tiers. For an unknown tier, raise ValueError and include the original input after “Unknown tier: ”. Run the public tests.
```

Type `/quit` after the turn. Review the combined diff and score stage 2. The evaluator also reruns the stage 1 acceptance tests.

```sh
git -C "$workspace" diff
(cd "$workspace" && pytest -q)

uv run --no-sync --project "$gatekeeper_root/gatekeeper-graph" \
  "$gatekeeper_root/benchmarks/evaluator/run_evaluator.py" \
  --workspace "$workspace" --repo clinic-billing --stage stage_02

gatekeeper memory stats --workspace "$workspace" --store "$store" \
  --run clinic-demo --mode graph-only
```

The follow-up should update `src/clinic_billing/policy.py`. In `graph-only` mode each OpenCode turn starts a fresh session, while the edited files and Gatekeeper’s SQLite memory carry forward. Keep the workspace path, store, run name, and mode the same when reopening the demo.

## Use Gatekeeper on your own repo

Replace `/absolute/path/to/repo-copy` with a clone or worktree you want the agent to edit. Use this from the same terminal or repeat the environment setup first.

```sh
workspace="/absolute/path/to/repo-copy"
gatekeeper opencode --workspace "$workspace" --run development \
  --mode hybrid --auto --base-url "$model_url" --model "$model"
```

At the prompt, name the behavior to change, ask Gatekeeper to edit the files, and give it the repo’s test command. For example, `Fix the empty-cart total in the checkout flow, add a regression test, and run npm test.` Use `/quit` when finished, then review `git -C "$workspace" diff` and rerun the repo’s tests. Reopen with the same command for follow-ups. `hybrid` reuses both Gatekeeper memory and the OpenCode session.

## Optional full benchmark

From the Gatekeeper checkout root, run all ten Clinic Billing stages in a fresh workspace with Gatekeeper memory enabled. The comparison runner sends the prompts and scores each stage automatically.

```sh
uv run --no-sync --project "$gatekeeper_root/gatekeeper-graph" \
  "$gatekeeper_root/benchmarks/run_context_comparison.py" \
  --repo clinic-billing --arms C --base-url "$model_url" --model "$model" \
  --output "$demo_dir/full-benchmark"
```

Open `"$demo_dir/full-benchmark/report.md"` for the stage results. Add `--max-stages 2` and choose a new output directory for a shorter run.
