"""Provider metadata and free-quota knowledge.

Values are recorded with an explicit provenance: `published` (read from provider
documentation, cite the URL), `estimated`, or `unknown`. The FREE_ONLY guard
refuses to send traffic to any provider whose cost is not exactly zero.
"""

from __future__ import annotations

# daily_quota / rpm_limit: None means "not published as a hard per-model number".
QUOTA_METADATA: dict[str, dict] = {
    "opencode_zen": {
        "label": "OpenCode Zen",
        "endpoint": "https://opencode.ai/inference/openai/v1",
        "requires_card": 0,
        "daily_quota": None,
        "rpm_limit": None,
        "quota_provenance": "unpublished",
        "free_models_url": "https://opencode.ai/zen/v1/models",
        "key_env": "OPENCODE_ZEN_API_KEY",
        "notes": "Per-model price is published on the catalogue endpoint; the models priced 0/0 "
                 "are the only ones this project will ever call. Free tiers may retain prompts "
                 "for training.",
    },
    "openrouter": {
        "label": "OpenRouter",
        "endpoint": "https://openrouter.ai/api/v1",
        "requires_card": 0,
        "daily_quota": 50,
        "rpm_limit": 20,
        "quota_provenance": "published (free-tier: 20 req/min, 50 free requests/day at 1000 "
                            "credits total; account-level, can change)",
        "free_models_url": "https://openrouter.ai/api/v1/models",
        "key_env": "OPENROUTER_API_KEY",
        "notes": "Free variants are suffixed ':free'. Limits are account-level and apply across "
                 "all free models, not per model.",
    },
    "nous_portal": {
        "label": "Nous Portal",
        "endpoint": "https://inference.nousresearch.com/v1",
        "requires_card": 0,
        "daily_quota": None,
        "rpm_limit": None,
        "quota_provenance": "unpublished",
        "free_models_url": None,
        "key_env": "NOUS_API_KEY",
        "notes": "Free tier exists per third-party roster; per-key limits are not published.",
    },
    "groq": {
        "label": "Groq",
        "endpoint": "https://api.groq.com/openai/v1",
        "requires_card": 0,
        "daily_quota": None,
        "rpm_limit": 30,
        "quota_provenance": "published per model (free tier: ~30 req/min, 1000 req/day on "
                            "small models); model-level detail varies",
        "free_models_url": "https://console.groq.com/docs/models",
        "key_env": "GROQ_API_KEY",
        "notes": "Model list endpoint requires a key, so catalogue scanning is limited.",
    },
    "nvidia_nim": {
        "label": "NVIDIA NIM",
        "endpoint": "https://integrate.api.nvidia.com/v1",
        "requires_card": 0,
        "daily_quota": None,
        "rpm_limit": None,
        "quota_provenance": "published on build.nvidia.com (credit-based free tier)",
        "free_models_url": None,
        "key_env": "NVIDIA_API_KEY",
        "notes": "Requires an NVIDIA account; limits shown in the console.",
    },
    "huggingface": {
        "label": "Hugging Face Inference Providers",
        "endpoint": "https://router.huggingface.co/v1",
        "requires_card": 0,
        "daily_quota": None,
        "rpm_limit": None,
        "quota_provenance": "published (monthly included credits for free accounts)",
        "free_models_url": "https://huggingface.co/models",
        "key_env": "HF_TOKEN",
        "notes": "Credits are metered; this project only calls models explicitly marked free "
                 "and zero-priced in our own deployment table.",
    },
    "kilo": {
        "label": "Kilo",
        "endpoint": None,
        "requires_card": None,
        "daily_quota": None,
        "rpm_limit": None,
        "quota_provenance": "unknown",
        "free_models_url": None,
        "key_env": "KILO_API_KEY",
        "notes": "No public JSON catalogue identified; not called.",
    },
    "benchmark": {
        "label": "Benchmark source (no inference)",
        "endpoint": None, "requires_card": None, "daily_quota": None, "rpm_limit": None,
        "quota_provenance": "n/a", "free_models_url": None, "key_env": None,
        "notes": "Published results only.",
    },
}

# Which OpenAI-compatible providers this project can actually call.
CALLABLE = ("openrouter", "opencode_zen", "groq", "nous_portal", "nvidia_nim", "huggingface")


def label(provider: str) -> str:
    return QUOTA_METADATA.get(provider, {}).get("label", provider)


def key_env(provider: str) -> str | None:
    return QUOTA_METADATA.get(provider, {}).get("key_env")


def endpoint(provider: str) -> str | None:
    return QUOTA_METADATA.get(provider, {}).get("endpoint")
