"""Rankings, confidence and the FREE VALUE score.

Two rules shape everything here:
  * A model with 5 screening prompts is never presented with the same confidence
    as one with 30 prompts across three tiers (requirement Part 14).
  * Measured and published results are reported separately and never blended
    into one number.

FREE VALUE answers a different question from "best model": how much capability
do you get per unit of free quota? It is a documented weighted formula, not a
black box, and every input is visible in the dashboard.
"""

from __future__ import annotations

import json
import math
import sqlite3
from statistics import mean

from . import config, db, util

GRADE_POINTS = {"CONFIRMED": 1.0, "HIGH CONFIDENCE": 0.8, "PROBABLE": 0.5, "UNKNOWN": 0.2}


def _wilson(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% Wilson interval for a pass rate — honest error bars for small n."""
    if total == 0:
        return (0.0, 1.0)
    p = passed / total
    denom = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denom
    margin = (z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total))) / denom
    return (max(0.0, centre - margin), min(1.0, centre + margin))


def measured(conn: sqlite3.Connection) -> dict[str, dict]:
    """Per-model measured statistics from stored benchmark results."""
    out: dict[str, dict] = {}
    rows = db.rows(conn, "SELECT * FROM bench_results ORDER BY executed_at DESC")
    for mid in {r["model_id"] for r in rows}:
        mine = [r for r in rows if r["model_id"] == mid]
        # keep the newest result per (suite_version, prompt_id)
        latest: dict[tuple[str, str], dict] = {}
        for r in mine:
            latest.setdefault((r["suite_version"], r["prompt_id"]), r)
        current = list(latest.values())

        dims: dict[str, list[float]] = {}
        for r in current:
            dims.setdefault(r["dimension"], []).append(float(r["score"] or 0))
        dim_scores = {d: round(mean(v), 4) for d, v in dims.items()}

        passed = sum(1 for r in current if r["passed"])
        total = len(current)
        lo, hi = _wilson(passed, total)
        tin = sum(r["tokens_in"] or 0 for r in current)
        tout = sum(r["tokens_out"] or 0 for r in current)
        lat = [r["latency_ms"] for r in current if r["latency_ms"]]
        levels = sorted({r["level"] for r in current})
        versions = sorted({r["suite_version"] for r in current})

        out[mid] = {
            "model_id": mid,
            "dimensions": dim_scores,
            "n_results": total,
            "n_passed": passed,
            "pass_rate": round(passed / total, 4) if total else 0.0,
            "ci95": [round(lo, 3), round(hi, 3)],
            "levels": levels,
            "suite_versions": versions,
            "tokens_in": tin, "tokens_out": tout,
            "median_latency_ms": round(sorted(lat)[len(lat) // 2], 1) if lat else None,
            "tokens_per_s": round(mean([(r["tokens_out"] or 0) / (r["latency_ms"] / 1000.0)
                                        for r in current if r["latency_ms"] and r["tokens_out"]]), 1)
                             if any(r["latency_ms"] and r["tokens_out"] for r in current) else None,
            "last_executed": max((r["executed_at"] or "") for r in current) if current else None,
        }
    return out


def confidence_label(stats: dict) -> str:
    n, levels = stats["n_results"], stats["levels"]
    if n >= 20 and len(levels) >= 2:
        return "high"
    if n >= 8:
        return "medium"
    if n >= 1:
        return "low"
    return "none"


def composite(dimensions: dict[str, float], weights: dict[str, float]) -> tuple[float, float]:
    """Weighted composite over present dimensions + coverage fraction."""
    present = {d: w for d, w in weights.items() if d in dimensions and w > 0}
    if not present:
        return 0.0, 0.0
    total_w = sum(present.values())
    score = sum(dimensions[d] * w for d, w in present.items()) / total_w
    coverage = total_w / sum(weights.values()) if sum(weights.values()) else 0.0
    return round(score, 4), round(coverage, 3)


def _norm(value: float | None, lo: float, hi: float, default: float = 0.4) -> float:
    if value is None:
        return default
    if hi <= lo:
        return default
    return max(0.0, min(1.0, (value - lo) / (hi - lo)))


def free_value(conn: sqlite3.Connection, mid: str, stats: dict | None,
               deployments: list[dict]) -> dict:
    """Capability delivered per unit of scarce free quota.

    free_value = 100 * (0.50*capability + 0.15*quota + 0.15*reliability
                        + 0.10*speed + 0.10*efficiency)

    capability  composite benchmark score (0..1)
    quota       generous free headroom (0..1); unknown quotas score 0.4, never 1.0
    reliability pass rate (Wilson lower bound, so small n cannot inflate it)
    speed       normalised output tokens/second
    efficiency  passes achieved per 1k output tokens, normalised
    """
    weights = db.get_setting(conn, "weights", config.DEFAULT_WEIGHTS) or config.DEFAULT_WEIGHTS
    stats = stats or {"dimensions": {}, "pass_rate": 0.0, "ci95": [0, 0], "n_results": 0,
                      "tokens_out": 0, "n_passed": 0, "tokens_per_s": None}
    cap, coverage = composite(stats.get("dimensions", {}), weights)
    free_deps = [d for d in deployments if d["free"] == 1 and d["availability"] == "available"]
    quotas = [d["daily_quota"] for d in free_deps if d.get("daily_quota")]
    quota = _norm(max(quotas) if quotas else None, 20, 1000, default=0.4)
    reliability = stats.get("ci95", [0, 0])[0] if stats.get("n_results") else 0.0
    speed = _norm(stats.get("tokens_per_s"), 5, 150, default=0.4)
    if stats.get("tokens_out"):
        per_1k = stats["n_passed"] / max(1e-9, stats["tokens_out"] / 1000.0)
        efficiency = _norm(per_1k, 0.5, 20, default=0.4)
    else:
        efficiency = 0.0
    score = 100 * (0.50 * cap + 0.15 * quota + 0.15 * reliability
                   + 0.10 * speed + 0.10 * efficiency)
    return {
        "score": round(score, 2),
        "components": {"capability": round(cap, 3), "coverage": coverage,
                       "quota": round(quota, 3), "reliability": round(reliability, 3),
                       "speed": round(speed, 3), "efficiency": round(efficiency, 3)},
        "free_deployments": len(free_deps),
        "known_daily_quota": max(quotas) if quotas else None,
        "weights_used": weights,
    }


def build(conn: sqlite3.Connection) -> dict:
    weights = db.get_setting(conn, "weights", config.DEFAULT_WEIGHTS) or config.DEFAULT_WEIGHTS
    stats = measured(conn)
    models = db.rows(conn, "SELECT * FROM models")
    rows = []
    for m in models:
        mid = m["id"]
        deps = db.rows(conn, "SELECT * FROM deployments WHERE model_id=?", (mid,))
        s = stats.get(mid)
        cap, coverage = composite(s["dimensions"], weights) if s else (0.0, 0.0)
        rows.append({
            "model_id": mid,
            "advertised_name": m.get("advertised_name") or mid,
            "stealth_codename": m.get("stealth_codename"),
            "developer": m.get("confirmed_developer") or m.get("suspected_developer") or "",
            "identity_confidence": m.get("identity_confidence") or "UNKNOWN",
            "status": m.get("status"),
            "benchmarked": bool(s),
            "composite": cap,
            "coverage": coverage,
            "confidence": confidence_label(s) if s else "none",
            "n_results": s["n_results"] if s else 0,
            "pass_rate": s["pass_rate"] if s else 0.0,
            "ci95": s["ci95"] if s else [0.0, 0.0],
            "dimensions": s["dimensions"] if s else {},
            "tokens_per_s": s["tokens_per_s"] if s else None,
            "median_latency_ms": s["median_latency_ms"] if s else None,
            "last_executed": s["last_executed"] if s else None,
            "free_deployments": sum(1 for d in deps if d["free"] == 1 and
                                    d["availability"] == "available"),
            "free_value": free_value(conn, mid, s, deps),
        })

    measured_rows = [r for r in rows if r["benchmarked"]]
    boards: dict[str, list] = {}

    def board(key, getter, require_benchmarked=True):
        pool = measured_rows if require_benchmarked else rows
        ranked = [r for r in pool if getter(r) is not None]
        ranked.sort(key=lambda r: getter(r), reverse=True)
        boards[key] = [{"model_id": r["model_id"], "value": round(getter(r), 4),
                        "confidence": r["confidence"], "n_results": r["n_results"]}
                       for r in ranked]

    board("overall", lambda r: r["composite"])
    for dim in ("reasoning", "math", "coding", "debugging", "instruction_following",
                "structured_output", "context_retrieval", "tool_calling", "agentic"):
        board(dim, lambda r, d=dim: r["dimensions"].get(d))
    board("speed", lambda r: r["tokens_per_s"])
    # FREE VALUE and efficiency are capability-per-quota metrics: they are
    # meaningless without a measurement, so unmeasured models are excluded
    # rather than ranked by their default components.
    board("free_value", lambda r: r["free_value"]["score"] if r["benchmarked"] else None)

    # efficiency properly: passes per 1k output tokens
    eff = []
    for r in measured_rows:
        s = stats[r["model_id"]]
        if s["tokens_out"]:
            eff.append({"model_id": r["model_id"],
                        "value": round(s["n_passed"] / (s["tokens_out"] / 1000.0), 3),
                        "confidence": r["confidence"], "n_results": r["n_results"]})
    eff.sort(key=lambda x: x["value"], reverse=True)
    boards["efficiency"] = eff

    return {"models": rows, "boards": boards, "weights": weights,
            "generated_at": util.utcnow()}
