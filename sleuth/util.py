"""Small, dependency-free helpers: HTTP, parsing, normalisation, time."""

from __future__ import annotations

import hashlib
import html as html_mod
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from . import config


# ------------------------------------------------------------------- time ---
def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def sha(text: str, n: int = 16) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:n]


# ------------------------------------------------------------------- HTTP ---
class FetchResult:
    __slots__ = ("url", "status", "text", "headers", "error", "cached", "fetched_at")

    def __init__(self, url: str, status: int = 0, text: str = "", headers: dict | None = None,
                 error: str | None = None, cached: bool = False):
        self.url = url
        self.status = status
        self.text = text
        self.headers = headers or {}
        self.error = error
        self.cached = cached
        self.fetched_at = utcnow()

    @property
    def ok(self) -> bool:
        return self.status == 200 and self.error is None

    def json(self) -> Any:
        return json.loads(self.text)


_last_hit: dict[str, float] = {}


def _cache_path(url: str) -> "Path":
    return config.CACHE_DIR / (sha(url, 40) + ".json")


def fetch(url: str, *, cache_ttl: int | None = None, force: bool = False,
          headers: dict | None = None) -> FetchResult:
    """Polite, cached GET.

    Caching matters: GitHub Actions runs daily and we must be a respectful
    consumer of the sources we depend on. A cached response also lets the
    whole pipeline run offline in tests (`SLEUTH_OFFLINE=1`).
    """
    ttl = config.HTTP_CACHE_TTL_SECONDS if cache_ttl is None else cache_ttl
    cp = _cache_path(url)

    if not force and cp.exists() and ttl > 0:
        try:
            blob = json.loads(cp.read_text(encoding="utf-8"))
            age = time.time() - blob.get("_ts", 0)
            if age < ttl:
                return FetchResult(url, blob["status"], blob["text"], blob.get("headers", {}),
                                   cached=True)
        except (ValueError, KeyError):
            pass

    if __import__("os").environ.get("SLEUTH_OFFLINE") == "1":
        return FetchResult(url, 0, "", {}, error="offline mode (SLEUTH_OFFLINE=1)")

    host = re.sub(r"^https?://([^/]+).*", r"\1", url)
    last = _last_hit.get(host, 0.0)
    gap = time.time() - last
    if gap < config.POLITE_DELAY_SECONDS:
        time.sleep(config.POLITE_DELAY_SECONDS - gap)

    req_headers = {"User-Agent": config.USER_AGENT, "Accept": "*/*"}
    if headers:
        req_headers.update(headers)

    result: FetchResult
    try:
        req = urllib.request.Request(url, headers=req_headers)
        with urllib.request.urlopen(req, timeout=config.HTTP_TIMEOUT) as resp:
            raw = resp.read()
            status = resp.status
            hdrs = {k.lower(): v for k, v in resp.headers.items()}
        text = raw.decode("utf-8", "replace")
        result = FetchResult(url, status, text, hdrs)
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - best effort only
            pass
        result = FetchResult(url, exc.code, body, dict(exc.headers or {}),
                             error=f"HTTP {exc.code}")
    except Exception as exc:  # noqa: BLE001 - network stack of last resort
        result = FetchResult(url, 0, "", {}, error=f"{type(exc).__name__}: {exc}")
    finally:
        _last_hit[host] = time.time()

    if result.ok:
        try:
            cp.parent.mkdir(parents=True, exist_ok=True)
            cp.write_text(json.dumps({"_ts": time.time(), "url": url, "status": result.status,
                                      "text": result.text, "headers": result.headers}),
                          encoding="utf-8")
        except OSError:
            pass
    return result


# ----------------------------------------------------------- normalisation ---
def norm_key(value: str) -> str:
    """Collapse a model identifier to a comparison key.

    Handles the many ways vendors spell the same thing: `:free` suffixes,
    `-free` suffixes, `~` alias prefixes, vendor prefixes, punctuation.
    """
    if not value:
        return ""
    s = value.strip().lower()
    s = s.lstrip("~")
    s = re.sub(r":free$", "", s)
    s = re.sub(r"[-_/\s]free$", "", s)
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    return s


def model_slug(value: str) -> str:
    """Last path segment: `google/gemma-4-31b-it` -> `gemma-4-31b-it`."""
    return norm_key(value.split("/")[-1]) if value else ""


def strip_html(raw: str) -> str:
    raw = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    raw = re.sub(r"<br\s*/?>", "\n", raw, flags=re.I)
    raw = re.sub(r"</(p|div|li|tr|h[1-6])>", "\n", raw, flags=re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return html_mod.unescape(re.sub(r"[ \t]+", " ", raw))


def html_tables(raw: str) -> list[list[list[str]]]:
    """Return every <table> as rows of cell texts (tags stripped)."""
    tables: list[list[list[str]]] = []
    for tbl in re.findall(r"<table\b.*?</table>", raw, flags=re.S | re.I):
        rows: list[list[str]] = []
        for tr in re.findall(r"<tr\b.*?</tr>", tbl, flags=re.S | re.I):
            cells = re.findall(r"<t[dh]\b.*?</t[dh]>", tr, flags=re.S | re.I)
            rows.append([strip_html(c).strip() for c in cells])
        if rows:
            tables.append(rows)
    return tables


def html_tables_cells(raw: str) -> list[list[list[str]]]:
    """Like html_tables but keeps *inline* element boundaries.

    Needed where a cell concatenates two semantic values without a separator,
    e.g. ArtificialWatch's "Inkling 2 Small" + "Thinking Machines".
    """
    tables: list[list[list[str]]] = []
    for tbl in re.findall(r"<table\b.*?</table>", raw, flags=re.S | re.I):
        rows: list[list[list[str]]] = []
        for tr in re.findall(r"<tr\b.*?</tr>", tbl, flags=re.S | re.I):
            cells = re.findall(r"<t[dh]\b.*?</t[dh]>", tr, flags=re.S | re.I)
            parsed = []
            for c in cells:
                inner = re.sub(r"^<t[dh]\b[^>]*>|</t[dh]>$", "", c, flags=re.I)
                parts: list[str] = []
                for node in re.findall(r"<(span|em|strong|b|i|small|code|a)\b[^>]*>(.*?)</\1>",
                                       inner, flags=re.S | re.I):
                    t = strip_html(node[1]).strip()
                    if t:
                        parts.append(t)
                if not parts:
                    parts = [strip_html(inner).strip()]
                parsed.append(parts)
            rows.append(parsed)  # type: ignore[arg-type]
        if rows:
            tables.append(rows)  # type: ignore[arg-type]
    return tables  # type: ignore[return-value]


def markdown_table(text: str) -> list[dict[str, str]]:
    """Parse the first GitHub-flavoured markdown table into dict rows."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        if i + 1 >= len(lines) or not re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            continue
        header = [c.strip() for c in line.strip().strip("|").split("|")]
        out: list[dict[str, str]] = []
        for row in lines[i + 2:]:
            if not row.strip().startswith("|"):
                break
            cells = [c.strip() for c in row.strip().strip("|").split("|")]
            if len(cells) < len(header):
                cells += [""] * (len(header) - len(cells))
            out.append(dict(zip(header, cells)))
        return out
    return []


def first_link(cell: str) -> str | None:
    m = re.search(r"\((https?://[^)]+)\)", cell) or re.search(r"(https?://\S+)", cell)
    return m.group(1) if m else None


def code_span(cell: str) -> str | None:
    m = re.search(r"`([^`]+)`", cell)
    return m.group(1) if m else None


def parse_ctx_tokens(text: str) -> int | None:
    """'262k' / '1048k' / '1M' / '8192' -> integer tokens."""
    if not text:
        return None
    m = re.search(r"([\d.]+)\s*([kKmM])", text)
    if m:
        val = float(m.group(1))
        return int(val * (1000 if m.group(2).lower() == "k" else 1_000_000))
    m = re.search(r"\b(\d{3,})\b", text)
    return int(m.group(1)) if m else None


def fmt_int(n: int | None) -> str:
    return "\u2014" if n is None else f"{n:,}"
