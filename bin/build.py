#!/usr/bin/env python3
"""Génère ref/, lyvre/, fourmy/, aiffel/ et demo-data.yml depuis demo/ et sources/ (voir demodata/build.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from demodata.build import main  # noqa: E402

raise SystemExit(main())
