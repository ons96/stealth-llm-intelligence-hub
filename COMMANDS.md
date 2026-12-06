# The two commands you actually need

Both work in any Freebuff Cloud session, in Termux on Android, or in this
repository's own GitHub Actions runners. Copy-paste as-is.

---

## COMMAND A - refresh all research data (zero inference, zero quota)

```bash
# scan every source, write the durable export, rebuild the dashboard
python -m sleuth discover && python -m sleuth export && python -m sleuth site
```

What it does:

1. Scans every public source (catalogues, free rosters, stealth-model trackers,
   GitHub releases) and records new / changed / removed models.
2. Recomputes identity evidence, the testing queue and the provider matrix.
3. Writes the durable JSON export and regenerates the mobile dashboard.
4. **Sends no model requests and reads no API keys.** It cannot consume quota,
   because it never speaks to an inference endpoint.

Add the probe flag to also run the opt-in Hugging Face identity probe (max 6 lookups):

```bash
# same as A, plus six Hugging Face codename lookups
python -m sleuth discover --force --probe && python -m sleuth export && python -m sleuth site
```

---

## COMMAND B - benchmark the highest-priority untested stealth models

```bash
# preflight only: prints the plan and sends nothing
python -m sleuth bench next --level l1 --limit 2 --max-requests 8 --max-tokens 8000
```

Run it once exactly like that: it prints the exact plan (model, deployment,
prompts, request and token ceilings, cost = zero) and sends nothing. When the
plan looks right, add the authorize flag:

```bash
# the only form that sends requests, and only to verified-free deployments
python -m sleuth bench next --level l1 --limit 2 --max-requests 8 --max-tokens 8000 --authorize
```

What it does:

1. Picks the highest-priority models that (a) have a verified **free**
   deployment and (b) are not already tested recently.
2. Re-checks the FREE_ONLY gates for each one - a paid deployment is refused,
   not fallback-priced.
3. Prints the plan and budget, then (only when authorized) sends the prompts.
4. Grades every answer deterministically (no LLM judge), stores results, updates
   the quota ledger, rebuilds the dashboard.

For a single model with the two-phase token confirmation:

```bash
# phase 1: build the plan and print its token
python -m sleuth bench plan --model stealth-tinsel-alpha --level l1

# phase 2: repeat the same command with the token it printed
python -m sleuth bench run --model stealth-tinsel-alpha --level l1 --confirm TOKEN
```

### Requirements for Command B

An API key for a provider that hosts a **free** model, in an environment
variable - never in a file:

```bash
# one of these, depending on which free provider you have an account with
export OPENROUTER_API_KEY=...
```

Check what is available and how much of today's free quota is left:

```bash
# free quota, our soft cap, and what is left today
python -m sleuth quota
```

Without a key, Command B still runs, prints the plan, and records the attempt as
a no_key run - it sends nothing.
