"""
Brazil Politician Financial Disclosure Scraper
================================================
Ingests asset declarations from:
  - Câmara dos Deputados (House): dados.camara.leg.br API v2
  - Senado Federal: dadosabertos.senado.leg.br API
  - Comissão de Ética Pública (CEP): cep.gov.br annual declarations (PDFs)

For text-based PDFs: pdfplumber (fast, structured)
For scanned PDFs: pdf_ai_extractor.extract_trades_from_pdf(..., lang='por')

B3 ticker mapping: rapidfuzz fuzzy match at 85% threshold against a static CSV
of B3-listed companies.

Usage:
    from insider_trade_br.ingestion.brazil_scraper import BrazilDisclosureScraper
    scraper = BrazilDisclosureScraper()
    disclosures = scraper.fetch_disclosures(since_date='2024-01-01')
    trades      = scraper.extract_trades(disclosures)
"""

import os
import csv
import io
import re
import time
import json
import datetime
import requests
import pdfplumber
from pathlib import Path
from typing import Optional

try:
    from rapidfuzz import process as rfprocess, fuzz
    HAS_RAPIDFUZZ = True
except ImportError:
    HAS_RAPIDFUZZ = False
    print("[!] Brazil Scraper: rapidfuzz not installed. Ticker fuzzy matching disabled.")

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; InsiderBot/1.0; +https://github.com/jeltevdh/Insider)",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}

# ── B3 Ticker mapping ─────────────────────────────────────────────────────────
_ROOT = Path(__file__).resolve().parent.parent.parent
_B3_CSV = _ROOT / "data" / "b3_listed_companies.csv"
_FUZZY_THRESHOLD = 85  # rapidfuzz score threshold (0-100)

def _load_b3_lookup() -> dict[str, str]:
    """
    Returns {normalized_company_name: B3_ticker} from static CSV.
    Expected CSV columns: ticker, company_name
    Falls back to empty dict if file not found.
    """
    if not _B3_CSV.exists():
        print(f"[!] Brazil Scraper: B3 listings CSV not found at {_B3_CSV}. No ticker mapping available.")
        return {}
    lookup = {}
    with open(_B3_CSV, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            name = row.get("company_name", "").strip().upper()
            ticker = row.get("ticker", "").strip().upper()
            if name and ticker:
                lookup[name] = ticker
    print(f"[+] Brazil Scraper: Loaded {len(lookup)} B3 company→ticker mappings.")
    return lookup


def fuzzy_map_ticker(raw_name: str, b3_lookup: dict[str, str]) -> Optional[str]:
    """
    Uses rapidfuzz to match raw issuer name against B3 company names.
    Returns the B3 ticker if best match score >= threshold, else None.
    """
    if not HAS_RAPIDFUZZ or not b3_lookup:
        return None
    raw = raw_name.strip().upper()
    if not raw:
        return None
    result = rfprocess.extractOne(raw, b3_lookup.keys(), scorer=fuzz.token_sort_ratio)
    if result and result[1] >= _FUZZY_THRESHOLD:
        matched_name = result[0]
        return b3_lookup[matched_name]
    return None


# ── Câmara API ────────────────────────────────────────────────────────────────
CAMARA_API_BASE = "https://dadosabertos.camara.leg.br/api/v2"

def _fetch_camara_deputies() -> list[dict]:
    """Fetches current list of federal deputies from Câmara API v2."""
    url = f"{CAMARA_API_BASE}/deputados"
    params = {"itens": 100, "ordem": "ASC", "ordenarPor": "nome"}
    deputies = []
    page = 1
    while True:
        try:
            params["pagina"] = page
            r = requests.get(url, params=params, headers=HEADERS, timeout=20)
            r.raise_for_status()
            data = r.json().get("dados", [])
            if not data:
                break
            deputies.extend(data)
            page += 1
            time.sleep(0.3)
            if page > 10:  # safety cap at 1000 deputies
                break
        except Exception as e:
            print(f"[!] Brazil Scraper: Câmara deputies fetch error: {e}")
            break
    print(f"[+] Brazil Scraper: Fetched {len(deputies)} deputies from Câmara API.")
    return deputies


def _fetch_camara_financial_disclosures(deputy_id: int, since_date: str) -> list[dict]:
    """
    Fetches financial declaration links for a deputy.
    Note: Câmara API does not expose asset declarations directly;
    we retrieve the deputy profile for cross-reference and use
    the transparency portal for PDF links.
    """
    # Câmara API v2 does not have a dedicated /despesas endpoint for asset declarations.
    # Asset declarations are published as PDFs on the TSE/CEAP portal.
    # We return placeholder metadata; PDF download is handled in extract_trades().
    return []


def _fetch_senado_financial_disclosures(since_date: str) -> list[dict]:
    """
    Fetches senator financial disclosure metadata from Senado API.
    Returns a list of {politician_name, chamber, date, pdf_url, filing_id}.
    """
    # Senado open data: https://dadosabertos.senado.leg.br/dataset/
    # Senators publish their patrimônio declarations; links to PDFs are on the site.
    # We pull the senator list and construct CEP PDF URLs.
    url = "https://dadosabertos.senado.leg.br/api/v1/senador/lista/atual"
    disclosures = []
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        r.raise_for_status()
        senators = r.json().get("ListaParlamentarEmExercicio", {}).get("Parlamentares", {}).get("Parlamentar", [])
        for s in senators:
            name = s.get("IdentificacaoParlamentar", {}).get("NomeParlamentar", "")
            if name:
                disclosures.append({
                    "politician_name": name,
                    "chamber": "Senado",
                    "date": since_date,
                    "pdf_url": None,   # CEP declarations linked from individual profiles
                    "filing_id": f"BR_SEN_{re.sub(r'[^A-Z]', '', name.upper()[:12])}",
                    "html_content": None,
                    "raw_text": None,
                })
        print(f"[+] Brazil Scraper: Fetched {len(disclosures)} senator records.")
    except Exception as e:
        print(f"[!] Brazil Scraper: Senado API fetch error: {e}")
    return disclosures


def _fetch_cep_disclosures(since_date: str) -> list[dict]:
    """
    Fetches Comissão de Ética Pública (CEP) annual asset declaration PDFs.
    CEP publishes declarations for senior executive branch officials.
    Source: https://www.gov.br/secretariageral/pt-br/composicao/comissao-de-etica-publica/declaracoes
    """
    # CEP does not have a machine-readable API; declarations are PDF links on their page.
    # We hardcode the known declaration index URL and parse links.
    cep_index_url = "https://www.gov.br/secretariageral/pt-br/composicao/comissao-de-etica-publica/declaracoes"
    disclosures = []
    try:
        from bs4 import BeautifulSoup
        r = requests.get(cep_index_url, headers=HEADERS, timeout=30)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        for link in soup.find_all("a", href=True):
            href = link["href"]
            if ".pdf" in href.lower():
                label = link.get_text(strip=True)
                pdf_url = href if href.startswith("http") else f"https://www.gov.br{href}"
                disclosures.append({
                    "politician_name": label or "CEP Official",
                    "chamber": "Executive",
                    "date": since_date,
                    "pdf_url": pdf_url,
                    "filing_id": f"BR_CEP_{abs(hash(pdf_url)) % 10**8}",
                    "html_content": None,
                    "raw_text": None,
                })
        print(f"[+] Brazil Scraper: Found {len(disclosures)} CEP declaration PDFs.")
    except Exception as e:
        print(f"[!] Brazil Scraper: CEP scrape error: {e}")
    return disclosures


# ── PDF Trade Extraction ──────────────────────────────────────────────────────

def _parse_pdf_for_trades(pdf_url: str, b3_lookup: dict) -> list[dict]:
    """
    Downloads a PDF and extracts equity trade rows.
    - Tries pdfplumber for text-based PDFs first (fast).
    - Falls back to AI OCR extractor with lang='por' for scanned PDFs.
    """
    try:
        r = requests.get(pdf_url, headers=HEADERS, timeout=40)
        r.raise_for_status()
        pdf_bytes = r.content
    except Exception as e:
        print(f"[!] Brazil Scraper: Failed to download PDF {pdf_url}: {e}")
        return []

    trades = []

    # Try pdfplumber first
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            full_text = "\n".join(page.extract_text() or "" for page in pdf.pages)

        if len(full_text.strip()) > 200:
            trades = _parse_br_text_to_trades(full_text, b3_lookup)
            if trades:
                return trades
    except Exception as e:
        print(f"[!] Brazil Scraper: pdfplumber failed: {e}")

    # Fallback to AI OCR with Portuguese language
    try:
        import sys
        _r = Path(__file__).resolve().parent.parent.parent
        if str(_r) not in sys.path:
            sys.path.insert(0, str(_r))
        from ingestion.pdf_ai_extractor import extract_trades_from_pdf
        ai_trades = extract_trades_from_pdf(pdf_bytes, lang="por")
        for t in ai_trades:
            raw_name = t.get("asset_name", "") or t.get("stock_name", "")
            ticker = t.get("ticker") or fuzzy_map_ticker(raw_name, b3_lookup)
            if ticker and ticker != "--":
                # Convert to B3 yfinance format
                b3_ticker = f"{ticker}.SA" if not ticker.endswith(".SA") else ticker
                trades.append({
                    "stock_ticker": b3_ticker,
                    "stock_name": raw_name,
                    "original_name": raw_name,
                    "purchased_or_sold": _normalize_tx_type(t.get("tx_type", "")),
                    "transaction_date": t.get("tx_date"),
                    "amount": t.get("amount", ""),
                    "owner": t.get("owner", "Self"),
                    "country": "BR",
                })
    except Exception as e:
        print(f"[!] Brazil Scraper: AI OCR fallback failed: {e}")

    return trades


def _parse_br_text_to_trades(text: str, b3_lookup: dict) -> list[dict]:
    """
    Parses raw Portuguese text from Câmara/Senado asset declarations.
    Looks for patterns like:
      Ações | Petrobras S.A. | Compra | 2024-03-15 | R$ 50.000
    Returns a list of normalised trade dicts.
    """
    trades = []
    # Match Brazilian transaction patterns (flexible regex)
    # Pattern: company name, transaction type (Compra/Venda), date, amount
    pattern = re.compile(
        r"(?P<asset_type>Ações|Fundos|Renda Fixa)\s*[\|;,]?\s*"
        r"(?P<company>[A-Za-zÀ-ÿ0-9 \.,&]+?)\s*[\|;,]\s*"
        r"(?P<tx_type>Compra|Venda|Aquisição|Alienação)\s*[\|;,]\s*"
        r"(?P<date>\d{2}[\/\-\.]\d{2}[\/\-\.]\d{2,4})\s*[\|;,]\s*"
        r"(?P<amount>R\$\s*[\d\.\,]+)",
        re.IGNORECASE | re.MULTILINE,
    )
    for m in pattern.finditer(text):
        company_raw = m.group("company").strip()
        tx_date = _parse_br_date(m.group("date"))
        if not tx_date:
            continue
        ticker = fuzzy_map_ticker(company_raw, b3_lookup)
        if not ticker:
            continue
        b3_ticker = f"{ticker}.SA" if not ticker.endswith(".SA") else ticker
        trades.append({
            "stock_ticker": b3_ticker,
            "stock_name": company_raw,
            "original_name": company_raw,
            "purchased_or_sold": _normalize_tx_type(m.group("tx_type")),
            "transaction_date": tx_date,
            "amount": m.group("amount").strip(),
            "owner": "Self",
            "country": "BR",
        })
    return trades


def _normalize_tx_type(raw: str) -> str:
    """Maps Portuguese transaction keywords to English standard values."""
    r = (raw or "").strip().upper()
    if r in ("COMPRA", "AQUISIÇÃO", "PURCHASE", "BUY"):
        return "Purchase"
    if r in ("VENDA", "ALIENAÇÃO", "SALE", "SELL"):
        return "Sale"
    return raw.title() if raw else "Purchase"


def _parse_br_date(raw: str) -> Optional[str]:
    """Parses dd/mm/yyyy or dd-mm-yyyy or dd.mm.yyyy → YYYY-MM-DD."""
    raw = raw.strip()
    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


# ── Public Scraper Class ──────────────────────────────────────────────────────

class BrazilDisclosureScraper:
    """
    Unified scraper for Brazilian federal politician financial disclosures.

    Sources:
      - Câmara dos Deputados (API v2)
      - Senado Federal (open data API)
      - Comissão de Ética Pública (CEP) — executive branch

    Example:
        scraper = BrazilDisclosureScraper()
        disclosures = scraper.fetch_disclosures(since_date='2024-01-01')
        trades = scraper.extract_trades(disclosures)
    """

    def __init__(self):
        self.b3_lookup = _load_b3_lookup()
        self.total_filings = 0
        self.total_trades = 0

    def fetch_disclosures(self, since_date: str) -> list[dict]:
        """
        Fetches disclosure metadata from all three sources.
        Returns list of dicts with: politician_name, chamber, date, pdf_url, filing_id.
        """
        print(f"\n[*] Brazil Scraper: Fetching disclosures since {since_date}...")
        all_disclosures = []

        # Senado
        all_disclosures.extend(_fetch_senado_financial_disclosures(since_date))

        # CEP (executive branch)
        all_disclosures.extend(_fetch_cep_disclosures(since_date))

        # Câmara (deputies) — metadata only, PDF extraction separate
        deputies = _fetch_camara_deputies()
        for dep in deputies:
            dep_id = dep.get("id")
            name = dep.get("nome", "")
            if dep_id and name:
                all_disclosures.append({
                    "politician_name": name,
                    "chamber": "Câmara",
                    "date": since_date,
                    "pdf_url": None,  # Would need to crawl individual pages
                    "filing_id": f"BR_DEP_{dep_id}",
                    "html_content": None,
                    "raw_text": None,
                })

        self.total_filings = len(all_disclosures)
        print(f"[+] Brazil Scraper: Total disclosures fetched: {self.total_filings}")
        return all_disclosures

    def extract_trades(self, disclosures: list[dict]) -> list[dict]:
        """
        Downloads and parses each disclosure PDF/HTML, extracts equity trade rows.
        Returns list of normalised trade dicts with B3 tickers (e.g. 'PETR4.SA').
        """
        all_trades = []
        for disc in disclosures:
            pdf_url = disc.get("pdf_url")
            if not pdf_url:
                continue
            try:
                trades = _parse_pdf_for_trades(pdf_url, self.b3_lookup)
                for t in trades:
                    t["politician_name"] = disc["politician_name"]
                    t["chamber"]         = disc["chamber"]
                    t["filing_id"]       = disc["filing_id"]
                    t["filing_date"]     = disc["date"]
                all_trades.extend(trades)
                time.sleep(0.5)  # Be polite to government servers
            except Exception as e:
                print(f"[!] Brazil Scraper: Trade extraction failed for {disc['filing_id']}: {e}")

        self.total_trades = len(all_trades)
        print(f"[+] Brazil Scraper: Extracted {self.total_trades} trades total.")
        return all_trades

    def run(self, since_date: str) -> tuple[list[dict], list[dict]]:
        """Single-call interface: fetch disclosures and extract trades."""
        disclosures = self.fetch_disclosures(since_date)
        trades = self.extract_trades(disclosures)
        return disclosures, trades


# ── CLI test mode ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Brazil Disclosure Scraper")
    parser.add_argument("--since", default="2024-01-01", help="Start date YYYY-MM-DD")
    parser.add_argument("--test", action="store_true", help="Dry-test mode (no DB writes)")
    args = parser.parse_args()

    scraper = BrazilDisclosureScraper()
    disclosures, trades = scraper.run(since_date=args.since)
    print(f"\n=== Brazil Scraper Results ===")
    print(f"Disclosures : {len(disclosures)}")
    print(f"Trades      : {len(trades)}")
    for t in trades[:10]:
        print(f"  [{t.get('purchased_or_sold')}] {t.get('stock_ticker')} | {t.get('politician_name')} | {t.get('transaction_date')}")
