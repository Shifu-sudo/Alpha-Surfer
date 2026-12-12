import re
import io
from datetime import datetime, date
from bs4 import BeautifulSoup
import pdfplumber

# Setup path fallback for execution environments
try:
    from ingestion.pdf_ai_extractor import extract_trades_from_pdf, check_pdf_is_scanned
except ImportError:
    from pdf_ai_extractor import extract_trades_from_pdf, check_pdf_is_scanned

# Politician Name Normalization Dictionary (Ported from burd5 DBT transforms)
NAME_SPELLING_CORRECTIONS = {
    # Senate corrections
    'Ladda Duckworth': 'Tammy Duckworth',
    'Rafael Cruz': 'Ted Cruz',
    'Daniel Sullivan': 'Dan Sullivan',
    'Debra Fischer': 'Deb Fischer',
    'Chris Hollen': 'Chris Van Hollen',
    'JD Vance': 'J.D. (James) Vance',
    'Jeffry Flake': 'Jeff Flake',
    'Jerry Moran,': 'Jerry Moran',
    'Thomas Udall': 'Tom Udall',
    'William IV': 'Bill Hagerty',
    'Jefferson III': 'Jefferson Sessions',
    'Joseph III': 'Joe Manchin',
    # House corrections
    'Richard Neal FACS': 'Richard Neal',
    'Neal FACS': 'Richard Neal',
    'A. Drew Ferguson IV': 'Drew Ferguson',
    'Drew Ferguson IV': 'Drew Ferguson',
    'Donald Sternoff Beyer, Jr.': 'Don Beyer',
    'Donald S. Beyer, Jr.': 'Don Beyer',
    'Earl Blumenauer': 'Earl Blumenauer',
}

def clean_politician_name(name: str) -> str:
    """Cleans up names by removing prefixes/titles and applying standard spell corrections."""
    if not name:
        return "Unknown"
        
    # Remove titles
    name = re.sub(r'^(Hon\.|Mr\.|Ms\.|Mrs\.|Representative|Senator)\s+', '', name, flags=re.IGNORECASE)
    name = name.strip()
    
    # Apply DBT spelling corrections
    for raw_spelling, clean_spelling in NAME_SPELLING_CORRECTIONS.items():
        if raw_spelling in name:
            name = clean_spelling
            break
            
    # Remove double spaces
    name = re.sub(r'\s+', ' ', name)
    return name.strip()

def extract_ticker_from_text(text: str) -> str:
    """Uses regex to search for ticker symbols inside company/asset descriptions (e.g. (AAPL) or (AAPL) [ST])."""
    if not text:
        return "--"
        
    # Pattern 1: Look for ticker inside parentheses, e.g. (AAPL) or (MSFT)
    match_paren = re.search(r'\(([A-Z]{1,5})\)', text)
    if match_paren:
        return match_paren.group(1).upper()
        
    # Pattern 2: Look for ticker before [ST] abbreviation, e.g. FERG [ST] or NFLX [ST]
    match_st = re.search(r'\b([A-Z]{1,5})\b\s*\[ST\]', text)
    if match_st:
        return match_st.group(1).upper()
        
    # Pattern 3: Generically look for 1-5 uppercase characters at the start of words
    # but filter out common words like US, ST, PDF, PTR, SP, JT, DC
    # Often tickers are in capitals. Let's look for standard patterns
    return "--"

def parse_date_string(date_str: str) -> date:
    """Parses date string (supporting MM/DD/YYYY, YYYY-MM-DD, or text-heavy dates) to Python date object."""
    if not date_str:
        return date.today()
        
    # Normalise whitespace
    date_str = date_str.strip()
    
    # Try parsing standard YYYY-MM-DD first
    try:
        return datetime.strptime(date_str, "%Y-%m-%d").date()
    except ValueError:
        pass
        
    # Try parsing MM/DD/YYYY
    # Often contains garbage text around it
    match = re.search(r'(\d{1,2})/(\d{1,2})/(\d{4})', date_str)
    if match:
        m, d, y = match.groups()
        try:
            return date(int(y), int(m), int(d))
        except ValueError:
            pass
            
    return date.today()

def parse_senate_html_table(html_content: str) -> list[dict]:
    """Parses the transactions table from an electronic Senate disclosure HTML snippet."""
    soup = BeautifulSoup(html_content, 'html.parser')
    trades = []
    
    table = soup.find('table')
    if not table:
        return []
        
    rows = table.find_all('tr')
    headers = []
    
    # Extract headers
    if rows:
        headers = [th.text.strip().lower() for th in rows[0].find_all(['th', 'td'])]
        
    for row in rows[1:]:
        cells = [td.text.strip() for td in row.find_all('td')]
        if len(cells) < len(headers) or not cells:
            continue
            
        # Map headers
        cell_dict = dict(zip(headers, cells))
        
        # Identify columns
        tx_date_str = cell_dict.get('transaction date') or cell_dict.get('date') or ""
        owner = cell_dict.get('owner') or ""
        ticker = cell_dict.get('ticker') or ""
        asset_name = cell_dict.get('asset name') or cell_dict.get('asset') or ""
        tx_type = cell_dict.get('type') or ""
        amount = cell_dict.get('amount') or ""
        
        # Clean ticker
        ticker = ticker.strip().upper()
        if not ticker or ticker == "--" or len(ticker) > 5:
            ticker = extract_ticker_from_text(asset_name)
            
        # Clean transaction type
        clean_tx_type = "Purchase"
        tx_type_upper = tx_type.upper()
        if "SALE" in tx_type_upper:
            clean_tx_type = "Sale (partial)" if "PARTIAL" in tx_type_upper else "Sale"
        elif "EXCHANGE" in tx_type_upper:
            clean_tx_type = "Exchange"
            
        trades.append({
            "stock_ticker": ticker if ticker != "--" else "--",
            "stock_name": re.sub(r'\s+', ' ', asset_name).strip(),
            "purchased_or_sold": clean_tx_type,
            "transaction_date": parse_date_string(tx_date_str),
            "amount": amount.strip(),
            "owner": owner.strip() if owner in ["Self", "Spouse", "Joint", "Child"] else ""
        })
        
    return trades

def parse_disclosure_trades(pdf_bytes: bytes = None, html_content: str = None, 
                            politician_name: str = "Unknown", chamber: str = "House") -> list[dict]:
    """Main parsing orchestrator that decides whether to parse Senate HTML, pdfplumber grids, or invoke AI OCR."""
    politician_name = clean_politician_name(politician_name)
    
    # 1. Parse Senate Electronic HTML if provided
    if html_content:
        print(f"[*] Parser: Parsing electronic HTML table for {politician_name} ({chamber})...")
        trades = parse_senate_html_table(html_content)
        # Apply name cleaning
        for t in trades:
            t["politician_name"] = politician_name
        return trades
        
    if not pdf_bytes:
        return []
        
    # 2. Check if PDF is scanned, if so skip gracefully to prevent native CPU crashes
    if check_pdf_is_scanned(pdf_bytes):
        print(f"[*] Parser: Scanned PDF detected for {politician_name} ({chamber}). Skipping scanned document (requires OCR).")
        return []
        
    # 3. Parse searchable vector PDF using pdfplumber with column cell alignment settings
    print(f"[*] Parser: Parsing searchable vector PDF for {politician_name} ({chamber})...")
    trades = []
    
    try:
        pdf_file = io.BytesIO(pdf_bytes)
        with pdfplumber.open(pdf_file) as pdf:
            for page in pdf.pages:
                # Use custom cell boundaries to align grid cells correctly, avoiding column merges
                settings = page.debug_tablefinder()
                col_lines = [line[0] for line in settings.__dict__['cells']]
                table_settings = {
                    "vertical_strategy": "lines", 
                    "horizontal_strategy": "lines",
                    "explicit_vertical_lines": col_lines
                }
                
                table = page.extract_table(table_settings=table_settings)
                if not table:
                    table = page.extract_table()
                    
                if not table:
                    continue
                    
                for row in table:
                    if len(row) < 7:
                        continue
                        
                    # Clean columns
                    owner = row[1].replace("\x00", "").strip() if row[1] else ""
                    asset = row[2].replace("\x00", "").strip() if row[2] else ""
                    tx_type = row[3].replace("\x00", "").strip() if row[3] else ""
                    tx_date = row[4].replace("\x00", "").strip() if row[4] else ""
                    amount = row[6].replace("\x00", "").strip() if row[6] else ""
                    
                    # Normalize empty strings
                    asset = re.sub(r'\s+', ' ', asset).strip()
                    if "Asset" in asset or "Transaction" in tx_type or not tx_type:
                        continue
                        
                    # Filter/normalize transaction types
                    clean_tx_type = "Purchase"
                    tx_type_upper = tx_type.upper()
                    if tx_type_upper.startswith("P"):
                        clean_tx_type = "Purchase"
                    elif tx_type_upper.startswith("S (PARTIAL)"):
                        clean_tx_type = "Sale (partial)"
                    elif tx_type_upper.startswith("S"):
                        clean_tx_type = "Sale"
                    elif tx_type_upper.startswith("E"):
                        clean_tx_type = "Exchange"
                    else:
                        continue
                        
                    # Extract Ticker from asset text
                    ticker = extract_ticker_from_text(asset)
                    
                    # Add trade record
                    trades.append({
                        "stock_ticker": ticker,
                        "stock_name": asset,
                        "purchased_or_sold": clean_tx_type,
                        "transaction_date": parse_date_string(tx_date),
                        "amount": amount,
                        "owner": owner if owner in ["SP", "DC", "JT"] else ""
                    })
    except Exception as e:
        print(f"[!] Parser: Standard PDF plumbing failed: {e}")
        
    return trades
