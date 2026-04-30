"""
Generador de datasets de prueba para TRL.
Ejecutar: python generate_test_data.py

Genera 4 CSVs con distintos escenarios de mercado para
validar diferentes aspectos del sistema.
"""
import pandas as pd
import numpy as np
import os

os.makedirs("data/test_datasets", exist_ok=True)

# ============================================================
# 1. MERCADO ALCISTA (Bull Market) — ~2 años de datos 4h
#    Escenario: Tendencia ascendente con pullbacks
#    Ideal para: Probar estrategias de momentum/trend-following
# ============================================================
print("Generando: bull_market_btc.csv ...")
np.random.seed(42)
n = 4000  # ~2 años de velas 4h
dates = pd.date_range("2023-01-01", periods=n, freq="4h")

# Tendencia alcista con drift positivo
returns = np.random.normal(0.0003, 0.015, n)  # drift positivo
price = 25000 * np.exp(np.cumsum(returns))     # precio base estilo BTC

noise = np.random.randn(n) * 0.5
close = price + noise * price * 0.002
open_ = np.roll(close, 1); open_[0] = close[0]
high = np.maximum(open_, close) + np.abs(np.random.randn(n)) * price * 0.005
low = np.minimum(open_, close) - np.abs(np.random.randn(n)) * price * 0.005
volume = np.random.uniform(500, 5000, n)

pd.DataFrame({
    'timestamp': dates, 'open': open_.round(2), 'high': high.round(2),
    'low': low.round(2), 'close': close.round(2), 'volume': volume.round(0)
}).to_csv("data/test_datasets/bull_market_btc.csv", index=False)
print(f"  -> {n} velas, precio inicial ~$25,000, final ~${close[-1]:,.0f}")

# ============================================================
# 2. MERCADO BAJISTA (Bear Market) — ~1 año de datos 1h
#    Escenario: Caída sostenida con rebotes cortos
#    Ideal para: Probar que SL/TP funcionen, estrategias short
# ============================================================
print("Generando: bear_market_eth.csv ...")
np.random.seed(123)
n = 6000  # ~8 meses de velas 1h
dates = pd.date_range("2024-01-01", periods=n, freq="1h")

returns = np.random.normal(-0.0002, 0.012, n)  # drift negativo
price = 3500 * np.exp(np.cumsum(returns))

noise = np.random.randn(n) * 0.3
close = price + noise * price * 0.001
open_ = np.roll(close, 1); open_[0] = close[0]
high = np.maximum(open_, close) + np.abs(np.random.randn(n)) * price * 0.003
low = np.minimum(open_, close) - np.abs(np.random.randn(n)) * price * 0.003
volume = np.random.uniform(100, 3000, n)

pd.DataFrame({
    'timestamp': dates, 'open': open_.round(2), 'high': high.round(2),
    'low': low.round(2), 'close': close.round(2), 'volume': volume.round(0)
}).to_csv("data/test_datasets/bear_market_eth.csv", index=False)
print(f"  -> {n} velas, precio inicial ~$3,500, final ~${close[-1]:,.0f}")

# ============================================================
# 3. MERCADO LATERAL (Sideways/Range) — ~6 meses de datos 15min
#    Escenario: Precio oscila en un rango definido
#    Ideal para: Probar mean reversion (RSI), detectar falsos breakouts
# ============================================================
print("Generando: sideways_market_aapl.csv ...")
np.random.seed(456)
n = 8000  # ~83 días de velas 15min
dates = pd.date_range("2024-06-01", periods=n, freq="15min")

# Sinusoidal + ruido (simula rango lateral)
t = np.linspace(0, 20 * np.pi, n)
base = 180 + 15 * np.sin(t) + np.random.randn(n) * 2  # oscila entre ~165-195

close = base
open_ = np.roll(close, 1); open_[0] = close[0]
high = np.maximum(open_, close) + np.abs(np.random.randn(n)) * 0.8
low = np.minimum(open_, close) - np.abs(np.random.randn(n)) * 0.8
volume = np.random.uniform(1000, 10000, n)

pd.DataFrame({
    'timestamp': dates, 'open': open_.round(2), 'high': high.round(2),
    'low': low.round(2), 'close': close.round(2), 'volume': volume.round(0)
}).to_csv("data/test_datasets/sideways_market_aapl.csv", index=False)
print(f"  -> {n} velas, precio oscila ~$165-$195")

# ============================================================
# 4. ALTA VOLATILIDAD (Crypto-style) — ~3 meses de datos 1h
#    Escenario: Movimientos explosivos, crashes y pumps
#    Ideal para: Stress test del engine, probar Stop-Loss
# ============================================================
print("Generando: volatile_crypto_sol.csv ...")
np.random.seed(789)
n = 2000  # ~83 días de velas 1h
dates = pd.date_range("2025-01-01", periods=n, freq="1h")

returns = np.random.normal(0, 0.025, n)  # Alta volatilidad
# Insertar eventos extremos (crashes y pumps)
crash_indices = np.random.choice(n, 10, replace=False)
pump_indices = np.random.choice(n, 8, replace=False)
returns[crash_indices] = np.random.uniform(-0.12, -0.06, 10)  # crashes de -6% a -12%
returns[pump_indices] = np.random.uniform(0.05, 0.15, 8)       # pumps de +5% a +15%

price = 150 * np.exp(np.cumsum(returns))

close = price + np.random.randn(n) * price * 0.002
open_ = np.roll(close, 1); open_[0] = close[0]
high = np.maximum(open_, close) + np.abs(np.random.randn(n)) * price * 0.008
low = np.minimum(open_, close) - np.abs(np.random.randn(n)) * price * 0.008
volume = np.random.uniform(2000, 50000, n)

pd.DataFrame({
    'timestamp': dates, 'open': open_.round(2), 'high': high.round(2),
    'low': low.round(2), 'close': close.round(2), 'volume': volume.round(0)
}).to_csv("data/test_datasets/volatile_crypto_sol.csv", index=False)
print(f"  -> {n} velas, precio inicial ~$150, {len(crash_indices)} crashes, {len(pump_indices)} pumps")

print(f"\nTodos los datasets generados en: data/test_datasets/")
print("\nArchivos disponibles:")
for f in os.listdir("data/test_datasets"):
    size = os.path.getsize(f"data/test_datasets/{f}")
    print(f"  {f} ({size/1024:.0f} KB)")
