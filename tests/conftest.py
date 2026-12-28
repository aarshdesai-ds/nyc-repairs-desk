"""Shared test setup. pytest loads this file automatically.

It makes the app and the evals scripts importable, and points the sampler's
PILOT_FILE at a temporary folder for every test, so no test can ever
overwrite the real evals/pilot.jsonl.
"""

import sys
from pathlib import Path

import dotenv
import pytest

# No test may read the real .env file, whatever it imports.
dotenv.load_dotenv = lambda *args, **kwargs: False

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))
sys.path.insert(0, str(PROJECT_DIR / "evals"))

import sample_complaints  # noqa: E402


@pytest.fixture(autouse=True)
def pilot_file(tmp_path, monkeypatch):
    path = tmp_path / "pilot.jsonl"
    monkeypatch.setattr(sample_complaints, "PILOT_FILE", path)
    return path
