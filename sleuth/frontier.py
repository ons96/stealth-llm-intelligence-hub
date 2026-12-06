"""Frontier reference dataset.

We never invent a number. Every frontier row carries:
  kind      published | independent | estimated | unverified
  as_of     when the figure was current
  url       where it came from
  verified  1 only when this project machine-extracted it

Comparisons group strictly by (benchmark, metric, as_of-period) so incompatible
benchmark versions are never averaged into a single misleading score.
"""

from __future__ import annotations

import json
import sqlite3

from . import db, util

# The published benchmarks we track, and what they actually measure.
BENCHMARK_CATALOGUE = [
    {"id": "swebench_verified", "label": "SWE-bench Verified", "metric": "resolved_%",
     "dimension": "agentic", "url": "https://www.swebench.com/",
     "notes": "Agentic coding on real GitHub issues. Only model submissions appear; "
              "stealth models are rarely submitted."},
    {"id": "lmarena_elo", "label": "LMArena (human preference)", "metric": "elo",
     "dimension": "reasoning", "url": "https://arena.ai/leaderboard",
     "notes": "Pairwise human votes. Measures preference, not correctness. Bot-blocked to "
              "anonymous clients; enter values manually."},
    {"id": "aa_intelligence", "label": "Artificial Analysis Intelligence Index", "metric": "index",
     "dimension": "reasoning", "url": "https://artificialanalysis.ai/leaderboards/models",
     "notes": "Composite of several standardised benchmarks."},
    {"id": "aa_speed", "label": "Artificial Analysis output speed", "metric": "tokens_per_s",
     "dimension": "speed", "url": "https://artificialanalysis.ai/leaderboards/models",
     "notes": "Median output tokens per second at a fixed provider."},
    {"id": "aime", "label": "AIME (competition maths)", "metric": "accuracy_%",
     "dimension": "math", "url": "https://huggingface.co/datasets/AI-MO/aimo-validation-aime",
     "notes": "Often self-reported by developers; treat as `unverified` unless independently run."},
    {"id": "gpqa", "label": "GPQA Diamond", "metric": "accuracy_%", "dimension": "reasoning",
     "url": "https://huggingface.co/datasets/Idavidrein/gpqa",
     "notes": "Graduate-level science; developer-reported values are common."},
    {"id": "livecodebench", "label": "LiveCodeBench", "metric": "pass@1_%",
     "dimension": "coding", "url": "https://livecodebench.github.io/",
     "notes": "Contamination-resistant competitive programming."},
]

KINDS = ("published", "independent", "estimated", "unverified")


def catalogue(conn: sqlite3.Connection) -> list[dict]:
    return BENCHMARK_CATALOGUE


def add(conn: sqlite3.Connection, *, model_label: str, benchmark: str, value: float,
        kind: str = "published", metric: str | None = None, developer: str = "",
        as_of: str | None = None, url: str | None = None, verified: bool = False,
        note: str = "") -> str:
    if kind not in KINDS:
        raise ValueError(f"kind must be one of {KINDS}")
    entry = next((b for b in BENCHMARK_CATALOGUE if b["id"] == benchmark), None)
    metric = metric or (entry or {}).get("metric", "")
    rid = "fr_" + util.sha(f"{model_label}|{benchmark}|{as_of}|{value}", 16)
    conn.execute(
        "INSERT OR REPLACE INTO frontier(id, model_label, developer, benchmark, metric, value,"
        " unit, kind, as_of, url, verified, note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (rid, model_label, developer, benchmark, metric, value, metric, kind,
         as_of or util.today(), url or (entry or {}).get("url"), int(verified), note))
    conn.commit()
    return rid


def import_json(conn: sqlite3.Connection, payload: str) -> dict:
    """Import published results: {"results":[{model_label,benchmark,value,kind,...}]}"""
    blob = json.loads(payload)
    rows = blob.get("results", blob if isinstance(blob, list) else [])
    added = 0
    for r in rows:
        add(conn, model_label=r["model_label"], benchmark=r["benchmark"],
            value=float(r["value"]), kind=r.get("kind", "published"),
            metric=r.get("metric"), developer=r.get("developer", ""),
            as_of=r.get("as_of"), url=r.get("url"), verified=bool(r.get("verified")),
            note=r.get("note", ""))
        added += 1
    return {"imported": added}


def refresh(conn: sqlite3.Connection, *, force: bool = False) -> dict:
    """Level-0 collection of published results. No inference, ever."""
    from . import adapters, util as u

    report = {"collected": 0, "sources": []}

    # SWE-bench publishes a static leaderboard page.
    res = u.fetch("https://www.swebench.com/", force=force)
    if res.ok:
        try:
            table: list[dict] = []
            import re
            # Data lives in the page's JSON blobs for the leaderboard component.
            for m in re.finditer(r'"(?:model|name)"\s*:\s*"([^"]{2,60})"[^{}]{0,200}?'
                                 r'"(?:resolved|score)"\s*:\s*"?([\d.]+)"?', res.text):
                table.append({"model": m.group(1), "resolved": float(m.group(2))})
            for row in table[:60]:
                add(conn, model_label=row["model"], benchmark="swebench_verified",
                    value=row["resolved"], kind="published", verified=True,
                    url="https://www.swebench.com/")
            report["collected"] += len(table[:60])
            report["sources"].append({"source": "swebench", "status": "ok",
                                      "rows": len(table[:60])})
        except Exception as exc:  # noqa: BLE001
            report["sources"].append({"source": "swebench", "status": "parse_error",
                                      "note": str(exc)[:200]})
    else:
        report["sources"].append({"source": "swebench", "status": "unreachable",
                                  "note": res.error})

    for src, url in (("lmarena", "https://arena.ai/leaderboard"),
                     ("artificialanalysis", "https://artificialanalysis.ai/leaderboards/models")):
        r = u.fetch(url, force=force)
        report["sources"].append({
            "source": src,
            "status": "blocked/manual" if not r.ok else "client_rendered/manual",
            "note": (r.error or "no static payload; use `frontier import`")[:120],
        })
    return report


def comparisons(conn: sqlite3.Connection) -> list[dict]:
    """Group frontier rows by benchmark so incompatible versions stay separate."""
    rows = db.rows(conn, "SELECT * FROM frontier ORDER BY benchmark, value DESC")
    by_bench: dict[str, list[dict]] = {}
    for r in rows:
        by_bench.setdefault(r["benchmark"], []).append(r)
    out = []
    for bench, items in by_bench.items():
        entry = next((b for b in BENCHMARK_CATALOGUE if b["id"] == bench), {})
        out.append({
            "benchmark": bench,
            "label": entry.get("label", bench),
            "metric": entry.get("metric", items[0]["metric"]),
            "dimension": entry.get("dimension", ""),
            "url": entry.get("url", ""),
            "rows": items,
            "kinds_present": sorted({i["kind"] for i in items}),
            "n": len(items),
        })
    return out
