"""End-to-end investigation tests over the six seeded scenarios."""
from __future__ import annotations

import pytest

from app.db import get_conn, q
from app.graph import investigate
from app.models import TransactionInput


def payload_for(tx_id: str) -> dict:
    with get_conn() as conn:
        rows = q(conn, "SELECT * FROM transactions WHERE tx_id = ?", (tx_id,))
    r = rows[0]
    return {
        "transaction_id": r["tx_id"],
        "user_id": r["user_id"],
        "merchant_id": r["merchant_id"],
        "amount": r["amount"],
        "currency": r["currency"],
        "timestamp": r["ts"],
        "ip_address": r["ip_address"],
        "device_id": r["device_id"],
        "merchant_country": r["merchant_country"],
        "channel": r["channel"],
    }


def run(tx_id: str, **kw):
    return investigate(TransactionInput(**payload_for(tx_id)), **kw)


def test_s1_normal_cafe_approves():
    r = run("tx_s1_cafe")
    assert r.verdict == "APPROVE"
    assert r.risk_tier == "FAST_PATH"
    assert r.data_status == "OK"
    assert r.confidence_score >= 80


def test_s2_impossible_travel_crypto_blocks():
    r = run("tx_s2_crypto")
    assert r.verdict == "BLOCK"
    assert r.risk_tier == "DEEP_AUDIT"
    assert r.policy_override_applied is True
    ids = {p.policy_id for p in r.policy_evidence if p.matched}
    assert "GOV-CROSSBORDER-002" in ids
    travel = [f for f in r.facts_evidence if f.fact == "travel.impossible"]
    assert travel and travel[0].value is True


def test_s3_velocity_burst_escalates():
    r = run("tx_s3_burst_01")
    assert r.risk_tier == "DEEP_AUDIT"
    assert r.verdict in ("STEP_UP_AUTH", "BLOCK")
    vel = [f for f in r.facts_evidence
           if f.fact == "velocity.tx_count_in_window"][0]
    assert vel.value >= 12
    matched = {p.policy_id for p in r.policy_evidence if p.matched}
    assert "CO-POL-VEL-004" in matched


def test_s4_missing_history_never_clean():
    r = run("tx_s4_ghost")
    assert r.verdict == "STEP_UP_AUTH"
    assert r.data_status == "MISSING"
    assert r.confidence_score <= 55
    assert r.missing_data_flags
    assert "no fraud found" not in (r.narrative + r.recommended_next_action).lower()


def test_s5_new_device_step_up():
    r = run("tx_s5_mmt")
    assert r.verdict == "STEP_UP_AUTH"
    assert r.risk_tier in ("STANDARD_INVESTIGATION", "DEEP_AUDIT")
    matched = {p.policy_id for p in r.policy_evidence if p.matched}
    assert "CO-POL-DEV-006" in matched
    assert "CO-POL-KYC-007" in matched  # KYC PENDING -> no fabricated verify


def test_s6_policy_overrides_kyc_match():
    r = run("tx_s6_sanction")
    assert r.verdict == "BLOCK"
    assert r.policy_override_applied is True
    kyc = [f for f in r.facts_evidence if f.fact == "kyc.result"]
    assert kyc and kyc[0].value == "MATCH"      # KYC matched…
    assert r.verdict == "BLOCK"                  # …yet policy wins
    gov = [p for p in r.policy_evidence
           if p.authority == "GOVERNMENT" and p.matched]
    assert gov, "expected at least one matched GOVERNMENT rule"


def test_no_banned_phrasing_anywhere():
    for tx_id in ("tx_s1_cafe", "tx_s2_crypto", "tx_s3_burst_01",
                  "tx_s4_ghost", "tx_s5_mmt", "tx_s6_sanction"):
        r = run(tx_id)
        blob = " ".join([r.narrative, r.recommended_next_action,
                         r.dispute_eligibility_note,
                         *r.conflict_resolution]).lower()
        for banned in ("authority guaranteed", "guaranteed payment successful",
                       "no fraud found"):
            assert banned not in blob


def test_audit_persisted():
    run("tx_s1_cafe")
    with get_conn() as conn:
        rows = q(conn,
                 "SELECT COUNT(*) c FROM investigation_audits WHERE tx_id=?",
                 ("tx_s1_cafe",))
    assert rows[0]["c"] > 0


@pytest.mark.parametrize("kyc_mode", ["MATCH", "MISMATCH", "PENDING"])
def test_kyc_modes_do_not_crash(kyc_mode):
    r = run("tx_s1_cafe", kyc_mode=kyc_mode)
    assert r.verdict in ("APPROVE", "BLOCK", "STEP_UP_AUTH")
