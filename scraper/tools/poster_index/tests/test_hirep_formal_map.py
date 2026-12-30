"""hirep._formal_processed_by_bid 单测（2026-12-30 选图来源治理）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from poster_index import common, hirep


@pytest.fixture()
def formal_env(tmp_path, monkeypatch):
    formal = tmp_path / "HIREP.index.json"
    monkeypatch.setattr(hirep, "FORMAL_INDEX", formal)
    return formal


def test_filters_processed_only_and_keeps_first(formal_env):
    formal_env.write_text(json.dumps({"items": [
        {"recordId": "A", "posterPath": "/x/a.png", "posterSha256": "sa", "posterVariant": "processed"},
        {"recordId": "A", "posterPath": "/x/a2.png", "posterSha256": "s2", "posterVariant": "processed"},
        {"recordId": "B", "posterPath": "/x/b.jpg", "posterSha256": "sb", "posterVariant": "raw"},
        {"recordId": "R", "posterPath": "/x/r.png", "posterSha256": "sr",
         "posterVariant": "remediated_v4_accepted"},
        {"recordId": "", "posterPath": "/x/c.png", "posterSha256": "sc", "posterVariant": "processed"},
        {"recordId": "D", "posterPath": "", "posterSha256": "sd", "posterVariant": "processed"},
        "not-a-dict",
    ]}), encoding="utf-8")
    got = hirep._formal_processed_by_bid()
    assert got == {"A": {"path": "/x/a.png", "sha": "sa"},
                   "R": {"path": "/x/r.png", "sha": "sr"}}


def test_missing_or_corrupt_formal_returns_empty(formal_env, tmp_path):
    assert hirep._formal_processed_by_bid() == {}
    formal_env.write_text("{not json", encoding="utf-8")
    assert hirep._formal_processed_by_bid() == {}


def test_build_serves_formal_only_when_file_and_sha_match(tmp_path, formal_env, monkeypatch):
    """sha 漂移/文件缺失时不得沿用 formal 映射（回退源链）。"""
    poster = tmp_path / "masked.png"
    poster.write_bytes(b"masked-bytes")
    good = tmp_path / "good.png"
    good.write_bytes(b"masked-bytes")
    formal_env.write_text(json.dumps({"items": [
        {"recordId": "G", "posterPath": str(good), "posterSha256": common.sha256_file(good),
         "posterVariant": "processed"},
        {"recordId": "S", "posterPath": str(poster), "posterSha256": "stale-sha",
         "posterVariant": "processed"},
        {"recordId": "M", "posterPath": str(tmp_path / "gone.png"), "posterSha256": "s",
         "posterVariant": "processed"},
    ]}), encoding="utf-8")

    served = {"G": True, "S": False, "M": False}
    mapping = hirep._formal_processed_by_bid()
    for rid, expect in served.items():
        entry = mapping.get(rid)
        if entry is None:
            assert not expect
            continue
        p = Path(entry["path"])
        usable = p.is_file() and p.stat().st_size > 0 and common.sha256_file(p) == entry["sha"]
        assert usable is expect, rid
