"""Unit tests for core.lifecycle cache clearing and path safety."""
import os
import tempfile
from pathlib import Path

import pytest

from core import lifecycle as lc


@pytest.fixture()
def lifecycle_dirs(monkeypatch, tmp_path):
    cache = tmp_path / "cache"
    parts = tmp_path / "partitions"
    temp = tmp_path / "temp"
    results = tmp_path / "results"
    meta = tmp_path / "lifecycle_meta.json"
    for d in (cache, parts, temp, results):
        d.mkdir(parents=True)
    (cache / "BTCUSDT_latest.parquet").write_bytes(b"parquet")
    (cache / "ETHUSDT_latest.parquet").write_bytes(b"parquet")
    (parts / "BTCUSDT").mkdir()
    (parts / "BTCUSDT" / "2024.parquet").write_bytes(b"p")
    (temp / "upload.csv").write_text("a,b\n1,2\n")
    monkeypatch.setattr(lc, "CACHE_DIR", str(cache))
    monkeypatch.setattr(lc, "PARTITIONS_DIR", str(parts))
    monkeypatch.setattr(lc, "TEMP_DIR", str(temp))
    monkeypatch.setattr(lc, "RESULTS_DIR", str(results))
    monkeypatch.setattr(lc, "META_PATH", str(meta))
    monkeypatch.setattr(lc, "ALLOWED_ROOTS", (str(cache), str(parts), str(temp), str(results)))
    return {"cache": cache, "parts": parts, "temp": temp, "results": results, "meta": meta}


def test_normalize_cache_target_all():
    mode, ticker = lc.normalize_cache_target("*")
    assert mode == "all"
    assert ticker is None


def test_normalize_cache_target_single():
    mode, ticker = lc.normalize_cache_target("btcusdt_latest.parquet")
    assert mode == "single"
    assert ticker == "BTCUSDT"


def test_normalize_cache_target_rejects_traversal():
    with pytest.raises(ValueError):
        lc.normalize_cache_target("../etc/passwd")


def test_clear_cache_single_file(lifecycle_dirs):
    cache = lifecycle_dirs["cache"]
    result = lc.clear_cache("BTCUSDT", include_partitions=False, include_temp=False)
    assert result.success
    assert not (cache / "BTCUSDT_latest.parquet").exists()
    assert (cache / "ETHUSDT_latest.parquet").exists()


def test_clear_cache_all_with_partitions_and_temp(lifecycle_dirs):
    result = lc.clear_cache("*", include_partitions=True, include_temp=True)
    assert result.success
    assert list(lifecycle_dirs["cache"].glob("*.parquet")) == []
    assert not lifecycle_dirs["parts"].joinpath("BTCUSDT").exists()
    assert list(lifecycle_dirs["temp"].iterdir()) == []


def test_validate_cache_basename():
    assert lc.validate_cache_basename("FOO_latest.parquet") == "FOO_latest.parquet"
    with pytest.raises(ValueError):
        lc.validate_cache_basename("../../secret.parquet")


def test_safe_unlink_rejects_outside_roots(monkeypatch, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    monkeypatch.setattr(lc, "ALLOWED_ROOTS", (str(tmp_path / "allowed"),))
    ok, err = lc.safe_unlink(str(outside))
    assert not ok
    assert err == "path not allowed"
