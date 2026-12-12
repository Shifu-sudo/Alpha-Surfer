import os
import pickle
import torch
import torch.nn as nn
import torch.nn.functional as F
import numpy as np
import sympy
import scipy.special

def calculate_theta_coefficients(d):
    """Calculates polynomial coefficients for each Beta Wavelet filter using SymPy."""
    thetas = []
    x = sympy.symbols('x')
    for i in range(d+1):
        # Beta density kernel formulation: (x/2)^i * (1 - x/2)^(d-i) / beta(i+1, d+1-i)
        beta_val = scipy.special.beta(i+1, d+1-i)
        f = sympy.poly((x/2) ** i * (1 - x/2) ** (d-i) / beta_val)
        coeff = f.all_coeffs()
        inv_coeff = []
        for j in range(d+1):
            inv_coeff.append(float(coeff[d-j]))
        thetas.append(inv_coeff)
    return thetas

class PolyConvPureTorch(nn.Module):
    """Highly optimized pure PyTorch implementation of reference PolyConv spectral wavelet convolution."""
    def __init__(self, in_feats, out_feats, theta, activation=F.leaky_relu, lin=False, bias=False):
        super(PolyConvPureTorch, self).__init__()
        self._theta = theta
        self._k = len(self._theta)
        self.lin = lin
        if self.lin:
            self.linear = nn.Linear(in_feats, out_feats, bias=bias)
            self.activation = activation

    def forward(self, edge_index, feat):
        """
        Symmetric normalized graph Laplacian message-passing operation:
        agg = D^-1/2 A D^-1/2 X
        L_sym X = X - agg
        """
        N = feat.size(0)
        
        if edge_index.numel() == 0:
            # Empty graph edge list fallback
            return self._theta[0] * feat

        u, v = edge_index[0], edge_index[1]
        
        # Calculate node degrees dynamically
        deg = torch.zeros(N, dtype=feat.dtype, device=feat.device)
        ones = torch.ones(edge_index.size(1), dtype=feat.dtype, device=feat.device)
        deg.scatter_add_(0, u, ones)
        
        # D_invsqrt
        deg_invsqrt = torch.pow(deg.clamp(min=1.0), -0.5).unsqueeze(-1)
        
        def unnLaplacian(x):
            # Scale input by D^-1/2
            x_scaled = x * deg_invsqrt
            
            # Aggregate neighbors (copy from source u and sum at destination v)
            agg = torch.zeros_like(x)
            agg.scatter_add_(0, v.unsqueeze(-1).expand(-1, x.size(1)), x_scaled[u])
            
            # Scale aggregated features by D^-1/2 and subtract from x
            return x - agg * deg_invsqrt

        # Hammond spectral wavelets iteration
        h = self._theta[0] * feat
        feat_temp = feat.clone()
        for k in range(1, self._k):
            feat_temp = unnLaplacian(feat_temp)
            h += self._theta[k] * feat_temp
            
        if self.lin:
            h = self.linear(h)
            h = self.activation(h)
        return h

class BWGNNAutoencoder(nn.Module):
    """BWGNN Spectral Autoencoder model for unsupervised node feature reconstruction."""
    def __init__(self, in_feats, h_feats, d=2):
        super(BWGNNAutoencoder, self).__init__()
        self.thetas = calculate_theta_coefficients(d=d)
        self.convs = nn.ModuleList([
            PolyConvPureTorch(h_feats, h_feats, theta, lin=False) for theta in self.thetas
        ])
        
        # Encoder projection layers
        self.linear_in = nn.Linear(in_feats, h_feats)
        self.linear_mid = nn.Linear(h_feats, h_feats)
        
        # Parallel wavelet filters fusion projection
        self.linear_z = nn.Linear(h_feats * len(self.convs), h_feats)
        
        # Decoder reconstruction layers
        self.decoder_mid = nn.Linear(h_feats, h_feats)
        self.decoder_out = nn.Linear(h_feats, in_feats)
        
        self.act = nn.LeakyReLU()

    def forward(self, edge_index, in_feat):
        # 1. Encode
        h = self.linear_in(in_feat)
        h = self.act(h)
        h = self.linear_mid(h)
        h = self.act(h)
        
        # Apply parallel spectral beta wavelets
        h_filters = []
        for conv in self.convs:
            h0 = conv(edge_index, h)
            h_filters.append(h0)
        h_concat = torch.cat(h_filters, -1)
        
        z = self.linear_z(h_concat)
        z = self.act(z)
        
        # 2. Decode (Reconstruct)
        dec_h = self.decoder_mid(z)
        dec_h = self.act(dec_h)
        reconstructed = self.decoder_out(dec_h)
        return reconstructed

class BWGNNAnomalyScorer:
    """Production Inference Scorer class to load and execute BWGNN anomaly predictions."""
    def __init__(self, model_dir='models', in_feats=6, h_feats=32, d=2):
        self.model_dir = model_dir
        model_path = os.path.join(model_dir, 'bwgnn_model.pth')
        scaler_path = os.path.join(model_dir, 'bwgnn_scaler.pkl')
        
        if not os.path.exists(model_path) or not os.path.exists(scaler_path):
            raise FileNotFoundError("Trained BWGNN model weights or scaler not found. Please run train_bwgnn.py first.")
            
        # Load standardizer scaler
        with open(scaler_path, 'rb') as f:
            self.scaler_metadata = pickle.load(f)
        self.scaler = self.scaler_metadata['scaler']
        self.feature_columns = self.scaler_metadata['feature_columns']
        self.continuous_features = self.scaler_metadata['continuous_features']
        self.min_err = self.scaler_metadata.get('min_err', 0.0)
        self.max_err = self.scaler_metadata.get('max_err', 10.0)
        
        # Load model structure and weights
        self.model = BWGNNAutoencoder(in_feats=in_feats, h_feats=h_feats, d=d)
        self.model.load_state_dict(torch.load(model_path, map_location=torch.device('cpu')))
        self.model.eval()

    def predict(self, trade_node_features, edge_index):
        """
        Runs the autoencoder model and outputs anomaly probability scores (reconstruction error mapped to [0.0, 1.0]).
        - trade_node_features: PyTorch tensor [N, in_feats]
        - edge_index: PyTorch tensor [2, E]
        """
        with torch.no_grad():
            reconstructed = self.model(edge_index, trade_node_features)
            
            # Compute reconstruction MSE per node
            mse = torch.mean((trade_node_features - reconstructed) ** 2, dim=-1)
            
            # Map the raw MSE reconstruction errors to [0.0, 1.0] range using min-max scaling with thresholding
            mse_np = mse.numpy()
            probs = (mse_np - self.min_err) / (self.max_err - self.min_err + 1e-8)
            probs = np.clip(probs, 0.0, 1.0)
            
            return probs.tolist()
