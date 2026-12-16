# Stealth LLM Intelligence Hub

Autonomous discovery, identity tracking and **zero-cost** benchmarking of stealth
and anonymous LLMs — the models that appear on a gateway with a codename like
`big-pickle`, `tinsel-alpha` or `seaglass-alpha` and no published identity.

Built to run entirely from a phone (Termux), Freebuff Cloud and GitHub Actions,
for **$0**. No paid APIs, no subscriptions, no hosting bills, no GPU, no Docker,
no third-party Python packages.

**The two commands you need** are in [COMMANDS.md](COMMANDS.md).

---

## What it actually does

| Capability | Status |
|---|---|
| Discover models across 6 live sources | **working** — 425 models, 605 deployments on the reference run |
| Separate models from deployments (one model, many hosts) | **working** |
| Deduplicate aliases across providers | **working** — 1,488 aliases resolved |
| Track identity evidence with graded confidence | **working** — 142 evidence records |
| Detect and preserve removals / renames | **working** — append-only history |
| Deployment change alerts | **working** - daily digest posted to the alert issue when deployments appear, disappear or change |
| Persistent, explainable testing queue | **working** |
| Free-only API gate before any request | **working** — three independent gates |
| Deterministic benchmark grading (no LLM judge) | **working** — 8 graders, 28 prompts |
| Free-quota ledger and soft caps | **working** |
| Rankings + FREE VALUE scoring with confidence | **working** |
| Published frontier baseline collection | **working** — 60 SWE-bench results |
| Mobile dashboard, static, no server needed | **working** |
| Daily / weekly scheduled maintenance | **working** — zero inference |

## What it deliberately does not do

* Never calls a paid model, never falls back to one, never starts a trial.
* Never benchmarks during discovery, and never benchmarks on a schedule.
* Never sends a request without a verified-free deployment **and** an explicit
  authorization flag **and** a budget.
* Never exhausts a free quota: runs are capped at 50% of the published daily
  quota by default.
* Never uses an LLM as a judge.
* Never claims a model's identity from behavioural similarity alone.

---

## Quick start

```bash
git clone https://github.com/ons96/stealth-llm-intelligence-hub
cd stealth-llm-intelligence-hub

python -m sleuth discover      # scan sources (no inference, no keys needed)
python -m sleuth site          # build the dashboard
python -m sleuth serve         # open it at http://localhost:3000
```

That is the whole setup. There is nothing to install — Python 3.11+ and its
standard library are the only requirements.

On a fresh clone the index is empty; `import` rebuilds it from the committed
JSON. `discover` populates it from the network.

---

## The two commands

```bash
# A — refresh all research data. Zero inference, zero quota, no API key.
python -m sleuth discover && python -m sleuth export && python -m sleuth site

# B — screen the highest-priority untested stealth models on verified free APIs.
python -m sleuth bench next --level l1 --limit 2 --max-requests 8 --max-tokens 8000 --authorize
```

Run B **without** `--authorize` first: it prints the exact plan and sends
nothing. Full detail and the single-model two-phase-token variant are in
[COMMANDS.md](COMMANDS.md).

---

## How it is put together

```
sleuth/
  config.py       free-only flag, ceilings, paths
  util.py         polite cached HTTP, HTML/markdown parsing, normalisation
  db.py           SQLite schema (14 tables); JSON export is the durable truth
  sources.py      source catalogue: what each source gives, its limits, its adapter
  adapters.py     one parser per source, each returns uniform observations
  registry.py     canonical ids, alias index, deduplication, non-destructive merge
  identity.py     evidence kinds, weighting, confidence classes
  discover.py     scan engine + change detection + Hugging Face identity probe
  queue.py        testing queue: statuses and auditable priorities
  freeguard.py    the three FREE_ONLY gates, quota ledger, budgets
  providers.py    per-provider free-quota knowledge with provenance
  frontier.py     published benchmark references (never invents numbers)
  rankings.py     dimension scores, Wilson intervals, FREE VALUE formula
  report.py       static mobile dashboard generator
  server.py       local static server
  cli.py          the command line
  bench/
    suites.py     versioned prompts with answer keys (L1: 8, L2: 17, L3: 3)
    graders.py    8 deterministic graders, no LLM judge
    runner.py     plan -> authorize -> execute -> grade -> store
data/
  export/*.json   committed, diffable, restores the database exactly
docs/             generated dashboard (served by GitHub Pages)
tests/            57 tests, stdlib unittest
```

### Models are not deployments

The same underlying model can be served by OpenCode Zen, OpenRouter, Nous Portal,
Groq, NVIDIA NIM and Hugging Face with different limits, prices and behaviour:

```
model  stealth-tinsel-alpha        (one canonical identity)
 ├── deployment  opencode_zen / tinsel-alpha-free   free, 1M ctx
 ├── deployment  openrouter  / stealth/tinsel-alpha free, 1M ctx
 └── deployment  nous_portal / ...                  free
```

Performance is always stored per deployment. Individual measurements are never
folded into a single model score without keeping the originals.

### Identity confidence

Evidence is graded by kind and combined as `1 − Π(1 − wᵢ)`:

| Kind | Weight |
|---|---|
| Official developer/provider announcement | 1.00 |
| Provider publishes a canonical mapping | 0.90 |
| Official model card / release notes | 0.80 |
| Independent investigative reconstruction | 0.55 |
| Provider merged usage/telemetry | 0.50 |
| Benchmark-profile similarity | 0.25 |
| A Hub repository matches the codename | 0.20 |
| Response-style similarity | 0.15 |
| Community claim / timing coincidence | 0.10 |
| *Free-tier listing* | **0.00 (excluded)** |

Classes: `CONFIRMED` (≥0.90 **and** authoritative, or a provider mapping
corroborated by an independent source), `HIGH CONFIDENCE` (≥0.65), `PROBABLE`
(≥0.35), `UNKNOWN`.

Two rules keep this honest, both learned from real data during development:

* A provider `canonical_id` alone is **HIGH CONFIDENCE**, not proof — the
  provider could be wrong or the name could be marketing.
* Repeated weak signals are **one** signal. Searching the Hub for `iceman` once
  returned five repositories by an unrelated user named `iceman2434` (Tagalog
  part-of-speech tagging); counting them separately produced a false
  "HIGH CONFIDENCE". They are now aggregated into a single 0.20 clue, matched
  against the repository *name* only, and capped at `PROBABLE`.

### FREE_ONLY: three independent gates

1. **Static** — the deployment must be recorded free with price `0/0`, and
   `FREE_ONLY` must be on. Disabling the flag makes the guard *more* strict,
   never less.
2. **Budget** — per-run request/token ceilings, plus a soft cap at 50% of the
   provider's published daily free quota.
3. **Consent** — `--authorize`, or a per-run token derived from the plan that
   you must copy from the preflight output.

`freeguard.assert_free()` is the only path to a socket and it is re-checked
immediately before the first request.

### FREE VALUE

Best-for-free is not the same as best. The score is a documented weighted sum,
not a black box:

```
free_value = 100 × (0.50·capability + 0.15·quota + 0.15·reliability
                    + 0.10·speed + 0.10·efficiency)
```

`capability` is the weighted benchmark composite (default weights: agentic 30%,
reasoning 20%, coding 20%, instruction-following 10%, maths 10%, long-context
10%). `quota` is generous free headroom — an *unpublished* quota scores 0.4 and
can never reach 1.0. `reliability` uses the Wilson lower bound, so a model with
five lucky passes cannot outrank a thoroughly tested one. Unmeasured models are
excluded from the board entirely.

Change the weights:

```bash
python -m sleuth weights agentic=0.4 reasoning=0.2 coding=0.2 \
  instruction_following=0.1 math=0.05 context_retrieval=0.05
```

---

## Sources

| Source | Provides | Method | Free | Limitations |
|---|---|---|---|---|
| OpenCode Zen `/zen/v1/models` | ids, **canonical_id**, pricing, limits, capabilities | JSON | yes | `canonical_id` is provider-asserted |
| OpenRouter `/api/v1/models` | ids, pricing, context, modalities, canonical slug | JSON | yes | free listing ≠ free capacity |
| ArtificialWatch stealth tracker | codename → revealed model + lab | HTML tables | yes | third-party reconstruction |
| Free LLM Roster (GitHub raw) | daily-verified zero-cost models | markdown | yes | three providers only |
| LLM Roster RSS | additions/removals per day | RSS | yes | change events only |
| LLMs.free | verified free providers + limits | HTML | yes | provider-level, not per model |
| Hugging Face Hub API | repo existence for codename probes | JSON | yes | on-demand only, max 6/run |
| SWE-bench | published resolved-rate leaderboard | HTML | yes | nicknamed agent entries |
| GitHub API | provider releases/changelogs | JSON | yes | 60 req/h anonymous |
| LMArena | human-preference Elo | HTML | yes | **403 to non-browser clients** — import manually |
| Artificial Analysis | intelligence/speed indices | HTML | yes | **client-rendered** — import manually |

Not integrated, and why:

* **artificialwatch/StealthModels.com**, **Kilo**, **Nous Research**, **NVIDIA NIM**,
  **Groq console** — no anonymous structured catalogue; NIM/Groq require an
  account, Kilo/Nous are client-rendered apps. Tracked as sources, contributed no
  rows. Groq/Nous availability is corroborated indirectly through the roster.
* **f24-sales.com** — no machine-readable free-model catalogue found; monitored only.

Missing a published baseline:

```bash
python -m sleuth frontier import --file my-results.json
# {"results":[{"model_label":"GPT-5.4","benchmark":"lmarena_elo","value":1421,
#              "kind":"published","as_of":"2026-12-01","url":"https://..."}]}
```

---

## Benchmarking

Three tiers, all versioned; results from different suite versions are never
mixed.

| Level | Prompts | Purpose | Cost on a free tier |
|---|---|---|---|
| 0 | 0 | Discovery only | nothing — no inference |
| 1 | 8 | Screening: reasoning, maths, coding, debugging, instruction-following, structured output, context retrieval, tool choice | a few thousand tokens |
| 2 | 17 | Competitive evaluation: multi-step maths, harder coding, hidden-test debugging, longer context, tool discipline | ~10–20k tokens |
| 3 | 3 | Agentic repository tasks graded by executable hidden tests | ~2k tokens |

Graders are pure functions: `exact`, `numeric`, `choice`, `json_schema`,
`code_exec` (sandboxed subprocess, `-I`, no network, timeout), `tool_call`,
`contains_all`, `exact_set`. Prompts are synthetic; no private data is ever sent.

Stored per result: score, pass/fail, grader reason, output hash, excerpt,
latency, tokens in/out, suite version, timestamp. Previous results are never
overwritten — a re-run adds rows and the newest per (suite, prompt) is used.

---

## Operations

```bash
python -m sleuth discover [--only SOURCE] [--force] [--probe]   # scan
python -m sleuth site                                            # rebuild dashboard
python -m sleuth serve --port 3000                               # local preview
python -m sleuth models [--stealth] [--status NEEDS_BENCHMARK]    # list
python -m sleuth show stealth-tinsel-alpha                       # full detail
python -m sleuth queue [--status PARTIALLY_TESTED]               # testing queue
python -m sleuth bench plan  --model M --level l1                # print plan + token
python -m sleuth bench run   --model M --level l1 --confirm TOKEN
python -m sleuth bench next  --level l1 [--authorize]            # batch screening
python -m sleuth quota                                           # free quota ledger
python -m sleuth rank [--board overall|free_value|coding|...]
python -m sleuth weights [agentic=0.4 ...]
python -m sleuth frontier [list|refresh|import --file F]
python -m sleuth export | import | backup                        # data safety
python -m sleuth validate                                        # invariants
python -m sleuth selftest                                        # 57 tests
```

### Adding an API key safely

Never in a file, never in a commit. Environment variable or CI secret only:

```bash
export OPENROUTER_API_KEY=...        # or OPENCODE_ZEN_API_KEY, GROQ_API_KEY,
                                     #    NOUS_API_KEY, NVIDIA_API_KEY, HF_TOKEN
```

In GitHub Actions: *Settings → Secrets and variables → Actions → New repository
secret*, named exactly as above. Benchmarking is never run on a schedule, so a
secret is only read by a manual `workflow_dispatch` run that explicitly passes
`--authorize`.

### Data safety

```bash
python -m sleuth export     # data/export/*.json  <- commit this
python -m sleuth import     # rebuild the SQLite index from it
python -m sleuth backup     # data/backup-YYYY-MM-DD.tar.gz (gitignored)
```

The SQLite file is disposable and gitignored; the JSON export is the source of
truth and round-trips losslessly (there is a test that proves it byte-for-byte
per table).

### Automation

| Workflow | Schedule | Inference |
|---|---|---|
| `daily-discovery.yml` | 06:17 UTC daily | none (posts a change digest to the "Stealth hub deployment alerts" issue when the deployment set changes) |
| `weekly-maintenance.yml` | Mondays 07:23 UTC | none |
| `pages.yml` | on `docs/**` change | none |

Both jobs run `import -> discover -> validate -> export -> commit`. Free for
public repositories.

**One-time step:** *Settings -> Pages -> Source: GitHub Actions*. The workflow
attempts to enable Pages automatically; if your account policy blocks that, the
toggle above is the only manual action needed.

---

## Router feed

Routers can consume `data/export/deployments.json` and `models.json` directly.
Field definitions, freshness rules and ownership boundary: [ROUTER-FEED.md](ROUTER-FEED.md).

## Data model

`models` (canonical identity) · `aliases` · `deployments` (per host) ·
`evidence` · `model_history` (append-only) · `sources` · `scan_runs` · `queue` ·
`quota_ledger` · `bench_suites` · `bench_runs` · `bench_results` · `fingerprints`
· `frontier` · `settings`

Every model change writes a `model_history` row. A deployment that disappears is
marked `removed`, never deleted. A merge moves aliases, evidence and deployments
to the surviving model and retires the other.

---

## Known limitations

1. **No measured results ship in this repository.** Measuring requires you to add
   one free API key and run Command B with `--authorize`; that is deliberate, so
   no quota is spent on your behalf. Rankings are empty until then.
2. **LMArena and Artificial Analysis need manual import** (403 / client-rendered).
   SWE-bench is collected automatically.
3. **Stealth identification is only as good as public reporting.** ArtificialWatch
   is investigative journalism: graded `PROBABLE` unless a provider mapping
   corroborates it.
4. **Free rosters churn weekly.** Treat `availability` as "was true at last scan",
   and check `last_verified`.
5. **Quotas are partly unpublished.** OpenCode Zen and Nous publish no hard daily
   number; those rows show `unpublished` and use conservative ceilings.
6. **Level 3 is synthetic.** Real SWE-bench subsets do not fit a free runner; the
   three bundled tasks measure the same behaviours (task completion, hidden
   tests, error paths) at a fraction of the cost.
7. **Deployment counts include paid entries.** 546 of the 605 reference
   deployments are paid: they are recorded so availability is complete, and are
   hard-blocked from ever being called.

## Boundary with sibling indexes

Ownership split, to stop duplicate collectors:

| Repo | Owns |
|---|---|
| `stealth-llm-intelligence-hub` (this repo) | Model identity: codename-to-model resolution, deployment tracking, identity evidence, deterministic benchmarking |
| `free-llm-index` | Provider index and public leaderboard scraping (2x/day) |
| `free-llm-provider-research` | Source-verified provider research notes |

Rule: if the question is "what is this codename really?", it belongs here.
If the question is "which providers list it and at what rank?", it belongs
in `free-llm-index`. Provider-signup and key work belongs in neither; see
`llm-provider-manager`.

---

## Next improvements worth making

1. Add a `--judge` free-model grader for open-ended prompts, gated behind the
   same authorization and clearly labelled as non-deterministic.
2. Fingerprint a known-model reference suite so unknown models can be *compared*
   (never claimed) against reference profiles.
3. Publish the dashboard as a PWA so it installs on Android with offline data.
4. Add a Level-2.5 "SWE-bench Lite mini" with 10 real, small repository tasks.
5. Track per-provider latency history to detect a stealth model silently changing
   underneath its codename.

## Licence

MIT.
