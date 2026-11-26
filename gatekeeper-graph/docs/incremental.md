# Incremental graph updates

`watch` keeps a repository-scoped cache of per-file extraction facts. It reads and hashes
eligible source on each update, reparses changed or new files, and reuses unchanged facts.
Deleted files leave the cache. Resolver configuration, contracts, and reasoning records are
read afresh; all relationships, reverse indexes, and search data are rebuilt from current facts.

```mermaid
flowchart LR
    Files["Discover and read files"] --> Hash["Hash normalized source"]
    Hash --> Hit{"Same path and hash?"}
    Hit -->|Yes| Reuse["Reuse file facts"]
    Hit -->|No| Parse["Parse and extract changed file"]
    Reuse --> Resolve["Resolve all current cross-file links"]
    Parse --> Resolve
    Config["Current aliases and reasoning declarations"] --> Resolve
    Resolve --> Graph["Fresh graph and indexes"]
```

From `gatekeeper-graph`, demonstrate one-file reparsing without a model:

```sh
.venv/bin/python scripts/demo_incremental.py
```

The script copies `sample-js` to a temporary directory, builds once, checks an unchanged
update, edits one file, and compares the resulting graph bytes with a full rebuild. The
original checkout is untouched. Both graph files remain in the printed demo directory.

Use an existing upstream checkout instead of the default fixture:

```sh
.venv/bin/python scripts/demo_incremental.py --root /path/to/ufo --file src/utils.ts
```

The script edits a temporary copy and excludes dependency, Git, environment and evidence
directories. The UFO demonstration parsed 22 files initially, zero without changes, and one
after editing; its output matched a complete rebuild.

Watch a repository without generating model summaries:

```sh
PYTHONPATH=src .venv/bin/gatekeeper watch /path/to/app \
  --out /tmp/gatekeeper-app.graph.json --no-summaries
```

After the initial build, an edit prints counters such as:

```text
files=11 parsed=1 reused=10 removed=0 skipped=0 ...
```

Without `--no-summaries`, the existing configured summary provider remains active. Update
callbacks are serialized so overlapping debounce timers cannot publish in reverse order.
Cached nodes are isolated from returned graph nodes, so summaries and caller mutations do
not change the underlying cached extraction facts.

The full `build` command remains the reference implementation. Programmatically:

```python
from pathlib import Path
from gatekeeper_graph.incremental import IncrementalBuilder

indexer = IncrementalBuilder(Path("/path/to/app"))
initial = indexer.build()
# Edit source, then:
updated = indexer.build()
print(updated.stats.files_parsed, updated.stats.files_reused)
```

The cache is in memory and starts cold when the process/watch session restarts. It does not
persist syntax trees or change the saved graph schema. This is incremental parsing and
extraction at file granularity: a changed file is parsed in full. Directory discovery, file
reads/hashing, global resolution, indexing, and graph output still perform broader work.
There is no claim of constant-time updates, incremental reparsing within one file, or reduced
repair-model usage.

The [measurement report](../benchmarks/incremental/results/2026-11-25/README.md) compares warm
updates against warm full rebuilds on existing code, including Vitest's distributed JavaScript.

The later [two-project lifecycle evaluation](../benchmarks/incremental/lifecycle/results/2026-11-26/README.md)
adds actual byte comparisons for edits, addition/rename/deletion, alias changes, declaration
updates and failed-manifest recovery. All 60 successful pairs matched, and both builders
rejected all six invalid updates and recovered. Warm body-edit builds improved by 2.89× on
UFO and 9.08× on Radash; including serialization gives 2.53× and 6.54×. Cold builds regressed
slightly and peak RSS was slightly higher. See the [contribution boundary](contribution.md)
for the supported engineering claim and the unchanged negative repair findings.
