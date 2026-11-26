# Contribution and claim boundary

GateKeeper's implemented engineering contribution is a repository-scoped, content-addressed
cache of JS/TS file extraction facts, integrated with graph rebuilding and persistent
requirement/assumption/design-decision declarations. After a change it reuses unchanged file
facts and refreshes cross-file resolution, declaration links, reverse indexes and search data.

The claim to validate is: **warm incremental graph maintenance reduces rebuilding work while
producing exactly the same serialized graph as a complete rebuild of the same current inputs**.
This concerns graph maintenance. Graph equivalence verifies agreement with the reference
implementation; it does not prove that either graph captures every runtime dependency or that
declared requirements are behaviorally satisfied.

The independent lifecycle evaluation uses frozen package source on two existing upstream
projects. It measures cold builds, normal edits, file creation/rename/deletion, resolver
configuration changes, declaration changes, and failed-update recovery. Timing and process
peak memory are reported, including disadvantages. The small prior Vitest indexing result
is preliminary evidence, not a general speed guarantee.

The cache is session-local, file-granular, and keeps global linking/indexing work. It is not
a new incremental-parsing algorithm. The engineering integration and reproducible evaluation
are the contribution; algorithmic or research novelty is not established by implementation.

Repair studies remain separate. Equal repair accuracy and extra workflow cost in earlier
comparisons, and full-suite fallback on the independent UFO regression, do not support a
general repair-quality or end-to-end repair-speed advantage. Persistent checks also matched
equally scheduled documentation in the earlier small study. These negative findings remain
part of the project report.

The [fixed lifecycle protocol](../benchmarks/incremental/lifecycle/protocol.json) defines the
new test before measurement. Results and the final qualified claim will be linked after the
evaluation. UI work, model calls and old repair-benchmark reruns are outside this iteration.
