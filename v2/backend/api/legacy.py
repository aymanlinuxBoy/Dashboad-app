"""Loads app-v2.py as a module.

Phase 1 bridge. The data classes still live in app-v2.py, whose hyphenated filename cannot be
imported with a normal import statement. Phase 2 moves the classes into this package, and this
file is then removed.
"""
import importlib.util
from pathlib import Path

# This file lives in v2/backend/api/, so the repository root is four levels up.
REPO_ROOT = Path(__file__).resolve().parents[3]

_spec = importlib.util.spec_from_file_location('app_v2', REPO_ROOT / 'app-v2.py')
app_v2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(app_v2)

# Metrics Server can emit CPU in microcores as well as millicores and nanocores.
# This module instance is private to the FastAPI process.
app_v2._UNITS.append(('u', 1e-6))
