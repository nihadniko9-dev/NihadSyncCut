"""Compatibility entry for the 1.0 launcher (NihadSyncCut.exe runs app/app.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from syncut.__main__ import main  # noqa: E402

if __name__ == '__main__':
    sys.exit(main())
