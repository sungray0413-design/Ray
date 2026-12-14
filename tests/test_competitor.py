"""競頻計算的單元測試：快照差值、上一期、排名。"""
from datetime import date

import pandas as pd
import pytest

from core import competitor_yt as cy
from tests.conftest import CHANNELS


@pytest.mark.parametrize("iso, sec", [
    ("PT45S", 45), ("PT3M", 180), ("PT1H2M3S", 3723), ("P1DT1S", 86401), ("", 0), ("garbage", 0),
])
def test_parse_duration(iso, sec):
    assert cy.parse_duration(iso) == sec


def test_base_name_and_norm():
    assert cy.base_name("台灣大搜索(中天社會頻道)") == "台灣大搜索"
    assert cy.base_name("ABC｜新聞") == "ABC"
    assert cy.norm("TVBS 新聞") == cy.norm("tvbs新聞")


@pytest.mark.parametrize("start, end, expected", [
    (date(2026, 11, 1), date(2026, 11, 30), (date(2026, 10, 1), date(2026, 10, 31))),   # 整月 → 上個月
    (date(2026, 1, 1), date(2026, 1, 31), (date(2025, 12, 1), date(2025, 12, 31))),     # 跨年
    (date(2026, 12, 1), date(2026, 12, 31), (date(2026, 11, 1), date(2026, 11, 30))),   # 12 月
    (date(2026, 11, 8), date(2026, 11, 14), (date(2026, 11, 1), date(2026, 11, 7))),    # 7 天 → 前 7 天
])
def test_prev_range(start, end, expected):
    assert cy.prev_range(start, end) == expected


def test_compute_range_snapshot_diff(fake_db):
    df, info = cy.compute_range(date(2026, 11, 1), date(2026, 11, 30))
    assert info["mode"] == "快照差值"
    assert len(df) == 120 and info["excluded"] == 0
    # 10 月發布（有 11/1 基準）：觀看 = 12/1 − 11/1 = 5000*(k+1)
    v0 = df.set_index("video").loc["v0000", "views"]
    assert v0 == 5000
    # 11 月發布（沒有基準，但在區間內發布 → 基準 0）：觀看 = 12/1 的累計值
    v20 = df.set_index("video").loc["v0020", "views"]
    assert v20 == 1000 * 20 + 5000 * 21
    assert set(df["format"]) == {"VOD", "SHORTS"}


def test_compute_range_without_snapshots(fake_db):
    df, info = cy.compute_range(date(2026, 6, 1), date(2026, 6, 30))
    assert info["mode"] == "無資料" and df.empty


def test_channel_totals_and_ranking(fake_db):
    start, end = date(2026, 11, 1), date(2026, 11, 30)
    ids = [c[0] for c in CHANNELS]
    tot = cy.channel_totals(start, end, ids)
    assert (tot == 900_000).all() and len(tot) == 3

    df, _ = cy.compute_range(start, end, ids)
    meta = cy.channel_meta()
    rank = cy.channel_ranking(df, meta, ch_totals=tot)
    assert list(rank["分類"].unique()) == ["綜合新聞類", "娛樂類"]
    assert (rank["資料來源"] == "頻道整體").all()
    assert rank.groupby("分類")["項次"].apply(list).to_dict() == {"綜合新聞類": [1, 2], "娛樂類": [1]}
    # 月觀看＝頻道整體增量與追蹤影片加總取較大者
    expected = rank["追蹤影片觀看"].clip(lower=900_000)
    assert (rank["月觀看"] == expected).all()


def test_snapshot_dates_by_channel(fake_db):
    assert cy.snapshot_dates() == ["2026-11-01", "2026-12-01"]
    assert cy.snapshot_dates([]) == []
    assert cy.snapshot_dates(["UCzzzzzzzzzzzzzzzzzzzzzz"]) == []


def test_ranking_with_empty_data(temp_db):
    meta = pd.DataFrame({"channel_id": ["UCx"], "category": ["A"], "name": ["X"], "is_own": [False], "cat_ord": [0]})
    empty = pd.DataFrame(columns=["channel_id", "format", "views"])
    rank = cy.channel_ranking(empty, meta)
    assert rank.loc[0, "月觀看"] == 0 and rank.loc[0, "資料來源"] == "追蹤影片加總"
