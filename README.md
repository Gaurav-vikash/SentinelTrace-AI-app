# SentinelTrace AI — Agentic Fraud Investigation Assistant

A portfolio-grade, interview-ready demo of an **agentic fraud investigation
copilot** that sits *downstream* of a primary ML fraud flagger. It investigates
flagged payment transactions end-to-end and emits a structured verdict —
`APPROVE` | `BLOCK` | `STEP_UP_AUTH` — backed by verifiable SQL facts,
citable policy/statutory rules, explicit conflict resolution, and a full
deterministic audit trail.

> **Design stance:** this is *not* an LLM wrapper. Every fact comes from
> parameterized, read-only SQLite queries or computed signals; every policy
> claim cites `data/policies.md#<ID>`; every report passes a guardrail
> validator that rejects ungrounded or unsafe wording. An optional LLM can
> only add narrative polish — it can never change a verdict.

## The problem (PayPal-scale pain points this addresses)

| Pain point | How SentinelTrace handles it |
|---|---|
| **Alert fatigue** — millions of flags/day, 15–30 min manual investigations | Tiered orchestration: `FAST_PATH` → `STANDARD_INVESTIGATION` → `DEEP_AUDIT`. Cheap deterministic checks run first; expensive checks run only when tier/anomaly requires. |
| **False positives vs. ATO** — genuine travelers blocked; attackers run ₹400 "test" txns | Low amounts are never blind-trusted: velocity burst (≥12 txns/60 min across merchants) breaks out of fast path into `DEEP_AUDIT`. Impossible-travel uses haversine + max-credible-speed with explicit VPN/roaming ambiguity. |
| **Fragmented data silos** — SQL history, IP/device telemetry, merchant records, compliance PDFs | Unified tool layer (`app/tools.py`) normalizes all sources into typed `facts_evidence` with `source` + `source_id` + `data_status`. |
| **Cross-border & crypto risk** | `GOV-CROSSBORDER-002`: ≥ ₹50k to crypto merchants cross-border → statutory hold; corroborated by impossible travel → `BLOCK`. |
| **Coercion vs. identity proof** | KYC `MATCH` proves *possession of identity*, not freedom from coercion/phishing/SIM-swap — documented in policy `CO-POL-KYC-007` and in every report's narrative. |
| **Latency, cost & hallucination risk** | Deterministic-first pipeline; optional LLM only for prose. Guardrail validator bans phrases like "authority guaranteed payment successful" and "no fraud found". |

## Architecture

```mermaid
flowchart TD
    A[Flagged Transaction JSON] --> B[Node 0: Deterministic Triage]
    B --> C{Tier router}
    C -->|FAST_PATH| D[velocity + account + device checks only]
    C -->|STANDARD| E[+ impossible travel, KYC sim, policy search]
    C -->|DEEP_AUDIT| F[all tools + anomaly/novelty escalation]
    D --> G[Policy & Conflict Resolver]
    E --> G
    F --> G
    G -->|GOVERNMENT > COMPANY > KYC > pattern| H[Synthesis + Guardrail Validator]
    H --> I[(investigation_audits)]
    H --> J[Structured Investigation Report JSON]
    J --> K[React-style Dashboard UI]
    P[data/policies.md] -.citations.-> G
    DB[(SQLite: users, merchants,<br/>transactions, ip_logs,<br/>devices, audits)] -.parameterized SQL.-> D
```

## Key deterministic rules (all unit-tested)

1. **12x Velocity Breakout** — ≥12 txns/60 min → forced `DEEP_AUDIT` even for ₹400 txns.
2. **Missing data ≠ clean** — absent user/merchant rows → `data_status: MISSING`,
   confidence cap 55, minimum `STEP_UP_AUTH`. Never "no fraud found".
3. **Offline KYC** — `PENDING` KYC routes to step-up/human queue; no fabricated verification.
4. **User-IP vs merchant-IP is normal** — only *user-vs-user* movement is evaluated for impossible travel.
5. **Policy > KYC** — `GOVERNMENT` rules override KYC `MATCH` (`policy_override_applied: true`).
6. **Ambiguity default** — conflicting signals with no safe auto-approve → `STEP_UP_AUTH`.

## Six seeded demo scenarios (`GET /presets`)

| # | Scenario | Expected verdict |
|---|---|---|
| S1 | ₹400 cafe, known device, home city | `APPROVE` (FAST_PATH) |
| S2 | ₹85,000 crypto, Bangalore→Moscow in 8 min | `BLOCK` + policy override |
| S3 | 13× ₹400 txns across cafes in <1 h | `DEEP_AUDIT` → `STEP_UP_AUTH` |
| S4 | Unknown user + unknown merchant | `STEP_UP_AUTH`, `MISSING` data |
| S5 | ₹15,000 MakeMyTrip on brand-new device, KYC pending | `STEP_UP_AUTH` |
| S6 | KYC-verified user → sanctioned-jurisdiction merchant | `BLOCK` (Policy > KYC) |

## Quickstart (Windows / macOS / Linux)

```bash
pip install -r requirements.txt
python -m db.seed          # creates data/sentinel.db with the 6 scenarios
uvicorn app.api:app --reload --port 8000
# open http://localhost:8000
```

Optional LLM narrative polish (verdicts stay deterministic either way):

```bash
cp .env.example .env   # set ANTHROPIC_API_KEY or OPENAI_API_KEY
```

## API

| Endpoint | Purpose |
|---|---|
| `POST /investigate` | Run the pipeline on a transaction payload (+ optional `kyc_mode`) |
| `GET /presets` | The six seeded scenarios as ready-to-submit JSON |
| `GET /audits/{tx_id}` | Persisted audit-trail rows for a transaction |
| `GET /health` | Liveness + DB/policy-KB status |

## Tests

```bash
python -m pytest tests -q
```

Covers: velocity breakout, impossible-travel crypto block, missing-history
handling, new-device step-up, Policy > KYC precedence, banned-phrase guardrails,
audit persistence, and KYC mode robustness.

## Resume bullets (copy-paste)

- Designed a tiered agentic investigation pipeline (FAST_PATH → DEEP_AUDIT)
  that cut simulated per-alert cost by routing only ambiguous/high-risk cases
  to expensive checks, with every tool call logged (latency, row counts, status).
- Enforced deterministic guardrails over LLM output: parameterized read-only
  SQL, Pydantic report schemas, policy-citation validation, and banned-phrase
  linting — eliminating fabricated facts and "no fraud found" hallucinations.
- Implemented policy-over-KYC conflict resolution with Government > Company >
  KYC > pattern precedence, statutory cross-border/crypto holds, and explicit
  missing-data handling (confidence caps + step-up fallback).
- Built an interactive analyst/recruiter demo UI with verdict badges, side-by-side
  facts vs. policy evidence, expandable audit timelines, and interview-mode
  design-rationale tooltips.

## Project layout

```
app/
  api.py        FastAPI endpoints + static UI hosting
  graph.py      tiered orchestration, policy resolver, guardrails
  tools.py      deterministic tool layer (SQL + haversine + KYC sim)
  policies.py   policy-KB parser/search with stable citation IDs
  models.py     Pydantic schemas for input + report
db/
  schema.sql    users, merchants, transactions, ip_logs, devices, audits
  seed.py       6 scenarios with relative timestamps (impossible travel stays valid)
data/policies.md   statutory + company rules with section IDs
ui/             zero-build dashboard (vanilla JS, dark fintech theme)
tests/          pytest suite (11 tests)
```
