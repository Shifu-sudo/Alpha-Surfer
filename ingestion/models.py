from sqlalchemy import Column, Integer, String, Text, Date, ForeignKey, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.ext.declarative import declarative_base

Base = declarative_base()

class Politician(Base):
    __tablename__ = 'politicians'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(255), unique=True, nullable=False, index=True)
    part_of_congress = Column(String(50), nullable=False) # 'House' or 'Senate'
    state = Column(String(50), nullable=True)
    political_party = Column(String(50), nullable=True)
    office = Column(String(255), nullable=True)
    
    # Relationships
    disclosures = relationship("Disclosure", back_populates="politician", cascade="all, delete-orphan")
    committees = relationship("CommitteeMembership", back_populates="politician", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Politician(name='{self.name}', chamber='{self.part_of_congress}')>"


class CommitteeMembership(Base):
    __tablename__ = 'committee_memberships'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    politician_id = Column(Integer, ForeignKey('politicians.id', ondelete='CASCADE'), nullable=False)
    committee_name = Column(String(255), nullable=False)
    committee_id = Column(String(100), nullable=False, index=True)
    chamber = Column(String(50), nullable=False) # 'House' or 'Senate'
    country = Column(String(10), nullable=False, default='US', index=True) # ISO-2 market country code
    
    # Relationships
    politician = relationship("Politician", back_populates="committees")

    def __repr__(self):
        return f"<CommitteeMembership(politician_id={self.politician_id}, committee='{self.committee_name}')>"


class Disclosure(Base):
    __tablename__ = 'disclosures'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    filing_id = Column(String(100), unique=True, nullable=False, index=True) # House DocID or Senate report hash/link
    politician_id = Column(Integer, ForeignKey('politicians.id', ondelete='CASCADE'), nullable=False)
    filing_date = Column(Date, nullable=False, index=True)
    filing_year = Column(Integer, nullable=False)
    filing_type = Column(String(50), nullable=False) # 'P' (PTR) or 'Annual' or 'Amendment'
    pdf_url = Column(String(500), nullable=True)
    raw_text = Column(Text, nullable=True) # Caches extracted PDF characters/OCR blocks
    
    # Relationships
    politician = relationship("Politician", back_populates="disclosures")
    trades = relationship("Trade", back_populates="disclosure", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Disclosure(filing_id='{self.filing_id}', date='{self.filing_date}')>"


class Trade(Base):
    __tablename__ = 'trades'
    
    id = Column(Integer, primary_key=True, autoincrement=True)
    disclosure_id = Column(Integer, ForeignKey('disclosures.id', ondelete='CASCADE'), nullable=False)
    stock_ticker = Column(String(20), nullable=True, index=True) # Standardized (e.g. 'AAPL') or '--' if none
    stock_name = Column(String(255), nullable=False) # Raw description from the disclosure
    purchased_or_sold = Column(String(50), nullable=False) # 'Purchase', 'Sale', 'Sale (partial)', 'Exchange'
    transaction_date = Column(Date, nullable=False, index=True)
    amount = Column(String(100), nullable=True) # Raw amount string (e.g. "$1,001 - $15,000")
    owner = Column(String(50), nullable=True) # 'Self', 'Spouse', 'Joint', 'Child' or empty
    
    # Enrichment Columns
    sector = Column(String(100), nullable=True, index=True) # e.g. 'Defense', 'Healthcare'
    committee_overlap = Column(Boolean, nullable=True, default=False)
    committee_names = Column(Text, nullable=True) # Semi-colon separated list of oversight committees
    country = Column(String(10), nullable=False, default='US', index=True) # ISO-2 market country code
    original_name = Column(String(255), nullable=True) # Raw unmapped issuer name from source document
    
    # Relationships
    disclosure = relationship("Disclosure", back_populates="trades")

    def __repr__(self):
        return f"<Trade(ticker='{self.stock_ticker}', type='{self.purchased_or_sold}', date='{self.transaction_date}')>"
