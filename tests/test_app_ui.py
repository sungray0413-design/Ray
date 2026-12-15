"""畫面測試：用 Streamlit 官方的 AppTest 模擬使用者點過兩個頁面。

YouTube 後台、AI 都換成假的；競頻用暫存的假資料庫（conftest.py 的 fake_db），不碰真正的 data/。
"""
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import core.llm
import core.log
import core.youtube_analytics as ya

APP = str(Path(__file__).resolve().parent.parent / "app.py")
NOV = (date(2026, 11, 1), date(2026, 11, 30))


def fake_ask_llm(provider, model, text, question, system=None):
    if "JSON 陣列" in question:
        return '["選舉", "颱風"]'
    if "只輸出一個 JSON 物件" in question:
        rows = [line.split("|") for line in text.splitlines() if "|" in line]
        return json.dumps({r[0]: ("颱風" if "颱風" in r[1] else "選舉") for r in rows}, ensure_ascii=False)
    return f"（假 AI 回答）{question[:20]}"


def fake_dataset(*args, **kwargs):
    n = 30
    df = pd.DataFrame({"video": [f"y{i}" for i in range(n)],
                       "title": [f"影片{i} {'颱風' if i % 2 else '選舉'}" for i in range(n)],
                       "published": ["2026-11-01"] * n, "engagedViews": [1000 * (n - i) for i in range(n)],
                       "channelTitle": ["自家新聞"] * n})
    return {"df": df, "channel_title": "自家新聞", "start": NOV[0], "end": NOV[1], "notes": [],
            "sort_metric": "engagedViews", "metrics": ["engagedViews"], "report_type": "video",
            "channel_totals": {"engagedViews": 500000.0}, "all_channels": False, "mode": "內容擁有者",
            "content_types": None}


@pytest.fixture
def app(fake_db, monkeypatch):
    monkeypatch.setattr(core.llm, "ask_llm", fake_ask_llm)
    monkeypatch.setattr(ya, "fetch_dataset", fake_dataset)
    monkeypatch.setattr(ya, "list_channels", lambda *a, **k: [{"id": "UCown", "title": "自家新聞", "owner": "o"}])
    monkeypatch.setattr(core.log, "LOG_DIR", fake_db / "logs")   # 紀錄檔也寫到暫存資料夾
    monkeypatch.setenv("YOUTUBE_API_KEY", "dummy-key-for-test")
    st.cache_data.clear()
    return AppTest.from_file(APP, default_timeout=60).run()


def ok(at):
    assert not at.exception, [e.value for e in at.exception]


def btn(at, label):
    return next(b for b in at.button if b.label.startswith(label))


def test_youtube_page(app):
    at = app
    ok(at)
    assert at.title[0].value == "📊 YouTube 頻道與競頻分析平台"
    assert at.info and "左側" in at.info[0].value                     # 還沒下載：提示看左側
    assert at.sidebar.selectbox(key="yt_channel_sel").value == "自家新聞"   # 預設選第一個頻道

    btn(at, "⬇️ 下載數據").click().run()
    ok(at)
    assert "已載入" in at.success[0].value
    btn(at, "開始分析議題").click().run()
    ok(at)
    assert set(at.session_state["yt_topics"]["topics"]) >= {"選舉", "颱風"}
    btn(at, "📝 一鍵產生議題").click().run()
    ok(at)
    assert len(at.session_state["yt_chat"]) == 2
    btn(at, "🗑️ 清除對話").click().run()
    ok(at)
    assert not at.session_state["yt_chat"]


def test_competitor_page(app):
    at = app.switch_page("views/competitor.py").run()
    ok(at)
    at.date_input(key="cp_range").set_value(NOV).run()
    btn(at, "📊 不更新").click().run()
    ok(at)
    assert "共 120 支影片" in at.success[-1].value
    btn(at, "開始分析議題").click().run()
    ok(at)
    assert at.session_state["cp_topics"]["topics"]
    next(t for t in at.text_area if t.label == "輸入你的 prompt").input("哪個頻道最強？")
    btn(at, "送出").click().run()
    ok(at)
    btn(at, "📝 一鍵產生各頻道").click().run()
    ok(at)
    assert len(at.session_state["cp_chat"]) == 4


def test_filters_survive_page_switch(app):
    """換頁再換回來，左側的條件要保留（多頁式最常見的問題）。"""
    at = app
    at.number_input(key="yt_lookback").set_value(90).run()
    at.switch_page("views/competitor.py").run()
    at.number_input(key="cp_lookback").set_value(120).run()
    at.switch_page("views/youtube.py").run()
    ok(at)
    assert at.number_input(key="yt_lookback").value == 90
    at.switch_page("views/competitor.py").run()
    assert at.number_input(key="cp_lookback").value == 120


def test_manual_backup_button(app, fake_db):
    at = app.switch_page("views/competitor.py").run()
    ok(at)
    assert any("還沒有備份" in c.value for c in at.sidebar.caption)
    btn(at, "立即備份").click().run()
    ok(at)
    assert len(list((fake_db / "backup").glob("competitor_*.zip"))) == 1
    assert any("最近備份" in c.value for c in at.sidebar.caption)
