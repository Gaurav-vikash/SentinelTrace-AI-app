# SentinelTrace AI — Policy & Regulatory Knowledge Base

Each section has a stable ID used for citations in `policy_evidence`.
`authority` is either `GOVERNMENT` (statutory / regulator-mandated) or
`COMPANY` (internal risk policy). Government rules always outrank company
policy, which outranks KYC outcomes, which outrank historical patterns.

---

## GOV-SANCTION-001 | Sanctioned-Jurisdiction Transaction Prohibition
- authority: GOVERNMENT
- category: sanctions
- jurisdictions: IR, KP, CU, SY, RU-high-risk-entities
- rule: Transactions where the merchant is domiciled in, or settled through,
  a comprehensively sanctioned jurisdiction MUST be blocked. No KYC match,
  device trust, or account tenure overrides this rule.
- action: BLOCK
- rationale: Master prompt §4.7 — Policy > KYC precedence. A verified identity
  does not satisfy a statutory prohibition.

## GOV-CROSSBORDER-002 | High-Value Crypto Cross-Border Reporting & Hold
- authority: GOVERNMENT
- category: crypto_crossborder
- rule: Transfers >= 50,000 INR to crypto-category merchants where the
  merchant country differs from the user's verified domicile require a
  statutory hold pending enhanced due-diligence. Combined with
  impossible-travel signals, the correct disposition is BLOCK + escalation.
- action: STEP_UP_AUTH or BLOCK (BLOCK when corroborated by travel anomaly)
- rationale: RBI/payment-aggregator cross-border crypto scrutiny; alert-fatigue
  design requires deterministic thresholds, not analyst discretion.

## GOV-TRAVEL-003 | Impossible-Travel Determination Standard
- authority: GOVERNMENT
- category: identity
- rule: A session is impossible-travel only when the geodesic distance between
  the previous authenticated IP and the current IP cannot be covered within
  the elapsed time at <= 1000 km/h (commercial-aviation ceiling with margin).
  VPN, carrier NAT, and roaming make IP geolocation ambiguous; flag as
  `AMBIGUOUS` rather than conclusive when the speed is marginal (800-1000 km/h).
- action: contributes to risk score; BLOCK only with corroborating signals
- note: user_ip vs merchant_ip mismatch is NORMAL in global commerce and must
  never itself be treated as fraud.

## CO-POL-VEL-004 | Velocity Burst Breakout (12x Rule)
- authority: COMPANY
- category: velocity
- rule: A user with >= 12 transactions across ANY merchants within a 60-minute
  window is flagged for card-testing / enumeration abuse. Even a FAST_PATH-
  eligible low-value transaction MUST break out of fast path and route to
  DEEP_AUDIT when this threshold is met.
- action: escalate tier to DEEP_AUDIT; verdict STEP_UP_AUTH or BLOCK
- rationale: Master prompt §4.1-4.2 — never blind-trust low amounts; ₹400-class
  probes are a known ATO pattern.

## CO-POL-AMT-005 | Amount Tier Thresholds
- authority: COMPANY
- category: thresholds
- rule: amount < 2,000 INR -> FAST_PATH eligible; 2,000-50,000 ->
  STANDARD_INVESTIGATION; >= 50,000 INR -> DEEP_AUDIT. Crypto-category
  merchants are always >= STANDARD regardless of amount.
- action: tier routing only

## CO-POL-DEV-006 | New-Device Step-Up
- authority: COMPANY
- category: device
- rule: A transaction from a device_id not present in the user's known-device
  set requires STEP_UP_AUTH unless a government rule already forces BLOCK.
  KYC PENDING additionally caps confidence at 60.
- action: STEP_UP_AUTH

## CO-POL-KYC-007 | KYC Fallback & Offline Handling
- authority: COMPANY
- category: kyc
- rule: When live KYC cannot complete synchronously (mode=PENDING or service
  unavailable), the investigation MUST NOT fabricate a verification result.
  Route to STEP_UP_AUTH or the human queue. KYC MATCH proves identity
  possession only — it does NOT prove absence of coercion, phishing, or
  SIM-swap compromise, and never overrides a GOVERNMENT rule.
- action: STEP_UP_AUTH / escalate

## CO-POL-MISS-008 | Missing-History Handling
- authority: COMPANY
- category: data_quality
- rule: If user or merchant history returns no rows, emit
  data_status=MISSING, populate missing_data_flags, cap confidence at 55,
  and fall back to IP-history, bank-domicile, and step-up verification checks.
  Never emit "no fraud found" on missing data.
- action: STEP_UP_AUTH minimum

## CO-POL-WORD-009 | Audit Wording Safety
- authority: COMPANY
- category: compliance_wording
- rule: Audit statements must be factual: checks_completed_at_step, verdict,
  dispute_eligibility_note. The phrase "authority guaranteed payment
  successful" (or equivalents) is prohibited — the system investigates and
  recommends; it does not guarantee outcomes.
- action: lint enforced in guardrail validator
