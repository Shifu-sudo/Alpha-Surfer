"""
US Congressional Parallel Ingestion Tool
==========================================
High-speed parallelised backfill for historical House/Senate PTR filings.
Uses a ThreadPool to download and parse PDFs/HTML concurrently.

Usage:
    python -m insider_trade_us.run_ingest --start-date 2023-01-01 --limit 2000 --workers 16
    python -m insider_trade_us.run_ingest --start-date 2020-01-01  # Full historical
"""

import os
import sys
import argparse
import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "insider_trade_us") not in sys.path:
    sys.path.insert(0, str(_ROOT / "insider_trade_us"))

from dotenv import load_dotenv
load_dotenv(_ROOT / ".env")

from ingestion.database import init_db, get_db_session, upsert_politician, upsert_disclosure, upsert_trade
from ingestion.scraper import fetch_recent_disclosures
from ingestion.parser import parse_disclosure_trades as parse_disclosure
from ingestion.sector_mapper import get_ticker_sector


def download_and_parse_single(task_item: dict) -> list[dict]:
    """
    Worker thread target: downloads PDF and extracts trade lists without making database writes.
    Returns a list of trade dicts tagged with filing metadata.
    """
    disclosure_id = task_item["disclosure_id"]
    filing = task_item["filing"]
    html_content = filing.get("html_content")
    politician_name = filing.get("politician_name", "")
    chamber = filing.get("chamber", "House")
    pdf_url = filing.get("pdf_url", "")

    try:
        trades = parse_disclosure(filing)
        for t in trades:
            t["_disclosure_id"] = disclosure_id
            t["_politician_name"] = politician_name
        return trades
    except Exception as e:
        print(f"[!] Error parsing electronic HTML for {politician_name}: {e}")
        return []


def run_ingestion_pipeline(start_date: str = "2023-01-01", download_limit: int = 2000, max_workers: int = 16):
    """
    Executes high-speed parallelized backfill ingestion since YYYY-MM-DD.

    Phase 1: Fetch all filing index metadata (fast, no PDFs)
    Phase 2: Upsert Politicians + Disclosures into DB
    Phase 3: ThreadPool downloads + parses PDFs in parallel
    Phase 4: Write all extracted trades to DB
    """
    print("\n=========================================")
    print("[*] RUNNING PARALLEL CONGRESSIONAL INGESTION")
    print(f"[*] Start Date : {start_date}")
    print(f"[*] Target Max : {download_limit}")
    print(f"[*] Max Workers: {max_workers}")
    print("=========================================\n")

    # Phase 1: Scrape index
    raw_filings = fetch_recent_disclosures(start_date)

    if not raw_filings:
        print("[!] Ingest: No disclosures found to process.")
        return

    # Cap to limit
    raw_filings = raw_filings[:download_limit]

    # Phase 2: Index metadata into DB
    print(f"\n[*] Ingest: Caching metadata for {len(raw_filings)} records into SQLite...")
    init_db()
    session = get_db_session()

    politician_count = 0
    disclosure_count = 0
    disclosure_queue = []  # (task_item) for Phase 3

    for filing in raw_filings:
        try:
            politician_name = filing.get("politician_name", "")
            chamber = filing.get("chamber", "House")
            filing_id = filing.get("filing_id", "")
            html_content = filing.get("html_content")
            filing_date_str = filing.get("date", datetime.date.today().isoformat())
            filing_date = datetime.date.fromisoformat(filing_date_str)
            pdf_url = filing.get("pdf_url", "")

            pol = upsert_politician(session, name=politician_name, part_of_congress=chamber)
            disc = upsert_disclosure(
                session,
                filing_id=filing_id,
                politician_id=pol.id,
                filing_date=filing_date,
                filing_year=filing_date.year,
                filing_type="P",
                pdf_url=pdf_url,
                raw_text=None,
            )
            politician_count += 1
            disclosure_count += 1
            disclosure_queue.append({"disclosure_id": disc.id, "filing": filing})

        except Exception as e:
            print(f"[!] Ingest: Metadata error for {filing.get('filing_id', '?')}: {e}")

    print(f"[+] Ingest: Mapped {politician_count} politicians and {disclosure_count} disclosures.")

    # Phase 3: Parallel PDF/HTML download + parse
    print(f"\n[*] Ingest: Spawning ThreadPool with {max_workers} workers to download & parse {len(disclosure_queue)} filings...")
    all_trades = []
    processed = 0

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(download_and_parse_single, task): task for task in disclosure_queue}
        for future in as_completed(futures):
            try:
                trades = future.result()
                all_trades.extend(trades)
                processed += 1
                if processed % 50 == 0:
                    print(f"[>] Ingest Progress: {processed} files processed | Extracted {len(all_trades)} trades...")
            except Exception as e:
                print(f"[!] Ingest: Worker error: {e}")

    # Phase 4: Write trades to DB
    trades_inserted = 0
    for t in all_trades:
        try:
            disclosure_id = t.pop("_disclosure_id", None)
            t.pop("_politician_name", None)
            if not disclosure_id:
                continue

            trade_obj = upsert_trade(
                session,
                disclosure_id=disclosure_id,
                stock_ticker=t.get("stock_ticker"),
                stock_name=t.get("stock_name", ""),
                purchased_or_sold=t.get("purchased_or_sold", ""),
                transaction_date=t.get("transaction_date"),
                amount=t.get("amount"),
                owner=t.get("owner"),
            )
            # Sector enrichment
            if trade_obj.stock_ticker:
                sector = get_ticker_sector(trade_obj.stock_ticker)
                if sector:
                    trade_obj.sector = sector
                    session.commit()

            trades_inserted += 1
        except Exception as e:
            print(f"[!] Ingest: DB write error: {e}")

    session.close()

    print(f"\n[+] HIGH-SPEED PIPELINE RUN SUMMARY")
    print(f"[*] Total Disclosures Indexed: {disclosure_count}")
    print(f"[*] Total PDF/HTML Downloaded: {processed}")
    print(f"[*] Total Detailed Trades Saved: {trades_inserted}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Parallel Congressional Insider Ingestion CLI")
    parser.add_argument("--start-date", default="2023-01-01", help="Start date in YYYY-MM-DD (default: 2023-01-01)")
    parser.add_argument("--limit", type=int, default=2000, help="Max disclosures to download (default: 2000)")
    parser.add_argument("--workers", type=int, default=16, help="Parallel workers (default: 16)")
    args = parser.parse_args()

    run_ingestion_pipeline(
        start_date=args.start_date,
        download_limit=args.limit,
        max_workers=args.workers,
    )
