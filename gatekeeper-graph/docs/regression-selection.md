# Change-aware regression verification

`gatekeeper verify` checks an edit while reusing passing results for tests outside its
statically mapped impact. It supports Node's native test runner and a project's installed
Vitest. No language model or healthy Git revision is required.

From `gatekeeper-graph`, with the package installed:

```sh
# Establish a passing baseline using the real runner's full discovery.
gatekeeper verify --root /path/to/app --runner vitest --prime

# Edit source, then verify the change.
gatekeeper verify --root /path/to/app --runner vitest --mode impact

# Controls available for the same repository and checkpoint.
gatekeeper verify --root /path/to/app --runner vitest --mode file
gatekeeper verify --root /path/to/app --runner vitest --mode full
```

Use `--runner node` for named `node:test` tests. JSON is printed and saved locally to
`.gatekeeper/last-verification.json`; `--out /outside/app/result.json` writes an additional
copy. Exit codes are 0 for verified, 1 for failed/unverified, and 2 for invalid input.
Run controls from separate copies when comparing timing: successful verification advances
the checkpoint, so sequential commands on one checkout do not measure the same change.

```mermaid
flowchart TD
    A[Source edit] --> B[Hash inputs and load last passing checkpoint]
    B --> C[Refresh graph and requirement/test links]
    C --> D{Coverage and checkpoint usable?}
    D -->|No| E[Run full discovered suite]
    D -->|Yes| F[Select affected test entry files]
    F --> G[Run affected files; reuse unaffected passing results]
    E --> H[Check failures, skips, test census and stable inputs]
    G --> H
    H -->|Verified| I[Advance passing checkpoint]
    H -->|Failed or unverified| J[Report; retain prior passing checkpoint]
```

## Selection and persistence

The checkpoint `.gatekeeper/regression.json` contains input hashes, runner/profile identity,
the full test-name/count census, and file/symbol dependencies. It survives sessions. Function
body spans are hashed separately from their surrounding declarations. For a body-only edit,
impact mode follows symbol references/calls and explicit reasoning links to the affected test
entry files. Structural edits use the coarser import closure. File mode always uses that
transitive file closure, including barrel re-exports, as a strong comparison baseline.

Existing `.gatekeeper/reasoning.json` records add requirement, assumption, and decision links
to symbols and tests. Verification reports `verified`, `violated`, `stale`, or `needs_review`.
These statuses describe executable evidence, not proof of the prose specification. This
command uses a separate suite checkpoint; `reasoning inspect/check` retain their existing
evidence store and behavior.

Successful, complete runs advance the checkpoint. A changed input during execution, skipped
tests, missing prior test names/counts, or missing requirement links prevents acceptance.
Changed test inventory may require an intentional `--prime` after review. Priming establishes
a new baseline; it cannot demonstrate that removed checks were legitimate.

Unknown inputs, deleted files, changed function inventory, changed runner configuration,
invalid checkpoints, and changed environment/runtime force a full run. So do recognized
coverage gaps, including dynamic loading, external code, namespaces, star exports, runtime
mocking, reflection, and common nondeterministic/environment inputs. Graph failure still runs
the full suite, checks the old census and stable inputs, and preserves the checkpoint;
declared requirements remain `needs_review` when their mapping cannot be checked.

Only a bounded declarative Vitest/Vite configuration subset is interpreted statically:
literal named module aliases, `test.include`, and `test.globals`. Unsupported plugins,
setup, executable config, and relative import aliases force full verification. Config is
executed only by the actual test runner, as in the full-suite control.

## Limits and measured scope

This is a conservative prototype for a restricted static ESM profile, not a sound analysis
of arbitrary JavaScript. A static graph can miss runtime relationships. Named tests/counts
protect against removed test cases, not weakened assertions inside an unchanged test name.
Dependencies and toolchain contents must remain immutable: lockfiles, environment, Node,
runner version, engine and reporter are checked, but all of `node_modules` is not rehashed.
Ignored build/output directories and external services are outside the tracked input set.
Local checkpoints are unsigned; unreadable/out-of-root inputs fail closed.

Passing evidence persists across processes, but the extraction cache is warm only within a
`Verifier` instance. Repeated standalone CLI calls rebuild that index. The initial five-case
evaluation uses a warm instance and separately records initial full-suite priming cost.
The later [independent UFO validation](../benchmarks/regression-selection/heldout/results/2026-11-26/README.md)
also measures a new CLI process with a cold index and a retained passing checkpoint.
Filesystem caches are not flushed. Full-suite fallback can cost more than direct execution;
UFO's ordinary star exports, dynamic calls and JSON fixture loading triggered that path.

The existing repair acceptance gate remains unchanged and runs its regression checks. This
new opt-in command demonstrates test selection; it does not claim improved repair accuracy
or resolve the earlier ten false accepts.

See the [fixed protocol](../benchmarks/regression-selection/protocol.json),
[evaluation script](../benchmarks/regression-selection/evaluate.py), and
[results](../benchmarks/regression-selection/results/2026-11-25/README.md).
