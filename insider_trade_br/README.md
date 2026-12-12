# Brazil Insider Trading Strategy

## Core Data Sources

1. **CVM (Comissão de Valores Mobiliários) Open Data Portal**:
   - **Endpoint**: `https://dados.cvm.gov.br/dados/CIA_ABERTA/DOC/IPE/DADOS/`
   - **Target filings**: *Informativo Mensal de Negociação de Administradores e Pessoas Ligadas (Art. 11 da Resolução CVM nº 44)*.
   
2. **B3 (Brasil, Bolsa, Balcão) Corporate Disclosures**:
   - Monthly insider buying/selling updates per ticker.

## Implementation Steps

1. Scrape monthly PDF or XML reports from the CVM IPE portal.
2. Parse transactions for directors (Conselho de Administração), executives (Diretoria), and major shareholders.
3. Apply conviction threshold (e.g. cluster transactions, high net worth size, sector alignment).
4. Conform to `StrategyBase` contract and return standard `SignalCard`s.
