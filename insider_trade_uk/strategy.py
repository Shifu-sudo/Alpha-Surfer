from typing import List
from bot.strategy_base import StrategyBase
from bot.signal_card import SignalCard

class Strategy(StrategyBase):
    """
    UK Insider Trading Strategy.
    Monitors FCA (Financial Conduct Authority) corporate transaction notifications
    (PDMR - Persons Discharging Managerial Responsibilities).
    """

    def __init__(self):
        self.exit_alerts = []
        self.total_filings = 0
        self.total_trades = 0

    @property
    def name(self) -> str:
        return "insider_trade_uk"

    @property
    def market(self) -> str:
        return "UK"

    def run(self, days_ago: int = 7, dry_run: bool = False, **kwargs) -> List[SignalCard]:
        print(f"[*] Executing UK strategy (FCA & LSE)...")
        # TODO: Implement scraping of FCA PDMR notifications or London Stock Exchange regulatory news service (RNS)
        # TODO: Implement database ingestion, anomaly scoring, and position management
        return []
