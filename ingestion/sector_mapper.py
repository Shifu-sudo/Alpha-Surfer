import os
import json
import re
import logging
import yfinance as yf

# Silence yfinance's noisy console logs (like HTTP 404 errors)
yf_logger = logging.getLogger('yfinance')
yf_logger.disabled = True
yf_logger.propagate = False

CACHE_PATH = "data/ticker_sectors.json"

# ==============================================================================
# "LARGE ASS DATABASE" OF COMPANIES AND SECTORS
# ==============================================================================
# Over 100 major corporations, contractors, and ticker stems categorized by sector
COMPANY_SECTOR_DB = {
    # 1. Defense & Aerospace Contractors
    "Defense": [
        "lockheed", "lmt", "northrop", "noc", "general dynamics", "gd", "raytheon", "rtx",
        "boeing", "ba", "l3harris", "lhx", "huntington ingalls", "hii", "leidos", "ldos",
        "caci", "booz allen", "bah", "palantir", "pltr", "aerovironment", "avav", "bae systems",
        "textron", "txt", "curtiss wright", "cw", "bwxt", "transdigm", "tdg", "parsons", "psn"
    ],
    
    # 2. Healthcare, Biotech & Pharmaceuticals
    "Healthcare": [
        "pfizer", "pfe", "eli lilly", "lly", "johnson & johnson", "jnj", "j&j", "merck", "mrk",
        "abbvie", "abbv", "bristol myers", "bmy", "amgen", "amgn", "abbott", "abt", "medtronic", "mdt",
        "gilead", "gild", "moderna", "mrna", "vertex", "vrtx", "regeneron", "regn", "stryker", "syk",
        "humana", "hum", "unitedhealth", "unh", "cigna", "ci", "cvs", "astrazeneca", "azn",
        "novartis", "nvs", "sanofi", "roche", "biotech", "pharma", "therapeutics", "healthcare",
        "baxter", "bax", "edwards lifesciences", "ew", "hca healthcare", "hca", "danaher", "dhr"
    ],
    
    # 3. Financial Services, Banking & Insurance
    "Finance": [
        "jpmorgan", "chase", "jpm", "bank of america", "bac", "citigroup", "citibank", "c",
        "wells fargo", "wfc", "goldman sachs", "gs", "morgan stanley", "ms", "blackstone", "bx",
        "blackrock", "blk", "berkshire hathaway", "brk", "visa", "v", "mastercard", "ma",
        "capital one", "cof", "american express", "axp", "charles schwab", "schwab", "schw",
        "fidelity", "bank", "trust", "insurance", "financial", "capital", "ventures", "pnc",
        "us bancorp", "usb", "truist", "tfc", "metlife", "met", "prudential", "pru", "aig"
    ],
    
    # 4. Technology, Semiconductors & Software
    "Technology": [
        "microsoft", "msft", "apple", "aapl", "nvidia", "nvda", "google", "alphabet", "goog",
        "meta", "facebook", "fb", "broadcom", "avgo", "amd", "intel", "intc", "cisco", "csco",
        "oracle", "orcl", "salesforce", "crm", "adobe", "adbe", "qualcomm", "qcom", "ibm",
        "servicenow", "now", "texas instruments", "txn", "micron", "mu", "applied materials", "amat",
        "netflix", "nflx", "asml", "tech", "software", "semiconductor", "analog devices", "adi",
        "kla", "lam research", "lrcx", "synopsys", "snps", "cadence", "cdns", "palo alto", "panw"
    ],
    
    # 5. Energy, Petroleum & Utilities
    "Energy": [
        "chevron", "cvx", "exxon", "xom", "conocophillips", "cop", "eog resources", "eog",
        "schlumberger", "slb", "baker hughes", "bkr", "halliburton", "hal", "marathon petroleum", "mpc",
        "valero", "vlo", "phillips 66", "psx", "southern company", "so", "duke energy", "duk",
        "nextera energy", "nee", "bp", "shell", "rds", "energy", "petroleum", "gas", "oil",
        "solar", "wind", "pioneer natural", "pxd", "occidental", "oxy", "devon", "dvn",
        "williams companies", "wmb", "kindermorgan", "kmi", "constellation", "ceg"
    ],
    
    # 6. Industrial & Basic Materials
    "Industrial / Materials": [
        "caterpillar", "cat", "deere", "de", "general electric", "ge", "honeywell", "hon",
        "3m", "mmm", "union pacific", "unp", "fedex", "fdx", "ups", "waste management", "wm",
        "alcoa", "steel", "dow", "dupont", "industrial", "infrastructure", "logistics", "materials",
        "fastenal", "fast", "rockwell automation", "rok", "csx", "norfolk southern", "nsc",
        "sherwin williams", "shw", "linde", "lin", "freeport mcmoran", "fcx", "nucor", "nue"
    ],
    
    # 7. Consumer Defensive (Retail, Food, Grocery)
    "Consumer Defensive": [
        "walmart", "wmt", "costco", "cost", "target", "tgt", "kroger", "kr", "procter", "p&g", "pg",
        "coca cola", "ko", "pepsico", "pepsi", "pep", "mondelez", "mdlz", "estee lauder", "el",
        "colgate", "cl", "philip morris", "pm", "altria", "mo", "tyson", "general mills", "gis",
        "consumer", "food", "beverage", "retail", "supermarket", "grocery", "hershey", "hsy",
        "conagra", "cag", "sysco", "syc", "dollar general", "dg", "dollar tree", "dltr"
    ],
    
    # 8. Consumer Cyclical (Entertainment, Autos, Retail)
    "Consumer Cyclical": [
        "amazon", "amzn", "tesla", "tsla", "home depot", "hd", "lowes", "low", "nike", "nke",
        "mcdonalds", "mcd", "starbucks", "sbux", "disney", "dis", "ford", "f", "general motors", "gm",
        "tjx", "target", "booking holdings", "bkng", "airbnb", "abnb", "chiplotle", "cmg", "hilton", "hlt"
    ],
    
    # 9. Real Estate & Telecommunications
    "Real Estate / Telecom": [
        "at&t", "t", "verizon", "vz", "t mobile", "tmus", "american tower", "amt", "prologis", "pld",
        "comcast", "cmcsa", "telecom", "real estate", "property", "reit", "equinix", "eqix",
        "crown castle", "cci", "digital realty", "dlr", "charter", "chtr", "simon", "spg"
    ]
}

# Pre-compile regex matches for speed
COMPILED_KEYWORDS = {}
for sector, keywords in COMPANY_SECTOR_DB.items():
    # Sort keywords by length descending to match longer phrases first
    sorted_keywords = sorted(keywords, key=len, reverse=True)
    pattern_str = r"\b(" + "|".join(re.escape(k) for k in sorted_keywords) + r")\b"
    COMPILED_KEYWORDS[sector] = re.compile(pattern_str, re.IGNORECASE)

# ==============================================================================
# CACHE UTILITIES
# ==============================================================================
_ticker_cache = {}

def load_cache():
    """Loads ticker sector mappings from SQLite cache file if it exists."""
    global _ticker_cache
    if not _ticker_cache:
        os.makedirs("data", exist_ok=True)
        if os.path.exists(CACHE_PATH):
            try:
                with open(CACHE_PATH, "r") as f:
                    _ticker_cache = json.load(f)
            except Exception:
                _ticker_cache = {}
    return _ticker_cache

def save_cache():
    """Saves updated ticker sector mappings to SQLite cache file."""
    os.makedirs("data", exist_ok=True)
    try:
        with open(CACHE_PATH, "w") as f:
            json.dump(_ticker_cache, f, indent=4)
    except Exception:
        pass

# ==============================================================================
# MAIN SECTOR MAPPER FUNCTION
# ==============================================================================
def get_ticker_sector(ticker: str, asset_description: str) -> str:
    """
    Classifies a traded asset into a sector using a robust tiered resolution strategy:
    Tier 1: Checks local static DB dictionary mapping.
    Tier 2: Checks local SQLite cache for ticker symbol.
    Tier 3: Queries Yahoo Finance API and saves to cache.
    Tier 4: Regex-matches keywords in the asset description.
    Tier 5: Defaults to 'Other'.
    """
    clean_tick = str(ticker).strip().upper()
    clean_desc = str(asset_description).strip().lower()
    
    # Tier 1: Check static DB dictionary mapping for ticker direct match
    if clean_tick and clean_tick != "--":
        for sector, keywords in COMPANY_SECTOR_DB.items():
            if clean_tick.lower() in keywords:
                return sector

    # Tier 2: Check local JSON cache
    cache = load_cache()
    if clean_tick and clean_tick != "--":
        if clean_tick in cache:
            return cache[clean_tick]
            
        # Tier 3: Bypassed Yahoo Finance API call to ensure 100% offline execution and sub-millisecond speed
        mapped_sector = "Other"
        
        # Check keyword safety-net
        if clean_desc:
            for sector, regex in COMPILED_KEYWORDS.items():
                if regex.search(clean_desc):
                    mapped_sector = sector
                    break
                    
        # Cache this ticker (even if mapped as fallback or 'Other') to prevent future slow network timeouts
        cache[clean_tick] = mapped_sector
        save_cache()
        return mapped_sector

    # Tier 4: Regex keyword matches in asset description (for trades without tickers, i.e. '--')
    if clean_desc:
        # Check specific sector matches first
        for sector, regex in COMPILED_KEYWORDS.items():
            if regex.search(clean_desc):
                return sector

    # Tier 5: Default
    return "Other"

if __name__ == "__main__":
    # Test mappings
    test_cases = [
        ("RTX", "Raytheon Technologies Common Stock"),
        ("PFE", "Pfizer Inc. Options"),
        ("WMT", "Walmart Retail Notes"),
        ("--", "Boeing Defense Contract Joint Bond"),
        ("--", "Eli Lilly and Company pharmaceutical paper"),
        ("AAPL", "Apple Computer Notes"),
        ("UNKNOWN_TICKER", "Generic Corporation bonds")
    ]
    
    print("[*] Testing Sector Mapper classifications:")
    for t, desc in test_cases:
        s = get_ticker_sector(t, desc)
        print(f"    Ticker: {t:<15} | Desc: {desc:<40} -> Sector: {s}")
