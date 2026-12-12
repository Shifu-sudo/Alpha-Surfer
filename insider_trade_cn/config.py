import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# China specific settings
SSE_DISCLOSURES_URL = os.getenv("SSE_DISCLOSURES_URL", "http://www.sse.com.cn/")
DATABASE_FILE = DATA_DIR / "insider_trades_cn.db"
