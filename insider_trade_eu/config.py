import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# EU ESMA specific settings
ESMA_DISCLOSURES_URL = os.getenv("ESMA_DISCLOSURES_URL", "https://www.esma.europa.eu/")
DATABASE_FILE = DATA_DIR / "insider_trades_eu.db"
