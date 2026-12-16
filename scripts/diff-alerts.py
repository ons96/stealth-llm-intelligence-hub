#!/usr/bin/env python3
"""Diff two hub deployment exports and write an alert digest.

Compares the committed `data/export/deployments.json` (old) against a
fresh export (new) and reports appear / disappear / identity-change
events for deployments. This is the alert path for the stealth-LLM
intelligence hub (task-board #1512): run in CI after `sleuth export`
and post the digest to an issue for owner review.

Usage:
  python3 scripts/diff-alerts.py OLD.json NEW.json [--out digest.md]

Exit codes: 0 = no changes (or only quiet daily_quota churn),
2 = meaningful changes found, 1 = usage/IO error.
Stdlib only, same as the rest of the hub.
"""

import argparse
import json
import sys
from collections import Counter
from datetime import datetime, timezone

# Fields that make up a deployment's identity for change detection.
# daily_quota is excluded: it churns daily by design (quota windows
# reset), and flagging it would bury real changes in noise.
IDENTITY_FIELDS = (
    "model_id",
    "provider",
    "endpoint",
    "provider_model_id",
    "free",
    "availability",
    "context_limit",
    "output_limit",
    "rpm_limit",
    "tpm_limit",
    "supports_tools",
    "supports_streaming",
    "requires_card",
    "exposes_usage",
    "price_in_per_mtok",
    "price_out_per_mtok",
)


def load_deployments(path):
    """Load a deployments.json export. Returns {id: row} dict.

    Accepts both the bare-list shape and a wrapped
    {'deployments': [...]} shape. Rows without an id are skipped.
    """
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        rows = data.get("deployments") or data.get("rows") or []
    else:
        rows = data
    out = {}
    for row in rows:
        dep_id = row.get("id")
        if dep_id:
            out[dep_id] = row
    return out


def _changed_fields(old_row, new_row):
    """Sorted list of identity fields whose values differ."""
    return sorted(
        f for f in IDENTITY_FIELDS if old_row.get(f) != new_row.get(f)
    )


def diff(old, new):
    """Compare {id: row} maps. Returns (appeared, disappeared, changed).

    appeared/disappeared: sorted lists of ids.
    changed: list of (id, [changed_fields]) sorted by id.
    """
    old_ids = set(old)
    new_ids = set(new)
    changed = []
    for dep_id in sorted(old_ids & new_ids):
        fields = _changed_fields(old[dep_id], new[dep_id])
        if fields:
            changed.append((dep_id, fields))
    return sorted(new_ids - old_ids), sorted(old_ids - new_ids), changed


def render_digest(old_path, new_path, old, new, appeared, disappeared, changed):
    """Render the markdown digest posted to the tracking issue."""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    available_old = sum(1 for r in old.values() if r.get("availability") == "available")
    available_new = sum(1 for r in new.values() if r.get("availability") == "available")

    lines = [
        "## Stealth hub deployment digest",
        "",
        f"- Generated: {now}",
        f"- Old export: `{old_path}` ({len(old)} deployments, {available_old} available)",
        f"- New export: `{new_path}` ({len(new)} deployments, {available_new} available)",
        f"- Appeared: {len(appeared)} | Disappeared: {len(disappeared)} | Identity-changed: {len(changed)}",
        "",
    ]

    def _fmt(dep_id, source):
        row = source.get(dep_id, {})
        model = row.get("provider_model_id") or row.get("model_id") or "?"
        provider = row.get("provider") or "?"
        endpoint = row.get("endpoint") or "?"
        return f"- `{dep_id}` model={model} provider={provider} endpoint={endpoint}"

    if appeared:
        lines.append("### Appeared")
        lines.append("")
        for dep_id in appeared:
            lines.append(_fmt(dep_id, new))
        lines.append("")

    if disappeared:
        lines.append("### Disappeared")
        lines.append("")
        for dep_id in disappeared:
            lines.append(_fmt(dep_id, old))
        lines.append("")

    if changed:
        lines.append("### Identity-changed")
        lines.append("")
        for dep_id, fields in changed:
            parts = []
            for f in fields:
                parts.append(f"{f}: {old[dep_id].get(f)!r} -> {new[dep_id].get(f)!r}")
            lines.append(f"- `{dep_id}` ({'; '.join(parts)})")
        lines.append("")

    if not (appeared or disappeared or changed):
        lines.append("No deployment changes beyond daily quota churn.")
        lines.append("")

    lines.append("Source: task-board #1512 (stealth hub alerts). "
                 "Digest only — no gateway routing changes are made from this.")
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("old", help="previous deployments.json export")
    parser.add_argument("new", help="current deployments.json export")
    parser.add_argument("--out", help="write digest to this file (default: stdout)")
    args = parser.parse_args(argv)

    try:
        old = load_deployments(args.old)
        new = load_deployments(args.new)
    except (OSError, ValueError) as exc:
        print(f"diff-alerts: cannot read exports: {exc}", file=sys.stderr)
        return 1

    appeared, disappeared, changed = diff(old, new)
    digest = render_digest(args.old, args.new, old, new, appeared, disappeared, changed)

    if args.out:
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(digest)
    else:
        sys.stdout.write(digest)

    if appeared or disappeared or changed:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
