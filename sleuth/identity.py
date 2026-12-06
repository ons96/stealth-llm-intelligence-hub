"""Identity evidence and confidence scoring.

Principle (requirement 10 & Part 9): behavioural or benchmark similarity is
never proof. Evidence is graded by *kind*, combined assuming independence, and
the resulting class is deliberately conservative.

Combination: score = 1 - \u03a0(1 - w_i)  over independent evidence items.
Weights are capped so that no single weak signal can reach "PROBABLE" alone.
"""

from __future__ import annotations

import sqlite3
from typing import Iterable

from . import db, util

# kind -> (weight, human label, counts_toward_confirmation)
#
# A weight of 0.0 means the row is stored as a factual observation but is
# EXCLUDED from identity scoring entirely. "This model is free on provider X" is
# availability evidence, not evidence about which model it is — counting it
# would inflate every free model's identity confidence.
EVIDENCE_KINDS: dict[str, tuple[float, str, bool]] = {
    "OFFICIAL_ANNOUNCEMENT":   (1.00, "Official developer or provider announcement", True),
    "PROVIDER_CANONICAL_ID":   (0.90, "Provider publishes a canonical mapping", True),
    "MODEL_CARD_RELEASE":      (0.80, "Official model card / release notes", True),
    "THIRD_PARTY_RECONSTRUCTION": (0.55, "Independent reconstruction (investigative source)", False),
    "TELEMETRY_ROUTING_MERGE": (0.50, "Provider merged usage/telemetry between models", False),
    "BENCHMARK_FINGERPRINT":   (0.25, "Benchmark profile similarity", False),
    "HUB_EXISTENCE_PROBE":     (0.20, "A model repository matching the codename exists", False),
    "STYLISTIC_SIMILARITY":    (0.15, "Response style / formatting similarity", False),
    "COMMUNITY_CLAIM":         (0.10, "Community or social-media claim", False),
    "CIRCUMSTANTIAL_TIMING":   (0.10, "Timing coincidence with a launch", False),
    "FREE_TIER_CORROBORATION": (0.00, "Free-tier listing (availability, not identity)", False),
    "EXISTENCE":               (0.00, "Model is listed in a catalogue", False),
}

# Kinds recorded for the record but never used to infer identity.
NON_IDENTITY_KINDS = {k for k, v in EVIDENCE_KINDS.items() if v[0] <= 0.0}

# Kinds strong enough, on their own, to be called authoritative.
AUTHORITATIVE = {"OFFICIAL_ANNOUNCEMENT", "MODEL_CARD_RELEASE"}

THRESHOLDS = ((0.90, "CONFIRMED"), (0.65, "HIGH CONFIDENCE"), (0.35, "PROBABLE"))


def classify(score: float, kinds: Iterable[str]) -> str:
    """Map a combined score to an identity class.

    CONFIRMED additionally requires authoritative evidence, or a provider
    canonical mapping cross-checked by an independent source. A lone provider
    mapping (the provider could be wrong, or might be a marketing alias) caps
    at HIGH CONFIDENCE.
    """
    kinds = set(kinds)
    for threshold, label in THRESHOLDS:
        if score >= threshold:
            if label == "CONFIRMED":
                has_auth = bool(kinds & AUTHORITATIVE)
                corroborated = ("PROVIDER_CANONICAL_ID" in kinds and
                                len(kinds - {"PROVIDER_CANONICAL_ID", "COMMUNITY_CLAIM",
                                             "CIRCUMSTANTIAL_TIMING"}) >= 1)
                if has_auth or corroborated:
                    return "CONFIRMED"
                return "HIGH CONFIDENCE"
            return label
    return "UNKNOWN"


def combine(weights: Iterable[float]) -> float:
    prod = 1.0
    for w in weights:
        prod *= (1.0 - max(0.0, min(1.0, w)))
    return round(1.0 - prod, 4)


def add_evidence(conn: sqlite3.Connection, model_id: str, *, kind: str, claim: str,
                 source_id: str | None = None, url: str | None = None,
                 detail: str | None = None, observed_at: str | None = None) -> str:
    """Record one evidence item. Idempotent on (model, kind, claim)."""
    if kind not in EVIDENCE_KINDS:
        raise ValueError(f"unknown evidence kind: {kind}")
    weight = EVIDENCE_KINDS[kind][0]
    existing = db.one(conn, "SELECT id FROM evidence WHERE model_id=? AND kind=? AND claim=?",
                      (model_id, kind, claim))
    if existing:
        return existing["id"]
    eid = "ev_" + util.sha(f"{model_id}|{kind}|{claim}", 16)
    conn.execute(
        "INSERT INTO evidence(id, model_id, kind, claim, detail, source_id, url, weight,"
        " confidence, observed_at, status) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (eid, model_id, kind, claim, detail, source_id, url, weight,
         EVIDENCE_KINDS[kind][1], observed_at or util.utcnow(), "active"))
    return eid


def evidence_for(conn: sqlite3.Connection, model_id: str) -> list[dict]:
    return db.rows(conn, "SELECT * FROM evidence WHERE model_id=? AND status='active' "
                         "ORDER BY weight DESC, observed_at DESC", (model_id,))


def score_model(conn: sqlite3.Connection, model_id: str) -> dict:
    """Recompute identity score/class for a model and persist it."""
    from .registry import Registry

    all_ev = evidence_for(conn, model_id)
    # Only identity-bearing evidence participates in scoring. Availability facts
    # are retained in the database but must never move the identity score.
    ev = [e for e in all_ev if (e["weight"] or 0) > 0 or e["kind"] not in NON_IDENTITY_KINDS]
    weights = [e["weight"] for e in ev if (e["weight"] or 0) > 0]
    score = combine(weights) if weights else 0.0

    # Resolve the claimed identity from the strongest evidence that names one.
    claimed_dev = None
    claimed_model = None
    for e in ev:
        if e["kind"] in AUTHORITATIVE | {"PROVIDER_CANONICAL_ID",
                                         "THIRD_PARTY_RECONSTRUCTION"}:
            payload = {}
            try:
                import json
                payload = json.loads(e["detail"] or "{}")
            except ValueError:
                payload = {}
            claimed_dev = claimed_dev or payload.get("developer")
            claimed_model = claimed_model or payload.get("model")
            if claimed_dev:
                break

    klass = classify(score, [e["kind"] for e in ev if (e["weight"] or 0) > 0])
    reg = Registry(conn)
    fields: dict[str, object] = {
        "identity_score": score,
        "identity_confidence": klass,
    }
    if claimed_dev and klass in ("CONFIRMED", "HIGH CONFIDENCE"):
        fields["confirmed_developer"] = claimed_dev
    elif claimed_dev and klass == "PROBABLE":
        fields["suspected_developer"] = claimed_dev
    if claimed_model:
        row = reg.get(model_id) or {}
        if klass in ("CONFIRMED", "HIGH CONFIDENCE") and row.get("confirmed_developer"):
            fields["advertised_name"] = row.get("advertised_name") or claimed_model
    reg.set_fields(model_id, None, **fields)
    return {"model_id": model_id, "score": score, "class": klass,
            "n_evidence": len(all_ev), "n_identity_evidence": len(weights),
            "claimed_developer": claimed_dev, "claimed_model": claimed_model}


def recompute_all(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for r in db.rows(conn, "SELECT id FROM models ORDER BY id"):
        out.append(score_model(conn, r["id"]))
    conn.commit()
    return out
