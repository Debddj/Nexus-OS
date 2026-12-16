"""Pytest configuration for Nexus OS workspace tests."""

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
API_DIR = ROOT_DIR / "apps" / "api"

for path in (ROOT_DIR, API_DIR):
    path_str = str(path)
    if path_str not in sys.path:
        sys.path.insert(0, path_str)
