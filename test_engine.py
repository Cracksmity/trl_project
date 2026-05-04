import pandas as pd
import numpy as np
import os
import time

from core.data_handler import DataHandler
from core.engine import BacktestEngine
from strategies.base import Strategy

class DummyStrategy(Strategy):
    def generate_signals(self, data):
        data['signal'] = 1 # Always long
        return data
        
    def set_parameters(self, params):
        pass

def test_success():
    print("Running test_success...")
    dh = DataHandler()
    filepath = "data/test_success.csv"
    os.makedirs("data", exist_ok=True)
    
    dates = pd.date_range("2022-01-01", periods=1000, freq="1min")
    drand = np.random.randn(1000).cumsum() + 100
    pd.DataFrame({
        'timestamp': dates, 
        'open': drand, 
        'high': drand+1, 
        'low': drand-1, 
        'close': drand, 
        'volume': 1000
    }).to_csv(filepath, index=False)
    
    dh.load_data(filepath)
    engine = BacktestEngine(dh, fee_rate=0.0, stop_loss_pct=0.01)
    engine.set_strategy(DummyStrategy())
    final_balance = engine.run_simulation(dh.data)
    print(f"Success Final Balance: {final_balance}")
    print(f"Trades Count: {len(engine.trade_log)}")

def test_validation_nan():
    print("Running test_validation_nan...")
    dh = DataHandler()
    filepath = "data/test_nan.csv"
    
    dates = pd.date_range("2022-01-01", periods=100, freq="1min")
    df = pd.DataFrame({
        'timestamp': dates, 
        'open': 100.0, 
        'high': 101.0, 
        'low': 99.0, 
        'close': 100.0, 
        'volume': 1000
    })
    df.loc[50, 'close'] = np.nan
    df.to_csv(filepath, index=False)
    
    dh.load_data(filepath)
    if dh.is_ready and len(dh.data) == 99:
        print("PASS: NaN row dropped during OHLCV clean; 99 rows remain.")
    else:
        print(f"FAIL: Expected 99 rows after NaN drop, got {len(dh.data)}")

def test_validation_gap():
    print("Running test_validation_gap...")
    dh = DataHandler()
    filepath = "data/test_gap.csv"
    
    dates = list(pd.date_range("2022-01-01", periods=100, freq="1min"))
    dates.pop(50) # Create gap
    df = pd.DataFrame({
        'timestamp': dates, 
        'open': 100.0, 
        'high': 101.0, 
        'low': 99.0, 
        'close': 100.0, 
        'volume': 1000
    })
    df.to_csv(filepath, index=False)
    
    import warnings
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        dh.load_data(filepath)
        gap_warnings = [x for x in w if "Inconsistent time-series" in str(x.message)]
        if gap_warnings:
            print(f"PASS: Got gap warning as expected: {gap_warnings[0].message}")
        else:
            print("FAIL: Expected a gap warning but none was raised")

def test_performance():
    print("Running test_performance (1M rows)...")
    dh = DataHandler()
    filepath = "data/test_perf.csv"
    
    if not os.path.exists(filepath):
        print("Generating 1M rows...")
        dates = pd.date_range("2022-01-01", periods=1000000, freq="1min")
        df = pd.DataFrame({
            'timestamp': dates, 
            'open': 100.0, 
            'high': 101.0, 
            'low': 99.0, 
            'close': 100.0, 
            'volume': 1000
        })
        df.to_csv(filepath, index=False)
        print("Generated.")
        
    start_time = time.time()
    dh.load_data(filepath)
    load_time = time.time() - start_time
    print(f"Load time: {load_time:.2f}s")
    
    engine = BacktestEngine(dh)
    engine.set_strategy(DummyStrategy())
    start_time = time.time()
    engine.run_simulation(dh.data)
    sim_time = time.time() - start_time
    print(f"Simulation time: {sim_time:.2f}s")

if __name__ == '__main__':
    test_success()
    test_validation_nan()
    test_validation_gap()
    test_performance()
