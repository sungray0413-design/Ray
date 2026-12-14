"""components/ai.py
兩個頁面（YouTube 分析、競頻分析）共用的 AI 畫面元件：
  - model_picker：選擇 AI 服務與模型
  - topic_panel：議題分析（AI 貼標籤，數字由程式精確加總）
  - chat_panel：用 AI 對話分析資料，可加一顆「一鍵產生摘要」按鈕

prefix 是每個元件 key 的前綴（"yt_"、"cp_"），讓兩個頁面的元件不會撞名。
"""
from __future__ import annotations

import re
from typing import Callable

import pandas as pd
import streamlit as st

from components.state import ensure_option
from core.llm import PROVIDERS, explain_error, has_key, list_models
from core.log import get_logger
from core.yt_topics import auto_classify, classify_videos, summarize_topics

Ask = Callable[[str, str], str]   # (資料文字, 問題) -> AI 回答
log = get_logger(__name__)
DEFAULT_TOPICS = "政治, 社會, 財經, 國際, 娛樂, 生活健康, 體育, 其他"


# =====================================================================
# 選擇 AI
# =====================================================================
def model_picker(prefix: str) -> tuple[str, str]:
    """回傳 (AI 服務, 模型 ID)。預設選 Gemini，每個服務各自記住上次的選擇。"""
    providers = list(PROVIDERS)
    ensure_option(prefix + "provider", providers,
                  next((i for i, p in enumerate(providers) if "gemini" in p.lower()), 0))
    c1, c2, c3 = st.columns([1.2, 1.8, 1])
    provider = c1.selectbox("AI 服務", providers, key=prefix + "provider")
    cfg = PROVIDERS[provider]
    options = st.session_state.get(f"{prefix}models_{provider}") or cfg["models"]
    model_opts = list(options) + ["自訂…"]
    ensure_option(f"{prefix}model_sel_{provider}", model_opts)   # 按「列出可用模型」後選項會變
    choice = c2.selectbox("模型", model_opts, key=f"{prefix}model_sel_{provider}")
    model = choice
    if choice == "自訂…":
        model = c2.text_input("自訂模型 ID", key=f"{prefix}model_custom_{provider}", placeholder="貼上模型 ID")
    c3.markdown("<div style='height:1.9rem'></div>", unsafe_allow_html=True)
    if c3.button("🔄 列出可用模型", key=f"{prefix}list_models_{provider}"):
        try:
            with st.spinner("正在查詢可用模型…"):
                st.session_state[f"{prefix}models_{provider}"] = list_models(provider)
            st.rerun()
        except Exception as e:
            log.exception("查詢可用模型失敗")
            st.error(f"查詢失敗：{explain_error(provider, e)}")
    if has_key(provider):
        st.caption(f"✅ 已偵測到 {provider} 的 API Key")
    else:
        st.caption(f"⚠️ 找不到 {provider} 的 API Key，請在 .streamlit/secrets.toml 加入 "
                   f"{' 或 '.join(cfg['keys'])}，並重啟 Streamlit。")
    return provider, (model or "").strip()


# =====================================================================
# 議題分析
# =====================================================================
def topic_panel(df: pd.DataFrame, *, prefix: str, ask: Ask, provider: str, model: str, data_key,
                metric: str, labels: dict, channel_total: float | None = None,
                video_cols: list[str], display: Callable[[pd.DataFrame], pd.DataFrame] = lambda d: d,
                limit_videos: bool = False, intro: str = "", show_gap: bool = False) -> dict | None:
    """議題分析區塊。回傳本次資料的分析結果 {videos, topics, summary, metric}，還沒分析就回傳 None。

    data_key：代表「目前這份資料」的值（例如 (頻道, 起日, 迄日)）；資料換了，舊的分析結果就不再顯示。
    metric：排序與加總依據的欄位；channel_total：該指標的頻道整體總量（算占比與差額用）。
    video_cols：檢視單一議題時要列出的欄位；display：把表格欄位換成中文顯示的函式。
    limit_videos：影片很多時，讓使用者選擇只分類前 N 支（省 AI 呼叫次數）。
    """
    key = prefix + "topics"
    with st.expander("🏷️ 議題分析（選用）：AI 找出主要議題並替影片貼標籤，各議題的數字由程式精確加總",
                     expanded=bool(st.session_state.get(key))):
        st.caption(f"{intro}會用上方選的 AI：{provider}｜{model or '（尚未選模型）'}。"
                   "影片多時會分批呼叫，建議選較便宜的模型。")
        n_vid = len(df)
        if limit_videos:
            n_vid = int(st.number_input("分類指標最高的前幾支影片", 50, 3000, min(300, max(50, len(df))), step=50,
                                        key=prefix + "topic_n", help="只分類前 N 支，以免 AI 呼叫次數太多。"))
        auto = st.radio("議題來源", ["AI 自動找出主要議題（推薦）", "我自己指定議題"], horizontal=True,
                        key=prefix + "topic_mode").startswith("AI")
        if auto:
            c1, c2 = st.columns([1, 3])
            max_topics = int(c1.number_input("最多幾個議題", 3, 20, 10, key=prefix + "max_topics"))
            hint = c2.text_input("給 AI 的提示（選填）", key=prefix + "topic_hint",
                                 placeholder="例如：以新聞事件為主；人物與事件分開")
        else:
            topics_text = st.text_input("議題類別（用逗號分隔）", DEFAULT_TOPICS, key=prefix + "topics_text")

        if st.button("開始分析議題", key=prefix + "topic_btn"):
            bar = st.progress(0.0, text="AI 分析中…")
            try:
                cache = st.session_state.setdefault(prefix + "topic_cache", {})
                prog = lambda d, t: bar.progress(d / t if t else 1.0, text=f"AI 分類中… {d}/{t}")
                v = df.sort_values(metric, ascending=False).head(n_vid).copy()
                if auto:
                    bar.progress(0.0, text="AI 正在找出主要議題…")
                    v["topic"], used = auto_classify(v, ask, cache, metric, max_topics, hint, prog)
                else:
                    used = [x.strip() for x in re.split(r"[,，、]", topics_text) if x.strip()]
                    v["topic"] = classify_videos(v, used, cache, progress=prog, llm=ask)
                st.session_state[key] = {"data_key": data_key, "videos": v, "topics": used, "metric": metric,
                                         "summary": summarize_topics(v, labels, metric, channel_total)}
            except Exception as e:
                log.exception("議題分析失敗")
                st.error(f"議題分析失敗：{explain_error(provider, e)}")
            finally:
                bar.empty()

        tp = st.session_state.get(key)
        if not tp or tp.get("data_key") != data_key:
            return None
        vt, m = tp["videos"], tp["metric"]
        st.caption("本次使用的議題：" + "、".join(tp["topics"]) +
                   f"（涵蓋 {len(vt):,} 支影片，占全部影片 {len(vt) / len(df):.0%}）")
        st.dataframe(display(tp["summary"]), hide_index=True, width="stretch")
        st.bar_chart(tp["summary"].set_index("議題")[m])
        if show_gap and channel_total:
            gap = channel_total - float(vt[m].sum())
            if gap > 0:
                st.caption(f"影片表未涵蓋的差額：{gap:,.0f}（占頻道總量 {gap / channel_total:.1%}），不在上表任何議題內。")
        pick = st.selectbox("查看某議題的影片（檢查分類是否合理）", tp["summary"]["議題"].tolist(), key=prefix + "topic_pick")
        cols = [c for c in video_cols if c in vt.columns]
        st.dataframe(display(vt[vt["topic"] == pick].sort_values(m, ascending=False)[cols]),
                     hide_index=True, width="stretch")
        st.caption("分析結果已加入下方對話的資料中。")
        return tp


# =====================================================================
# AI 對話
# =====================================================================
def chat_panel(*, prefix: str, ask: Ask, provider: str, model: str, context: Callable[[], str],
               caption: str, placeholder: str,
               report_label: str = "", report_help: str = "", report_question: str = "",
               report_context: Callable[..., str] | None = None, report_controls: Callable | None = None) -> None:
    """對話分析區塊。context()：給 AI 的資料文字（按下送出時才產生，不拖慢畫面）。

    有給 report_label 就多一顆「一鍵產生摘要」按鈕：送出 report_question，資料用 report_context(**選項)
    （沒給就用 context）。report_controls(col)：在按鈕旁邊畫額外選項，回傳 dict 傳給 report_context。
    """
    st.divider()
    st.markdown("### 💬 用 AI 分析這份資料")
    st.caption(caption)

    history = st.session_state.setdefault(prefix + "chat", [])
    for msg in history:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("by"):
                st.caption(msg["by"])

    with st.form(prefix + "chat_form", clear_on_submit=True):
        prompt = st.text_area("輸入你的 prompt", height=110, placeholder=placeholder)
        sent = st.form_submit_button(f"送出（{provider}）")

    report_clicked, opts = False, {}
    if report_label:
        c1, c2 = st.columns(2)
        opts = report_controls(c2) if report_controls else {}
        report_clicked = c1.button(report_label, key=prefix + "report_btn", help=report_help)
    if history and st.button("🗑️ 清除對話", key=prefix + "chat_clear"):
        st.session_state[prefix + "chat"] = []
        st.rerun()

    is_report = report_clicked and not (sent and prompt.strip())
    question = prompt.strip() if (sent and prompt.strip()) else (report_question if report_clicked else "")
    if not question:
        return
    data = report_context(**opts) if (is_report and report_context) else context()
    convo = "\n".join(f"{'使用者' if m['role'] == 'user' else 'AI'}：{m['content'][:1500]}" for m in history[-6:])
    text = data + (f"\n\n【先前對話】\n{convo}" if convo else "")
    try:
        with st.spinner(f"{provider} 分析中…"):
            answer = ask(text, question)
        history.append({"role": "user", "content": f"（{report_label}）" if is_report else question})
        history.append({"role": "assistant", "content": answer, "by": f"{provider}｜{model}"})
        st.rerun()
    except Exception as e:
        log.exception("AI 對話失敗")
        st.error(f"分析失敗：{explain_error(provider, e)}")
        st.caption(f"你剛才的 prompt：{question[:200]}")
