"""
US Congressional Insider Trading Pipeline
==========================================
Scrapes, parses, enriches, scores, and signals on House and Senate PTR filings.

Implements the exact signal stack from the strategy primer:
  - flag_rule:  committee_overlap=1 AND clustered=True
  - flag_xgb:   xgb_score >= 0.53 (longs) | xgb_score <= 0.42 (shorts)
  - flag_gnn:   gnn_anomaly_score >= 1.0
  - total_flags: sum of the three flags (0-3)

Run standalone:  python -m insider_trade_us.daily_signal_pipeline --days 14 --dry-run
Via orchestrator: insider_trade_us.strategy.Strategy().run(days_ago=7)
"""

import os
import sys
import json
import sqlite3
import datetime
import argparse
from pathlib import Path

# ── Path bootstrap ────────────────────────────────────────────────────────────
_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_ROOT / "insider_trade_us") not in sys.path:
    sys.path.insert(0, str(_ROOT / "insider_trade_us"))

from dotenv import load_dotenv
load_dotenv(_ROOT / ".env")

# ── Config ────────────────────────────────────────────────────────────────────
from config import DATABASE_URL, OPENAI_API_KEY, USE_BWGNN

# Exact thresholds from the strategy primer (cell 4)
XGB_L_THRESH = float(os.getenv("XGB_L_THRESH", "0.53"))   # long:  xgb_score >= 0.53
XGB_S_THRESH = float(os.getenv("XGB_S_THRESH", "0.42"))   # short: xgb_score <= 0.42
GNN_THRESH   = float(os.getenv("GNN_THRESH",   "1.0"))    # gnn anomaly score >= 1.0

# ── Shared ingestion layer ────────────────────────────────────────────────────
from ingestion.database import init_db, get_db_session, upsert_politician, upsert_disclosure, upsert_trade
from ingestion.scraper import fetch_recent_disclosures
from ingestion.parser import parse_disclosure_trades as parse_disclosure
from ingestion.sector_mapper import get_ticker_sector
from ingestion.committee_scraper import scrape_and_populate_committees
from bot.signal_card import SignalCard

import pandas as pd

_DB_PATH        = str(_ROOT / "data" / "insider_trades.db")
_ACTIVE_TRACKER = str(_ROOT / "data" / "active_positions_us.json")
_PRICE_CACHE    = str(_ROOT / "data" / "price_cache")
_SIM_CSV        = str(_ROOT / "data" / "simulated_trades_raw.csv")


# ── Helpers ───────────────────────────────────────────────────────────────────

def safe_print(text_str: str):
    """Prints to stdout, falling back to ASCII replacement if encoding fails."""
    try:
        print(text_str)
    except UnicodeEncodeError:
        print(text_str.encode("ascii", "replace").decode("ascii"))


def get_latest_price(ticker: str):
    """Fetches the latest close price for a ticker: tries local cache, then yfinance."""
    clean_ticker = str(ticker).strip().upper()

    # Local cache first (fast, offline)
    cache_path = os.path.join(_PRICE_CACHE, f"{clean_ticker}.csv")
    try:
        cdf = pd.read_csv(cache_path, index_col="Date", parse_dates=True)
        col = "Adj Close" if "Adj Close" in cdf.columns else "Close"
        return float(cdf[col].iloc[-1])
    except Exception:
        pass

    # yfinance fallback
    try:
        import yfinance as yf
        hist = yf.Ticker(clean_ticker).history(period="5d")
        if not hist.empty:
            return float(hist["Close"].iloc[-1])
    except Exception as e:
        print(f"[!] yfinance fetch failed for {clean_ticker}: {e}")
    return None


def get_num_peers_trading_same_stock_30d(session, ticker: str, politician_id: int, tx_date) -> int:
    """Counts how many OTHER politicians traded the same stock in the last 30 days."""
    try:
        date_str = tx_date.strftime("%Y-%m-%d") if hasattr(tx_date, "strftime") else str(tx_date)
        query = """
        SELECT COUNT(t.id)
        FROM trades t
        JOIN disclosures d ON t.disclosure_id = d.id
        WHERE t.stock_ticker = :ticker
          AND d.politician_id != :politician_id
          AND t.transaction_date >= date(:tx_date, '-30 days')
          AND t.transaction_date <= date(:tx_date)
        """
        res = session.execute(query, {"ticker": ticker, "politician_id": politician_id, "tx_date": date_str})
        return int(res.scalar() or 0)
    except Exception as e:
        print(f"[!] Error querying peer trades count: {e}")
        return 0


def get_dynamic_holding(row: dict) -> int:
    """
    Dynamic holding window — exact implementation from strategy primer (cell 4).

    Longs:
      Base = 45 if clustered else 90
      +30 for Technology / Healthcare
      -30 for Financial Services / Industrials
      ≥180 for Pelosi / Gianforte / Gottheimer
      ≤90  for Fields / Shreve
      Clamped to [30, 365]

    Shorts: always 30 days
    """
    is_long = bool(row.get("is_long", True))
    if not is_long:
        return 30

    is_clustered = bool(row.get("clustered", False))
    H = 45 if is_clustered else 90

    sector = str(row.get("sector", "")).strip()
    if sector in ("Technology", "Healthcare"):
        H += 30
    elif sector in ("Financial Services", "Industrials"):
        H -= 30

    pol_name = str(row.get("politician_name", "")).strip()
    if pol_name in ("Nancy Pelosi", "Hon. Nancy Pelosi", "Hon. Greg Gianforte", "Hon. Josh Gottheimer"):
        H = max(H, 180)
    elif pol_name in ("Cleo Fields", "Hon. Jefferson Shreve"):
        H = min(H, 90)

    return max(30, min(365, H))


def _load_active_positions() -> dict:
    if os.path.exists(_ACTIVE_TRACKER):
        try:
            with open(_ACTIVE_TRACKER, "r") as jf:
                return json.load(jf)
        except Exception as e:
            print(f"[!] Position tracker load failed: {e}")
    return {}


def _save_active_positions(positions: dict):
    os.makedirs(os.path.dirname(_ACTIVE_TRACKER), exist_ok=True)
    with open(_ACTIVE_TRACKER, "w") as jf:
        json.dump(positions, jf, indent=2, default=str)


def _migrate_db():
    """Adds new schema columns to existing SQLite database without breaking data."""
    if not os.path.exists(_DB_PATH):
        return
    conn = sqlite3.connect(_DB_PATH)
    cursor = conn.cursor()
    migrations = [
        ("trades", "country", "VARCHAR(10) DEFAULT 'US'"),
        ("trades", "original_name", "VARCHAR(255)"),
        ("committee_memberships", "country", "VARCHAR(10) DEFAULT 'US'"),
    ]
    for table, col, col_def in migrations:
        cursor.execute(f"PRAGMA table_info({table})")
        existing_cols = [r[1] for r in cursor.fetchall()]
        if col not in existing_cols:
            try:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}")
                print(f"[+] DB migration: added {table}.{col}")
            except Exception as e:
                print(f"[!] DB migration skipped {table}.{col}: {e}")
    conn.commit()
    conn.close()


# ── Main Pipeline ─────────────────────────────────────────────────────────────

def run_daily_pipeline(days_ago: int = 7, dry_run: bool = False, override_threshold: float = None):
    """
    Full US Congressional insider trade pipeline.
    Returns (signal_cards, exit_alerts, total_filings, total_trades).

    Signal stack (from strategy primer):
      flag_rule = committee_overlap AND clustered
      flag_xgb  = xgb_score >= 0.53 (long) | xgb_score <= 0.42 (short)
      flag_gnn  = gnn_anomaly_score >= 1.0
      total_flags = flag_rule + flag_xgb + flag_gnn
    """
    safe_print("=" * 50)
    safe_print(f"[*] CONGRESSIONAL INSIDER PIPELINE RUN - {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    safe_print("=" * 50)

    # Allow CLI override for quick threshold testing
    xgb_l = override_threshold if override_threshold is not None else XGB_L_THRESH
    xgb_s = override_threshold if override_threshold is not None else XGB_S_THRESH
    if override_threshold is not None:
        safe_print(f"[*] Override threshold provided: {override_threshold}. Adjusting XGBoost thresholds...")

    # 1. Init DB + migrate
    init_db()
    _migrate_db()

    # ── Step 1: Scrape ────────────────────────────────────────────────────────
    start_date = (datetime.date.today() - datetime.timedelta(days=days_ago)).strftime("%Y-%m-%d")
    safe_print(f"[*] Step 1: Scrape filings filed in the last {days_ago} days (since {start_date})")

    raw_filings = fetch_recent_disclosures(start_date)
    safe_print(f"[+] Scraped {len(raw_filings)} disclosures from the House/Senate indexes.")

    signals: list[SignalCard] = []
    exit_alerts: list[str] = []
    total_filings = 0
    new_trades_count = 0

    if not raw_filings:
        safe_print("[*] No new disclosures found in the specified window.")
        return signals, exit_alerts, total_filings, new_trades_count

    # ── Step 2: Download, parse, store ───────────────────────────────────────
    safe_print("\n[*] Step 2: Downloading, parsing, and storing new trades...")
    session = get_db_session()

    for i, filing in enumerate(raw_filings):
        try:
            politician_name = filing.get("politician_name", "")
            chamber         = filing.get("chamber", "House")
            pdf_url         = filing.get("pdf_url", "")
            filing_id       = filing.get("filing_id", "")
            filing_date_str = filing.get("date", datetime.date.today().isoformat())
            filing_date     = datetime.date.fromisoformat(filing_date_str)

            politician = upsert_politician(session, name=politician_name, part_of_congress=chamber)
            disclosure = upsert_disclosure(
                session, filing_id=filing_id, politician_id=politician.id,
                filing_date=filing_date, filing_year=filing_date.year,
                filing_type="P", pdf_url=pdf_url, raw_text=None,
            )

            trade_rows = parse_disclosure(filing)
            for tr in trade_rows:
                trade_obj = upsert_trade(
                    session, disclosure_id=disclosure.id,
                    stock_ticker=tr.get("stock_ticker"),
                    stock_name=tr.get("stock_name", ""),
                    purchased_or_sold=tr.get("purchased_or_sold", ""),
                    transaction_date=tr.get("transaction_date"),
                    amount=tr.get("amount"),
                    owner=tr.get("owner"),
                )
                # Enrich with sector via ticker lookup
                if trade_obj.stock_ticker:
                    sector_info = get_ticker_sector(trade_obj.stock_ticker)
                    if sector_info:
                        trade_obj.sector = sector_info
                        session.commit()
                new_trades_count += 1

            total_filings += 1
            if (i + 1) % 25 == 0:
                safe_print(f"[>] Progress: {i+1} disclosures parsed...")

        except Exception as e:
            print(f"[!] Ingestion error for filing {filing.get('filing_id', '?')}: {e}")

    safe_print(f"[+] Successfully saved {new_trades_count} trades to database.")

    # ── Step 3: Enrichment ────────────────────────────────────────────────────
    safe_print("\n[*] Step 3: Running Targeted Database Enrichment...")
    try:
        scrape_and_populate_committees(session)
    except Exception:
        safe_print("[!] Committee scrape failed. Using existing DB committee records.")

    # ── Step 4: Load scores from simulated_trades_raw.csv + re-score new ones ──
    conn = sqlite3.connect(_DB_PATH)
    score_query = f"""
        SELECT
            t.id as trade_id, t.stock_ticker, t.stock_name, t.purchased_or_sold,
            t.transaction_date, t.amount, t.sector,
            t.committee_overlap, t.committee_names,
            d.filing_date, d.politician_id, d.id as disc_id,
            p.name as politician_name, p.political_party, p.state, p.part_of_congress
        FROM trades t
        JOIN disclosures d ON t.disclosure_id = d.id
        JOIN politicians p ON d.politician_id = p.id
        WHERE d.filing_date >= date('now', '-{days_ago} days')
          AND t.stock_ticker IS NOT NULL AND t.stock_ticker != '--'
        ORDER BY d.filing_date DESC
    """
    df = pd.read_sql_query(score_query, conn)
    conn.close()

    if df.empty:
        safe_print("[*] No active trades found to score.")
        session.close()
        return signals, exit_alerts, total_filings, new_trades_count

    safe_print(f"\n[*] Step 4: Scoring {len(df)} new trades with XGBoost...")

    # Load XGBoost scorer
    try:
        from models.signal_scorer import InsiderSignalScorer
        scorer = InsiderSignalScorer(model_dir=str(_ROOT / "models"))
    except Exception as e:
        safe_print(f"[!] XGBoost scorer unavailable: {e}. Skipping scoring.")
        session.close()
        return signals, exit_alerts, total_filings, new_trades_count

    # Optional BWGNN (anomaly scorer — score ≥ 1.0 triggers flag_gnn)
    gnn_scorer = None
    if USE_BWGNN:
        safe_print("[*] USE_BWGNN=True: Rebuilding graph and running wavelet inference...")
        try:
            from models.bwgnn_scorer import BWGNNAnomalyScorer
            gnn_scorer = BWGNNAnomalyScorer(model_dir=str(_ROOT / "models"))
        except Exception as e:
            safe_print(f"[!] Warning: GNN scoring failed ({e}). Pipeline will proceed with pure XGBoost.")

    safe_print(f"[*] Scoring with XGBoost {'& GNN' if gnn_scorer else ''}...")

    # Position tracker
    active_positions = _load_active_positions()
    today_dt = datetime.date.today()
    still_active = {}

    # Check for exits
    for ticker, pos in active_positions.items():
        entry_date = datetime.date.fromisoformat(pos["entry_date"])
        hold_days  = pos.get("holding_days", 45)
        exit_date  = entry_date + datetime.timedelta(days=hold_days)
        if today_dt >= exit_date:
            current_price = get_latest_price(ticker)
            entry_price   = pos.get("entry_price")
            direction     = pos.get("direction", "LONG")
            pol_name      = pos.get("politician_name", "?")
            if current_price and entry_price:
                ret = ((current_price - entry_price) / entry_price) * (1 if direction == "LONG" else -1)
                pct = f"{ret*100:+.1f}%"
            else:
                pct = "N/A"
            exit_alerts.append(
                f"[EXIT] {ticker} ({direction}) | {pol_name} | {hold_days}d hold → {pct}"
            )
        else:
            still_active[ticker] = pos

    _save_active_positions(still_active)

    # Score each trade
    for _, row in df.iterrows():
        try:
            trade_dict = row.to_dict()
            trade_dict["politician_id"]    = row["politician_id"]
            trade_dict["filing_date"]      = row["filing_date"]
            trade_dict["committee_overlap"] = bool(row.get("committee_overlap", 0))

            xgb_score = scorer.score_trade(trade_dict, db_path=_DB_PATH)

            gnn_score = None
            if gnn_scorer:
                try:
                    gnn_score = gnn_scorer.score_trade(trade_dict)
                except Exception:
                    pass

            tx      = str(row.get("purchased_or_sold", "")).upper()
            is_long = "PURCHASE" in tx

            # ── Exact flag logic from strategy primer ───────────────────────
            num_peers = get_num_peers_trading_same_stock_30d(
                session, row["stock_ticker"], row["politician_id"], row["transaction_date"]
            )
            clustered     = num_peers >= 2
            flag_rule     = int(bool(row.get("committee_overlap", 0)) and clustered)
            flag_xgb      = int((is_long and xgb_score >= xgb_l) or (not is_long and xgb_score <= xgb_s))
            flag_gnn      = int(gnn_score is not None and gnn_score >= GNN_THRESH)
            total_flags   = flag_rule + flag_xgb + flag_gnn

            # Only emit signals where at least flag_xgb is set
            if not flag_xgb:
                continue

            ticker = row["stock_ticker"]
            if ticker in still_active:
                continue  # Already in an open position

            row_dict = row.to_dict()
            row_dict["is_long"]    = is_long
            row_dict["clustered"]  = clustered
            row_dict["sector"]     = row.get("sector") or ""
            row_dict["politician_name"] = row["politician_name"]

            dynamic_h = get_dynamic_holding(row_dict)
            conviction = min(3, max(1, total_flags))

            card = SignalCard(
                market="US",
                strategy_name="insider_trade_us",
                ticker=ticker,
                direction="LONG" if is_long else "SHORT",
                politician_name=row["politician_name"],
                conviction=conviction,
                probability=round(xgb_score, 4),
                reason=(
                    f"PTR {row['filing_date']} | {row['purchased_or_sold']} | {row['amount']} | "
                    f"flags={total_flags}/3 | XGB={xgb_score:.3f}"
                    + (f" GNN={gnn_score:.2f}" if gnn_score is not None else "")
                ),
                suggested_entry="Market open T+1 after filing",
                suggested_size=f"Conviction {conviction}/3 | Hold {dynamic_h}d",
                suggested_exit=f"{dynamic_h}d dynamic window",
                extra={
                    "sector":           row.get("sector"),
                    "committees":       row.get("committee_names", ""),
                    "committee_overlap": bool(row.get("committee_overlap", 0)),
                    "clustered":        clustered,
                    "num_peers":        num_peers,
                    "flag_rule":        flag_rule,
                    "flag_xgb":         flag_xgb,
                    "flag_gnn":         flag_gnn,
                    "total_flags":      total_flags,
                    "xgb_score":        xgb_score,
                    "gnn_score":        gnn_score,
                    "dynamic_holding":  dynamic_h,
                    "filing_id":        f"US_{row['disc_id']}",
                    "party":            row.get("political_party"),
                    "state":            row.get("state"),
                    "chamber":          row.get("part_of_congress"),
                },
            )
            signals.append(card)

            if not dry_run:
                entry_price = get_latest_price(ticker)
                still_active[ticker] = {
                    "entry_date":       today_dt.isoformat(),
                    "entry_price":      entry_price,
                    "holding_days":     dynamic_h,
                    "direction":        "LONG" if is_long else "SHORT",
                    "politician_name":  row["politician_name"],
                    "probability":      round(xgb_score, 4),
                    "total_flags":      total_flags,
                }
                _save_active_positions(still_active)

        except Exception as e:
            print(f"[!] Scoring error for trade {row.get('trade_id', '?')}: {e}")

    session.close()

    safe_print(f"\n[+] Pipeline complete: {len(signals)} new signals | {len(exit_alerts)} exits")
    return signals, exit_alerts, total_filings, new_trades_count


# ── Standalone entry point ────────────────────────────────────────────────────
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Congressional Insider Signal Daily Pipeline Orchestrator")
    parser.add_argument("--days", type=int, default=7, help="Number of historical days to scrape (default: 7)")
    parser.add_argument("--dry-run", action="store_true", help="Print alerts to console without calling WhatsApp API")
    parser.add_argument("--threshold", type=float, default=None, help="Override XGB long threshold (default: 0.53)")
    args = parser.parse_args()

    signals, exit_alerts, total_filings, total_trades = run_daily_pipeline(
        days_ago=args.days, dry_run=args.dry_run, override_threshold=args.threshold
    )
    print(f"\n=== {len(signals)} signals | {len(exit_alerts)} exits | {total_filings} filings | {total_trades} trades ===")
    for s in signals:
        print(
            f"  [{s.direction}] {s.ticker} | {s.politician_name} | "
            f"XGB={s.extra.get('xgb_score', 0):.3f} | flags={s.extra.get('total_flags')}/3 | "
            f"hold={s.extra.get('dynamic_holding')}d | ⭐{s.conviction}"
        )
    for e in exit_alerts:
        print(f"  {e}")
