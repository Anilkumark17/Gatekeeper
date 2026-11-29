# Local GateKeeper with cluster GPU inference

29 November 2026. The local CLI successfully used `qwen2.5-coder:7b` through the SSH-forwarded
Ollama endpoint `http://127.0.0.1:11435`. All **4/4 seeded context-retrieval cases** included
the expected cause. There were **4 model calls and 1,331 reported model tokens**.

| Case | Cause retrieved | Model calls | Model tokens | Context elapsed |
| --- | --- | ---: | ---: | ---: |
| Wrong receipt name case | Yes | 2 | 663 | 3.540 s |
| Total too high | Yes | 1 | 336 | 0.799 s |
| Discount too small | Yes | 1 | 332 | 0.727 s |
| Explicit exception stack frame | Yes | 0 | 0 | 0.005 s |

Elapsed time is measured by the context evaluator and includes local context work and
network/model requests. The stack-frame case uses rules. These are four existing seeded
retrieval checks with one run, not repair correctness, a coding-agent comparison, independent
bugs, or evidence of improvement over a baseline. The repair proposer still supports Groq
and Codex rather than Ollama; no coding-agent calls were made here.

The user reported a GTX 1080 Ti on `gnode035` and `ollama ps` showing 100% GPU placement.
The model digest, parameters and source revision are retained in [config.json](config.json).
Actual scores are in [context.json](context.json) and [summary.json](summary.json).

The initial CLI failure was local: macOS marked the editable-install `.pth` file hidden,
causing Python to ignore the source import path. Clearing that file's flag restored imports
and normal `uv run` execution across independent checks. See [troubleshooting](../../../docs/llm.md).
The hidden flag was later observed to reappear. The verified command-level workaround is
`PYTHONPATH=src uv run gatekeeper ...` from `gatekeeper-graph`; the one-time flag change is
not a permanent environment repair.

Evaluation ran in an isolated copy of the shop fixture with the four existing mutations;
the project fixtures and prior results were unchanged. Only the remote model performed
inference. No old benchmark or private oracle was replayed.
