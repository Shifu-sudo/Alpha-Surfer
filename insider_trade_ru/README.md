# Russia Insider Trading Strategy

## Core Data Sources

1. **Interfax Corporate Disclosure Center**:
   - **Endpoint**: `https://www.e-disclosure.ru/` (Official repository of corporate announcements).
   - Filter for "события об инсайдерских сделках" or "сведения о сделках инсайдеров" (Material facts about insider operations).

2. **MOEX (Moscow Exchange) Disclosures**:
   - Corporate notifications of board members and top executives purchasing shares of public joint-stock companies (PJSCs).

## Implementation Steps

1. Scrape live RSS/XML feed or search portal on `e-disclosure.ru` for transactions.
2. Standardize data (ruble conversion, parse Cyrillic names of entities/insiders).
3. Apply conviction threshold (cluster across state-backed entities, trade size).
4. Conform to `StrategyBase` contract and return standard `SignalCard`s.
