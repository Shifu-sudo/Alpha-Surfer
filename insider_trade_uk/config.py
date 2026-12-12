import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# UK FCA specific settings
FCA_DISCLOSURES_URL = os.getenv("FCA_DISCLOSURES_URL", "https://data.fca.org.uk/")
DATABASE_FILE = DATA_DIR / "insider_trades_uk.db"
