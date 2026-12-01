
from datasets import load_dataset
from unidiff import PatchSet
from collections import Counter
import json

MAX_LOC = 10

ds = load_dataset("C-lister/ChainSWE", split="len_5")

eligible_tasks = []
eligible_chains = []
all_tasks = []

for chain in ds:
    chain_id = chain["continuous_id"]
    chain_tasks = []

    for bug in chain["bug_fixes"]:
        patch = PatchSet(bug["patch"])

        added = patch.added
        deleted = patch.removed
        total_loc = added + deleted

        files = [
            {
                "path": f.path,
                "added": f.added,
                "deleted": f.removed,
                "changed_loc": f.added + f.removed,
            }
            for f in patch
        ]

        result = {
            "chain_id": chain_id,
            "task_id": bug["swebench_instance_id"],
            "lines_added": added,
            "lines_deleted": deleted,
            "total_loc": total_loc,
            "files_changed": len(patch),
            "files": files,
        }

        all_tasks.append(result)
        chain_tasks.append(result)

        if total_loc < MAX_LOC:
            eligible_tasks.append(result)

    # Every individual task in the chain must qualify
    if chain_tasks and all(
        task["total_loc"] < MAX_LOC for task in chain_tasks
    ):
        eligible_chains.append({
            "chain_id": chain_id,
            "num_tasks": len(chain_tasks),
            "total_loc": sum(
                t["total_loc"] for t in chain_tasks
            ),
            "max_task_loc": max(
                t["total_loc"] for t in chain_tasks
            ),
            "tasks": chain_tasks,
        })

eligible_tasks.sort(key=lambda x: x["total_loc"])
eligible_chains.sort(key=lambda x: x["total_loc"])

print("\n========== DATASET SUMMARY ==========")
print(f"Total chains: {len(ds)}")
print(f"Total tasks: {len(all_tasks)}")
print(f"Tasks under {MAX_LOC} LOC: {len(eligible_tasks)}")
print(f"Fully eligible chains: {len(eligible_chains)}")

print("\n========== ELIGIBLE TASKS ==========")

for task in eligible_tasks:
    print(
        f'{task["task_id"]:55} '
        f'LOC: {task["total_loc"]:4} | '
        f'Files: {task["files_changed"]:3}'
    )

print("\n========== ELIGIBLE CHAINS ==========")

for chain in eligible_chains:
    print(
        f'{chain["chain_id"]:50} '
        f'Tasks: {chain["num_tasks"]} | '
        f'Total LOC: {chain["total_loc"]} | '
        f'Max fix LOC: {chain["max_task_loc"]}'
    )

print("\n========== LOC DISTRIBUTION ==========")

for low, high in [
    (0, 10), (10, 20), (20, 50),
    (50, 100), (100, 200), (200, 500),
    (500, float("inf"))
]:
    count = sum(
        low <= t["total_loc"] < high
        for t in all_tasks
    )
    print(f"{low:4} - {high:5}: {count}")

print("\n========== FILE COUNT DISTRIBUTION ==========")

for n, count in sorted(Counter(
    t["files_changed"] for t in eligible_tasks
).items()):
    print(f"{n} files: {count} eligible tasks")

# Save results
for filename, data in [
    ("all_tasks.json", all_tasks),
    ("eligible_tasks.json", eligible_tasks),
    ("eligible_chains.json", eligible_chains),
]:
    with open(filename, "w") as f:
        json.dump(data, f, indent=2)

print("\nResults saved successfully.")
