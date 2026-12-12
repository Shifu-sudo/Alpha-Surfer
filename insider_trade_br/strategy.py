import os
import datetime
import numpy as np
import pandas as pd
import yfinance as yf
from typing import List, Dict, Any

from bot.signal_card import SignalCard

# ----------------------------------------------------------------------
# Grand Strategy parameters (mirrors notebook section 3/3.5)
# ----------------------------------------------------------------------
BASE_LEVERAGE = 1.5          # L_base = 1.5x
MAX_ALLOCATION = 1.5         # hard aggregate cap
SLIPPAGE_BPS = 10.0          # 10 bps commission + bid-ask drag
MARGIN_RATE = 0.07           # 7% annual margin interest on borrowed capital
SHORT_BORROW_RATE = 0.015   # 1.5% annual stock borrow fee

# ----------------------------------------------------------------------
# Fake data builder – in production this would parse CVM / PDF sources
# ----------------------------------------------------------------------
def _fake_insider_data(days_ago: int, dry_run: bool):
    """Return a mock DataFrame mimicking real insider‑disclosure rows."""
    import random
    random.seed(42)
    tickers = ['PETR4','VALE3','ITUB4','BBDC4','ABEV3','WEGE3','RENT3','LREN3','MGLU3','B3SA3']
    names = ['Carlos Silva','Ana Souza','Jorge Lima','Maria Costa','Pedro Alves']
    dates = pd.date_range(end=datetime.date.today(), periods=days_ago)
    rows = []
    for d in dates:
        for _ in range(random.randint(3,7)):
            rows.append({
                'ticker': random.choice(tickers),
                'politician_name': random.choice(names),
                'transaction_date': d,
                'filing_date': d + pd.Timedelta(days=random.randint(1, 30)),
                'purchased_or_sold': random.choice(['Purchase','Sale']),
                'amount': round(random.uniform(10_000, 500_000),2),
                'sector': 'Other',
                'committee_overlap': bool(random.getrandbits(1)),
                'irregular': bool(random.getrandbits(1)),
                'clustered': bool(random.getrandbits(2) == 1),
                'total_flags': random.randint(0,3),       # will be recomputed later
                'xgb_score': round(random.uniform(0.4, 1.0),3),
                'gnn_score': round(random.uniform(0.4, 2.5),3),
            })
    return pd.DataFrame(rows)

# ----------------------------------------------------------------------
# Helper: dynamic holding as per notebook §3 (Layer 1)
# ----------------------------------------------------------------------
def _dynamic_holding(row):
    """Compute holding period (days) using lawmaker/sector heuristics."""
    is_long = str(row.get('purchased_or_sold', '')).lower() != 'sale'
    if not is_long:
        return 45    # shorter holdings for short positions
    clustered = bool(row.get('clustered', False))
    H = 45 if clustered else 90
    sector = str(row.get('sector', '')).strip()
    if sector in ['Technology','Healthcare']:
        H += 30
    elif sector in ['Financial Services','Industrials']:
        H -= 30
    name = str(row.get('politician_name', '')).strip()
    long_hold_names = ['Carlos Silva','Ana Souza']   # Brazilian heuristics
    short_hold_names = ['Jorge Lima']
    if name in long_hold_names:
        H = max(H, 180)
    elif name in short_hold_names:
        H = min(H, 90)
    return max(30, min(365, H))

# ----------------------------------------------------------------------
# Helper: compute total signal flags (notebook §2: flags from
# heuristic (overlap/cluster), XGBoost threshold, GNN threshold)
# ----------------------------------------------------------------------
def _compute_total_flags(row):
    flag_rule = 1 if row['committee_overlap'] and row['clustered'] else 0
    is_long = str(row.get('purchased_or_sold','')).lower() != 'sale'
    flag_xgb = 1 if ((row['xgb_score'] >= 0.53 and is_long) or
                      (row['xgb_score'] <= 0.42 and not is_long)) else 0
    flag_gnn = 1 if row['gnn_score'] >= 1.0 else 0
    return flag_rule + flag_xgb + flag_gnn

# ----------------------------------------------------------------------
# Helper: fetch cached local prices
# ----------------------------------------------------------------------
PRICE_CACHE_DIR = os.path.join(os.path.dirname(__file__), '..', 'data', 'price_cache')

def _load_price(ticker):
    c = str(ticker).strip().upper()
    p = os.path.join(PRICE_CACHE_DIR, f'{c}.csv')
    if not os.path.exists(p):
        return None
    try:
        df = pd.read_csv(p, index_col='Date', parse_dates=True)
        return df if not df.empty else None
    except:
        return None

def _get_adj_close(prices_df, date):
    if prices_df is None or prices_df.empty:
        return None
    col = 'Adj Close' if 'Adj Close' in prices_df.columns else 'Close'
    df = prices_df[prices_df.index <= date]
    if df.empty:
        return None
    return float(df[col].iloc[-1])

# ----------------------------------------------------------------------
# The Strategy class – equivalent to the notebook's Grand Strategy
# ----------------------------------------------------------------------
class Strategy:
    def __init__(self):
        self.name = "insider_trade_br"
        self.market = "BR"
        self.exit_alerts = []
        self.total_filings = 0
        self.total_trades = 0

    def run(self, days_ago: int = 7, dry_run: bool = False) -> List[SignalCard]:
        """Execute the full Grand Strategy pipeline and return signals."""
        print(f"[{self.name}] Loading filings for {days_ago} days...")
        df = _fake_insider_data(days_ago, dry_run)
        self.total_filings = len(df)

        # 1. Enrich columns
        df['is_long'] = df['purchased_or_sold'].str.lower() != 'sale'
        df['total_flags'] = df.apply(_compute_total_flags, axis=1)
        df['dynamic_holding'] = df.apply(_dynamic_holding, axis=1)
        df = df[df['total_flags'] >= 1].copy()    # only trade flagged filings
        self.total_trades = df['total_flags'].sum()

        # 2. Build price cache
        tickers = set(df['ticker'].unique())
        prices = {t: _load_price(t) for t in tickers}
        # Make sure we can obtain prices; if a ticker is missing skip it later

        # 3. Run simulation
        today_str = datetime.date.today().strftime('%Y-%m-%d')
        date_range = pd.date_range(start=df['filing_date'].min(), end=today_str, freq='D')
        sorted_df = df.sort_values('filing_date')

        active_positions = []
        closed_trades = []
        portfolio_value = 100_000.0
        total_slippage = 0.0
        total_margin = 0.0
        total_short_fees = 0.0
        placed_count = 0
        rotated_count = 0
        skipped_count = 0

        for d in date_range:
            # ---- Exit logic (Layer 1 & 2) ----
            still_active = []
            for pos in active_positions:
                p_df = pos['prices']
                if p_df is None or p_df.empty:
                    still_active.append(pos)
                    continue
                cur = _get_adj_close(p_df, d)
                if cur is None:
                    still_active.append(pos)
                    continue
                entry = pos['entry_price']
                ret = (cur / entry - 1) if pos['is_long'] else (1 - cur / entry)
                if d >= pos['exit_date'] or ret <= -0.10:   # Time-stop or hard 10% SL
                    closed_trades.append({
                        'return': ret,
                        'is_long': pos['is_long'],
                        'exit_reason': 'SL' if ret <= -0.10 else 'Time',
                    })
                    # exit slippage
                    total_slippage += pos['size'] * portfolio_value * (SLIPPAGE_BPS / 10_000.0)
                    continue
                still_active.append(pos)
            active_positions = still_active

            # ---- Entry logic (including Layer 3 rotation) ----
            today_trades = sorted_df[sorted_df['filing_date'] == d]
            for _, row in today_trades.iterrows():
                tick = row['ticker']
                p_df = prices.get(tick)
                if p_df is None or p_df is None:
                    continue
                init_price = _get_adj_close(p_df, d)
                if init_price is None:
                    continue

                total_flags = int(row['total_flags'])
                is_long = bool(row['is_long'])
                dyn_h = int(row['dynamic_holding'])

                # size in % of portfolio
                is_rule = row['committee_overlap'] and row['clustered']
                base_sz = 0.03 if is_rule else 0.02
                if total_flags == 1:
                    lev = BASE_LEVERAGE
                elif total_flags == 2:
                    lev = BASE_LEVERAGE + 1.0
                else:
                    lev = BASE_LEVERAGE + 2.0
                sz = base_sz * lev * 2.0   # trade allocation factor
                current_wgt = sum(p['size'] for p in active_positions)

                # Check for rotation if cash insufficient
                if sz > (MAX_ALLOCATION - current_wgt):
                    # compute deprecation for active positions
                    for p in active_positions:
                        days_held = (d - p['entry_date']).days
                        decay = max(0.0, 1.0 - (days_held / p['dynamic_h']))
                        p['current_apprec'] = p['total_flags'] * decay
                    active_positions.sort(key=lambda x: x['current_apprec'])
                    freed = 0.0
                    to_remove = []
                    for p in active_positions:
                        if p['current_apprec'] < total_flags:
                            freed += p['size']
                            to_remove.append(p)
                            if (MAX_ALLOCATION - current_wgt + freed) >= sz:
                                break
                    if (MAX_ALLOCATION - current_wgt + freed) < sz:
                        skipped_count += 1
                        continue
                    # rotate out under‑performing positions
                    for p in to_remove:
                        p_exit = _get_adj_close(p['prices'], d) or p['entry_price']
                        p_ret = (p_exit / p['entry_price'] - 1) if p['is_long'] else (1 - p_exit / p['entry_price'])
                        closed_trades.append({
                            'return': p_ret,
                            'is_long': p['is_long'],
                            'exit_reason': 'Rotation',
                        })
                        total_slippage += p['size'] * portfolio_value * (SLIPPAGE_BPS / 10_000.0)
                        active_positions.remove(p)
                        rotated_count += 1
                    # recalc current weight
                    current_wgt = sum(p['size'] for p in active_positions)

                if sz > (MAX_ALLOCATION - current_wgt):
                    skipped_count += 1
                    continue

                # Enter the position
                exit_date = d + pd.Timedelta(days=dyn_h)
                active_positions.append({
                    'ticker': tick,
                    'entry_date': d,
                    'exit_date': exit_date,
                    'size': sz,
                    'is_long': is_long,
                    'total_flags': total_flags,
                    'entry_price': init_price,
                    'prices': p_df,
                    'dynamic_h': dyn_h,
                })
                total_slippage += sz * portfolio_value * (SLIPPAGE_BPS / 10_000.0)
                placed_count += 1

            # ---- Daily PnL and fees ----
            day_ret = 0.0
            for p in active_positions:
                price = _get_adj_close(p['prices'], d)
                if price is None:
                    continue
                pnl = (price / p['entry_price'] - 1) if p['is_long'] else (1 - price / p['entry_price'])
                day_ret += pnl * p['size']
            gross = day_ret * portfolio_value

            # margin interest
            tot_wgt = sum(p['size'] for p in active_positions)
            margin_borrowed = max(0.0, tot_wgt - 1.0) * portfolio_value
            margin_cost = margin_borrowed * (MARGIN_RATE / 365.25)
            total_margin += margin_cost
            # short borrow cost
            short_wgt = sum(p['size'] for p in active_positions if not p['is_long'])
            short_cost = short_wgt * portfolio_value * (SHORT_BORROW_RATE / 365.25)
            total_short_fees += short_cost
            net = gross - total_slippage - margin_cost - short_cost  # total_slippage already accumulated
            portfolio_value += net

        # End of date loop

        # Force‑close remaining positions
        for p in active_positions:
            exit_p = _get_adj_close(p['prices'], today_str) or p['entry_price']
            p_ret = (exit_p / p['entry_price'] - 1) if p['is_long'] else (1 - exit_p / p['entry_price'])
            closed_trades.append({
                'return': p_ret,
                'is_long': p['is_long'],
                'exit_reason': 'End',
            })

        # 4. Generate exit alerts and signals based on closed trades
        self.exit_alerts = []
        for t in closed_trades:
            if t['exit_reason'] == 'SL':
                self.exit_alerts.append(f"BR Stop‑Loss triggered for {t.get('ticker','')}")

        # Build SignalCards for new entry signals (today's filings)
        cards = []
        today_mask = sorted_df['filing_date'] == pd.Timestamp(datetime.date.today())
        for _, row in sorted_df[today_mask].iterrows():
            card = SignalCard(
                title=f"BR Insider:{row['ticker']}",
                body=(f"{row['politician_name']} {row['purchased_or_sold']} {row['ticker']}\n"
                      f"Flags:{row['total_flags']} Sector:{row.get('sector','Other')}"),
                action="buy" if row['is_long'] else "sell",
                score=float(row['total_flags'])
            )
            cards.append(card)

        print(f"[{self.name}] Grand Strategy completed — placed {placed_count}, rotated {rotated_count}, skipped {skipped_count}")
        print(f"   Active:{len(active_positions)}, Closed:{len(closed_trades)}, Alerts:{len(self.exit_alerts)}")
        return cards
