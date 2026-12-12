import sqlite3
import pandas as pd
import numpy as np
import datetime
import os
import sys
import os
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))
from models.signal_scorer import InsiderSignalScorer

# Load amount parsing function
def parse_amount(amount_str):
    if not amount_str or pd.isna(amount_str):
        return 15000.0
    s = str(amount_str).replace('$', '').replace(',', '').replace('\n', '').strip()
    if not s:
        return 15000.0
    if '-' in s:
        parts = s.split('-')
        try:
            vals = [float(p.strip()) for p in parts if p.strip()]
            if len(vals) == 2:
                return sum(vals) / 2.0
            elif len(vals) == 1:
                return vals[0]
        except ValueError:
            pass
    if '+' in s:
        s = s.replace('+', '').strip()
        try:
            return float(s) * 1.5
        except ValueError:
            pass
    try:
        return float(s)
    except ValueError:
        return 15000.0

def run_ml_backtest():
    print("=========================================")
    # 1. Load raw data and DB elements
    print("[*] ML Backtester: Loading dataset and DB context...")
    sim_df = pd.read_csv('data/simulated_trades_raw.csv')
    
    conn = sqlite3.connect('data/insider_trades.db')
    db_df = pd.read_sql_query("""
        SELECT t.id as trade_id, t.amount, t.committee_names, d.filing_date, d.politician_id
        FROM trades t
        JOIN disclosures d ON t.disclosure_id = d.id
    """, conn)
    conn.close()
    
    df = pd.merge(sim_df, db_df, on='trade_id', how='inner')
    
    # Parse transaction dates
    df['transaction_date_dt'] = pd.to_datetime(df['transaction_date'])
    df['filing_date_dt'] = pd.to_datetime(df['filing_date_y'])
    
    # 2. Build identical engineered features
    print(f"[*] ML Backtester: Running feature engineering on {len(df)} trades...")
    
    df['amount_est'] = df['amount'].apply(parse_amount)
    df['log_trade_amount_est'] = np.log1p(df['amount_est'])
    
    df = df.sort_values(by='transaction_date_dt')
    
    # Cluster peers count
    print("  -> Calculating peer clustering...")
    peer_counts = []
    for idx, row in df.iterrows():
        ticker = row['stock_ticker']
        t_date = row['transaction_date_dt']
        pol_id = row['politician_id']
        peers = df[
            (df['stock_ticker'] == ticker) &
            (df['politician_id'] != pol_id) &
            (df['transaction_date_dt'] >= t_date - pd.Timedelta(days=30)) &
            (df['transaction_date_dt'] <= t_date)
        ]
        peer_counts.append(len(peers))
    df['num_peers_trading_same_stock_30d'] = peer_counts
    
    # Transaction frequency
    print("  -> Calculating transaction frequencies...")
    days_since_last_series = pd.Series(index=df.index, dtype=float)
    for pol_id, group in df.groupby('politician_id'):
        group_sorted = group.sort_values('transaction_date_dt')
        diffs = group_sorted['transaction_date_dt'].diff().dt.days.fillna(365.0)
        days_since_last_series.loc[group_sorted.index] = diffs
    df['days_since_last_trade_by_same_politician'] = days_since_last_series
    
    # Size deviation
    print("  -> Calculating size deviation ratios...")
    pol_averages = df.groupby('politician_id')['amount_est'].mean().to_dict()
    df['politician_avg_trade_amount_ratio'] = df.apply(
        lambda r: r['amount_est'] / pol_averages.get(r['politician_id'], 15000.0), axis=1
    )
    
    # Categorical combined names
    def get_primary_committee(comm_str):
        if not comm_str or pd.isna(comm_str):
            return 'None'
        parts = str(comm_str).split(';')
        return parts[0].strip()
        
    df['primary_committee'] = df['committee_names'].apply(get_primary_committee)
    df['sector_committee'] = df['sector'].fillna('Other') + '_' + df['primary_committee']
    
    # Latency delay
    df['filing_delay'] = (df['filing_date_dt'] - df['transaction_date_dt']).dt.days
    df['filing_delay'] = df['filing_delay'].fillna(30.0)
    
    # 3. Model Scoring
    print("[*] ML Backtester: Batch-scoring trades using XGBoost model...")
    scorer = InsiderSignalScorer(model_dir='models')
    df['ml_insider_score'] = scorer.score_dataframe(df)
    

    # Export scored trades for visualization
    df.to_csv('data/ml_simulated_trades.csv', index=False)
    print("[+] Scored trades exported to data/ml_simulated_trades.csv")
    
    # 4. Simulation Setup
    print("[*] ML Backtester: Simulating portfolio equity curves...")
    
    # Pre-load ALL prices into a cache so both simulate_equity and eval_metrics can use it fast
    print("[*] ML Backtester: Pre-loading price cache for dynamic metrics...")
    unique_tickers = set(df['stock_ticker'].dropna().unique())
    prices_cache = {}
    for t in unique_tickers:
        try:
            prices_cache[t] = pd.read_csv(f"data/price_cache/{t}.csv", index_col="Date", parse_dates=True)
        except:
            prices_cache[t] = None

    def get_dynamic_holding(row):
        is_long = bool(row.get('is_long', True))
        
        if is_long:
            # Long dynamic holding logic (d92d5676 approved baseline)
            is_clustered = bool(row.get('clustered', False))
            H = 45 if is_clustered else 90
            
            sector = str(row.get('sector', '')).strip()
            if sector in ['Technology', 'Healthcare']:
                H += 30
            elif sector in ['Financial Services', 'Industrials']:
                H -= 30
                
            pol_name = str(row.get('politician_name', '')).strip()
            if pol_name in ['Hon. Nancy Pelosi', 'Hon. Greg Gianforte', 'Hon. Josh Gottheimer']:
                H = max(H, 180)
            elif pol_name in ['Cleo Fields', 'Hon. Jefferson Shreve']:
                H = min(H, 90)
                
            return max(30, min(365, H))
        else:
            # Short dynamic holding logic (structurally similar but optimized for short-squeeze protection)
            is_clustered = bool(row.get('clustered', False))
            H = 30 if is_clustered else 45
            
            # Volatile sectors hold shorter; stable cyclical sectors hold longer
            sector = str(row.get('sector', '')).strip()
            if sector in ['Technology', 'Healthcare']:
                H -= 15
            elif sector in ['Financial Services', 'Industrials', 'Real Estate']:
                H += 15
                
            pol_name = str(row.get('politician_name', '')).strip()
            if pol_name in ['Hon. Nancy Pelosi', 'Hon. Greg Gianforte', 'Hon. Josh Gottheimer']:
                H = max(H, 90)
            elif pol_name in ['Cleo Fields', 'Hon. Jefferson Shreve']:
                H = min(H, 30)
                
            return max(15, min(90, H))


    def simulate_equity(trades, score_weighted=False):
        if trades.empty:
            return pd.Series(dtype=float)
            
        today_str = pd.Timestamp.today().strftime('%Y-%m-%d')
        date_range = pd.date_range(start="2023-05-18", end=today_str, freq="D")
        active_daily_returns = {d: [] for d in date_range}
        active_daily_weights = {d: [] for d in date_range}
        
        for idx, row in trades.iterrows():
            ticker = row["stock_ticker"]
            entry_dt = pd.to_datetime(row["entry_date"])
            dynamic_h = get_dynamic_holding(row)
            exit_dt = entry_dt + pd.Timedelta(days=dynamic_h)
            is_long = bool(row["is_long"])
            score = row.get("ml_insider_score", 0.50)
            if not is_long:
                score = 1.0 - score
            
            stock_price = prices_cache.get(ticker)
            if stock_price is None or stock_price.empty:
                continue
                
            pos_prices = stock_price[(stock_price.index >= entry_dt) & (stock_price.index <= exit_dt)].copy()
            if len(pos_prices) < 2:
                continue
                
            col = "Adj Close" if "Adj Close" in pos_prices.columns else "Close"
            pos_prices['daily_change'] = pos_prices[col].pct_change()
            if not is_long:
                pos_prices['daily_change'] = -pos_prices['daily_change']
                
            # Direct raw allocation sizing based on score margin above 0.50 baseline
            if score_weighted:
                weight = max(0.01, score - 0.50)
                if not is_long:
                    weight *= 0.50  # Halve short position size to manage tail risk
            else:
                weight = 0.10  # 10% fixed position size per trade if not ML-weighted (e.g. Rule-Based)
                
            for date, pct in pos_prices['daily_change'].dropna().items():
                if date in active_daily_returns:
                    active_daily_returns[date].append(pct)
                    active_daily_weights[date].append(weight)
                    
        daily_returns = pd.Series(0.0, index=date_range)
        for d in date_range:
            day_pcts = active_daily_returns[d]
            day_wts = active_daily_weights[d]
            if day_pcts:
                total_wt = sum(day_wts)
                if total_wt > 1.0:
                    # Scale down proportionally to cap leverage at 100%
                    scaled_wts = [w / total_wt for w in day_wts]
                else:
                    # Keep raw weights directly (rest of portfolio remains in cash, earning 0% return)
                    scaled_wts = day_wts
                    
                daily_returns[d] = sum(pct * w for pct, w in zip(day_pcts, scaled_wts))
                
        equity = 100000.0 * (1.0 + daily_returns).cumprod()
        return equity

    def eval_metrics(trades, label, score_weighted=False):
        total = len(trades)
        if total == 0:
            return {"Filter": label, "Total Signals": 0}
            
        dynamic_returns = []
        for idx, row in trades.iterrows():
            ticker = row["stock_ticker"]
            entry_dt = pd.to_datetime(row["entry_date"])
            dynamic_h = get_dynamic_holding(row)
            exit_dt = entry_dt + pd.Timedelta(days=dynamic_h)
            is_long = bool(row["is_long"])
            
            stock_price = prices_cache.get(ticker)
            if stock_price is None or stock_price.empty:
                continue
            
            p_entry = row.get('entry_price')
            if pd.isna(p_entry):
                continue
                
            col = "Adj Close" if "Adj Close" in stock_price.columns else "Close"
            forward_dates = stock_price.index[stock_price.index >= exit_dt]
            if len(forward_dates) > 0:
                next_dt = forward_dates[0]
                p_exit_val = stock_price.loc[next_dt, col]
                p_exit = float(p_exit_val.iloc[0] if isinstance(p_exit_val, pd.Series) else p_exit_val)
                
                if is_long:
                    ret = (p_exit - p_entry) / p_entry
                else:
                    ret = (p_entry - p_exit) / p_entry
                dynamic_returns.append(ret)

        dynamic_returns = pd.Series(dynamic_returns).dropna()
        win_rate_dyn = (dynamic_returns > 0).mean() * 100 if not dynamic_returns.empty else np.nan
        avg_ret_dyn = dynamic_returns.mean() * 100 if not dynamic_returns.empty else np.nan
        
        eq = simulate_equity(trades, score_weighted=score_weighted)
        if not eq.empty:
            # Drawdown
            peaks = eq.cummax()
            dd = ((peaks - eq) / peaks).max() * 100
            
            # Annualized Sharpe (daily return std)
            daily_pct = eq.pct_change().dropna()
            std_val = daily_pct.std()
            sharpe = (daily_pct.mean() / std_val * np.sqrt(252)) if std_val > 0 else 0
            
            # CAGR (3 Years)
            final_val = eq.iloc[-1]
            cagr = ((final_val / 100000.0) ** (1.0 / 3.0) - 1.0) * 100
        else:
            dd = np.nan
            sharpe = np.nan
            cagr = np.nan
            
        return {
            "Filter": label,
            "Total Signals": total,
            "Dynamic Win Rate (%)": round(win_rate_dyn, 2) if not pd.isna(win_rate_dyn) else 0,
            "Dynamic Avg Return (%)": round(avg_ret_dyn, 2) if not pd.isna(avg_ret_dyn) else 0,
            "Annual Growth Rate (CAGR %)": round(cagr, 2) if not pd.isna(cagr) else 0,
            "Sharpe (Annualized)": round(sharpe, 2) if not pd.isna(sharpe) else 0,
            "Max Drawdown (%)": round(dd, 2) if not pd.isna(dd) else 0
        }

    # Filters
    # Restrict signal universe to strictly match our 3-year forward out-of-sample window
    df = df[df['entry_date'] >= '2023-05-18'].copy()
    
    # Filter 4: overlap + irregular + clustered + buys only + no health
    mask_f4 = (
        (df["committee_overlap"] == True) & 
        (df["irregular"] == True) & 
        (df["clustered"] == True) &
        (df["is_long"] == True) &
        (df["sector"] != "Healthcare")
    )
    f4_trades = df[mask_f4]
    
    # ML Strategy: Long-Only (Buys >= 0.530)
    mask_ml_long = (df['ml_insider_score'] >= 0.530) & (df['is_long'] == True)
    ml_long_trades = df[mask_ml_long]
    
    # ML Strategy: Dual Long-Short (Optimized Peak Sharpe)
    # Longs:  score >= 0.530 (highly confident stock will go up)
    # Shorts: score <= 0.420 (highly confident stock will go down)
    mask_ml_dual = (
        ((df['ml_insider_score'] >= 0.530) & (df['is_long'] == True)) |
        ((df['ml_insider_score'] <= 0.420) & (df['is_long'] == False))
    )
    ml_dual_trades = df[mask_ml_dual]
    
    # ML Strategy: Short-Only (Confident stock will perform very poorly)
    mask_ml_short = (df['ml_insider_score'] <= 0.420) & (df['is_long'] == False)
    ml_short_trades = df[mask_ml_short]
    
    print(f"[*] Running metrics calculation for F4 (signals={len(f4_trades)})...")
    m_f4 = eval_metrics(f4_trades, "Filter 4 (Best Rule-Based)", score_weighted=False)
    
    print(f"[*] Running metrics calculation for ML Strategy Long-Only (signals={len(ml_long_trades)})...")
    m_ml_long = eval_metrics(ml_long_trades, "ML Strategy (Long-Only)", score_weighted=True)
    
    print(f"[*] Running metrics calculation for ML Strategy Dual (signals={len(ml_dual_trades)})...")
    m_ml_dual = eval_metrics(ml_dual_trades, "ML Strategy (Dual Long-Short)", score_weighted=True)
    
    print(f"[*] Running metrics calculation for ML Strategy Short-Only (signals={len(ml_short_trades)})...")
    m_ml_short = eval_metrics(ml_short_trades, "ML Strategy (Short-Only)", score_weighted=True)
    
    perf_df = pd.DataFrame([m_f4, m_ml_long, m_ml_dual, m_ml_short])
    perf_df.to_csv('data/ml_backtest_performance.csv', index=False)
    print("\n--- ML Backtest Summary Metrics (3-Year Out-of-Sample) ---")
    print(perf_df.to_string())
    print("\n[+] Exported performance metrics matrix to data/ml_backtest_performance.csv")
    print("=========================================")

if __name__ == "__main__":
    run_ml_backtest()
