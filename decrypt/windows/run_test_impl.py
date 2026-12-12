"""Compatibility entry for local synthetic tests. No live account reports."""

import sys
import unittest
from pathlib import Path

if __name__ == "__main__":
    if len(sys.argv) != 1:
        raise SystemExit("The test runner does not accept credentials or account arguments.")
    root = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root))
    suite = unittest.defaultTestLoader.discover(str(root / "tests"))
    raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
