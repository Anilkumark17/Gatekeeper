# Persistent reasoning records

GateKeeper stores explicit requirements, assumptions, and design decisions alongside a JS/TS
repository. Records contain their rationale and link to source symbols and executable tests.
They are available after a new session without relying on conversation history.

Create an item JSON file, using actual symbol IDs from your repository graph:

```json
{
  "id": "optional-base",
  "kind": "assumption",
  "statement": "The request path remains usable when the optional base URL is absent.",
  "rationale": "Callers can set URL policy independently of a base URL.",
  "symbols": ["src/component.mjs#fullPath"],
  "tests": ["checks/contract.mjs"],
  "runner": "node"
}
```

`kind` accepts `requirement`, `assumption`, or `decision`. `runner` defaults to `node` and also
accepts `vitest`, using the project's installed Vitest. An untested declaration may omit tests;
it supplies context but cannot establish a verified repair.

```sh
gatekeeper reasoning add --root /path/to/app --item /path/to/item.json
gatekeeper reasoning inspect --root /path/to/app
gatekeeper reasoning check --root /path/to/app
```

`add` upserts the record in `.gatekeeper/reasoning.json`. Commit this manifest and its tests.
`inspect` reads persisted evidence and recomputes input hashes without executing checks.
`check` runs linked tests and atomically saves `.gatekeeper/evidence.json`. Keep evidence local;
the GateKeeper repository ignores this generated cache. Do not treat a committed cache as proof.

| State | Meaning |
| --- | --- |
| declared | Recorded, without executed evidence |
| verified | Declared checks passed for the recorded input hashes |
| stale | Code, dependency, test, or record changed since evidence was saved |
| violated | Declared checks failed or no named checks executed |
| unmapped | A linked symbol no longer exists |
| needs_review | Missing files, unavailable execution, or changed reasoning without checks |

CLI status is zero for declared/verified records, one for unresolved/violated/stale records,
and two for invalid input. A zero status for a declaration is not verification. Repair
acceptance requires **verified** relevant records, in addition to the public regression gate.
A green state covers executable checks; it does not prove the natural-language statement.

The normal `build` command includes typed reasoning nodes and their code/test edges. Rebuild
saved graphs after editing declarations; the watcher already rebuilds on file events. Existing
context expansion includes declarations governing retrieved code components. Statements are
rendered as declarations, without claiming cached verification.

The `repair` and `diagnose` paths run relevant linked checks on isolated proposed source
changes. Both require public regression success and preservation of executed tests. The
original source remains unchanged. A record linked to a dependency also covers changes to
that dependency. Unrelated unchecked records do not block other edits.

Limits: checks are invoked explicitly through the CLI or repair gate; no background violation
monitor is added. Static JS/TS graph coverage bounds dependency invalidation. Runtime-only
relationships, external services, package/environment changes, and semantic assumptions need
explicit links, checks, or review. Evidence is a local convenience cache, not signed attestation.
The original benchmark oracle remains evaluator-only. The stronger gate cannot infer missing
requirements or guarantee that a passing repair is correct. Node checks must use named
`node:test` tests; Vitest checks must be discoverable by that project's configuration.

[Small matched-information evaluation](../benchmarks/focused/README.md) found equal detection
accuracy when ordinary documentation's identical checks were explicitly scheduled.
