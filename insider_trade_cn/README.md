# China Insider Trading Strategy

## Core Data Sources

1. **SSE (Shanghai Stock Exchange) Corporate Disclosures**:
   - Executive and major shareholder transaction announcements ("董监高持股变动信息").

2. **SZSE (Shenzhen Stock Exchange) Corporate disclosures**:
   - Live API or data table for "Information on Shareholding Changes of Directors, Supervisors and Senior Management".

## Implementation Steps

1. Scrape or download data tables from the SSE/SZSE public data APIs.
2. Standardize Chinese lawmaker/executive names, stock tickers, and transaction directions (e.g. buy, sell, grant).
3. Apply conviction threshold (cluster of multiple directors buying together, transaction value in RMB).
4. Conform to `StrategyBase` contract and return standard `SignalCard`s.
