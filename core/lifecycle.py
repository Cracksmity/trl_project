"""
Data lifecycle: cache clearing, execution deletion, analytics strategy exclusions.
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from sqlalchemy.orm import Session

from core.strategy_names import strategy_display_name
from db.models import Backtest, PerformanceMetrics

# Project-relative roots (cwd = project root when API runs)
CACHE_DIR = os.path.join("data", "db", "cache")
PARTITIONS_DIR = os.path.join("data", "db", "partitions")
TEMP_DIR = os.path.join("data", "db", "temp")
RESULTS_DIR = os.path.join("data", "results")
META_PATH = os.path.join("data", "db", "lifecycle_meta.json")

TICKER_RE = re.compile(r"^[A-Za-z0-9_]+$")
CACHE_BASENAME_RE = re.compile(r"^[A-Za-z0-9_]+_latest\.parquet$", re.IGNORECASE)
STALE_TMP_AGE_SEC = 600  # 10 min — do not delete fresher .parquet.tmp

ALLOWED_ROOTS = (CACHE_DIR, PARTITIONS_DIR, TEMP_DIR, RESULTS_DIR)


@dataclass
class FileOp:
    path: str
    kind: str
    error: Optional[str] = None


@dataclass
class ClearCacheResult:
    success: bool
    target: str
    deleted: List[Dict[str, str]] = field(default_factory=list)
    failed: List[Dict[str, str]] = field(default_factory=list)
    include_partitions: bool = False
    include_temp: bool = False
    error: Optional[str] = None


@dataclass
class DeleteExecutionResult:
    success: bool
    deleted_id: Optional[int] = None
    files_removed: List[str] = field(default_factory=list)
    files_failed: List[Dict[str, str]] = field(default_factory=list)
    error: Optional[str] = None


@dataclass
class BulkDeleteResult:
    success: bool
    deleted_ids: List[int] = field(default_factory=list)
    files_removed: List[str] = field(default_factory=list)
    files_failed: List[Dict[str, str]] = field(default_factory=list)
    error: Optional[str] = None


def _project_root() -> str:
    return os.path.abspath(os.getcwd())


def _resolve_under_root(path: str, root: str) -> Optional[str]:
    """Return absolute path if it stays under root; else None."""
    root_abs = os.path.abspath(root)
    path_abs = os.path.abspath(path)
    try:
        common = os.path.commonpath([root_abs, path_abs])
    except ValueError:
        return None
    if common != root_abs:
        return None
    return path_abs


def normalize_cache_target(target: Optional[str]) -> Tuple[str, Optional[str]]:
    """
    Returns (mode, ticker) where mode is 'all' or 'single'.
    ticker is uppercase symbol without _latest.parquet for single mode.
    """
    if target is None or str(target).strip() in ("", "*"):
        return "all", None
    raw = str(target).strip()
    if ".." in raw or os.path.isabs(raw):
        raise ValueError("Invalid cache target.")
    base = os.path.basename(raw.replace("\\", "/"))
    if base.lower().endswith("_latest.parquet"):
        base = base[: -len("_latest.parquet")]
    ticker = base.upper()
    if not TICKER_RE.match(ticker):
        raise ValueError(f"Invalid ticker or cache name: {target!r}")
    return "single", ticker


def safe_unlink(path: str, retries: int = 5) -> Tuple[bool, Optional[str]]:
    if not path or not os.path.exists(path):
        return True, None
    if not any(_resolve_under_root(path, r) for r in ALLOWED_ROOTS):
        return False, "path not allowed"
    last_err: Optional[str] = None
    for attempt in range(retries):
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.unlink(path)
            return True, None
        except PermissionError as e:
            last_err = str(e)
        except OSError as e:
            last_err = str(e)
            if getattr(e, "winerror", None) not in (None, 32, 33):
                break
        if attempt < retries - 1:
            time.sleep(0.05 * (2**attempt))
    return False, last_err or "delete failed"


def _maybe_remove_stale_tmp(path: str) -> Tuple[bool, Optional[str]]:
    if not path.endswith(".parquet.tmp"):
        return False, "not a tmp file"
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError:
        return False, "stat failed"
    if age < STALE_TMP_AGE_SEC:
        return False, "tmp file too new"
    return safe_unlink(path)


def _collect_cache_files(mode: str, ticker: Optional[str]) -> List[Tuple[str, str]]:
    """List of (absolute_path, kind)."""
    out: List[Tuple[str, str]] = []
    cache_root = os.path.abspath(CACHE_DIR)
    if not os.path.isdir(cache_root):
        return out
    for name in os.listdir(cache_root):
        low = name.lower()
        if low.endswith(".parquet.tmp"):
            full = os.path.join(cache_root, name)
            ok, _ = _maybe_remove_stale_tmp(full)
            if ok:
                out.append((full, "cache_tmp"))
            continue
        if not low.endswith(".parquet"):
            continue
        if mode == "single" and ticker:
            expected = f"{ticker}_latest.parquet"
            if name.upper() != expected.upper():
                continue
        out.append((os.path.join(cache_root, name), "cache"))
    return out


def _collect_partition_dirs(mode: str, ticker: Optional[str]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    part_root = os.path.abspath(PARTITIONS_DIR)
    if not os.path.isdir(part_root):
        return out
    if mode == "all":
        for name in os.listdir(part_root):
            sub = os.path.join(part_root, name)
            if os.path.isdir(sub):
                out.append((sub, "partitions"))
    elif ticker:
        sub = os.path.join(part_root, ticker)
        if os.path.isdir(sub):
            out.append((sub, "partitions"))
    return out


def _collect_temp_files(mode: str, ticker: Optional[str]) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    temp_root = os.path.abspath(TEMP_DIR)
    if not os.path.isdir(temp_root):
        return out
    for name in os.listdir(temp_root):
        if name == ".gitkeep":
            continue
        full = os.path.join(temp_root, name)
        if mode == "single" and ticker and not name.upper().startswith(ticker.upper()):
            continue
        out.append((full, "temp"))
    return out


def clear_cache(
    target: Optional[str] = None,
    *,
    include_partitions: bool = False,
    include_temp: bool = False,
) -> ClearCacheResult:
    try:
        mode, ticker = normalize_cache_target(target)
    except ValueError as e:
        return ClearCacheResult(success=False, target=str(target or "*"), error=str(e))

    display_target = "*" if mode == "all" else (ticker or "*")
    deleted: List[Dict[str, str]] = []
    failed: List[Dict[str, str]] = []

    to_remove: List[Tuple[str, str]] = _collect_cache_files(mode, ticker)
    if include_partitions:
        to_remove.extend(_collect_partition_dirs(mode, ticker))
    if include_temp:
        to_remove.extend(_collect_temp_files(mode, ticker))

    for path, kind in to_remove:
        ok, err = safe_unlink(path)
        rel = path.replace("\\", "/")
        if ok:
            deleted.append({"path": rel, "kind": kind})
        else:
            failed.append({"path": rel, "kind": kind, "error": err or "unknown"})

    return ClearCacheResult(
        success=len(failed) == 0 or len(deleted) > 0,
        target=display_target,
        deleted=deleted,
        failed=failed,
        include_partitions=include_partitions,
        include_temp=include_temp,
    )


def validate_cache_basename(cache_name: str) -> str:
    base = os.path.basename(cache_name.replace("\\", "/"))
    if ".." in base or not CACHE_BASENAME_RE.match(base):
        raise ValueError("Invalid cache file name.")
    return base


def _execution_artifact_paths(execution_id: int, pm: Optional[PerformanceMetrics]) -> List[str]:
    paths: List[str] = []
    if pm:
        for attr in ("equity_curve_path", "trade_log_path"):
            p = getattr(pm, attr, None)
            if p and os.path.isfile(p):
                paths.append(p)
    pattern = os.path.join(RESULTS_DIR, f"exec_{execution_id}_*")
    for p in glob.glob(pattern):
        if p not in paths:
            paths.append(p)
    return paths


def delete_execution(session: Session, execution_id: int) -> DeleteExecutionResult:
    bt = session.get(Backtest, execution_id)
    if not bt:
        return DeleteExecutionResult(success=False, error="Backtest not found")

    pm = session.query(PerformanceMetrics).filter(PerformanceMetrics.backtest_id == execution_id).first()
    paths = _execution_artifact_paths(execution_id, pm)
    files_removed: List[str] = []
    files_failed: List[Dict[str, str]] = []

    for p in paths:
        ok, err = safe_unlink(p)
        rel = p.replace("\\", "/")
        if ok:
            files_removed.append(rel)
        else:
            files_failed.append({"path": rel, "error": err or "unknown"})

    session.delete(bt)
    session.commit()

    return DeleteExecutionResult(
        success=True,
        deleted_id=execution_id,
        files_removed=files_removed,
        files_failed=files_failed,
    )


def clear_all_executions(session: Session, *, confirmed: bool) -> BulkDeleteResult:
    if not confirmed:
        return BulkDeleteResult(success=False, error="confirm=true is required")

    ids = [row[0] for row in session.query(Backtest.id).all()]
    deleted_ids: List[int] = []
    files_removed: List[str] = []
    files_failed: List[Dict[str, str]] = []

    for eid in ids:
        res = delete_execution(session, eid)
        if res.success and res.deleted_id is not None:
            deleted_ids.append(res.deleted_id)
            files_removed.extend(res.files_removed)
            files_failed.extend(res.files_failed)

    return BulkDeleteResult(
        success=True,
        deleted_ids=deleted_ids,
        files_removed=files_removed,
        files_failed=files_failed,
    )


def _backtests_for_display_name(session: Session, display_name: str) -> List[Backtest]:
    all_bt = session.query(Backtest).all()
    return [bt for bt in all_bt if strategy_display_name(bt.strategy_name or "") == display_name]


def delete_executions_by_strategy(
    session: Session, display_name: str, *, confirmed: bool
) -> BulkDeleteResult:
    if not confirmed:
        return BulkDeleteResult(success=False, error="confirm=true is required")

    targets = _backtests_for_display_name(session, display_name.strip())
    if not targets:
        return BulkDeleteResult(success=False, error=f"No runs found for strategy '{display_name}'")

    deleted_ids: List[int] = []
    files_removed: List[str] = []
    files_failed: List[Dict[str, str]] = []

    for bt in targets:
        res = delete_execution(session, bt.id)
        if res.success and res.deleted_id is not None:
            deleted_ids.append(res.deleted_id)
            files_removed.extend(res.files_removed)
            files_failed.extend(res.files_failed)

    unexclude_strategy(display_name)

    return BulkDeleteResult(
        success=True,
        deleted_ids=deleted_ids,
        files_removed=files_removed,
        files_failed=files_failed,
    )


def load_lifecycle_meta() -> dict:
    os.makedirs(os.path.dirname(META_PATH), exist_ok=True)
    if not os.path.isfile(META_PATH):
        return {"analytics_excluded_strategies": []}
    try:
        with open(META_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError):
        return {"analytics_excluded_strategies": []}
    if not isinstance(data, dict):
        return {"analytics_excluded_strategies": []}
    excl = data.get("analytics_excluded_strategies", [])
    if not isinstance(excl, list):
        excl = []
    data["analytics_excluded_strategies"] = [str(x) for x in excl]
    return data


def _save_lifecycle_meta(data: dict) -> None:
    os.makedirs(os.path.dirname(META_PATH), exist_ok=True)
    with open(META_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def get_excluded_strategies() -> Set[str]:
    return set(load_lifecycle_meta().get("analytics_excluded_strategies", []))


def exclude_strategy(display_name: str) -> None:
    name = display_name.strip()
    if not name:
        raise ValueError("display_name is required")
    data = load_lifecycle_meta()
    excl = list(data.get("analytics_excluded_strategies", []))
    if name not in excl:
        excl.append(name)
    data["analytics_excluded_strategies"] = excl
    _save_lifecycle_meta(data)


def unexclude_strategy(display_name: str) -> None:
    name = display_name.strip()
    data = load_lifecycle_meta()
    excl = [x for x in data.get("analytics_excluded_strategies", []) if x != name]
    data["analytics_excluded_strategies"] = excl
    _save_lifecycle_meta(data)


def list_portfolio_strategies(session: Session) -> List[Dict[str, Any]]:
    rows = (
        session.query(Backtest)
        .order_by(Backtest.run_date.desc())
        .all()
    )
    excluded = get_excluded_strategies()
    counts: Dict[str, int] = {}
    for bt in rows:
        key = strategy_display_name(bt.strategy_name or "")
        counts[key] = counts.get(key, 0) + 1
    return [
        {
            "display_name": name,
            "run_count": counts[name],
            "excluded": name in excluded,
        }
        for name in sorted(counts.keys())
    ]


def lifecycle_result_to_dict(obj: Any) -> Dict[str, Any]:
    if hasattr(obj, "__dataclass_fields__"):
        d = {}
        for k in obj.__dataclass_fields__:
            v = getattr(obj, k)
            d[k] = v
        return d
    return dict(obj)
