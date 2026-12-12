# Audit of Brazilian Open-Data Foundations & Portals

To implement a robust, reliable financial disclosure ingestion pipeline for Brazilian politicians (Senators, Federal Deputies, and Senior Executive officials), we audited Open Knowledge Brasil's **Serenata de Amor** (including its shared dependency **serenata-toolbox**) and the template repository **monitoramento-contratos-publicos**.

---

## 1. Serenata de Amor & Serenata-Toolbox Audit

### Data-Access Patterns
- **Senado Federal**: Serenata downloads raw CSV data directly from the Senado transparency sub-domain:
  `http://www.senado.gov.br/transparencia/LAI/verba/{year}.csv`
  - Encoding: Latin-1 (`ISO-8859-1`), semicolons (`;`) as delimiters, with the first line being a header text that must be skipped (`skiprows=1`).
- **Câmara dos Deputados**: Accesses XML and JSON endpoints via the **Dados Abertos** API:
  `https://dadosabertos.camara.leg.br/api/v2/`
- **Authentication**:
  - The federal transparency portals (Senado, Câmara, and CEP) **do not enforce authentication** or API keys for reading public data.
  - They do, however, perform rate-limiting and check requests. Using standard browser-like headers (`User-Agent`) or standard `requests` is sufficient.
  - The portal for Commission of Public Ethics (Comissão de Ética Pública - CEP) publishes annual asset declarations (Declarações de Bens) as PDFs/HTML files under sub-domains of `gov.br/capes` or `gov.br/planalto`.

---

## 2. Monitoramento Contratos Públicos Audit

### Architecture & Pipeline Blueprint
- The contract monitor project focuses on high-availability web scrapers feeding data pipelines.
- **Key Takeaways for our Brazil Pipeline**:
  - **Fail-safe Downloads**: Robust error handling (e.g., retries on HTTP errors, handling of timeouts).
  - **Fuzzy Ticker Mapping**: Mapping messy raw Portuguese entity names to standard ticker codes (equivalent to B3 tickers in Brazil).
  - **Persistent Ingestion**: Standardizing crawled output directly into an relational schema or document store for immediate downstream consumption.

---

## 3. Brazilian Federal Disclosures Portal Mapping

### A. Senado Federal (Senators)
- **Portal**: Transparency page (`https://www6g.senado.leg.br/transparencia/senadores/`)
- **Format**: Dynamic HTML and downloadable PDFs detailing declared assets at candidacy and updated declarations during tenure.

### B. Câmara dos Deputados (Federal Deputies)
- **Portal**: transparency page (`https://www.camara.leg.br/deputados/`) and TSE (Tribunal Superior Eleitoral) candidate portal `divulgacandcontas.tse.jus.br`.
- **Format**: PDF reports of assets declared, grouped under asset types like *ações* (equities), *fundos* (funds), *renda fixa* (fixed income), and *imóveis* (real estate).

### C. Comissão de Ética Pública (CEP)
- **Portal**: CEP portal (`https://www.gov.br/planalto/pt-br/assuntos/comissao-de-etica-publica/declaracoes-de-bens-e-rendas`)
- **Format**: Standard PDF format detailing assets and executive interests.

---

## 4. Extraction Strategy for Brazil

1. **Text Extraction**:
   - Standard PDF text extraction using `pdfplumber` to extract tables for text-based PDFs.
2. **AI & OCR Extraction**:
   - For scanned PDFs, use our existing OpenAI GPT-4o-mini parser + local Tesseract OCR with `lang='por'` to extract fields.
3. **B3 Ticker Mapping**:
   - Use fuzzy matching (`rapidfuzz`) with a static list of B3-listed companies.
   - B3 tickers have the `.SA` suffix for Yahoo Finance backtesting (e.g., `VALE3.SA`, `PETR4.SA`, `ITUB4.SA`).
