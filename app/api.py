"""FastAPI surface for SentinelTrace AI."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import config, db
from .graph import investigate
from .models import InvestigationReport, TransactionInput

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "ui"

app = FastAPI(title="SentinelTrace AI", version="1.0.0",
              description="Agentic fraud investigation assistant — "
                          "deterministic guardrails, tiered orchestration, "
                          "citable policy evidence.")


class InvestigateRequest(TransactionInput):
    kyc_mode: str = "auto"   # auto | MATCH | MISMATCH | PENDING


@app.get("/health")
def health() -> dict:
    try:
        with db.get_conn() as conn:
            conn.execute("SELECT 1")
        db_ok = True
    except Exception:
        db_ok = False
    return {"status": "ok" if db_ok else "degraded",
            "db": "sqlite",
            "llm_mode": "deterministic",
            "policy_kb": Path(config.POLICY_PATH).exists()}


@app.get("/presets")
def presets() -> list[dict]:
    """Return the six seeded demo scenarios as ready-to-submit payloads."""
    canonical = ("tx_s1_cafe", "tx_s2_crypto", "tx_s3_burst_01", "tx_s4_ghost",
                 "tx_s5_mmt", "tx_s6_sanction")
    with db.get_conn() as conn:
        rows = db.q(conn,
                    "SELECT * FROM transactions WHERE status='FLAGGED' "
                    "AND tx_id IN (%s) ORDER BY tx_id"
                    % ",".join("?" * len(canonical)), canonical)
    return [{
        "name": _preset_name(r["tx_id"]),
        "payload": {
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
        },
    } for r in rows]


def _preset_name(tx_id: str) -> str:
    return {
        "tx_s1_cafe": "S1 · Normal cafe (₹400, known device)",
        "tx_s2_crypto": "S2 · Rahul flagship (crypto, impossible travel)",
        "tx_s3_burst_01": "S3 · 12x velocity burst",
        "tx_s4_ghost": "S4 · Missing user & merchant history",
        "tx_s5_mmt": "S5 · MakeMyTrip ₹15k new device",
        "tx_s6_sanction": "S6 · KYC match + sanctioned jurisdiction",
    }.get(tx_id, tx_id)


@app.post("/investigate", response_model=InvestigationReport)
def run_investigation(req: InvestigateRequest) -> InvestigationReport:
    tx = TransactionInput(**req.model_dump(exclude={"kyc_mode"}))
    return investigate(tx, kyc_mode=req.kyc_mode)


@app.get("/audits/{tx_id}")
def get_audits(tx_id: str) -> dict:
    with db.get_conn() as conn:
        rows = db.q(conn,
                    "SELECT * FROM investigation_audits WHERE tx_id = ? "
                    "ORDER BY id", (tx_id,))
    if not rows:
        raise HTTPException(404, "no audits for transaction")
    for r in rows:
        try:
            r["detail"] = json.loads(r["detail"])
        except Exception:
            pass
    return {"transaction_id": tx_id, "audits": rows}


@app.get("/", include_in_schema=False)
def index() -> FileResponse:
    return FileResponse(UI_DIR / "index.html")


if UI_DIR.exists():
    app.mount("/ui", StaticFiles(directory=UI_DIR), name="ui")
