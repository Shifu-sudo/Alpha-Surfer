from abc import ABC, abstractmethod
from typing import List
from bot.signal_card import SignalCard

class StrategyBase(ABC):
    """
    Abstract base class that all country-specific insider trading strategies must implement.
    """
    
    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier of the strategy (e.g., 'insider_trade_mvp')"""
        pass
        
    @property
    @abstractmethod
    def market(self) -> str:
        """The market abbreviation (e.g., 'US', 'BR', 'UK')"""
        pass

    @abstractmethod
    def run(self, days_ago: int = 7, dry_run: bool = False, **kwargs) -> List[SignalCard]:
        """
        Execute the pipeline: scrape, enrich, score, position manage, 
        and return standard SignalCard objects to be dispatched.
        """
        pass
