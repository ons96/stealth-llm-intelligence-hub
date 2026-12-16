# Router feed: deployment availability and identity export

Status: contract v1, 2026-12-16. Task-board #1512.

The hub publishes deployment state for routers (gateway #1411, semantic
outcomes #1486). The gateway owns routing decisions; the hub owns model
identity, availability and limits. Integration code lands in #1411 slices,
not here.

## Source files

Committed in this repo after every daily discovery run:

- `data/export/deployments.json` - list of deployment rows.
- `data/export/models.json` - canonical model rows, including
  `identity_confidence` and `identity_score`.
- `data/export/meta.json` - export format and version.
- `data/export/evidence.json` - identity evidence rows, for drill-down.

No live endpoint is needed. A consumer can read the repo checkout or fetch
`https://raw.githubusercontent.com/ons96/stealth-llm-intelligence-hub/main/data/export/deployments.json`.
Payloads are small enough (about 665 rows) to poll daily.

## Deployment row (v1)

| field | type | router use |
|---|---|---|
| `id` | string | stable deployment key |
| `model_id` | string | join key to models.json |
| `provider` | string | gateway provider name, e.g. `openrouter` |
| `endpoint` | string | base URL |
| `provider_model_id` | string | model name to send on the wire |
| `availability` | string | route only when `available` |
| `free` | 0/1 | route only when `1` |
| `price_in_per_mtok`, `price_out_per_mtok` | number | must be 0 for free tiers |
| `context_limit`, `output_limit` | int or null | context guard |
| `rpm_limit`, `tpm_limit` | int or null | rate guard, null = unpublished |
| `supports_tools`, `supports_streaming` | 0/1 | capability check |
| `requires_card` | 0/1 | skip when 1 unless owner allows |
| `last_verified` | timestamp | freshness check |
| `first_seen`, `last_seen` | timestamp | audit trail |

## Suggested router rules

1. Route only when `availability == "available"`, `free == 1`, and both
   prices are 0.
2. Drop a deployment from the routing pool when it is `removed`, or when
   `last_verified` is older than the freshness window (suggest 48 hours).
3. Use `models.json` `identity_confidence` only as a label. Never block a
   deployment for low identity confidence; identity is not availability.
4. Treat `rpm_limit == null` or `tpm_limit == null` as unpublished: keep the
   router's own conservative limit.
5. Never route to a deployment absent from the feed. Absence means unknown.

## Versioning and ownership

- `meta.json` `format` is `stealth-llm-intelligence-hub/export`, `version` 1.
- Fields are added, not renamed. A breaking change bumps `version` and is
  announced in the task-board issue.
- Boundary: hub answers "what is this codename, where is it served, is it
  free and alive?". Gateway answers "which deployment should this request
  use?". Provider signup and keys belong to `llm-provider-manager`.
