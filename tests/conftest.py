import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def rulebook():
    path = Path(os.getenv("PGE_RULEBOOK_DIR", ROOT / ".local/references/forecast-rules"))
    if not path.is_dir():
        pytest.skip("Install the private operational rulebook for engineering tests.")
    return path


@pytest.fixture
def archive():
    path = Path(
        os.getenv(
            "PGE_REFERENCE_ZIP", ROOT / ".local/references/PGE_Source_of_Truth.zip"
        )
    )
    if not path.is_file():
        pytest.skip(
            "The private source archive is required for engineering parity tests."
        )
    return path
