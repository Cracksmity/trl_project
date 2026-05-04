import os
import json
import pandas as pd
import numpy as np

# Suppress PyArrow warning
import warnings
warnings.filterwarnings("ignore")

from core.ingestion import IngestionPipeline
from core.data_handler import DataHandler
from core.engine import BacktestEngine
from core.optimizer import GeneticAlgorithmOptimizer
from core.report_generator import ReportGenerator
from strategies.sample_strategies import SMACrossover, RSIMeanReversion
from db.models import setup_database, Backtest, PerformanceMetrics, Trade
from sqlalchemy.orm import Session
import datetime

def generate_dummy_data(filepath="data/dummy_internal.csv"):
    """Generates dummy data if it doesn't exist."""
    os.makedirs("data", exist_ok=True)
    if not os.path.exists(filepath):
        dates = pd.date_range("2022-01-01", periods=1000, freq="4h")
        drand = np.random.randn(1000).cumsum() + 100
        pd.DataFrame({
            'timestamp': dates, 
            'open': drand, 
            'high': drand + 2, 
            'low': drand - 2, 
            'close': drand + np.random.randn(1000), 
            'volume': 1000 + np.random.randn(1000)*100
        }).to_csv(filepath, index=False)
    return filepath

def run_end_to_end_test():
    print("="*50)
    print("TRL End-to-End System Test")
    print("="*50)

    # 1. Generate and Ingest Data (UC-4)
    print("\n[1] Testing Ingestion Pipeline (UC-4)...")
    csv_path = generate_dummy_data()
    pipeline = IngestionPipeline()
    ingest_result = pipeline.run_pipeline(source_type="LOCAL_CSV", source_uri=csv_path, ticker="TEST_ASSET")
    print(f"Ingestion successful! Loaded {ingest_result['cleaned_rows']} rows. Cache generated: {ingest_result['cache_generated']}")
    print(f"Sanitization: {ingest_result.get('sanitization', {})}")

    # Setup DB
    os.makedirs("data/db", exist_ok=True)
    os.makedirs("data/results", exist_ok=True)
    db_engine = setup_database("sqlite:///data/db/trl_database.db")

    # Load Data using DataHandler
    dh = DataHandler()
    dh.load_data("data/db/cache/TEST_ASSET_latest.parquet")
    train_data, test_data = dh.walk_forward_split(train_ratio=0.7)

    # 2. Simple Backtest with SMA (UC-1)
    print("\n[2] Executing Simple Backtest with SMA Crossover (UC-1)...")
    sma_strategy = SMACrossover(fast_ma=15, slow_ma=40)
    engine_sma = BacktestEngine(data_handler=dh, initial_capital=10000.0, fee_rate=0.001)
    engine_sma.set_strategy(sma_strategy)
    
    final_balance_sma = engine_sma.run_simulation(test_data)
    
    # 3. Generate HTML Report (UC-2)
    print("\n[3] Generating Report Metrics (UC-2)...")
    rg_sma = ReportGenerator(engine_sma.equity_curve, initial_capital=10000.0, trade_log=engine_sma.trade_log)
    metrics_sma = rg_sma.calculate_metrics()
    print("SMA Metrics:", metrics_sma)

    # Save to DB (SMA)
    with Session(db_engine) as session:
        bt_sma = Backtest(run_date=datetime.datetime.utcnow(), initial_capital=10000.0, final_balance=final_balance_sma)
        session.add(bt_sma)
        session.flush()
        
        curve_path_sma = f"data/results/exec_{bt_sma.id}_curve.parquet"
        trade_path_sma = f"data/results/exec_{bt_sma.id}_trades.parquet"
        pd.DataFrame(engine_sma.equity_curve).to_parquet(curve_path_sma, engine='pyarrow')
        pd.DataFrame(engine_sma.trade_log).to_parquet(trade_path_sma, engine='pyarrow')
        
        pm_sma = PerformanceMetrics(
            backtest_id=bt_sma.id,
            sharpe_ratio=metrics_sma.get('Sharpe Ratio', 0),
            max_drawdown=metrics_sma.get('Max Drawdown', 0),
            total_return=metrics_sma.get('Total Return', 0),
            annualized_return=metrics_sma.get('Annualized Return', 0),
            win_rate=metrics_sma.get('Win Rate', 0),
            equity_curve_path=curve_path_sma,
            trade_log_path=trade_path_sma
        )
        session.add(pm_sma)
        session.commit()
        sma_id = bt_sma.id

    # 4. Optimization with GA for RSI Strategy (UC-3)
    print("\n[4] Executing GA Optimization with RSI Mean Reversion (UC-3)...")
    rsi_strategy = RSIMeanReversion()
    engine_rsi = BacktestEngine(data_handler=dh, initial_capital=10000.0, fee_rate=0.001)
    engine_rsi.set_strategy(rsi_strategy)

    ga_opt = GeneticAlgorithmOptimizer(engine_rsi, objective_metric="Sharpe Ratio", iterations=3, early_stopping_rounds=0)
    ga_opt.population_size = 10
    ga_opt.mutation_rate = 0.2
    
    search_space = {
        'rsi_period': range(7, 21, 2),
        'oversold_threshold': range(20, 40, 5),
        'overbought_threshold': range(60, 80, 5)
    }
    ga_opt.set_search_space(search_space)
    
    print("Running GA Optimization (this may take a few seconds)...")
    best_params, best_score = ga_opt.optimize(train_data)
    print(f"Best Parameters Found: {best_params} with Score: {best_score}")
    
    # Run Out of Sample
    print("Running OOS test with optimized parameters...")
    rsi_strategy.set_parameters(best_params)
    final_balance_rsi = engine_rsi.run_simulation(test_data)
    
    rg_rsi = ReportGenerator(engine_rsi.equity_curve, initial_capital=10000.0, trade_log=engine_rsi.trade_log)
    metrics_rsi = rg_rsi.calculate_metrics()
    print("RSI Optimized Metrics:", metrics_rsi)

    # Save to DB (RSI)
    with Session(db_engine) as session:
        bt_rsi = Backtest(run_date=datetime.datetime.utcnow(), initial_capital=10000.0, final_balance=final_balance_rsi)
        session.add(bt_rsi)
        session.flush()
        
        curve_path_rsi = f"data/results/exec_{bt_rsi.id}_curve.parquet"
        trade_path_rsi = f"data/results/exec_{bt_rsi.id}_trades.parquet"
        pd.DataFrame(engine_rsi.equity_curve).to_parquet(curve_path_rsi, engine='pyarrow')
        pd.DataFrame(engine_rsi.trade_log).to_parquet(trade_path_rsi, engine='pyarrow')
        
        pm_rsi = PerformanceMetrics(
            backtest_id=bt_rsi.id,
            sharpe_ratio=metrics_rsi.get('Sharpe Ratio', 0),
            max_drawdown=metrics_rsi.get('Max Drawdown', 0),
            total_return=metrics_rsi.get('Total Return', 0),
            annualized_return=metrics_rsi.get('Annualized Return', 0),
            win_rate=metrics_rsi.get('Win Rate', 0),
            equity_curve_path=curve_path_rsi,
            trade_log_path=trade_path_rsi
        )
        session.add(pm_rsi)
        session.commit()
        rsi_id = bt_rsi.id

    # 5. Delta Comparison Simulation (UC-5)
    print(f"\n[5] Simulating Execution Comparison (UC-5) between Run #{sma_id} (SMA) and Run #{rsi_id} (RSI)...")
    with Session(db_engine) as session:
        executions = session.query(Backtest, PerformanceMetrics).join(PerformanceMetrics).filter(Backtest.id.in_([sma_id, rsi_id])).order_by(Backtest.id.asc()).all()
        base_bt, base_pm = executions[0]
        
        print("\n--- DELTA METRICS ---")
        for bt, pm in executions:
            if bt.id == base_bt.id:
                print(f"Run #{bt.id} (BASELINE): Return {pm.total_return}%, Sharpe {pm.sharpe_ratio}")
            else:
                d_ret = round(pm.total_return - base_pm.total_return, 2)
                d_shp = round(pm.sharpe_ratio - base_pm.sharpe_ratio, 2)
                d_win = round(pm.win_rate - base_pm.win_rate, 2)
                print(f"Run #{bt.id} (COMPARED): Return {pm.total_return}% (Delta {d_ret}%), Sharpe {pm.sharpe_ratio} (Delta {d_shp}), Win Rate {pm.win_rate}% (Delta {d_win}%)")

    print("\n" + "="*50)
    print("End-to-End Test Completed Successfully!")
    print("="*50)

if __name__ == "__main__":
    run_end_to_end_test()
