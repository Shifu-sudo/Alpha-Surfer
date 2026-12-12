import os
import re
import time
import json
import sqlite3
import datetime
import pandas as pd
import numpy as np
import yfinance as yf
from pathlib import Path

# Database paths
DB_PATH = "data/insider_trades.db"
PRICE_CACHE_DIR = "data/price_cache"

# Sector ETF Benchmarks
SECTOR_BENCHMARKS = {
    "Finance": "XLF",
    "Energy": "XLE",
    "Healthcare": "XLV",
    "Technology": "XLK",
    "Industrial / Materials": "XLI",
    "Consumer Defensive": "XLP",
    "Consumer Cyclical": "XLY",
    "Real Estate / Telecom": "XLC",  # Fallback to telecom/communications/realestate
    "Defense": "ITA",
    "Other": "SPY"
}

def ensure_directories():
    os.makedirs(PRICE_CACHE_DIR, exist_ok=True)
    os.makedirs("notebooks", exist_ok=True)

def build_irregularity_flags(trades_df):
    """
    Flags trades as 'irregular' with SEPARATE decision flows for buys vs sells.
    
    For BUYS (lenient - any ONE criterion triggers):
      1. Novel Ticker: First time the politician trades this ticker.
      2. Sector Deviation: Sector makes up less than 10% of their historical trades.
      3. Activity Spike: High volume in trailing 30 days vs historical average.
    
    For SELLS (strict - must meet AT LEAST 2 criteria simultaneously):
      Only the most anomalous sell signals pass through. This filters out routine
      sells (tax harvesting, diversification, spousal decisions) and keeps only
      sells where the politician is genuinely deviating from their normal pattern.
    """
    print("[*] Backtester: Analyzing irregular trading behaviors (buy/sell split)...")
    
    trades_df = trades_df.sort_values(by=["politician_id", "transaction_date"])
    irregular_flags = []
    history = {}
    buy_flagged = 0
    sell_flagged = 0
    
    for idx, row in trades_df.iterrows():
        pol_id = row["politician_id"]
        ticker = row["stock_ticker"]
        sector = row["sector"] or "Other"
        t_date = pd.to_datetime(row["transaction_date"])
        tx_type = str(row["purchased_or_sold"]).lower()
        is_buy = "sell" not in tx_type and "sale" not in tx_type
        
        if pol_id not in history:
            history[pol_id] = {'tickers': set(), 'sectors': {}, 'total_trades': 0, 'trade_dates': []}
            
        pol_hist = history[pol_id]
        
        # --- Compute the three criteria independently ---
        novel_ticker = ticker not in pol_hist['tickers']
        
        sector_deviation = False
        if pol_hist['total_trades'] >= 5:
            sector_count = pol_hist['sectors'].get(sector, 0)
            if (sector_count / pol_hist['total_trades']) < 0.10:
                sector_deviation = True
                
        activity_spike = False
        if pol_hist['total_trades'] >= 10:
            thirty_days_ago = t_date - pd.Timedelta(days=30)
            recent_trades = [d for d in pol_hist['trade_dates'] if d >= thirty_days_ago]
            recent_count = len(recent_trades) + 1
            
            first_trade = pol_hist['trade_dates'][0]
            days_active = max((t_date - first_trade).days, 30)
            avg_30d = (pol_hist['total_trades'] / days_active) * 30
            
            if recent_count > avg_30d * 3 and recent_count >= 3:
                activity_spike = True
        
        criteria_met = sum([novel_ticker, sector_deviation, activity_spike])
        
        # --- Apply different thresholds for buys vs sells ---
        if is_buy:
            # BUYS: any ONE criterion is enough (lenient)
            is_irregular = criteria_met >= 1
            if is_irregular:
                buy_flagged += 1
        else:
            # SELLS: must meet AT LEAST 2 criteria (strict)
            is_irregular = criteria_met >= 2
            if is_irregular:
                sell_flagged += 1
                
        irregular_flags.append(is_irregular)
        
        # Update history (always, regardless of flag result)
        pol_hist['tickers'].add(ticker)
        pol_hist['sectors'][sector] = pol_hist['sectors'].get(sector, 0) + 1
        pol_hist['total_trades'] += 1
        pol_hist['trade_dates'].append(t_date)
        
    # To maintain original dataframe order after sort_values
    temp_df = trades_df.copy()
    temp_df["irregular"] = irregular_flags
    trades_df = temp_df.sort_index()
    
    total_flagged = sum(irregular_flags)
    print(f"[+] Backtester: Flagged {total_flagged} irregular transactions (buys: {buy_flagged}, sells: {sell_flagged}).")
    return trades_df

def load_ticker_price(ticker):
    """Loads ticker daily price data from local CSV cache or returns None immediately (pure offline)."""
    ensure_directories()
    clean_tick = str(ticker).strip().upper()
    if not clean_tick or clean_tick == "--":
        return None
        
    cache_path = os.path.join(PRICE_CACHE_DIR, f"{clean_tick}.csv")
    
    # Check cache first
    if os.path.exists(cache_path):
        try:
            df = pd.read_csv(cache_path, index_col="Date", parse_dates=True)
            if not df.empty:
                return df
        except Exception:
            pass
            
    return None

def batch_prefetch_prices(tickers, start_date="2020-01-01"):
    """Pure offline mode: no network requests."""
    return

def prefetch_benchmarks():
    """Prefetch sector benchmarks so they are cached offline."""
    print("[*] Backtester: Prefetching ETF sector benchmarks...")
    benchmarks = list(set(SECTOR_BENCHMARKS.values()))
    batch_prefetch_prices(benchmarks)

def get_price_on_date(price_df, target_date):
    """Returns the Close (or Adj Close) price on the target date or the next available trading day."""
    if price_df is None or price_df.empty:
        return None, None
        
    # Choose available column
    col = "Adj Close" if "Adj Close" in price_df.columns else "Close"
    if col not in price_df.columns:
        return None, None
        
    target_dt = pd.to_datetime(target_date)
    # Check if target date is in index
    if target_dt in price_df.index:
        price = price_df.loc[target_dt, col]
        # Handle case where series has duplicates or series value is Series
        if isinstance(price, pd.Series):
            price = price.iloc[0]
        return float(price), target_dt
        
    # Search forward for the next trading day
    forward_dates = price_df.index[price_df.index >= target_dt]
    if len(forward_dates) > 0:
        next_dt = forward_dates[0]
        price = price_df.loc[next_dt, col]
        if isinstance(price, pd.Series):
            price = price.iloc[0]
        return float(price), next_dt
        
    return None, None

def build_committee_cluster_flags(trades_df):
    """
    Identifies clustered trades:
    Trades are clustered if another politician on the same committee traded the same ticker within a 30-day window (+/- 15 days).
    """
    print("[*] Backtester: Analyzing committee clustering patterns across trades...")
    conn = sqlite3.connect(DB_PATH)
    
    # 1. Fetch politician committee memberships
    memberships = pd.read_sql_query(
        "SELECT politician_id, committee_id FROM committee_memberships", conn
    )
    conn.close()
    
    # Map politician_id to their list of committee_ids
    pol_committees = memberships.groupby("politician_id")["committee_id"].apply(set).to_dict()
    
    clustered_indices = set()
    
    # Group by ticker to find matching transactions
    for ticker, group in trades_df.groupby("stock_ticker"):
        if not ticker or ticker == "--":
            continue
            
        group_list = group.to_dict("records")
        n = len(group_list)
        
        for i in range(n):
            t1 = group_list[i]
            p1 = t1["politician_id"]
            d1 = pd.to_datetime(t1["transaction_date"])
            c1 = pol_committees.get(p1, set())
            
            if not c1:
                continue
                
            for j in range(n):
                if i == j:
                    continue
                t2 = group_list[j]
                p2 = t2["politician_id"]
                
                # Must be different politicians
                if p1 == p2:
                    continue
                    
                d2 = pd.to_datetime(t2["transaction_date"])
                f1 = pd.to_datetime(t1["filing_date"])
                f2 = pd.to_datetime(t2["filing_date"])
                
                # STRICT LOOKAHEAD PREVENTION:
                # 1. Peer trade must have occurred in the 30 days PRIOR to our trade
                # 2. Peer trade MUST have been filed on or before our filing date
                if 0 <= (d1 - d2).days <= 30 and f2 <= f1:
                    c2 = pol_committees.get(p2, set())
                    # Check shared committees
                    if c1.intersection(c2):
                        clustered_indices.add(t1["trade_id"])
                        break
                        
    trades_df["clustered"] = trades_df["trade_id"].isin(clustered_indices)
    print(f"[+] Backtester: Flagged {len(clustered_indices)} clustered transactions.")
    return trades_df

def load_backtest_trades():
    """Loads and joins trade data from 2015 to present with enrichment metadata."""
    today_str = datetime.date.today().strftime('%Y-%m-%d')
    print(f"[*] Backtester: Querying database trades from 2015-01-01 to {today_str}...")
    conn = sqlite3.connect(DB_PATH)
    
    query = """
        SELECT 
            t.id as trade_id,
            t.stock_ticker,
            t.stock_name,
            t.purchased_or_sold,
            t.transaction_date,
            t.amount,
            t.sector,
            t.committee_overlap,
            t.committee_names,
            d.filing_date,
            d.politician_id,
            p.name as politician_name,
            p.political_party
        FROM trades t
        JOIN disclosures d ON t.disclosure_id = d.id
        JOIN politicians p ON d.politician_id = p.id
        WHERE t.transaction_date >= '2015-01-01' 
          AND t.transaction_date <= ?
          AND t.stock_ticker IS NOT NULL
          AND t.stock_ticker != '--'
    """
    df = pd.read_sql_query(query, conn, params=(today_str,))
    conn.close()
    
    print(f"[+] Loaded {len(df)} trade transactions in date range.")
    
    # Parse dates
    df["transaction_date"] = pd.to_datetime(df["transaction_date"])
    df["filing_date"] = pd.to_datetime(df["filing_date"])
    
    # Build cluster flags
    df = build_committee_cluster_flags(df)
    
    # Build irregularity flags
    df = build_irregularity_flags(df)
    
    return df

def calculate_signal_score(row):
    """
    Computes a Signal Strength Score on a scale of 0 to 100:
    Score = 40 * Overlap + 30 * Irregular + 30 * Cluster
    """
    # 1. Overlap (40 pts)
    overlap_val = 1.0 if row["committee_overlap"] else 0.0
    
    # 2. Irregularity Weight (30 pts)
    irregular_w = 1.0 if row.get("irregular", False) else 0.0
        
    # 3. Cluster Weight (30 pts)
    # If clustered is True, give it full marks, otherwise 0
    cluster_w = 1.0 if row["clustered"] else 0.0
    
    score = (40 * overlap_val) + (30 * irregular_w) + (30 * cluster_w)
    return float(score)

def simulate_trade_returns(trades_df, delay_days=3):
    """
    Simulates performance for each trade:
    - Enters trade on filing_date + delay_days
    - Exits trade on entry_date + H calendar days (H = 30, 60, 90, 120)
    - Benchmarks against sector ETF
    """
    print("[*] Backtester: Running forward return simulations for holding periods...")
    prefetch_benchmarks()
    
    holding_periods = [30, 45, 60, 90, 120, 180, 365]
    
    # Load all unique ticker price files into memory for blazing speed
    unique_tickers = set(trades_df["stock_ticker"].unique())
    unique_benchmarks = set(SECTOR_BENCHMARKS.values())
    
    # High-speed batch download all tickers before accessing them
    print(f"[*] Backtester: Prefetching pricing in batch for {len(unique_tickers)} tickers...")
    batch_prefetch_prices(list(unique_tickers))
    
    prices = {}
    print(f"[*] Backtester: Loading daily timeseries for {len(unique_tickers)} unique tickers...")
    for t in unique_tickers:
        prices[t] = load_ticker_price(t)
    for b in unique_benchmarks:
        prices[b] = load_ticker_price(b)
        
    results = []
    
    for idx, row in trades_df.iterrows():
        ticker = row["stock_ticker"]
        pol_name = row["politician_name"]
        sector = row["sector"] or "Other"
        benchmark_ticker = SECTOR_BENCHMARKS.get(sector, "SPY")
        
        # Determine position type (Purchase = Long, Sale/Exchange = Short)
        tx_type = str(row["purchased_or_sold"]).lower()
        is_long = "sell" not in tx_type and "sale" not in tx_type
        
        # Calculate simulated entry date (filing_date + delay_days)
        entry_target = row["filing_date"] + datetime.timedelta(days=delay_days)
        
        # Fetch price on entry
        stock_prices = prices.get(ticker)
        bench_prices = prices.get(benchmark_ticker)
        
        p_entry, entry_date = get_price_on_date(stock_prices, entry_target)
        pb_entry, _ = get_price_on_date(bench_prices, entry_target)
        
        if p_entry is None or pb_entry is None:
            continue  # Skip trades where we have no entry pricing data
            
        trade_res = {
            "trade_id": row["trade_id"],
            "politician_name": pol_name,
            "stock_ticker": ticker,
            "sector": sector,
            "is_long": is_long,
            "transaction_date": row["transaction_date"],
            "filing_date": row["filing_date"],
            "entry_date": entry_date,
            "entry_price": p_entry,
            "bench_entry_price": pb_entry,
            "committee_overlap": row["committee_overlap"],
            "irregular": row.get("irregular", False),
            "clustered": row["clustered"],
            "signal_score": calculate_signal_score(row)
        }
        
        # Calculate returns for each holding period
        valid_trade = False
        for hp in holding_periods:
            exit_target = entry_date + datetime.timedelta(days=hp)
            p_exit, exit_date = get_price_on_date(stock_prices, exit_target)
            pb_exit, _ = get_price_on_date(bench_prices, exit_target)
            
            if p_exit is not None and pb_exit is not None:
                # Raw Stock return
                if is_long:
                    ret = (p_exit - p_entry) / p_entry
                    ret_b = (pb_exit - pb_entry) / pb_entry
                else:
                    # Short return
                    ret = (p_entry - p_exit) / p_entry
                    ret_b = (pb_entry - pb_exit) / pb_entry
                    
                trade_res[f"ret_{hp}d"] = ret
                trade_res[f"bench_ret_{hp}d"] = ret_b
                trade_res[f"excess_{hp}d"] = ret - ret_b
                valid_trade = True
            else:
                trade_res[f"ret_{hp}d"] = np.nan
                trade_res[f"bench_ret_{hp}d"] = np.nan
                trade_res[f"excess_{hp}d"] = np.nan
                
        if valid_trade:
            results.append(trade_res)
            
    res_df = pd.DataFrame(results)
    print(f"[+] Backtester: Successfully simulated returns for {len(res_df)} transactions.")
    return res_df

def simulate_daily_portfolio_equity(sim_trades_df, filter_mask, label):
    """
    Simulates a daily portfolio equity curve:
    - We invest $10,000 equal size into every active trade signal.
    - We hold for 45 days.
    - On days when multiple signals are active, we average their daily returns.
    - If no signals are active, daily return is 0%.
    - Computes cumulative equity growth starting at $100,000.
    """
    trades = sim_trades_df[filter_mask].copy()
    if trades.empty:
        return pd.Series(dtype=float)
        
    holding_period = 45
    
    # We will compute portfolio returns day-by-day between 2015-01-01 and present
    today_str = datetime.date.today().strftime('%Y-%m-%d')
    date_range = pd.date_range(start="2015-01-01", end=today_str, freq="D")
    daily_returns = pd.Series(0.0, index=date_range)
    
    # For speed, pre-load pricing for all unique tickers in this filter
    unique_ticks = set(trades["stock_ticker"].unique())
    prices = {t: load_ticker_price(t) for t in unique_ticks}
    
    # We will build a list of active position returns for each day
    active_daily_returns = {d: [] for d in date_range}
    
    for idx, row in trades.iterrows():
        ticker = row["stock_ticker"]
        entry_dt = pd.to_datetime(row["entry_date"])
        exit_dt = entry_dt + datetime.timedelta(days=holding_period)
        is_long = row["is_long"]
        
        stock_price = prices.get(ticker)
        if stock_price is None or stock_price.empty:
            continue
            
        # Filter stock prices for holding duration
        pos_prices = stock_price[(stock_price.index >= entry_dt) & (stock_price.index <= exit_dt)].copy()
        if len(pos_prices) < 2:
            continue
            
        # Calculate daily percentage change of prices
        col = "Adj Close" if "Adj Close" in stock_price.columns else "Close"
        pos_prices["daily_change"] = pos_prices[col].pct_change()
        if not is_long:
            pos_prices["daily_change"] = -pos_prices["daily_change"]
            
        # Map change to our active days tracker
        for date, pct in pos_prices["daily_change"].dropna().items():
            if date in active_daily_returns:
                active_daily_returns[date].append(pct)
                
    # Calculate portfolio daily average return
    for d in date_range:
        day_pcts = active_daily_returns[d]
        if day_pcts:
            daily_returns[d] = np.mean(day_pcts)
            
    # Calculate cumulative equity starting at $100,000
    equity = 100000.0 * (1.0 + daily_returns).cumprod()
    return equity

def evaluate_spy_benchmark(sim_trades_df):
    """
    Evaluate a pure SPY buy‑and‑hold benchmark over the same date range used by the portfolio equity curves.
    Returns a dict with:
        - SPY Total Return (%)
        - SPY Annualized Return (%)
        - SPY Annualized Volatility (%)
        - SPY Sharpe Ratio (annualized, risk‑free = 0)
        - SPY Max Drawdown (%)
    """
    spy_price = load_ticker_price("SPY")
    if spy_price is None or spy_price.empty:
        return {"SPY Total Return (%)": np.nan, "SPY Annualized Return (%)": np.nan,
                "SPY Annualized Volatility (%)": np.nan, "SPY Sharpe Ratio": np.nan,
                "SPY Max Drawdown (%)": np.nan}
    
    # Align to the same date range used in portfolio equity simulation
    today_str = datetime.date.today().strftime('%Y-%m-%d')
    date_range = pd.date_range(start="2015-01-01", end=today_str, freq="D")
    
    col = "Adj Close" if "Adj Close" in spy_price.columns else "Close"
    spy_daily = spy_price[col].reindex(date_range, method="ffill").dropna()
    if spy_daily.empty:
        return {"SPY Total Return (%)": np.nan, "SPY Annualized Return (%)": np.nan,
                "SPY Annualized Volatility (%)": np.nan, "SPY Sharpe Ratio": np.nan,
                "SPY Max Drawdown (%)": np.nan}
    
    spy_returns = spy_daily.pct_change().dropna()
    total_return = (spy_daily.iloc[-1] / spy_daily.iloc[0] - 1) * 100
    ann_return = spy_returns.mean() * 252 * 100
    ann_vol = spy_returns.std() * np.sqrt(252) * 100
    sharpe = ann_return / ann_vol if ann_vol > 0 else np.nan
    
    # Max drawdown
    cum = (1 + spy_returns).cumprod()
    rolling_max = cum.cummax()
    drawdown = (cum / rolling_max - 1)
    max_dd = drawdown.min() * 100
    
    return {"SPY Total Return (%)": round(total_return, 2),
            "SPY Annualized Return (%)": round(ann_return, 2),
            "SPY Annualized Volatility (%)": round(ann_vol, 2),
            "SPY Sharpe Ratio": round(sharpe, 2),
            "SPY Max Drawdown (%)": round(max_dd, 2)}

def evaluate_performance_metrics(sim_trades_df, filter_mask, label):
    """Computes quantitative metrics for a specific signal filter mask."""
    trades = sim_trades_df[filter_mask].copy()
    total_signals = len(trades)
    
    if total_signals == 0:
        return {
            "Filter": label,
            "Total Signals": 0,
            "Win Rate 90d (%)": np.nan,
            "Avg Return 90d (%)": np.nan,
            "Avg Excess 90d (%)": np.nan,
            "Sharpe Ratio (Trade-by-Trade)": np.nan,
            "Max Drawdown (%)": np.nan
        }
        
    holding_periods = [30, 45, 60, 90, 120, 180, 365]
    metrics = {"Filter": label, "Total Signals": total_signals}
    
    # 1. Compute return statistics for each holding period
    for hp in holding_periods:
        ret_col = f"ret_{hp}d"
        excess_col = f"excess_{hp}d"
        
        valid_rets = trades[ret_col].dropna()
        valid_excess = trades[excess_col].dropna()
        
        if not valid_rets.empty:
            win_rate = (valid_rets > 0).mean() * 100
            avg_ret = valid_rets.mean() * 100
            avg_excess = valid_excess.mean() * 100
            
            # Sharpe calculation
            std_ret = valid_rets.astype(float).std()
            if std_ret > 0 and not np.isnan(std_ret):
                # Trade-by-trade Sharpe annualized
                sharpe = (avg_ret / 100) / std_ret * np.sqrt(252 / (hp * 5 / 7))
            else:
                sharpe = np.nan
                
            metrics[f"Win Rate {hp}d (%)"] = round(win_rate, 2)
            metrics[f"Avg Return {hp}d (%)"] = round(avg_ret, 2)
            metrics[f"Avg Excess {hp}d (%)"] = round(avg_excess, 2)
            metrics[f"Sharpe {hp}d"] = round(sharpe, 2)
        else:
            metrics[f"Win Rate {hp}d (%)"] = np.nan
            metrics[f"Avg Return {hp}d (%)"] = np.nan
            metrics[f"Avg Excess {hp}d (%)"] = np.nan
            metrics[f"Sharpe {hp}d"] = np.nan
            
    # 2. Simulate Equity Curve to compute Max Drawdown for 90d
    equity_curve = simulate_daily_portfolio_equity(sim_trades_df, filter_mask, label)
    if not equity_curve.empty:
        # Maximum Drawdown calculation
        peaks = equity_curve.cummax()
        drawdowns = (peaks - equity_curve) / peaks
        max_dd = drawdowns.max() * 100
        metrics["Max Drawdown 90d (%)"] = round(max_dd, 2)
    else:
        metrics["Max Drawdown 90d (%)"] = np.nan
        
    return metrics

def run_all_backtests():
    """Runs the entire quantitative backtest suite across baseline and all 4 filters."""
    print("=========================================")
    print("[*] STARTING QUANTITATIVE BACKTEST SUITE")
    print("=========================================\n")
    
    # 1. Load and parse trades
    raw_trades = load_backtest_trades()
    
    # 2. Simulate holding period returns
    sim_trades = simulate_trade_returns(raw_trades, delay_days=3)
    
    # 3. Define filters masks
    mask_baseline = pd.Series(True, index=sim_trades.index)
    mask_filter1 = sim_trades["committee_overlap"] == True
    mask_filter2 = sim_trades["irregular"] == True
    mask_filter3 = sim_trades["clustered"] == True
    mask_filter4 = (
        (sim_trades["committee_overlap"] == True) & 
        (sim_trades["irregular"] == True) & 
        (sim_trades["clustered"] == True) &
        (sim_trades["is_long"] == True) &
        (sim_trades["sector"] != "Healthcare")
    )
    
    # 4. Run evaluations
    print("[*] Evaluating performance for baseline portfolio...")
    metrics_baseline = evaluate_performance_metrics(sim_trades, mask_baseline, "Baseline (All Trades)")
    
    print("[*] Evaluating performance for Filter 1 (Committee Overlap)...")
    metrics_f1 = evaluate_performance_metrics(sim_trades, mask_filter1, "Filter 1 (Overlap Only)")
    
    print("[*] Evaluating performance for Filter 2 (Irregular Behavior)...")
    metrics_f2 = evaluate_performance_metrics(sim_trades, mask_filter2, "Filter 2 (Irregular)")
    
    print("[*] Evaluating performance for Filter 3 (Same-Committee Clusters)...")
    metrics_f3 = evaluate_performance_metrics(sim_trades, mask_filter3, "Filter 3 (Cluster Only)")
    
    print("[*] Evaluating performance for Filter 4 (Combined Signals)...")
    metrics_f4 = evaluate_performance_metrics(sim_trades, mask_filter4, "Filter 4 (Combined)")
    
    # 5. Compile final performance table
    summary_df = pd.DataFrame([metrics_baseline, metrics_f1, metrics_f2, metrics_f3, metrics_f4])
    
    # Save to CSV
    summary_df.to_csv("backtest_performance.csv", index=False)
    print("\n[+] Backtest performance metrics successfully computed!")
    print(summary_df[["Filter", "Total Signals", 
                      "Win Rate 90d (%)", "Avg Return 90d (%)", "Avg Excess 90d (%)", "Sharpe 90d",
                      "Win Rate 180d (%)", "Avg Return 180d (%)", "Avg Excess 180d (%)", "Sharpe 180d",
                      "Win Rate 365d (%)", "Avg Return 365d (%)", "Avg Excess 365d (%)", "Sharpe 365d",
                      "Max Drawdown 90d (%)"]])
    
    # Also save the simulated trades table for Jupyter loading
    sim_trades.to_csv("data/simulated_trades_raw.csv", index=False)
    print("[+] Saved raw simulated trades cache to data/simulated_trades_raw.csv")
    
    # 6. Evaluate SPY benchmark and print alongside portfolio stats
    spy_metrics = evaluate_spy_benchmark(sim_trades)
    print("\n=========================================")
    print("            SPY BENCHMARK STATS")
    print("=========================================")
    for k, v in spy_metrics.items():
        print(f"{k}: {v}")
        
    print("\n[+] All backtests finished. Compare portfolio metrics with SPY benchmark above.")
    print("=========================================\n")

if __name__ == "__main__":
    run_all_backtests()
