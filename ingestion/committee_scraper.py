import requests
from ingestion.models import CommitteeMembership, Politician
from ingestion.database import get_db_session

LEGISLATORS_URL = "https://raw.githubusercontent.com/unitedstates/congress-legislators/gh-pages/legislators-current.json"
COMMITTEES_URL = "https://raw.githubusercontent.com/unitedstates/congress-legislators/gh-pages/committees-current.json"
MEMBERSHIP_URL = "https://raw.githubusercontent.com/unitedstates/congress-legislators/gh-pages/committee-membership-current.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}

def clean_name(name: str) -> str:
    """Standardizes lawmaker names for high-precision comparison."""
    if not name:
        return ""
    name = name.lower()
    for prefix in ["hon.", "mr.", "ms.", "mrs.", "dr.", "representative", "senator", "rep.", "sen."]:
        if name.startswith(prefix):
            name = name[len(prefix):]
    for suffix in ["jr.", "sr.", "iii", "iv", "ii"]:
        if name.endswith(suffix):
            name = name[:-len(suffix)]
    return name.replace(",", "").replace(".", "").replace("'", "").replace("-", " ").strip()

def scrape_and_populate_committees():
    """Fetches committees and current memberships from Github gh-pages feeds, matches them, and populates SQLite."""
    print("[*] Committee Scraper: Fetching Congressional database feeds...")
    
    try:
        legislators_resp = requests.get(LEGISLATORS_URL, headers=HEADERS, timeout=15)
        committees_resp = requests.get(COMMITTEES_URL, headers=HEADERS, timeout=15)
        membership_resp = requests.get(MEMBERSHIP_URL, headers=HEADERS, timeout=15)
        
        if not (legislators_resp.status_code == 200 and committees_resp.status_code == 200 and membership_resp.status_code == 200):
            print("[!] Committee Scraper: Failed to fetch data feeds. Status codes:")
            print(f"    Legislators: {legislators_resp.status_code} | Committees: {committees_resp.status_code} | Memberships: {membership_resp.status_code}")
            return False
            
        legislators = legislators_resp.json()
        committees_list = committees_resp.json()
        memberships = membership_resp.json()
        
    except Exception as e:
        print(f"[!] Committee Scraper: Exception occurred during HTTP download: {e}")
        return False
        
    session = get_db_session()
    
    # 1. Build a lookup of committee ID (e.g. 'SSAF') to full name and chamber
    committee_lookup = {}
    for comm in committees_list:
        comm_id = comm.get("thomas_id")
        comm_name = comm.get("name")
        comm_type = comm.get("type", "house")
        if comm_id and comm_name:
            committee_lookup[comm_id] = {
                "name": comm_name,
                "chamber": "Senate" if comm_type == "senate" else "House"
            }
            
        # Add subcommittees under parent ID if applicable
        subcomms = comm.get("subcommittees", [])
        for sub in subcomms:
            sub_id = sub.get("thomas_id")
            sub_name = sub.get("name")
            if sub_id and sub_name and comm_id:
                # Compound thomas_id is used for membership lists
                full_sub_id = f"{comm_id}{sub_id}"
                committee_lookup[full_sub_id] = {
                    "name": f"{comm_name} - Subcommittee on {sub_name}",
                    "chamber": "Senate" if comm_type == "senate" else "House"
                }

    # 2. Match database politicians to Bioguide IDs
    db_politicians = session.query(Politician).all()
    print(f"[*] Committee Scraper: Matching {len(db_politicians)} database politicians to official Bioguide profiles...")
    
    bioguide_to_pol_id = {}
    matched_count = 0
    
    for db_pol in db_politicians:
        db_clean = clean_name(db_pol.name)
        matched = False
        
        for leg in legislators:
            leg_name_dict = leg.get("name", {})
            first = leg_name_dict.get("first", "")
            last = leg_name_dict.get("last", "")
            full = leg_name_dict.get("official_full", f"{first} {last}")
            bioguide_id = leg.get("id", {}).get("bioguide")
            
            if not bioguide_id:
                continue
                
            leg_clean_full = clean_name(full)
            leg_clean_fl = clean_name(f"{first} {last}")
            
            # Match rules: exact, subset, or first+last name overlap
            if (db_clean == leg_clean_full or 
                db_clean == leg_clean_fl or 
                (clean_name(last) in db_clean and clean_name(first) in db_clean)):
                bioguide_to_pol_id[bioguide_id] = db_pol.id
                matched_count += 1
                matched = True
                break
                
        if not matched:
            # Fallback print for debugging (in case spelling varies greatly)
            pass

    print(f"[+] Committee Scraper: Successfully matched {matched_count}/{len(db_politicians)} politicians to official Bioguide IDs.")
    
    # 3. Clear old committee memberships to prevent stale/duplicate entries
    session.query(CommitteeMembership).delete()
    session.commit()
    
    # 4. Map committee memberships to SQLite
    membership_added = 0
    
    for comm_code, members in memberships.items():
        comm_meta = committee_lookup.get(comm_code)
        if not comm_meta:
            # Fallback if committee meta is missing (build generic name from code)
            chamber = "Senate" if comm_code.startswith("S") else "House"
            comm_meta = {"name": f"Committee {comm_code}", "chamber": chamber}
            
        for m in members:
            bioguide = m.get("bioguide")
            if bioguide and bioguide in bioguide_to_pol_id:
                politician_id = bioguide_to_pol_id[bioguide]
                
                # Check for existing entry to avoid unique constraint violations
                existing = session.query(CommitteeMembership).filter_by(
                    politician_id=politician_id,
                    committee_id=comm_code
                ).first()
                
                if not existing:
                    new_membership = CommitteeMembership(
                        politician_id=politician_id,
                        committee_name=comm_meta["name"],
                        committee_id=comm_code,
                        chamber=comm_meta["chamber"]
                    )
                    session.add(new_membership)
                    membership_added += 1
                    
    session.commit()
    session.close()
    
    print(f"[+] Committee Scraper: Populated {membership_added} active committee membership associations in SQLite!")
    return True

if __name__ == "__main__":
    scrape_and_populate_committees()
