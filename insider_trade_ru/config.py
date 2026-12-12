import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Russia specific settings
EDISCLOSURE_URL = os.getenv("EDISCLOSURE_URL", "https://www.e-disclosure.ru/")
DATABASE_FILE = DATA_DIR / "insider_trades_ru.db"
