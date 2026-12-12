import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# India SEBI/NSE specific settings
NSE_CORPORATE_API = os.getenv("NSE_CORPORATE_API", "https://www.nseindia.com/api/corporates-pit")
DATABASE_FILE = DATA_DIR / "insider_trades_in.db"
