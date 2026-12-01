import json
import os
import requests

from pathlib import Path
from collections import Counter
from functools import lru_cache
from statistics import mean, median

# ================= CONFIGURATION =================

DATASET = "codeflowbench_repo.json"

FIRST_TWO_MAX_LOC = 10
MAX_TASK_LOC = 50

MIN_REPO_FILES = 100
MIN_PYTHON_FILES = 0

CHAIN_LENGTHS = [3, 4, 5, 6, 7, 8, 9]

REQUIRE_TESTS = True
REQUIRE_DEPENDENCIES = True

OUT = Path("codeflowbench_filtered")
OUT.mkdir(exist_ok=True)

REPO_MAP = {
    "faker": "joke2k/faker",
}

CACHE_FILE = OUT / "repo_stats_cache.json"

repo_cache = (
    json.loads(CACHE_FILE.read_text())
    if CACHE_FILE.exists()
    else {}
)

# ================= GITHUB API =================

session = requests.Session()

session.headers["Accept"] = "application/vnd.github+json"

if os.environ.get("GITHUB_TOKEN"):
    session.headers["Authorization"] = (
        f"Bearer {os.environ['GITHUB_TOKEN']}"
    )


def github_get(path, params=None):
    response = session.get(
        f"https://api.github.com/{path}",
        params=params,
        timeout=60
    )
    response.raise_for_status()
    return response.json()


@lru_cache(maxsize=None)
def get_repo_stats(project):

    if project in repo_cache:
        return repo_cache[project]

    try:
        repo = REPO_MAP.get(project)
        verified = repo is not None

        if not repo:
            result = github_get(
                "search/repositories",
                params={
                    "q": f"{project} in:name fork:false",
                    "sort": "stars",
                    "order": "desc",
                    "per_page": 30
                }
            )

            candidates = [
                r for r in result["items"]
                if r["name"].lower() == project.lower()
            ]

            if not candidates:
                raise ValueError("Repository not found")

            repo = candidates[0]["full_name"]

        metadata = github_get(f"repos/{repo}")
        branch = metadata["default_branch"]

        tree = github_get(
            f"repos/{repo}/git/trees/{branch}",
            params={"recursive": "1"}
        )

        if tree.get("truncated"):
            raise ValueError("Incomplete GitHub tree")

        files = [
            f["path"]
            for f in tree["tree"]
            if f["type"] == "blob"
        ]

        python_files = [
            f for f in files
            if f.endswith(".py")
        ]

        stats = {
            "github_repo": repo,
            "repo_url": metadata["html_url"],
            "repo_files": len(files),
            "python_files": len(python_files),
            "repo_size_kb": metadata["size"],
            "stars": metadata["stargazers_count"],
            "branch": branch,
            "tree_sha": tree["sha"],
            "mapping_verified": verified
        }

        repo_cache[project] = stats

        CACHE_FILE.write_text(
            json.dumps(repo_cache, indent=2)
        )

        print(
            f"{project:25} | "
            f"Files: {len(files):6} | "
            f"Python: {len(python_files):6} | "
            f"{repo}"
        )

        return stats

    except Exception as e:
        print(f"ERROR fetching {project}: {e}")

        return {
            "github_repo": None,
            "repo_url": None,
            "repo_files": None,
            "python_files": None,
            "repo_size_kb": None,
            "stars": None,
            "mapping_verified": False,
            "error": str(e)
        }


# ================= LOAD DATASET =================

data = json.loads(Path(DATASET).read_text())

print(f"Loaded {len(data)} problems")


def count_loc(code):
    return sum(
        1 for line in code.splitlines()
        if line.strip()
        and not line.strip().startswith("#")
    )


all_chains = []

for item in data:

    tasks = []

    for sub in item["subproblems"]:

        tests = sub.get("test_code") or []

        tasks.append({
            "name": sub["name"],
            "statement": sub["statement"],
            "solution": sub["solution"],
            "loc": count_loc(sub["solution"]),
            "depth": sub.get("depth"),
            "dependencies": sub.get("dependencies") or [],
            "tests": tests,
            "num_tests": len(tests)
        })

    if not tasks:
        continue

    all_chains.append({
        "problem_id": item["problem-id"],
        "domain": item.get("domain"),
        "source_project": item.get("source_file"),
        "type": item.get("type"),
        "description": item["problem-description"],

        "num_tasks": len(tasks),
        "overall_turns": item.get("overall-turns"),
        "overall_depth": item.get("overall-depth"),

        "task_locs": [t["loc"] for t in tasks],
        "total_loc": sum(t["loc"] for t in tasks),
        "max_task_loc": max(t["loc"] for t in tasks),

        "dependency_count": sum(
            len(t["dependencies"]) for t in tasks
        ),

        "all_tasks_have_tests": all(
            t["num_tests"] > 0 for t in tasks
        ),

        "overall_solution": item["solution"],
        "overall_tests": item.get("test_code") or [],

        "tasks": tasks
    })


# ================= DATASET STATISTICS =================

print("\n========== DATASET SUMMARY ==========")

print("Total problems:", len(data))

print("\nSequence length distribution:")

for n, count in sorted(Counter(
    c["num_tasks"] for c in all_chains
).items()):
    print(f"{n} tasks: {count} problems")


sizes = [
    t["loc"]
    for c in all_chains
    for t in c["tasks"]
]

print("\n========== LOC STATISTICS ==========")

if sizes:
    print("Total subproblems:", len(sizes))
    print("Minimum LOC:", min(sizes))
    print("Maximum LOC:", max(sizes))
    print("Median LOC:", median(sizes))
    print("Mean LOC:", round(mean(sizes), 2))

    for threshold in [5, 10, 20, 30, 50, 100]:
        print(
            f"Under {threshold} LOC:",
            sum(loc < threshold for loc in sizes)
        )


# ================= REPOSITORY STATISTICS =================

print("\n========== FETCHING REPOSITORY STATS ==========")

for chain in all_chains:
    stats = get_repo_stats(chain["source_project"])
    chain.update(stats)


# ================= MARKDOWN REPORT =================

def generate_report(chains):

    output = []

    for chain in chains:

        output.extend([
            f"# {chain['problem_id']}",
            "",
            f"Project: {chain['source_project']}",
            f"GitHub repository: {chain['github_repo']}",
            f"Repository URL: {chain['repo_url']}",
            f"Repository files: {chain['repo_files']}",
            f"Python files: {chain['python_files']}",
            f"Repository size KB: {chain['repo_size_kb']}",
            f"Repository mapping verified: "
            f"{chain['mapping_verified']}",
            f"GitHub stars: {chain['stars']}",
            "",
            f"Domain: {chain['domain']}",
            f"Tasks: {chain['num_tasks']}",
            f"Task LOCs: {chain['task_locs']}",
            f"Total LOC: {chain['total_loc']}",
            f"Depth: {chain['overall_depth']}",
            f"Dependencies: {chain['dependency_count']}",
            "",
            "## Overall problem",
            "",
            chain["description"],
            ""
        ])

        for i, task in enumerate(chain["tasks"], 1):

            output.extend([
                f"## Task {i}: {task['name']}",
                "",
                f"LOC: {task['loc']}",
                f"Dependencies: {task['dependencies']}",
                f"Tests: {task['num_tests']}",
                "",
                "### Input instruction",
                "",
                task["statement"],
                "",
                "### Reference implementation",
                "",
                "```python",
                task["solution"],
                "```",
                "",
                "### Tests",
                "",
                "```json",
                json.dumps(task["tests"], indent=2),
                "```",
                ""
            ])

        output.extend(["---", ""])

    return "\n".join(output)


# ================= FILTER =================

all_matches = []
summary = []

for length in CHAIN_LENGTHS:

    candidates = [
        c for c in all_chains
        if c["num_tasks"] == length
    ]

    matches = []
    loc_matches = []

    for chain in candidates:

        locs = chain["task_locs"]

        if not all(
            0 < loc < MAX_TASK_LOC for loc in locs
        ):
            continue

        if not all(
            loc < FIRST_TWO_MAX_LOC
            for loc in locs[:2]
        ):
            continue

        if REQUIRE_TESTS and not chain["all_tasks_have_tests"]:
            continue

        if (
            REQUIRE_DEPENDENCIES
            and chain["dependency_count"] == 0
        ):
            continue

        loc_matches.append(chain)

        if chain["repo_files"] is None:
            continue

        if chain["repo_files"] < MIN_REPO_FILES:
            continue

        if chain["python_files"] < MIN_PYTHON_FILES:
            continue

        matches.append(chain)

    matches.sort(key=lambda c: (
        -c["repo_files"],
        c["total_loc"]
    ))

    all_matches.extend(matches)

    summary.append({
        "length": length,
        "original": len(candidates),
        "loc_matches": len(loc_matches),
        "final_matches": len(matches)
    })

    print(f"\n========== LEN {length} ==========")

    print("Original problems:", len(candidates))
    print("Matches before repository filter:", len(loc_matches))
    print("Matches after repository filter:", len(matches))

    for chain in matches:

        print(f"\n{chain['problem_id']}")
        print(f"  Repository: {chain['github_repo']}")
        print(f"  Repository files: {chain['repo_files']}")
        print(f"  Python files: {chain['python_files']}")
        print(f"  Task LOCs: {chain['task_locs']}")
        print(f"  Total LOC: {chain['total_loc']}")
        print(f"  Dependencies: {chain['dependency_count']}")
        print(f"  Mapping verified: {chain['mapping_verified']}")

        for i, task in enumerate(chain["tasks"], 1):
            print(
                f"    Task {i}: {task['name']} | "
                f"{task['loc']} LOC | "
                f"{task['num_tests']} tests"
            )

    (OUT / f"len_{length}.json").write_text(
        json.dumps(matches, indent=2)
    )

    (OUT / f"len_{length}.md").write_text(
        generate_report(matches)
    )

    (OUT / f"len_{length}_before_repo_filter.json").write_text(
        json.dumps(loc_matches, indent=2)
    )


# ================= FINAL OUTPUT =================

all_matches.sort(key=lambda c: (
    -c["repo_files"],
    c["total_loc"]
))

(OUT / "all_chains.json").write_text(
    json.dumps(all_chains, indent=2)
)

(OUT / "all_matches.json").write_text(
    json.dumps(all_matches, indent=2)
)

(OUT / "all_matches.md").write_text(
    generate_report(all_matches)
)

(OUT / "summary.json").write_text(
    json.dumps(summary, indent=2)
)

print("\n========== FINAL SUMMARY ==========")

print(
    f"{'Length':>8} "
    f"{'Original':>10} "
    f"{'LOC matches':>15} "
    f"{'Large repo matches':>20}"
)

for row in summary:
    print(
        f"{row['length']:>8} "
        f"{row['original']:>10} "
        f"{row['loc_matches']:>15} "
        f"{row['final_matches']:>20}"
    )

print("\nTotal matching sequences:", len(all_matches))

print("Unique repositories:", len(set(
    c["github_repo"] for c in all_matches
)))

print("\n========== REPOSITORY DISTRIBUTION ==========")

for repo, count in Counter(
    c["github_repo"] for c in all_matches
).most_common():
    print(f"{repo}: {count} sequences")

print(f"\nResults saved to {OUT}/")
