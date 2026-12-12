import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# South Africa specific settings
JSE_SENS_URL = os.getenv("JSE_SENS_URL", "https://www.jse.co.za/sens")
DATABASE_FILE = DATA_DIR / "insider_trades_za.db"
