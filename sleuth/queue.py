"""Persistent testing queue with explainable priorities.

Every model carries exactly one status. Priority is a sum of documented,
auditable reasons so the dashboard can justify each ordering instead of showing
an opaque number.
"""

from __future__ import annotations

import json
import sqlite3

from . import db, util

STATUSES = ("NEW", "EXISTING", "NEEDS_IDENTITY_RESEARCH", "NEEDS_BENCHMARK",
            "PARTIALLY_TESTED", "TESTED", "STALE", "UNAVAILABLE")

# Reason -> points. Higher = test sooner.
REASON_POINTS = {
    "stealth_model": 30,
    "unidentified_identity": 12,
    "free_api_available": 22,
    "newly_discovered": 15,
    "no_benchmark": 16,
    "partial_benchmark": 8,
    "benchmark_stale": 12,
    "deployment_changed": 10,
    "may_disappear_soon": 18,
    "coding_capable": 6,
    "already_tested_recently": -45,
    "no_api_access": -25,
    "paid_only": -40,
}


def touch_queue(conn: sqlite3.Connection, model_id: str, obs: dict, *, new: bool) -> None:
    """Record that this model was just observed (used for change/staleness)."""
    prev = db.one(conn, "SELECT * FROM queue WHERE model_id=?", (model_id,))
    reasons: list[str] = []
    if new:
        reasons.append("newly_discovered")
    if obs.get("stealth_hint"):
        reasons.append("stealth_model")
    notes = (obs.get("notes") or "").lower()
    if "expire" in notes or "limited time" in notes or "temporary" in notes:
        reasons.append("may_disappear_soon")
    if prev:
        old = json.loads(prev["reasons"] or "[]")
        merged = sorted(set(old) | set(reasons))
        conn.execute("UPDATE queue SET reasons=?, updated_at=? WHERE model_id=?",
                     (json.dumps(merged), util.utcnow(), model_id))
    else:
        conn.execute("INSERT OR IGNORE INTO queue(model_id, status, priority, reasons, attempts,"
                     " updated_at) VALUES(?,?,?,?,?,?)",
                     (model_id, "NEW", 0.0, json.dumps(sorted(set(reasons))), 0, util.utcnow()))
    conn.commit()


def _latest_suite_versions(conn: sqlite3.Connection) -> dict[str, str]:
    out: dict[str, str] = {}
    for r in db.rows(conn, "SELECT id, version FROM bench_suites"):
        out[r["id"]] = r["version"]
    return out


def refresh_queue(conn: sqlite3.Connection) -> list[dict]:
    """Recompute status + priority for every model."""
    now = util.utcnow()
    models = db.rows(conn, "SELECT * FROM models")
    results_by_model: dict[str, list[dict]] = {}
    for r in db.rows(conn, "SELECT model_id, suite_id, suite_version, executed_at, level "
                           "FROM bench_results ORDER BY executed_at DESC"):
        results_by_model.setdefault(r["model_id"], []).append(r)

    out = []
    for m in models:
        mid = m["id"]
        deps = db.rows(conn, "SELECT * FROM deployments WHERE model_id=?", (mid,))
        avail = [d for d in deps if d["availability"] == "available"]
        free_avail = [d for d in avail if d["free"] == 1]
        res = results_by_model.get(mid, [])
        q = db.one(conn, "SELECT * FROM queue WHERE model_id=?", (mid,)) or {}
        reasons = set(json.loads(q.get("reasons") or "[]"))

        if (m.get("identity_confidence") or "UNKNOWN") == "UNKNOWN" and m.get("stealth_codename"):
            reasons.add("unidentified_identity")
        if m.get("stealth_codename") or mid.startswith("stealth-"):
            reasons.add("stealth_model")
        if free_avail:
            reasons.add("free_api_available")
        else:
            reasons.discard("free_api_available")
            reasons.add("no_api_access")
        if avail and all(d["free"] == 0 for d in avail):
            reasons.add("paid_only")
        else:
            reasons.discard("paid_only")
        if any(d["supports_tools"] == 1 for d in free_avail):
            reasons.add("coding_capable")

        # benchmarking state
        if not res:
            reasons.add("no_benchmark")
            reasons.discard("partial_benchmark")
            reasons.discard("already_tested_recently")
            bench_status = "UNTESTED"
        else:
            levels = {r["level"] for r in res}
            dimensions = {r["suite_id"] for r in res}
            if len(levels) >= 2 or len(dimensions) >= 2:
                bench_status = "TESTED"
            else:
                bench_status = "PARTIALLY_TESTED"
            newest = max((r["executed_at"] or "") for r in res)
            age_days = _age_days(newest, now)
            if age_days is not None and age_days <= 14:
                reasons.add("already_tested_recently")
                reasons.discard("benchmark_stale")
            elif age_days is not None and age_days > 45:
                reasons.add("benchmark_stale")
                reasons.discard("already_tested_recently")
            if bench_status == "PARTIALLY_TESTED":
                reasons.add("partial_benchmark")
            else:
                reasons.discard("partial_benchmark")
            reasons.discard("no_benchmark")

        # status
        if not avail:
            status = "UNAVAILABLE"
        elif bench_status == "TESTED" and "already_tested_recently" in reasons:
            status = "TESTED"
        elif bench_status == "TESTED":
            status = "STALE"
        elif bench_status == "PARTIALLY_TESTED":
            status = "PARTIALLY_TESTED"
        elif (m.get("identity_confidence") or "UNKNOWN") in ("UNKNOWN", "PROBABLE") and \
                (m.get("stealth_codename") or reasons & {"stealth_model", "unidentified_identity"}):
            status = "NEEDS_IDENTITY_RESEARCH"
        else:
            status = "NEEDS_BENCHMARK"

        priority = float(sum(REASON_POINTS.get(r, 0) for r in reasons))
        conn.execute(
            "INSERT INTO queue(model_id,status,priority,reasons,attempts,updated_at)"
            " VALUES(?,?,?,?,COALESCE(?,0),?)"
            " ON CONFLICT(model_id) DO UPDATE SET status=excluded.status,"
            " priority=excluded.priority, reasons=excluded.reasons, updated_at=excluded.updated_at",
            (mid, status, priority, json.dumps(sorted(reasons)), q.get("attempts"), now))
        conn.execute("UPDATE models SET status=?, benchmark_status=? WHERE id=?",
                     (status, bench_status, mid))
        out.append({"model_id": mid, "status": status, "priority": priority,
                    "benchmark_status": bench_status, "reasons": sorted(reasons)})
    conn.commit()
    return out


def _age_days(ts: str, now: str) -> float | None:
    from datetime import datetime
    try:
        a = datetime.strptime(ts.replace("Z", ""), "%Y-%m-%dT%H:%M:%S")
        b = datetime.strptime(now.replace("Z", ""), "%Y-%m-%dT%H:%M:%S")
        return (b - a).total_seconds() / 86400.0
    except (ValueError, AttributeError):
        return None


def next_targets(conn: sqlite3.Connection, limit: int = 5, *,
                 free_only: bool = True, exclude_tested: bool = True) -> list[dict]:
    """Highest-priority queue entries that can actually be benchmarked."""
    q = db.rows(conn, "SELECT * FROM queue ORDER BY priority DESC, model_id")
    out = []
    for row in q:
        mid = row["model_id"]
        deps = db.rows(conn, "SELECT * FROM deployments WHERE model_id=? AND availability='available'",
                       (mid,))
        if free_only:
            deps = [d for d in deps if d["free"] == 1]
        if not deps:
            continue
        if exclude_tested and row["status"] in ("TESTED",):
            continue
        row["deployments"] = deps
        row["model"] = db.one(conn, "SELECT * FROM models WHERE id=?", (mid,))
        out.append(row)
        if len(out) >= limit:
            break
    return out
