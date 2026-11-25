# Incremental indexing results

November 25, 2026. Implementation: `10ad710`. No model calls or coding-agent calls.

Content-hash caching reparsed **one changed file** in every measured update and produced the
**same serialized graph bytes as a full rebuild** in all 30 edited-file pairs. Three additional
unchanged-update pairs also matched, with zero files reparsed.

## Measurements

Each workload uses five repetitions. The table gives the median complete graph-build time,
including discovery, reads/hashing, extraction where needed, resolution, validation, and indexes.

| Target | Eligible files | Edited file size | Workload | Full rebuild | Incremental update | Speedup | Parsed files |
| --- | ---: | ---: | --- | ---: | ---: | ---: | --- |
| Sample JS app | 11 | 131 B | Median-sized file | 9.43 ms | 5.48 ms | 1.72x | 1 versus 11 |
| Sample JS app | 11 | 903 B | Largest file | 9.91 ms | 7.34 ms | 1.35x | 1 versus 11 |
| React fixture | 6 | 222 B | Median-sized file | 4.82 ms | 3.14 ms | 1.53x | 1 versus 6 |
| React fixture | 6 | 361 B | Largest file | 4.88 ms | 3.51 ms | 1.39x | 1 versus 6 |
| Vitest 5.0.5 distributed JS | 63 | 3,115 B | Median-sized file | 5,032.06 ms | 368.66 ms | 13.65x | 1 versus 63 |
| Vitest 5.0.5 distributed JS | 63 | 543,823 B | Largest file | 5,009.32 ms | 1,851.75 ms | 2.71x | 1 versus 63 |

For Vitest's 63-file, 2.37 MB code tree, the median-sized-file workload decreased from
**5.032 seconds to 0.369 seconds (13.65x)**. Editing its largest file decreased from
**5.009 seconds to 1.852 seconds (2.71x)**. The smaller fixtures also improved, by 1.35–1.72x;
absolute savings there were only a few milliseconds.

These ratios describe indexing on this machine and these edits. They do not measure debugging
accuracy, end-to-end agent latency, API tokens, or every possible edit.

## Implementation

- A per-repository `IncrementalBuilder` caches file extraction facts by path and SHA-256 of
  normalized eligible source. Each changed file is still parsed in full.
- Source is read once for both hashing and parsing, avoiding a hash of different bytes from
  the bytes actually parsed. Timestamp-only changes reuse facts; same-size edits with preserved
  timestamps are detected.
- Every update resolves cross-file relationships from current facts and configuration, attaches
  current contracts/reasoning, and refreshes reverse and search indexes.
- New files are parsed, deleted files leave the cache, and cached nodes are copied before graph
  consumers or summaries can mutate them. Failed graph assembly does not commit partial cache state.
- `watch` retains the cache across events and serializes build/publication callbacks.
  `--no-summaries` disables model summary generation. The full `build` remains the reference.

The implementation adds no dependency, daemon, UI, or disk-cache format.

## Correctness checks

The isolated offline suite passed **162 tests**, skipped one existing test, and deselected three
live-provider tests. Ruff and strict mypy passed. Benchmark execution tests were excluded; no
older repair benchmark or API experiment was rerun.

A live filesystem-watch check also observed `parsed=1 reused=10`, matched the saved graph to a full rebuild, and exited cleanly; see [output](live-watch.txt). Native macOS file events were checked outside the execution sandbox because FSEvents stream creation was restricted inside it. The parser measurements and offline suite needed no model or network access.

New tests compare full and incremental serialization and cover:

- Cold builds, no-op updates, one edit, unchanged timestamps, and timestamp-only touches.
- File creation, deletion, rename, barrel re-exports, and alias configuration changes.
- Added, edited, and removed reasoning/contract declarations without source reparsing.
- BOM normalization, partially edited syntax, oversized/minified input, unreadable-file recovery,
  and ignored/declaration files.
- Cache isolation from returned-node mutation, failed-update rollback, and watch/CLI integration
  without constructing a model.

## Compatibility issue found during preflight

The first full build of Vitest 5.0.5 failed because a method call on a constant receiver could
produce an illegal self-reference edge. The resolver now omits these self-references, consistent
with its existing named-reference handling, while preserving recursive function-call edges.
A regression test checks both behaviors. This general resolver fix was applied to **both**
full and incremental builds before all measurements; it is separate from the caching benefit.

## Protocol and limits

- Targets are existing `sample-js`, the existing React fixture, and locally installed Vitest
  5.0.5 distributed JavaScript. No synthetic large repository was generated or downloaded.
- The installed `vitest/dist` directory was explicitly selected as the target tree. A normal
  repository scan still ignores nested generated `dist` folders. This target is real bundled
  library code, not an entire upstream repository or runtime test of Vitest.
- Targets were copied to temporary directories. No original target source was edited.
- Each cache starts cold once; grammar loading/startup is recorded separately. Comparisons
  then use warm full rebuilds and warm incremental updates in the same process.
- Median-sized and largest eligible source files were selected mechanically by byte count.
  Each edit inserts a comment header, changing hashes and source line locations. Semantic
  import/deletion/configuration changes are covered by the separate correctness tests.
- The order of full/incremental builds is randomized per pair with seed 71. Serialization,
  byte comparison, temporary copying, source editing, and output-file writing are outside
  both timed builds. CPU time and individual timings are saved alongside wall time.
- A cache is session-local and memory-resident. Restarting watch loses the cache. Source
  discovery, reads/hashes, global resolution, indexing, and serialization still scale with
  repository size; this is not a fully incremental resolver or a constant-time update.
- Graph-byte equality proves parity with the current full builder, not complete semantic
  coverage of JavaScript/React or runtime-only relationships. External package re-exports
  still have the existing static mapping limitations.
- There are three target trees and five repeats per workload on one machine. Filesystem and
  process caches are warm; there is no claim of general cold-start or memory improvement.

## Demonstrate and reproduce

From `gatekeeper-graph`:

```sh
.venv/bin/python scripts/demo_incremental.py
```

The demo prints 11 initial files, zero reparsed files for an unchanged update, and one parsed
file plus ten reused files after an edit. It saves both identical graph files for inspection.

For a live model-free watch:

```sh
PYTHONPATH=src .venv/bin/gatekeeper watch /path/to/app \
  --out /tmp/app.graph.json --no-summaries
```

Reproduce the measurements into a new directory, with the same installed Vitest version:

```sh
PYTHONPATH=src .venv/bin/python benchmarks/incremental/evaluate.py \
  --root ../sample-js --root tests/fixtures/react_mini \
  --root /tmp/gatekeeper-vitest-tools/node_modules/vitest/dist \
  --out /tmp/gatekeeper-index-results
```

[Configuration](config.json), [all observations](results.json), [environment](environment.json),
[runner](../../evaluate.py), and [usage/design guide](../../../../docs/incremental.md).

This is a measured positive result for indexing. The prior negative repair comparisons remain
valid; this change does not establish that the reasoning harness beats a documented coding agent.
