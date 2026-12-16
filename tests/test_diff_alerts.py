"""Tests for scripts/diff-alerts.py (task-board #1512 alert path).

Stdlib unittest, offline, no network. Run: python3 -m pytest tests/test_diff_alerts.py
"""

import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path

HUB_ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "diff_alerts", HUB_ROOT / "scripts" / "diff-alerts.py"
)
diff_alerts = importlib.util.module_from_spec(_spec)
sys.modules["diff_alerts"] = diff_alerts
_spec.loader.exec_module(diff_alerts)


def row(dep_id, **overrides):
    base = {
        "id": dep_id,
        "model_id": "stealth-iceman",
        "provider_model_id": "stealth-iceman",
        "provider": "opencode_zen",
        "endpoint": "https://opencode.ai/inference/openai/v1",
        "availability": "available",
        "free": 1,
        "context_limit": 262144,
        "output_limit": 32768,
        "rpm_limit": None,
        "tpm_limit": None,
        "supports_tools": 1,
        "supports_streaming": 1,
        "requires_card": 0,
        "exposes_usage": 1,
        "price_in_per_mtok": 0.0,
        "price_out_per_mtok": 0.0,
        "daily_quota": None,
    }
    base.update(overrides)
    return base


def write_export(rows, wrapped=False):
    fd, path = tempfile.mkstemp(suffix=".json")
    with open(fd, "w", encoding="utf-8") as fh:
        if wrapped:
            json.dump({"deployments": rows}, fh)
        else:
            json.dump(rows, fh)
    return path


class DiffTests(unittest.TestCase):
    def test_no_changes(self):
        old = {r["id"]: r for r in [row("dep_a"), row("dep_b")]}
        new = {r["id"]: dict(r) for r in old.values()}
        appeared, disappeared, changed = diff_alerts.diff(old, new)
        self.assertEqual(appeared, [])
        self.assertEqual(disappeared, [])
        self.assertEqual(changed, [])

    def test_appeared_and_disappeared(self):
        old = {"dep_a": row("dep_a"), "dep_b": row("dep_b")}
        new = {"dep_a": row("dep_a"), "dep_c": row("dep_c")}
        appeared, disappeared, changed = diff_alerts.diff(old, new)
        self.assertEqual(appeared, ["dep_c"])
        self.assertEqual(disappeared, ["dep_b"])
        self.assertEqual(changed, [])

    def test_identity_change_detected(self):
        old = {"dep_a": row("dep_a")}
        new = {"dep_a": row("dep_a", availability="removed", free=0)}
        _, _, changed = diff_alerts.diff(old, new)
        self.assertEqual(changed, [("dep_a", ["availability", "free"])])

    def test_daily_quota_churn_is_quiet(self):
        old = {"dep_a": row("dep_a", daily_quota="1000")}
        new = {"dep_a": row("dep_a", daily_quota="900")}
        _, _, changed = diff_alerts.diff(old, new)
        self.assertEqual(changed, [])

    def test_load_wrapped_shape(self):
        path = write_export([row("dep_a")], wrapped=True)
        loaded = diff_alerts.load_deployments(path)
        self.assertEqual(sorted(loaded), ["dep_a"])


class MainTests(unittest.TestCase):
    def test_exit_2_on_changes(self):
        old_path = write_export([row("dep_a")])
        new_path = write_export([row("dep_a"), row("dep_b")])
        code = diff_alerts.main([old_path, new_path, "--out", tempfile.mktemp()])
        self.assertEqual(code, 2)

    def test_exit_0_when_quiet(self):
        old_path = write_export([row("dep_a")])
        new_path = write_export([row("dep_a", daily_quota="5")])
        code = diff_alerts.main([old_path, new_path, "--out", tempfile.mktemp()])
        self.assertEqual(code, 0)

    def test_exit_1_on_missing_file(self):
        code = diff_alerts.main(["/nonexistent/old.json", "/also/missing.json"])
        self.assertEqual(code, 1)


if __name__ == "__main__":
    unittest.main()
