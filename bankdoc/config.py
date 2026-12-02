"""Paths and settings."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DEV_DIR = DATA_DIR / "dev"
TEST_DIR = DATA_DIR / "test"
SAMPLES_DIR = ROOT / "samples"
STATE_DIR = Path(os.environ.get("BANKDOC_STATE_DIR", DATA_DIR / "state"))

DEV_SEED = 11
TEST_SEED = 4049

# "docling" (layout model, TableFormer, OCR) or "lite" (pdfplumber text layer + RapidOCR for scans)
ENGINE = os.environ.get("BANKDOC_ENGINE", "auto")
MAX_UPLOAD_MB = int(os.environ.get("BANKDOC_MAX_UPLOAD_MB", "10"))
MAX_PAGES = int(os.environ.get("BANKDOC_MAX_PAGES", "20"))

VERSION = "1.0.0"
DISCLAIMER = (
    "An independent AI engineering proof of concept developed for professional portfolio and educational purposes "
    "using synthetic or publicly available data. This application is not affiliated with or endorsed by any financial institution."
)
SYNTHETIC_MARK = "SYNTHETIC DOCUMENT - FOR DEMONSTRATION ONLY"
