"""Source catalogue.

Every entry records exactly what Parts 4 and 15 require: name, URL, what it
provides, access method, credentials, cost, cadence, limitations.

`adapter` names the parser in sleuth/adapters.py. A source with no adapter is
still tracked (it is part of the intelligence picture) but contributes no rows.
"""

from __future__ import annotations

import sqlite3

from . import db, util

# category: catalogue | stealth | free_roster | benchmark | provider | community
SOURCES: list[dict] = [
    # ---------------------------------------------------------- stealth ids --
    {
        "id": "artificialwatch_stealth",
        "name": "ArtificialWatch — OpenCode stealth models",
        "url": "https://artificialwatch.com/stealth-models",
        "category": "stealth",
        "provides": "Stealth codename -> revealed model + lab, listing/naming dates, anonymity duration",
        "access_method": "HTML (server-rendered tables)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "on reveal / irregular",
        "adapter": "artificialwatch",
        "limitations": "Third-party investigative reconstruction; parsed by table position, so a layout "
                       "change breaks the adapter (detected as a scan error, never silently).",
    },
    {
        "id": "stealthmodels_site",
        "name": "stealthmodels.com",
        "url": "https://stealthmodels.com/",
        "category": "stealth",
        "provides": "Stealth model directory",
        "access_method": "HTML",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "irregular",
        "adapter": None,
        "limitations": "No stable structured payload at build time; tracked for availability only.",
    },
    # ------------------------------------------------------- free rosters --
    {
        "id": "llmroster_readme",
        "name": "Free LLM Roster (cabanj/free-llm-roster README)",
        "url": "https://raw.githubusercontent.com/cabanj/free-llm-roster/main/README.md",
        "category": "free_roster",
        "provides": "Daily-verified zero-cost models with context, modalities, tools, hosting provider",
        "access_method": "GitHub raw text (markdown table)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "daily (18:00 UTC)",
        "adapter": "llmroster",
        "limitations": "Only three providers (OpenRouter, Nous Portal, OpenCode Zen).",
    },
    {
        "id": "llmroster_feed",
        "name": "LLM Roster change feed",
        "url": "https://llmroster.dev/feed.xml",
        "category": "free_roster",
        "provides": "Additions/removals per day with timestamps",
        "access_method": "RSS/XML",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "daily",
        "adapter": "llmroster_feed",
        "limitations": "Change events only; no metadata.",
    },
    {
        "id": "llms_free",
        "name": "LLMs.free — verified free API directory",
        "url": "https://llms.free/",
        "category": "free_roster",
        "provides": "Verified free providers, dated rate limits, card requirements",
        "access_method": "HTML",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "~weekly (dated per verification)",
        "adapter": "llms_free",
        "limitations": "Provider-level limits, not per-model quotas.",
    },
    {
        "id": "f24_sales",
        "name": "f24-sales.com",
        "url": "https://www.f24-sales.com/",
        "category": "community",
        "provides": "Listed as a free-model directory by the project brief",
        "access_method": "HTML",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "unknown",
        "adapter": None,
        "limitations": "No machine-readable free-model catalogue detected on 2026-12-06; "
                       "included for monitoring only.",
    },
    # --------------------------------------------------- model catalogues --
    {
        "id": "opencode_zen_models",
        "name": "OpenCode Zen model API",
        "url": "https://opencode.ai/zen/v1/models",
        "category": "provider",
        "provides": "Provider model ids, canonical_id mapping, pricing, context/output limits, "
                    "tool/reasoning capabilities, open-weights flag",
        "access_method": "JSON (public, no auth for catalogue)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": "opencode_zen",
        "limitations": "`canonical_id` is provider-asserted: strong evidence, not proof.",
    },
    {
        "id": "openrouter_models",
        "name": "OpenRouter model API",
        "url": "https://openrouter.ai/api/v1/models",
        "category": "provider",
        "provides": "Model ids, pricing, context length, modalities, supported parameters, "
                    "canonical slug, hugging-face id, expiration dates",
        "access_method": "JSON (public)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": "openrouter",
        "limitations": "Free listing does not guarantee free *capacity*; quota is account-level.",
    },
    {
        "id": "kilo",
        "name": "Kilo",
        "url": "https://kilo.ai/",
        "category": "provider",
        "provides": "Provider catalogue",
        "access_method": "HTML (JS app)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "unknown",
        "adapter": None,
        "limitations": "Client-rendered; no public model JSON endpoint identified.",
    },
    {
        "id": "nous_portal",
        "name": "Nous Research / Nous Portal",
        "url": "https://nousresearch.com/",
        "category": "provider",
        "provides": "Provider catalogue; corroborated via llmroster rows",
        "access_method": "HTML + third-party roster",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "unknown",
        "adapter": None,
        "limitations": "Portal catalogue requires an inference key; availability inferred from "
                       "the roster source instead.",
    },
    {
        "id": "nvidia_nim",
        "name": "NVIDIA NIM (build.nvidia.com)",
        "url": "https://build.nvidia.com/",
        "category": "provider",
        "provides": "Provider catalogue of NIM-hosted models",
        "access_method": "HTML (JS app)",
        "requires_credentials": 1,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": None,
        "limitations": "API catalogue endpoint requires an NVIDIA account; no anonymous JSON.",
    },
    {
        "id": "groq_console",
        "name": "Groq Console",
        "url": "https://console.groq.com/",
        "category": "provider",
        "provides": "Provider catalogue and limits",
        "access_method": "HTML / authenticated API",
        "requires_credentials": 1,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": None,
        "limitations": "Model list endpoint requires an API key; not scanned anonymously.",
    },
    {
        "id": "huggingface_models",
        "name": "Hugging Face Hub API",
        "url": "https://huggingface.co/api/models",
        "category": "catalogue",
        "provides": "Model existence, downloads, creation date, licence, tags",
        "access_method": "JSON (public)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": None,
        "limitations": "Queried on demand by `discover --probe` (max 6 lookups/run), never in the "
                       "default daily scan. Absence of a repo is not evidence of anything.",
    },
    # --------------------------------------------------------- benchmarks --
    {
        "id": "artificialanalysis",
        "name": "Artificial Analysis — model leaderboard",
        "url": "https://artificialanalysis.ai/leaderboards/models",
        "category": "benchmark",
        "provides": "Independent intelligence/speed/cost indices",
        "access_method": "HTML (JS-heavy)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": "artificialanalysis",
        "limitations": "Client-rendered; only verified when a static payload is present. "
                       "Otherwise results must be entered via `frontier import`.",
    },
    {
        "id": "lmarena",
        "name": "Arena leaderboard",
        "url": "https://arena.ai/leaderboard",
        "category": "benchmark",
        "provides": "Human-preference Elo",
        "access_method": "HTML",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": None,
        "limitations": "Returns HTTP 403 to non-browser clients (observed 2026-12-06). Manual import.",
    },
    {
        "id": "swebench",
        "name": "SWE-bench",
        "url": "https://www.swebench.com/",
        "category": "benchmark",
        "provides": "Agentic coding resolved-rate leaderboard",
        "access_method": "HTML",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "per submission",
        "adapter": "swebench",
        "limitations": "Only Verified/Full submissions; stealth models are rarely submitted.",
    },
    {
        "id": "github_api",
        "name": "GitHub REST API",
        "url": "https://api.github.com",
        "category": "catalogue",
        "provides": "Repository releases/commits for provider changelogs",
        "access_method": "JSON (anonymous, 60 req/h)",
        "requires_credentials": 0,
        "free": 1,
        "update_frequency": "continuous",
        "adapter": "github_releases",
        "limitations": "Anonymous rate limit is 60 requests/hour; the scan is capped well below it.",
    },
]

# Repos whose releases/changelogs announce model launches.
GITHUB_REPOS = [
    ("sst", "opencode"),
    ("NousResearch", "Hermes"),
]


def upsert_catalog(conn: sqlite3.Connection) -> None:
    for s in SOURCES:
        conn.execute(
            "INSERT INTO sources(id,name,url,category,provides,access_method,"
            "requires_credentials,free,update_frequency,adapter,limitations,status)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,COALESCE((SELECT status FROM sources WHERE id=?),'unknown'))"
            " ON CONFLICT(id) DO UPDATE SET name=excluded.name,url=excluded.url,"
            "category=excluded.category,provides=excluded.provides,"
            "access_method=excluded.access_method,free=excluded.free,"
            "update_frequency=excluded.update_frequency,adapter=excluded.adapter,"
            "limitations=excluded.limitations",
            (s["id"], s["name"], s["url"], s["category"], s["provides"],
             s["access_method"], s["requires_credentials"], s["free"],
             s["update_frequency"], s["adapter"], s["limitations"], s["id"]))
    conn.commit()


def mark_scan(conn: sqlite3.Connection, source_id: str, *, ok: bool,
              items: int = 0, note: str | None = None) -> None:
    now = util.utcnow()
    conn.execute("UPDATE sources SET last_attempt=?, status=? WHERE id=?",
                 (now, "ok" if ok else "error", source_id))
    if ok:
        conn.execute("UPDATE sources SET last_success=?, items_seen=? WHERE id=?",
                     (now, items, source_id))
    if note:
        conn.execute("UPDATE sources SET limitations=COALESCE(limitations,'') WHERE id=?", (source_id,))
