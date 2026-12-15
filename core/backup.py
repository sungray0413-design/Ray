"""core/backup.py：備份競頻快照資料庫（data/competitor.db）

快照是每個月累積、事後抓不回來的資料，而且太大不能放進 Git，所以要另外備份。
做法：
  1. 用 SQLite 官方的線上備份功能複製（就算 Streamlit 正在讀寫也能安全複製，不會備到寫一半的檔案）
  2. 檢查備份檔完整（PRAGMA integrity_check）
  3. 壓縮成 competitor_年月日_時分秒.zip（約可縮小一半以上，Windows 可直接打開）
  4. 只保留最新的 N 份
還原：先關掉 Streamlit，把 zip 裡的 competitor.db 解壓縮，覆蓋 data\\competitor.db。
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
import zipfile
from datetime import datetime
from pathlib import Path

from core.config import COMPETITOR_DB, backup_dir, backup_keep
from core.log import get_logger

log = get_logger(__name__)
PREFIX = "competitor_"


def list_backups(dest: Path | None = None) -> list[Path]:
    """備份檔清單，由舊到新。"""
    dest = Path(dest or backup_dir())
    if not dest.is_dir():
        return []
    return sorted(dest.glob(f"{PREFIX}*.zip"))


def latest_backup(dest: Path | None = None) -> Path | None:
    files = list_backups(dest)
    return files[-1] if files else None


def needs_backup(src: Path | None = None, dest: Path | None = None) -> bool:
    """資料庫在上次備份之後有沒有改過（拍了新快照、加了頻道…）。"""
    src = Path(src or COMPETITOR_DB)
    last = latest_backup(dest)
    return src.is_file() and (last is None or src.stat().st_mtime > last.stat().st_mtime)


def backup_db(src: Path | None = None, dest: Path | None = None, keep: int | None = None) -> Path:
    """備份一次，回傳備份檔路徑。失敗會丟出例外，且不會留下不完整的備份檔。"""
    src = Path(src or COMPETITOR_DB)
    dest = Path(dest or backup_dir())
    keep = keep or backup_keep()
    if not src.is_file():
        raise FileNotFoundError(f"找不到資料庫：{src}")
    dest.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = dest / f"{PREFIX}{stamp}.zip"
    tmp_db = dest / f".{PREFIX}{stamp}.db.tmp"
    tmp_zip = dest / f".{PREFIX}{stamp}.zip.tmp"
    try:
        # 注意：sqlite3 的 with 只會存檔、不會關閉連線；Windows 上檔案沒關就刪不掉，所以用 closing() 確實關閉
        with closing(sqlite3.connect(src, timeout=60)) as s, closing(sqlite3.connect(tmp_db)) as d:
            s.backup(d)
        with closing(sqlite3.connect(tmp_db)) as d:
            result = d.execute("PRAGMA integrity_check").fetchone()[0]
        if result != "ok":
            raise RuntimeError(f"備份檔檢查失敗：{result}")
        with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            z.write(tmp_db, arcname=src.name)
        tmp_zip.replace(target)   # 全部完成才改成正式檔名，中途失敗不會留下壞檔
    finally:
        tmp_db.unlink(missing_ok=True)
        tmp_zip.unlink(missing_ok=True)

    removed = 0
    for old in list_backups(dest)[:-keep]:
        old.unlink(missing_ok=True)
        removed += 1
    log.info("備份完成｜%s｜%.1f MB → %.1f MB｜刪除舊備份 %d 份",
             target.name, src.stat().st_size / 1e6, target.stat().st_size / 1e6, removed)
    return target
