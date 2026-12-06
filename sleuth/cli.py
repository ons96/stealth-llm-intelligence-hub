"""Command-line interface.

    python -m sleuth <command> [...]

Everything is designed to be copy-pasteable from a phone terminal.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import (config, db, discover, export, freeguard, frontier, identity, providers,
               queue as queue_mod, rankings, registry, report, sources, util)
from .bench import runner, suites


def _conn(args) -> sqlite3.Connection:
    config.ensure_dirs()
    conn = db.connect()
    sources.upsert_catalog(conn)
    suites.register(conn)
    return conn


def _p(*a) -> None:
    print(*a)


# --------------------------------------------------------------- commands ---
def cmd_discover(conn, args) -> int:
    _p("Scanning public sources (metadata only — no inference, no quota used).")
    only = args.only.split(",") if args.only else None
    result = discover.scan(conn, only=only, force=args.force, probe=args.probe)
    if getattr(args, "probe", False):
        _p("")
        _p("Identity probes (Hugging Face Hub, max 6):")
        for p in result.get("probe", []):
            _p(f"  {p['status']:<12} {p['model']:<34} probe='{p['probe']}'"
               f"{(' hits=' + str(p['hits'])) if p.get('hits') else ''}")
    _p("")
    for r in result["sources"]:
        if r["status"] == "ok":
            _p(f"  ok    {r['source']:<26} {r['items']:>4} items  "
               f"+{r['new']} new, ~{r['changed']} changed")
        else:
            _p(f"  FAIL  {r['source']:<26} {r.get('note','')}")
    st = result["stats"]
    _p("")
    _p(f"  new models {st['new_models']}, new deployments {st['new_deps']}, "
       f"changed {st['changed_deps']}, removed {st['removed_deps']}, "
       f"evidence {st['evidence']}")
    if not args.no_site:
        info = report.build_site(conn)
        _p(f"  dashboard rebuilt: {info['index']}")
    nxt = queue_mod.next_targets(conn, 5)
    if nxt:
        _p("")
        _p("Top of the testing queue:")
        for t in nxt:
            _p(f"  {t['priority']:>5.0f}  {t['model_id']:<42} {t['status']}")
    return 0


def cmd_site(conn, args) -> int:
    info = report.build_site(conn)
    _p(f"dashboard: {info['index']}  ({info['bytes']:,} bytes)")
    _p(f"data:      {info['data']}")
    _p("counts:    " + ", ".join(f"{k}={v}" for k, v in info["counts"].items()))
    return 0


def cmd_models(conn, args) -> int:
    reg = registry.Registry(conn)
    rows = reg.all_models()
    if args.stealth:
        rows = [m for m in rows if m.get("stealth_codename")]
    if args.status:
        rows = [m for m in rows if (m.get("status") or "") == args.status]
    _p(f"{'id':<44} {'identity':<15} {'status':<24} name")
    for m in rows[: args.limit]:
        _p(f"{m['id']:<44} {(m.get('identity_confidence') or 'UNKNOWN'):<15} "
           f"{(m.get('status') or ''):<24} {m.get('advertised_name') or ''}")
    _p(f"\n{len(rows)} model(s)")
    return 0


def cmd_show(conn, args) -> int:
    reg = registry.Registry(conn)
    mid = reg.find(args.model)
    if not mid:
        _p(f"no model matching {args.model!r}")
        return 1
    m = reg.get(mid) or {}
    _p(f"== {m['advertised_name']}  ({mid})")
    for k in ("stealth_codename", "confirmed_developer", "suspected_developer", "model_family",
              "first_seen", "last_seen", "status", "identity_confidence", "identity_score",
              "benchmark_status", "open_weights", "canonical_slug"):
        _p(f"   {k:<20} {m.get(k)}")
    _p("\n   aliases:")
    for a in db.rows(conn, "SELECT alias, source_id FROM aliases WHERE model_id=? ORDER BY alias",
                     (mid,)):
        _p(f"     - {a['alias']}  ({a['source_id']})")
    _p("\n   deployments:")
    for d in db.rows(conn, "SELECT * FROM deployments WHERE model_id=? ORDER BY provider", (mid,)):
        cost = "free" if d["free"] == 1 else ("paid" if d["free"] == 0 else "?")
        _p(f"     {d['provider']:<14} {d['provider_model_id']:<34} {cost:<5} "
           f"ctx={d['context_limit']} {d['availability']}")
    _p("\n   evidence:")
    for e in identity.evidence_for(conn, mid):
        _p(f"     [{e['weight']:.2f}] {e['kind']}")
        _p(f"            {e['claim']}")
        if e.get("url"):
            _p(f"            {e['url']}")
    _p("\n   recent history:")
    for h in db.rows(conn, "SELECT * FROM model_history WHERE model_id=? "
                           "ORDER BY changed_at DESC LIMIT 12", (mid,)):
        _p(f"     {h['changed_at']}  {h['field']}: {h['old_value']} -> {h['new_value']}")
    return 0


def cmd_queue(conn, args) -> int:
    queue_mod.refresh_queue(conn)
    rows = db.rows(conn, "SELECT * FROM queue ORDER BY priority DESC")
    if args.status:
        rows = [r for r in rows if r["status"] == args.status]
    _p(f"{'prio':>6}  {'status':<26} {'model':<40} reasons")
    for r in rows[: args.limit]:
        _p(f"{r['priority']:>6.0f}  {r['status']:<26} {r['model_id']:<40} "
           f"{', '.join(json.loads(r['reasons'] or '[]'))}")
    _p(f"\n{len(rows)} queued")
    return 0


def cmd_bench(conn, args) -> int:
    if args.action == "plan":
        plan = runner.build_plan(conn, model_id=args.model, deployment_id=args.deployment,
                                 suite_id=args.level, limit=args.limit,
                                 max_requests=args.max_requests, max_tokens=args.max_tokens)
        _p(runner.render_plan(plan))
        return 0

    if args.action == "run":
        plan = runner.build_plan(conn, model_id=args.model, deployment_id=args.deployment,
                                 suite_id=args.level, limit=args.limit,
                                 max_requests=args.max_requests, max_tokens=args.max_tokens)
        _p(runner.render_plan(plan))
        _p("")
        res = runner.execute(conn, plan, confirm=args.confirm, authorized_by="cli",
                             limit=args.limit, progress=_p)
        _p("")
        _p(f"run {res['run_id']}: {res['status']}  "
           f"requests={res.get('requests_used')} tokens={res.get('tokens_used')}")
        return 0 if res["status"] in ("ok", "no_key") else 1

    if args.action == "next":
        return _bench_next(conn, args)
    return 1


def _bench_next(conn, args) -> int:
    """Command B: screen the highest-priority untested models on free APIs."""
    targets = queue_mod.next_targets(conn, args.limit, free_only=True)
    if not targets:
        _p("Nothing to benchmark: the queue has no untested model with a free deployment.")
        return 0

    _p(f"FREE_ONLY benchmark batch — {len(targets)} model(s), suite {args.level}")
    _p(f"Budget: <= {args.max_requests} requests and {args.max_tokens:,} tokens per model, "
       f"across at most {args.limit} model(s).")
    _p("")

    plans = []
    for t in targets:
        try:
            plan = runner.build_plan(conn, model_id=t["model_id"], suite_id=args.level,
                                     limit=args.limit_prompts,
                                     max_requests=args.max_requests, max_tokens=args.max_tokens)
            plans.append(plan)
        except (freeguard.FreeOnlyViolation, freeguard.BudgetExceeded,
                runner.ProviderError) as exc:
            _p(f"  skip {t['model_id']}: {exc}")

    if not plans:
        _p("No runnable plan: every candidate was rejected by a FREE_ONLY gate.")
        return 0

    for plan in plans:
        _p(runner.render_plan(plan))
        _p("")

    keyless = [p for p in plans if not freeguard.key_for(p.provider)]
    if not args.authorize:
        _p("NOT RUN. Nothing was sent.")
        _p("To authorize this batch (spending $0, using free quota only), re-run with:")
        _p(f"  python -m sleuth bench next --level {args.level} --limit {args.limit} "
           f"--max-requests {args.max_requests} --max-tokens {args.max_tokens} --authorize")
        if keyless:
            _p("")
            _p("Missing API keys (a model with no key is recorded as 'no_key', nothing is sent):")
            for prov in dict.fromkeys(p.provider for p in keyless):
                _p(f"  {prov}: ${providers.key_env(prov)}")
        return 0

    _p("Authorization accepted. Sending requests to verified-free deployments only.")
    _p("")
    total_req = 0
    for plan in plans:
        _p(f"--- {plan.model_id} via {plan.provider}")
        res = runner.execute(conn, plan, confirm=plan.fingerprint(), authorized_by="bench-next",
                             limit=args.limit_prompts, progress=_p)
        total_req += res.get("requests_used") or 0
        _p(f"    -> {res['status']}  requests={res.get('requests_used')} "
           f"tokens={res.get('tokens_used')}")
        if res["status"] == "no_key":
            _p(f"    (no key for {plan.provider}; set ${providers.key_env(plan.provider)})")
        _p("")
    report.build_site(conn)
    _p(f"Total requests this batch: {total_req}. Dashboard rebuilt.")
    return 0


def cmd_quota(conn, args) -> int:
    _p(f"{'provider':<34} {'free/day':>9} {'cap':>6} {'used':>6} {'left':>6}  key")
    for r in freeguard.quota_report(conn):
        _p(f"{r['label']:<34} "
           f"{('—' if r['published_daily_quota'] is None else r['published_daily_quota']):>9} "
           f"{('—' if r['soft_cap'] is None else r['soft_cap']):>6} "
           f"{r['requests_used_today']:>6} "
           f"{('—' if r['remaining_today'] is None else r['remaining_today']):>6}  "
           f"{'yes' if r['has_key'] else 'no'}")
    _p("")
    _p(f"FREE_ONLY: {'ENABLED' if config.FREE_ONLY else 'DISABLED (refusing to run)'}; "
       f"soft cap = {config.DEFAULT_SOFT_CAP_FRACTION:.0%} of the published free quota.")
    return 0


def cmd_rank(conn, args) -> int:
    rk = rankings.build(conn)
    for key in (args.board or "all",) if args.board != "all" else (
            "overall", "reasoning", "coding", "agentic", "math", "instruction_following",
            "speed", "efficiency", "free_value"):
        board = rk["boards"].get(key) or []
        _p(f"\n== {key}  (weights: {', '.join(f'{k}={v:.0%}' for k, v in rk['weights'].items())})"
           if key == "overall" else f"\n== {key}")
        if not board:
            _p("   (no measured data)")
            continue
        for i, r in enumerate(board[: args.limit], 1):
            name = next((m["advertised_name"] for m in rk["models"]
                         if m["model_id"] == r["model_id"]), r["model_id"])
            _p(f"   {i:>2}. {r['value']:>8.3f}  [{r['confidence']:<6} n={r['n_results']:<3}] {name}")
    return 0


def cmd_weights(conn, args) -> int:
    if not args.assign:
        cur = db.get_setting(conn, "weights", config.DEFAULT_WEIGHTS)
        _p(json.dumps(cur, indent=2))
        _p("\nSet with: python -m sleuth weights agentic=0.4 reasoning=0.2 coding=0.2 "
           "instruction_following=0.1 math=0.05 context_retrieval=0.05")
        return 0
    cur = dict(db.get_setting(conn, "weights", config.DEFAULT_WEIGHTS))
    for pair in args.assign:
        k, _, v = pair.partition("=")
        if k not in config.DIMENSIONS:
            _p(f"unknown dimension {k}; valid: {', '.join(config.DIMENSIONS)}")
            return 1
        cur[k] = float(v)
    total = sum(cur.values())
    if abs(total - 1.0) > 1e-6:
        _p(f"warning: weights sum to {total:.3f}, not 1.0 (composites normalise anyway)")
    db.set_setting(conn, "weights", cur)
    _p(json.dumps(cur, indent=2))
    report.build_site(conn)
    return 0


def cmd_frontier(conn, args) -> int:
    if args.action == "refresh":
        rep = frontier.refresh(conn, force=args.force)
        for s in rep["sources"]:
            _p(f"  {s['source']:<22} {s['status']}  {s.get('note','')}")
        _p(f"  collected {rep['collected']} published result(s)")
        report.build_site(conn)
        return 0
    if args.action == "import":
        payload = Path(args.file).read_text(encoding="utf-8") if args.file else sys.stdin.read()
        _p(frontier.import_json(conn, payload))
        report.build_site(conn)
        return 0
    for g in frontier.comparisons(conn):
        _p(f"\n== {g['label']} ({g['metric']}) — {g['n']} row(s), kinds: {', '.join(g['kinds_present'])}")
        for r in g["rows"][: args.limit]:
            _p(f"   {r['value']:>8.2f}  [{r['kind']:<11}] {r['model_label']}")
    return 0


def cmd_export(conn, args) -> int:
    info = export.export(conn)
    _p(f"exported to {info['dir']}")
    for k, v in info["counts"].items():
        if v:
            _p(f"  {k:<16} {v}")
    return 0


def cmd_import(conn, args) -> int:
    info = export.import_all(conn, wipe=args.wipe)
    _p(f"imported from {info['dir']}" + (" (after wiping)" if args.wipe else ""))
    for k, v in info["counts"].items():
        if v:
            _p(f"  {k:<16} {v}")
    return 0


def cmd_backup(conn, args) -> int:
    _p(f"backup written: {export.backup(conn)}")
    return 0


def cmd_validate(conn, args) -> int:
    problems: list[str] = []
    problems += [f"suite: {p}" for p in suites.validate()]

    dup = db.rows(conn, "SELECT provider, provider_model_id, COUNT(*) c FROM deployments "
                        "GROUP BY provider, provider_model_id HAVING c > 1")
    problems += [f"duplicate deployment {d['provider']}/{d['provider_model_id']}" for d in dup]

    bad_free = db.rows(conn, "SELECT id, price_in_per_mtok, price_out_per_mtok FROM deployments "
                             "WHERE free=1 AND (COALESCE(price_in_per_mtok,0) > 0 "
                             "OR COALESCE(price_out_per_mtok,0) > 0)")
    problems += [f"deployment {b['id']} marked free but priced {b['price_in_per_mtok']}/"
                 f"{b['price_out_per_mtok']}" for b in bad_free]

    orphans = db.rows(conn, "SELECT d.id FROM deployments d LEFT JOIN models m ON m.id=d.model_id "
                            "WHERE m.id IS NULL")
    problems += [f"orphan deployment {o['id']}" for o in orphans]

    no_ev = db.rows(conn, "SELECT id, identity_confidence FROM models WHERE "
                          "identity_confidence IN ('CONFIRMED','HIGH CONFIDENCE') AND id NOT IN "
                          "(SELECT model_id FROM evidence)")
    problems += [f"{n['id']} claims {n['identity_confidence']} with no evidence rows" for n in no_ev]

    unresolved = db.rows(conn, "SELECT model_id, kind, url FROM evidence WHERE "
                               "kind IN ('OFFICIAL_ANNOUNCEMENT','PROVIDER_CANONICAL_ID',"
                               "'THIRD_PARTY_RECONSTRUCTION') AND (url IS NULL OR url='')")
    problems += [f"evidence {e['kind']} for {e['model_id']} has no URL" for e in unresolved]

    if problems:
        _p(f"{len(problems)} problem(s):")
        for p in problems[:60]:
            _p(f"  - {p}")
        return 1
    _p("validate: ok — schema, dedup, free-only invariants and source attribution all consistent")
    return 0


def cmd_selftest(conn, args) -> int:
    from . import selftest
    return selftest.run(conn, verbose=True)


def cmd_serve(conn, args) -> int:
    from .server import serve
    return serve(args.port, args.host)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sleuth",
                                description="Stealth LLM Intelligence Hub — free-only research engine")
    ap.add_argument("--db", help="path to the SQLite index")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("discover", help="scan public sources (no inference)")
    d.add_argument("--only", help="comma-separated source ids")
    d.add_argument("--force", action="store_true", help="ignore the HTTP cache")
    d.add_argument("--no-site", action="store_true", help="skip dashboard rebuild")
    d.add_argument("--probe", action="store_true",
                   help="also run the opt-in Hugging Face identity probe (max 6 lookups)")
    d.set_defaults(fn=cmd_discover)

    s = sub.add_parser("site", help="rebuild the static dashboard")
    s.set_defaults(fn=cmd_site)

    m = sub.add_parser("models", help="list models")
    m.add_argument("--stealth", action="store_true")
    m.add_argument("--status")
    m.add_argument("--limit", type=int, default=60)
    m.set_defaults(fn=cmd_models)

    sh = sub.add_parser("show", help="full detail for one model")
    sh.add_argument("model")
    sh.set_defaults(fn=cmd_show)

    q = sub.add_parser("queue", help="show the testing queue")
    q.add_argument("--status")
    q.add_argument("--limit", type=int, default=40)
    q.set_defaults(fn=cmd_queue)

    b = sub.add_parser("bench", help="benchmark (requires explicit authorization)")
    b.add_argument("action", choices=["plan", "run", "next"])
    b.add_argument("--model")
    b.add_argument("--deployment")
    b.add_argument("--level", default="l1", choices=["l1", "l2", "l3"])
    b.add_argument("--limit", type=int, default=2, help="how many models to screen")
    b.add_argument("--limit-prompts", type=int, default=None,
                   help="cap prompts per model (useful for a 2-prompt smoke test)")
    b.add_argument("--max-requests", type=int, default=10)
    b.add_argument("--max-tokens", type=int, default=12000)
    b.add_argument("--confirm")
    b.add_argument("--authorize", action="store_true",
                   help="explicit authorization for this batch")
    b.set_defaults(fn=cmd_bench)

    qt = sub.add_parser("quota", help="free quota usage")
    qt.set_defaults(fn=cmd_quota)

    r = sub.add_parser("rank", help="rankings")
    r.add_argument("--board")
    r.add_argument("--limit", type=int, default=12)
    r.set_defaults(fn=cmd_rank)

    w = sub.add_parser("weights", help="show or set ranking weights")
    w.add_argument("assign", nargs="*")
    w.set_defaults(fn=cmd_weights)

    f = sub.add_parser("frontier", help="frontier reference data")
    f.add_argument("action", nargs="?", default="list", choices=["list", "refresh", "import"])
    f.add_argument("--file")
    f.add_argument("--force", action="store_true")
    f.add_argument("--limit", type=int, default=15)
    f.set_defaults(fn=cmd_frontier)

    e = sub.add_parser("export", help="write the JSON export")
    e.set_defaults(fn=cmd_export)
    i = sub.add_parser("import", help="restore from the JSON export")
    i.add_argument("--wipe", action="store_true")
    i.set_defaults(fn=cmd_import)
    bk = sub.add_parser("backup", help="tar.gz snapshot")
    bk.set_defaults(fn=cmd_backup)

    v = sub.add_parser("validate", help="data-quality and invariant checks")
    v.set_defaults(fn=cmd_validate)
    st = sub.add_parser("selftest", help="run the built-in test suite")
    st.set_defaults(fn=cmd_selftest)

    sv = sub.add_parser("serve", help="serve the dashboard locally")
    sv.add_argument("--port", type=int, default=3000)
    sv.add_argument("--host", default="0.0.0.0")
    sv.set_defaults(fn=cmd_serve)

    args = ap.parse_args(argv)
    if args.db:
        config.DB_PATH = Path(args.db)
    conn = _conn(args)
    try:
        return args.fn(conn, args)
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
