F1 2026-11-06 21 passed `uv run pytest -q`
F2 2026-11-06 22 passed `uv run pytest -q`
build-cli 2026-11-06 24 passed `uv run pytest -q`
L1 2026-11-06 45 passed, 2 skipped `uv run pytest -q`
CA0 2026-11-06 57 passed `uv run pytest -q`
context 2026-11-06 95 passed, 3 skipped `uv run pytest -q`
reasoning-verification 2026-11-25 144 unit/regression tests passed, 1 skipped, 3 deselected; benchmark execution tests excluded. Saved 144 trials analyzed only. Five-case context study: persistent and equally scheduled docs both reject 15/15 bad edits, accept 15/15 benign edits. No model calls or full rerun. See benchmarks/focused/README.md.
groq-follow-up 2026-11-25 20 completed trials on 5 cases, 2 repeats; Groq Qwen 3.8 27B with/without GateKeeper: both 8/10, GateKeeper +21.1% tokens and +23.6% median active time. One 429 preserved; pacing waits separate. Offline checks: 147 passed, 1 skipped, 3 deselected; Ruff/mypy passed. See benchmarks/focused/groq-results-2026-11-25/README.md.
incremental-indexing 2026-11-25 162 offline tests passed, 1 skipped, 3 deselected; Ruff/mypy passed. In-memory file-fact cache and watch integration: 1 file parsed per edit, 0 for no-op; all 33 measured pairs match full graph bytes. Vitest 63-file tree: 13.65x median-file and 2.71x largest-file speedup. Zero model calls. See benchmarks/incremental/results/2026-11-25/README.md.
regression-selection 2026-11-25 176 offline tests passed, 1 skipped, 3 deselected; Ruff/mypy/wheel passed. Frozen five-case upstream protocol, 60 observations: all modes detect 15/15 regression observations and accept 5/5 benign edits. Impact median 0.429s vs full 0.532s (-19.3%) and file 0.624s (-31.2%); test cases 267 vs 1122. Fixed 30% target unmet (0/5), configuration fallback +11.9%. Zero models, no old repair benchmark rerun. See benchmarks/regression-selection/results/2026-11-25/README.md.
