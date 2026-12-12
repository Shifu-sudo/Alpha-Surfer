# UK Insider Trading Strategy

## Core Data Sources

1. **FCA (Financial Conduct Authority) PDMR disclosures**:
   - Regulatory notifications submitted by Persons Discharging Managerial Responsibilities (PDMR) under UK Market Abuse Regulation (MAR).

2. **London Stock Exchange (LSE) Regulatory News Service (RNS)**:
   - Live stream of regulatory disclosures, matching category code `RDS` (Director/PDMR Shareholding).

## Implementation Steps

1. Scrape or subscribe to LSE RNS live announcements feed.
2. Filter for "Director/PDMR Shareholding" announcements.
3. Extract purchasing director name, ticker/ISIN, quantity, price, and transaction date.
4. Conform to `StrategyBase` contract and return standard `SignalCard`s.
