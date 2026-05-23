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
from pathlib import Path
from io import BytesIO, StringIO
from typing import Any, Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Query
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
from core.ai_strategy_prompt import (
    GenerateAiStrategyRequest,
    build_chat_messages,
    resolve_mode,
)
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
<html lang="en"><head><meta charset="utf-8"/><title>Export failed</title>
<style>body{{font-family:system-ui,sans-serif;max-width:560px;margin:48px auto;padding:24px;color:#333}}</style>
</head><body><h1>Report export failed</h1><p>Backtest ID: {safe_id}</p><p>{safe_msg}</p></body></html>"""


def _render_backtest_report_html(bt: Backtest, pm: PerformanceMetrics, trades: List[Trade]) -> str:
    display_ticker = html.escape(_display_ticker_for_export(bt))
    strat = html.escape(str(bt.strategy_name or "Strategy"))
    run_dt = html.escape(str(bt.run_date) if bt.run_date else "—")
    title_esc = html.escape(f"TRL Report #{bt.id}")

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
                <h2>Run configuration</h2>
                <pre class="config-pre">{cfg_preview}</pre>
            </section>
            """
        except json.JSONDecodeError:
            config_block = ""

    trades_rows = ""
    for t in trades[-20:]:
        trades_rows += (
            "<tr>"
            f"<td>{html.escape(str(t.exit_time) if t.exit_time is not None else '—')}</td>"
            f"<td>{html.escape(str(t.trade_type) if t.trade_type is not None else '—')}</td>"
            f"<td>{html.escape(str(t.exit_price) if t.exit_price is not None else '—')}</td>"
            f"<td>{html.escape(str(t.pnl) if t.pnl is not None else '—')}</td>"
            "</tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="utf-8"/>
    <meta name="viewport" content="width=device-width, initial-scale=1"/>
    <title>{title_esc}</title>
    <style>
        :root {{
            --bg: #f0f2f5;
            --surface: #ffffff;
            --text: #1a1d21;
            --muted: #5c6570;
            --accent: #2563eb;
            --accent-soft: #eff6ff;
            --border: #e2e6eb;
            --radius: 12px;
            --shadow: 0 1px 3px rgba(0,0,0,.08), 0 4px 12px rgba(0,0,0,.04);
        }}
        * {{ box-sizing: border-box; }}
        body {{
            font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif;
            margin: 0;
            background: var(--bg);
            color: var(--text);
            line-height: 1.5;
        }}
        .wrap {{ max-width: 960px; margin: 0 auto; padding: 32px 20px 48px; }}
        .hero {{
            background: linear-gradient(135deg, var(--surface) 0%, var(--accent-soft) 100%);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 28px 32px;
            box-shadow: var(--shadow);
            margin-bottom: 28px;
        }}
        .hero-top {{ display: flex; flex-wrap: wrap; align-items: flex-start; justify-content: space-between; gap: 16px; }}
        .brand {{ font-size: 0.85rem; font-weight: 600; letter-spacing: 0.04em; color: var(--muted); text-transform: uppercase; }}
        .ticker-pill {{
            display: inline-block;
            font-size: 1.75rem;
            font-weight: 700;
            letter-spacing: -0.02em;
            background: var(--surface);
            color: var(--accent);
            padding: 10px 18px;
            border-radius: 10px;
            border: 2px solid var(--accent);
            box-shadow: var(--shadow);
        }}
        .hero-meta {{ color: var(--muted); font-size: 0.95rem; margin-top: 12px; }}
        .hero-meta strong {{ color: var(--text); }}
        .panel {{
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: var(--radius);
            padding: 24px 28px;
            margin-bottom: 24px;
            box-shadow: var(--shadow);
        }}
        .panel h2 {{
            margin: 0 0 18px;
            font-size: 1.1rem;
            font-weight: 600;
            color: var(--text);
        }}
        .metrics-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
            gap: 14px;
        }}
        .metric {{
            background: var(--accent-soft);
            border: 1px solid var(--border);
            border-radius: 10px;
            padding: 14px 16px;
        }}
        .metric-label {{
            display: block;
            font-size: 0.75rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--muted);
            margin-bottom: 6px;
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
            gap: 24px;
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
        table {{ width: 100%; border-collapse: collapse; font-size: 0.9rem; }}
        th, td {{ padding: 12px 14px; text-align: left; border-bottom: 1px solid var(--border); }}
        th {{
            background: #f8fafc;
            font-weight: 600;
            font-size: 0.75rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: var(--muted);
        }}
        tbody tr:hover {{ background: #fafbfc; }}
        .config-pre {{
            white-space: pre-wrap;
            word-break: break-word;
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 12px;
            line-height: 1.45;
            max-height: 420px;
            overflow: auto;
            margin: 0;
            padding: 16px;
            background: #f8fafc;
            border-radius: 8px;
            border: 1px solid var(--border);
        }}
    </style>
</head>
<body>
    <div class="wrap">
        <header class="hero">
            <div class="hero-top">
                <div>
                    <div class="brand">Trading Research Lab</div>
                    <h1 style="margin:8px 0 0;font-size:1.35rem;font-weight:600">Performance report</h1>
                    <p class="hero-meta">
                        Execution <strong>#{bt.id}</strong>
                        · Strategy <strong>{strat}</strong><br/>
                        Run date <strong>{run_dt}</strong>
                    </p>
                </div>
                <div class="ticker-pill" title="Instrument">{display_ticker}</div>
            </div>
        </header>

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
            <h2>Recent trades (last 20)</h2>
            <table>
                <thead>
                    <tr><th>Time</th><th>Action</th><th>Exit price</th><th>PnL</th></tr>
                </thead>
                <tbody>{trades_rows}</tbody>
            </table>
        </section>
        {config_block}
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


def _strip_markdown_code_fences(raw: str) -> str:
    """Remove accidental ``` / ```python wrappers from model output."""
    if not raw:
        return ""
    s = raw.strip()
    if not s.startswith("```"):
        return s
    newline = s.find("\n")
    if newline == -1:
        return s[3:].replace("`", "").strip()
    body = s[newline + 1 :]
    if body.rstrip().endswith("```"):
        body = body.rstrip()[:-3].rstrip()
    return body.strip()


_ALLOWED_AI_INIT_PARAMS = {"short_window", "long_window", "rsi_period"}


def _validate_ai_strategy_compat(code: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Parse generated code and verify it conforms to the optimizer-compatible contract.
    Returns (class_name, error_message). class_name is set only when code is compatible.
    """
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return None, f"Generated code has a syntax error ({e.msg} at line {e.lineno})."

    strategy_class: Optional[ast.ClassDef] = None
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and any(
            isinstance(b, ast.Name) and b.id == "Strategy" for b in node.bases
        ):
            strategy_class = node
            break
    if strategy_class is None:
        return None, "Generated code does not define a class inheriting from Strategy."

    methods = {n.name for n in strategy_class.body if isinstance(n, ast.FunctionDef)}
    missing = {"__init__", "generate_signals", "set_parameters"} - methods
    if missing:
        return None, f"Generated class is missing required methods: {sorted(missing)}."

    init_method = next(
        n for n in strategy_class.body
        if isinstance(n, ast.FunctionDef) and n.name == "__init__"
    )
    init_params = [a.arg for a in init_method.args.args if a.arg != "self"]
    extras = [p for p in init_params if p not in _ALLOWED_AI_INIT_PARAMS]
    if extras:
        return None, (
            f"Generated strategy uses unsupported __init__ parameters: {extras}. "
            f"Only {sorted(_ALLOWED_AI_INIT_PARAMS)} are allowed for optimizer compatibility. "
            "Click Generate AI Strategy again."
        )
    has_windows = {"short_window", "long_window"}.issubset(init_params)
    has_rsi = "rsi_period" in init_params
    if not (has_windows or has_rsi):
        return None, (
            "Generated strategy must accept either (short_window, long_window) or (rsi_period). "
            "Click Generate AI Strategy again."
        )
    if not strategy_class.name.endswith("Strategy"):
        return None, (
            f"Generated class name '{strategy_class.name}' must end with 'Strategy'. "
            "Click Generate AI Strategy again."
        )
    return strategy_class.name, None


MAX_AI_STRATEGY_RETRIES = 3


def _ast_repair_user_message(compat_error: str) -> str:
    return (
        f"Your previous generated code failed AST validation with this error: {compat_error}. "
        "Please rewrite the code to fix this specific issue, ensuring you strictly follow "
        "the parameter whitelist and class structure rules."
    )


def _generate_ai_strategy_with_repair(
    client: OpenAI,
    model: str,
    messages: List[Dict[str, str]],
) -> Dict[str, Any]:
    """
    Run up to MAX_AI_STRATEGY_RETRIES OpenAI completions with AST-guided repair messages.
    Returns a dict with success, and on success: code, class_name, attempts.
    On failure: error, attempts, and optionally code from the last attempt.
    """
    messages = list(messages)
    last_code: Optional[str] = None
    last_error: Optional[str] = None

    for attempt in range(1, MAX_AI_STRATEGY_RETRIES + 1):
        try:
            completion = client.chat.completions.create(
                model=model,
                messages=messages,
            )
            raw = completion.choices[0].message.content
        except RateLimitError as e:
            return {
                "success": False,
                "error": f"OpenAI rate limit: {e}",
                "attempts": attempt,
            }
        except (APITimeoutError, APIConnectionError) as e:
            return {
                "success": False,
                "error": f"OpenAI connection error: {e}",
                "attempts": attempt,
            }
        except Exception as e:
            logger.exception("generate_ai_strategy OpenAI call failed: %s", e)
            return {
                "success": False,
                "error": f"OpenAI request failed: {e}",
                "attempts": attempt,
            }

        if raw is None or not str(raw).strip():
            last_error = (
                "OpenAI returned empty content. Try again or change OPENAI_MODEL."
            )
            if attempt < MAX_AI_STRATEGY_RETRIES:
                messages.append(
                    {"role": "user", "content": _ast_repair_user_message(last_error)}
                )
                continue
            break

        code = _strip_markdown_code_fences(str(raw))
        last_code = code
        class_name, compat_error = _validate_ai_strategy_compat(code)
        if compat_error is None:
            return {
                "success": True,
                "code": code,
                "class_name": class_name,
                "attempts": attempt,
            }

        last_error = compat_error
        if attempt < MAX_AI_STRATEGY_RETRIES:
            messages.append({"role": "assistant", "content": code})
            messages.append(
                {"role": "user", "content": _ast_repair_user_message(compat_error)}
            )

    error_msg = (
        f"Could not generate a compatible strategy after {MAX_AI_STRATEGY_RETRIES} "
        f"attempts. Last error: {last_error or 'unknown'}"
    )
    result: Dict[str, Any] = {
        "success": False,
        "error": error_msg,
        "attempts": MAX_AI_STRATEGY_RETRIES,
    }
    if last_code is not None:
        result["code"] = last_code
    return result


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


@app.post("/api/generate_ai_strategy")
def generate_ai_strategy(req: GenerateAiStrategyRequest):
    """
    Uses OpenAI to synthesize Strategy-subclass Python code for the Strategy Lab editor.

    =========================================================================
    *** OPENAI API KEY — YOU MUST CONFIGURE THIS YOURSELF ***
    Set the environment variable OPENAI_API_KEY before starting the API server
    (e.g. PowerShell: $env:OPENAI_API_KEY = "sk-..." ; uvicorn ...).
    Do NOT paste real keys into source code or commit them to git.
    Optional: OPENAI_MODEL selects the chat model (see OpenAI docs for IDs available on your account).
    =========================================================================
    """
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        return JSONResponse(
            status_code=503,
            content={
                "success": False,
                "error": (
                    "OPENAI_API_KEY is not set on the server. "
                    "Add your API key to the environment and restart the API."
                ),
            },
        )

    model = (req.model or os.getenv("OPENAI_MODEL") or "gpt-5.5").strip()
    prompt_mode = resolve_mode(req)
    messages = build_chat_messages(req)

    try:
        client = OpenAI(api_key=api_key)
        outcome = _generate_ai_strategy_with_repair(client, model, messages)
    except Exception as e:
        logger.exception("generate_ai_strategy failed: %s", e)
        return JSONResponse(
            content={"success": False, "error": f"OpenAI request failed: {e}"},
        )

    if outcome["success"]:
        return JSONResponse(
            content={
                "success": True,
                "code": outcome["code"],
                "class_name": outcome["class_name"],
                "prompt_mode": prompt_mode,
                "attempts": outcome["attempts"],
            }
        )

    content: Dict[str, Any] = {
        "success": False,
        "error": outcome["error"],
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
async def dataset_preview(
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
            file.file.seek(0)
            raw_df = pd.read_csv(file.file)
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
async def run_backtest(
    strategy_code: str = Form(""),
    train_ratio: float = Form(0.75),
    mode: str = Form("OPTIMIZE"),
    initial_capital: float = Form(10000.0),
    short_window: int = Form(50),
    long_window: int = Form(200),
    opt_short_min: int = Form(10),
    opt_short_max: int = Form(100),
    opt_short_step: int = Form(10),
    opt_long_min: int = Form(100),
    opt_long_max: int = Form(300),
    opt_long_step: int = Form(20),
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
    ticker: str = Form(""),
    cache_file: str = Form(""),
    start_date: str = Form(""),
    end_date: str = Form(""),
    fail_on_irregular_intervals: bool = Form(False),
    file: UploadFile = File(None)
):
    try:
        resolved_cache_selection = ""
        filepath = "data/dummy_internal.csv"
        os.makedirs("data", exist_ok=True)

        dh = DataHandler(max_close_jump_pct=1.0, fail_on_irregular_intervals=fail_on_irregular_intervals)

        ticker_arg = (ticker or "").strip()
        if file is not None and file.filename:
            file.file.seek(0)
            raw_df = pd.read_csv(file.file)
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
            min_required_bars = max(int(long_window), 50)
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
                ss = max(int(opt_short_step), 1)
                ls = max(int(opt_long_step), 1)
                space = {
                    "short_window": range(int(opt_short_min), int(opt_short_max), ss),
                    "long_window": range(int(opt_long_min), int(opt_long_max), ls),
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

        logger.info("[Backtest] Execution mode=%s rows_to_process=%s", mode_label, len(backtest_data))
            
        # 5. Out of Sample Run
        final_balance = engine.run_simulation(backtest_data)
        
        # 6. Metrics & Reporting
        rg = ReportGenerator(engine.equity_curve, initial_capital=initial_capital, trade_log=engine.trade_log)
        metrics = rg.calculate_metrics()

        resolved_ticker = _resolve_backtest_ticker_for_save(dh, ticker_arg, filepath)

        run_config = {
            "config_version": 1,
            "strategy_class": StrategyClass.__name__,
            "strategy_code": strategy_code,
            "mode": mode,
            "train_ratio": train_ratio,
            "initial_capital": initial_capital,
            "short_window": short_window,
            "long_window": long_window,
            "opt_short_min": opt_short_min,
            "opt_short_max": opt_short_max,
            "opt_short_step": opt_short_step,
            "opt_long_min": opt_long_min,
            "opt_long_max": opt_long_max,
            "opt_long_step": opt_long_step,
            "fee_rate": fee_rate,
            "commission_rate": commission_rate,
            "slippage_pct": slippage_pct,
            "stop_loss_pct": stop_loss_pct,
            "take_profit_pct": take_profit_pct,
            "hard_stop_loss_pct": hard_stop_loss_pct,
            "position_size_fraction": position_size_fraction,
            "use_regime_filter": use_regime_filter,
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
                run_date=datetime.datetime.utcnow(),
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
    try:
        exclude_strategy(req.display_name)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    logger.info("excluded strategy from analytics: %s", req.display_name)
    return JSONResponse(content={"success": True, "display_name": req.display_name.strip()})


@app.delete("/api/strategies/exclude/{display_name}")
def delete_exclude_strategy(display_name: str):
    unexclude_strategy(display_name)
    logger.info("unexcluded strategy from analytics: %s", display_name)
    return JSONResponse(content={"success": True, "display_name": display_name})


@app.delete("/api/strategies/{display_name}/runs")
def delete_strategy_runs(display_name: str, confirm: bool = Query(False)):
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
            temp_paths: List[str] = []
            for upload in uploads:
                safe_name = os.path.basename(upload.filename)
                temp_path = os.path.join("data/db/temp", f"{uuid.uuid4().hex}_{safe_name}")
                content = await upload.read()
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
    except Exception as e:
        logger.exception("Ingestion pipeline failed: %s", e)
        return JSONResponse(content={"status": "ERROR", "message": str(e)})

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

