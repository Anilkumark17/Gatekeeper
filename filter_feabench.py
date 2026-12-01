
from datasets import load_from_disk
from unidiff import PatchSet
from pathlib import Path
from collections import Counter
from statistics import mean, median
import json

DATASET_PATH = "feabench-data/standard"
THRESHOLDS = [5, 10, 20, 50, 100]

ds = load_from_disk(DATASET_PATH)["test"]

all_tasks = []
skipped = []

for task in ds:

    try:
        patch = PatchSet(task["patch"])
    except Exception as e:
        skipped.append({
            "instance_id": task["instance_id"],
            "reason": str(e)
        })
        continue

    files = [
        {
            "path": f.path,
            "added": f.added,
            "deleted": f.removed,
            "changed_loc": f.added + f.removed
        }
        for f in patch
    ]

    added = patch.added
    deleted = patch.removed
    total_loc = added + deleted

    if total_loc == 0 or any(f.is_binary_file for f in patch):
        skipped.append({
            "instance_id": task["instance_id"],
            "reason": "Empty, binary or non-line-based patch"
        })
        continue

    result = {
        "instance_id": task["instance_id"],
        "repo": task["repo"],
        "base_commit": task["base_commit"],
        "pull_number": task["pull_number"],
        "pr_url": (
            f"https://github.com/{task['repo']}"
            f"/pull/{task['pull_number']}"
        ),
        "problem_statement": task["problem_statement"],
        "patch": task["patch"],
        "test_patch": task.get("test_patch", ""),
        "lines_added": added,
        "lines_deleted": deleted,
        "total_loc": total_loc,
        "files_changed": len(files),
        "files": files,
        "FAIL_TO_PASS": task.get("FAIL_TO_PASS", []),
        "PASS_TO_PASS": task.get("PASS_TO_PASS", [])
    }

    all_tasks.append(result)

all_tasks.sort(key=lambda x: x["total_loc"])


def generate_report(matches, threshold):

    output = [
        f"# FEA-Bench: Under {threshold} Changed LOC",
        "",
        f"Total matching tasks: {len(matches)}",
        f"Unique repositories: "
        f"{len(set(t['repo'] for t in matches))}",
        ""
    ]

    for i, task in enumerate(matches, 1):

        output.extend([
            f"## Task {i}: {task['instance_id']}",
            "",
            f"Repository: {task['repo']}",
            f"Base commit: {task['base_commit']}",
            f"Pull request: {task['pr_url']}",
            "",
            f"Added lines: {task['lines_added']}",
            f"Deleted lines: {task['lines_deleted']}",
            f"Total changed LOC: {task['total_loc']}",
            f"Files changed: {task['files_changed']}",
            "",
            "### Modified files",
            "",
            "| File | Added | Deleted | Total LOC |",
            "|---|---:|---:|---:|"
        ])

        for f in task["files"]:
            output.append(
                f"| {f['path']} | "
                f"{f['added']} | "
                f"{f['deleted']} | "
                f"{f['changed_loc']} |"
            )

        output.extend([
            "",
            "### Feature request",
            "",
            task["problem_statement"],
            "",
            "### Expected reference patch",
            "",
            "```diff",
            task["patch"],
            "```",
            "",
            "### Test patch",
            "",
            "```diff",
            task["test_patch"] or "",
            "```",
            "",
            "---",
            ""
        ])

    return "\n".join(output)


print("\n========== DATASET SUMMARY ==========")

print(f"Total dataset tasks: {len(ds)}")
print(f"Successfully parsed: {len(all_tasks)}")
print(f"Skipped tasks: {len(skipped)}")

if all_tasks:
    sizes = [t["total_loc"] for t in all_tasks]

    print(f"Minimum LOC: {min(sizes)}")
    print(f"Maximum LOC: {max(sizes)}")
    print(f"Median LOC: {median(sizes)}")
    print(f"Average LOC: {mean(sizes):.2f}")


print("\n========== LOC DISTRIBUTION ==========")

for low, high in [
    (0, 5),
    (5, 10),
    (10, 20),
    (20, 50),
    (50, 100),
    (100, 200),
    (200, 500),
    (500, float("inf"))
]:
    count = sum(
        low <= t["total_loc"] < high
        for t in all_tasks
    )

    print(f"{low:5} - {high:5}: {count} tasks")


out_dir = Path("feabench_filtered")
out_dir.mkdir(exist_ok=True)


for threshold in THRESHOLDS:

    matches = [
        t for t in all_tasks
        if t["total_loc"] < threshold
    ]

    multi_file_matches = [
        t for t in matches
        if t["files_changed"] >= 2
    ]

    print(f"\n========== UNDER {threshold} LOC ==========")

    print(f"Matching tasks: {len(matches)}")
    print(f"Multi-file tasks: {len(multi_file_matches)}")
    print(
        f"Unique repositories: "
        f"{len(set(t['repo'] for t in matches))}"
    )

    print("\nFile count distribution:")

    distribution = Counter(
        t["files_changed"] for t in matches
    )

    for n, count in sorted(distribution.items()):
        print(f"{n} files: {count} tasks")

    print("\nRepository distribution:")

    distribution = Counter(
        t["repo"] for t in matches
    )

    for repo, count in distribution.most_common():
        print(f"{repo}: {count} tasks")

    print("\nMatching tasks:")

    for task in matches:
        print(
            f"{task['instance_id']:55} | "
            f"LOC: {task['total_loc']:4} | "
            f"Files: {task['files_changed']:2}"
        )

    # Save all qualifying tasks
    (out_dir / f"under_{threshold}.json").write_text(
        json.dumps(matches, indent=2),
        encoding="utf-8"
    )

    (out_dir / f"under_{threshold}.md").write_text(
        generate_report(matches, threshold),
        encoding="utf-8"
    )

    # Save multi-file tasks separately
    (
        out_dir / f"under_{threshold}_multifile.json"
    ).write_text(
        json.dumps(multi_file_matches, indent=2),
        encoding="utf-8"
    )

    (
        out_dir / f"under_{threshold}_multifile.md"
    ).write_text(
        generate_report(multi_file_matches, threshold),
        encoding="utf-8"
    )


(out_dir / "all_tasks.json").write_text(
    json.dumps(all_tasks, indent=2),
    encoding="utf-8"
)

(out_dir / "skipped_tasks.json").write_text(
    json.dumps(skipped, indent=2),
    encoding="utf-8"
)

print(f"\nAll results saved to {out_dir}/")
