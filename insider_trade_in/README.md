# India Insider Trading Strategy

## Core Data Sources

1. **NSE (National Stock Exchange of India) Corporate Disclosures**:
   - **Endpoint**: API for Prohibition of Insider Trading (PIT) disclosures.
   - Target files/announcements: *System Driven Disclosures (SDD)* under SEBI PIT Regulations.
   
2. **BSE (Bombay Stock Exchange) PIT Disclosures**:
   - BSE API for regulatory corporate filings.

## Implementation Steps

1. Scrape NSE corporate PIT disclosure API (requires User-Agent headers simulating official NSE requests).
2. Extract promoter, director, or designated person transaction details (buy/sell direction, quantity, value, ticker).
3. Apply conviction threshold (cluster of promoters, massive acquisition value).
4. Conform to `StrategyBase` contract and return standard `SignalCard`s.
