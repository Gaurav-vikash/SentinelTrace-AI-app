"""Seed the SQLite investigation DB with the six canonical scenarios.

Timestamps are computed relative to 'now' so that impossible-travel and
velocity windows stay valid whenever the demo is run.

Run:  python -m db.seed            (or: python db/seed.py)
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.environ.get("DB_PATH", os.path.join(ROOT, "data", "sentinel.db"))
SCHEMA_PATH = os.path.join(ROOT, "db", "schema.sql")

# Approx city coordinates for ip_logs (lat, lon)
GEO = {
    "bangalore": (12.9716, 77.5946),
    "mumbai":    (19.0760, 72.8777),
    "delhi":     (28.6139, 77.2090),
    "moscow":    (55.7558, 37.6173),
    "dubai":     (25.2048, 55.2708),
    "london":    (51.5074, -0.1278),
    "new_york":  (40.7128, -74.0060),
}


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def now() -> datetime:
    return datetime.now(timezone.utc)


def connect(path: str = DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    with open(SCHEMA_PATH, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    conn.commit()


def seed(conn: sqlite3.Connection) -> None:
    # Wipe prior demo data (idempotent reseed).
    for table in ("investigation_audits", "ip_logs", "devices", "transactions",
                  "merchants", "users"):
        conn.execute(f"DELETE FROM {table}")

    t0 = now()

    # ------------------------------------------------------------------
    # USERS
    # ------------------------------------------------------------------
    users = [
        # Scenario 1: loyal cafe regular
        ("u_arjun", "Arjun Mehta", "IN", "VERIFIED", 1400, "[]", "Bengaluru",
         iso(t0 - timedelta(days=1400))),
        # Scenario 2: flagship - compromised-looking high-value crypto move
        ("u_rahul", "Rahul Verma", "IN", "VERIFIED", 900, "[]", "Mumbai",
         iso(t0 - timedelta(days=900))),
        # Scenario 3: velocity burst tester (same account as Arjun would muddy
        # scenario 1, so use a dedicated account with thin history)
        ("u_burst", "Sneha Iyer", "IN", "VERIFIED", 60, "[]", "Pune",
         iso(t0 - timedelta(days=60))),
        # Scenario 5: new-device travel booking, KYC still pending
        ("u_priya", "Priya Nair", "IN", "PENDING", 30, '["first_international_trip"]',
         "Kochi", iso(t0 - timedelta(days=30))),
        # Scenario 6: KYC MATCH but statutory cross-border/sanctions hit
        ("u_meera", "Meera Krishnan", "IN", "VERIFIED", 2100, "[]", "Chennai",
         iso(t0 - timedelta(days=2100))),
    ]
    conn.executemany(
        "INSERT INTO users VALUES (?,?,?,?,?,?,?,?)", users)

    # ------------------------------------------------------------------
    # MERCHANTS
    # ------------------------------------------------------------------
    merchants = [
        ("m_cafe_blr", "Blue Bottle Cafe - Indiranagar", "cafe", "IN", "5812",
         "LOW", 0, 450.0, iso(t0 - timedelta(days=900))),
        ("m_cafe_hyd", "Third Wave Coffee - Hyderabad", "cafe", "IN", "5812",
         "LOW", 0, 380.0, iso(t0 - timedelta(days=700))),
        ("m_cafe_pnq", "GoStops Cafe - Pune", "cafe", "IN", "5812",
         "LOW", 0, 320.0, iso(t0 - timedelta(days=500))),
        ("m_crypto_x", "CryptoFastX Exchange", "crypto", "RU", "6051",
         "HIGH", 0, 25000.0, iso(t0 - timedelta(days=200))),
        ("m_mmt", "MakeMyTrip", "travel", "IN", "4722",
         "LOW", 0, 12000.0, iso(t0 - timedelta(days=1500))),
        ("m_dubai_tr", "Gulf Crescent Trading DMCC", "retail", "AE", "5399",
         "MEDIUM", 0, 9000.0, iso(t0 - timedelta(days=400))),
        ("m_tehran_co", "Caspian General Trading", "retail", "IR", "5199",
         "SANCTIONED", 1, 15000.0, iso(t0 - timedelta(days=300))),
    ]
    conn.executemany(
        "INSERT INTO merchants VALUES (?,?,?,?,?,?,?,?,?)", merchants)

    # ------------------------------------------------------------------
    # TRANSACTIONS  (flagged txs the analyst queue would surface)
    # ------------------------------------------------------------------
    txs = [
        # SCENARIO 1 - normal cafe, known device, home city  -> APPROVE
        ("tx_s1_cafe", "u_arjun", "m_cafe_blr", 400.0, "INR",
         iso(t0 - timedelta(minutes=25)), "103.86.12.9", "dev_arjun_pixel",
         "IN", "android", "FLAGGED"),

        # SCENARIO 2 - Rahul flagship: late-night, crypto merchant,
        # Bangalore IP 8 minutes before a Moscow IP -> impossible travel
        ("tx_s2_crypto", "u_rahul", "m_crypto_x", 85000.0, "INR",
         iso(t0 - timedelta(minutes=30)), "185.220.101.4", "dev_rahul_old",
         "RU", "web", "FLAGGED"),

        # SCENARIO 3 - 12x velocity burst (13 small txs seeded below)
        ("tx_s3_burst_01", "u_burst", "m_cafe_pnq", 400.0, "INR",
         iso(t0 - timedelta(minutes=42)), "49.37.12.8", "dev_sneha_mbp",
         "IN", "ios", "FLAGGED"),

        # SCENARIO 4 - ghost user + ghost merchant (missing history)
        ("tx_s4_ghost", "u_ghost_9917", "m_ghost_5521", 2750.0, "INR",
         iso(t0 - timedelta(minutes=12)), "203.0.113.44", "dev_unknown_x",
         "IN", "web", "FLAGGED"),

        # SCENARIO 5 - MakeMyTrip 15k on a brand-new device
        ("tx_s5_mmt", "u_priya", "m_mmt", 15000.0, "INR",
         iso(t0 - timedelta(hours=3)), "106.215.88.20", "dev_priya_new_iphone",
         "IN", "ios", "FLAGGED"),

        # SCENARIO 6 - KYC-verified user, statutory-sanctioned merchant country
        ("tx_s6_sanction", "u_meera", "m_tehran_co", 48000.0, "INR",
         iso(t0 - timedelta(hours=8)), "103.240.15.7", "dev_meera_laptop",
         "IR", "web", "FLAGGED"),
    ]
    # 12 additional burst txs for u_burst inside the same 60-minute window
    burst_extra = [
        ("tx_s3_burst_02", "m_cafe_pnq", iso(t0 - timedelta(minutes=48)), "49.37.12.8"),
        ("tx_s3_burst_03", "m_cafe_hyd", iso(t0 - timedelta(minutes=44)), "49.37.12.8"),
        ("tx_s3_burst_04", "m_cafe_blr", iso(t0 - timedelta(minutes=40)), "49.37.12.8"),
        ("tx_s3_burst_05", "m_cafe_pnq", iso(t0 - timedelta(minutes=36)), "49.37.12.8"),
        ("tx_s3_burst_06", "m_cafe_hyd", iso(t0 - timedelta(minutes=33)), "49.37.12.8"),
        ("tx_s3_burst_07", "m_cafe_blr", iso(t0 - timedelta(minutes=29)), "49.37.12.8"),
        ("tx_s3_burst_08", "m_cafe_pnq", iso(t0 - timedelta(minutes=25)), "49.37.12.8"),
        ("tx_s3_burst_09", "m_cafe_hyd", iso(t0 - timedelta(minutes=21)), "49.37.12.8"),
        ("tx_s3_burst_10", "m_cafe_blr", iso(t0 - timedelta(minutes=17)), "49.37.12.8"),
        ("tx_s3_burst_11", "m_cafe_pnq", iso(t0 - timedelta(minutes=14)), "49.37.12.8"),
        ("tx_s3_burst_12", "m_cafe_hyd", iso(t0 - timedelta(minutes=10)), "49.37.12.8"),
        ("tx_s3_burst_13", "m_cafe_blr", iso(t0 - timedelta(minutes=6)), "49.37.12.8"),
    ]
    for tx_id, mid, ts, ip in burst_extra:
        txs.append((tx_id, "u_burst", mid, 400.0, "INR", ts, ip,
                    "dev_sneha_mbp", "IN", "ios", "FLAGGED"))

    conn.executemany(
        "INSERT INTO transactions VALUES (?,?,?,?,?,?,?,?,?,?,?)", txs)

    # ------------------------------------------------------------------
    # IP LOGS  (previous locations for impossible-travel checks)
    # ------------------------------------------------------------------
    ip_logs = [
        # Arjun: steady Bangalore
        ("u_arjun", "103.86.12.9", *GEO["bangalore"], iso(t0 - timedelta(days=2))),
        ("u_arjun", "103.86.12.9", *GEO["bangalore"], iso(t0 - timedelta(hours=6))),
        # Rahul: Bangalore IP 8 min before the Moscow transaction -> impossible
        ("u_rahul", "103.21.55.10", *GEO["bangalore"], iso(t0 - timedelta(minutes=38))),
        ("u_rahul", "103.21.55.10", *GEO["bangalore"], iso(t0 - timedelta(days=1))),
        # Sneha: steady Pune
        ("u_burst", "49.37.12.8", *GEO["mumbai"], iso(t0 - timedelta(minutes=70))),
        ("u_burst", "49.37.12.8", *GEO["mumbai"], iso(t0 - timedelta(days=3))),
        # Priya: was in Kochi (use Mumbai coords as proxy) then Delhi-ish new IP
        ("u_priya", "117.200.10.5", *GEO["mumbai"], iso(t0 - timedelta(days=1))),
        # Meera: steady Chennai-ish (use Bangalore coords, plausible domestic)
        ("u_meera", "103.240.15.7", *GEO["bangalore"], iso(t0 - timedelta(hours=12))),
        ("u_meera", "103.240.15.7", *GEO["bangalore"], iso(t0 - timedelta(days=2))),
    ]
    conn.executemany(
        "INSERT INTO ip_logs (user_id, ip_address, lat, lon, ts) VALUES (?,?,?,?,?)",
        ip_logs)

    # ------------------------------------------------------------------
    # DEVICES
    # ------------------------------------------------------------------
    devices = [
        ("u_arjun", "dev_arjun_pixel", iso(t0 - timedelta(days=1400)),
         iso(t0 - timedelta(hours=1)), "KNOWN"),
        ("u_rahul", "dev_rahul_old", iso(t0 - timedelta(days=900)),
         iso(t0 - timedelta(hours=5)), "KNOWN"),
        ("u_burst", "dev_sneha_mbp", iso(t0 - timedelta(days=60)),
         iso(t0 - timedelta(minutes=6)), "KNOWN"),
        ("u_priya", "dev_priya_old_android", iso(t0 - timedelta(days=30)),
         iso(t0 - timedelta(days=4)), "KNOWN"),
        # Priya's flagged tx uses a NEW device -> STEP_UP_AUTH trigger
        ("u_meera", "dev_meera_laptop", iso(t0 - timedelta(days=2100)),
         iso(t0 - timedelta(hours=8)), "KNOWN"),
    ]
    conn.executemany(
        "INSERT INTO devices VALUES (?,?,?,?,?)", devices)

    conn.commit()


def main() -> None:
    conn = connect(DB_PATH)
    init_db(conn)
    seed(conn)
    counts = {
        t: conn.execute(f"SELECT COUNT(*) c FROM {t}").fetchone()["c"]
        for t in ("users", "merchants", "transactions", "ip_logs",
                  "devices", "investigation_audits")
    }
    conn.close()
    print(f"Seeded {DB_PATH}: {counts}")


if __name__ == "__main__":
    sys.exit(main())
