"""測試共用的準備工作（pytest 會自動讀這個檔案）。

重點：所有測試都用「暫存資料夾裡的假資料庫」，絕對不會碰到 data/competitor.db，
也不會呼叫 YouTube API 或任何 AI（都換成假的函式）。
"""
from __future__ import annotations

import json

import pytest

from core import backup
from core import competitor_yt as cy

CHANNELS = [  # (頻道 ID, 名稱, 分類, 分類內順序)
    ("UCaaaaaaaaaaaaaaaaaaaaaa", "甲台新聞", "綜合新聞類", 1),
    ("UCbbbbbbbbbbbbbbbbbbbbbb", "乙台新聞", "綜合新聞類", 2),
    ("UCcccccccccccccccccccccc", "丙台娛樂", "娛樂類", 1),
]


def fill_fake_snapshots() -> None:
    """3 個頻道、每個 40 支影片；快照日期 2026-11-01 與 2026-12-01（剛好算 2026 年 11 月整月）。"""
    with cy._db() as con:
        for cid, title, cat, order in CHANNELS:
            con.execute("INSERT INTO channels VALUES (?,?,?,?,?,0,1)", (cid, title, "", cy._uploads_id(cid), "2026-10-01"))
            con.execute("INSERT INTO pool VALUES (?,?,?,?,?,?)", (cat, order, title, cid, title, cy.RESOLVED))
            for d, v in (("2026-11-01", 1_000_000), ("2026-12-01", 1_900_000)):
                con.execute("INSERT INTO channel_stats(snap_date,channel_id,views,subs) VALUES (?,?,?,?)",
                            (d, cid, v + order * 1000, 50000))
        n = 0
        for cid, title, _cat, _order in CHANNELS:
            for k in range(40):
                vid = f"v{n:04d}"
                n += 1
                pub = f"2026-10-{(k % 28) + 1:02d}T00:00:00Z" if k < 15 else f"2026-11-{(k % 28) + 1:02d}T00:00:00Z"
                is_short = 1 if k % 3 == 0 else 0
                con.execute("INSERT INTO videos VALUES (?,?,?,?,?,?,?)",
                            (vid, cid, f"{title} 第{k}則 {'颱風' if k % 2 else '選舉'}", "", pub,
                             40 if is_short else 600, is_short))
                if k < 15:   # 10 月發布的影片在 11/1 有基準快照
                    con.execute("INSERT INTO snapshots VALUES ('2026-11-01',?,?)", (vid, 1000 * k))
                con.execute("INSERT INTO snapshots VALUES ('2026-12-01',?,?)", (vid, 1000 * k + 5000 * (k + 1)))


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    """把競頻資料庫、清單、自家頻道登錄簿、備份資料夾都換成暫存檔。"""
    monkeypatch.setattr(cy, "DB_PATH", tmp_path / "competitor.db")
    monkeypatch.setattr(cy, "POOL_SEED", tmp_path / "competitor_pool.json")
    monkeypatch.setattr(cy, "OWN_CACHE", tmp_path / "yt_channels.json")
    (tmp_path / "yt_channels.json").write_text(json.dumps([], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(cy, "_schema_ready", False)
    # 備份也指到暫存資料夾，測試絕不會讀寫真正的 data/ 或 backup/
    monkeypatch.setattr(backup, "COMPETITOR_DB", tmp_path / "competitor.db")
    monkeypatch.setattr(backup, "backup_dir", lambda: tmp_path / "backup")
    yield tmp_path
    cy._schema_ready = False


@pytest.fixture
def fake_db(temp_db):
    fill_fake_snapshots()
    return temp_db
