"""The image sets the environment the isolated activity parse needs."""

import re
from pathlib import Path

DOCKERFILE = Path(__file__).resolve().parents[3] / "docker" / "Dockerfile"


def test_the_image_starts_one_openblas_thread() -> None:
    """OpenBLAS reserves a buffer per CPU thread, which counts against a parse's memory limit on a many-core host."""
    final_stage = re.split(r"^FROM ", DOCKERFILE.read_text(), flags=re.MULTILINE)[-1]
    assert re.search(r"^ENV OPENBLAS_NUM_THREADS=1$", final_stage, re.MULTILINE)
