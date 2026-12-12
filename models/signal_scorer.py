import os
import pickle
import sqlite3
import numpy as np
import pandas as pd

class InsiderSignalScorer:
    """
    Inference class to score a single politician trade transaction
    and output a probability score (0.0 to 1.0) of being insider-informed.
    """
    def __init__(self, model_dir='models'):
        self.model_dir = model_dir
        model_path = os.path.join(model_dir, 'insider_xgb.pkl')
        scaler_path = os.path.join(model_dir, 'scaler.pkl')
        
        if not os.path.exists(model_path) or not os.path.exists(scaler_path):
            raise FileNotFoundError("Trained model or scaler not found. Please run train_model.py first.")
            
        with open(model_path, 'rb') as f:
            self.model = pickle.load(f)
            
        with open(scaler_path, 'rb') as f:
            self.scaler_metadata = pickle.load(f)
            
        self.scaler = self.scaler_metadata['scaler']
        self.feature_columns = self.scaler_metadata['feature_columns']
        self.continuous_features = self.scaler_metadata['continuous_features']
        self.pol_averages = self.scaler_metadata['pol_averages']

    def _parse_amount(self, amount_str):
        if not amount_str or pd.isna(amount_str):
            return 15000.0
        s = str(amount_str).replace('$', '').replace(',', '').replace('\n', '').strip()
        if not s:
            return 15000.0
        
        if '-' in s:
            parts = s.split('-')
            try:
                vals = [float(p.strip()) for p in parts if p.strip()]
                if len(vals) == 2:
                    return sum(vals) / 2.0
                elif len(vals) == 1:
                    return vals[0]
            except ValueError:
                pass
        
        if '+' in s:
            s = s.replace('+', '').strip()
            try:
                return float(s) * 1.5
            except ValueError:
                pass
                
        try:
            return float(s)
        except ValueError:
            return 15000.0

    def score_trade(self, trade_dict, db_path='data/insider_trades.db'):
        """
        Takes a trade record as a dictionary and returns an insider score (0.0 to 1.0).
        If contextual features (clustering, previous trades) are not provided in the dictionary,
        they will be dynamically calculated from the SQLite database.
        """
        ticker = str(trade_dict.get('stock_ticker', '')).strip().upper()
        pol_id = trade_dict.get('politician_id')
        tx_date_str = trade_dict.get('transaction_date')
        filing_date_str = trade_dict.get('filing_date')
        
        # 1. log_trade_amount_est
        amt_val = trade_dict.get('amount')
        amt_est = self._parse_amount(amt_val)
        log_trade_amount_est = np.log1p(amt_est)
        
        # 2. committee_overlap
        committee_overlap = int(bool(trade_dict.get('committee_overlap', 0)))
        
        # 3. num_peers_trading_same_stock_30d (contextual query)
        num_peers = trade_dict.get('num_peers_trading_same_stock_30d')
        if num_peers is None:
            num_peers = 0
            if pol_id and tx_date_str and os.path.exists(db_path):
                try:
                    conn = sqlite3.connect(db_path)
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT COUNT(t.id) 
                        FROM trades t
                        JOIN disclosures d ON t.disclosure_id = d.id
                        WHERE t.stock_ticker = ? 
                          AND d.politician_id != ? 
                          AND t.transaction_date >= date(?, '-30 days')
                          AND t.transaction_date <= date(?)
                    """, (ticker, pol_id, tx_date_str, tx_date_str))
                    num_peers = cursor.fetchone()[0]
                    conn.close()
                except Exception:
                    pass
                    
        # 4. days_since_last_trade_by_same_politician (contextual query)
        days_since_last = trade_dict.get('days_since_last_trade_by_same_politician')
        if days_since_last is None:
            days_since_last = 365.0
            if pol_id and tx_date_str and os.path.exists(db_path):
                try:
                    conn = sqlite3.connect(db_path)
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT t.transaction_date 
                        FROM trades t
                        JOIN disclosures d ON t.disclosure_id = d.id
                        WHERE d.politician_id = ?
                          AND t.transaction_date < date(?)
                        ORDER BY t.transaction_date DESC
                        LIMIT 1
                    """, (pol_id, tx_date_str))
                    res = cursor.fetchone()
                    conn.close()
                    if res:
                        days_since_last = float((pd.to_datetime(tx_date_str) - pd.to_datetime(res[0])).days)
                except Exception:
                    pass
                    
        # 5. politician_avg_trade_amount_ratio
        avg_amt = self.pol_averages.get(pol_id, 15000.0)
        politician_avg_trade_amount_ratio = amt_est / avg_amt
        
        # 6. filing_delay
        if filing_date_str and tx_date_str:
            filing_delay = float((pd.to_datetime(filing_date_str) - pd.to_datetime(tx_date_str)).days)
        else:
            filing_delay = 30.0
            
        # Build features DataFrame
        features_df = pd.DataFrame([{
            'log_trade_amount_est': log_trade_amount_est,
            'num_peers_trading_same_stock_30d': num_peers,
            'days_since_last_trade_by_same_politician': days_since_last,
            'politician_avg_trade_amount_ratio': politician_avg_trade_amount_ratio,
            'filing_delay': filing_delay,
            'committee_overlap': committee_overlap
        }])
        
        # Standardize continuous features
        features_df[self.continuous_features] = self.scaler.transform(features_df[self.continuous_features])
        
        # Reorder columns to match feature definition exactly
        features_df = features_df[self.feature_columns]
        
        # Predict probability
        proba = self.model.predict_proba(features_df)[0, 1]
        return float(proba)

    def score_dataframe(self, df):
        """
        Batch-scores a pandas DataFrame using the single model.
        """
        features_df = df.copy()
        
        # Standardize continuous features
        features_df[self.continuous_features] = self.scaler.transform(features_df[self.continuous_features])
        features_df['committee_overlap'] = features_df['committee_overlap'].astype(int)
        
        # Reorder columns to match feature definition exactly
        X = features_df[self.feature_columns]
        
        # Predict probabilities
        probas = self.model.predict_proba(X)[:, 1]
        return probas.tolist()
