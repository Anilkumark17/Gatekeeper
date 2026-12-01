"""Package the saved model inputs and outputs from the synthetic v5 runs."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

REPO_ROOT = Path(__file__).resolve().parents[1]
OUTPUTS = REPO_ROOT / "gatekeeper-graph" / "out"
RUNS = ("synthetic-no-thinking-v7", "synthetic-thinking-v7-34hsx0_z")
ARTIFACTS = (
    "stage_*/prompt.txt",
    "stage_*/opencode.json",
    "stage_*/result.json",
    "stage_*/evaluation.json",
    "stage_*/opencode-attempt-*.json",
    "stage_*/proposed.diff",
    "manifest.json",
    "results.json",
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


def main() -> None:
    destination = REPO_ROOT / "check.zip"
    with TemporaryDirectory(prefix=".check-", dir=REPO_ROOT) as directory:
        temporary = Path(directory) / destination.name
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for name in RUNS:
                run = OUTPUTS / name
                if not any(run.glob("trial-*/*/*/*/stage_*/prompt.txt")):
                    raise FileNotFoundError(f"No saved stage prompts in {run}")
                for arm in sorted(run.glob("trial-*/*/*/*")):
                    patterns = ARTIFACTS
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
        temporary.replace(destination)
    print(destination)


if __name__ == "__main__":
    main()
