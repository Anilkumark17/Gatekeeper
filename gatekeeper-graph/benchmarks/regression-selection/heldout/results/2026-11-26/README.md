# Independent historical-bug validation: UFO

26 November 2026. **The earlier verification speedup did not generalize to this repository.**
The frozen verifier detected the regression and accepted the benign edit, but always fell
back to the full suite. Impact mode was **19.8% slower warm and 63.0% slower from a new CLI
process** than direct full-suite execution. The fixed 30% improvement criterion was not met.

## Results

One historical bug, three repeats, two edit variants, two cache states and three configurations
produced **36 observations**. Repeats are not independent bugs. All modes detected **3/3** bad
edits and accepted **3/3** benign edits **in each cache state**.

| Configuration | Warm regression median | Cold regression median | Tests per invocation | Files per invocation |
| --- | ---: | ---: | ---: | ---: |
| Direct full suite | 0.518 s | 0.563 s | 489 | 13 |
| Transitive file selector | 0.614 s | 0.962 s | 489 | 13 |
| Graph impact selector | 0.621 s | 0.917 s | 489 | 13 |

There were no observed missed regressions or unnecessary benign rejections. Impact mode saved
**zero test executions**: every run used full discovery. Each configuration executed 1,467
test cases across its three regression repeats in each cache state. Benign medians and all
individual observations are preserved in [summary.json](summary.json) and [trials.json](trials.json).

The suite is larger than the earlier D3 suites by test count, but direct execution remained
subsecond. This is **not a demonstration on a genuinely costly suite**. We retained the case
rather than substituting a slower or more favorable repository after seeing results.

## Case and selection

The third repository is [UFO](https://github.com/unjs/ufo/tree/f06c800d0c59f2a4a1b9ba65eb6cb61a84419be6),
pinned at `f06c800d0c59f2a4a1b9ba65eb6cb61a84419be6`. Its historical
[fix #335](https://github.com/unjs/ufo/pull/335), commit
[`5cd9e676…`](https://github.com/unjs/ufo/commit/5cd9e676711af3f4e4b5398ddf6ca8d52c1c7e1f),
made `withoutBase` collapse leading slashes after removing a URL base. The regression restores
the two pre-fix functional lines in `src/utils.ts`; documentation and the complete current
upstream tests remain unchanged. Four upstream `test/base.test.ts` examples cover the fix.
The benign control adds a comment inside the same function body.

UFO was the first repository inspected here with a supported native Vitest runtime suite.
Radash was screened out because it uses Jest. We chose UFO's latest source bug fix from its
history before executing the selector or measuring timing. GateKeeper's package source is
byte-identical to the prior study: **`c842378`**, with matching implementation SHA-256.
The case, protocol and evaluator were committed as **`2f075ee` before preflight or measurement**.
This is a held-out project relative to development; its public tests were inspected during
case preparation, so it is not a blind evaluation or a hidden-oracle repair study.

## Why it was slower

The frozen coverage guards report star exports in `src/index.ts`, dynamic call targets in
source/tests, and the JSON fixture import in the punycode tests. Any of those uncertainties
can force the full suite. Both selectors therefore pay planning overhead before executing
the same 489 tests as the full-suite control. The cold CLI also pays import/startup and cold
indexing costs. Median CLI startup overhead outside the verifier's internal timer was
**0.212 s** for cold impact observations.

The fallback preserved detection on this case. Because no selective route occurred, this
study **does not validate selective dependency coverage on a new project**. Nor does it prove
arbitrary-JavaScript soundness or fix the earlier ten falsely accepted repairs. No generated
repair was evaluated, and the existing repair gate was not changed.

## Controls and timing

- All configurations receive the same source, installed dependencies, requirement declaration,
  `src/utils.ts#withoutBase` link, `test/base.test.ts` link and unchanged public runtime tests.
  There are no hidden checks, Git repair hints, model calls, extra test cases or artificial delays.
- Each observation uses a fresh source copy and passing full-suite checkpoint. Copying,
  mutation and priming are excluded from verification timing. Median initial priming cost
  was **0.808 s**, range **0.756–1.039 s**; it is recorded for every observation.
- Warm selection uses an existing `Verifier` instance. Cold selection launches the real CLI
  in a new Python process, retaining its disk checkpoint but rebuilding its index. The parent
  measures wall time including Python startup. OS/filesystem caches are not flushed.
- The full control directly launches Vitest and checks preservation of baseline test names
  and counts; it incurs no graph planning or artificial Python startup charge in either state.
  Full controls are separate randomized observations, explaining their differing medians.
- Seed **113**, sequential execution, three repeats per cell, no competing test suites during
  formal measurements. [Protocol](../../protocol.json) and [evaluator](../../evaluate.py).
- Node **26.8.1**, Python **3.12.15**, macOS arm64, installed Vitest **5.0.5**. UFO declares
  Vitest `^4.1.5`; the reused runner passed all 489 unchanged runtime tests. Upstream lint,
  build and typechecking are outside this evaluation. [Configuration and test hashes](config.json).
- Preflight recorded healthy pass, regression fail in `test/base.test.ts`, benign pass,
  with 13 files/489 cases and no skips in each run. [Evidence](preflight.json).
- Audits confirmed all 36 unique observations, expected outcomes, unchanged engine/protocol
  hashes, upstream test-file hashes, and historical before/after source. All **14 frozen
  verifier regression tests** passed; the evaluator passes Ruff and formatting checks.
  The previous full 176-test suite was not repeated because package source did not change.
  [Audit](audit.json). No old benchmark was rerun.

## Reproduce

With GateKeeper's environment installed, clone UFO, check out the pinned commit, install
Vitest 5.0.5 in a separate tools directory, and link its `node_modules` into the UFO checkout.
From `gatekeeper-graph`:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/regression-selection/heldout/evaluate.py \
  --source /path/to/ufo --out /tmp/new-ufo-validation --preflight
PYTHONPATH=src .venv/bin/python benchmarks/regression-selection/heldout/evaluate.py \
  --source /path/to/ufo --out /tmp/new-ufo-validation
```

The script refuses a changed engine, wrong repository/runner version, or existing observations.
It records all results, including misses or false rejections, rather than filtering them out.

The supported conclusion is narrow: the prior D3 pilot showed warm selection savings under
restricted static coverage; this independent TypeScript project triggered full fallback and
was slower. Keep the full repair benchmark on hold. Broader speed or repair-quality claims
are unsupported; improving coverage would require a separate iteration and new independent
validation, not tuning this frozen result.
