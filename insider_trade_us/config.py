import os
from dotenv import load_dotenv

# Load shared root .env first, then any local overrides
load_dotenv(os.path.join(os.path.dirname(__file__), '..', '.env'))

# ── Database ─────────────────────────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///data/insider_trades.db")

# ── Congress API ───────────────────────────────────────────────────────────────
USER_AGENT = os.getenv(
    "USER_AGENT",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
)

# ── OpenAI (PDF AI parser) ────────────────────────────────────────────────────
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# ── Signal Pipeline ───────────────────────────────────────────────────────────
ALERT_THRESHOLD = float(os.getenv("ALERT_THRESHOLD", "0.80"))
DAYS_LOOKBACK   = int(os.getenv("DAYS_LOOKBACK", "7"))
HOLDING_DAYS    = int(os.getenv("HOLDING_DAYS", "45"))

# ── ML Feature flags ──────────────────────────────────────────────────────────
USE_BWGNN = os.getenv("USE_BWGNN", "false").lower() == "true"
