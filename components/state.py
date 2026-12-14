"""components/state.py
多頁式架構下，保留每一頁的篩選條件。

Streamlit 換頁時，會把「這一頁沒畫出來的元件」的值清掉，切回來條件就重設了。
做法（官方建議）：在 app.py 每次執行時，把要保留的值重新存一次（keep_state）。
各頁用 init_state 登記「哪些 key 要保留」與預設值；元件本身不要再寫 value= / index= / default=，
以免 Streamlit 警告「同時有預設值又被設定」。
"""
from __future__ import annotations

import streamlit as st

_REGISTRY = "_keep_state"   # session_state 裡記錄「要保留哪些 key」的地方


def init_state(defaults: dict, keep_prefixes: tuple[str, ...] = ()) -> None:
    """在每一頁開頭呼叫。
    defaults：{元件 key: 預設值}，第一次進來時才會用到；之後保留使用者選的值。
    keep_prefixes：key 開頭是這些字的也一起保留（例如每個 AI 服務各自記住的模型 "yt_model_sel_"）。"""
    ss = st.session_state
    reg = ss.setdefault(_REGISTRY, {"keys": set(), "prefixes": set()})
    reg["keys"].update(defaults)
    reg["prefixes"].update(keep_prefixes)
    for k, v in defaults.items():
        ss.setdefault(k, v)


def keep_state() -> None:
    """在 app.py 每次執行、切換頁面之前呼叫：把各頁登記過的值重新存一次，換頁後就不會被清掉。"""
    ss = st.session_state
    reg = ss.get(_REGISTRY)
    if not reg:
        return
    prefixes = tuple(reg["prefixes"])
    for k in list(ss.keys()):
        if k in reg["keys"] or (prefixes and k.startswith(prefixes)):
            ss[k] = ss[k]


def ensure_option(key: str, options: list, fallback_index: int = 0) -> None:
    """下拉選單的選項會變（例如頻道清單更新）：記住的值不在選項裡時，改回預設選項。"""
    if options and st.session_state.get(key) not in options:
        st.session_state[key] = options[min(fallback_index, len(options) - 1)]
