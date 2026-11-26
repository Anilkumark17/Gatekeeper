# Independent graph-maintenance lifecycle evaluation

26 November 2026. **Warm incremental graph maintenance was faster on both measured
repositories, with exactly the same graph output as full rebuilding.** This supports a
bounded engineering contribution. It does not establish better repairs or a new parsing
algorithm.

## Main results

Three paired sessions per repository ran eleven lifecycle phases in fresh full/incremental
worker processes. The frozen engine produced **60/60 byte-identical successful graph pairs**.
Both builders rejected all **6/6 invalid-manifest pairs** and subsequently recovered with
matching graphs. All semantic checks passed: **66/66 comparisons**.

| Repository | Initial eligible files | Warm body edit: full → incremental | Speedup | Files reparsed |
| --- | ---: | ---: | ---: | ---: |
| UFO | 22 | 98.7 ms → 34.1 ms | **2.89×** | 22 → 1 |
| Radash | 23 | 385.2 ms → 42.4 ms | **9.08×** | 23 → 1 |

These are build API timings from discovery through linking and indexes. Across all nine
successful warm phases, per-phase median speedups ranged from **2.89–5.83×** on UFO and
**7.44–9.59×** on Radash. Both repositories met the predeclared criterion: at least 25%
less build time on at least five warm phases, with complete correctness. **9/9 phases
qualified in each repository.**

Both configurations use GateKeeper's parser/resolver; the comparison isolates the incremental
cache against the same engine's full rebuild. It is not coding-agent-with/without-GateKeeper
evaluation. These 66 comparisons are lifecycle observations, not 66 real bugs.

## Lifecycle coverage

Medians in milliseconds; three repeats per cell. The invalid-manifest phase is an expected
failure check and is excluded from successful-build speedup claims.

| Phase | UFO full | UFO incremental | Radash full | Radash incremental | Incremental source parses |
| --- | ---: | ---: | ---: | ---: | ---: |
| Cold build | 100.2 | 103.1 | 386.9 | 390.0 | All |
| No change | 100.8 | 17.3 | 381.9 | 40.7 | 0 |
| Function-body edit | 98.7 | 34.1 | 385.2 | 42.4 | 1 |
| Add existing helper as new module | 108.2 | 26.9 | 388.7 | 45.6 | 1 |
| Rename added module | 108.5 | 26.8 | 391.9 | 45.6 | 1 |
| Introduce aliased import and config | 107.4 | 22.6 | 392.6 | 52.8 | 1 |
| Change only alias destination | 107.5 | 18.8 | 389.3 | 41.0 | 0 |
| Delete aliased module | 98.5 | 17.3 | 384.4 | 40.4 | 0 |
| Change requirement declaration | 98.8 | 17.3 | 385.3 | 40.2 | 0 |
| Recover after rejected manifest | 98.2 | 34.0 | 384.0 | 42.3 | 1 |

The alias mutation changes actual import and symbol edges without reparsing unchanged
consumers. Deletion removes prior nodes/edges and refreshes unresolved imports. Declaration
edits refresh their graph text/hash and retain the governing link. During manifest failure,
a pending source change must not commit a partial cache generation: recovery reparses that
file and matches the complete rebuild. Assertions test these behaviors in addition to byte
equivalence.

The changes are controlled lifecycle perturbations in complete existing repositories, not
historical bug reproductions. The addition copies one existing helper module, then renames,
aliases and deletes it; there is no synthetic test delay, padded repository or duplicate
module farm. Initial graphs also include one explicit requirement declaration linking an
existing component. The declaration is **not behaviorally verified** by this study.

## Cold builds, serialization and memory

Cold build medians regressed by **2.9% on UFO and 0.8% on Radash**. There is no extraction
reuse on the first build. Cold here means a new Python worker and empty index cache, not
a flushed filesystem. Interpreter/import/preparation time, measured separately, was around
0.18–0.19 seconds for both modes. These are API measurements, not complete CLI/editor latency.

Serialization is measured outside the build timer and preserves the entire graph, reverse
index and search data. Including serialization reduces body-edit speedups to **2.53× on UFO
and 6.54× on Radash**. These secondary totals are sums of measured build and serialization
durations per observation, not a separate experiment. Disk writes, editor delivery and user
interaction are still excluded. [Derived results](build-plus-serialization.json).

| Repository | Full median lifetime peak RSS | Incremental median lifetime peak RSS |
| --- | ---: | ---: |
| UFO | 63.56 MiB | 63.88 MiB |
| Radash | 76.08 MiB | 76.34 MiB |

The incremental process peaks were slightly higher. These small differences do not establish
precise cache overhead or a memory improvement. RSS is process-lifetime high-water memory in
fresh isolated workers, including imports, earlier phases and their serialization; it is not
allocation attributed solely to an update. Raw session values are in [sessions.json](sessions.json).

## Frozen method and scope

- [Protocol](../../protocol.json) and [evaluator](../../evaluate.py) were committed as
  **`6e7338b` before measurement**. Package source remains byte-identical to **`c842378`**;
  its SHA-256 matches the earlier independent verification study. No engine fixes were made.
- Complete pinned repositories:
  [UFO `f06c800d…`](https://github.com/unjs/ufo/tree/f06c800d0c59f2a4a1b9ba65eb6cb61a84419be6),
  [Radash `4cab1900…`](https://github.com/sodiray/radash/tree/4cab1900d08e0997abc4f17aec3cbfe18958d766).
  They initially contain 82,716 and 225,799 eligible source bytes respectively. Actual
  tracked distribution files remain; existing parser eligibility/ignore rules are unchanged.
- These are independently authored projects, both small TypeScript utility libraries.
  UFO was already used in regression verification, so this is **not a blind holdout**.
  Two projects and one machine do not establish ecosystem-wide scalability.
- Seed **139** randomizes repository/repeat order and which mode runs first. The lifecycle
  sequence is fixed because steps depend on prior edits. Each pair uses the same absolute
  repository path and starting bytes. Actual serialized bytes are compared; hashes and byte
  lengths are retained. Diagnostic graphs would be retained for mismatches; none occurred.
- Wall/CPU build timing excludes mutation, GC, serialization, comparison and worker startup.
  The full control reparses all eligible source at each step. Incremental mode reuses only
  per-file extraction facts; global linking, declarations, reverse indexes and search rebuild.
- Python **3.12.15**, macOS arm64. No Node runner, language model, summaries or API calls were
  used in the evaluation. No old repair benchmark was rerun.
- **15 existing incremental-builder tests passed**, evaluator/demo Ruff and formatting checks
  passed, and both the existing fixture demo and an upstream UFO demo produced identical
  full/incremental graph bytes. The package source did not change, so the previous full
  176-test suite was not repeated. [Audit](audit.json).

Equivalence is agreement with the current full builder, which shares the same parser and
resolver limitations. It is not independent proof of runtime dependency completeness,
behavioral correctness, warning accuracy or stronger requirement enforcement. Cache persistence
across processes and incremental relationship resolution remain unimplemented.

## Reproduce and demo

Use the frozen package source and its existing Python environment. Clone the two repositories
at the commits in the protocol under a directory containing `ufo/` and `radash/`. No upstream
Node dependencies need installation for this graph-only evaluation. From `gatekeeper-graph`:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/incremental/lifecycle/evaluate.py \
  --sources /path/to/sources --out /tmp/new-lifecycle-results

# Small demonstration on the real upstream repository, using an isolated temporary copy.
.venv/bin/python scripts/demo_incremental.py \
  --root /path/to/sources/ufo --file src/utils.ts
```

The demo parsed 22 files initially, zero after no change, and one after editing; the full
rebuild parsed 22 and matched graph bytes. It leaves both graph files in its printed temporary
directory. The evaluator refuses changed engine/source commits and preserves existing results.

Audit artifacts: [configuration/source hashes](config.json), [raw trials](trials.json),
[summary](summary.json), [session memory](sessions.json), [audit](audit.json).

The defensible contribution is **efficient, reproducible maintenance of the existing
code-and-declaration graph with full-rebuild equivalence on the measured projects**.
Earlier negative repair and regression-selection findings remain valid and separate.
