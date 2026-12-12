"""
US Congressional Insider Trading Strategy Adapter
===================================================
Conforms to the unified StrategyBase interface so run_all.py can dynamically
load and execute this market without coupling to US-specific internals.
"""

import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from bot.strategy_base import StrategyBase
from bot.signal_card import SignalCard


class Strategy(StrategyBase):
    """US Congressional Insider Trade Strategy (House + Senate PTR filings)."""

    def __init__(self):
        self.exit_alerts: list[str] = []
        self.total_filings: int = 0
        self.total_trades: int = 0

    @property
    def name(self) -> str:
        return "insider_trade_us"

    @property
    def market(self) -> str:
        return "US"

    def run(self, days_ago: int = 7, dry_run: bool = False, **kwargs) -> list[SignalCard]:
        from insider_trade_us.daily_signal_pipeline import run_daily_pipeline

        signals, exits, filings, trades = run_daily_pipeline(days_ago=days_ago, dry_run=dry_run)

        self.exit_alerts = exits
        self.total_filings = filings
        self.total_trades = trades

        return signals
