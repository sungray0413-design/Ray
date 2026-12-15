"""core/config.py
集中管理設定：檔案路徑、金鑰讀取、公司名稱。其他模組一律從這裡取，要改只改這一個檔案。

金鑰讀取順序（get_secret）：
  1. Streamlit 的 st.secrets（.streamlit/secrets.toml）
  2. 同名的 Windows 環境變數
  3. 直接讀 .streamlit/secrets.toml（給不是由 Streamlit 啟動的命令列腳本用，例如 competitor_snapshot.py）
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

# ---------- 路徑 ----------
ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
SECRETS_FILE = ROOT / ".streamlit" / "secrets.toml"

CLIENT_SECRET_FILE = CONFIG_DIR / "client_secret.json"   # Google Cloud 下載的 OAuth 用戶端 JSON
TOKEN_FILE = CONFIG_DIR / "yt_token.json"                # 首次授權後自動產生
OWN_CHANNELS_FILE = CONFIG_DIR / "yt_channels.json"      # 自家頻道登錄簿（YouTube 分析分頁產生）
COMPETITOR_POOL_FILE = CONFIG_DIR / "competitor_pool.json"   # 競頻預設清單 {分類: [頻道名稱, ...]}
COMPETITOR_DB = DATA_DIR / "competitor.db"               # 競頻快照資料庫


# ---------- 金鑰 ----------
@lru_cache(maxsize=1)
def _secrets_file() -> dict:
    if not SECRETS_FILE.is_file():
        return {}
    try:
        import tomllib
        return tomllib.loads(SECRETS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get_secret(name: str, default: str = "") -> str:
    """依序從 st.secrets → 環境變數 → secrets.toml 讀取設定值，都沒有就回傳 default。"""
    val = ""
    try:
        import streamlit as st
        val = str(st.secrets.get(name, "") or "")
    except Exception:
        val = ""
    if not val:
        val = os.environ.get(name, "")
    if not val:
        val = str(_secrets_file().get(name, "") or "")
    return val.strip() or default


# ---------- 公司 / 內容擁有者 ----------
# YT Studio 裡內容擁有者（CMS）的顯示名稱。要改名稱，在 secrets.toml 加 CONTENT_OWNER_NAME = "..." 即可。
CONTENT_OWNER_NAME = get_secret("CONTENT_OWNER_NAME", "CtiTV Inc.")

# ---------- 紀錄檔 ----------
LOG_DIR = ROOT / "logs"   # 每天的操作與錯誤紀錄（logs/app.log，超過 2 MB 自動換新檔，保留 5 份）

# ---------- 備份 ----------
# 備份放哪裡：在 secrets.toml 加 BACKUP_DIR = 'G:\我的雲端硬碟\Ray備份'（雲端硬碟或公司 NAS 的資料夾）。
# 沒設定時放在專案的 backup\ 資料夾：和原檔在同一顆硬碟，硬碟壞了會一起不見，只能防「改壞、誤刪」。
DEFAULT_BACKUP_DIR = ROOT / "backup"


def backup_dir() -> Path:
    return Path(get_secret("BACKUP_DIR") or DEFAULT_BACKUP_DIR)


def backup_keep() -> int:
    """保留幾份備份（最舊的自動刪除）。secrets.toml 可設 BACKUP_KEEP = "24"。"""
    try:
        return max(1, int(get_secret("BACKUP_KEEP", "12")))
    except ValueError:
        return 12
