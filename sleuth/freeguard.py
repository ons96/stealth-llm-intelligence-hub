"""FREE_ONLY protection, budgets, quota ledger and benchmark authorization.

Three independent gates guard every inference request:

  1. Static  — the deployment must be recorded free with price 0/0 and
               config.FREE_ONLY must be on. There is no override.
  2. Budget  — request/token ceilings for the run, plus the provider's daily
               soft cap (default 50% of the published free quota), so a run can
               never exhaust a free tier.
  3. Consent — an explicit per-run authorization token that the operator must
               copy from the preflight plan. Nothing is ever sent automatically.

`assert_free` is the single choke point: the benchmark runner cannot reach a
provider without passing through it.
"""

from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field

from . import config, db, providers, util


class FreeOnlyViolation(RuntimeError):
    """Raised when a request would cost money."""


class BudgetExceeded(RuntimeError):
    """Raised when a run would exceed its request/token ceiling."""


class AuthorizationRequired(RuntimeError):
    """Raised when a run has no valid authorization token."""


@dataclass
class Plan:
    model_id: str
    deployment_id: str
    provider: str
    provider_model_id: str
    suite_id: str
    suite_version: str
    level: int
    n_prompts: int
    est_tokens: int
    max_requests: int
    max_tokens: int
    warnings: list[str] = field(default_factory=list)

    def fingerprint(self) -> str:
        blob = json.dumps({
            "m": self.model_id, "d": self.deployment_id, "s": self.suite_id,
            "v": self.suite_version, "n": self.n_prompts,
            "r": self.max_requests, "t": self.max_tokens,
        }, sort_keys=True)
        return util.sha(blob, 8)

    def as_dict(self) -> dict:
        d = dict(self.__dict__)
        d["token"] = self.fingerprint()
        return d


# --------------------------------------------------------------- gate one ---
def assert_free(conn: sqlite3.Connection, deployment: dict) -> None:
    if not config.FREE_ONLY:
        raise FreeOnlyViolation(
            "FREE_ONLY is disabled by environment. This build refuses to run without it; "
            "unset SLEUTH_FREE_ONLY=0.")
    if int(deployment.get("free") or 0) != 1:
        raise FreeOnlyViolation(
            f"deployment {deployment['id']} is not recorded as free "
            f"(provider={deployment.get('provider')}) — refusing to send a request.")
    for k in ("price_in_per_mtok", "price_out_per_mtok"):
        v = deployment.get(k)
        if v is not None and float(v) > config.MAX_ALLOWED_PRICE_PER_MTOK:
            raise FreeOnlyViolation(
                f"deployment {deployment['id']} has {k}={v} > allowed "
                f"{config.MAX_ALLOWED_PRICE_PER_MTOK} — refusing to spend money.")
    meta = providers.QUOTA_METADATA.get(deployment.get("provider") or "", {})
    if meta.get("endpoint") is None:
        raise FreeOnlyViolation(f"provider '{deployment.get('provider')}' has no callable endpoint.")


def key_for(provider: str) -> str | None:
    env_name = providers.key_env(provider)
    return os.environ.get(env_name) if env_name else None


# --------------------------------------------------------------- gate two ---
def usage_today(conn: sqlite3.Connection, provider: str) -> dict:
    row = db.one(conn, "SELECT COALESCE(SUM(requests),0) AS req, "
                       "COALESCE(SUM(tokens_in),0) AS tin, "
                       "COALESCE(SUM(tokens_out),0) AS tout, "
                       "COALESCE(SUM(CASE WHEN status='ok' THEN 1 ELSE 0 END),0) AS n_ok "
                       "FROM quota_ledger WHERE day=? AND provider=?",
                 (util.today(), provider)) or {}
    return {"requests": row.get("req", 0), "tokens_in": row.get("tin", 0),
            "tokens_out": row.get("tout", 0), "runs_ok": row.get("n_ok", 0)}


def daily_soft_cap(conn: sqlite3.Connection, provider: str) -> int | None:
    """50% of the published free daily quota, by default."""
    meta = providers.QUOTA_METADATA.get(provider, {})
    quota = meta.get("daily_quota")
    if not quota:
        return None
    return max(1, int(quota * config.DEFAULT_SOFT_CAP_FRACTION))


def check_budget(conn: sqlite3.Connection, plan: Plan) -> None:
    if plan.max_requests > config.DEFAULT_MAX_REQUESTS_PER_RUN:
        raise BudgetExceeded(
            f"max_requests {plan.max_requests} exceeds the configured ceiling "
            f"{config.DEFAULT_MAX_REQUESTS_PER_RUN}")
    if plan.max_tokens > config.DEFAULT_MAX_TOKENS_PER_RUN:
        raise BudgetExceeded(
            f"max_tokens {plan.max_tokens} exceeds the configured ceiling "
            f"{config.DEFAULT_MAX_TOKENS_PER_RUN}")
    cap = daily_soft_cap(conn, plan.provider)
    if cap is not None:
        used = usage_today(conn, plan.provider)["requests"]
        if used + plan.n_prompts > cap:
            raise BudgetExceeded(
                f"would exceed the daily soft cap for {plan.provider}: "
                f"used {used} + {plan.n_prompts} planned > cap {cap} "
                f"(soft cap = {config.DEFAULT_SOFT_CAP_FRACTION:.0%} of the published free quota). "
                f"Try again tomorrow or pick another provider.")
        if used + plan.n_prompts > cap * 0.8:
            plan.warnings.append(
                f"{plan.provider}: {used}/{cap} of today's soft-capped quota already used.")


def record(conn: sqlite3.Connection, *, provider: str, model: str, requests: int = 1,
           tokens_in: int = 0, tokens_out: int = 0, latency_ms: float | None = None,
           ttft_ms: float | None = None, status: str = "ok", note: str = "") -> None:
    conn.execute(
        "INSERT INTO quota_ledger(provider, model, ts, day, requests, tokens_in, tokens_out,"
        " latency_ms, ttft_ms, status, note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (provider, model, util.utcnow(), util.today(), requests, tokens_in, tokens_out,
         latency_ms, ttft_ms, status, note))
    conn.commit()


# ------------------------------------------------------------- gate three ---
def require_authorization(plan: Plan, provided: str | None, *, authorized_by: str) -> str:
    """Consent gate. The operator must echo the plan's token."""
    if not provided:
        raise AuthorizationRequired(
            "No authorization supplied. Benchmarks never run implicitly.\n"
            f"Re-run with --confirm {plan.fingerprint()} after reading the plan above.")
    if provided.strip().lower() != plan.fingerprint():
        raise AuthorizationRequired(
            f"Authorization token mismatch: got '{provided}', expected '{plan.fingerprint()}'. "
            "Nothing was sent.")
    return authorized_by


def quota_report(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for prov, meta in providers.QUOTA_METADATA.items():
        used = usage_today(conn, prov)
        cap = daily_soft_cap(conn, prov)
        quota = meta.get("daily_quota")
        out.append({
            "provider": prov,
            "label": meta.get("label", prov),
            "free_verified": meta.get("requires_card") == 0,
            "requires_card": meta.get("requires_card"),
            "published_daily_quota": quota,
            "quota_provenance": meta.get("quota_provenance"),
            "rpm_limit": meta.get("rpm_limit"),
            "soft_cap": cap,
            "requests_used_today": used["requests"],
            "tokens_in_today": used["tokens_in"],
            "tokens_out_today": used["tokens_out"],
            "remaining_today": None if cap is None else max(0, cap - used["requests"]),
            "has_key": bool(key_for(prov)),
            "callable": meta.get("endpoint") is not None,
        })
    return out
