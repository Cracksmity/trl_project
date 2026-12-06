import ast
import html
import os
import re
import uuid
import csv
import json
import logging
import datetime
import math
from contextlib import asynccontextmanager
from pathlib import Path
from io import BytesIO, StringIO
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request, UploadFile, File, Form, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse, JSONResponse, Response
from pydantic import BaseModel, Field
import pandas as pd
import numpy as np
from sqlalchemy import func


def _json_finite_number(obj):
    """Convert to JSON-safe float: NaN/Inf become None (JSON null)."""
    try:
        x = float(obj)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(x):
        return None
    return x


def _sanitize_for_json(obj):
    """Recursively convert numpy/pandas types to native Python types for JSON serialization."""
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [_sanitize_for_json(item) for item in obj]
    elif isinstance(obj, (np.integer,)):
        return int(obj)
    elif isinstance(obj, (float, np.floating)):
        return _json_finite_number(obj)
    elif isinstance(obj, np.ndarray):
        return _sanitize_for_json(obj.tolist())
    elif isinstance(obj, (pd.Timestamp, np.datetime64)):
        return str(obj)
    elif isinstance(obj, np.bool_):
        return bool(obj)
    try:
        if pd.isna(obj):
            return None
    except (TypeError, ValueError):
        pass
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


RESULTS_DIR = os.path.join("data", "results")


def _persist_exec_series(equity_curve: list, trade_log: list, exec_id: int) -> Tuple[str, str]:
    """
    Store per-execution equity and trades. Prefer Parquet + pyarrow; if pyarrow is
    missing, fall back to CSV so backtests still complete.
    """
    os.makedirs(RESULTS_DIR, exist_ok=True)
    base = os.path.join(RESULTS_DIR, f"exec_{exec_id}")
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


from core.strategy_names import strategy_display_name
from core.lifecycle import (
    clear_cache,
    clear_all_executions,
    delete_execution,
    delete_executions_by_strategy,
    exclude_strategy,
    get_excluded_strategies,
    lifecycle_result_to_dict,
    list_portfolio_strategies,
    unexclude_strategy,
    validate_cache_basename,
)
from core.ai_strategy_generator import (
    ALLOWED_AI_INIT_PARAMS as _ALLOWED_AI_INIT_PARAMS,
    MAX_AI_STRATEGY_RETRIES,
    ProviderNotConfiguredError,
    build_repair_user_message,
    create_llm_client,
    generate_ai_strategy_with_repair as _run_ai_strategy_repair,
    get_ai_models_status,
    resolve_ai_model,
    strip_markdown_code_fences as _strip_markdown_code_fences,
    validate_ai_strategy_compat as _validate_ai_strategy_compat,
)
from core.ai_strategy_prompt import (
    GenerateAiStrategyRequest,
    build_chat_messages,
    resolve_mode,
)
from core.demo_mode import (
    allow_custom_strategy_code,
    get_demo_status_payload,
    get_max_ga_population,
    get_max_grid_combinations,
    get_max_opt_iterations,
    get_max_stored_demo_runs,
    get_max_upload_bytes,
    is_auto_seed_enabled,
    is_demo_mode,
    is_verified_ai_strategy,
    register_verified_ai_strategy,
    resolve_builtin_strategy_class,
)
from core.demo_seed import prune_excess_demo_executions, seed_demo_workspace
from core.comparison_payload import build_comparison_payload
from core.dataset_preview import build_dataset_preview_payload, normalize_raw_csv_before_datahandler
from core.data_handler import DataHandler
from core.ingestion import IngestionPipeline, merge_binance_csv_paths
from core.engine import BacktestEngine
from core.optimizer import RandomSearchOptimizer, GridSearchOptimizer, GeneticAlgorithmOptimizer
from core.report_generator import ReportGenerator
from strategies.base import Strategy
from strategies.predefined_strategies import get_predefined_strategy_templates
from db.models import setup_database, Backtest, Trade, PerformanceMetrics
from sqlalchemy.orm import Session

from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError

logger = logging.getLogger("trl")


def _format_data_timestamp_error(error: Exception) -> str:
    """
    Only rewrite messages that are clearly pandas epoch/datetime bounds issues.
    Avoid matching generic substrings like 'datetime' or 'timestamp' — they appear in many unrelated errors
    (parquet, pyarrow, KeyError, etc.) and hide the real cause in the UI.
    """
    msg = str(error)
    lowered = msg.lower()
    if (
        "out of bounds nanosecond timestamp" in lowered
        or "timestamp parsing error" in lowered
        or "nanosecond timestamp" in lowered
    ):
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


def _resolve_backtest_ticker_for_save(dh: DataHandler, ticker_arg: str, data_path: str) -> Optional[str]:
    """Prefer instrument column from loaded data, then explicit ticker, then filename stem."""
    if dh.data is not None and len(dh.data) and "ticker" in dh.data.columns:
        series = dh.data["ticker"].dropna()
        if len(series):
            sym = str(series.iloc[0]).strip().upper()
            if sym:
                return sym[:20]
    ta = (ticker_arg or "").strip().upper()
    if ta:
        return ta[:20]
    base = os.path.basename(data_path or "")
    if base:
        return _infer_ticker_from_filename(base)[:20]
    return None


def _display_ticker_for_export(bt: Backtest) -> str:
    raw = (bt.ticker or "").strip()
    if raw:
        return raw.upper()
    if bt.run_config_json:
        try:
            cfg = json.loads(bt.run_config_json)
            t = cfg.get("ticker")
            if t:
                return str(t).strip().upper()
        except json.JSONDecodeError:
            pass
    return "—"


def _fmt_export_float(val: Any, suffix: str = "", decimals: int = 2) -> str:
    try:
        x = float(val)
    except (TypeError, ValueError):
        return "—"
    if not math.isfinite(x):
        return "—"
    return f"{x:.{decimals}f}{suffix}"


def _export_report_error_page(backtest_id: int, message: str) -> str:
    safe_msg = html.escape(message)
    safe_id = html.escape(str(backtest_id))
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <meta name="color-scheme" content="light dark"/>
  <title>Export failed | Trading Research Lab</title>
  <style>
    :root {{
      color-scheme: light dark;
      --bg: #f8fafc;
      --text: #0f172a;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #090b10;
        --text: #f8fafc;
      }}
    }}
    body {{
      font-family: system-ui, -apple-system, sans-serif;
      background: var(--bg);
      color: var(--text);
      margin: 0;
      line-height: 1.5;
    }}
    main {{
      max-inline-size: 40rem;
      margin-inline: auto;
      padding: 3rem 1.5rem;
    }}
    h1 {{ text-wrap: balance; }}
  </style>
</head>
<body>
  <main>
    <h1>Report export failed</h1>
    <p>Backtest ID: {safe_id}</p>
    <p>{safe_msg}</p>
  </main>
</body>
</html>"""


def _render_backtest_report_html(bt: Backtest, pm: PerformanceMetrics, trades: List[Trade]) -> str:
    display_ticker = html.escape(_display_ticker_for_export(bt))
    strat = html.escape(str(bt.strategy_name or "Strategy"))
    run_dt = html.escape(str(bt.run_date) if bt.run_date else "—")
    title_esc = html.escape(f"TRL Report #{bt.id} | Trading Research Lab")

    metrics_cards = f"""
    <div class="metric"><span class="metric-label">Total return</span><span class="metric-value">{_fmt_export_float(pm.total_return)}%</span></div>
    <div class="metric"><span class="metric-label">Annualized return</span><span class="metric-value">{_fmt_export_float(pm.annualized_return)}%</span></div>
    <div class="metric"><span class="metric-label">Sharpe ratio</span><span class="metric-value">{_fmt_export_float(pm.sharpe_ratio, decimals=2)}</span></div>
    <div class="metric"><span class="metric-label">Max drawdown</span><span class="metric-value">{_fmt_export_float(pm.max_drawdown)}%</span></div>
    <div class="metric"><span class="metric-label">Win rate</span><span class="metric-value">{_fmt_export_float(pm.win_rate)}%</span></div>
    """

    init_cap = _fmt_export_float(bt.initial_capital, decimals=2)
    fin_bal = _fmt_export_float(bt.final_balance, decimals=2)

    config_block = ""
    if bt.run_config_json:
        try:
            cfg = json.loads(bt.run_config_json)
            cfg_preview = html.escape(json.dumps(cfg, indent=2, default=str)[:12000])
            config_block = f"""
            <section class="panel">
                <h2 id="run-config-heading">Run configuration</h2>
                <pre class="config-pre" role="region" aria-labelledby="run-config-heading" tabindex="0"><code>{cfg_preview}</code></pre>
            </section>
            """
        except json.JSONDecodeError:
            config_block = ""

    trades_rows = ""
    for t in trades[-20:]:
        trades_rows += (
            "<tr>"
            f"<th scope=\"row\">{html.escape(str(t.exit_time) if t.exit_time is not None else '—')}</th>"
            f"<td>{html.escape(str(t.trade_type) if t.trade_type is not None else '—')}</td>"
            f"<td class=\"num\">{html.escape(str(t.exit_price) if t.exit_price is not None else '—')}</td>"
            f"<td class=\"num\">{html.escape(str(t.pnl) if t.pnl is not None else '—')}</td>"
            "</tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8"/>
    <meta name="viewport" content="width=device-width, initial-scale=1"/>
    <meta name="color-scheme" content="light dark"/>
    <title>{title_esc}</title>
    <style>
        :root {{
            color-scheme: light dark;
            --bg-light: #f0f2f5;
            --bg-dark: #090b10;
            --surface-light: #ffffff;
            --surface-dark: #12141c;
            --surface-subtle-light: #f8fafc;
            --surface-subtle-dark: #191d29;
            --text-light: #1a1d21;
            --text-dark: #f8fafc;
            --muted-light: #4b5563;
            --muted-dark: #94a3b8;
            --accent-light: #2563eb;
            --accent-dark: #818cf8;
            --accent-soft-light: #eff6ff;
            --accent-soft-dark: rgba(99, 102, 241, 0.14);
            --border-light: #dbe1e8;
            --border-dark: rgba(255, 255, 255, 0.12);

            --bg: var(--bg-light);
            --surface: var(--surface-light);
            --surface-subtle: var(--surface-subtle-light);
            --text: var(--text-light);
            --muted: var(--muted-light);
            --accent: var(--accent-light);
            --accent-soft: var(--accent-soft-light);
            --border: var(--border-light);
            --radius: 0.75rem;
            --shadow: 0 1px 3px rgba(0, 0, 0, .08), 0 4px 12px rgba(0, 0, 0, .04);
        }}
        @media (prefers-color-scheme: dark) {{
            :root {{
                --bg: var(--bg-dark);
                --surface: var(--surface-dark);
                --surface-subtle: var(--surface-subtle-dark);
                --text: var(--text-dark);
                --muted: var(--muted-dark);
                --accent: var(--accent-dark);
                --accent-soft: var(--accent-soft-dark);
                --border: var(--border-dark);
                --shadow: 0 8px 24px rgba(0, 0, 0, .35);
            }}
        }}
        @supports (color: light-dark(white, black)) {{
            :root {{
                --bg: light-dark(var(--bg-light), var(--bg-dark));
                --surface: light-dark(var(--surface-light), var(--surface-dark));
                --surface-subtle: light-dark(var(--surface-subtle-light), var(--surface-subtle-dark));
                --text: light-dark(var(--text-light), var(--text-dark));
                --muted: light-dark(var(--muted-light), var(--muted-dark));
                --accent: light-dark(var(--accent-light), var(--accent-dark));
                --accent-soft: light-dark(var(--accent-soft-light), var(--accent-soft-dark));
                --border: light-dark(var(--border-light), var(--border-dark));
            }}
        }}
        html {{ box-sizing: border-box; }}
        body, header, main, section, div, pre, table {{ box-sizing: inherit; }}
        body {{
            font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif;
            margin: 0;
            background: var(--bg);
            color: var(--text);
            line-height: 1.5;
        }}
        .visually-hidden {{
            position: absolute;
            clip-path: inset(50%);
            overflow: hidden;
            width: 1px;
            height: 1px;
            margin: -1px;
            padding: 0;
            border: 0;
            white-space: nowrap;
        }}
        :where(a, button, [tabindex]):focus-visible {{
            outline: 2px solid var(--accent);
            outline-offset: 2px;
        }}
        .wrap {{ max-inline-size: 60rem; margin-inline: auto; padding: 2rem 1.25rem 3rem; }}
        .hero {{
            background: linear-gradient(135deg, var(--surface) 0%, var(--accent-soft) 100%);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 1.75rem 2rem;
            box-shadow: var(--shadow);
            margin-block-end: 1.75rem;
        }}
        .hero-top {{ display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 1rem; }}
        .brand {{ font-size: 0.85rem; font-weight: 600; letter-spacing: 0.04em; color: var(--muted); text-transform: uppercase; }}
        .hero-title {{ margin: 0.5rem 0 0; font-size: 1.4rem; font-weight: 600; text-wrap: balance; }}
        .ticker-pill {{
            display: inline-block;
            font-size: 1.5rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            background: var(--surface);
            color: var(--accent);
            padding: 0.55rem 1.1rem;
            border-radius: 0.625rem;
            border: 2px solid var(--accent);
            box-shadow: var(--shadow);
        }}
        .hero-meta {{ color: var(--muted); font-size: 0.95rem; margin-block-start: 0.75rem; }}
        .hero-meta strong {{ color: var(--text); }}
        .panel {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 1.5rem 1.75rem;
            margin-block-end: 1.5rem;
            box-shadow: var(--shadow);
        }}
        .panel h2 {{
            margin: 0 0 1.125rem;
            font-size: 1.1rem;
            font-weight: 600;
            color: var(--text);
            text-wrap: balance;
        }}
        .metrics-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr));
            gap: 0.875rem;
        }}
        .metric {{
            background: var(--accent-soft);
            border: 1px solid var(--border);
            border-radius: 0.625rem;
            padding: 0.875rem 1rem;
        }}
        .metric-label {{
            display: block;
            font-size: 0.75rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--muted);
            margin-block-end: 0.375rem;
        }}
        .metric-value {{
            font-size: 1.35rem;
            font-weight: 700;
            font-variant-numeric: tabular-nums;
            color: var(--text);
        }}
        .capital-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 1.5rem;
        }}
        .capital-item span:first-child {{
            display: block;
            font-size: 0.8rem;
            color: var(--muted);
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.04em;
        }}
        .capital-item span:last-child {{
            font-size: 1.2rem;
            font-weight: 600;
            font-variant-numeric: tabular-nums;
        }}
        .table-wrapper {{
            overflow-x: auto;
            max-inline-size: 100%;
            border-radius: 0.5rem;
        }}
        table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
        th, td {{ padding: 0.75rem 0.875rem; text-align: start; border-bottom: 1px solid var(--border); }}
        thead th {{
            background: var(--surface-subtle);
            font-weight: 600;
            font-size: 0.75rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: var(--muted);
            text-wrap: balance;
        }}
        tbody th {{ font-weight: 500; font-variant-numeric: tabular-nums; }}
        td.num {{ font-variant-numeric: tabular-nums; }}
        tbody tr:hover {{ background: var(--surface-subtle); }}
        .config-pre {{
            white-space: pre-wrap;
            overflow-wrap: anywhere;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.8125rem;
            line-height: 1.45;
            max-block-size: 26rem;
            overflow: auto;
            margin: 0;
            padding: 1rem;
            background: var(--surface-subtle);
            border-radius: 0.5rem;
            border: 1px solid var(--border);
        }}
        @media (forced-colors: active) {{
            .hero {{ background: Canvas; border-color: CanvasText; }}
            .ticker-pill {{ border-color: Highlight; color: CanvasText; }}
        }}
    </style>
</head>
<body>
    <div class="wrap">
        <header class="hero">
            <div class="hero-top">
                <div>
                    <div class="brand">Trading Research Lab</div>
                    <h1 class="hero-title">Performance report</h1>
                    <p class="hero-meta">
                        Execution <strong>#{bt.id}</strong>
                        · Strategy <strong>{strat}</strong><br/>
                        Run date <strong>{run_dt}</strong>
                    </p>
                </div>
                <div class="ticker-pill"><span class="visually-hidden">Instrument: </span>{display_ticker}</div>
            </div>
        </header>

        <main>
            <section class="panel">
                <h2>Key performance metrics</h2>
                <div class="metrics-grid">{metrics_cards}</div>
            </section>

            <section class="panel">
                <h2>Capital</h2>
                <div class="capital-row">
                    <div class="capital-item"><span>Initial capital</span><span>${init_cap}</span></div>
                    <div class="capital-item"><span>Final balance</span><span>${fin_bal}</span></div>
                </div>
            </section>

            <section class="panel">
                <h2 id="recent-trades-heading">Recent trades (last 20)</h2>
                <div class="table-wrapper" role="region" aria-labelledby="recent-trades-heading" tabindex="0">
                    <table>
                        <caption class="visually-hidden">Last 20 executed trades for backtest #{bt.id}</caption>
                        <thead>
                            <tr><th scope="col">Time</th><th scope="col">Action</th><th scope="col">Exit price</th><th scope="col">PnL</th></tr>
                        </thead>
                        <tbody>{trades_rows}</tbody>
                    </table>
                </div>
            </section>
            {config_block}
        </main>
    </div>
</body>
</html>"""


# --- Pydantic Models ---
class CompareRequest(BaseModel):
    execution_ids: List[int]


class ExcludeStrategyRequest(BaseModel):
    display_name: str = Field(..., min_length=1)


# --- Module-level DB setup (H2: avoid recreating engine per request) ---
os.makedirs("data/db", exist_ok=True)
os.makedirs("data/results", exist_ok=True)
DB_URL = "sqlite:///data/db/trl_database.db"
db_engine = setup_database(DB_URL)

# --- Security: Strategy code validation & restricted sandbox ---
_ALLOWED_IMPORT_ROOTS = {"pandas", "numpy", "math", "statistics", "typing", "strategies"}
_BLOCKED_NAMES = {
    "open",
    "exec",
    "eval",
    "compile",
    "__import__",
    "getattr",
    "setattr",
    "delattr",
    "globals",
    "locals",
    "vars",
    "dir",
    "breakpoint",
    "input",
    "__builtins__",
    "__loader__",
    "__spec__",
}
_SAFE_BUILTINS = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "filter": filter,
    "float": float,
    "int": int,
    "isinstance": isinstance,
    "issubclass": issubclass,
    "len": len,
    "list": list,
    "map": map,
    "max": max,
    "min": min,
    "pow": pow,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
    "super": super,
    "object": object,
    "staticmethod": staticmethod,
    "classmethod": classmethod,
    "property": property,
    "ValueError": ValueError,
    "TypeError": TypeError,
    "KeyError": KeyError,
    "IndexError": IndexError,
    "ZeroDivisionError": ZeroDivisionError,
    "RuntimeError": RuntimeError,
    "Exception": Exception,
    "None": None,
    "True": True,
    "False": False,
    "__build_class__": __build_class__,
}


def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
    root = str(name).split(".")[0]
    if level != 0 or root not in _ALLOWED_IMPORT_ROOTS:
        raise ImportError(f"Security Error: Import '{name}' is not allowed in strategy code.")
    return __import__(name, globals, locals, fromlist, level)


_BLOCKED_ATTRIBUTES = frozenset(
    {
        # Pandas / NumPy filesystem, serialization, network, and dynamic eval sinks
        "read_csv",
        "read_table",
        "read_fwf",
        "read_parquet",
        "read_pickle",
        "read_json",
        "read_html",
        "read_xml",
        "read_sql",
        "read_sql_query",
        "read_sql_table",
        "read_excel",
        "read_feather",
        "read_hdf",
        "read_orc",
        "read_sas",
        "read_spss",
        "read_stata",
        "read_gbq",
        "read_clipboard",
        "to_csv",
        "to_parquet",
        "to_pickle",
        "to_json",
        "to_html",
        "to_xml",
        "to_sql",
        "to_excel",
        "to_feather",
        "to_hdf",
        "to_orc",
        "to_stata",
        "to_clipboard",
        "to_file",
        "tofile",
        "eval",
        "query",
        "ctypeslib",
        "load",
        "save",
        "savez",
        "savez_compressed",
        "loadtxt",
        "savetxt",
        "genfromtxt",
        "fromfile",
        "memmap",
        "testing",
        "compat",
        "io",
        "os",
        "sys",
        "subprocess",
        "socket",
        "builtins",
        "importlib",
        "pathlib",
        "shutil",
        "ctypes",
        "pickle",
    }
)


def _validate_strategy_code(code: str):
    """AST-based validation of user-submitted strategy code for dangerous operations."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise ValueError(f"Strategy syntax error: {e.msg} (line {e.lineno}).") from e

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root not in _ALLOWED_IMPORT_ROOTS:
                    raise ValueError(f"Security Error: Import '{alias.name}' is not allowed in strategy code.")
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            root = mod.split(".")[0]
            if node.level != 0 or root not in _ALLOWED_IMPORT_ROOTS:
                raise ValueError(f"Security Error: Import from '{mod}' is not allowed in strategy code.")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr != "__init__":
                raise ValueError(f"Security Error: Access to dunder attribute '{node.attr}' is not allowed.")
            if node.attr in _BLOCKED_ATTRIBUTES:
                raise ValueError(
                    f"Security Error: Attribute '{node.attr}' is not allowed in strategy code."
                )
        elif isinstance(node, ast.Name):
            if node.id in _BLOCKED_NAMES:
                raise ValueError(f"Security Error: Identifier '{node.id}' is not allowed in strategy code.")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "type" and len(node.args) > 1:
                raise ValueError("Security Error: Dynamic class creation via type() is not allowed.")


def _build_strategy_exec_globals() -> Dict[str, Any]:
    safe_builtins = dict(_SAFE_BUILTINS)
    safe_builtins["__import__"] = _restricted_import
    return {
        "__builtins__": safe_builtins,
        "__name__": "__trl_strategy__",
        "Strategy": Strategy,
        "pd": pd,
        "np": np,
    }


def _ast_repair_user_message(compat_error: str) -> str:
    return build_repair_user_message("AST validation", compat_error)


def _generate_ai_strategy_with_repair(
    client: OpenAI,
    model: str,
    messages: List[Dict[str, str]],
    *,
    provider_label: str = "AI provider",
    use_structured_outputs: bool = True,
) -> Dict[str, Any]:
    """
    Delegate to core.ai_strategy_generator with this API's sandbox validator and globals.
    """
    return _run_ai_strategy_repair(
        client,
        model,
        messages,
        provider_label=provider_label,
        use_structured_outputs=use_structured_outputs,
        validate_security_fn=_validate_strategy_code,
        exec_globals_fn=_build_strategy_exec_globals,
    )


def _require_not_demo(action_detail: str) -> None:
    if is_demo_mode():
        raise HTTPException(
            status_code=403,
            detail=f"{action_detail} is disabled in public demo mode.",
        )


def _read_upload_bytes_sync(upload: UploadFile, max_bytes: int) -> bytes:
    upload.file.seek(0)
    data = upload.file.read(max_bytes + 1)
    if len(data) > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise HTTPException(
            status_code=413,
            detail=f"Uploaded file '{upload.filename}' exceeds the maximum allowed size ({max_mb} MB).",
        )
    return data


async def _read_upload_bytes_async(upload: UploadFile, max_bytes: int) -> bytes:
    data = await upload.read(max_bytes + 1)
    if len(data) > max_bytes:
        max_mb = max(1, max_bytes // (1024 * 1024))
        raise HTTPException(
            status_code=413,
            detail=f"Uploaded file '{upload.filename}' exceeds the maximum allowed size ({max_mb} MB).",
        )
    return data


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    if is_auto_seed_enabled():
        try:
            seed_demo_workspace(db_engine, persist_series_fn=_persist_exec_series)
        except Exception as exc:
            logger.exception("Auto-seed on startup failed: %s", exc)
    yield


app = FastAPI(title="Trading Research Lab API", lifespan=_app_lifespan)

# Allow CORS for local Vite frontend (configurable via TRL_CORS_ORIGINS env var)
_default_cors = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:4173",
    "http://127.0.0.1:4173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]
_env_cors = os.getenv("TRL_CORS_ORIGINS", "").strip()
_cors_origins = [o.strip() for o in _env_cors.split(",") if o.strip()] if _env_cors else _default_cors

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("Permissions-Policy", "camera=(), geolocation=(), microphone=()")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
    response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    path = request.url.path
    if path.startswith("/api/"):
        content_type = response.headers.get("content-type", "")
        if "text/html" in content_type:
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
            )
        else:
            response.headers.setdefault(
                "Content-Security-Policy",
                "default-src 'none'; frame-ancestors 'none'",
            )
    return response

@app.get("/api/status")
def status():
    return {"status": "TRL Engine is Online", **get_demo_status_payload()}


@app.get("/api/strategy-templates")
def strategy_templates():
    return JSONResponse(content={"templates": get_predefined_strategy_templates()})


@app.get("/api/ai-models")
def list_ai_models():
    """Return available AI strategy models, active default, and provider configuration status."""
    return JSONResponse(content=get_ai_models_status())


@app.post("/api/generate_ai_strategy")
def generate_ai_strategy(req: GenerateAiStrategyRequest):
    """
    Uses Google Gemini (gemini-4-hydrogen, default) or OpenAI (gpt-6.1-terra, gpt-6.2-sol)
    to synthesize verified Strategy-subclass Python code for the Strategy Lab editor.

    Configure GEMINI_API_KEY (or GOOGLE_API_KEY) and/or OPENAI_API_KEY via environment or .env.
    Do NOT paste real keys into source code or commit them to git.
    """
    model = resolve_ai_model(req.model)
    try:
        client, model_spec = create_llm_client(model)
    except ProviderNotConfiguredError as e:
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "error": str(e),
                "provider": e.provider,
                "model": e.model_id,
                "expected_envs": list(e.expected_envs),
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    prompt_mode = resolve_mode(req)
    messages = build_chat_messages(req)

    try:
        outcome = _generate_ai_strategy_with_repair(
            client,
            model,
            messages,
            provider_label=model_spec["provider_label"],
            use_structured_outputs=model_spec["supports_structured_outputs"],
        )
    except Exception as e:
        logger.exception("generate_ai_strategy failed: %s", e)
        return JSONResponse(
            content={
                "success": False,
                "error": f"{model_spec['provider_label']} request failed: {e}",
                "provider": model_spec["provider"],
                "model": model,
            },
        )

    if outcome["success"]:
        register_verified_ai_strategy(outcome["code"])
        payload: Dict[str, Any] = {
            "success": True,
            "code": outcome["code"],
            "class_name": outcome["class_name"],
            "provider": model_spec["provider"],
            "model": model,
            "prompt_mode": prompt_mode,
            "attempts": outcome["attempts"],
            "verified": bool(outcome.get("verified", True)),
        }
        if outcome.get("summary"):
            payload["summary"] = outcome["summary"]
        return JSONResponse(content=payload)

    content: Dict[str, Any] = {
        "success": False,
        "error": outcome["error"],
        "provider": model_spec["provider"],
        "model": model,
        "attempts": outcome.get("attempts"),
    }
    if outcome.get("code") is not None:
        content["code"] = outcome["code"]
    return JSONResponse(content=content)


@app.get("/api/caches")
def list_cache_files():
    cache_dir = os.path.join("data", "db", "cache")
    os.makedirs(cache_dir, exist_ok=True)
    cache_files = []
    for name in sorted(os.listdir(cache_dir)):
        if name.lower().endswith(".parquet"):
            full_path = os.path.join(cache_dir, name)
            try:
                stat = os.stat(full_path)
                cache_files.append(
                    {
                        "name": name,
                        "path": full_path.replace("\\", "/"),
                        "size_bytes": stat.st_size,
                        "modified_at": datetime.datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    }
                )
            except OSError:
                continue
    return JSONResponse(content={"caches": cache_files})


@app.delete("/api/caches")
def delete_caches(
    target: Optional[str] = Query("*"),
    include_partitions: bool = Query(False),
    include_temp: bool = Query(False),
):
    """Clear market-data cache (and optionally partitions/temp) for target or all tickers."""
    _require_not_demo("Cache deletion")
    result = clear_cache(target, include_partitions=include_partitions, include_temp=include_temp)
    payload = lifecycle_result_to_dict(result)
    logger.info(
        "clear_cache target=%s deleted=%s failed=%s",
        payload.get("target"),
        len(payload.get("deleted", [])),
        len(payload.get("failed", [])),
    )
    status = 200 if payload.get("success") else 400
    if payload.get("error"):
        return JSONResponse(status_code=status, content=payload)
    return JSONResponse(content=payload)


@app.delete("/api/caches/{cache_name}")
def delete_cache_by_name(
    cache_name: str,
    include_partitions: bool = Query(False),
    include_temp: bool = Query(False),
):
    _require_not_demo("Cache deletion")
    try:
        base = validate_cache_basename(cache_name)
        ticker = base[: -len("_latest.parquet")]
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    result = clear_cache(
        ticker,
        include_partitions=include_partitions,
        include_temp=include_temp,
    )
    payload = lifecycle_result_to_dict(result)
    logger.info("clear_cache file=%s deleted=%s", cache_name, len(payload.get("deleted", [])))
    return JSONResponse(content=payload)


@app.post("/api/dataset-preview")
def dataset_preview(
    ticker: str = Form(""),
    cache_file: str = Form(""),
    file: UploadFile = File(None),
):
    """
    Return min/max calendar dates (UTC) and a downsampled timestamp/close series for UI bounds + chart.
    Does not create dummy data; requires an explicit upload, cache parquet, or ticker-based cache path.
    """
    try:
        ticker_arg = (ticker or "").strip()
        filepath: Optional[str] = None

        if file is not None and file.filename:
            raw_bytes = _read_upload_bytes_sync(file, get_max_upload_bytes())
            raw_df = pd.read_csv(BytesIO(raw_bytes))
            original_name = os.path.basename(file.filename)
            payload = build_dataset_preview_payload(
                raw_csv_df=raw_df,
                source_name=original_name,
                ticker=ticker_arg,
            )
            return JSONResponse(content=_sanitize_for_json(payload))

        cache_dir = os.path.join("data", "db", "cache")
        os.makedirs(cache_dir, exist_ok=True)
        selected_cache = os.path.basename(cache_file.strip()) if cache_file else ""
        if selected_cache:
            cache_path = os.path.join(cache_dir, selected_cache)
            if not os.path.exists(cache_path):
                raise ValueError(f"Selected cache file not found: {selected_cache}")
            filepath = cache_path
        elif ticker_arg:
            ticker_cache = os.path.join(cache_dir, f"{ticker_arg.upper()}_latest.parquet")
            unknown_cache = os.path.join(cache_dir, "UNKNOWN_latest.parquet")
            if os.path.exists(ticker_cache):
                filepath = ticker_cache
            elif os.path.exists(unknown_cache):
                filepath = unknown_cache

        if not filepath or not os.path.exists(filepath):
            raise ValueError(
                "Provide a CSV upload, a cache_file name under data/db/cache, or a ticker with a matching *_latest.parquet cache."
            )

        payload = build_dataset_preview_payload(filepath=filepath)
        return JSONResponse(content=_sanitize_for_json(payload))
    except HTTPException:
        raise
    except ValueError as e:
        msg = _format_data_timestamp_error(e)
        return JSONResponse(
            status_code=400,
            content=_sanitize_for_json({"success": False, "error": msg}),
        )
    except Exception as e:
        logger.exception("dataset_preview failed: %s", e)
        return JSONResponse(
            status_code=400,
            content=_sanitize_for_json(
                {"success": False, "error": _format_data_timestamp_error(e)}
            ),
        )


@app.post("/api/backtest")
def run_backtest(
    strategy_code: str = Form(""),
    train_ratio: float = Form(0.75),
    mode: str = Form("SIMPLE"),
    initial_capital: float = Form(10000.0),
    short_window: Optional[int] = Form(None),
    long_window: Optional[int] = Form(None),
    opt_short_min: int = Form(10),
    opt_short_max: int = Form(100),
    opt_short_step: int = Form(10),
    opt_long_min: int = Form(100),
    opt_long_max: int = Form(300),
    opt_long_step: int = Form(20),
    fee_rate: float = Form(0.001),
    commission_rate: float = Form(0.001),
    slippage_pct: float = Form(0.0005),
    funding_rate: float = Form(0.0),
    stop_loss_pct: float = Form(0.0),
    take_profit_pct: float = Form(0.0),
    hard_stop_loss_pct: float = Form(0.0),
    position_size_fraction: float = Form(1.0),
    use_regime_filter: bool = Form(False),
    allow_short: bool = Form(False),
    execution_timing: str = Form("next_open"),
    optimization_algo: str = Form("RANDOM"),
    objective_metric: str = Form("Total Return"),
    opt_iterations: int = Form(50),
    early_stopping_rounds: int = Form(0),
    ga_population_size: int = Form(20),
    ga_mutation_rate: float = Form(0.1),
    ticker: str = Form(""),
    cache_file: str = Form(""),
    start_date: str = Form(""),
    end_date: str = Form(""),
    fail_on_irregular_intervals: bool = Form(False),
    file: UploadFile = File(None),
):
    try:
        resolved_cache_selection = ""
        filepath = "data/dummy_internal.csv"
        os.makedirs("data", exist_ok=True)

        dh = DataHandler(max_close_jump_pct=1.0, fail_on_irregular_intervals=fail_on_irregular_intervals)

        ticker_arg = (ticker or "").strip()
        if file is not None and file.filename:
            raw_bytes = _read_upload_bytes_sync(file, get_max_upload_bytes())
            raw_df = pd.read_csv(BytesIO(raw_bytes))
            # Handle headerless 12-column Binance exports uploaded directly in Backtest Hub
            if len(raw_df.columns) == 12 and all(
                str(c).replace(".", "", 1).replace("-", "", 1).isdigit() for c in raw_df.columns[:5]
            ):
                raw_df = pd.read_csv(BytesIO(raw_bytes), header=None)
            raw_df = normalize_raw_csv_before_datahandler(raw_df)
            original_name = os.path.basename(file.filename)
            filepath = os.path.join("data", original_name)

            label_ticker = ticker_arg.upper() if ticker_arg else _infer_ticker_from_filename(original_name)
            dh.load_dataframe(raw_df, source_name=original_name, ticker=label_ticker)
        else:
            cache_dir = os.path.join("data", "db", "cache")
            os.makedirs(cache_dir, exist_ok=True)
            selected_cache = os.path.basename(cache_file.strip()) if cache_file else ""
            if selected_cache:
                cache_path = os.path.join(cache_dir, selected_cache)
                if not os.path.exists(cache_path):
                    raise ValueError(f"Selected cache file not found: {selected_cache}")
                filepath = cache_path
                resolved_cache_selection = selected_cache
            # Legacy: optional explicit ticker selects TICKER_latest.parquet
            elif ticker_arg:
                ticker_cache = os.path.join(cache_dir, f"{ticker_arg.upper()}_latest.parquet")
                unknown_cache = os.path.join(cache_dir, "UNKNOWN_latest.parquet")
                if os.path.exists(ticker_cache):
                    filepath = ticker_cache
                elif os.path.exists(unknown_cache):
                    filepath = unknown_cache
            if not os.path.exists(filepath):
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
            if filtered_rows == 0:
                raise ValueError("No data found in selected date range.")
            min_required_bars = max(int(long_window) if long_window is not None else 50, 30)
            if filtered_rows < min_required_bars:
                raise ValueError(
                    f"Date range too short: {filtered_rows} candles available, "
                    f"at least {min_required_bars} required for the selected indicators."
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

        # 2. Resolve Strategy (trusted built-in direct instantiation or sandboxed exec)
        if not strategy_code:
            raise ValueError("No strategy code provided.")

        StrategyClass = resolve_builtin_strategy_class(strategy_code)
        if StrategyClass is None:
            if not allow_custom_strategy_code() and not is_verified_ai_strategy(strategy_code):
                raise HTTPException(
                    status_code=403,
                    detail=(
                        "Arbitrary custom Python execution is disabled in public demo mode. "
                        "Select one of the built-in templates or generate a verified AI strategy in Strategy Lab."
                    ),
                )
            _validate_strategy_code(strategy_code)

            exec_locals = {}
            exec_globals = _build_strategy_exec_globals()

            exec(strategy_code, exec_globals, exec_locals)
            for name, obj in exec_locals.items():
                if isinstance(obj, type) and issubclass(obj, Strategy) and obj is not Strategy:
                    StrategyClass = obj
                    break

            if not StrategyClass:
                raise ValueError("Invalid Code: No Strategy class found inheriting from core Strategy.")

        strategy_instance = StrategyClass()
        # Only override __init__ defaults when explicitly passed by the caller
        if short_window is not None and hasattr(strategy_instance, "short_window"):
            strategy_instance.short_window = int(short_window)
        if long_window is not None and hasattr(strategy_instance, "long_window"):
            strategy_instance.long_window = int(long_window)

        # 3. Engine setup
        engine = BacktestEngine(
            data_handler=dh,
            initial_capital=initial_capital,
            fee_rate=fee_rate,
            commission_rate=commission_rate,
            slippage_pct=slippage_pct,
            funding_rate=funding_rate,
            stop_loss_pct=stop_loss_pct,
            take_profit_pct=take_profit_pct,
            hard_stop_loss_pct=hard_stop_loss_pct,
            position_size_fraction=position_size_fraction,
            use_regime_filter=use_regime_filter,
            allow_short=allow_short,
            execution_timing=execution_timing,
        )
        engine.set_strategy(strategy_instance)

        # 4. Optimization
        best_params_found = None
        eval_start_idx = 0
        if is_optimize_mode:
            max_iters = get_max_opt_iterations()
            max_pop = get_max_ga_population()
            max_grid = get_max_grid_combinations()
            bounded_iters = max(1, min(int(opt_iterations), max_iters))
            bounded_ga_pop = max(4, min(int(ga_population_size), max_pop))

            train_data, test_data = dh.walk_forward_split(train_ratio)
            if optimization_algo == "GRID":
                opt = GridSearchOptimizer(
                    engine,
                    objective_metric=objective_metric,
                    iterations=min(bounded_iters, max_grid),
                    early_stopping_rounds=early_stopping_rounds,
                )
            elif optimization_algo == "GA":
                opt = GeneticAlgorithmOptimizer(
                    engine,
                    objective_metric=objective_metric,
                    iterations=bounded_iters,
                    early_stopping_rounds=early_stopping_rounds,
                )
                opt.population_size = bounded_ga_pop
                opt.mutation_rate = ga_mutation_rate
            else:
                opt = RandomSearchOptimizer(
                    engine,
                    objective_metric=objective_metric,
                    iterations=bounded_iters,
                    early_stopping_rounds=early_stopping_rounds,
                )

            ss = max(int(opt_short_step), 1)
            ls = max(int(opt_long_step), 1)
            if hasattr(strategy_instance, "rsi_period"):
                space = {"rsi_period": range(5, 31)}
            elif hasattr(strategy_instance, "fast_ema") and hasattr(strategy_instance, "slow_ema"):
                space = {
                    "fast_ema": range(max(int(opt_short_min), 2), max(int(opt_short_max), 3), ss),
                    "slow_ema": range(max(int(opt_long_min), 5), max(int(opt_long_max), 6), ls),
                }
            elif hasattr(strategy_instance, "bb_window") and hasattr(strategy_instance, "bb_std"):
                space = {
                    "bb_window": range(10, 51, 5),
                    "bb_std": [1.5, 1.75, 2.0, 2.25, 2.5, 3.0],
                }
            else:
                space = {
                    "short_window": range(max(int(opt_short_min), 2), max(int(opt_short_max), 3), ss),
                    "long_window": range(max(int(opt_long_min), 5), max(int(opt_long_max), 6), ls),
                }
            if optimization_algo == "GRID":
                total_grid = 1
                for vals in space.values():
                    total_grid *= max(len(list(vals)), 1)
                if total_grid > max_grid:
                    raise ValueError(
                        f"Grid search space has {total_grid} combinations, exceeding the maximum allowed ({max_grid}). "
                        "Increase step sizes or switch to Random Search / Genetic Algorithm."
                    )
            opt.set_search_space(space)
            best_params, best_score = opt.optimize(train_data)
            best_params_found = best_params
            if best_params:
                strategy_instance.set_parameters(best_params)

            # Prepend warmup candles from train_data tail so out-of-sample indicators are warm from bar 0
            warmup_bars = min(len(train_data), 250)
            if warmup_bars > 0:
                backtest_data = pd.concat(
                    [train_data.iloc[-warmup_bars:], test_data], ignore_index=True
                )
                eval_start_idx = warmup_bars
            else:
                backtest_data = test_data
                eval_start_idx = 0
            mode_label = "Hyper-optimization + Backtest"
        else:
            # Simple Backtest consumes the full filtered dataset (no walk-forward split).
            backtest_data = dh.data.copy()
            mode_label = "Simple Backtest"

        logger.info(
            "[Backtest] Execution mode=%s rows_to_process=%s warmup=%s",
            mode_label,
            len(backtest_data) - eval_start_idx,
            eval_start_idx,
        )

        # 5. Out of Sample / Full Run
        final_balance = engine.run_simulation(backtest_data, eval_start_idx=eval_start_idx)

        # 6. Metrics & Reporting
        rg = ReportGenerator(engine.equity_curve, initial_capital=initial_capital, trade_log=engine.trade_log)
        metrics = rg.calculate_metrics()

        resolved_ticker = _resolve_backtest_ticker_for_save(dh, ticker_arg, filepath)

        run_config = {
            "config_version": 2,
            "strategy_class": StrategyClass.__name__,
            "strategy_code": strategy_code,
            "mode": mode,
            "train_ratio": train_ratio,
            "initial_capital": initial_capital,
            "short_window": getattr(strategy_instance, "short_window", short_window),
            "long_window": getattr(strategy_instance, "long_window", long_window),
            "opt_short_min": opt_short_min,
            "opt_short_max": opt_short_max,
            "opt_short_step": opt_short_step,
            "opt_long_min": opt_long_min,
            "opt_long_max": opt_long_max,
            "opt_long_step": opt_long_step,
            "fee_rate": fee_rate,
            "commission_rate": commission_rate,
            "slippage_pct": slippage_pct,
            "funding_rate": funding_rate,
            "stop_loss_pct": stop_loss_pct,
            "take_profit_pct": take_profit_pct,
            "hard_stop_loss_pct": hard_stop_loss_pct,
            "position_size_fraction": position_size_fraction,
            "use_regime_filter": use_regime_filter,
            "allow_short": allow_short,
            "execution_timing": execution_timing,
            "optimization_algo": optimization_algo,
            "objective_metric": objective_metric,
            "opt_iterations": opt_iterations,
            "early_stopping_rounds": early_stopping_rounds,
            "ga_population_size": ga_population_size,
            "ga_mutation_rate": ga_mutation_rate,
            "ticker": resolved_ticker,
            "cache_file": resolved_cache_selection or None,
            "data_path": filepath,
            "start_date": start_date or None,
            "end_date": end_date or None,
            "fail_on_irregular_intervals": fail_on_irregular_intervals,
            "best_params": best_params_found,
            "periods_per_year": float(rg.periods_per_year) if getattr(rg, "periods_per_year", None) else None,
        }

        # Save results to DB (FR-1.3)
        with Session(db_engine) as session:
            bt = Backtest(
                run_date=datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None),
                strategy_name=StrategyClass.__name__,
                ticker=resolved_ticker,
                initial_capital=initial_capital,
                final_balance=final_balance,
                run_config_json=json.dumps(run_config, default=str),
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
            if is_demo_mode():
                prune_excess_demo_executions(session, get_max_stored_demo_runs())
        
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
        
    except HTTPException:
        raise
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

    excluded = get_excluded_strategies()

    if not rows:
        return JSONResponse(
            content={
                "scatter": [],
                "correlation": [],
                "monte_carlo": [],
                "portfolio_strategies": [],
                "excluded_strategies": sorted(excluded),
            }
        )

    grouped = {}
    for bt, pm in rows:
        key = strategy_display_name(bt.strategy_name or "UserStrategy")
        if key in excluded:
            continue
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

    # Build return & normalized equity series per strategy from latest available curve.
    aligned_returns = {}
    normalized_curves = {}
    for name in strategies:
        curve_path = grouped[name]["latest_curve_path"]
        df = _load_exec_series(curve_path)
        if df.empty or "timestamp" not in df.columns or "equity" not in df.columns:
            continue
        df = df[["timestamp", "equity"]].copy()
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce", utc=True)
        df["equity"] = pd.to_numeric(df["equity"], errors="coerce")
        df.dropna(subset=["timestamp", "equity"], inplace=True)
        if df.empty:
            continue
        df.sort_values("timestamp", inplace=True)
        df = df.drop_duplicates(subset=["timestamp"], keep="last")
        ret_s = df["equity"].pct_change().replace([np.inf, -np.inf], np.nan)
        aligned_returns[name] = df.set_index("timestamp").assign(ret=ret_s)["ret"].dropna()
        first_eq = float(df["equity"].iloc[0])
        if first_eq > 0:
            # Normalize each strategy curve to $10,000 base and resample to <=200 points for Portfolio Simulator
            norm_s = (df.set_index("timestamp")["equity"] / first_eq) * 10000.0
            normalized_curves[name] = norm_s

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

    # Real aligned strategy curves (re-indexed onto common progress steps 0..99) for Portfolio Simulator
    portfolio_curves: List[Dict[str, Any]] = []
    if normalized_curves:
        n_steps = 100
        for step in range(n_steps):
            pt: Dict[str, Any] = {"step": step}
            for name, series in normalized_curves.items():
                vals = series.to_numpy(dtype=float)
                if len(vals) == 1:
                    pt[name] = round(float(vals[0]), 2)
                else:
                    idx = int(round(step * (len(vals) - 1) / (n_steps - 1)))
                    pt[name] = round(float(vals[idx]), 2)
            portfolio_curves.append(pt)

    # Monte Carlo bootstrap from latest strategy curve returns (finite returns only).
    mc_paths = [{"step": step} for step in range(100)]
    rng = np.random.RandomState(42)
    source_returns = None
    if aligned_returns:
        longest_name = max(aligned_returns.keys(), key=lambda n: len(aligned_returns[n]))
        vals = aligned_returns[longest_name].to_numpy(dtype=float)
        vals = vals[np.isfinite(vals)]
        if len(vals) > 0:
            source_returns = vals
    for path_id in range(20):
        equity = 10000.0
        for step in range(100):
            if source_returns is not None and len(source_returns) > 0:
                sampled_ret = float(rng.choice(source_returns))
            else:
                sampled_ret = float(rng.normal(0.0005, 0.01))
            equity = max(equity * (1.0 + sampled_ret), 0.0)
            mc_paths[step][f"path_{path_id}"] = round(equity, 2)

    return JSONResponse(
        content=_sanitize_for_json(
            {
                "scatter": scatter_data,
                "correlation": corr_matrix,
                "monte_carlo": mc_paths,
                "portfolio_curves": portfolio_curves,
                "portfolio_strategies": strategies,
                "excluded_strategies": sorted(excluded),
            }
        )
    )


@app.get("/api/strategies/portfolio")
def get_portfolio_strategies():
    with Session(db_engine) as session:
        strategies = list_portfolio_strategies(session)
    return JSONResponse(content={"strategies": strategies})


@app.post("/api/strategies/exclude")
def post_exclude_strategy(req: ExcludeStrategyRequest):
    _require_not_demo("Modifying global analytics exclusions")
    try:
        exclude_strategy(req.display_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    logger.info("excluded strategy from analytics: %s", req.display_name)
    return JSONResponse(content={"success": True, "display_name": req.display_name.strip()})


@app.delete("/api/strategies/exclude/{display_name}")
def delete_exclude_strategy(display_name: str):
    _require_not_demo("Modifying global analytics exclusions")
    unexclude_strategy(display_name)
    logger.info("unexcluded strategy from analytics: %s", display_name)
    return JSONResponse(content={"success": True, "display_name": display_name})


@app.delete("/api/strategies/{display_name}/runs")
def delete_strategy_runs(display_name: str, confirm: bool = Query(False)):
    _require_not_demo("Deleting strategy runs")
    with Session(db_engine) as session:
        result = delete_executions_by_strategy(session, display_name, confirmed=confirm)
    payload = lifecycle_result_to_dict(result)
    if not payload.get("success"):
        code = 400 if payload.get("error", "").startswith("confirm") else 404
        raise HTTPException(status_code=code, detail=payload.get("error", "Delete failed"))
    logger.info("hard-deleted runs for strategy %s: %s", display_name, payload.get("deleted_ids"))
    return JSONResponse(content=payload)


@app.get("/api/export/{backtest_id}")
def export_report(backtest_id: int):
    try:
        with Session(db_engine) as session:
            bt = session.query(Backtest).filter(Backtest.id == backtest_id).first()
            if not bt:
                raise HTTPException(status_code=404, detail="Backtest not found")

            pm = session.query(PerformanceMetrics).filter(PerformanceMetrics.backtest_id == backtest_id).first()
            if not pm:
                raise HTTPException(status_code=404, detail="Metrics not found for this execution")

            trades = session.query(Trade).filter(Trade.backtest_id == backtest_id).all()
            html = _render_backtest_report_html(bt, pm, trades)
            return HTMLResponse(content=html)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Export report failed for backtest_id=%s", backtest_id)
        return HTMLResponse(
            status_code=500,
            content=_export_report_error_page(backtest_id, str(e)),
        )

@app.post("/api/ingest")
async def run_ingestion(
    source_type: str = Form("LOCAL_CSV"),
    source_uri: str = Form(""),
    ticker: str = Form("UNKNOWN"),
    max_close_jump_pct: float = Form(1.0),
    use_cache: bool = Form(True),
    fail_on_irregular_intervals: bool = Form(False),
    files: List[UploadFile] = File(default=[]),
):
    if is_demo_mode():
        raise HTTPException(
            status_code=403,
            detail=(
                "Persistent warehouse ingestion is disabled in public demo mode. "
                "Use the 4 preloaded market datasets or upload a CSV directly in Backtest Hub."
            ),
        )
    temp_paths: List[str] = []
    try:
        jump = max_close_jump_pct if max_close_jump_pct > 0 else None
        pipeline = IngestionPipeline(
            max_close_jump_pct=jump,
            fail_on_irregular_intervals=fail_on_irregular_intervals,
        )

        raw_df = None
        files_merged = None
        pipeline_source_uri = source_uri

        if source_type == "LOCAL_CSV":
            uploads = [f for f in (files or []) if f and f.filename]
            if not uploads:
                return JSONResponse(
                    content={"status": "ERROR", "message": "At least one CSV file is required."},
                )
            os.makedirs("data/db/temp", exist_ok=True)
            max_bytes = get_max_upload_bytes()
            for upload in uploads:
                safe_name = os.path.basename(upload.filename)
                temp_path = os.path.join("data/db/temp", f"{uuid.uuid4().hex}_{safe_name}")
                content = await _read_upload_bytes_async(upload, max_bytes)
                with open(temp_path, "wb") as f:
                    f.write(content)
                temp_paths.append(temp_path)

            merged_df = merge_binance_csv_paths(temp_paths)
            raw_df = merged_df
            files_merged = len(temp_paths)
            pipeline_source_uri = "merged_binance.csv"

            if not ticker or ticker.upper() == "UNKNOWN":
                ticker = _infer_ticker_from_filename(uploads[0].filename)

        result = pipeline.run_pipeline(
            source_type=source_type,
            source_uri=pipeline_source_uri,
            ticker=ticker,
            use_cache=use_cache,
            raw_df=raw_df,
            files_merged=files_merged,
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Ingestion pipeline failed: %s", e)
        return JSONResponse(content={"status": "ERROR", "message": str(e)})
    finally:
        for tp in temp_paths:
            try:
                if os.path.exists(tp):
                    os.unlink(tp)
            except OSError:
                pass

def _dashboard_response_from_saved(session: Session, execution_id: int) -> Dict[str, Any]:
    """Rebuild dashboard JSON from persisted curves (UC2)."""
    bt = session.get(Backtest, execution_id)
    pm = session.query(PerformanceMetrics).filter(PerformanceMetrics.backtest_id == execution_id).first()
    if not bt or not pm:
        raise HTTPException(status_code=404, detail="Backtest not found")
    curve_df = _load_exec_series(pm.equity_curve_path or "")
    trades_df = _load_exec_series(pm.trade_log_path or "")
    equity_records: List[Dict[str, Any]] = []
    if not curve_df.empty:
        for _, row in curve_df.iterrows():
            rec = {k: (str(v) if k == "timestamp" and v is not None else v) for k, v in row.items()}
            equity_records.append(rec)
    trade_records: List[Dict[str, Any]] = []
    if not trades_df.empty:
        for _, row in trades_df.iterrows():
            rec = {k: (str(v) if k == "timestamp" and v is not None else v) for k, v in row.items()}
            trade_records.append(rec)
    init_cap = float(bt.initial_capital or 10000.0)
    # Synthesize benchmark_equity for older persisted runs that didn't store it
    if equity_records and "benchmark_equity" not in equity_records[0] and "close" in equity_records[0]:
        try:
            first_c = float(equity_records[0]["close"])
            if first_c > 0 and math.isfinite(first_c):
                for rec in equity_records:
                    c = float(rec.get("close", first_c))
                    rec["benchmark_equity"] = init_cap * (c / first_c)
        except (TypeError, ValueError):
            pass
    rg = ReportGenerator(equity_records, initial_capital=init_cap, trade_log=trade_records)
    rg.calculate_metrics()
    metrics = rg.metrics
    monthly_returns = rg.monthly_returns
    eq_api = _downsample_equity_curve(equity_records, trade_records)
    trades_api = _trim_trade_log_for_api(trade_records)
    best_params = None
    run_cfg = None
    if bt.run_config_json:
        try:
            run_cfg = json.loads(bt.run_config_json)
            best_params = run_cfg.get("best_params")
        except json.JSONDecodeError:
            run_cfg = None
    return _sanitize_for_json(
        {
            "success": True,
            "metrics": metrics,
            "monthly_returns": monthly_returns,
            "equity_curve": eq_api,
            "trade_log": trades_api,
            "best_params": best_params,
            "backtest_id": execution_id,
            "series_truncated": len(eq_api) < len(equity_records),
            "run_config": run_cfg,
        }
    )


@app.get("/api/executions/{execution_id}")
def get_execution_detail(execution_id: int):
    """Load a single saved execution for the performance dashboard (UC2 FR-2.0)."""
    with Session(db_engine) as session:
        payload = _dashboard_response_from_saved(session, execution_id)
    return JSONResponse(content=payload)


@app.get("/api/executions")
def get_executions(
    strategy_name: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None),
    to_date: Optional[str] = Query(None),
):
    """Historical backtest executions; optional filters (UC5 FR-5.1)."""
    with Session(db_engine) as session:
        q = session.query(Backtest, PerformanceMetrics).join(
            PerformanceMetrics, Backtest.id == PerformanceMetrics.backtest_id
        )
        if strategy_name and strategy_name.strip():
            pat = f"%{strategy_name.strip().lower()}%"
            q = q.filter(func.lower(Backtest.strategy_name).like(pat))
        if from_date and str(from_date).strip():
            fd = pd.to_datetime(from_date, utc=True).to_pydatetime().replace(tzinfo=None)
            q = q.filter(Backtest.run_date >= fd)
        if to_date and str(to_date).strip():
            td = pd.to_datetime(to_date, utc=True).to_pydatetime().replace(tzinfo=None) + datetime.timedelta(days=1)
            q = q.filter(Backtest.run_date < td)
        executions = q.order_by(Backtest.id.desc()).all()
        res = []
        for bt, pm in executions:
            res.append(
                {
                    "id": bt.id,
                    "run_date": bt.run_date.isoformat() if bt.run_date else "",
                    "strategy_name": bt.strategy_name,
                    "total_return": pm.total_return,
                    "sharpe_ratio": pm.sharpe_ratio,
                    "max_drawdown": pm.max_drawdown,
                    "win_rate": pm.win_rate,
                }
            )
        return res


@app.delete("/api/executions/{execution_id}")
def delete_execution_route(execution_id: int):
    _require_not_demo("Deleting backtest executions")
    with Session(db_engine) as session:
        result = delete_execution(session, execution_id)
    payload = lifecycle_result_to_dict(result)
    if not payload.get("success"):
        raise HTTPException(status_code=404, detail=payload.get("error", "Not found"))
    logger.info("deleted execution %s", execution_id)
    return JSONResponse(content=payload)


@app.delete("/api/executions")
def delete_executions_bulk(
    confirm: bool = Query(False),
    strategy_name: Optional[str] = Query(None),
):
    _require_not_demo("Bulk deletion of backtest executions")
    with Session(db_engine) as session:
        if strategy_name and strategy_name.strip():
            result = delete_executions_by_strategy(
                session, strategy_name.strip(), confirmed=confirm
            )
        else:
            result = clear_all_executions(session, confirmed=confirm)
    payload = lifecycle_result_to_dict(result)
    if not payload.get("success"):
        code = 400 if "confirm" in str(payload.get("error", "")).lower() else 404
        raise HTTPException(status_code=code, detail=payload.get("error", "Delete failed"))
    logger.info("bulk delete executions: %s ids", len(payload.get("deleted_ids", [])))
    return JSONResponse(content=payload)


@app.post("/api/compare")
def compare_executions(req: CompareRequest):
    """Fetches metrics and equity curves for selected IDs, calculates deltas against the earliest selected run."""
    if len(set(req.execution_ids)) < 2:
        raise HTTPException(status_code=400, detail="Must provide at least two distinct execution IDs to compare.")
    try:
        with Session(db_engine) as session:
            payload = build_comparison_payload(session, req.execution_ids)
    except ValueError as e:
        msg = str(e)
        code = 400 if "distinct" in msg.lower() else 404
        raise HTTPException(status_code=code, detail=msg) from e
    return JSONResponse(content=_sanitize_for_json(payload))


@app.post("/api/export-comparison")
def export_comparison(req: CompareRequest):
    """Exports the calculated deltas and metrics to a CSV string."""
    if len(set(req.execution_ids)) < 2:
        raise HTTPException(status_code=400, detail="Must provide at least two distinct execution IDs to compare.")
    try:
        with Session(db_engine) as session:
            data = build_comparison_payload(session, req.execution_ids)
    except ValueError as e:
        msg = str(e)
        code = 400 if "distinct" in msg.lower() else 404
        raise HTTPException(status_code=code, detail=msg) from e
    executions = data.get("executions", [])

    output = StringIO()
    writer = csv.writer(output)
    headers = [
        "Execution ID",
        "Run Date",
        "Strategy",
        "Total Return (%)",
        "Delta Total Return",
        "Delta Total Return (%)",
        "Sharpe Ratio",
        "Delta Sharpe",
        "Delta Sharpe (%)",
        "Max Drawdown (%)",
        "Delta Drawdown",
        "Delta Drawdown (%)",
        "Win Rate (%)",
        "Delta Win Rate",
        "Delta Win Rate (%)",
        "Annualized Return (%)",
    ]
    writer.writerow(headers)

    for ex in executions:
        m = ex["metrics"]
        d = ex["deltas"] or {"total_return": 0, "sharpe_ratio": 0, "max_drawdown": 0, "win_rate": 0}
        dp = ex["deltas_pct"] or {"total_return": 0, "sharpe_ratio": 0, "max_drawdown": 0, "win_rate": 0}
        writer.writerow(
            [
                ex["id"],
                ex["run_date"],
                ex.get("strategy_name") or "",
                m["total_return"],
                d["total_return"],
                dp["total_return"],
                m["sharpe_ratio"],
                d["sharpe_ratio"],
                dp["sharpe_ratio"],
                m["max_drawdown"],
                d["max_drawdown"],
                dp["max_drawdown"],
                m["win_rate"],
                d["win_rate"],
                dp["win_rate"],
                m.get("annualized_return", ""),
            ]
        )

    return PlainTextResponse(
        content=output.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=comparison_export.csv"},
    )


@app.post("/api/export-comparison-xlsx")
def export_comparison_xlsx(req: CompareRequest):
    """Optional XLSX export (UC5 FR-5.4). Requires openpyxl."""
    if len(set(req.execution_ids)) < 2:
        raise HTTPException(status_code=400, detail="Must provide at least two distinct execution IDs to compare.")
    try:
        from openpyxl import Workbook
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="Excel export requires openpyxl. Install with: pip install openpyxl",
        ) from None
    try:
        with Session(db_engine) as session:
            data = build_comparison_payload(session, req.execution_ids)
    except ValueError as e:
        msg = str(e)
        code = 400 if "distinct" in msg.lower() else 404
        raise HTTPException(status_code=code, detail=msg) from e
    executions = data.get("executions", [])
    wb = Workbook()
    ws = wb.active
    ws.title = "Comparison"
    headers = [
        "Execution ID",
        "Run Date",
        "Strategy",
        "Total Return (%)",
        "Delta TR",
        "Delta TR (%)",
        "Sharpe",
        "Delta Sharpe",
        "Delta Sharpe (%)",
        "Max DD (%)",
        "Delta DD",
        "Delta DD (%)",
        "Win Rate (%)",
        "Delta WR",
        "Delta WR (%)",
        "Ann. Return (%)",
    ]
    ws.append(headers)
    for ex in executions:
        m = ex["metrics"]
        d = ex["deltas"] or {k: 0 for k in ("total_return", "sharpe_ratio", "max_drawdown", "win_rate")}
        dp = ex["deltas_pct"] or {k: 0 for k in ("total_return", "sharpe_ratio", "max_drawdown", "win_rate")}
        ws.append(
            [
                ex["id"],
                ex["run_date"],
                ex.get("strategy_name") or "",
                m["total_return"],
                d["total_return"],
                dp["total_return"],
                m["sharpe_ratio"],
                d["sharpe_ratio"],
                dp["sharpe_ratio"],
                m["max_drawdown"],
                d["max_drawdown"],
                dp["max_drawdown"],
                m["win_rate"],
                d["win_rate"],
                dp["win_rate"],
                m.get("annualized_return", ""),
            ]
        )
    buf = BytesIO()
    wb.save(buf)
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=comparison_export.xlsx"},
    )

