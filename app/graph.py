"""Tiered investigation orchestration.

Pipeline (master prompt §5.4):
  triage -> conditional tool execution -> policy/conflict resolution ->
  synthesis + guardrail validation.

Design rules enforced here:
  * Deterministic precedence: GOVERNMENT > COMPANY > KYC > historical pattern.
  * Missing data never produces "no fraud found" — it caps confidence and
    forces STEP_UP_AUTH minimum.
  * Velocity burst (>=12 txns / window) always breaks out of FAST_PATH.
  * KYC MATCH never overrides a GOVERNMENT rule (policy_override_applied).
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from . import config, db, policies, tools
from .models import (AuditStep, EvidenceItem, InvestigationReport,
                     PolicyEvidence, TransactionInput)

SANCTIONED_COUNTRIES = {"IR", "KP", "CU", "SY"}
CRYPTO_CATEGORIES = {"crypto"}
BANNED_PHRASES = ["authority guaranteed", "guaranteed payment successful",
                  "payment guaranteed", "no fraud found"]


def _ev(fact, value, source, source_id=None, status="OK", note=None) -> EvidenceItem:
    return EvidenceItem(fact=fact, value=value, source=source,
                        source_id=source_id, data_status=status, note=note)


def _pe(section, matched: bool, rationale: str | None = None) -> PolicyEvidence:
    return PolicyEvidence(policy_id=section.policy_id, title=section.title,
                          authority=section.authority,  # type: ignore[arg-type]
                          category=section.category,
                          citation=section.citation, matched=matched,
                          rationale=rationale)


# ---------------------------------------------------------------------------
# Node 0 — deterministic triage + tiering
# ---------------------------------------------------------------------------

def _triage(tx: TransactionInput, audit: tools.Audit) -> dict:
    user_info = audit.timed("tool.get_user_profile_and_history",
                            "get_user_profile_and_history",
                            tools.get_user_profile_and_history, tx.user_id)
    merch_info = audit.timed("tool.get_merchant_risk", "get_merchant_risk",
                             tools.get_merchant_risk, tx.merchant_id,
                             tx.merchant_country)
    # Velocity is cheap and ALWAYS runs — even on FAST_PATH (12x rule, §4.1-2).
    velocity = audit.timed("tool.check_velocity", "check_velocity",
                           tools.check_velocity, tx.user_id,
                           tx_ts=tx.timestamp)

    missing: list[str] = []
    if user_info.get("_status") == "MISSING":
        missing += [f"user:{m}" for m in user_info.get("missing", [])]
    if merch_info.get("_status") == "MISSING":
        missing += [f"merchant:{m}" for m in merch_info.get("missing", [])]

    user = user_info.get("user") or {}
    merch = merch_info.get("merchant") or {}
    category = (merch.get("category") or "").lower()

    tier = "FAST_PATH"
    reasons = []
    if tx.amount >= config.DEEP_AUDIT_MIN_AMOUNT:
        tier = "DEEP_AUDIT"; reasons.append("amount>=DEEP_AUDIT_MIN_AMOUNT")
    elif tx.amount >= config.FAST_PATH_MAX_AMOUNT:
        tier = "STANDARD_INVESTIGATION"; reasons.append("amount>=FAST_PATH_MAX")
    if category in CRYPTO_CATEGORIES:
        tier = "DEEP_AUDIT" if tier == "FAST_PATH" else tier
        if tier != "DEEP_AUDIT":
            tier = "STANDARD_INVESTIGATION"
        reasons.append("crypto_category")
    if merch.get("sanctions_flag") or merch.get("risk_tier") in ("HIGH", "SANCTIONED"):
        tier = "DEEP_AUDIT"; reasons.append("merchant_high_risk_or_sanctioned")
    if velocity.get("burst_detected"):
        tier = "DEEP_AUDIT"; reasons.append("velocity_burst_12x")
    if missing:
        if tier == "FAST_PATH":
            tier = "STANDARD_INVESTIGATION"
        reasons.append("missing_history")
    if user and user.get("kyc_status") == "PENDING" and tier == "FAST_PATH":
        tier = "STANDARD_INVESTIGATION"; reasons.append("kyc_pending")

    # Device novelty check (cheap: already have devices list)
    known_devices = {d["device_id"] for d in user_info.get("devices", [])}
    new_device = bool(user) and tx.device_id not in known_devices
    if new_device and tier == "FAST_PATH":
        tier = "STANDARD_INVESTIGATION"; reasons.append("new_device")

    return {
        "user_info": user_info, "merch_info": merch_info,
        "velocity": velocity, "tier": tier, "tier_reasons": reasons,
        "missing": missing, "new_device": new_device,
        "user": user, "merchant": merch, "category": category,
    }


# ---------------------------------------------------------------------------
# Conditional tool execution by tier
# ---------------------------------------------------------------------------

def _run_tier_tools(tx: TransactionInput, ctx: dict, audit: tools.Audit,
                    kyc_mode: str = "auto") -> dict:
    tier = ctx["tier"]
    out = {"impossible_travel": None, "kyc": None, "policy_hits": [],
           "novelty": None}

    # STANDARD and above: identity/geolocation + KYC + policy retrieval.
    if tier in ("STANDARD_INVESTIGATION", "DEEP_AUDIT"):
        out["impossible_travel"] = audit.timed(
            "tool.check_impossible_travel", "check_impossible_travel",
            tools.check_impossible_travel, tx.user_id, None, None,
            tx.ip_address, tx.timestamp)
        out["kyc"] = audit.timed("tool.simulate_kyc_check", "simulate_kyc_check",
                                 tools.simulate_kyc_check, tx.user_id, kyc_mode,
                                 tx.device_id)
        out["policy_hits"] = audit.timed(
            "tool.search_policies", "search_policies",
            tools.search_policies,
            "fraud velocity sanctions crypto kyc impossible travel device",
            category=None)

    # DEEP_AUDIT adds an anomaly/novelty escalation (scenario blind-spot
    # coverage, §4.8): amount z-score vs merchant average + odd-hour flag.
    if tier == "DEEP_AUDIT":
        merch = ctx["merchant"]
        avg = merch.get("avg_ticket") or 0
        amount_ratio = (tx.amount / avg) if avg else None
        hour = _parse_hour(tx.timestamp)
        odd_hour = hour is not None and (hour < 5 or hour >= 23)
        out["novelty"] = {
            "amount_vs_merchant_avg_ratio": round(amount_ratio, 2) if amount_ratio else None,
            "odd_hour_local_utc": odd_hour,
            "utc_hour": hour,
            "note": "Novelty/anomaly escalation: unusual amount ratio or "
                    "off-hours activity contributes to DEEP_AUDIT review.",
        }
    return out


def _parse_hour(ts: str) -> int | None:
    try:
        return _ts(ts).hour
    except Exception:
        return None


def _ts(s: str):
    from datetime import datetime
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


# ---------------------------------------------------------------------------
# Policy & conflict resolution (deterministic precedence)
# ---------------------------------------------------------------------------

def _evaluate_policies(tx: TransactionInput, ctx: dict, tools_out: dict) -> dict:
    """Return matched PolicyEvidence + machine-readable signals."""
    evidence: list[PolicyEvidence] = []
    signals = {
        "gov_block": False, "gov_hold": False,
        "company_step_up": False, "confidence_cap": 100,
        "missing_step_up_floor": False,
    }
    conflicts: list[str] = []
    matched_ids: set[str] = set()

    merch = ctx["merchant"]
    user = ctx["user"]
    velocity = ctx["velocity"]
    travel = tools_out.get("impossible_travel") or {}
    kyc = tools_out.get("kyc") or {}

    def cite(pid: str, matched: bool, rationale: str | None = None):
        sec = policies.by_id(pid)
        if sec:
            if matched:
                matched_ids.add(pid)
            evidence.append(_pe(sec, matched, rationale))

    # --- GOV-SANCTION-001 ---
    sanctioned = (merch.get("sanctions_flag") == 1
                  or merch.get("risk_tier") == "SANCTIONED"
                  or (tx.merchant_country or merch.get("country")) in SANCTIONED_COUNTRIES)
    if sanctioned:
        cite("GOV-SANCTION-001", True,
             "Merchant sanctions_flag/risk_tier or sanctioned merchant_country "
             "matched; statutory prohibition applies.")
        signals["gov_block"] = True
    else:
        cite("GOV-SANCTION-001", False)

    # --- GOV-CROSSBORDER-002 ---
    crypto = ctx["category"] in CRYPTO_CATEGORIES
    cross_border = bool(user) and bool(tx.merchant_country) and \
        tx.merchant_country != user.get("country")
    high_value = tx.amount >= config.DEEP_AUDIT_MIN_AMOUNT
    if crypto and cross_border and high_value:
        cite("GOV-CROSSBORDER-002", True,
             "High-value crypto transfer to merchant in different country.")
        if travel.get("impossible"):
            signals["gov_block"] = True
            conflicts.append(
                "GOV-CROSSBORDER-002 + impossible travel corroborate BLOCK; "
                "KYC/device trust cannot override statutory hold.")
        else:
            signals["gov_hold"] = True
            conflicts.append(
                "GOV-CROSSBORDER-002 requires statutory hold/EDD; routed to "
                "STEP_UP_AUTH pending enhanced due diligence.")
    else:
        cite("GOV-CROSSBORDER-002", False)

    # --- GOV-TRAVEL-003 ---
    if travel.get("_status") in ("OK", "WARN"):
        cite("GOV-TRAVEL-003", bool(travel.get("impossible")),
             travel.get("note"))
        if travel.get("impossible"):
            conflicts.append(
                "Impossible travel flagged; VPN/roaming ambiguity noted — "
                "treated as corroborating signal, not standalone proof.")
    else:
        cite("GOV-TRAVEL-003", False,
             "Travel check inconclusive due to missing geo/IP history.")

    # --- CO-POL-VEL-004 ---
    if velocity.get("burst_detected"):
        cite("CO-POL-VEL-004", True,
             f"{velocity['tx_count']} txns across "
             f"{velocity['distinct_merchants']} merchants in "
             f"{velocity['window_minutes']}m window.")
        signals["company_step_up"] = True
        signals["confidence_cap"] = min(signals["confidence_cap"], 70)
    else:
        cite("CO-POL-VEL-004", False)

    # --- CO-POL-AMT-005 ---
    cite("CO-POL-AMT-005", True,
         f"amount={tx.amount} {tx.currency} -> tier={ctx['tier']}")

    # --- CO-POL-DEV-006 ---
    if ctx["new_device"]:
        cite("CO-POL-DEV-006", True,
             f"device_id {tx.device_id} not in user's known-device set.")
        signals["company_step_up"] = True
    elif user:
        cite("CO-POL-DEV-006", False)
    else:
        cite("CO-POL-DEV-006", False,
             "User missing; device trust cannot be established.")

    # --- CO-POL-KYC-007 ---
    kyc_result = kyc.get("result")
    if kyc_result == "PENDING":
        cite("CO-POL-KYC-007", True,
             "Live KYC could not complete synchronously; no fabricated result.")
        signals["confidence_cap"] = min(signals["confidence_cap"], 60)
        signals["missing_step_up_floor"] = True
        conflicts.append(
            "KYC PENDING + " +
            ("impossible travel" if travel.get("impossible") else "other anomalies") +
            " -> STEP_UP_AUTH / human queue; OTP alone is not a release for "
            "confirmed-fraud patterns.")
    elif kyc_result == "MATCH":
        cite("CO-POL-KYC-007", True,
             "KYC MATCH establishes identity possession only.")
        if signals["gov_block"]:
            conflicts.append(
                "POLICY > KYC: KYC MATCH overridden by GOVERNMENT rule "
                f"{sorted(matched_ids)} -> BLOCK.")
    else:
        cite("CO-POL-KYC-007", False)

    # --- CO-POL-MISS-008 ---
    if ctx["missing"]:
        cite("CO-POL-MISS-008", True,
             "Missing: " + "; ".join(ctx["missing"]))
        signals["confidence_cap"] = min(signals["confidence_cap"], 55)
        signals["missing_step_up_floor"] = True
        conflicts.append(
            "Missing user/merchant history -> fallback checks only; "
            "confidence capped; minimum disposition STEP_UP_AUTH.")
    else:
        cite("CO-POL-MISS-008", False)

    # --- CO-POL-WORD-009 (always cited as satisfied-by-construction) ---
    cite("CO-POL-WORD-009", True,
         "Guardrail validator rejects prohibited phrasing.")

    # Ensure deterministic ordering: GOVERNMENT first.
    evidence.sort(key=lambda e: (e.authority != "GOVERNMENT", e.policy_id))
    return {"evidence": evidence, "signals": signals, "conflicts": conflicts}


# ---------------------------------------------------------------------------
# Synthesis + guardrails
# ---------------------------------------------------------------------------

def _decide_verdict(ctx: dict, pol: dict) -> tuple[str, int, str]:
    sig = pol["signals"]
    tier = ctx["tier"]

    if sig["gov_block"]:
        verdict = "BLOCK"
        conf = 92
        action = ("BLOCK transaction; freeze account pending compliance review; "
                  "file SAR if jurisdiction requires. KYC/OTP release NOT permitted "
                  "for confirmed statutory breach.")
    elif sig["gov_hold"]:
        verdict = "STEP_UP_AUTH"
        conf = 68
        action = ("Statutory hold: route to enhanced due-diligence queue; "
                  "step-up KYC + source-of-funds documentation required before release.")
    elif sig["missing_step_up_floor"] or (sig["company_step_up"] and tier != "FAST_PATH"):
        verdict = "STEP_UP_AUTH"
        conf = 60
        action = ("Hold for step-up verification (OTP + KYC challenge); "
                  "insufficient clean signals for auto-approve.")
    elif tier == "FAST_PATH" and not sig["company_step_up"]:
        verdict = "APPROVE"
        conf = 85
        action = ("Approve; log decision. Low-value, known device, no velocity "
                  "burst, no policy triggers.")
    else:
        # Ambiguous/conflicting signals with no safe auto-approve rule.
        verdict = "STEP_UP_AUTH"
        conf = 55
        action = ("Escalate to analyst queue with full evidence pack; "
                  "default disposition under ambiguity is STEP_UP_AUTH.")

    conf = min(conf, sig["confidence_cap"])
    return verdict, conf, action


def _build_facts(tx: TransactionInput, ctx: dict, tools_out: dict) -> list[EvidenceItem]:
    facts: list[EvidenceItem] = []
    ui = ctx["user_info"]; mi = ctx["merch_info"]; vel = ctx["velocity"]
    travel = tools_out.get("impossible_travel") or {}
    kyc = tools_out.get("kyc") or {}
    nov = tools_out.get("novelty") or {}

    facts.append(_ev("transaction.amount", tx.amount, "input.payload",
                     tx.transaction_id))
    facts.append(_ev("transaction.currency", tx.currency, "input.payload",
                     tx.transaction_id))
    facts.append(_ev("transaction.timestamp_utc", tx.timestamp, "input.payload",
                     tx.transaction_id))
    facts.append(_ev("transaction.ip_address", tx.ip_address, "input.payload",
                     tx.transaction_id))
    facts.append(_ev("transaction.device_id", tx.device_id, "input.payload",
                     tx.transaction_id))

    if ui.get("_status") == "OK":
        u = ui["user"]
        facts.append(_ev("user.kyc_status", u["kyc_status"], "db.users", tx.user_id))
        facts.append(_ev("user.account_age_days", u["account_age_days"],
                         "db.users", tx.user_id))
        facts.append(_ev("user.country", u["country"], "db.users", tx.user_id))
        facts.append(_ev("user.tx_count_total", ui["tx_count"], "db.transactions",
                         tx.user_id))
        facts.append(_ev("user.known_devices",
                         [d["device_id"] for d in ui["devices"]],
                         "db.devices", tx.user_id))
        facts.append(_ev("user.device_in_known_set", not ctx["new_device"],
                         "computed.device_check", tx.device_id))
    else:
        for m in ui.get("missing", []):
            facts.append(_ev(f"user.{m}", None, "db.users", tx.user_id,
                             status="MISSING"))

    if mi.get("_status") == "OK":
        m = mi["merchant"]
        facts.append(_ev("merchant.name", m["name"], "db.merchants",
                         tx.merchant_id))
        facts.append(_ev("merchant.category", m["category"], "db.merchants",
                         tx.merchant_id))
        facts.append(_ev("merchant.country", m["country"], "db.merchants",
                         tx.merchant_id))
        facts.append(_ev("merchant.risk_tier", m["risk_tier"], "db.merchants",
                         tx.merchant_id))
        facts.append(_ev("merchant.sanctions_flag", m["sanctions_flag"],
                         "db.merchants", tx.merchant_id))
        facts.append(_ev("merchant.tx_count_total", mi["tx_count"],
                         "db.transactions", tx.merchant_id))
        facts.append(_ev("merchant.country_matches_input",
                         not mi.get("country_mismatch"), "computed.merchant_check",
                         tx.merchant_id))
    else:
        for m_ in mi.get("missing", []):
            facts.append(_ev(f"merchant.{m_}", None, "db.merchants",
                             tx.merchant_id, status="MISSING"))

    facts.append(_ev("velocity.tx_count_in_window", vel.get("tx_count"),
                     "computed.velocity", tx.user_id,
                     status="OK" if vel.get("tx_count") else "MISSING"))
    facts.append(_ev("velocity.burst_detected", vel.get("burst_detected"),
                     "computed.velocity", tx.user_id))
    facts.append(_ev("velocity.window_minutes", vel.get("window_minutes"),
                     "computed.velocity", tx.user_id))

    if travel:
        if travel.get("_status") == "OK":
            facts.append(_ev("travel.distance_km", travel.get("distance_km"),
                             "computed.haversine", tx.user_id))
            facts.append(_ev("travel.required_speed_kmh",
                             travel.get("required_speed_kmh"),
                             "computed.haversine", tx.user_id))
            facts.append(_ev("travel.impossible", travel.get("impossible"),
                             "computed.haversine", tx.user_id,
                             note=travel.get("ambiguity")))
        else:
            facts.append(_ev("travel.check", None, "computed.haversine",
                             tx.user_id, status="MISSING",
                             note=travel.get("detail")))

    if kyc:
        facts.append(_ev("kyc.result", kyc.get("result"), "tool.simulate_kyc_check",
                         tx.user_id,
                         status="OK" if kyc.get("result") != "PENDING" else "WARN",
                         note=kyc.get("note")))

    if nov:
        facts.append(_ev("novelty.amount_vs_merchant_avg_ratio",
                         nov.get("amount_vs_merchant_avg_ratio"),
                         "computed.anomaly", tx.merchant_id))
        facts.append(_ev("novelty.odd_hour_utc", nov.get("odd_hour_local_utc"),
                         "computed.anomaly", tx.transaction_id))

    return facts


def _narrative(tx: TransactionInput, ctx: dict, pol: dict, verdict: str,
               tier: str) -> str:
    parts = []
    parts.append(
        f"Transaction {tx.transaction_id} ({tx.amount} {tx.currency}) was "
        f"investigated under tier {tier}.")
    gov = [e for e in pol["evidence"] if e.authority == "GOVERNMENT" and e.matched]
    if gov:
        parts.append("Matched government rules: "
                     + ", ".join(e.policy_id for e in gov) + ".")
    if ctx["missing"]:
        parts.append("Missing data flagged: " + "; ".join(ctx["missing"]) + ".")
    if pol["conflicts"]:
        parts.append("Conflict resolution: " + " ".join(pol["conflicts"]))
    parts.append(f"Verdict: {verdict}.")
    parts.append("Note: KYC/OTP results establish identity possession only and "
                 "do not override statutory rules; this report recommends an "
                 "action and does not guarantee payment outcome.")
    return " ".join(parts)


def _guardrails(report: InvestigationReport) -> InvestigationReport:
    """Reject/fix ungrounded or unsafe output."""
    # 1. Banned phrasing scan across all human-readable fields.
    blob = " ".join([
        report.narrative, report.recommended_next_action,
        report.dispute_eligibility_note, *report.conflict_resolution,
        *[f.rationale or "" for f in report.policy_evidence],
        *[e.note or "" for e in report.facts_evidence],
    ]).lower()
    for phrase in BANNED_PHRASES:
        if phrase in blob:
            raise ValueError(f"Guardrail violation: prohibited phrase '{phrase}'")

    # 2. Every policy citation must resolve in the KB.
    for pe in report.policy_evidence:
        if policies.by_id(pe.policy_id) is None:
            raise ValueError(f"Guardrail violation: unknown policy {pe.policy_id}")

    # 3. Confidence bounds already enforced by pydantic; clamp anyway.
    report.confidence_score = max(0, min(100, report.confidence_score))
    return report


def _persist_audit(tx_id: str, steps: list[AuditStep]) -> None:
    try:
        with db.get_conn() as conn:
            conn.executemany(
                "INSERT INTO investigation_audits (tx_id, step, tool, status, "
                "detail, latency_ms, created_at) VALUES (?,?,?,?,?,?,?)",
                [(tx_id, s.step, s.tool, s.status,
                  _json_dumps(s.detail), s.latency_ms,
                  datetime.now(timezone.utc).isoformat()) for s in steps])
            conn.commit()
    except Exception:
        pass  # audit persistence must never break the investigation


def _json_dumps(obj) -> str:
    import json
    return json.dumps(obj, default=str)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def investigate(tx: TransactionInput, kyc_mode: str = "auto") -> InvestigationReport:
    started = time.perf_counter()
    audit = tools.Audit()

    # Node 0: triage + tier
    ctx = _triage(tx, audit)
    audit.record("node.triage", None, "OK",
                 {"tier": ctx["tier"], "tier_reasons": ctx["tier_reasons"],
                  "missing": ctx["missing"], "new_device": ctx["new_device"]},
                 0.0)

    # Conditional tool execution
    tools_out = _run_tier_tools(tx, ctx, audit, kyc_mode=kyc_mode)

    # Policy & conflict resolution
    pol = _evaluate_policies(tx, ctx, tools_out)
    audit.record("node.policy_resolution", None, "OK",
                 {"matched": [e.policy_id for e in pol["evidence"] if e.matched],
                  "signals": pol["signals"],
                  "policy_override_applied": pol["signals"]["gov_block"]}, 0.0)

    # Synthesis
    verdict, confidence, action = _decide_verdict(ctx, pol)
    facts = _build_facts(tx, ctx, tools_out)
    missing_flags = ctx["missing"] + [
        f"kyc:{m}" for m in (tools_out.get("kyc") or {}).get("missing", [])]
    data_status = "MISSING" if ctx["missing"] else (
        "PARTIAL" if any(f.data_status == "MISSING" for f in facts) else "OK")

    policy_override = bool(pol["signals"]["gov_block"])

    report = InvestigationReport(
        transaction_id=tx.transaction_id,
        verdict=verdict,  # type: ignore[arg-type]
        confidence_score=confidence,
        risk_tier=ctx["tier"],  # type: ignore[arg-type]
        data_status=data_status,
        missing_data_flags=missing_flags,
        facts_evidence=facts,
        policy_evidence=pol["evidence"],
        conflict_resolution=pol["conflicts"],
        audit_trace=audit.steps,
        policy_override_applied=policy_override,
        recommended_next_action=action,
        dispute_eligibility_note=(
            "Investigation verdict is advisory; dispute eligibility depends on "
            "scheme rules (e.g., card-network reason codes) and is NOT guaranteed "
            "by this report." if verdict == "BLOCK" else
            "No blocking action taken; standard dispute/chargeback windows apply."),
        narrative=_narrative(tx, ctx, pol, verdict, ctx["tier"]),
        checks_completed_at_step=[s.step for s in audit.steps],
        llm_mode="deterministic",
    )
    report.total_latency_ms = round((time.perf_counter() - started) * 1000, 2)

    _guardrails(report)
    _persist_audit(tx.transaction_id, audit.steps)
    return report
