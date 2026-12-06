"""Discovery engine: scan sources, apply observations, detect change.

Guarantees:
  * No inference requests. This module only ever performs plain HTTP GETs for
    catalogue/metadata pages.
  * Existing rows are updated, never replaced: every meaningful field change is
    written to `model_history`.
  * A deployment that disappears is marked `removed` and kept.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable

from . import adapters, db, identity, registry, sources, util
from .queue import refresh_queue, touch_queue

PROVIDER_LABEL = {
    "opencode_zen": "OpenCode Zen",
    "openrouter": "OpenRouter",
    "nous_portal": "Nous Portal",
    "nvidia_nim": "NVIDIA NIM",
    "groq": "Groq",
    "huggingface": "Hugging Face",
    "kilo": "Kilo",
}


def _dep_id(provider: str, pid: str) -> str:
    return "dep_" + util.sha(f"{provider}|{pid}", 16)


class Workbench:
    """State shared across a single scan for efficiency and dedup."""

    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self.reg = registry.Registry(conn)
        self.index = self.reg.alias_index()
        self.stats = {"new_models": 0, "new_deps": 0, "changed_deps": 0,
                      "removed_deps": 0, "evidence": 0, "obs": 0}
        self.seen_deps: set[str] = set()
        self.seen_models: set[str] = set()

    # ------------------------------------------------------------ apply ----
    def apply(self, o: dict) -> str | None:
        pid = (o.get("provider_model_id") or "").strip()
        prov = (o.get("provider") or "unknown").strip()
        if not pid:
            return None
        self.stats["obs"] += 1

        change = o.get("change")
        if change == "removed" and not o.get("advertised_name", "").startswith("@"):
            # roster said it left: mark the deployment unavailable, keep history
            did = _dep_id(prov, pid)
            row = db.one(self.conn, "SELECT * FROM deployments WHERE id=?", (did,))
            if row and row["availability"] != "removed":
                self.conn.execute("UPDATE deployments SET availability='removed', last_seen=? "
                                  "WHERE id=?", (util.utcnow(), did))
                self.stats["removed_deps"] += 1
            return row["model_id"] if row else None

        is_bench_entity = prov in ("benchmark",)
        cb = o.get("stealth_codename") or ""
        model_id, created = self.reg.upsert(
            source_id=o.get("source_id") or "",
            advertised_name=o.get("advertised_name") or pid,
            provider_model_id=pid,
            canonical_slug=o.get("canonical_slug") or "",
            stealth_codename=cb if cb and cb.lower().replace(" ", "-") != util.norm_key(pid) else "",
            suspected_developer=o.get("developer") or "",
            model_family=o.get("family") or "",
            open_weights=o.get("open_weights"),
            extra_aliases=[a for a in (o.get("advertised_name"), pid) if a],
            index=self.index,
        )
        if created:
            self.stats["new_models"] += 1
        self.seen_models.add(model_id)

        # ---- evidence -----------------------------------------------------
        for ev in o.get("evidence") or []:
            try:
                identity.add_evidence(self.conn, model_id, kind=ev["kind"], claim=ev["claim"],
                                      source_id=o.get("source_id"),
                                      url=ev.get("url"),
                                      detail=__import__("json").dumps(ev.get("detail") or {}))
                self.stats["evidence"] += 1
            except ValueError:
                pass

        # A provider canonical mapping is evidence about **that alias**, and it
        # may point at a *different* canonical model (e.g. two free aliases of
        # the same upstream model). Merge them rather than duplicating.
        canon = o.get("canonical_slug") or ""
        if canon and not is_bench_entity:
            other = self.reg.find(canon, index=self.index)
            if other and other != model_id and not cb:
                self.reg.merge(other, model_id, source_id=o.get("source_id"))
                model_id = other
                self.index = self.reg.alias_index()

        if is_bench_entity:
            return model_id

        # ---- deployment ---------------------------------------------------
        did = _dep_id(prov, pid)
        existing = db.one(self.conn, "SELECT * FROM deployments WHERE id=?", (did,))
        now = util.utcnow()
        free = 1 if o.get("free") else (0 if o.get("free") is False else None)

        from .providers import QUOTA_METADATA
        meta = QUOTA_METADATA.get(prov, {})
        vals = {
            "model_id": model_id, "provider": prov, "provider_model_id": pid,
            "endpoint": o.get("endpoint") or meta.get("endpoint"),
            "availability": "available",
            "free": free,
            "requires_card": o.get("requires_card") if o.get("requires_card") is not None
            else meta.get("requires_card"),
            "daily_quota": o.get("daily_quota") or meta.get("daily_quota"),
            "rpm_limit": meta.get("rpm_limit"),
            "tpm_limit": None,
            "context_limit": o.get("context"), "output_limit": o.get("output"),
            "supports_tools": None if o.get("tools") is None else int(bool(o["tools"])),
            "supports_streaming": None if o.get("streaming") is None else int(bool(o["streaming"])),
            "exposes_usage": None if o.get("usage") is None else int(bool(o["usage"])),
            "privacy": o.get("privacy"),
            "price_in_per_mtok": o.get("price_in"), "price_out_per_mtok": o.get("price_out"),
            "free_evidence": o.get("free_evidence"),
            "source_id": o.get("source_id"),
            "last_seen": now, "last_verified": now,
            "raw_json": __import__("json").dumps(o.get("raw")) if o.get("raw") else None,
        }
        if existing is None:
            cols = ", ".join(vals)
            ph = ", ".join("?" for _ in vals)
            self.conn.execute(f"INSERT INTO deployments(id, first_seen, {cols}) "
                              f"VALUES(?, ?, {ph})", (did, now, *vals.values()))
            self.stats["new_deps"] += 1
        else:
            changed = {k: v for k, v in vals.items()
                       if v is not None and existing.get(k) != v and k != "raw_json"}
            if changed:
                for k, v in changed.items():
                    if k in ("free", "context_limit", "output_limit", "price_in_per_mtok",
                             "price_out_per_mtok", "availability"):
                        self.reg.record_change(model_id, f"deployment.{prov}.{k}",
                                               existing.get(k), v, o.get("source_id"))
                changed["raw_json"] = vals["raw_json"]
                changed["last_seen"] = now
                changed["last_verified"] = now
                sets = ", ".join(f"{k}=?" for k in changed)
                self.conn.execute(f"UPDATE deployments SET {sets} WHERE id=?",
                                  (*changed.values(), did))
                self.stats["changed_deps"] += 1
            else:
                self.conn.execute("UPDATE deployments SET last_seen=?, last_verified=?, "
                                  "availability='available' WHERE id=?", (now, now, did))

        self.seen_deps.add(did)
        touch_queue(self.conn, model_id, o, new=created)
        return model_id

    # ----------------------------------------------------------- finish ----
    def finalize(self) -> dict:
        # Note: each scan covers one source, so a deployment missing from *this*
        # source is not evidence of removal. Only an explicit removal signal
        # (e.g. a roster "Removed:" event) flips availability.
        identity.recompute_all(self.conn)
        refresh_queue(self.conn)
        self.conn.commit()
        return self.stats


def probe_identities(conn: sqlite3.Connection, *, limit: int = 6,
                     force: bool = False) -> list[dict]:
    """Level-0 identity probe against the Hugging Face Hub.

    For the highest-priority unidentified models, ask whether a repository
    matching the codename exists. A hit is recorded as weak evidence
    (weight 0.20) linked to the *probed* model, so it can never create a
    duplicate model or masquerade as proof.

    Deliberately capped and opt-in: the daily scheduled scan does not do this.
    """
    from urllib.parse import quote

    reg = registry.Registry(conn)
    candidates = db.rows(conn, """
        SELECT m.id, m.advertised_name, m.stealth_codename, q.priority
        FROM models m LEFT JOIN queue q ON q.model_id = m.id
        WHERE m.identity_confidence IN ('UNKNOWN','PROBABLE')
          AND (m.stealth_codename IS NOT NULL OR m.id LIKE 'stealth-%')
        ORDER BY COALESCE(q.priority,0) DESC, m.id
        LIMIT ?""", (limit,))

    report: list[dict] = []
    for c in candidates:
        probe = (c.get("stealth_codename") or c.get("advertised_name") or c["id"])
        slug = util.model_slug(probe) or util.norm_key(probe)
        if not slug:
            continue
        url = (f"https://huggingface.co/api/models?search={quote(slug)}"
               f"&limit=5&sort=downloads&direction=-1")
        res = util.fetch(url, force=force)
        if not res.ok:
            report.append({"model": c["id"], "probe": slug, "status": "unreachable",
                           "note": res.error})
            continue
        try:
            items = adapters.huggingface(res.text, {"probe": slug})
        except ValueError as exc:
            report.append({"model": c["id"], "probe": slug, "status": "parse_error",
                           "note": str(exc)})
            continue

        repo_ids = [o["provider_model_id"] for o in items]
        for o in items:
            reg.add_alias(c["id"], o["provider_model_id"], "huggingface_models")

        # Many matching repositories are ONE signal, not many. They are also
        # ambiguous: a codename can be reused by unrelated community uploads.
        # Record a single, aggregate, low-weight clue and let a human judge it.
        if not repo_ids:
            report.append({"model": c["id"], "probe": slug, "status": "no_match"})
            continue
        if len(repo_ids) > 3:
            report.append({"model": c["id"], "probe": slug, "status": "ambiguous",
                           "repos": repo_ids[:4]})
            continue
        identity.add_evidence(
            conn, c["id"], kind="HUB_EXISTENCE_PROBE",
            claim=(f"{len(repo_ids)} Hub repositor{'y' if len(repo_ids) == 1 else 'ies'} "
                   f"match codename '{slug}': {', '.join(repo_ids[:3])}"),
            source_id="huggingface_models",
            url=f"https://huggingface.co/{repo_ids[0]}",
            detail=__import__("json").dumps({"repos": repo_ids,
                                             "developer": repo_ids[0].split("/")[0]
                                             if "/" in repo_ids[0] else ""})
        )
        report.append({"model": c["id"], "probe": slug, "status": "hit",
                       "repos": repo_ids})

    identity.recompute_all(conn)
    conn.commit()
    return report


def scan(conn: sqlite3.Connection, *, only: Iterable[str] | None = None,
         force: bool = False, probe: bool = False) -> dict:
    """Run every enabled adapter (or the named subset)."""
    sources.upsert_catalog(conn)
    src_rows = {r["id"]: r for r in db.rows(conn, "SELECT * FROM sources")}
    wb = Workbench(conn)
    report: list[dict] = []

    targets = [s for s in sources.SOURCES if s.get("adapter")]
    if only:
        wanted = set(only)
        targets = [s for s in targets if s["id"] in wanted]

    for s in targets:
        sid, adapter_name = s["id"], s["adapter"]
        fn = adapters.ADAPTERS.get(adapter_name)
        started = util.utcnow()
        cur = conn.execute(
            "INSERT INTO scan_runs(source_id, started_at, status) VALUES(?,?,?)",
            (sid, started, "running"))
        run_id = cur.lastrowid
        conn.commit()

        if fn is None:
            conn.execute("UPDATE scan_runs SET finished_at=?, status=?, note=? WHERE id=?",
                         (util.utcnow(), "skipped", "no adapter", run_id))
            continue

        url = s["url"]
        ctx: dict = {"source_id": sid}
        try:
            res = util.fetch(url, force=force)
            if not res.ok:
                raise RuntimeError(res.error or f"HTTP {res.status}")
            items = fn(res.text, ctx)

            # extra per-repo GitHub queries
            if sid == "github_api":
                for owner, repo in sources.GITHUB_REPOS:
                    rr = util.fetch(f"https://api.github.com/repos/{owner}/{repo}/releases?per_page=3",
                                    force=force)
                    if rr.ok:
                        items.extend(fn(rr.text, {"repo": f"{owner}/{repo}"}))
            if sid == "huggingface_models":
                items = []

            new = changed = 0
            for o in items:
                o.setdefault("source_id", sid)
                before = dict(wb.stats)
                wb.apply(o)
                if wb.stats["new_deps"] > before["new_deps"]:
                    new += 1
                if wb.stats["changed_deps"] > before["changed_deps"]:
                    changed += 1
            conn.execute(
                "UPDATE scan_runs SET finished_at=?, status=?, items_found=?, items_new=?, "
                "items_changed=? WHERE id=?",
                (util.utcnow(), "ok", len(items), new, changed, run_id))
            conn.execute("UPDATE sources SET last_attempt=?, last_success=?, status='ok', "
                         "items_seen=? WHERE id=?", (util.utcnow(), util.utcnow(), len(items), sid))
            report.append({"source": sid, "status": "ok", "items": len(items),
                           "new": new, "changed": changed})
        except Exception as exc:  # noqa: BLE001 - a single source must not kill the scan
            msg = f"{type(exc).__name__}: {exc}"[:300]
            conn.execute("UPDATE scan_runs SET finished_at=?, status=?, note=? WHERE id=?",
                         (util.utcnow(), "error", msg, run_id))
            conn.execute("UPDATE sources SET last_attempt=?, status='error' WHERE id=?",
                         (util.utcnow(), sid))
            report.append({"source": sid, "status": "error", "note": msg})
        conn.commit()

    stats = wb.finalize()
    probe_report = probe_identities(conn, force=force) if probe else []
    return {"stats": stats, "sources": report, "probe": probe_report}
