# Local demonstration

From `gatekeeper-graph`, with the existing development environment and Node installed:

```sh
.venv/bin/python scripts/demo.py
```

The script creates a temporary copy of the shop fixture and demonstrates:

1. A declared pricing requirement with a passing test.
2. A discount regression, stale evidence, and a violated requirement.
3. Graph construction and deterministic context retrieval.
4. Diagnosis that identifies the discount constant and verifies its replacement.
5. Direct return of a verified repair without a coding-agent call.
6. Applying the returned edit in the temporary copy and checking persistence in a fresh process.

It prints the directory containing the graph, context, diagnosis, repair, and failing-test output.
It does not alter the original fixture or run the benchmark. It configures optional model fallback
to an unavailable local endpoint inside the demo process; Ollama and paid model access are not
required. This is a seeded demonstration using a supplied healthy source tree.

## Incremental indexing demonstration

```sh
.venv/bin/python scripts/demo_incremental.py
```

This separate demo edits a temporary copy, shows one parsed file and ten reused files, and
asserts byte-identical output against a full rebuild. It makes zero model calls.
See [incremental indexing](../docs/incremental.md).
