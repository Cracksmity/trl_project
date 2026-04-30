import os
import re
import csv
import json
import logging
import datetime
from pathlib import Path
from io import StringIO
from typing import List, Tuple

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, JSONResponse
from pydantic import BaseModel
import pandas as pd
import numpy as np


def _sanitize_for_json(obj):
    """Recursively convert numpy/pandas types to native Python types for JSON serialization."""
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_sanitize_for_json(item) for item in obj]
    elif isinstance(obj, (np.integer,)):
        return int(obj)
    elif isinstance(obj, (np.floating,)):
        return float(obj)
    elif isinstance(obj, np.ndarray):
        return obj.tolist()
    elif isinstance(obj, (pd.Timestamp, np.datetime64)):
        return str(obj)
    elif isinstance(obj, np.bool_):
        return bool(obj)
    elif pd.isna(obj) if isinstance(obj, float) else False:
        return None
    return obj


def _downsample_equity_curve(equity_curve: list, trade_log: list, max_points: int = 2500) -> list:
    """
    Limits JSON payload size for large CSV backtests. Keeps a uniform sample plus
    every bar where a trade occurred so dashboard markers still align.
    """
    if not equity_curve or len(equity_curve) <= max_points:
        return equity_curve
    trade_ts = {t.get("timestamp") for t in trade_log}
    n = len(equity_curve)
    keep = {int(i) for i in np.linspace(0, n - 1, max_points, dtype=int)}
    for i, pt in enumerate(equity_curve):
        if pt.get("timestamp") in trade_ts:
            keep.add(i)
    keep = sorted(keep)
    while len(keep) > max(max_points, 5000):
        keep = keep[::2]
    return [equity_curve[i] for i in keep]


def _trim_trade_log_for_api(trade_log: list, max_trades: int = 8000) -> list:
    if len(trade_log) <= max_trades:
        return trade_log
    head = max_trades // 2
    tail = max_trades - head
    return trade_log[:head] + trade_log[-tail:]


def _pyarrow_available() -> bool:
    try:
        import pyarrow  # noqa: F401
        return True
    except ImportError:
        return False


def _persist_exec_series(equity_curve: list, trade_log: list, exec_id: int) -> Tuple[str, str]:
    """
    Store per-execution equity and trades. Prefer Parquet + pyarrow; if pyarrow is
    missing, fall back to CSV so backtests still complete.
    """
    os.makedirs("data/results", exist_ok=True)
    base = os.path.join("data/results", f"exec_{exec_id}")
    curve_df = pd.DataFrame(equity_curve)
    trade_df = pd.DataFrame(trade_log)
    if _pyarrow_available():
        curve_path = f"{base}_curve.parquet"
        trade_path = f"{base}_trades.parquet"
        curve_df.to_parquet(curve_path, engine="pyarrow")
        trade_df.to_parquet(trade_path, engine="pyarrow")
        return curve_path, trade_path
    curve_path = f"{base}_curve.csv"
    trade_path = f"{base}_trades.csv"
    curve_df.to_csv(curve_path, index=False)
    trade_df.to_csv(trade_path, index=False)
    logger.warning(
        "pyarrow not installed; saved exec %s series as CSV. Install pyarrow for Parquet: pip install pyarrow",
        exec_id,
    )
    return curve_path, trade_path


def _load_exec_series(path: str) -> pd.DataFrame:
    if not path or not os.path.exists(path):
        return pd.DataFrame()
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        return pd.read_csv(path)
    return pd.read_parquet(path)


def _strategy_display_name(raw_name: str) -> str:
    if not raw_name:
        return "UserStrategy"
    name = str(raw_name).replace("_", " ").strip()
    if name.endswith("Strategy") and len(name) > len("Strategy"):
        name = name[:-8]
    return name.strip() or "UserStrategy"


from core.data_handler import DataHandler
from core.ingestion import IngestionPipeline
from core.engine import BacktestEngine
from core.optimizer import RandomSearchOptimizer, GridSearchOptimizer, GeneticAlgorithmOptimizer
from core.report_generator import ReportGenerator
from strategies.base import Strategy
from strategies.predefined_strategies import get_predefined_strategy_templates
from db.models import setup_database, Backtest, Trade, PerformanceMetrics
from sqlalchemy.orm import Session

logger = logging.getLogger("trl")


def _format_data_timestamp_error(error: Exception) -> str:
    msg = str(error)
    lowered = msg.lower()
    timestamp_markers = (
        "timestamp",
        "out of bounds nanosecond timestamp",
        "datetime",
    )
    if any(marker in lowered for marker in timestamp_markers):
        return (
            "Timestamp format error in uploaded data. Use a valid datetime column or epoch timestamps "
            "in seconds/milliseconds/microseconds/nanoseconds (Binance CSVs usually use 13-digit milliseconds)."
        )
    return msg


def _infer_ticker_from_filename(filename: str) -> str:
    stem = Path(filename).stem
    match = re.match(r"^([A-Za-z0-9_]+?)(?:-|$)", stem)
    if not match:
        return "UNKNOWN"
    return match.group(1).upper()

# --- Pydantic Models ---
class CompareRequest(BaseModel):
    execution_ids: List[int]

# --- Module-level DB setup (H2: avoid recreating engine per request) ---
os.makedirs("data/db", exist_ok=True)
os.makedirs("data/results", exist_ok=True)
DB_URL = "sqlite:///data/db/trl_database.db"
db_engine = setup_database(DB_URL)

# --- Security: Strategy code validation (C1) ---
_BLOCKED_IMPORTS = {
    'os', 'sys', 'subprocess', 'shutil', 'socket', 'http', 'urllib',
    'pathlib', 'glob', 'ctypes', 'importlib', 'builtins', 'code',
    'compile', 'eval', 'exec', 'pickle', 'shelve', 'signal',
    'multiprocessing', 'threading', 'webbrowser', 'tempfile',
}
_BLOCKED_FUNCTIONS = {'open', 'exec', 'eval', 'compile', '__import__', 'getattr', 'setattr', 'delattr', 'globals', 'locals'}

def _validate_strategy_code(code: str):
    """Validates user-submitted strategy code for dangerous operations."""
    # Check for blocked imports
    import_pattern = re.compile(r'(?:^|\s)(?:import|from)\s+(\w+)', re.MULTILINE)
    found_imports = import_pattern.findall(code)
    for imp in found_imports:
        if imp in _BLOCKED_IMPORTS:
            raise ValueError(f"Security Error: Import '{imp}' is not allowed in strategy code.")
    
    # Check for blocked function calls
    for func in _BLOCKED_FUNCTIONS:
        pattern = re.compile(rf'(?<!\w){re.escape(func)}\s*\(')
        if pattern.search(code):
            raise ValueError(f"Security Error: Function '{func}()' is not allowed in strategy code.")

app = FastAPI(title="Trading Research Lab API")

# Allow CORS for Vite frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # Since it's a local tool
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/status")
def status():
    return {"status": "TRL Engine is Online"}


@app.get("/api/strategy-templates")
def strategy_templates():
    return JSONResponse(content={"templates": get_predefined_strategy_templates()})

@app.post("/api/backtest")
async def run_backtest(
    strategy_code: str = Form(""),
    train_ratio: float = Form(0.75),
    mode: str = Form("OPTIMIZE"),
    initial_capital: float = Form(10000.0),
    short_window: int = Form(50),
    long_window: int = Form(200),
    opt_short_min: int = Form(10),
    opt_short_max: int = Form(100),
    opt_long_min: int = Form(100),
    opt_long_max: int = Form(300),
    fee_rate: float = Form(0.001),
    commission_rate: float = Form(0.001),
    slippage_pct: float = Form(0.0005),
    stop_loss_pct: float = Form(0.0),
    take_profit_pct: float = Form(0.0),
    hard_stop_loss_pct: float = Form(0.03),
    position_size_fraction: float = Form(0.2),
    use_regime_filter: bool = Form(True),
    optimization_algo: str = Form("RANDOM"),
    objective_metric: str = Form("Total Return"),
    opt_iterations: int = Form(50),
    early_stopping_rounds: int = Form(0),
    ga_population_size: int = Form(20),
    ga_mutation_rate: float = Form(0.1),
    ticker: str = Form("BTCUSDT"),
    start_date: str = Form(""),
    end_date: str = Form(""),
    file: UploadFile = File(None)
):
    try:
        # 1. Data Handler
        dh = DataHandler()
        
        
        filepath = "data/dummy_internal.csv"
        os.makedirs("data", exist_ok=True)

        if file is not None and file.filename:
            file.file.seek(0)
            raw_df = pd.read_csv(file.file)
            raw_df.columns = [str(c).replace("\ufeff", "").strip() for c in raw_df.columns]
            original_name = os.path.basename(file.filename)
            filepath = os.path.join("data", original_name)

            # Kaggle-compatible datetime normalization: "Open time" -> datetime index -> timestamp.
            if "Open time" in raw_df.columns or "open_time" in raw_df.columns:
                src_col = "Open time" if "Open time" in raw_df.columns else "open_time"
                dt_series = pd.to_datetime(raw_df[src_col], errors="coerce", utc=True).dt.floor("s")
                raw_df["datetime"] = dt_series
                raw_df = raw_df.drop(columns=[src_col])
                raw_df = raw_df.set_index("datetime", drop=False)
                if "timestamp" not in raw_df.columns:
                    raw_df["timestamp"] = raw_df["datetime"]

            dh.load_dataframe(raw_df, source_name=original_name, ticker=ticker)
        else:
            # Check if optimized cache exists from IngestionPipeline
            cache_path = "data/db/cache/UNKNOWN_latest.parquet"
            if os.path.exists(cache_path):
                filepath = cache_path
            else:
                # Fallback Dummy Data logic (M2: more realistic OHLC)
                dates = pd.date_range("2022-01-01", periods=1000, freq="4h")
                base = np.random.randn(1000).cumsum() + 100
                close = base + np.random.randn(1000) * 0.5
                high = np.maximum(base, close) + np.abs(np.random.randn(1000))
                low = np.minimum(base, close) - np.abs(np.random.randn(1000))
                pd.DataFrame({
                    'timestamp': dates, 
                    'open': base, 
                    'high': high, 
                    'low': low, 
                    'close': close, 
                    'volume': 1000 + np.random.randn(1000) * 100
                }).to_csv(filepath, index=False)
            dh.load_data(filepath)
        filtered_rows = len(dh.data)
        if start_date or end_date:
            # Avoid pandas ambiguity when 'timestamp' exists both as index name and column.
            data_slice = dh.data.reset_index(drop=True).copy()
            start_ts = None
            end_ts = None
            if start_date:
                start_ts = pd.to_datetime(start_date, utc=True)
                data_slice = data_slice[data_slice['timestamp'] >= start_ts]
            if end_date:
                end_ts = pd.to_datetime(end_date, utc=True) + pd.Timedelta(days=1) - pd.Timedelta(microseconds=1)
                data_slice = data_slice[data_slice['timestamp'] <= end_ts]
            if start_ts is not None and end_ts is not None and start_ts > end_ts:
                raise ValueError("Invalid date range: start_date must be earlier than or equal to end_date.")
            filtered_rows = len(data_slice)
            logger.info(
                "[Backtest] Date filter applied start=%s end=%s rows_after=%s",
                start_date or "NONE",
                end_date or "NONE",
                filtered_rows,
            )
            print(f"Velas a procesar: {filtered_rows}")
            if filtered_rows == 0:
                raise ValueError("No data found in selected date range.")
            min_required_bars = max(int(long_window), 50)
            if filtered_rows < min_required_bars:
                raise ValueError(
                    f"Rango de fechas demasiado corto: {filtered_rows} velas disponibles, "
                    f"se requieren al menos {min_required_bars} para los indicadores."
                )
            dh.data = data_slice.sort_values('timestamp').reset_index(drop=True).set_index('timestamp', drop=False)
            dh.cleaned_rows = len(dh.data)
            dh.total_raw_rows = len(dh.data)

        logger.info(
            "[Backtest] Loaded dataset rows=%s ticker=%s path=%s",
            len(dh.data),
            dh.data['ticker'].iloc[0] if 'ticker' in dh.data.columns and not dh.data.empty else "UNKNOWN",
            filepath,
        )
        if not dh.data.empty:
            logger.info(
                "[Backtest] Dataset diagnostics dtypes=%s nans=%s time_range=(%s -> %s)",
                {c: str(dh.data[c].dtype) for c in ['open', 'high', 'low', 'close', 'volume', 'timestamp'] if c in dh.data.columns},
                {c: int(dh.data[c].isna().sum()) for c in ['open', 'high', 'low', 'close', 'volume', 'timestamp'] if c in dh.data.columns},
                str(dh.data['timestamp'].iloc[0]),
                str(dh.data['timestamp'].iloc[-1]),
            )
        mode_normalized = (mode or "").strip().upper()
        is_simple_mode = mode_normalized in {"SIMPLE", "SIMPLE BACKTEST"}
        is_optimize_mode = mode_normalized in {
            "OPTIMIZE",
            "HYPER-OPTIMIZATION + BACKTEST",
            "HYPER-OPTIMIZATION+BACKTEST",
        }
        if not is_simple_mode and not is_optimize_mode:
            raise ValueError(f"Unsupported execution mode: {mode}")
        
        # 2. Compile user Strategy (with security validation)
        if not strategy_code:
            raise ValueError("No strategy code provided.")
        
        _validate_strategy_code(strategy_code)
            
        exec_locals = {}
        exec_globals = {'Strategy': Strategy, 'pd': pd, 'np': np}
        
        exec(strategy_code, exec_globals, exec_locals)
        StrategyClass = None
        for name, obj in exec_locals.items():
            if isinstance(obj, type) and issubclass(obj, Strategy) and obj is not Strategy:
                StrategyClass = obj
                break
                
        if not StrategyClass:
            raise ValueError("Invalid Code: No Strategy class found inheriting from core Strategy.")
            
        strategy_instance = StrategyClass()
        if hasattr(strategy_instance, 'short_window'):
            strategy_instance.short_window = short_window
        if hasattr(strategy_instance, 'long_window'):
            strategy_instance.long_window = long_window

        # 3. Engine setup
        engine = BacktestEngine(
            data_handler=dh, 
            initial_capital=initial_capital,
            fee_rate=fee_rate,
            commission_rate=commission_rate,
            slippage_pct=slippage_pct,
            stop_loss_pct=stop_loss_pct,
            take_profit_pct=take_profit_pct,
            hard_stop_loss_pct=hard_stop_loss_pct,
            position_size_fraction=position_size_fraction,
            use_regime_filter=use_regime_filter,
        )
        engine.set_strategy(strategy_instance)
        
        # 4. Optimization
        best_params_found = None
        if is_optimize_mode:
            train_data, test_data = dh.walk_forward_split(train_ratio)
            if optimization_algo == "GRID":
                opt = GridSearchOptimizer(engine, objective_metric=objective_metric, iterations=opt_iterations, early_stopping_rounds=early_stopping_rounds)
            elif optimization_algo == "GA":
                opt = GeneticAlgorithmOptimizer(engine, objective_metric=objective_metric, iterations=opt_iterations, early_stopping_rounds=early_stopping_rounds)
                opt.population_size = ga_population_size
                opt.mutation_rate = ga_mutation_rate
            else:
                opt = RandomSearchOptimizer(engine, objective_metric=objective_metric, iterations=opt_iterations, early_stopping_rounds=early_stopping_rounds)
                
            if hasattr(strategy_instance, 'rsi_period'):
                # MomentumV2Strategy: explicit RSI search space for random/grid/GA optimizers.
                space = {'rsi_period': range(5, 31)}
            else:
                space = {
                    'short_window': range(opt_short_min, opt_short_max, 10),
                    'long_window': range(opt_long_min, opt_long_max, 20)
                }
            opt.set_search_space(space)
            best_params, best_score = opt.optimize(train_data)
            best_params_found = best_params
            if best_params:
                strategy_instance.set_parameters(best_params)
            backtest_data = test_data
            mode_label = "Hyper-optimization + Backtest"
        else:
            # Simple Backtest consumes the full filtered dataset (no walk-forward split).
            backtest_data = dh.data.copy()
            mode_label = "Simple Backtest"

        print(f"Modo de ejecución: {mode_label}, Filas a procesar: {len(backtest_data)}")
        logger.info("[Backtest] Execution mode=%s rows_to_process=%s", mode_label, len(backtest_data))
            
        # 5. Out of Sample Run
        final_balance = engine.run_simulation(backtest_data)
        
        # 6. Metrics & Reporting
        rg = ReportGenerator(engine.equity_curve, initial_capital=initial_capital, trade_log=engine.trade_log)
        metrics = rg.calculate_metrics()
        
        # Save results to DB (FR-1.3)
        with Session(db_engine) as session:
            bt = Backtest(
                run_date=datetime.datetime.utcnow(),
                strategy_name=StrategyClass.__name__,
                initial_capital=initial_capital,
                final_balance=final_balance
            )
            session.add(bt)
            session.flush() # To get bt.id
            
            curve_path, trade_path = _persist_exec_series(engine.equity_curve, engine.trade_log, bt.id)
            
            pm = PerformanceMetrics(
                backtest_id=bt.id,
                sharpe_ratio=metrics.get('Sharpe Ratio', 0),
                max_drawdown=metrics.get('Max Drawdown', 0),
                total_return=metrics.get('Total Return', 0),
                annualized_return=metrics.get('Annualized Return', 0),
                win_rate=metrics.get('Win Rate', 0),
                equity_curve_path=curve_path,
                trade_log_path=trade_path
            )
            session.add(pm)
            
            for t in engine.trade_log:
                db_trade = Trade(
                    backtest_id=bt.id,
                    trade_type=t['action'],
                    exit_time=pd.Timestamp(t['timestamp']).to_pydatetime(),
                    exit_price=t['price'],
                    pnl=t['pnl']
                )
                session.add(db_trade)
                
            session.commit()
            bt_id = bt.id
        
        eq_api = _downsample_equity_curve(engine.equity_curve, engine.trade_log)
        trades_api = _trim_trade_log_for_api(engine.trade_log)

        response_data = _sanitize_for_json({
            "success": True,
            "metrics": metrics,
            "monthly_returns": rg.monthly_returns,
            "equity_curve": eq_api,
            "trade_log": trades_api,
            "best_params": best_params_found,
            "backtest_id": bt_id,
            "series_truncated": len(eq_api) < len(engine.equity_curve),
        })
        return JSONResponse(content=response_data)
        
    except ValueError as e:
        # Validation / user errors → 400-level via response body
        logger.warning(f"Backtest validation error: {e}")
        return JSONResponse(content={"success": False, "error": _format_data_timestamp_error(e)})
    except Exception as e:
        # Unexpected server errors → log full traceback
        logger.exception(f"Backtest engine error: {e}")
        return JSONResponse(content={"success": False, "error": f"Internal error: {str(e)}"})

@app.get("/api/analytics")
def get_analytics():
    with Session(db_engine) as session:
        rows = (
            session.query(Backtest, PerformanceMetrics)
            .join(PerformanceMetrics, Backtest.id == PerformanceMetrics.backtest_id)
            .order_by(Backtest.run_date.asc())
            .all()
        )
        trade_rows = session.query(Trade.backtest_id).all()
    trade_counts = {}
    for (bt_id,) in trade_rows:
        trade_counts[bt_id] = trade_counts.get(bt_id, 0) + 1

    if not rows:
        return JSONResponse(
            content={
                "scatter": [],
                "correlation": [],
                "monte_carlo": [],
                "portfolio_strategies": [],
            }
        )

    grouped = {}
    for bt, pm in rows:
        key = _strategy_display_name(bt.strategy_name or "UserStrategy")
        bucket = grouped.setdefault(
            key,
            {
                "returns": [],
                "drawdowns": [],
                "sharpes": [],
                "trade_count": 0,
                "latest_curve_path": None,
                "latest_run_date": datetime.datetime.min,
            },
        )
        bucket["returns"].append(pm.annualized_return or 0.0)
        bucket["drawdowns"].append(abs(pm.max_drawdown or 0.0))
        bucket["sharpes"].append(pm.sharpe_ratio or 0.0)
        bucket["trade_count"] += trade_counts.get(bt.id, 0)
        if bt.run_date and bt.run_date >= bucket["latest_run_date"]:
            bucket["latest_run_date"] = bt.run_date
            bucket["latest_curve_path"] = pm.equity_curve_path

    strategies = sorted(grouped.keys())

    scatter_data = []
    for idx, name in enumerate(strategies):
        g = grouped[name]
        scatter_data.append(
            {
                "name": name,
                "risk": round(float(np.mean(g["drawdowns"])) if g["drawdowns"] else 0.0, 2),
                "return": round(float(np.mean(g["returns"])) if g["returns"] else 0.0, 2),
                "sharpe": round(float(np.mean(g["sharpes"])) if g["sharpes"] else 0.0, 2),
                "trades": int(g["trade_count"]),
                "active": idx < 3,
            }
        )

    # Build return series per strategy from latest available curve.
    aligned_returns = {}
    for name in strategies:
        curve_path = grouped[name]["latest_curve_path"]
        df = _load_exec_series(curve_path)
        if df.empty or "timestamp" not in df.columns or "equity" not in df.columns:
            continue
        df = df[["timestamp", "equity"]].copy()
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
        df.dropna(subset=["timestamp", "equity"], inplace=True)
        if df.empty:
            continue
        df.sort_values("timestamp", inplace=True)
        df["ret"] = df["equity"].pct_change()
        aligned_returns[name] = df.set_index("timestamp")["ret"].dropna()

    corr_matrix = []
    if len(aligned_returns) >= 2:
        merged = pd.DataFrame(aligned_returns).dropna(how="all")
        corr = merged.corr().fillna(0.0)
        for x in strategies:
            for y in strategies:
                val = 1.0 if x == y else float(corr.get(x, pd.Series()).get(y, 0.0))
                corr_matrix.append({"x": x, "y": y, "value": round(val, 2)})
    else:
        for x in strategies:
            for y in strategies:
                corr_matrix.append({"x": x, "y": y, "value": 1.0 if x == y else 0.0})

    # Monte Carlo from latest strategy curve returns (fallback to small random walk).
    mc_paths = [{"step": step} for step in range(100)]
    rng = np.random.RandomState(42)
    source_returns = None
    if aligned_returns:
        longest_name = max(aligned_returns.keys(), key=lambda n: len(aligned_returns[n]))
        source_returns = aligned_returns[longest_name].values
    for path_id in range(20):
        equity = 10000.0
        for step in range(100):
            if source_returns is not None and len(source_returns) > 0:
                sampled_ret = float(rng.choice(source_returns))
            else:
                sampled_ret = float(rng.normal(0.0005, 0.01))
            equity *= (1 + sampled_ret)
            mc_paths[step][f"path_{path_id}"] = equity

    return JSONResponse(
        content=_sanitize_for_json(
            {
                "scatter": scatter_data,
                "correlation": corr_matrix,
                "monte_carlo": mc_paths,
                "portfolio_strategies": strategies,
            }
        )
    )

@app.get("/api/export/{backtest_id}")
def export_report(backtest_id: int):
    with Session(db_engine) as session:
        bt = session.query(Backtest).filter(Backtest.id == backtest_id).first()
        if not bt:
            raise HTTPException(status_code=404, detail="Backtest not found")
            
        pm = session.query(PerformanceMetrics).filter(PerformanceMetrics.backtest_id == backtest_id).first()
        trades = session.query(Trade).filter(Trade.backtest_id == backtest_id).all()
        
        metrics_html = f"""
            <li><strong>Total Return:</strong> {pm.total_return}%</li>
            <li><strong>Sharpe Ratio:</strong> {pm.sharpe_ratio}</li>
            <li><strong>Max Drawdown:</strong> {pm.max_drawdown}%</li>
            <li><strong>Win Rate:</strong> {pm.win_rate}%</li>
        """
        trades_html = ""
        for t in trades[-20:]:
            trades_html += f"<tr><td>{t.exit_time}</td><td>{t.trade_type}</td><td>{t.exit_price}</td><td>{t.pnl}</td></tr>"

        html = f"""
        <!DOCTYPE html>
        <html>
        <head>
            <title>TRL Backtest Report #{bt.id}</title>
            <style>
                body {{ font-family: Arial, sans-serif; margin: 40px; background-color: #f4f4f9; color: #333; }}
                h1, h2 {{ color: #2c3e50; }}
                .card {{ background: #fff; padding: 20px; border-radius: 8px; box-shadow: 0 2px 4px rgba(0,0,0,0.1); margin-bottom: 20px; }}
                ul {{ list-style-type: none; padding: 0; }}
                li {{ padding: 8px 0; border-bottom: 1px solid #eee; }}
                table {{ width: 100%; border-collapse: collapse; margin-top: 10px; }}
                th, td {{ padding: 10px; text-align: left; border-bottom: 1px solid #ddd; }}
                th {{ background-color: #2c3e50; color: white; }}
            </style>
        </head>
        <body>
            <h1>Trading Research Lab - Performance Report #{bt.id}</h1>
            <p>Run Date: {bt.run_date}</p>
            <div class="card">
                <h2>Key Metrics</h2>
                <ul>{metrics_html}</ul>
            </div>
            
            <div class="card">
                <h2>Recent Trades (Last 20)</h2>
                <table>
                    <thead>
                        <tr><th>Time</th><th>Action</th><th>Price</th><th>PnL</th></tr>
                    </thead>
                    <tbody>
                        {trades_html}
                    </tbody>
                </table>
            </div>
        </body>
        </html>
        """
        return HTMLResponse(content=html)

@app.post("/api/ingest")
async def run_ingestion(
    source_type: str = Form("LOCAL_CSV"),
    source_uri: str = Form(""),
    ticker: str = Form("UNKNOWN"),
    file: UploadFile = File(None)
):
    try:
        pipeline = IngestionPipeline()
        
        if source_type == "LOCAL_CSV" and file and file.filename:
            # Save uploaded file temporarily to act as LOCAL_CSV
            os.makedirs("data/db/temp", exist_ok=True)
            temp_path = f"data/db/temp/{file.filename}"
            content = await file.read()
            with open(temp_path, "wb") as f:
                f.write(content)
            source_uri = temp_path

            if not ticker or ticker.upper() == "UNKNOWN":
                ticker = _infer_ticker_from_filename(file.filename)
            
        result = pipeline.run_pipeline(source_type=source_type, source_uri=source_uri, ticker=ticker, use_cache=True)
        return result
    except Exception as e:
        return JSONResponse(content={"status": "ERROR", "message": _format_data_timestamp_error(e)})

@app.get("/api/executions")
def get_executions():
    """Returns a list of all historical backtest executions for comparison."""
    with Session(db_engine) as session:
        executions = session.query(Backtest, PerformanceMetrics).join(PerformanceMetrics).order_by(Backtest.id.desc()).all()
        res = []
        for bt, pm in executions:
            res.append({
                "id": bt.id,
                "run_date": bt.run_date.isoformat(),
                "total_return": pm.total_return,
                "sharpe_ratio": pm.sharpe_ratio,
                "max_drawdown": pm.max_drawdown,
                "win_rate": pm.win_rate
            })
        return res



@app.post("/api/compare")
def compare_executions(req: CompareRequest):
    """Fetches metrics and equity curves for selected IDs, calculates deltas against the earliest selected run."""
    if len(req.execution_ids) < 2:
        raise HTTPException(status_code=400, detail="Must provide at least 2 execution IDs to compare.")
        
    with Session(db_engine) as session:
        executions = session.query(Backtest, PerformanceMetrics).join(PerformanceMetrics).filter(Backtest.id.in_(req.execution_ids)).order_by(Backtest.id.asc()).all()
        
        if len(executions) < 2:
            raise HTTPException(status_code=404, detail="Not all requested executions were found.")
            
        base_bt, base_pm = executions[0]
        
        comparison_results = []
        curves = []
        
        for bt, pm in executions:
            # Calculate Deltas against base
            deltas = {
                "total_return": round(pm.total_return - base_pm.total_return, 2),
                "sharpe_ratio": round(pm.sharpe_ratio - base_pm.sharpe_ratio, 2),
                "max_drawdown": round(pm.max_drawdown - base_pm.max_drawdown, 2),
                "win_rate": round(pm.win_rate - base_pm.win_rate, 2),
            }
            
            comparison_results.append({
                "id": bt.id,
                "run_date": bt.run_date.isoformat(),
                "metrics": {
                    "total_return": pm.total_return,
                    "sharpe_ratio": pm.sharpe_ratio,
                    "max_drawdown": pm.max_drawdown,
                    "win_rate": pm.win_rate
                },
                "deltas": deltas if bt.id != base_bt.id else None
            })
            
            if pm.equity_curve_path and os.path.exists(pm.equity_curve_path):
                curve_df = _load_exec_series(pm.equity_curve_path)
                curves.append({"id": bt.id, "curve": curve_df.to_dict(orient='records')})
                
        return JSONResponse(content=_sanitize_for_json({
            "executions": comparison_results,
            "curves": curves
        }))

@app.post("/api/export-comparison")
def export_comparison(req: CompareRequest):
    """Exports the calculated deltas and metrics to a CSV string."""
    data = compare_executions(req)
    executions = data.get("executions", [])
    
    output = StringIO()
    writer = csv.writer(output)
    
    headers = ["Execution ID", "Run Date", "Total Return (%)", "Delta Total Return", 
               "Sharpe Ratio", "Delta Sharpe", "Max Drawdown (%)", "Delta Drawdown", 
               "Win Rate (%)", "Delta Win Rate"]
    writer.writerow(headers)
    
    for ex in executions:
        m = ex["metrics"]
        d = ex["deltas"] or {"total_return": 0, "sharpe_ratio": 0, "max_drawdown": 0, "win_rate": 0}
        
        writer.writerow([
            ex["id"], ex["run_date"],
            m["total_return"], d["total_return"],
            m["sharpe_ratio"], d["sharpe_ratio"],
            m["max_drawdown"], d["max_drawdown"],
            m["win_rate"], d["win_rate"]
        ])
        
    return PlainTextResponse(content=output.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=comparison_export.csv"})

