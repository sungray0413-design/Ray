"""排程（月底快照）與備份的測試。不會呼叫 YouTube API，也不碰真正的資料。"""
import os
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path
from datetime import date

import pytest

import backup_db
import competitor_snapshot
from core import backup
from core import competitor_yt as cy
from tests.conftest import CHANNELS


# ---------------------------------------------------------------- 月底判斷
@pytest.mark.parametrize("today, window", [
    (date(2026, 11, 30), (date(2026, 11, 30), date(2026, 11, 30))),   # 月底
    (date(2026, 2, 28), (date(2026, 2, 28), date(2026, 2, 28))),       # 2 月月底
    (date(2028, 2, 28), None),                                          # 閏年 2/28 不是月底
    (date(2026, 12, 1), (date(2026, 11, 30), date(2026, 12, 1))),      # 次月 1 日：補拍期間
    (date(2026, 12, 7), (date(2026, 11, 30), date(2026, 12, 7))),      # 補拍最後一天
    (date(2026, 1, 3), (date(2025, 12, 31), date(2026, 1, 3))),        # 跨年
    (date(2026, 12, 8), None),
    (date(2026, 12, 15), None),
])
def test_month_end_window(today, window):
    assert cy.month_end_window(today) == window


def test_channels_missing_snapshot(fake_db):
    ids = sorted(c[0] for c in CHANNELS)
    assert cy.channels_missing_snapshot(date(2026, 12, 1), date(2026, 12, 7)) == []      # 12/1 已拍
    assert cy.channels_missing_snapshot(date(2026, 12, 31), date(2027, 1, 5)) == ids     # 還沒拍
    with cy._db() as con:   # 只有一個頻道拍到 → 只補另外兩個
        con.execute("INSERT INTO channel_stats(snap_date,channel_id,views,subs) VALUES ('2026-12-31',?,1,1)", (ids[0],))
    assert cy.channels_missing_snapshot(date(2026, 12, 31), date(2027, 1, 5)) == ids[1:]


class _FakeDate(date):
    today_value = date(2026, 12, 31)

    @classmethod
    def today(cls):
        return cls.today_value


def _run_snapshot(monkeypatch, today, result=None, error=None):
    calls = []

    def fake_take(days, ids=None, progress=None):
        calls.append(ids)
        if error:
            raise error
        return result or {"date": today.isoformat(), "channels": len(ids or []), "new_videos": 1,
                          "updated": 2, "stopped": "", "empty": []}

    _FakeDate.today_value = today
    monkeypatch.setattr(competitor_snapshot, "date", _FakeDate)
    monkeypatch.setattr(competitor_snapshot, "take_snapshot", fake_take)
    return competitor_snapshot.main(["--month-end"]), calls


def test_snapshot_skips_normal_days(fake_db, monkeypatch):
    rc, calls = _run_snapshot(monkeypatch, date(2026, 12, 15))
    assert rc == 0 and calls == []


def test_snapshot_skips_when_already_taken(fake_db, monkeypatch):
    rc, calls = _run_snapshot(monkeypatch, date(2026, 12, 3))   # 12/1 的快照已涵蓋全部頻道
    assert rc == 0 and calls == []


def test_snapshot_month_end_takes_missing(fake_db, monkeypatch):
    rc, calls = _run_snapshot(monkeypatch, date(2026, 12, 31))
    assert rc == 0 and calls == [sorted(c[0] for c in CHANNELS)]


def test_snapshot_quota_stop_returns_error(fake_db, monkeypatch):
    rc, _ = _run_snapshot(monkeypatch, date(2026, 12, 31), result={"stopped": "額度用完"})
    assert rc == 1


def test_snapshot_exception_returns_error(fake_db, monkeypatch):
    rc, _ = _run_snapshot(monkeypatch, date(2026, 12, 31), error=RuntimeError("網路斷線"))
    assert rc == 1


# ---------------------------------------------------------------- 備份
def test_backup_creates_valid_zip(fake_db):
    path = backup.backup_db()
    assert path.parent == fake_db / "backup" and path.suffix == ".zip"
    with zipfile.ZipFile(path) as z:
        assert z.namelist() == ["competitor.db"]
        z.extract("competitor.db", fake_db / "restore")
    with closing(sqlite3.connect(fake_db / "restore" / "competitor.db")) as con:   # 還原後資料完整
        assert con.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0] == 165
    assert not list((fake_db / "backup").glob(".*"))   # 沒有留下暫存檔


@pytest.mark.skipif(not Path("/proc/self/fd").is_dir(), reason="只在 Linux 檢查（Windows 上前一個測試就會直接失敗）")
def test_backup_closes_all_files(fake_db):
    """備份完不能有檔案還開著：Windows 上開著的檔案刪不掉、也搬不動。"""
    backup.backup_db()
    opened = {os.path.realpath(f"/proc/self/fd/{fd}") for fd in os.listdir("/proc/self/fd")}
    assert not [p for p in opened if str(fake_db) in p]


def test_backup_keeps_latest_n(fake_db):
    dest = fake_db / "backup"
    dest.mkdir()
    for i in range(5):
        (dest / f"competitor_2026010{i}_000000.zip").write_bytes(b"old")
    backup.backup_db(keep=3)
    names = [p.name for p in backup.list_backups()]
    assert len(names) == 3 and names[:2] == ["competitor_20260103_000000.zip", "competitor_20260104_000000.zip"]


def test_needs_backup(fake_db):
    assert backup.needs_backup()
    last = backup.backup_db()
    assert not backup.needs_backup()
    db = fake_db / "competitor.db"
    os.utime(db, (last.stat().st_mtime + 10, last.stat().st_mtime + 10))   # 模擬資料庫之後又被寫入
    assert backup.needs_backup()


def test_backup_missing_db_fails_cleanly(temp_db):
    with pytest.raises(FileNotFoundError):
        backup.backup_db()
    assert backup.list_backups() == []


def test_backup_script(fake_db, monkeypatch):
    monkeypatch.setattr(backup_db, "backup_dir", lambda: fake_db / "backup")
    assert backup_db.main(["--if-changed"]) == 0
    assert len(backup.list_backups()) == 1
    assert backup_db.main(["--if-changed"]) == 0          # 沒改過 → 略過，不會多一份
    assert len(backup.list_backups()) == 1
