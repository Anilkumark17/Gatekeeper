
import json
from pathlib import Path
from collections import Counter
from unidiff import PatchSet

DATASET = "realisticeditbench.jsonl"

FIRST_TWO_MAX_LOC = 10
MAX_TASK_LOC = 50
CHAIN_LENGTHS = [3, 4, 5, 6]

OUT = Path("realisticeditbench_filtered")
OUT.mkdir(exist_ok=True)

with open(DATASET, encoding="utf-8-sig") as f:
    data = [
        json.loads(line)
        for line in f
        if line.strip()
    ]

all_chains = []
skipped = []


def parse_stage(group):
    # Each stage can contain multiple file patches.
    if isinstance(group, str):
        group = [group]

    added = 0
    deleted = 0
    files = set()

    for diff in group:
        patch = PatchSet(diff.rstrip("\n") + "\n")

        if any(f.is_binary_file for f in patch):
            raise ValueError("Binary patch")

        added += patch.added
        deleted += patch.removed

        files.update(f.path for f in patch)

    return {
        "added": added,
        "deleted": deleted,
        "changed_loc": added + deleted,
        "files_changed": len(files),
        "files": sorted(files),
        "patches": group
    }


for item in data:
    try:
        stages = [
            parse_stage(group)
            for group in item["work_patch_list"]
        ]

        if not stages:
            raise ValueError("No stages")

        full_patch = PatchSet(
            item["work_patch"].rstrip("\n") + "\n"
        )

        unique_files = {
            f
            for stage in stages
            for f in stage["files"]
        }

        all_chains.append({
            "instance_id": item["instance_id"],
            "repo": item["repo"],
            "base_commit": item["base_commit"],
            "version": item.get("version"),
            "url": item.get("html_url"),

            "title": item.get("title_mes"),
            "description": item.get("issues_mes"),
            "pr_description": item.get("body_mes"),

            "num_stages": len(stages),
            "stage_locs": [
                s["changed_loc"] for s in stages
            ],
            "total_stage_loc": sum(
                s["changed_loc"] for s in stages
            ),
            "final_patch_loc": (
                full_patch.added + full_patch.removed
            ),
            "unique_files_changed": len(unique_files),
            "modified_files": sorted(unique_files),

            "fail_to_pass": item.get("fail_to_pass") or [],
            "pass_to_pass": item.get("pass_to_pass") or [],

            "work_patch": item["work_patch"],
            "test_patch": item.get("test_patch"),
            "stages": stages
        })

    except Exception as e:
        skipped.append({
            "instance_id": item.get("instance_id"),
            "error": str(e)
        })


print("\n========== DATASET SUMMARY ==========")

print("Total instances:", len(data))
print("Parsed instances:", len(all_chains))
print("Skipped:", len(skipped))

print("\nSequence length distribution:")

for length, count in sorted(Counter(
    c["num_stages"] for c in all_chains
).items()):
    print(f"{length} stages: {count} instances")


def generate_report(matches):
    output = []

    for chain in matches:
        output.extend([
            f"# {chain['instance_id']}",
            "",
            f"Repository: {chain['repo']}",
            f"URL: {chain['url']}",
            f"Stages: {chain['num_stages']}",
            f"Stage LOCs: {chain['stage_locs']}",
            f"Total sequential LOC: {chain['total_stage_loc']}",
            f"Final patch LOC: {chain['final_patch_loc']}",
            f"Unique files: {chain['unique_files_changed']}",
            f"Fail-to-pass tests: {len(chain['fail_to_pass'])}",
            f"Regression tests: {len(chain['pass_to_pass'])}",
            "",
            "## Original task description",
            "",
            str(chain["title"] or ""),
            str(chain["description"] or ""),
            ""
        ])

        for i, stage in enumerate(chain["stages"], 1):
            output.extend([
                f"## Stage {i}",
                f"Changed LOC: {stage['changed_loc']}",
                f"Files changed: {stage['files_changed']}",
                "",
                *[f"- {f}" for f in stage["files"]],
                ""
            ])

            for patch in stage["patches"]:
                output.extend([
                    "```diff",
                    patch,
                    "```",
                    ""
                ])

        output.extend(["---", ""])

    return "\n".join(output)


for length in CHAIN_LENGTHS:
    matches = []

    for chain in all_chains:

        if chain["num_stages"] != length:
            continue

        locs = chain["stage_locs"]

        if not all(0 < loc < MAX_TASK_LOC for loc in locs):
            continue

        if not all(
            loc < FIRST_TWO_MAX_LOC for loc in locs[:2]
        ):
            continue

        if not chain["fail_to_pass"]:
            continue

        if not chain["pass_to_pass"]:
            continue

        matches.append(chain)

    matches.sort(key=lambda c: (
        -c["unique_files_changed"],
        c["total_stage_loc"]
    ))

    print(f"\n========== LEN {length} ==========")
    print("Matching sequences:", len(matches))

    multi_file = [
        c for c in matches
        if c["unique_files_changed"] >= 2
    ]

    print("Multi-file sequences:", len(multi_file))

    for chain in matches:
        print(
            f"{chain['instance_id']:45} | "
            f"LOCs: {str(chain['stage_locs']):22} | "
            f"Files: {chain['unique_files_changed']:3}"
        )

    print("\nRepository distribution:")

    for repo, count in Counter(
        c["repo"] for c in matches
    ).most_common():
        print(f"{repo}: {count}")

    for suffix, selected in [
        ("", matches),
        ("_multifile", multi_file)
    ]:
        name = f"len_{length}{suffix}"

        (OUT / f"{name}.json").write_text(
            json.dumps(selected, indent=2),
            encoding="utf-8"
        )

        (OUT / f"{name}.md").write_text(
            generate_report(selected),
            encoding="utf-8"
        )

(OUT / "all_chains.json").write_text(
    json.dumps(all_chains, indent=2)
)

(OUT / "skipped.json").write_text(
    json.dumps(skipped, indent=2)
)

print(f"\nResults saved to {OUT}/")
