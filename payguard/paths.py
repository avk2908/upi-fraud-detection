from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
SURROGATE_DIR = MODELS / "surrogate"
RESULTS = ROOT / "results"
OUTPUTS = ROOT / "outputs"
FRONTEND_DIST = ROOT / "frontend" / "dist"
DB_PATH = Path(os.getenv("PAYGUARD_DB", OUTPUTS / "payguard.sqlite3"))

os.environ.setdefault("MPLCONFIGDIR", str(OUTPUTS / ".matplotlib"))
OUTPUTS.mkdir(parents=True, exist_ok=True)
