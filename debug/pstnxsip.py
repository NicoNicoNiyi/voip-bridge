#!/usr/bin/env python3
"""Compatibility entry point for older service commands using debug/pstnxsip.py."""

from pathlib import Path
import sys


PROJECT_ROOT = str(Path(__file__).resolve().parents[1])
sys.path[:] = [entry for entry in sys.path if entry != PROJECT_ROOT]
sys.path.insert(0, PROJECT_ROOT)

from pstnxsip import main


if __name__ == "__main__":
    raise SystemExit(main())
