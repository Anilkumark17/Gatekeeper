"""Package the saved model inputs and outputs from the descending CodeFlowBench Codex runs."""

if __package__:
    from .zip_synthetic_model_io import zip_repository_matrix
else:
    from zip_synthetic_model_io import zip_repository_matrix


def main() -> None:
    zip_repository_matrix(
        "codeflowbench-codex-descending",
        mode="codex",
        arm_pattern="trial-*/*/*",
        additional_artifacts=(
            "stage_*/codex-turn.txt",
            "stage_*/codex-turn.json",
            "stage_*/codex-attempt-*.txt",
            "stage_*/codex-attempt-*.json",
            "stage_*/diagnosis/report.json",
        ),
    )


if __name__ == "__main__":
    main()
