import os
import tempfile

# Deterministic, offline test runs: lite engine, no LLM, throwaway state directory.
os.environ["BANKDOC_ENGINE"] = "lite"
os.environ["BANKDOC_LLM_ASSIST"] = "off"
os.environ["LLM_PROVIDER"] = "none"
os.environ["BANKDOC_STATE_DIR"] = tempfile.mkdtemp(prefix="bankdoc-test-")

import json  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def dev_truth() -> dict:
    truth = json.loads((ROOT / "data" / "dev" / "truth.json").read_text(encoding="utf-8"))
    return {t["doc_id"]: t for t in truth}


def dev_pdf(name_prefix: str) -> tuple[bytes, str]:
    path = next((ROOT / "data" / "dev").glob(f"{name_prefix}*.pdf"))
    return path.read_bytes(), path.name
