"""Export / import / backup.

The committed JSON in data/export is the durable source of truth: it is
human-readable, diffable in git, and restores the SQLite index exactly.
"""

from __future__ import annotations

import json
import sqlite3
import tarfile
from pathlib import Path

from . import config, db, util

META = {
    "format": "stealth-llm-intelligence-hub/export",
    "version": 1,
    "hub_version": "1.0.0",
}


def export(conn: sqlite3.Connection, out_dir: Path | None = None) -> dict:
    out = out_dir or config.EXPORT_DIR
    out.mkdir(parents=True, exist_ok=True)
    written = {}
    # The deployments.raw_json column holds the full upstream payload. It is kept
    # in the SQLite index for provenance but excluded from the export: it is
    # re-fetchable from the source and would multiply daily commit size several
    # times over.
    SKIP_COLUMNS = {"deployments": {"raw_json"}}
    for table in db.TABLES_EXPORTED:
        skip = SKIP_COLUMNS.get(table, set())
        cols = [c["name"] for c in conn.execute(f"PRAGMA table_info({table})")
                if c["name"] not in skip]
        rows = db.rows(conn, f"SELECT {', '.join(cols)} FROM {table}")
        if table == "settings":
            rows = [{"key": r["key"], "value": json.loads(r["value"])
                     if isinstance(r["value"], str) and r["value"][:1] in "[{\"" else r["value"]}
                    for r in rows]
        (out / f"{table}.json").write_text(
            json.dumps(rows, indent=1, ensure_ascii=False, sort_keys=True), encoding="utf-8")
        written[table] = len(rows)

    meta = dict(META, exported_at=util.utcnow(), counts=written,
                free_only=config.FREE_ONLY, tables=list(db.TABLES_EXPORTED))
    (out / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return {"dir": str(out), "counts": written}


def import_all(conn: sqlite3.Connection, in_dir: Path | None = None,
               *, wipe: bool = False) -> dict:
    src = in_dir or config.EXPORT_DIR
    if not src.exists() or not (src / "meta.json").exists():
        # A fresh clone (or the first CI run) has no export yet. That is normal:
        # the index is then built from the network by discover.
        return {"dir": str(src), "counts": {}, "note": "no export found; starting empty"}
    if wipe:
        db.reset(conn)
    counts = {}
    for table in db.TABLES_EXPORTED:
        p = src / f"{table}.json"
        if not p.exists():
            continue
        rows = json.loads(p.read_text(encoding="utf-8"))
        if not rows:
            counts[table] = 0
            continue
        if table == "settings":
            for r in rows:
                conn.execute("INSERT INTO settings(key,value) VALUES(?,?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             (r["key"], json.dumps(r["value"])))
            counts[table] = len(rows)
            continue
        cols = list(rows[0].keys())
        ph = ", ".join("?" for _ in cols)
        collist = ", ".join(cols)
        for r in rows:
            conn.execute(f"INSERT OR REPLACE INTO {table} ({collist}) VALUES ({ph})",
                         tuple(r.get(c) for c in cols))
        counts[table] = len(rows)
    conn.commit()
    return {"dir": str(src), "counts": counts}


def backup(conn: sqlite3.Connection, path: Path | None = None) -> str:
    """Single-file backup: JSON export plus the SQLite file, tarred."""
    config.ensure_dirs()
    tmp = config.DATA_DIR / "_backup_stage"
    tmp.mkdir(parents=True, exist_ok=True)
    export(conn, tmp)
    target = path or (config.DATA_DIR / f"backup-{util.today()}.tar.gz")
    with tarfile.open(target, "w:gz") as tar:
        for f in tmp.glob("*.json"):
            tar.add(f, arcname=f.name)
    for f in tmp.glob("*.json"):
        f.unlink()
    tmp.rmdir()
    return str(target)
