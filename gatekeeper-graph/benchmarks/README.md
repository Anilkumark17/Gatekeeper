# Seeded comparison benchmark

The suite contains 15 failures across shop, booking, library, and shipping fixtures.
Every case is checked with the healthy source, the seeded failure, and an exact repair.
The case labels and mutation definitions stay outside the coding agent's working directory.

The three approaches use the same coding agent model and reasoning effort.

| Approach | Available evidence |
| --- | --- |
| Agent | Source, symptom, failing test output, and Git history |
| Documented agent | The same evidence plus CLAUDE.md and DECISIONS.md |
| GateKeeper-assisted agent | The documented evidence plus GateKeeper context, ranked changed symbols, and a rollback probe |

Every repository has a healthy commit followed by the changed commit. GateKeeper uses the healthy
snapshot as its baseline, and all agents can inspect the same revision through Git. Fixtures
are rebuilt for each run. Jobs are shuffled with a fixed seed. The coding agent runs with a
read-only sandbox and returns ranked symbol ids and exact source replacements. The evaluator
applies those replacements to another copy and runs the test. Test edits are rejected.

Reported diagnosis time starts after fixture preparation and ends when the agent returns its
ranking and patch proposal. GateKeeper preprocessing and its probe are included in that time.
The evaluator's final patch check is excluded for all approaches. Token totals add the agent's
reported input and output tokens, including cached input, and the local model's reported usage.
Local model statistics cover successful responses and may omit tokens from failed retries.

The proposal stop rule is evaluated only after every run completes. GateKeeper must reach 50%
top-three accuracy. A gain over the documented agent means higher accuracy, or equal-or-higher
accuracy with a lower median diagnosis time on cases both approaches diagnose correctly.
Accuracy and fix rate use all selected cases as their denominator. Failed infrastructure runs
leave the decision incomplete. A single trial per case gives exploratory timing results.

From the Python project directory, check the cases without model calls.

```sh
uv run gatekeeper benchmark --agent-model gpt-6.2-sol --dry-run --out /tmp/gatekeeper-case-check
```

Run the paired comparison with an authenticated Codex CLI and local Ollama. The model and effort
are explicit experiment parameters. The output records each prompt, response, tool trace,
reported token usage, patch-check result, and run time. Completed runs are reused when the same
command is restarted. An infrastructure failure stops the run for diagnosis before retrying.

```sh
GATEKEEPER_LLM_PROVIDER=ollama_http GATEKEEPER_LLM_MODEL=qwen2.5-coder:3b GATEKEEPER_LLM_BASE_URL=http://127.0.0.1:11434 uv run gatekeeper benchmark --agent-model gpt-6.2-sol --effort medium --out /tmp/gatekeeper-comparison
```

Use `--case case-01` with a separate output directory for a three-run smoke check.
Each coding-agent run has a 240-second timeout, configurable with `--timeout`.

These cases have one seeded source change each, and Git history exposes that change.
This makes them a simple test of the workflow and its overhead. A broader evaluation needs
real bugs, several plausible changed symbols, repeated trials, and larger repositories.
The four-app regression suite and the Vitest integration remain separate checks.
