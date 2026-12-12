import os
import io
import re
import time
import zipfile
import requests
from datetime import datetime
from bs4 import BeautifulSoup
from pathlib import Path

# Setup path fallback for execution environments
try:
    from config import USER_AGENT
except ImportError:
    USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

# Selenium Imports
from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

HEADERS = {
    "User-Agent": USER_AGENT
}

def fetch_house_disclosures(since_date: str) -> list[dict]:
    """Downloads zip indexes for House filings from since_date's year to the current year, and returns raw disclosures metadata."""
    print(f"[*] House Scraper: Fetching filings since {since_date}...")
    start_year = datetime.strptime(since_date, "%Y-%m-%d").year
    current_year = datetime.now().year
    
    raw_disclosures = []
    
    for year in range(start_year, current_year + 1):
        url = f"https://disclosures-clerk.house.gov/public_disc/financial-pdfs/{year}FD.zip"
        print(f"[*] House Scraper: Downloading {year} index from: {url}")
        
        try:
            response = requests.get(url, headers=HEADERS, timeout=20)
            if response.status_code != 200:
                print(f"[!] House Scraper: Index for {year} not available or failed to download (Status: {response.status_code}).")
                continue
                
            with zipfile.ZipFile(io.BytesIO(response.content)) as z:
                for filename in z.namelist():
                    if filename.endswith(".txt"):
                        content = z.read(filename).decode("utf-8")
                        lines = content.splitlines()
                        header = [h.strip() for h in lines[0].split("\t")]
                        
                        for line in lines[1:]:
                            if not line.strip():
                                continue
                            cols = line.split("\t")
                            if len(cols) < len(header):
                                cols += [""] * (len(header) - len(cols))
                            record = dict(zip(header, cols))
                            
                            # Filter for PTR (Public Transaction Report = 'P')
                            if record.get("FilingType") != "P":
                                continue
                                
                            filing_date_str = record.get("FilingDate", "")
                            try:
                                # Filing dates in House are usually M/D/YYYY
                                f_date = datetime.strptime(filing_date_str, "%m/%d/%Y")
                                f_date_iso = f_date.strftime("%Y-%m-%d")
                            except ValueError:
                                continue
                                
                            if f_date_iso >= since_date:
                                doc_id = record.get("DocID")
                                prefix = record.get("Prefix", "")
                                first_name = record.get("First", "")
                                last_name = record.get("Last", "")
                                suffix = record.get("Suffix", "")
                                full_name = f"{prefix} {first_name} {last_name} {suffix}".strip()
                                # Normalize double spaces
                                full_name = re.sub(r'\s+', ' ', full_name)
                                
                                pdf_url = f"https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/{year}/{doc_id}.pdf"
                                
                                raw_disclosures.append({
                                    "filing_id": f"H_{doc_id}",
                                    "politician_name": full_name,
                                    "chamber": "House",
                                    "date": f_date_iso,
                                    "pdf_url": pdf_url,
                                    "raw_text": None,
                                    "html_content": None
                                })
            print(f"[+] House Scraper: Found {len(raw_disclosures)} filings for {year}.")
        except Exception as e:
            print(f"[!] House Scraper Error for year {year}: {e}")
            
    return raw_disclosures

def init_selenium_driver() -> webdriver.Chrome:
    """Helper to initialize a headless Chrome browser driver."""
    chrome_options = Options()
    chrome_options.add_argument("--headless")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument(f"user-agent={USER_AGENT}")
    
    # Supress annoying Chrome logs
    chrome_options.add_argument("--log-level=3")
    chrome_options.add_experimental_option("excludeSwitches", ["enable-logging"])
    
    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=chrome_options)
    return driver

def fetch_senate_disclosures(since_date: str) -> list[dict]:
    """Uses Selenium headless Chrome to search the Senate eFD website and scrape public transaction tables."""
    print(f"[*] Senate Scraper: Fetching filings since {since_date} using Selenium...")
    
    driver = None
    raw_disclosures = []
    
    try:
        driver = init_selenium_driver()
        
        # 1. Visit Senate search page
        driver.get("https://efdsearch.senate.gov/search/")
        time.sleep(2)
        
        # 2. Check the "agree statement" consent box and submit
        agree_box = driver.find_element(By.ID, "agree_statement")
        if agree_box:
            agree_box.click()
            time.sleep(1)
            # Find and click the search / submit button
            submit_btn = driver.find_element(By.XPATH, "//button[@type='submit']")
            submit_btn.click()
            time.sleep(2)
            
        # 3. We are now on the search screen. Select "Public Financial Disclosure" (or PTR if separated)
        # Select date checkboxes and enter starting date range
        # Note: Senate EFD lists reports by date. Let's input date filters if they exist
        # Or parse the complete filings list and filter inside Python
        # Let's search by inputting date range
        date_picker_start = driver.find_element(By.ID, "id_date_range_0")
        if date_picker_start:
            # Format to MM/DD/YYYY as required by Senate date selector
            since_dt = datetime.strptime(since_date, "%Y-%m-%d")
            since_formatted = since_dt.strftime("%m/%d/%Y")
            date_picker_start.clear()
            date_picker_start.send_keys(since_formatted)
            time.sleep(1)
            
        # Click search button
        search_submit = driver.find_element(By.XPATH, "//button[contains(text(), 'Search')]")
        search_submit.click()
        time.sleep(3)
        
        # 4. Extract datatable rows page-by-page
        # The Senate uses a jQuery Datatable with ID 'search_results'
        # Iterate and grab links to disclosures
        # Each row has columns: First Name, Last Name, Office, Report Type, Date Received
        while True:
            rows = driver.find_elements(By.XPATH, "//table[@id='search_results']/tbody/tr")
            for row in rows:
                cells = row.find_elements(By.TAG_NAME, "td")
                if len(cells) < 5:
                    continue
                    
                first_name = cells[0].text.strip()
                last_name = cells[1].text.strip()
                report_type = cells[3].text.strip()
                date_received_str = cells[4].text.strip()
                
                # We only want PTR reports (often listed as 'Annual' or 'Periodic Transaction Report')
                # Let's filter for Periodic Transaction Report
                if "Periodic" not in report_type and "PTR" not in report_type:
                    continue
                    
                try:
                    f_date = datetime.strptime(date_received_str, "%m/%d/%Y")
                    f_date_iso = f_date.strftime("%Y-%m-%d")
                except ValueError:
                    continue
                    
                if f_date_iso >= since_date:
                    # Get the report link
                    link_elem = cells[3].find_element(By.TAG_NAME, "a")
                    report_url = link_elem.get_attribute("href")
                    # Extract a unique filing ID from URL
                    filing_id_match = re.search(r'/view/(?:paper|ptr)/([a-f0-9\-]+)/', report_url)
                    filing_id = f"S_{filing_id_match.group(1)}" if filing_id_match else f"S_{report_url.split('/')[-2]}"
                    
                    full_name = f"{first_name} {last_name}".strip()
                    full_name = re.sub(r'\s+', ' ', full_name)
                    
                    raw_disclosures.append({
                        "filing_id": filing_id,
                        "politician_name": full_name,
                        "chamber": "Senate",
                        "date": f_date_iso,
                        "pdf_url": report_url,
                        "raw_text": None,
                        "html_content": None
                    })
                    
            # Check for next page
            try:
                next_btn = driver.find_element(By.XPATH, "//a[contains(text(), 'Next')]")
                parent_class = next_btn.find_element(By.XPATH, "./..").get_attribute("class")
                if "disabled" in parent_class:
                    break # Last page
                next_btn.click()
                time.sleep(2)
            except Exception:
                break # No next page or error
                
        # 5. For electronic Senate disclosures, we can directly extract the HTML table from the report page inside Selenium!
        # This completely avoids 403 blocks because Selenium visits each page using a valid session!
        print(f"[*] Senate Scraper: Found {len(raw_disclosures)} Periodic Transaction reports. Extracting report table pages...")
        for disc in raw_disclosures:
            try:
                driver.get(disc["pdf_url"])
                time.sleep(2)
                
                # Check if it's a paper scan or electronic layout
                # Scans usually contain a PDF viewer or text telling the user to view PDF.
                # Electronic filings contain a standard bootstrap table inside `<table class="table table-striped">`
                tables = driver.find_elements(By.XPATH, "//table[contains(@class, 'table-striped')]")
                if tables:
                    # Electronic filing! Save HTML table content to parse later
                    disc["html_content"] = tables[0].get_attribute("outerHTML")
                else:
                    # Paper scanned filing! Save any PDF download link if present
                    pdf_download = driver.find_elements(By.XPATH, "//a[contains(text(), 'Download PDF') or contains(text(), 'View Original')]")
                    if pdf_download:
                        disc["pdf_url"] = pdf_download[0].get_attribute("href")
            except Exception as e:
                print(f"[!] Senate Scraper: Error visiting report page {disc['pdf_url']}: {e}")
                
        print(f"[+] Senate Scraper: Successfully extracted {len(raw_disclosures)} Senate disclosures.")
    except Exception as e:
        print(f"[!] Senate Scraper Error: {e}. ChromeDriver might not be installed or configured correctly.")
        print("[!] Senate Scraper: Proceeding with 0 Senate disclosures, but continuing pipeline gracefully.")
    finally:
        if driver:
            driver.quit()
            
    return raw_disclosures

def fetch_recent_disclosures(since_date: str) -> list[dict]:
    """Unified entrypoint to fetch both House and Senate disclosures since since_date (YYYY-MM-DD)."""
    print(f"\n=========================================")
    print(f"[*] STARTING PIPELINE FETCH INGESTION")
    print(f"[*] Target Date: {since_date}")
    print(f"=========================================\n")
    
    # 1. House Disclosures
    house_disclosures = fetch_house_disclosures(since_date)
    
    # 2. Senate Disclosures
    senate_disclosures = fetch_senate_disclosures(since_date)
    
    all_disclosures = house_disclosures + senate_disclosures
    print(f"\n[+] Fetch complete. Retrieved {len(all_disclosures)} raw disclosures total ({len(house_disclosures)} House, {len(senate_disclosures)} Senate).")
    return all_disclosures
