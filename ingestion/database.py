import sys
from pathlib import Path
from datetime import date
from sqlalchemy import create_engine, and_
from sqlalchemy.orm import sessionmaker

# Setup path fallback for execution environments
try:
    from config import DATABASE_URL
except ImportError:
    sys.path.append(str(Path(__file__).resolve().parent.parent))
    from config import DATABASE_URL

from ingestion.models import Base, Politician, Disclosure, Trade

# Initialize engine and session pool
engine = create_engine(DATABASE_URL, echo=False)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

def init_db():
    """Create all SQLite tables if they do not exist."""
    Base.metadata.create_all(bind=engine)
    print("[*] Database tables initialized successfully in SQLite.")

def get_db_session():
    """Return a new database session."""
    return SessionLocal()

def upsert_politician(session, name: str, part_of_congress: str, state: str = None, 
                      political_party: str = None, office: str = None) -> Politician:
    """Inserts or updates a Politician record, avoiding duplicates."""
    pol = session.query(Politician).filter(Politician.name == name).first()
    if pol:
        # Update metadata if provided
        if part_of_congress:
            pol.part_of_congress = part_of_congress
        if state:
            pol.state = state
        if political_party:
            pol.political_party = political_party
        if office:
            pol.office = office
    else:
        pol = Politician(
            name=name,
            part_of_congress=part_of_congress,
            state=state,
            political_party=political_party,
            office=office
        )
        session.add(pol)
    session.commit()
    return pol

def upsert_disclosure(session, filing_id: str, politician_id: int, filing_date: date, 
                      filing_year: int, filing_type: str, pdf_url: str, raw_text: str = None) -> Disclosure:
    """Inserts or updates a Disclosure record, avoiding duplicates."""
    disc = session.query(Disclosure).filter(Disclosure.filing_id == filing_id).first()
    if disc:
        if raw_text:
            disc.raw_text = raw_text
        if pdf_url:
            disc.pdf_url = pdf_url
    else:
        disc = Disclosure(
            filing_id=filing_id,
            politician_id=politician_id,
            filing_date=filing_date,
            filing_year=filing_year,
            filing_type=filing_type,
            pdf_url=pdf_url,
            raw_text=raw_text
        )
        session.add(disc)
    session.commit()
    return disc

def upsert_trade(session, disclosure_id: int, stock_ticker: str, stock_name: str, 
                 purchased_or_sold: str, transaction_date: date, amount: str, owner: str = None) -> Trade:
    """Inserts or updates a Trade record, avoiding duplicate transactions in a single report."""
    # A trade is considered a duplicate if it matches the same disclosure, stock ticker, transaction type, date, and amount
    trade = session.query(Trade).filter(
        and_(
            Trade.disclosure_id == disclosure_id,
            Trade.stock_ticker == stock_ticker,
            Trade.purchased_or_sold == purchased_or_sold,
            Trade.transaction_date == transaction_date,
            Trade.amount == amount
        )
    ).first()
    
    if not trade:
        trade = Trade(
            disclosure_id=disclosure_id,
            stock_ticker=stock_ticker,
            stock_name=stock_name,
            purchased_or_sold=purchased_or_sold,
            transaction_date=transaction_date,
            amount=amount,
            owner=owner
        )
        session.add(trade)
        session.commit()
    return trade

def get_latest_trades(session, limit: int = 100) -> list[Trade]:
    """Retrieve the latest registered trades, ordered by transaction date descending."""
    return session.query(Trade).order_by(Trade.transaction_date.desc()).limit(limit).all()

def query_trades(session, politician_name: str = None, ticker: str = None, 
                 start_date: date = None, end_date: date = None) -> list[Trade]:
    """Query and filter trades based on multiple dimensions."""
    q = session.query(Trade).join(Disclosure).join(Politician)
    
    if politician_name:
        q = q.filter(Politician.name.like(f"%{politician_name}%"))
    if ticker:
        q = q.filter(Trade.stock_ticker == ticker.upper())
    if start_date:
        q = q.filter(Trade.transaction_date >= start_date)
    if end_date:
        q = q.filter(Trade.transaction_date <= end_date)
        
    return q.order_by(Trade.transaction_date.desc()).all()
