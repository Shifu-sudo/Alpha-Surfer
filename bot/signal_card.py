from dataclasses import dataclass, field
from typing import Optional, List, Dict, Any

@dataclass
class SignalCard:
    market: str              # e.g., "US", "BR", "UK"
    strategy_name: str       # e.g., "insider_trade_mvp", "insider_trade_br"
    ticker: str
    direction: str           # "LONG" | "SHORT" | "PURCHASE" | "SALE"
    politician_name: str     # name of lawmaker or equivalent insider
    conviction: int          # conviction level: 1, 2, or 3 flags
    probability: float       # probability or signal score (0.0 to 1.0)
    reason: str              # textual reasoning / summary of triggers
    suggested_entry: str
    suggested_size: str
    suggested_exit: str
    active_flags: List[str]  = field(default_factory=list) # e.g. ["Rule-Based", "XGBoost", "GNN"]
    leverage_multiplier: float = 1.0
    extra: Dict[str, Any]    = field(default_factory=dict)  # strategy-specific metadata
