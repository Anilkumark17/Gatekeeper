"""Package the saved model inputs and outputs from the synthetic matrix runs."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

REPO_ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = REPO_ROOT / "gatekeeper-graph" / "out"
RUNS = ("synthetic-matrix", "synthetic-matrix-qwen")
RUN_ARTIFACTS = ("manifest.json", "results.json", "comparison.md")
ARTIFACTS = (
    "stage_*/prompt.txt",
    "stage_*/opencode.json",
    "stage_*/result.json",
    "stage_*/evaluation.json",
    "stage_*/opencode-attempt-*.json",
    "stage_*/proposed.diff",
    "stage_*/diagnosis/proposed.diff",
)
LOGS = ("stage_*/native-requests.ndjson", "agent/state/*/turn-*/hooks.ndjson")


def session_messages(database: Path) -> str:
    """Export the saved conversation without copying unrelated OpenCode state."""
    with closing(sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        rows = connection.execute(
            "SELECT session_id, id, seq, type, data FROM session_message ORDER BY session_id, seq"
        )
        lines = []
        for row in rows:
            message = dict(row)
            message["data"] = json.loads(message["data"])
            lines.append(json.dumps(message) + "\n")
    return "".join(lines)


@contextmanager
def model_io_archive(destination: Path) -> Iterator[ZipFile]:
    with TemporaryDirectory(prefix=f".{destination.stem}-", dir=destination.parent) as directory:
        temporary = Path(directory) / destination.name
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            yield archive
        temporary.replace(destination)
    print(destination)


def require_stage_prompts(run: Path, arms: list[Path]) -> None:
    if not any(prompt.is_file() for arm in arms for prompt in arm.glob("stage_*/prompt.txt")):
        raise FileNotFoundError(f"No saved stage prompts in {run}")


def write_run_artifacts(archive: ZipFile, run: Path) -> None:
    for filename in RUN_ARTIFACTS:
        artifact = run / filename
        if artifact.is_file():
            archive.write(artifact, artifact.relative_to(OUTPUTS).as_posix())


def write_arm_artifacts(
    archive: ZipFile, arm: Path, additional_artifacts: tuple[str, ...] = ()
) -> None:
    patterns = ARTIFACTS + additional_artifacts
    if arm.name == "full-gatekeeper":
        # The native log contains usage and settings. The report holds proposals.
        patterns += ("stage_*/diagnosis/report.json",)
    for pattern in LOGS:
        for log in sorted(arm.glob(pattern)):
            try:
                content = log.read_bytes()
            except FileNotFoundError:
                # OpenCode removes its temporary log once it saves the turn.
                if log.name != "hooks.ndjson":
                    raise
                continue
            records, newline, _ = content.rpartition(b"\n")
            archive.writestr(log.relative_to(OUTPUTS).as_posix(), records + newline)
    for pattern in patterns:
        for artifact in sorted(arm.glob(pattern)):
            archive.write(artifact, artifact.relative_to(OUTPUTS).as_posix())
    for database in sorted(arm.glob("agent/state/*/data/opencode/opencode.db")):
        member = database.relative_to(OUTPUTS).with_name("session-messages.ndjson")
        archive.writestr(member.as_posix(), session_messages(database))


def zip_repository_matrix(
    name: str, mode: str, arm_pattern: str, additional_artifacts: tuple[str, ...] = ()
) -> None:
    run = OUTPUTS / name
    campaigns = sorted(
        path
        for path in run.glob("length-*/codeflowbench/*")
        if path.is_dir() and (path.name == mode or path.name.startswith(f"{mode}-"))
    )
    arms = sorted(arm for campaign in campaigns for arm in campaign.glob(arm_pattern) if arm.is_dir())
    require_stage_prompts(run, arms)

    stage_artifacts = ("stage_*/public-before.json", "stage_*/submission.diff") + additional_artifacts
    with model_io_archive(REPO_ROOT / f"{name}.zip") as archive:
        for campaign in campaigns:
            write_run_artifacts(archive, campaign)
        for arm in arms:
            write_arm_artifacts(archive, arm, stage_artifacts)


def main() -> None:
    with model_io_archive(REPO_ROOT / "check.zip") as archive:
        for name in RUNS:
            run = OUTPUTS / name
            roots = (run, run / "thinking", run / "no-thinking")
            arms = sorted(arm for root in roots for arm in root.glob("trial-*/*/*/*") if arm.is_dir())
            require_stage_prompts(run, arms)
            write_run_artifacts(archive, run)
            for arm in arms:
                write_arm_artifacts(archive, arm)


if __name__ == "__main__":
    main()
