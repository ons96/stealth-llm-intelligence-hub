"""Central configuration and paths.

Everything is file-system relative so the project can run unchanged on
GitHub Actions, in Freebuff Cloud, or on an Android terminal via Termux.
"""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
ROOT = PACKAGE_DIR.parent

DATA_DIR = ROOT / "data"
EXPORT_DIR = DATA_DIR / "export"
CACHE_DIR = ROOT / ".cache" / "http"
BENCH_DIR = DATA_DIR / "benchmarks"
SITE_DIR = ROOT / "docs"
CONFIG_DIR = ROOT / "config"

DB_PATH = Path(os.environ.get("SLEUTH_DB", DATA_DIR / "hub.sqlite"))

# ---------------------------------------------------------------- FREE_ONLY --
# There is no code path in this project that spends money. This flag exists so
# that an accidental future regression fails loudly instead of silently.
FREE_ONLY = os.environ.get("SLEUTH_FREE_ONLY", "1") != "0"

# What we refuse to spend, in any currency, ever.
MAX_ALLOWED_PRICE_PER_MTOK = 0.0

# ------------------------------------------------------------- HTTP POLICY --
USER_AGENT = os.environ.get(
    "SLEUTH_USER_AGENT",
    "stealth-llm-intelligence-hub/1.0 (+https://github.com/ons96/stealth-llm-intelligence-hub; research)",
)
HTTP_TIMEOUT = int(os.environ.get("SLEUTH_HTTP_TIMEOUT", "30"))
POLITE_DELAY_SECONDS = float(os.environ.get("SLEUTH_POLITE_DELAY", "1.5"))
HTTP_CACHE_TTL_SECONDS = int(os.environ.get("SLEUTH_HTTP_CACHE_TTL", str(6 * 3600)))

# --------------------------------------------------------- QUOTA PROTECTION --
# Fraction of a provider's published daily free quota we are willing to use in
# a single day. Deliberately below 1.0: we never exhaust free quotas.
DEFAULT_SOFT_CAP_FRACTION = float(os.environ.get("SLEUTH_SOFT_CAP_FRACTION", "0.5"))

# Hard ceilings applied to any single benchmark run unless raised explicitly.
DEFAULT_MAX_REQUESTS_PER_RUN = int(os.environ.get("SLEUTH_MAX_REQUESTS", "40"))
DEFAULT_MAX_TOKENS_PER_RUN = int(os.environ.get("SLEUTH_MAX_TOKENS", "60000"))

# ------------------------------------------------------------------ STATUS --
MODEL_STATUSES = (
    "NEW",
    "EXISTING",
    "NEEDS_IDENTITY_RESEARCH",
    "NEEDS_BENCHMARK",
    "PARTIALLY_TESTED",
    "TESTED",
    "STALE",
    "UNAVAILABLE",
)

IDENTITY_CLASSES = ("CONFIRMED", "HIGH CONFIDENCE", "PROBABLE", "UNKNOWN")

# Available on the dashboard: dimensions the ranking system understands.
DIMENSIONS = (
    "reasoning",
    "math",
    "coding",
    "debugging",
    "instruction_following",
    "structured_output",
    "context_retrieval",
    "tool_calling",
    "agentic",
)

DEFAULT_WEIGHTS = {
    "agentic": 0.30,
    "reasoning": 0.20,
    "coding": 0.20,
    "instruction_following": 0.10,
    "math": 0.10,
    "context_retrieval": 0.10,
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, EXPORT_DIR, CACHE_DIR, BENCH_DIR, SITE_DIR, CONFIG_DIR):
        d.mkdir(parents=True, exist_ok=True)
