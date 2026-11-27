"""Shared test wiring."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))


def find_tools():
    from syncut.media import locate_tools
    return locate_tools()


def engine_build(cfg):
    from syncut.engine import build
    return build(cfg, log=lambda *_: None)
