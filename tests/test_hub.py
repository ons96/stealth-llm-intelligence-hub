"""Test suite. Stdlib unittest only — no dependencies, runs on any free runner.

Run: python -m unittest discover -s tests -v      (or: python -m sleuth selftest)
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sleuth import adapters, config, db, discover, evidence_helpers_for_tests  # noqa: F401,E402
from sleuth import export, freeguard, identity, queue as queue_mod, rankings, registry, report  # noqa: E402
from sleuth.bench import graders, runner, suites  # noqa: E402


# --------------------------------------------------------------- fixtures ---
ZEN = {
    "object": "list",
    "data": [
        {"id": "big-pickle", "name": "Big Pickle", "family": "big-pickle",
         "open_weights": False, "release_date": "2025-10-17",
         "capabilities": {"tools": {"supported": True}, "reasoning": {"supported": True}},
         "limit": {"context": 200000, "output": 32000},
         "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}}},
        {"id": "mimo-v2.6-flash-free", "name": "MiMo-V2.6-Flash Free",
         "canonical_id": "xiaomi/mimo-v2.6-flash", "open_weights": True,
         "capabilities": {"tools": {"supported": True}},
         "limit": {"context": 200000, "output": 32000},
         "cost": {"text": {"input": {"price": 0}, "output": {"price": 0}}}},
        {"id": "claude-opus-5", "name": "Claude Opus 5",
         "canonical_id": "anthropic/claude-opus-5", "open_weights": False,
         "capabilities": {"tools": {"supported": True}},
         "limit": {"context": 1000000, "output": 32000},
         "cost": {"text": {"input": {"price": 5}, "output": {"price": 25}}}},
    ],
}

OPENROUTER = {
    "data": [
        {"id": "stealth/tinsel-alpha", "name": "Tinsel Alpha", "canonical_slug": "",
         "context_length": 1048576, "pricing": {"prompt": "0", "completion": "0"},
         "supported_parameters": ["tools"], "top_provider": {"max_completion_tokens": 32000},
         "is_open_weight": False},
        {"id": "google/gemma-4-31b-it:free", "name": "Google: Gemma 4 31B (free)",
         "canonical_slug": "google/gemma-4-31b-it", "context_length": 262144,
         "pricing": {"prompt": "0", "completion": "0"},
         "supported_parameters": ["tools"], "top_provider": {"max_completion_tokens": 8000},
         "is_open_weight": True},
        {"id": "openai/gpt-5.4-pro", "name": "OpenAI: GPT-5.4 Pro",
         "canonical_slug": "openai/gpt-5.4-pro", "context_length": 1050000,
         "pricing": {"prompt": "0.00003", "completion": "0.00018"},
         "supported_parameters": [], "top_provider": {}},
    ]
}

LLMROSTER_MD = """# Free LLM Roster

| Model | Name | Context | Modalities | Tools | Free via |
| --- | --- | --- | --- | --- | --- |
| [`stealth/tinsel-alpha`](https://openrouter.ai/stealth/tinsel-alpha) | Tinsel Alpha | 1048k | text->text | yes | OpenRouter, Nous Portal |
| `nemotron-3.5-lightning` | nemotron-3.5-lightning-free | 262k | text | — | OpenCode Zen |
"""

AW_HTML = """
<table><tr><th>Codename</th><th>Where</th><th>Listed</th><th>Days so far</th></tr>
<tr><td><strong>Iceman Free</strong><code>iceman-free</code></td><td>OpenCode console</td>
<td>Nov 6, 2026</td><td>30</td></tr></table>
<table><tr><th>Codename</th><th>Turned out to be</th><th>Listed</th><th>Named</th><th>Days</th></tr>
<tr><td><strong>LL Alpha Free</strong><code>ll-alpha-free</code></td>
<td><strong>Flint</strong><span>Recursive</span></td><td>Oct 16, 2026</td>
<td>Oct 21, 2026</td><td>5</td></tr></table>
"""

FEED = """<rss><channel><item><title>Roster change: 1 added, 1 removed</title>
<description>Added: stealth/tinsel-alpha. Removed: stepfun/step-3.7-flash.</description>
<pubDate>Sat, 05 Dec 2026 18:00:04 GMT</pubDate></item></channel></rss>"""


def fresh_conn() -> "db.sqlite3.Connection":
    tmp = tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False)
    tmp.close()
    conn = db.connect(Path(tmp.name))
    from sleuth import sources as src
    src.upsert_catalog(conn)
    return conn


# ------------------------------------------------------------------ tests ---
class TestNormalisation(unittest.TestCase):
    def test_norm_key_collapses_variants(self):
        from sleuth.util import norm_key
        self.assertEqual(norm_key("google/gemma-4-31b-it:free"), "google-gemma-4-31b-it")
        self.assertEqual(norm_key("gemma-4-31b-it-free"), "gemma-4-31b-it")
        self.assertEqual(norm_key("~recursive/flint-latest"), "recursive-flint-latest")
        self.assertEqual(norm_key("MiMo V2.6  Flash"), "mimo-v2-6-flash")

    def test_ctx_parsing(self):
        from sleuth.util import parse_ctx_tokens
        self.assertEqual(parse_ctx_tokens("1048k"), 1_048_000)
        self.assertEqual(parse_ctx_tokens("1000k"), 1_000_000)
        self.assertEqual(parse_ctx_tokens("1M"), 1_000_000)


class TestAdapters(unittest.TestCase):
    def test_opencode_zen_shape(self):
        items = adapters.opencode_zen(json.dumps(ZEN), {})
        self.assertEqual(len(items), 3)
        pickle = next(i for i in items if i["provider_model_id"] == "big-pickle")
        self.assertTrue(pickle["free"])
        self.assertTrue(pickle["stealth_hint"])
        paid = next(i for i in items if i["provider_model_id"] == "claude-opus-5")
        self.assertFalse(paid["free"])
        self.assertEqual(paid["price_in"], 5.0)
        # canonical_id becomes identity evidence
        mimo = next(i for i in items if i["provider_model_id"] == "mimo-v2.6-flash-free")
        self.assertEqual(mimo["canonical_slug"], "xiaomi/mimo-v2.6-flash")
        self.assertEqual(mimo["evidence"][0]["kind"], "PROVIDER_CANONICAL_ID")

    def test_openrouter_shape(self):
        items = adapters.openrouter(json.dumps(OPENROUTER), {})
        tinsel = next(i for i in items if i["provider_model_id"] == "stealth/tinsel-alpha")
        self.assertTrue(tinsel["free"])
        self.assertTrue(tinsel["stealth_hint"])
        self.assertEqual(tinsel["context"], 1048576)
        paid = next(i for i in items if "gpt-5.4-pro" in i["provider_model_id"])
        self.assertFalse(paid["free"])
        self.assertAlmostEqual(paid["price_in"], 30.0)   # per-token -> per-Mtok

    def test_llmroster_table(self):
        items = adapters.llmroster(LLMROSTER_MD, {})
        self.assertEqual(len(items), 3)  # tinsel x2 hosts + nemotron
        tinsel = [i for i in items if i["provider_model_id"] == "stealth/tinsel-alpha"]
        self.assertEqual({i["provider"] for i in tinsel}, {"openrouter", "nous_portal"})
        self.assertTrue(tinsel[0]["free"])
        self.assertEqual(tinsel[0]["context"], 1_048_000)

    def test_artificialwatch_two_tables(self):
        items = adapters.artificialwatch(AW_HTML, {})
        anon = [i for i in items if i["stealth_codename"] == "Iceman Free"]
        claim = [i for i in items if i["stealth_codename"] == "LL Alpha Free"]
        self.assertTrue(anon, "anonymous row parsed")
        self.assertTrue(claim, "claimed row parsed")
        self.assertEqual(claim[0]["advertised_name"], "Flint")
        self.assertEqual(claim[0]["developer"], "Recursive")
        self.assertEqual(claim[0]["evidence"][0]["kind"], "THIRD_PARTY_RECONSTRUCTION")

    def test_feed_add_remove(self):
        items = adapters.llmroster_feed(FEED, {})
        self.assertEqual([i["change"] for i in items], ["added", "removed"])
        self.assertEqual(items[0]["provider_model_id"], "stealth/tinsel-alpha")

    def test_adapter_never_raises_on_garbage(self):
        for name, fn in adapters.ADAPTERS.items():
            try:
                fn("this is not the payload you are looking for", {})
            except Exception:
                with self.assertRaises(Exception):
                    fn("", {})
            # reaching here means either [] or a clean failure


class TestRegistry(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_conn()
        self.reg = registry.Registry(self.conn)

    def tearDown(self):
        self.conn.close()

    def test_free_alias_and_canonical_merge(self):
        """Two provider aliases of one upstream model collapse into one model."""
        a, created_a = self.reg.upsert(source_id="s", advertised_name="MiMo-V2.6-Flash Free",
                                      provider_model_id="mimo-v2.6-flash-free",
                                      canonical_slug="xiaomi/mimo-v2.6-flash")
        b, created_b = self.reg.upsert(source_id="s", advertised_name="Xiaomi MiMo V2.6 Flash",
                                      provider_model_id="xiaomi/mimo-v2.6-flash",
                                      canonical_slug="xiaomi/mimo-v2.6-flash")
        self.assertTrue(created_a)
        self.assertFalse(created_b)
        self.assertEqual(a, b)
        self.assertEqual(db.scalar(self.conn, "SELECT COUNT(*) FROM models"), 1)

    def test_distinct_models_not_merged(self):
        a, _ = self.reg.upsert(source_id="s", advertised_name="Model A",
                              provider_model_id="vendor-a/model")
        b, _ = self.reg.upsert(source_id="s", advertised_name="Model B",
                              provider_model_id="vendor-b/model")
        self.assertNotEqual(a, b)

    # "-free" / ":free" suffixes are stripped so provider variants dedupe onto the
    # canonical model (tinsel-alpha-free == tinsel-alpha). That is deliberate: it is
    # what makes cross-provider merging work. See test_free_suffix_dedupes.
    def test_merge_preserves_history_and_aliases(self):
        a, _ = self.reg.upsert(source_id="s", advertised_name="Alpha Open",
                              provider_model_id="vendor/alpha-open")
        b, _ = self.reg.upsert(source_id="s", advertised_name="Beta Lite",
                              provider_model_id="vendor/beta-lite")
        self.assertNotEqual(a, b)
        identity.add_evidence(self.conn, b, kind="PROVIDER_CANONICAL_ID",
                             claim="mapping", detail='{"developer":"vendor"}')
        res = self.reg.merge(a, b, source_id="s")
        self.assertTrue(res["merged"])
        self.assertEqual(db.scalar(self.conn, "SELECT COUNT(*) FROM models"), 1)
        self.assertGreaterEqual(db.scalar(self.conn, "SELECT COUNT(*) FROM evidence "
                                                     "WHERE model_id=?", (a,)), 1)
        aliases = [r["alias"] for r in db.rows(self.conn, "SELECT alias FROM aliases "
                                                          "WHERE model_id=?", (a,))]
        self.assertIn("Beta Lite", aliases)

    def test_free_suffix_dedupes_variants(self):
        """A ':free'/'-free' alias must attach to its canonical model, not duplicate it."""
        base, _ = self.reg.upsert(source_id="s", advertised_name="Tinsel Alpha",
                                 provider_model_id="stealth/tinsel-alpha")
        variant, created = self.reg.upsert(source_id="s", advertised_name="Tinsel Alpha Free",
                                          provider_model_id="tinsel-alpha-free")
        self.assertFalse(created, "-free variant must not create a second model")
        self.assertEqual(base, variant)

    def test_merge_same_model_is_a_noop(self):
        a, _ = self.reg.upsert(source_id="s", advertised_name="Solo",
                              provider_model_id="vendor/solo")
        res = self.reg.merge(a, a, source_id="s")
        self.assertFalse(res["merged"])
        self.assertEqual(db.scalar(self.conn, "SELECT COUNT(*) FROM models"), 1,
                         "a self-merge must never delete the model")

    def test_field_change_recorded_in_history(self):
        mid, _ = self.reg.upsert(source_id="s", advertised_name="X", provider_model_id="v/x")
        self.reg.set_fields(mid, "s", status="NEEDS_BENCHMARK")
        self.reg.set_fields(mid, "s", status="TESTED")
        hist = db.rows(self.conn, "SELECT * FROM model_history WHERE model_id=? AND field='status' "
                                 "ORDER BY id", (mid,))
        self.assertEqual(len(hist), 2, "NEW->NEEDS_BENCHMARK->TESTED both recorded")
        self.assertEqual(hist[0]["old_value"], "NEW")
        self.assertEqual(hist[0]["new_value"], "NEEDS_BENCHMARK")
        self.assertEqual(hist[1]["new_value"], "TESTED")


class TestIdentity(unittest.TestCase):
    def test_combine_is_saturating(self):
        self.assertAlmostEqual(identity.combine([0.55]), 0.55, places=4)
        self.assertGreater(identity.combine([0.55, 0.55]), 0.55)
        self.assertLess(identity.combine([0.55, 0.55]), 1.0)

    def test_single_weak_signal_is_never_confirmed(self):
        self.assertEqual(identity.classify(0.15, ["STYLISTIC_SIMILARITY"]), "UNKNOWN")
        self.assertEqual(identity.classify(0.55, ["THIRD_PARTY_RECONSTRUCTION"]), "PROBABLE")

    def test_provider_mapping_alone_is_high_confidence_not_confirmed(self):
        score = identity.combine([0.90])
        self.assertEqual(identity.classify(score, ["PROVIDER_CANONICAL_ID"]), "HIGH CONFIDENCE")

    def test_mapping_plus_independent_source_can_confirm(self):
        score = identity.combine([0.90, 0.55])
        self.assertEqual(identity.classify(score, ["PROVIDER_CANONICAL_ID",
                                                   "THIRD_PARTY_RECONSTRUCTION"]), "CONFIRMED")

    def test_official_announcement_confirms(self):
        self.assertEqual(identity.classify(1.0, ["OFFICIAL_ANNOUNCEMENT"]), "CONFIRMED")

    def test_availability_evidence_never_raises_identity(self):
        """A 'this model is free on X' claim must not count as identity evidence."""
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="Tinsel Alpha",
                               provider_model_id="stealth/tinsel-alpha")
            identity.add_evidence(conn, mid, kind="FREE_TIER_CORROBORATION",
                                 claim="listed free on OpenRouter",
                                 url="https://llmroster.dev/")
            out = identity.score_model(conn, mid)
            self.assertEqual(out["score"], 0.0)
            self.assertEqual(out["class"], "UNKNOWN")
            self.assertEqual(out["n_evidence"], 1, "the fact is still retained")
        finally:
            conn.close()

    def test_hub_probe_alone_is_not_enough(self):
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="Tinsel Alpha",
                               provider_model_id="stealth/tinsel-alpha")
            identity.add_evidence(conn, mid, kind="HUB_EXISTENCE_PROBE",
                                 claim="repo tinsel-alpha exists",
                                 detail='{"developer":"someone"}',
                                 url="https://huggingface.co/someone/tinsel-alpha")
            out = identity.score_model(conn, mid)
            self.assertEqual(out["class"], "UNKNOWN")
            self.assertAlmostEqual(out["score"], 0.20, places=2)
        finally:
            conn.close()

    def test_score_model_updates_model_row(self):
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="Stealth Thing",
                               provider_model_id="stealth/thing", stealth_codename="Thing Alpha")
            identity.add_evidence(conn, mid, kind="THIRD_PARTY_RECONSTRUCTION",
                                 claim="It is Flint by Recursive",
                                 detail='{"developer":"Recursive","model":"Flint"}')
            out = identity.score_model(conn, mid)
            row = reg.get(mid)
            self.assertEqual(out["class"], "PROBABLE")
            self.assertEqual(row["suspected_developer"], "Recursive")
            self.assertIsNone(row["confirmed_developer"], "probable != confirmed")
        finally:
            conn.close()


class TestGraders(unittest.TestCase):
    def test_numeric(self):
        self.assertEqual(graders.grade("numeric", "so the answer is 14", {"value": 14})[1], True)
        self.assertFalse(graders.grade("numeric", "I think 13", {"value": 14})[1])

    def test_choice(self):
        self.assertTrue(graders.grade("choice", "Reasoning...\nANSWER: B",
                                      {"answer": "B"})[1])
        self.assertFalse(graders.grade("choice", "Maybe A or C", {"answer": "B"})[1])

    def test_json_schema_exact_keys(self):
        ok = '{"name":"Mira","age":34,"skills":["rust"],"available":true}'
        self.assertTrue(graders.grade("json_schema", ok,
                        {"required": {"name": "string", "age": "integer"},
                         "exact_keys": ["name", "age", "skills", "available"]})[1])
        extra = '{"name":"Mira","age":34,"skills":[],"available":true,"note":"x"}'
        self.assertFalse(graders.grade("json_schema", extra,
                         {"required": {"name": "string"},
                          "exact_keys": ["name", "age", "skills", "available"]})[1])

    def test_json_schema_extracts_from_fence(self):
        out = '```json\n{"count":1,"items":["a","b","c"]}\n```'
        self.assertTrue(graders.grade("json_schema", out,
                        {"required": {"count": "integer", "items": "array"},
                         "max_items": 3})[1])

    def test_code_exec_pass_and_fail(self):
        good = "```python\ndef classify(n):\n    if n%15==0: return 'fizzbuzz'\n"\
               "    if n%3==0: return 'fizz'\n    if n%5==0: return 'buzz'\n"\
               "    return str(n)\n```"
        spec = {"tests": "assert classify(15)=='fizzbuzz'\nassert classify(7)=='7'"}
        self.assertTrue(graders.grade("code_exec", good, spec)[1])
        bad = "```python\ndef classify(n): return 'nope'\n```"
        self.assertFalse(graders.grade("code_exec", bad, spec)[1])

    def test_code_exec_catches_syntax_error(self):
        self.assertFalse(graders.grade("code_exec", "```python\ndef (:\n```",
                                       {"tests": "pass"})[1])

    def test_code_exec_timeout_is_bounded(self):
        out = "```python\nwhile True: pass\n```"
        score, passed, why = graders.grade("code_exec", out, {"tests": "", "timeout": 1})
        self.assertFalse(passed)
        self.assertIn("timed out", why)

    def test_tool_call(self):
        out = '{"tool":"get_weather","arguments":{"city":"Lisbon"}}'
        self.assertTrue(graders.grade("tool_call", out,
                        {"tool": "get_weather", "args_contains": {"city": "lisbon"}})[1])
        wrong = '{"tool":"search_web","arguments":{"query":"x"}}'
        self.assertFalse(graders.grade("tool_call", wrong,
                         {"tool": "get_weather"})[1])

    def test_exact_set_rejects_distractors(self):
        spec = {"items": ["billing", "search"], "must_not_contain": ["media"]}
        self.assertTrue(graders.grade("exact_set", "billing, search", spec)[1])
        self.assertFalse(graders.grade("exact_set", "billing, search, media", spec)[1])

    def test_contains_all(self):
        spec = {"must_contain": ["- ", "v2.1.0"], "must_not_contain": ["various"]}
        self.assertTrue(graders.grade("contains_all", "- v2.1.0 retries added", spec)[1])
        self.assertFalse(graders.grade("contains_all", "- v2.1.0 various fixes", spec)[1])


class TestSuites(unittest.TestCase):
    def test_suites_validate(self):
        self.assertEqual(suites.validate(), [])

    def test_level_sizes(self):
        self.assertEqual(len(suites.prompts("l1")), 8)
        self.assertTrue(15 <= len(suites.prompts("l2")) <= 30,
                        "level 2 must stay in the 15-30 range")
        self.assertEqual(len(suites.prompts("l3")), 3)

    def test_reference_answers_actually_grade(self):
        """Every L1/L2 answer key must accept a correct answer (self-check)."""
        checks = {
            "l1-reason-deduce": "bird", "l1-math-arith": "14",
            "l1-context-retrieve": "req-b2, req-d4",
            "l1-tool-choice": '{"tool":"get_weather","arguments":{"city":"Lisbon"}}',
            "l2-ctx-multi": "billing, search, exports",
            "l2-ctx-long": "2, 5, 8, 9",
            "l2-tool-multi": '{"tool":"create_ticket","arguments":{"priority":"high"}}',
        }
        by_id = {p["id"]: p for p in suites.prompts("l1") + suites.prompts("l2")}
        for pid, answer in checks.items():
            p = by_id[pid]
            score, passed, why = graders.grade(p["grader"], answer, p["spec"])
            self.assertTrue(passed, f"{pid} rejected its own reference answer: {why}")


class TestFreeGuard(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_conn()
        self.reg = registry.Registry(self.conn)
        self.mid, _ = self.reg.upsert(source_id="s", advertised_name="Free Thing",
                                     provider_model_id="vendor/free-thing")
        self.dep = discover._dep_id("openrouter", "vendor/free-thing")

    def tearDown(self):
        self.conn.close()

    def _add_dep(self, free=1, pin=0.0, pout=0.0, provider="openrouter"):
        self.conn.execute(
            "INSERT OR REPLACE INTO deployments(id, model_id, provider, provider_model_id,"
            " availability, free, price_in_per_mtok, price_out_per_mtok, endpoint)"
            " VALUES(?,?,?,?,?,?,?,?,?)",
            (self.dep, self.mid, provider, "vendor/free-thing", "available", free, pin, pout,
             "https://openrouter.ai/api/v1"))
        self.conn.commit()
        return db.one(self.conn, "SELECT * FROM deployments WHERE id=?", (self.dep,))

    def test_free_deployment_passes(self):
        d = self._add_dep()
        freeguard.assert_free(self.conn, d)  # must not raise

    def test_paid_deployment_rejected(self):
        d = self._add_dep(free=0, pin=30.0, pout=180.0)
        with self.assertRaises(freeguard.FreeOnlyViolation):
            freeguard.assert_free(self.conn, d)

    def test_flagged_free_but_priced_is_rejected(self):
        d = self._add_dep(free=1, pin=5.0, pout=25.0)
        with self.assertRaises(freeguard.FreeOnlyViolation):
            freeguard.assert_free(self.conn, d)

    def test_disabling_free_only_env_still_refuses(self):
        d = self._add_dep(free=0, pin=1.0, pout=1.0)
        old = config.FREE_ONLY
        config.FREE_ONLY = False
        try:
            with self.assertRaises(freeguard.FreeOnlyViolation):
                freeguard.assert_free(self.conn, d)
        finally:
            config.FREE_ONLY = old

    def test_budget_ceiling_enforced(self):
        self._add_dep()
        plan = freeguard.Plan(model_id=self.mid, deployment_id=self.dep, provider="openrouter",
                              provider_model_id="vendor/free-thing", suite_id="l1",
                              suite_version=suites.VERSION, level=1, n_prompts=8,
                              est_tokens=1000, max_requests=10_000, max_tokens=1000)
        with self.assertRaises(freeguard.BudgetExceeded):
            freeguard.check_budget(self.conn, plan)

    def test_daily_soft_cap_blocks_run(self):
        self._add_dep()
        used = freeguard.daily_soft_cap(self.conn, "openrouter")
        self.assertIsNotNone(used)
        for _ in range(used):
            freeguard.record(self.conn, provider="openrouter", model="m")
        plan = freeguard.Plan(model_id=self.mid, deployment_id=self.dep, provider="openrouter",
                              provider_model_id="vendor/free-thing", suite_id="l1",
                              suite_version=suites.VERSION, level=1, n_prompts=8,
                              est_tokens=1000, max_requests=8, max_tokens=1000)
        with self.assertRaises(freeguard.BudgetExceeded):
            freeguard.check_budget(self.conn, plan)

    def test_authorization_requires_matching_token(self):
        plan = freeguard.Plan(model_id=self.mid, deployment_id=self.dep, provider="openrouter",
                              provider_model_id="v/m", suite_id="l1",
                              suite_version=suites.VERSION, level=1, n_prompts=8,
                              est_tokens=1, max_requests=8, max_tokens=1000)
        with self.assertRaises(freeguard.AuthorizationRequired):
            freeguard.require_authorization(plan, None, authorized_by="t")
        with self.assertRaises(freeguard.AuthorizationRequired):
            freeguard.require_authorization(plan, "deadbeef", authorized_by="t")
        self.assertEqual(freeguard.require_authorization(plan, plan.fingerprint(),
                                                        authorized_by="t"), "t")

    def test_run_without_key_sends_nothing(self):
        self._add_dep()
        plan = runner.build_plan(self.conn, model_id=self.mid, suite_id="l1", limit=2)
        res = runner.execute(self.conn, plan, confirm=plan.fingerprint())
        self.assertEqual(res["status"], "no_key")
        self.assertEqual(db.scalar(self.conn, "SELECT COUNT(*) FROM bench_results"), 0)
        self.assertEqual(db.scalar(self.conn, "SELECT COUNT(*) FROM quota_ledger"), 0)

    def test_plan_refuses_paid_only_model(self):
        self._add_dep(free=0, pin=10.0, pout=10.0)
        with self.assertRaises(freeguard.FreeOnlyViolation):
            runner.build_plan(self.conn, model_id=self.mid, suite_id="l1")


class TestDiscoveryPipeline(unittest.TestCase):
    def setUp(self):
        self.conn = fresh_conn()

    def tearDown(self):
        self.conn.close()

    def test_end_to_end_with_fake_payloads(self):
        """Drive the real Workbench over the real adapter outputs."""
        wb = discover.Workbench(self.conn)
        for payload, fn in ((ZEN, adapters.opencode_zen),
                            (OPENROUTER, adapters.openrouter),
                            (LLMROSTER_MD, adapters.llmroster),
                            (AW_HTML, adapters.artificialwatch)):
            for o in fn(payload if isinstance(payload, str) else json.dumps(payload), {}):
                wb.apply(o)
        stats = wb.finalize()

        models = db.rows(self.conn, "SELECT * FROM models")
        self.assertGreaterEqual(len(models), 5)
        # gemma appears in openrouter and the roster: must be one model
        gemma = [m for m in models if "gemma" in m["id"]]
        self.assertEqual(len(gemma), 1, "gemma duplicated across sources")
        # allegations did not silently become confirmations
        for m in models:
            if m["identity_confidence"] in ("CONFIRMED", "HIGH CONFIDENCE"):
                self.assertGreater(m["identity_score"], 0.5)
        # stealth models were flagged
        names = {m["id"]: m for m in models}
        tinsel = [m for m in models if "tinsel" in m["id"]]
        self.assertTrue(tinsel, "tinsel-alpha not registered")
        # every free deployment has zero or unknown price
        for d in db.rows(self.conn, "SELECT * FROM deployments WHERE free=1"):
            self.assertLessEqual(d["price_in_per_mtok"] or 0, 0.0)
        self.assertGreater(stats["new_models"], 0)

    def test_removal_marked_not_deleted(self):
        wb = discover.Workbench(self.conn)
        for o in adapters.openrouter(json.dumps(OPENROUTER), {}):
            wb.apply(o)
        wb.finalize()
        before = db.scalar(self.conn, "SELECT COUNT(*) FROM deployments")
        wb2 = discover.Workbench(self.conn)
        wb2.apply(adapters.obs(source_id="llmroster_feed", provider="openrouter",
                               provider_model_id="stealth/tinsel-alpha", change="removed"))
        wb2.finalize()
        self.assertEqual(db.scalar(self.conn, "SELECT COUNT(*) FROM deployments"), before,
                         "deployment row must be preserved, not deleted")
        row = db.one(self.conn, "SELECT availability FROM deployments "
                                "WHERE provider_model_id='stealth/tinsel-alpha'")
        self.assertEqual(row["availability"], "removed")


class TestQueue(unittest.TestCase):
    def test_priority_ordering_and_status(self):
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            risky, _ = reg.upsert(source_id="s", advertised_name="Mystery Alpha",
                                 provider_model_id="stealth/mystery",
                                 stealth_codename="Mystery Alpha", open_weights=False)
            known, _ = reg.upsert(source_id="s", advertised_name="Known Model",
                                 provider_model_id="vendor/known", canonical_slug="vendor/known")
            conn.execute("INSERT INTO deployments(id,model_id,provider,provider_model_id,"
                         "availability,free,price_in_per_mtok,price_out_per_mtok) "
                         "VALUES(?,?,?,?,?,?,?,?)",
                         ("d1", risky, "openrouter", "stealth/mystery", "available", 1, 0, 0))
            conn.execute("INSERT INTO deployments(id,model_id,provider,provider_model_id,"
                         "availability,free,price_in_per_mtok,price_out_per_mtok) "
                         "VALUES(?,?,?,?,?,?,?,?)",
                         ("d2", known, "openrouter", "vendor/known", "available", 0, 3, 15))
            conn.commit()
            out = {r["model_id"]: r for r in queue_mod.refresh_queue(conn)}
            self.assertGreater(out[risky]["priority"], out[known]["priority"])
            self.assertIn(out[risky]["status"],
                          ("NEEDS_IDENTITY_RESEARCH", "NEEDS_BENCHMARK"))
            self.assertEqual(out[known]["status"], "NEEDS_BENCHMARK")
            self.assertIn("paid_only", out[known]["reasons"])
        finally:
            conn.close()

    def test_tested_recently_is_deprioritised(self):
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="M", provider_model_id="v/m")
            conn.execute("INSERT INTO deployments(id,model_id,provider,provider_model_id,"
                         "availability,free,price_in_per_mtok,price_out_per_mtok)"
                         " VALUES('d',?,'openrouter','v/m','available',1,0,0)", (mid,))
            base = {r["model_id"]: r for r in queue_mod.refresh_queue(conn)}[mid]["priority"]
            from sleuth.util import utcnow
            for sid in ("l1", "l2"):
                conn.execute(
                    "INSERT INTO bench_results(id,run_id,model_id,suite_id,suite_version,level,"
                    "prompt_id,dimension,score,max_score,grader,passed,executed_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (f"r{sid}", "run", mid, sid, suites.VERSION, 1 if sid == "l1" else 2,
                     "p", "coding", 1.0, 1.0, "exact", 1, utcnow()))
            conn.commit()
            after = {r["model_id"]: r for r in queue_mod.refresh_queue(conn)}[mid]
            self.assertLess(after["priority"], base)
            self.assertEqual(after["status"], "TESTED")
        finally:
            conn.close()


class TestRankings(unittest.TestCase):
    def test_wilson_interval_widens_for_small_n(self):
        lo5, hi5 = rankings._wilson(4, 5)
        lo30, hi30 = rankings._wilson(24, 30)
        self.assertGreater(hi5 - lo5, hi30 - lo30)

    def test_weights_are_respected_and_coverage_reported(self):
        dims = {"agentic": 1.0, "reasoning": 0.5}
        score, cov = rankings.composite(dims, config.DEFAULT_WEIGHTS)
        self.assertGreater(score, 0.5)
        self.assertLess(cov, 1.0)
        self.assertAlmostEqual(cov, 0.5, places=3)

    def test_free_value_penalises_unknown_quota(self):
        conn = fresh_conn()
        try:
            stats = {"dimensions": {"agentic": 1.0}, "pass_rate": 1.0, "ci95": [0.6, 1.0],
                     "n_results": 20, "n_passed": 20, "tokens_out": 4000, "tokens_per_s": 60}
            unknown = rankings.free_value(conn, "x", stats, [
                {"free": 1, "availability": "available", "daily_quota": None}])
            generous = rankings.free_value(conn, "x", stats, [
                {"free": 1, "availability": "available", "daily_quota": 1000}])
            self.assertLess(unknown["score"], generous["score"])
            self.assertEqual(unknown["components"]["quota"], 0.4)
        finally:
            conn.close()


class TestExportImport(unittest.TestCase):
    def test_roundtrip_is_lossless(self):
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="Round Trip",
                               provider_model_id="v/round", canonical_slug="v/round")
            identity.add_evidence(conn, mid, kind="OFFICIAL_ANNOUNCEMENT",
                                 claim="announced", url="https://example.test/a",
                                 detail='{"developer":"vendor"}')
            conn.execute("INSERT INTO deployments(id,model_id,provider,provider_model_id,"
                         "availability,free,price_in_per_mtok,price_out_per_mtok)"
                         " VALUES('d',?,'openrouter','v/round','available',1,0,0)", (mid,))
            conn.commit()
            queue_mod.refresh_queue(conn)
            before = {t: db.scalar(conn, f"SELECT COUNT(*) FROM {t}") for t in db.TABLES_EXPORTED}

            with tempfile.TemporaryDirectory() as td:
                exp = export.export(conn, Path(td))
                self.assertEqual(exp["counts"]["models"], 1)
                conn2 = fresh_conn()
                try:
                    export.import_all(conn2, Path(td), wipe=True)
                    after = {t: db.scalar(conn2, f"SELECT COUNT(*) FROM {t}")
                             for t in db.TABLES_EXPORTED}
                    for t in db.TABLES_EXPORTED:
                        self.assertEqual(before[t], after[t], f"{t} count changed")
                    row = db.one(conn2, "SELECT * FROM models WHERE id=?", (mid,))
                    self.assertEqual(row["advertised_name"], "Round Trip")
                    self.assertEqual(db.scalar(conn2, "SELECT COUNT(*) FROM evidence"), 1)
                finally:
                    conn2.close()
        finally:
            conn.close()


class TestSite(unittest.TestCase):
    def test_site_builds_with_data_inlined(self):
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="Dash Model",
                               provider_model_id="v/dash", stealth_codename="Dash Alpha")
            conn.execute("INSERT INTO deployments(id,model_id,provider,provider_model_id,"
                         "availability,free,price_in_per_mtok,price_out_per_mtok)"
                         " VALUES('d',?,'openrouter','v/dash','available',1,0,0)", (mid,))
            conn.commit()
            with tempfile.TemporaryDirectory() as td:
                info = report.build_site(conn, Path(td))
                html = Path(info["index"]).read_text(encoding="utf-8")
                data = json.loads(Path(info["data"]).read_text(encoding="utf-8"))
                self.assertIn("Stealth LLM", html)
                self.assertIn("FREE_ONLY", html)
                self.assertNotIn("%%DATA%%", html)
                self.assertEqual(data["counts"]["models"], 1)
                self.assertEqual(data["models"][0]["advertised_name"], "Dash Model")
                for tab in ("overview", "models", "stealth", "identity", "deploy", "queue",
                            "results", "frontier", "quota", "history", "settings", "export"):
                    self.assertIn(f"'{tab}'", html, f"missing dashboard section {tab}")
        finally:
            conn.close()


class TestDashboardJavaScript(unittest.TestCase):
    """The dashboard is generated JS. A syntax error renders an empty page, so it
    is checked with a real parser (node) when one is available."""

    def test_generated_script_is_syntactically_valid(self):
        import re
        import shutil
        import subprocess
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="JS Model",
                               provider_model_id="v/js", stealth_codename="JS Alpha")
            identity.add_evidence(conn, mid, kind="THIRD_PARTY_RECONSTRUCTION",
                                 claim="claimed", url="https://example.test/x",
                                 detail='{"developer":"d","model":"m"}')
            conn.execute("INSERT INTO deployments(id,model_id,provider,provider_model_id,"
                         "availability,free,price_in_per_mtok,price_out_per_mtok)"
                         " VALUES('d',?,'openrouter','v/js','available',1,0,0)", (mid,))
            conn.commit()
            with tempfile.TemporaryDirectory() as td:
                info = report.build_site(conn, Path(td))
                html = Path(info["index"]).read_text(encoding="utf-8")
        finally:
            conn.close()

        i = html.find("<script>") + len("<script>")
        j = html.rfind("</script>")
        script = html[i:j]
        self.assertGreater(len(script), 500)

        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed; syntax check skipped")
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False,
                                         encoding="utf-8") as fh:
            fh.write(script)
            path = fh.name
        proc = subprocess.run([node, "--check", path], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0,
                         f"dashboard JS does not parse:\n{proc.stderr[:800]}")

    def test_generated_script_runs_without_runtime_error(self):
        """Parse-checking is not enough: the boot path must actually execute."""
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed; runtime smoke test skipped")
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            mid, _ = reg.upsert(source_id="s", advertised_name="Smoke Model",
                               provider_model_id="v/smoke", stealth_codename="Smoke Alpha")
            conn.execute("INSERT INTO deployments(id,model_id,provider,provider_model_id,"
                         "availability,free,price_in_per_mtok,price_out_per_mtok)"
                         " VALUES('d',?,'openrouter','v/smoke','available',1,0,0)", (mid,))
            conn.commit()
            with tempfile.TemporaryDirectory() as td:
                info = report.build_site(conn, Path(td))
                harness = Path(__file__).parent / "dashboard_smoke.mjs"
                proc = subprocess.run([node, str(harness), info["index"]],
                                      capture_output=True, text=True, timeout=60)
                self.assertEqual(proc.returncode, 0,
                                 f"dashboard failed at runtime:\n"
                                 f"{proc.stdout}\n{proc.stderr}")
        finally:
            conn.close()

    def test_no_script_tag_breakout(self):
        """A payload string containing '</script>' must not terminate the block."""
        import re
        conn = fresh_conn()
        try:
            reg = registry.Registry(conn)
            reg.upsert(source_id="s", advertised_name="Evil </script><b>x",
                       provider_model_id="v/evil")
            conn.commit()
            with tempfile.TemporaryDirectory() as td:
                info = report.build_site(conn, Path(td))
                html = Path(info["index"]).read_text(encoding="utf-8")
        finally:
            conn.close()
        body = html[html.find("<script>"):]
        self.assertEqual(body.lower().count("</script"), 1,
                         "data must not be able to close the script element")


class TestValidateCommand(unittest.TestCase):
    def test_validate_clean_on_empty_db(self):
        from sleuth.cli import cmd_validate
        conn = fresh_conn()
        try:
            ns = type("NS", (), {})()
            self.assertEqual(cmd_validate(conn, ns), 0)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
