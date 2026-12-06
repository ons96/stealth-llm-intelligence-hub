"""Canonical model registry: identity resolution, aliasing and deduplication.

The hard problem: the same underlying model appears as
  `google/gemma-4-31b-it:free`          (OpenRouter)
  `gemma-4-31b-it-free`                 (OpenRouter roster display)
  `google/gemma-4-31b-it`               (canonical slug)
Two *different* models can also share a name across providers, so name equality
alone is never sufficient — we always record the evidence that produced a merge.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Iterable

from . import db, util

MODEL_COLS = (
    "id", "advertised_name", "stealth_codename", "original_model_id",
    "suspected_developer", "confirmed_developer", "model_family", "first_seen",
    "last_seen", "status", "identity_confidence", "identity_score",
    "benchmark_status", "open_weights", "canonical_slug", "notes", "created_at",
    "updated_at",
)

# Fields whose changes are recorded in model_history (requirement 11/12).
TRACKED_FIELDS = ("advertised_name", "status", "identity_confidence", "identity_score",
                  "suspected_developer", "confirmed_developer", "benchmark_status",
                  "open_weights", "canonical_slug", "stealth_codename")


def _slugify(text: str) -> str:
    s = util.norm_key(text)
    return s or "unnamed"


def canonical_id_for(**hints: str) -> str:
    """Build a stable canonical id.

    Preference order: explicit canonical slug, then the full provider id (vendor
    kept), then the name. The vendor qualifier is preserved because two vendors
    can ship a model with the same generic name (both `vendor-a/model` and
    `vendor-b/model` exist in the wild) and those are *not* the same model.

    The id is never derived from the provider hosting it, so a model keeps its
    identity when it moves hosts.
    """
    slug = hints.get("canonical_slug") or ""
    if slug:
        return util.norm_key(slug)
    name = hints.get("provider_model_id") or hints.get("name") or ""
    return util.norm_key(name) or "unnamed"


class Registry:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ------------------------------------------------------------- lookups --
    def alias_index(self) -> dict[str, str]:
        """alias_key -> model_id."""
        idx: dict[str, str] = {}
        for r in db.rows(self.conn, "SELECT alias_key, model_id FROM aliases"):
            idx.setdefault(r["alias_key"], r["model_id"])
        for r in db.rows(self.conn, "SELECT id FROM models"):
            idx.setdefault(util.norm_key(r["id"]), r["id"])
            idx.setdefault(util.model_slug(r["id"]), r["id"])
        return idx

    def find(self, *candidates: str | None, index: dict[str, str] | None = None) -> str | None:
        """Resolve any of the supplied strings to a canonical model id.

        Exact, fully-qualified keys win first. The bare-name (slug) fallback is
        only used for candidates without a vendor prefix, so `vendor-b/model`
        can never be silently merged into `vendor-a/model`.
        """
        idx = index if index is not None else self.alias_index()
        strong: list[str] = []
        weak: list[str] = []
        for c in candidates:
            if not c:
                continue
            strong.append(util.norm_key(c))
            if "/" not in c:
                weak.append(util.model_slug(c))
        for k in strong:
            if k and k in idx:
                return idx[k]
        for k in weak:
            if k and k in idx:
                return idx[k]
        return None

    def get(self, model_id: str) -> dict | None:
        return db.one(self.conn, "SELECT * FROM models WHERE id=?", (model_id,))

    def all_models(self) -> list[dict]:
        return db.rows(self.conn, "SELECT * FROM models ORDER BY id")

    # -------------------------------------------------------------- writes --
    def add_alias(self, model_id: str, alias: str, source_id: str | None = None) -> None:
        if not alias:
            return
        key = util.norm_key(alias)
        key2 = util.model_slug(alias)
        for k in {key, key2} - {""}:
            self.conn.execute(
                "INSERT OR IGNORE INTO aliases(model_id, alias, alias_key, source_id, first_seen) "
                "VALUES(?,?,?,?,?)", (model_id, alias, k, source_id, util.utcnow()))

    def record_change(self, model_id: str, field: str, old, new, source_id: str | None) -> None:
        self.conn.execute(
            "INSERT INTO model_history(model_id, field, old_value, new_value, changed_at, source_id) "
            "VALUES(?,?,?,?,?,?)",
            (model_id, field, None if old is None else str(old),
             None if new is None else str(new), util.utcnow(), source_id))

    def upsert(self, *, source_id: str, advertised_name: str, provider_model_id: str = "",
               canonical_slug: str = "", stealth_codename: str = "",
               suspected_developer: str = "", model_family: str = "",
               open_weights: bool | None = None, extra_aliases: Iterable[str] = (),
               index: dict[str, str] | None = None,
               is_stealth: bool = False) -> tuple[str, bool]:
        """Create or merge a model. Returns (model_id, created).

        Deduplication order: canonical slug -> provider id -> advertised name ->
        stealth codename. A provider-reported `canonical_slug` is the strongest
        available signal, so it wins.
        """
        idx = index if index is not None else self.alias_index()
        mid = self.find(canonical_slug, provider_model_id, advertised_name,
                        stealth_codename, index=idx)
        now = util.utcnow()

        if mid is None:
            if canonical_slug:
                mid = canonical_id_for(canonical_slug=canonical_slug)
            elif stealth_codename:
                mid = "stealth-" + _slugify(stealth_codename)
            else:
                mid = canonical_id_for(provider_model_id=provider_model_id,
                                       name=advertised_name)
            if self.get(mid) is not None:
                # id collision with a different entity: disambiguate
                n = 2
                while self.get(f"{mid}-{n}") is not None:
                    n += 1
                mid = f"{mid}-{n}"

            self.conn.execute(
                "INSERT INTO models(id, advertised_name, stealth_codename, original_model_id,"
                " suspected_developer, model_family, first_seen, last_seen, status,"
                " open_weights, canonical_slug, created_at, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (mid, advertised_name, stealth_codename or None, provider_model_id or None,
                 suspected_developer or None, model_family or None, now, now,
                 "NEW", None if open_weights is None else int(open_weights),
                 canonical_slug or None, now, now))
            for a in {advertised_name, provider_model_id, canonical_slug} | set(extra_aliases):
                self.add_alias(mid, a or "", source_id)
            if idx is not None:
                idx[util.norm_key(mid)] = mid
                idx[util.model_slug(mid)] = mid
                for a in {advertised_name, provider_model_id, canonical_slug}:
                    if a:
                        idx[util.norm_key(a)] = mid
                        idx[util.model_slug(a)] = mid
            return mid, True

        # ---- existing: merge non-destructively, recording every change ----
        row = self.get(mid) or {}
        updates: dict[str, object] = {}

        def propose(field: str, value, *, only_if_empty: bool = True):
            if value in (None, "", 0):
                return
            current = row.get(field)
            if only_if_empty and current not in (None, "", 0):
                return
            if current == value:
                return
            if field in TRACKED_FIELDS and current not in (None, ""):
                self.record_change(mid, field, current, value, source_id)
            updates[field] = value

        propose("advertised_name", advertised_name)
        propose("canonical_slug", canonical_slug)
        propose("stealth_codename", stealth_codename)
        propose("suspected_developer", suspected_developer)
        propose("model_family", model_family)
        propose("original_model_id", provider_model_id)
        if open_weights is not None and row.get("open_weights") is None:
            updates["open_weights"] = int(open_weights)

        # A model seen again is not NEW any more.
        if row.get("status") == "NEW" and (row.get("first_seen") or "") < now:
            updates.setdefault("status", "EXISTING")

        updates["last_seen"] = now
        updates["updated_at"] = now

        sets = ", ".join(f"{k}=?" for k in updates)
        self.conn.execute(f"UPDATE models SET {sets} WHERE id=?",
                          (*updates.values(), mid))

        for a in {advertised_name, provider_model_id, canonical_slug} | set(extra_aliases):
            self.add_alias(mid, a or "", source_id)
        if index is not None:
            for a in {advertised_name, provider_model_id, canonical_slug, mid}:
                if a:
                    index[util.norm_key(a)] = mid
                    if "/" not in a:
                        index.setdefault(util.model_slug(a), mid)
        return mid, False

    def set_fields(self, model_id: str, source_id: str | None = None, **fields) -> None:
        row = self.get(model_id) or {}
        updates = {}
        for k, v in fields.items():
            if k not in MODEL_COLS:
                raise KeyError(f"unknown model column: {k}")
            if row.get(k) != v:
                if k in TRACKED_FIELDS and row.get(k) not in (None, ""):
                    self.record_change(model_id, k, row.get(k), v, source_id)
                updates[k] = v
        if not updates:
            return
        updates["updated_at"] = util.utcnow()
        sets = ", ".join(f"{k}=?" for k in updates)
        self.conn.execute(f"UPDATE models SET {sets} WHERE id=?", (*updates.values(), model_id))

    def merge(self, keep: str, drop: str, source_id: str | None = None) -> dict:
        """Merge `drop` into `keep`, preserving all history and evidence."""
        if keep == drop:
            # Defensive: merging a model into itself would delete it.
            return {"merged": False, "reason": "same model"}
        a, b = self.get(keep), self.get(drop)
        if not a or not b:
            return {"merged": False, "reason": "missing model"}
        moved = {"aliases": 0, "evidence": 0, "deployments": 0, "history": 0}
        for r in db.rows(self.conn, "SELECT alias FROM aliases WHERE model_id=?", (drop,)):
            self.conn.execute("INSERT OR IGNORE INTO aliases(model_id,alias,alias_key,source_id,"
                              "first_seen) VALUES(?,?,?,?,?)",
                              (keep, r["alias"], util.norm_key(r["alias"]), source_id,
                               util.utcnow()))
            moved["aliases"] += 1
        for tbl in ("evidence", "model_history"):
            cur = self.conn.execute(f"UPDATE {tbl} SET model_id=? WHERE model_id=?", (keep, drop))
            moved[tbl] = cur.rowcount
        # deployments have UNIQUE(provider, provider_model_id): re-point or drop dupes
        for r in db.rows(self.conn, "SELECT id, provider, provider_model_id FROM deployments "
                                    "WHERE model_id=?", (drop,)):
            exists = db.one(self.conn, "SELECT id FROM deployments WHERE provider=? AND "
                                       "provider_model_id=? AND model_id=?",
                            (r["provider"], r["provider_model_id"], keep))
            if exists:
                self.conn.execute("DELETE FROM deployments WHERE id=?", (r["id"],))
            else:
                self.conn.execute("UPDATE deployments SET model_id=? WHERE id=?", (keep, r["id"]))
                moved["deployments"] += 1

        # keep the stronger identity claim
        if (b.get("identity_score") or 0) > (a.get("identity_score") or 0):
            self.set_fields(keep, source_id,
                            identity_score=b.get("identity_score"),
                            identity_confidence=b.get("identity_confidence"),
                            confirmed_developer=b.get("confirmed_developer") or a.get("confirmed_developer"))
        for f in ("stealth_codename", "suspected_developer", "model_family", "canonical_slug"):
            if not a.get(f) and b.get(f):
                self.set_fields(keep, source_id, **{f: b.get(f)})
        self.conn.execute("DELETE FROM queue WHERE model_id=?", (drop,))
        self.conn.execute("DELETE FROM models WHERE id=?", (drop,))
        self.record_change(keep, "merged_from", None, drop, source_id)
        return {"merged": True, "into": keep, "from": drop, **moved}
