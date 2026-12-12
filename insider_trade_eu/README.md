# EU Insider Trading Strategy

## Core Data Sources

1. **National Competent Authorities (NCAs)**:
   - Germany: BaFin (Bundesanstalt für Finanzdienstleistungsaufsicht) - Managers' Transactions.
   - France: AMF (Autorité des marchés financiers) - BDIF disclosures.
   - Netherlands: AFM (Autoriteit Financiële Markten) - Registers of insider transactions.

## Implementation Steps

1. Scrape major national registry feeds (BaFin RSS feeds, AMF database API).
2. Standardize data (convert EUR/local currency, map names, tickers, ISINs).
3. Apply conviction threshold (cluster across national borders, transaction scale).
4. Conform to `StrategyBase` contract and return standard `SignalCard`s.
