"""Package the saved model inputs and outputs from the descending Bonsai matrix."""

if __package__:
    from .zip_synthetic_model_io import zip_repository_matrix
else:
    from zip_synthetic_model_io import zip_repository_matrix


def main() -> None:
    zip_repository_matrix(
        "synthetic-matrix-bonsai-descending-thinking",
        mode="local",
        arm_pattern="trial-*/*/*/*",
    )


if __name__ == "__main__":
    main()
