from ingestion.models import CommitteeMembership
from ingestion.database import get_db_session

# ==============================================================================
# 1. EXPLICIT COMMITTEE ID MAPPING
# ==============================================================================
# Mapped based on official House & Senate standing committees
COMMITTEE_ID_TO_SECTOR = {
    # --- Defense & National Security ---
    "SSAS": "Defense",  # Senate Armed Services
    "HSAS": "Defense",  # House Armed Services
    "SSGA": "Defense",  # Senate Homeland Security and Governmental Affairs
    "HSHM": "Defense",  # House Homeland Security
    "SSVA": "Defense",  # Senate Veterans' Affairs
    "HSVR": "Defense",  # House Veterans' Affairs
    "SLIN": "Defense",  # Senate Intelligence (Select)
    "HLIG": "Defense",  # House Intelligence (Permanent Select)
    "HSFA": "Defense",  # House Foreign Affairs
    "SSFR": "Defense",  # Senate Foreign Relations
    
    # --- Healthcare & Pharmaceuticals ---
    "SSHR": "Healthcare",  # Senate HELP (Health, Education, Labor, and Pensions)
    "HSED": "Healthcare",  # House Education and the Workforce
    "HSIF": "Healthcare",  # House Energy and Commerce (primary regulator of FDA/drugs!)
    
    # --- Financial Services & Banking ---
    "SSBK": "Finance",     # Senate Banking, Housing, and Urban Affairs
    "HSBA": "Finance",     # House Financial Services
    "SSFI": "Finance",     # Senate Finance (Taxation, debt, trade)
    "HSWM": "Finance",     # House Ways and Means (Taxation, tariffs)
    "JSOM": "Finance",     # Joint Economic Committee
    "JSTX": "Finance",     # Joint Committee on Taxation
    
    # --- Technology & Innovation ---
    "SSCM": "Technology",  # Senate Commerce, Science, and Transportation
    "HSSY": "Technology",  # House Science, Space, and Technology
    "HSHA": "Technology",  # House Administration (Technology, voting infrastructure)
    
    # --- Energy & Utilities ---
    "SSEG": "Energy",      # Senate Energy and Natural Resources
    "SSEV": "Energy",      # Senate Environment and Public Works
    "HSII": "Energy",      # House Natural Resources
    
    # --- Consumer Defensive & Agriculture ---
    "SSAF": "Consumer Defensive",  # Senate Agriculture, Nutrition, and Forestry
    "HSAG": "Consumer Defensive",  # House Agriculture
    
    # --- Industrial & Infrastructure ---
    "HSPW": "Industrial / Materials",  # House Transportation and Infrastructure
    "SSSB": "Industrial / Materials",  # Senate Small Business and Entrepreneurship
    "HSSB": "Industrial / Materials",  # House Small Business
}

# ==============================================================================
# 2. DYNAMIC SEMANTIC KEYWORD MAPPING (Complete Safety Net)
# ==============================================================================
# If a committee name matches these patterns, it gets linked to the sector.
# This captures all joint committees, subcommittees, and select committees!
COMMITTEE_KEYWORDS = {
    "Defense": [
        "armed services", "homeland security", "veterans", "intelligence", 
        "national security", "foreign affairs", "foreign relations", "military"
    ],
    "Healthcare": [
        "health", "education", "labor", "pensions", "workforce", "pharmaceutical"
    ],
    "Finance": [
        "banking", "financial services", "ways and means", "finance", 
        "economic", "taxation", "budget", "securities", "monetary"
    ],
    "Technology": [
        "science", "space", "technology", "communications", "telecom", "artificial intelligence", "patent"
    ],
    "Energy": [
        "energy", "natural resources", "environment", "public works", "climate", "water", "oil", "nuclear"
    ],
    "Consumer Defensive": [
        "agriculture", "forestry", "nutrition", "food", "grocery", "farming"
    ],
    "Industrial / Materials": [
        "transportation", "infrastructure", "small business", "commerce", "manufacturing", "aviation", "maritime", "railroads"
    ]
}

def is_overlap(politician_id: int, sector: str) -> tuple:
    """
    Evaluates policy influence overlap for a trade.
    Returns: (bool, list[str]) -> (Is Overlap, List of overlapping committee names)
    """
    if not sector or sector == "Other":
        return False, []
        
    session = get_db_session()
    
    # Fetch all active committee memberships for this politician
    memberships = session.query(CommitteeMembership).filter_by(politician_id=politician_id).all()
    session.close()
    
    if not memberships:
        return False, []
        
    overlapping_committees = []
    
    for m in memberships:
        comm_id_clean = m.committee_id.strip().upper()
        comm_name_clean = m.committee_name.strip().lower()
        
        overlap_detected = False
        
        # Rule 1: Explicit ID Check
        # Check parent ID (e.g. 'SSAS') or subcommittee prefix
        matched_sector_by_id = None
        for cid, sec in COMMITTEE_ID_TO_SECTOR.items():
            if comm_id_clean.startswith(cid):
                matched_sector_by_id = sec
                break
                
        if matched_sector_by_id == sector:
            overlap_detected = True
            
        # Rule 2: Semantic Keyword Check (Complete Coverage Safety Net)
        if not overlap_detected:
            keywords = COMMITTEE_KEYWORDS.get(sector, [])
            for kw in keywords:
                if kw in comm_name_clean:
                    overlap_detected = True
                    break
                    
        # Rule 3: Cross-cutting Oversight exception (Appropriations / Oversight)
        # Politicians on Appropriations or Oversight/Judiciary have policy influence on ALMOST ALL sectors!
        if not overlap_detected:
            for cross_kw in ["appropriations", "oversight", "judiciary"]:
                if cross_kw in comm_name_clean:
                    overlap_detected = True
                    break
                    
        if overlap_detected:
            overlapping_committees.append(m.committee_name)
            
    # Remove duplicates
    overlapping_committees = list(set(overlapping_committees))
    
    if overlapping_committees:
        return True, overlapping_committees
    else:
        return False, []

if __name__ == "__main__":
    # Test checking logic structure
    print("[*] Testing Overlap Resolver dictionary bindings:")
    for sector, keywords in COMMITTEE_KEYWORDS.items():
        print(f"    Sector: {sector:<25} | Keyword count: {len(keywords)}")
    print(f"[+] Total explicit committee IDs registered: {len(COMMITTEE_ID_TO_SECTOR)}")
