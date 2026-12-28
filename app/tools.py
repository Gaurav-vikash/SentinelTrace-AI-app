"""Deterministic tool layer.

Every tool:
  - uses parameterized read-only SQL (no string interpolation of inputs),
  - returns a structured dict with explicit data_status / missing flags,
  - never fabricates data: absent rows -> MISSING, never 'no fraud found'.
"""
from __future__ import annotations

import math
import time
from datetime import datetime, timedelta, timezone

from . import config, db, policies
from .models import AuditStep, TransactionInput

EARTH_RADIUS_KM = 6371.0


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


class Audit:
    """Collects audit_trace entries; tools append via timed()."""

    def __init__(self) -> None:
        self.steps: list[AuditStep] = []

    def record(self, step: str, tool: str | None, status: str,
               detail: dict, latency_ms: float) -> None:
        self.steps.append(AuditStep(step=step, tool=tool, status=status,  # type: ignore[arg-type]
                                    detail=detail, latency_ms=round(latency_ms, 2)))

    def timed(self, step: str, tool: str | None, fn, *args, **kwargs):
        t = time.perf_counter()
        try:
            result = fn(*args, **kwargs)
            status = result.get("_status", "OK") if isinstance(result, dict) else "OK"
            self.record(step, tool, status, result if isinstance(result, dict) else {"result": result},
                        (time.perf_counter() - t) * 1000)
            return result
        except Exception as exc:  # tool failure must not crash investigation
            self.record(step, tool, "ERROR",
                        {"error": str(exc), "error_type": type(exc).__name__},
                        (time.perf_counter() - t) * 1000)
            return {"_status": "ERROR", "error": str(exc)}


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------

def get_user_profile_and_history(user_id: str) -> dict:
    with db.get_conn() as conn:
        user = db.q(conn, "SELECT * FROM users WHERE user_id = ?", (user_id,))
        tx_count = db.q(conn, "SELECT COUNT(*) c FROM transactions WHERE user_id = ?",
                        (user_id,))[0]["c"]
        last_tx = db.q(conn,
                       "SELECT MAX(ts) m FROM transactions WHERE user_id = ?",
                       (user_id,))[0]["m"]
        devices = db.q(conn, "SELECT * FROM devices WHERE user_id = ?", (user_id,))
    if not user:
        return {"_status": "MISSING", "user_id": user_id,
                "missing": ["users row", "transaction history", "device history"],
                "user": None, "tx_count": None, "last_tx": None, "devices": []}
    u = user[0]
    return {
        "_status": "OK",
        "user_id": user_id,
        "user": u,
        "tx_count": tx_count,
        "last_tx": last_tx,
        "devices": devices,
        "missing": [],
    }


def get_merchant_risk(merchant_id: str, merchant_country: str | None = None) -> dict:
    with db.get_conn() as conn:
        m = db.q(conn, "SELECT * FROM merchants WHERE merchant_id = ?", (merchant_id,))
        tx_count = db.q(conn, "SELECT COUNT(*) c FROM transactions WHERE merchant_id = ?",
                        (merchant_id,))[0]["c"]
    if not m:
        return {"_status": "MISSING", "merchant_id": merchant_id,
                "missing": ["merchants row", "merchant tx history"],
                "merchant": None, "tx_count": None}
    row = m[0]
    return {
        "_status": "OK",
        "merchant_id": merchant_id,
        "merchant": row,
        "tx_count": tx_count,
        "merchant_country_input": merchant_country,
        "country_mismatch": bool(merchant_country and row["country"]
                                 and merchant_country != row["country"]),
        "missing": [],
    }


def check_velocity(user_id: str, window_minutes: int | None = None,
                   tx_ts: str | None = None) -> dict:
    """Count transactions in the trailing window ending at investigation time.

    The window ends at 'now' (when the analyst/agent runs the check), not at
    the flagged transaction's timestamp — burst abuse is evaluated against
    current account behavior. tx_ts is accepted for call-site compatibility.
    """
    window = window_minutes or config.VELOCITY_WINDOW_MINUTES
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=window)
    with db.get_conn() as conn:
        rows = db.q(conn,
                    "SELECT tx_id, merchant_id, amount, ts FROM transactions "
                    "WHERE user_id = ? AND ts >= ? AND ts <= ? ORDER BY ts",
                    (user_id, start.isoformat(), end.isoformat()))
    # include merchants touched
    merchants = sorted({r["merchant_id"] for r in rows})
    burst = len(rows) >= config.VELOCITY_BURST_THRESHOLD
    return {
        "_status": "OK" if rows else "MISSING",
        "user_id": user_id,
        "window_minutes": window,
        "window_start": start.isoformat(),
        "window_end": end.isoformat(),
        "tx_count": len(rows),
        "distinct_merchants": len(merchants),
        "burst_threshold": config.VELOCITY_BURST_THRESHOLD,
        "burst_detected": burst,
        "tx_ids": [r["tx_id"] for r in rows][:50],
        "missing": [] if rows else ["no transactions in velocity window"],
    }


def check_impossible_travel(user_id: str, prev_ip: str | None,
                            prev_ts: str | None, curr_ip: str,
                            curr_ts: str) -> dict:
    """Compare current session IP to the user's most recent prior ip_log.

    user_ip vs merchant_ip is irrelevant here — only user-vs-user movement
    is evaluated (master prompt §4.6).
    """
    with db.get_conn() as conn:
        logs = db.q(conn,
                    "SELECT ip_address, lat, lon, ts FROM ip_logs "
                    "WHERE user_id = ? AND ts < ? ORDER BY ts DESC LIMIT 1",
                    (user_id, curr_ts))
    if not logs:
        return {"_status": "MISSING", "impossible": None,
                "ambiguity": "no_prior_ip_log",
                "missing": ["previous ip_log for impossible-travel check"],
                "detail": "No prior IP log before current timestamp."}
    return _finish_travel(logs[0], curr_ip, curr_ts, user_id)


def _finish_travel(prev: dict, curr_ip: str, curr_ts: str, user_id: str) -> dict:
    # Resolve current coords: ip_logs may contain current ip already; else use
    # caller-provided geo via a lookup table seeded for known demo IPs.
    curr_coords = _IP_GEO.get(curr_ip)
    if curr_coords is None:
        with db.get_conn() as conn:
            row = db.q(conn,
                       "SELECT lat, lon FROM ip_logs WHERE ip_address = ? "
                       "ORDER BY ts DESC LIMIT 1", (curr_ip,))
        curr_coords = (row[0]["lat"], row[0]["lon"]) if row else None
    if curr_coords is None:
        return {"_status": "MISSING", "impossible": None,
                "ambiguity": "current_ip_not_geolocated",
                "missing": ["geolocation for current ip_address"],
                "detail": "Cannot geolocate current IP; travel check inconclusive."}

    dist = _haversine_km(prev["lat"], prev["lon"], curr_coords[0], curr_coords[1])
    dt_h = max((_ts(curr_ts) - _ts(prev["ts"])).total_seconds() / 3600.0, 1e-6)
    speed = dist / dt_h
    max_speed = config.MAX_PLAUSIBLE_SPEED_KMH
    impossible = speed > max_speed
    ambiguous = (not impossible) and speed > max_speed * 0.8
    return {
        "_status": "OK",
        "user_id": user_id,
        "prev_ip": prev["ip_address"], "prev_ts": prev["ts"],
        "curr_ip": curr_ip, "curr_ts": curr_ts,
        "distance_km": round(dist, 1),
        "delta_hours": round(dt_h, 3),
        "required_speed_kmh": round(speed, 1),
        "max_plausible_speed_kmh": max_speed,
        "impossible": impossible,
        "ambiguity": "vpn_or_roaming_possible" if ambiguous or impossible else "none",
        "note": ("VPN/roaming/carrier-NAT can produce false positives; "
                 "impossible travel is a signal, not proof."),
        "missing": [],
    }


# Demo geolocation table for transaction IPs (mirrors db/seed.py GEO).
_IP_GEO = {
    "103.86.12.9": (12.9716, 77.5946),     # Bangalore
    "103.21.55.10": (12.9716, 77.5946),   # Bangalore
    "49.37.12.8": (19.0760, 72.8777),     # Mumbai/Pune proxy
    "185.220.101.4": (55.7558, 37.6173),  # Moscow
    "203.0.113.44": (19.0760, 72.8777),   # unknown -> Mumbai proxy
    "106.215.88.20": (10.5276, 76.2144),  # Kochi
    "103.240.15.7": (12.9716, 77.5946),   # Bangalore/Chennai proxy
    "117.200.10.5": (19.0760, 72.8777),
}


def search_policies(query: str, category: str | None = None,
                    authority: str | None = None) -> dict:
    hits = policies.search(query, category=category, authority=authority)
    return {
        "_status": "OK" if hits else "MISSING",
        "query": query, "category": category, "authority": authority,
        "matches": [s.to_dict() | {"policy_id": s.policy_id} for s in hits],
        "match_count": len(hits),
        "missing": [] if hits else ["no policy sections matched query"],
    }


def simulate_kyc_check(user_id: str, mode: str = "auto",
                       device_id: str | None = None) -> dict:
    """Deterministic KYC simulator.

    mode: 'auto' derives from users.kyc_status; 'MATCH'/'MISMATCH'/'PENDING'
    force an outcome (used by tests & demo presets). Offline/PENDING never
    fabricates a result (CO-POL-KYC-007).
    """
    forced = mode.upper() if mode.upper() in ("MATCH", "MISMATCH", "PENDING") else None
    with db.get_conn() as conn:
        rows = db.q(conn, "SELECT kyc_status, risk_flags FROM users WHERE user_id = ?",
                    (user_id,))
    if not rows:
        return {"_status": "MISSING", "result": "UNKNOWN",
                "missing": ["user kyc record"],
                "detail": "No user record; KYC cannot be evaluated."}
    status = rows[0]["kyc_status"]
    if forced:
        result = forced
    elif status == "VERIFIED":
        result = "MATCH"
    elif status == "PENDING":
        result = "PENDING"
    else:
        result = "MISMATCH"
    return {
        "_status": "OK" if result != "PENDING" else "WARN",
        "user_id": user_id,
        "result": result,
        "kyc_status_db": status,
        "mode": mode,
        "device_id": device_id,
        "note": ("KYC proves identity possession only; it does NOT prove absence "
                 "of coercion/phishing/SIM-swap and never overrides GOVERNMENT rules."),
        "missing": [] if result != "PENDING" else ["live KYC not completed synchronously"],
    }


def get_tx_row(transaction_id: str) -> dict | None:
    with db.get_conn() as conn:
        rows = db.q(conn, "SELECT * FROM transactions WHERE tx_id = ?",
                    (transaction_id,))
    return rows[0] if rows else None
