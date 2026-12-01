import json
from pathlib import Path

FIRST_TWO_MAX_LOC = 10
MAX_TASK_LOC = 50
MIN_TASKS = 3

data = json.loads(
    Path("codeflowbench_filtered/all_chains.json").read_text()
)

matches = []

for chain in data:
    locs = chain["task_locs"]

    if len(locs) < MIN_TASKS:
        continue

    if not all(0 < loc < MAX_TASK_LOC for loc in locs):
        continue

    if not all(loc < FIRST_TWO_MAX_LOC for loc in locs[:2]):
        continue

    if not chain["all_tasks_have_tests"]:
        continue

    if chain["dependency_count"] == 0:
        continue

    matches.append(chain)

matches.sort(key=lambda c: (
    -(c.get("repo_files") or 0),
    sum(c["task_locs"])
))

for i, chain in enumerate(matches, 1):
    locs = chain["task_locs"]

    repo_files = chain.get("repo_files")
    repo_size = (
        f"{repo_files} files"
        if repo_files is not None
        else "Unknown"
    )

    print(f"\n{i}. {chain['problem_id']}")
    print(f"Repo: {chain['source_project']}")
    print(f"Repo size: {repo_size}")
    print(f"Total LOC: {sum(locs)}")
    print(f"LOC in each step: {locs}")

print(f"\nTotal matching sequences: {len(matches)}")
