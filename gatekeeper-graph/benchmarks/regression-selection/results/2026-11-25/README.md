# Change-aware regression verification: small upstream evaluation

25 November 2026. **A limited efficiency gain, with equal observed detection.** Graph impact
selection reduced median verification time by **19.3% versus direct full-suite execution**
and **31.2% versus transitive file selection**. It did not meet the predeclared threshold of
at least 30% against full execution on three of five cases: **0/5 qualified**. No full repair
benchmark was rerun.

## Results

Times are medians of the 15 regression observations in each configuration. Counts exclude
initial baseline priming and the five benign controls per configuration.

| Configuration | Detected regressions | Accepted benign edits | Median verification | Test-file executions | Test-case executions |
| --- | ---: | ---: | ---: | ---: | ---: |
| Direct full suite | 15/15 | 5/5 | 0.532 s | 126 | 1,122 |
| Transitive file dependency selector | 15/15 | 5/5 | 0.624 s | 126 | 1,122 |
| Graph symbol impact selector | 15/15 | 5/5 | 0.429 s | 18 | 267 |

There were **five distinct regressions**, each repeated three times per configuration,
plus one benign edit per case/configuration: **60 observations total**. Repetition measures
timing variation; it does not create 15 independent bugs. No missed regressions or unnecessary
benign rejections were observed. Those counts do not establish general soundness.

| Case | Repository | Full median | File median | Impact median | Impact time reduction vs full | Files, full → impact |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Numeric coercion | d3-ease | 0.541 s | 0.635 s | 0.414 s | 23.4% | 10 → 1 |
| Quadratic direction | d3-ease | 0.543 s | 0.630 s | 0.421 s | 22.4% | 10 → 1 |
| Cubic boundary | d3-ease | 0.522 s | 0.624 s | 0.435 s | 16.8% | 10 → 1 |
| Sine endpoint | d3-ease | 0.532 s | 0.656 s | 0.426 s | 20.0% | 10 → 1 |
| Test-loader module alias | d3-path | 0.400 s | 0.454 s | 0.448 s | −11.9% | 2 → 2 |

The four D3 Ease changes are function-body regressions behind a shared export barrel. The
file control follows that barrel and executes all ten test files. Symbol selection executes
the relevant entry file and reuses nine unaffected passing entries. Across regression trials,
this means 85.7% fewer test-file executions and 76.2% fewer test-case executions. Runner startup
and planning account for why elapsed time falls much less than execution counts.

The D3 Path configuration change deliberately requires full-suite fallback. Impact selection
is 11.9% slower there because it plans before running the same suite. The file selector is
also slower than direct execution. These negative results are retained.

## What changed

Khooshi Asmi's iteration added an opt-in `gatekeeper verify` workflow, last-passing test
checkpoints, function-body impact selection, a transitive file control, Node event and Vitest
JSON execution, bounded static configuration aliases, and requirement/test status reporting.
It reuses the existing graph, persistent reasoning manifest, and incremental builder.

Acceptance requires no test failures/skips, preservation of baseline test names/counts,
stable inputs throughout execution, and valid declared links. Failed checks retain the prior
passing checkpoint. Missing/uncertain mappings use full discovery. Fourteen new regression
tests cover lifecycle, actual runners, shared callback helpers, configuration, and failure paths.

The repair gate was **not** replaced with selective verification. The contribution measured
here is less regression work under bounded assumptions, not better generated repairs or proof
that the old ten falsely accepted repairs are fixed. Regression selection itself is an
established technique; this pilot does not establish research novelty or ecosystem-wide gains.

## Fixed method and provenance

- Implementation and protocol were committed as **`c842378` before formal measurements**.
  [Protocol](../../protocol.json), [runner](../../evaluate.py), and [config/hashes](config.json)
  preserve the cases, random seed 71, three regression repeats and one benign repeat.
- Complete upstream source trees and unchanged upstream tests were used from
  [d3-ease `4a370575…`](https://github.com/d3/d3-ease/tree/4a37057588130cd791ebaaaf079f1a8f9be2b88e)
  and [d3-path `b9ab3459…`](https://github.com/d3/d3-path/tree/b9ab34592535861e44ce9db03de4db2c2c9c866a).
  Their passing runtime suites contained 10 files/77 cases and 2 files/66 cases respectively.
- These are development changes in **two repositories**, not five unrelated real-world
  incidents or unseen holdouts. Three arithmetic regressions and one configuration regression
  are seeded. The sine case partially reintroduces the historical
  [endpoint fix `49ff665d…`](https://github.com/d3/d3-ease/commit/49ff665d62a9967c25e28d09ae6657db3ed63a09).
- All configurations had the same source, requirement statement, symbol/test links, runner,
  dependencies and public checks. There were no hidden checks, Git repair hints, model calls,
  artificial sleeps, rewritten tests or enlarged synthetic repositories.
- Each observation starts in a fresh copy with a passing full-suite checkpoint and a warm
  index. Copying, editing and priming are excluded. Median prime cost was **0.747 s**
  (range 0.456–1.069 s). Impact/file timings include planning, execution and evidence writes.
  Full-suite timing includes execution and the same baseline test-census preservation check,
  without charging it graph overhead. Trial order was randomized and execution sequential.
- Node **26.8.1**, Python **3.12.15**, Vitest **5.0.5**, macOS arm64. D3 Ease declares a newer
  Vitest range; the installed 5.0.5 runner successfully executed its unchanged runtime suite.
  Lint/build tasks were outside this study. [Environment and preflight record](environment.json).
- Preflight confirmed passing healthy/benign code and failing regressions. An initial D3 Path
  package-name alias had no effect because its tests import a relative path; that case was
  corrected before the protocol commit and formal study. Every formal observation is retained.

## Reproduce and inspect

Check out both repositories at the commits in the protocol under a source directory containing
`d3-ease/` and `d3-path/`. Install Vitest 5.0.5 in a separate tools directory and link that
directory's `node_modules` into both checkouts. From `gatekeeper-graph`:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/regression-selection/evaluate.py \
  --sources /path/to/sources --out /tmp/new-regression-selection-results
```

Use a new output directory to retain prior measurements. [Raw trials](trials.json),
[summary](summary.json), [hashes](config.json), and [usage/limits](../../../../docs/regression-selection.md)
are saved. Verification: **176 offline tests passed**, one existing skip, three live-provider
tests deselected; benchmark execution modules excluded. Ruff and strict mypy passed. The wheel
built successfully and contains the Node reporter.

This small result supports an engineering claim about warm regression selection. It does not
justify a full repair benchmark rerun under the fixed criterion. Cold CLI latency, dependency
mutation, runtime-only relationships, weaker assertions under unchanged test names, and wider
bug/project diversity remain unmeasured or unsupported. A useful next validation would be one
held-out repository with an existing costly suite and independently chosen historical bug;
keep the criterion and record any fallback or missed dependency rather than adjusting the case.
