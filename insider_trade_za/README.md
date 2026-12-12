# South Africa Insider Trading Strategy

## Core Data Sources

1. **JSE (Johannesburg Stock Exchange) SENS (Stock Exchange News Service)**:
   - Official regulatory news alerts for JSE-listed companies.
   - Filter for category "Dealing in Securities by Directors" or "Director Dealings".

## Implementation Steps

1. Scrape JSE SENS portal announcements or parse SENS syndicated feeds.
2. Filter for "Directors' Dealings" announcements.
3. Parse details (director's name, company, trade type, share price, value in ZAR).
4. Conform to `StrategyBase` contract and return standard `SignalCard`s.
