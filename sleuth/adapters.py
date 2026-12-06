"""Source adapters.

Each adapter turns a fetched payload into a list of `Obs` (observations). An
adapter must never raise on malformed input: it returns [] and reports the
problem, so one broken source cannot take down a scan.

Everything here is discovery-only. No adapter performs inference.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from . import sources, util

# Codenames seen in the wild; used only to *hint* stealth-ness, never as proof.
CODENAME_HINTS = {
    "big-pickle", "iceman", "seaglass", "tinsel", "crouton", "fledge", "cat-jam",
    "ox-alpha", "space-bunny", "ll-alpha", "quasar", "sonoma", "grok-code-fast",
    "pony-alpha", "stealth", "anonymous", "mystery", "ghost",
}

STEALTH_PATTERNS = re.compile(r"(stealth|anonymous|incognito|mystery|ghost|unnamed)", re.I)


def obs(**kw) -> dict:
    base = {
        "source_id": None, "provider": None, "provider_model_id": "", "advertised_name": "",
        "canonical_slug": "", "stealth_codename": "", "developer": "", "family": "",
        "free": None, "price_in": None, "price_out": None, "context": None, "output": None,
        "tools": None, "streaming": None, "usage": None, "open_weights": None,
        "requires_card": None, "endpoint": None, "privacy": None, "notes": "",
        "evidence": [], "change": None, "stealth_hint": False, "raw": None,
    }
    base.update(kw)
    return base


def _price_per_mtok(value: Any) -> float | None:
    """OpenRouter reports USD per token as a string; normalise to USD / 1M tok."""
    try:
        return round(float(value) * 1_000_000, 6)
    except (TypeError, ValueError):
        return None


def looks_like_stealth(*, provider: str, pid: str, name: str, canonical_slug: str,
                       open_weights: bool | None, free: bool | None) -> tuple[bool, str]:
    """Heuristic triage only. A hint puts a model on the identity queue; it never
    asserts identity."""
    low_id, low_name = (pid or "").lower(), (name or "").lower()
    if low_id.startswith("stealth/") or "/stealth" in low_id:
        return True, "provider namespace marks it as stealth"
    for hint in CODENAME_HINTS:
        if hint in low_id or hint in low_name:
            return True, f"codename pattern '{hint}'"
    if STEALTH_PATTERNS.search(low_name or "") or STEALTH_PATTERNS.search(low_id):
        return True, "name contains a stealth keyword"
    if free and not canonical_slug and not open_weights:
        return True, "free, closed-weights, and the provider publishes no canonical mapping"
    return False, ""


# --------------------------------------------------------------------------
def opencode_zen(text: str, ctx: dict) -> list[dict]:
    blob = json.loads(text)
    items = blob.get("data") if isinstance(blob, dict) else blob
    if not isinstance(items, list):
        raise ValueError("unexpected payload shape")
    out: list[dict] = []
    for m in items:
        cost = (m.get("cost") or {}).get("text") or {}
        pin = ((cost.get("input") or {}).get("price"))
        pout = ((cost.get("output") or {}).get("price"))
        price_in = float(pin) if pin not in (None, "", "null") else None
        price_out = float(pout) if pout not in (None, "", "null") else None
        free = (price_in == 0 and price_out == 0)
        caps = m.get("capabilities") or {}
        limit = m.get("limit") or {}
        canonical = m.get("canonical_id") or ""
        name = m.get("name") or m.get("id")
        pid = m.get("id") or ""
        stealth, reason = looks_like_stealth(provider="opencode_zen", pid=pid, name=name,
                                            canonical_slug=canonical,
                                            open_weights=m.get("open_weights"),
                                            free=free)
        ev = []
        if canonical:
            ev.append({
                "kind": "PROVIDER_CANONICAL_ID",
                "claim": f"OpenCode Zen maps '{pid}' to canonical id '{canonical}'",
                "detail": {"developer": canonical.split("/")[0] if "/" in canonical else "",
                           "model": canonical},
                "url": "https://opencode.ai/zen/v1/models",
            })
        out.append(obs(
            source_id="opencode_zen_models", provider="opencode_zen", provider_model_id=pid,
            advertised_name=name, canonical_slug=canonical,
            developer=canonical.split("/")[0] if "/" in canonical else "",
            family=m.get("family") or "", free=free, price_in=price_in, price_out=price_out,
            context=limit.get("context"), output=limit.get("output"),
            tools=bool((caps.get("tools") or {}).get("supported")),
            streaming=True, usage=True, open_weights=m.get("open_weights"),
            endpoint="https://opencode.ai/inference/openai/v1",
            privacy="Free tiers may retain prompts; verify before sending sensitive data.",
            notes=reason, evidence=ev, stealth_hint=stealth, raw=m))
    return out


def openrouter(text: str, ctx: dict) -> list[dict]:
    blob = json.loads(text)
    items = blob.get("data") if isinstance(blob, dict) else blob
    if not isinstance(items, list):
        raise ValueError("unexpected payload shape")
    out: list[dict] = []
    for m in items:
        pricing = m.get("pricing") or {}
        pin, pout = _price_per_mtok(pricing.get("prompt")), _price_per_mtok(pricing.get("completion"))
        free = (pin == 0 and pout == 0)
        pid = m.get("id") or ""
        name = m.get("name") or pid
        canonical = m.get("canonical_slug") or ""
        top = m.get("top_provider") or {}
        arch = m.get("architecture") or {}
        stealth, reason = looks_like_stealth(provider="openrouter", pid=pid, name=name,
                                            canonical_slug=canonical,
                                            open_weights=m.get("is_open_weight"), free=free)
        if m.get("expiration_date"):
            reason = (reason + "; " if reason else "") + f"expires {m['expiration_date']}"
        out.append(obs(
            source_id="openrouter_models", provider="openrouter", provider_model_id=pid,
            advertised_name=name, canonical_slug=canonical,
            developer=(canonical.split("/")[0] if "/" in canonical else ""),
            family=arch.get("modality") or "", free=free, price_in=pin, price_out=pout,
            context=m.get("context_length") or top.get("context_length"),
            output=top.get("max_completion_tokens"),
            tools="tools" in (m.get("supported_parameters") or []),
            streaming=True, usage=True, open_weights=m.get("is_open_weight"),
            endpoint="https://openrouter.ai/api/v1", notes=reason,
            evidence=[], stealth_hint=stealth, raw=m))
    return out


def llmroster(text: str, ctx: dict) -> list[dict]:
    rows = util.markdown_table(text)
    if not rows:
        raise ValueError("no markdown table found")
    out: list[dict] = []
    for r in rows:
        cells = [v for k, v in r.items()]
        if len(cells) < 6:
            continue
        mid_cell, name_cell, ctx_cell, _modalities, tools_cell, hosts = cells[:6]
        pid = util.code_span(mid_cell) or mid_cell.strip()
        url = util.first_link(mid_cell) or ""
        if not pid or pid.lower() in ("model", "---"):
            continue
        providers = [p.strip().lower().replace(" ", "_") for p in hosts.split(",") if p.strip()]
        for prov in providers:
            canon = "" if pid.startswith("~") else pid
            out.append(obs(
                source_id="llmroster_readme", provider=prov, provider_model_id=pid,
                advertised_name=name_cell.strip(), canonical_slug=canon,
                developer=(canon.split("/")[0] if "/" in canon else ""),
                free=True, price_in=0.0, price_out=0.0, context=util.parse_ctx_tokens(ctx_cell),
                tools=str(tools_cell).strip().lower() in ("yes", "true"),
                free_evidence="llmroster daily-verified: prompt and completion at exactly zero",
                endpoint=url or None, notes="roster-verified free tier",
                stealth_hint=looks_like_stealth(provider=prov, pid=pid, name=name_cell,
                                                canonical_slug=canon,
                                                open_weights=None,
                                                free=True)[0],
                # Availability fact, NOT identity evidence.
                evidence=[{"kind": "FREE_TIER_CORROBORATION",
                           "claim": f"Free LLM Roster lists {pid} as free via {hosts}",
                           "detail": {}, "url": "https://llmroster.dev/"}]))
    return out


def llmroster_feed(text: str, ctx: dict) -> list[dict]:
    out: list[dict] = []
    for item in re.findall(r"<item>(.*?)</item>", text, flags=re.S):
        desc = re.search(r"<description>(.*?)</description>", item, flags=re.S)
        date = re.search(r"<pubDate>(.*?)</pubDate>", item, flags=re.S)
        body = util.strip_html(desc.group(1)).strip() if desc else ""
        added = re.search(r"Added:\s*([^.]*)", body)
        removed = re.search(r"Removed:\s*([^.]*)", body)
        for label, m in (("added", added), ("removed", removed)):
            if not m:
                continue
            for pid in [p.strip() for p in m.group(1).split(",") if p.strip()]:
                out.append(obs(source_id="llmroster_feed", provider="openrouter",
                               provider_model_id=pid, advertised_name=pid,
                               canonical_slug="" if pid.startswith("~") else pid,
                               change=label,
                               notes=f"roster change feed {date.group(1) if date else ''}"))
    return out


def artificialwatch(text: str, ctx: dict) -> list[dict]:
    tables = util.html_tables_cells(text)
    if not tables:
        raise ValueError("no tables found")
    out: list[dict] = []

    for tbl in tables:
        if not tbl or not tbl[0]:
            continue
        header = " ".join(tbl[0][0]).lower()
        if "codename" not in header:
            continue
        second_header = " ".join(tbl[0][1]).lower() if len(tbl[0]) > 1 else ""
        claimed = "turned out" in second_header

        for row in tbl[1:]:
            if len(row) < 3 or not row[0]:
                continue
            parts = row[0]
            codename = parts[0] if parts else ""
            pid = next((p for p in parts[1:] if re.fullmatch(r"[a-z0-9][a-z0-9.\-_]*", p)), "")
            listing_date = row[2][0] if isinstance(row[2], list) and row[2] else ""
            if claimed:
                if len(row) < 4:
                    continue
                idparts = row[1] or []
                if len(idparts) >= 2:
                    revealed, developer = idparts[0], idparts[1]
                elif idparts:
                    m = re.match(r"^(.+?)\s+([A-Z][\w&.\- ]+)$", idparts[0])
                    revealed, developer = (m.group(1), m.group(2)) if m else (idparts[0], "")
                else:
                    continue
                named_date = row[3][0] if isinstance(row[3], list) and row[3] else ""
                out.append(obs(
                    source_id="artificialwatch_stealth", provider="opencode_zen",
                    provider_model_id=pid, advertised_name=revealed,
                    stealth_codename=codename, developer=developer,
                    notes=f"listed {listing_date}, named {named_date}",
                    evidence=[{
                        "kind": "THIRD_PARTY_RECONSTRUCTION",
                        "claim": f"{codename} ({pid}) reported to be {revealed} by {developer}",
                        "detail": {"developer": developer, "model": revealed},
                        "url": "https://artificialwatch.com/stealth-models"}]))
            else:
                if not codename:
                    continue
                last = row[-1][0] if isinstance(row[-1], list) and row[-1] else ""
                out.append(obs(
                    source_id="artificialwatch_stealth", provider="opencode_zen",
                    provider_model_id=pid, advertised_name=codename, stealth_codename=codename,
                    notes=f"anonymous; listed {listing_date}; {last} days so far",
                    evidence=[{
                        "kind": "CIRCUMSTANTIAL_TIMING",
                        "claim": f"{codename} is currently anonymous on OpenCode (listed {listing_date})",
                        "detail": {}, "url": "https://artificialwatch.com/stealth-models"}]))
    return out


def llms_free(text: str, ctx: dict) -> list[dict]:
    plain = util.strip_html(text)
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for m in re.finditer(r"([A-Z][A-Za-z0-9&.\-]+(?: [A-Z][A-Za-z0-9&.\-]+)*)\s*·\s*"
                         r"([A-Za-z0-9@/._:\-]{2,80})", plain):
        prov = util.norm_key(m.group(1)).replace("-", "_")
        pid = m.group(2).strip()
        if (prov, pid) in seen or len(pid) < 3:
            continue
        seen.add((prov, pid))
        out.append(obs(source_id="llms_free", provider=prov, provider_model_id=pid,
                       advertised_name=pid, free=True,
                       notes="listed in LLMs.free verified free-API directory",
                       evidence=[{"kind": "FREE_TIER_CORROBORATION",
                                  "claim": f"LLMs.free lists {prov} as a verified free API provider",
                                  "detail": {}, "url": "https://llms.free/"}]))
    return out


def huggingface(text: str, ctx: dict) -> list[dict]:
    """Evidence probe: does a Hub repository exist for a queried codename?

    A matching repo is a *clue* (weight 0.20), never proof: community uploads
    reuse codenames. `ctx` carries the codename being probed.
    """
    items = json.loads(text)
    if not isinstance(items, list):
        return []
    probe = (ctx.get("probe") or "").lower()
    out: list[dict] = []
    # A codename must appear in the REPOSITORY NAME, not the author handle.
    # Observed in the wild: searching "iceman" returns repos by a user called
    # `iceman2434` about Tagalog POS tagging — clearly not the stealth model.
    # Matching on the author would manufacture false confidence.
    pat = re.compile(r"(?:^|[-_.]){0}(?:[-_.]|$)".format(re.escape(probe))) if probe else None
    for m in items[:8]:
        rid = m.get("id") or m.get("modelId") or ""
        if not rid:
            continue
        name = rid.split("/")[-1].lower()
        if pat and not pat.search(name):
            continue
        if not pat and probe and probe not in name:
            continue
        author = rid.split("/")[0] if "/" in rid else ""
        out.append(obs(
            source_id="huggingface_models", provider="huggingface",
            provider_model_id=rid, advertised_name=rid, canonical_slug=rid,
            developer=author, open_weights=True,
            notes=f"hub probe for '{probe}': downloads={m.get('downloads')} "
                  f"created={m.get('createdAt')}",
            evidence=[{"kind": "HUB_EXISTENCE_PROBE",
                       "claim": f"Hub repository '{rid}' matches codename '{probe}'",
                       "detail": {"developer": author, "repo": rid},
                       "url": f"https://huggingface.co/{rid}"}],
            raw={"id": rid, "downloads": m.get("downloads"),
                 "created": m.get("createdAt"), "tags": m.get("tags", [])[:12]}))
    return out


def swebench(text: str, ctx: dict) -> list[dict]:
    tables = util.html_tables(text)
    if not tables:
        raise ValueError("no leaderboard table in static HTML")
    out: list[dict] = []
    for tbl in tables:
        if not tbl or not any("model" in " ".join(r).lower() for r in tbl[:1]):
            continue
        for row in tbl[1:]:
            if len(row) < 2 or not row[0]:
                continue
            pct = re.search(r"(\d{1,2}(?:\.\d+)?)\s*%", " ".join(row))
            if not pct:
                continue
            out.append(obs(source_id="swebench", provider="benchmark",
                           provider_model_id=row[0], advertised_name=row[0],
                           notes=f"SWE-bench resolved {pct.group(1)}%",
                           raw={"model": row[0], "resolved": float(pct.group(1))}))
        if out:
            break
    return out


def artificialanalysis(text: str, ctx: dict) -> list[dict]:
    """Only succeeds when a static JSON payload is embedded."""
    m = re.search(r"<script[^>]+type=\"application/json\"[^>]*>(.*?)</script>", text, flags=re.S)
    if not m:
        raise ValueError("no embedded JSON payload (client-rendered page)")
    try:
        blob = json.loads(m.group(1))
    except ValueError as exc:
        raise ValueError(f"embedded JSON unreadable: {exc}") from exc
    if not isinstance(blob, (dict, list)):
        raise ValueError("unexpected embedded payload")
    return []


def github_releases(text: str, ctx: dict) -> list[dict]:
    items = json.loads(text)
    if not isinstance(items, list):
        return []
    out: list[dict] = []
    for rel in items[:5]:
        tag = rel.get("tag_name") or rel.get("name") or ""
        body = (rel.get("body") or "")[:400]
        if not tag:
            continue
        out.append(obs(source_id="github_api", provider=ctx.get("repo", "github"),
                       provider_model_id=f"{ctx.get('repo','repo')}@{tag}",
                       advertised_name=f"{ctx.get('repo','repo')} {tag}",
                       notes=f"release {tag}: {util.strip_html(body)[:200]}",
                       evidence=[{"kind": "CIRCUMSTANTIAL_TIMING",
                                  "claim": f"{ctx.get('repo')} released {tag}",
                                  "detail": {"tag": tag},
                                  "url": rel.get("html_url") or ""}]))
    return out


ADAPTERS: dict[str, Callable[[str, dict], list[dict]]] = {
    "opencode_zen": opencode_zen,
    "openrouter": openrouter,
    "llmroster": llmroster,
    "llmroster_feed": llmroster_feed,
    "artificialwatch": artificialwatch,
    "llms_free": llms_free,
    "huggingface": huggingface,
    "swebench": swebench,
    "artificialanalysis": artificialanalysis,
    "github_releases": github_releases,
}
