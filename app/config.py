import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DB_PATH = os.environ.get("DB_PATH", str(ROOT / "data" / "sentinel.db"))
POLICY_PATH = os.environ.get("POLICY_PATH", str(ROOT / "data" / "policies.md"))

VELOCITY_WINDOW_MINUTES = int(os.environ.get("VELOCITY_WINDOW_MINUTES", "60"))
VELOCITY_BURST_THRESHOLD = int(os.environ.get("VELOCITY_BURST_THRESHOLD", "12"))
FAST_PATH_MAX_AMOUNT = float(os.environ.get("FAST_PATH_MAX_AMOUNT", "2000"))
DEEP_AUDIT_MIN_AMOUNT = float(os.environ.get("DEEP_AUDIT_MIN_AMOUNT", "50000"))
MAX_PLAUSIBLE_SPEED_KMH = float(os.environ.get("MAX_PLAUSIBLE_SPEED_KMH", "1000"))

ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "")
LLM_MODEL = os.environ.get("LLM_MODEL", os.environ.get("OPENAI_MODEL", ""))
