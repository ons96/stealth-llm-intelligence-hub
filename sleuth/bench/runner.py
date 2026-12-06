"""Benchmark runner.

Flow (never implicit):

    preflight  -> prints the plan, estimate and authorization token
    run --confirm <token> -> executes, enforcing every FREE_ONLY gate

A run without a valid token raises before any socket is opened.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from typing import Callable

from .. import config, db, freeguard, providers, util
from . import graders, suites

# Rough per-prompt token estimate used only for the preflight display.
EST_PROMPT_TOKENS = 380
EST_OUTPUT_TOKENS = 320


class ProviderError(RuntimeError):
    pass


def _estimate(prompts: list[dict]) -> int:
    return sum(EST_PROMPT_TOKENS + min(p["max_tokens"], EST_OUTPUT_TOKENS) for p in prompts)


def build_plan(conn: sqlite3.Connection, *, model_id: str, deployment_id: str | None = None,
               suite_id: str = "l1", limit: int | None = None,
               max_requests: int | None = None, max_tokens: int | None = None) -> freeguard.Plan:
    """Construct a plan without touching the network."""
    deps = db.rows(conn, "SELECT * FROM deployments WHERE model_id=? AND availability='available'",
                   (model_id,))
    if deployment_id:
        deps = [d for d in deps if d["id"] == deployment_id]
    if not deps:
        raise ProviderError(f"no available deployment for model {model_id}")
    free_deps = [d for d in deps if d["free"] == 1]
    if not free_deps:
        raise freeguard.FreeOnlyViolation(
            f"model {model_id} has no free deployment recorded; this project never benchmarks "
            f"paid deployments.")
    dep = free_deps[0]
    freeguard.assert_free(conn, dep)

    plist = suites.prompts(suite_id, limit)
    est = _estimate(plist)
    plan = freeguard.Plan(
        model_id=model_id, deployment_id=dep["id"], provider=dep["provider"],
        provider_model_id=dep["provider_model_id"], suite_id=suite_id,
        suite_version=suites.VERSION, level=suites.SUITES[suite_id]["level"],
        n_prompts=len(plist), est_tokens=est,
        max_requests=max_requests if max_requests is not None else len(plist),
        max_tokens=max_tokens if max_tokens is not None else max(est * 2, 4000),
    )
    if not freeguard.key_for(dep["provider"]):
        plan.warnings.append(
            f"no API key in ${providers.key_env(dep['provider'])} — the run will be recorded as "
            f"'no_key' and send nothing.")
    cap = freeguard.daily_soft_cap(conn, dep["provider"])
    if cap is None:
        plan.warnings.append(
            f"{dep['provider']} publishes no hard daily quota; using conservative ceilings.")
    freeguard.check_budget(conn, plan)
    return plan


# ------------------------------------------------------------------ client --
def chat_completion(provider: str, model: str, prompt: str, *, max_tokens: int,
                    temperature: float = 0.0, timeout: int = 90) -> dict:
    """One OpenAI-compatible chat completion. Caller must have passed assert_free."""
    endpoint = providers.endpoint(provider)
    key = freeguard.key_for(provider)
    if not endpoint:
        raise ProviderError(f"provider {provider} has no callable endpoint")
    if not key:
        raise ProviderError(f"missing ${providers.key_env(provider)}")

    body = json.dumps({
        "model": model,
        "messages": [{"role": "system", "content": suites.SYSTEM},
                     {"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }).encode()

    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {key}",
               "User-Agent": config.USER_AGENT}
    if provider == "openrouter":
        headers["HTTP-Referer"] = "https://github.com/ons96/stealth-llm-intelligence-hub"
        headers["X-Title"] = "stealth-llm-intelligence-hub"

    req = urllib.request.Request(f"{endpoint.rstrip('/')}/chat/completions", data=body,
                                 headers=headers, method="POST")
    started = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        elapsed = (time.time() - started) * 1000
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        raise ProviderError(f"HTTP {exc.code}: {detail}") from exc
    except Exception as exc:  # noqa: BLE001
        raise ProviderError(f"{type(exc).__name__}: {exc}") from exc

    try:
        text = payload["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise ProviderError(f"unexpected response shape: {exc}") from exc
    usage = payload.get("usage") or {}
    return {"text": text, "latency_ms": elapsed,
            "tokens_in": int(usage.get("prompt_tokens") or 0),
            "tokens_out": int(usage.get("completion_tokens") or 0)}


# --------------------------------------------------------------------- run --
def execute(conn: sqlite3.Connection, plan: freeguard.Plan, *, confirm: str | None,
            authorized_by: str = "cli", limit: int | None = None,
            progress: Callable[[str], None] | None = None) -> dict:
    """Run a plan. Requires the exact authorization token."""
    freeguard.require_authorization(plan, confirm, authorized_by=authorized_by)

    dep = db.one(conn, "SELECT * FROM deployments WHERE id=?", (plan.deployment_id,))
    if not dep:
        raise ProviderError("deployment vanished")
    freeguard.assert_free(conn, dep)          # re-checked immediately before traffic

    key = freeguard.key_for(dep["provider"])
    plist = suites.prompts(plan.suite_id, limit or plan.n_prompts)
    suites.register(conn)

    run_id = "run_" + util.sha(f"{plan.model_id}{plan.suite_id}{util.utcnow()}", 16)
    conn.execute(
        "INSERT INTO bench_runs(id, started_at, suite_id, model_id, deployment_id, authorized_by,"
        " plan_sha, budget_requests, budget_tokens, status) VALUES(?,?,?,?,?,?,?,?,?,?)",
        (run_id, util.utcnow(), plan.suite_id, plan.model_id, dep["id"], authorized_by,
         plan.fingerprint(), plan.max_requests, plan.max_tokens, "running"))
    conn.commit()

    used_req = used_tok = 0
    status = "ok"
    note = ""

    if not key:
        conn.execute("UPDATE bench_runs SET finished_at=?, status=?, note=? WHERE id=?",
                     (util.utcnow(), "no_key", f"${providers.key_env(dep['provider'])} not set",
                      run_id))
        conn.commit()
        return {"run_id": run_id, "status": "no_key", "results": [],
                "note": "no API key present; nothing was sent"}

    results = []
    for p in plist:
        if used_req >= plan.max_requests:
            status, note = "budget_stopped", f"request budget {plan.max_requests} reached"
            break
        if used_tok >= plan.max_tokens:
            status, note = "budget_stopped", f"token budget {plan.max_tokens} reached"
            break
        try:
            resp = chat_completion(dep["provider"], dep["provider_model_id"], p["prompt"],
                                  max_tokens=p["max_tokens"])
        except ProviderError as exc:
            freeguard.record(conn, provider=dep["provider"], model=dep["provider_model_id"],
                             status="error", note=str(exc)[:200])
            used_req += 1
            if progress:
                progress(f"  ! {p['id']}: {exc}")
            if "HTTP 401" in str(exc) or "403" in str(exc):
                status, note = "auth_error", str(exc)[:200]
                break
            continue

        score, passed, why = graders.grade(p["grader"], resp["text"], p["spec"])
        rid = "res_" + util.sha(f"{run_id}{p['id']}", 16)
        conn.execute(
            "INSERT INTO bench_results(id, run_id, model_id, deployment_id, provider, suite_id,"
            " suite_version, level, prompt_id, dimension, score, max_score, grader, passed,"
            " output_sha, output_excerpt, latency_ms, ttft_ms, tokens_in, tokens_out,"
            " executed_at, raw_meta) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (rid, run_id, plan.model_id, dep["id"], dep["provider"], plan.suite_id,
             suites.VERSION, p["level"], p["id"], p["dimension"], score, 1.0, p["grader"],
             int(passed), util.sha(resp["text"], 32), resp["text"][:400], resp["latency_ms"],
             None, resp["tokens_in"], resp["tokens_out"], util.utcnow(),
             json.dumps({"why": why})))
        freeguard.record(conn, provider=dep["provider"], model=dep["provider_model_id"],
                         tokens_in=resp["tokens_in"], tokens_out=resp["tokens_out"],
                         latency_ms=resp["latency_ms"], status="ok")
        used_req += 1
        used_tok += resp["tokens_in"] + resp["tokens_out"]
        results.append({"prompt_id": p["id"], "dimension": p["dimension"], "score": score,
                        "passed": passed, "why": why})
        if progress:
            progress(f"  {'PASS' if passed else 'FAIL'} {p['id']:<22} {why[:80]}")

    conn.execute("UPDATE bench_runs SET finished_at=?, requests_used=?, tokens_used=?,"
                 " status=?, note=? WHERE id=?",
                 (util.utcnow(), used_req, used_tok, status, note, run_id))
    conn.execute("UPDATE queue SET attempts=COALESCE(attempts,0)+1 WHERE model_id=?",
                 (plan.model_id,))
    conn.commit()

    from ..queue import refresh_queue
    refresh_queue(conn)
    return {"run_id": run_id, "status": status, "results": results,
            "requests_used": used_req, "tokens_used": used_tok, "note": note}


def render_plan(plan: freeguard.Plan) -> str:
    lines = [
        "=" * 66,
        "BENCHMARK PLAN — nothing has been sent yet",
        "=" * 66,
        f"  model          {plan.model_id}",
        f"  deployment     {plan.deployment_id}  ({plan.provider} / {plan.provider_model_id})",
        f"  suite          {plan.suite_id} v{plan.suite_version} (level {plan.level})",
        f"  prompts        {plan.n_prompts}",
        f"  max requests   {plan.max_requests}",
        f"  max tokens     {plan.max_tokens:,}",
        f"  est. tokens    ~{plan.est_tokens:,}",
        f"  cost           $0.00 (FREE_ONLY enforced; paid deployments are rejected)",
    ]
    for w in plan.warnings:
        lines.append(f"  ! {w}")
    lines += ["-" * 66,
              f"  To authorize this exact plan, re-run with:  --confirm {plan.fingerprint()}",
              "=" * 66]
    return "\n".join(lines)
