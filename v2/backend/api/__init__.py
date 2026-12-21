"""FastAPI application for the React dashboard."""
import sys
from pathlib import Path

# Keep "python -m api" working from v2/backend with the same package layout as the images.
REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))
