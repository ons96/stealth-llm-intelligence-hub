"""Programmatic self-test entry point (used by the selftest command)."""

from __future__ import annotations

import unittest
from pathlib import Path


def run(conn, verbose: bool = True) -> int:
    root = Path(__file__).resolve().parent.parent
    tests_dir = root / "tests"
    if not tests_dir.exists():
        print(f"tests directory not found at {tests_dir}")
        return 1
    loader = unittest.TestLoader()
    suite = loader.discover(str(tests_dir), pattern="test_*.py", top_level_dir=str(root))
    result = unittest.TextTestRunner(verbosity=2 if verbose else 1).run(suite)
    total = result.testsRun
    bad = len(result.failures) + len(result.errors)
    print()
    print(f"selftest: {total - bad}/{total} passed, {len(result.failures)} failures, "
          f"{len(result.errors)} errors, {len(result.skipped)} skipped")
    return 0 if bad == 0 else 1
