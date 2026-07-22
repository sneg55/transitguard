"""Put the repo root on sys.path so `import src.…` resolves under pytest and
ad-hoc runs, without needing an installed package."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
