import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)

# Brazil CVM & B3 specific settings
CVM_API_URL = os.getenv("CVM_API_URL", "https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/")
DATABASE_FILE = DATA_DIR / "insider_trades_br.db"
