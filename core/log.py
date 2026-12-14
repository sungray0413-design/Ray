"""core/log.py
寫紀錄檔：logs/app.log。畫面上的錯誤關掉就不見了，寫進檔案才能事後查「上週那次下載為什麼失敗」。

用法：
    from core.log import get_logger
    log = get_logger(__name__)
    log.info("開始下載 %s", channel)
    log.exception("下載失敗")      # 在 except 裡用，會連同完整錯誤堆疊一起記下來
"""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler

from core.config import LOG_DIR

_ROOT_NAME = "app"


def setup_logging(level: int = logging.INFO) -> logging.Logger:
    """設定紀錄檔。重複呼叫沒關係（Streamlit 每次重跑都會呼叫），只會設定一次。"""
    root = logging.getLogger(_ROOT_NAME)
    if getattr(root, "_configured", False):
        return root
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(LOG_DIR / "app.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(name)s｜%(message)s",
                                           datefmt="%Y-%m-%d %H:%M:%S"))
    root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False   # 不要再印到 Streamlit 的終端機，避免重複
    root._configured = True
    return root


def get_logger(name: str) -> logging.Logger:
    """取得某個模組用的 logger，例如 get_logger(__name__)。名稱會顯示在紀錄檔每一行。"""
    short = name.rsplit(".", 1)[-1]
    return logging.getLogger(f"{_ROOT_NAME}.{short}")
