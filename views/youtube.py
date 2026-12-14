"""views/youtube.py：📺 YouTube 分析（自家頻道後台數據）

流程：左側欄選頻道 / 日期 / 指標 → 下載（逐支影片＋完整模式）→ 摘要（總量、影片數、涵蓋率、差額、前 5 名）
      → 選 AI（預設 Gemini）→ 議題分析、對話；AI 會讀到整份資料。
"""
import time
from datetime import date, timedelta

import streamlit as st

from components.ai import chat_panel, model_picker, topic_panel
from components.state import ensure_option, init_state
from core.config import CONTENT_OWNER_NAME
from core.llm import ask_llm
from core.log import get_logger
from core.youtube_analytics import (ADDITIVE, ALL_CHANNELS, METRIC_LABELS, SORTABLE, build_dataset_context,
                                    channel_breakdown, fetch_dataset, list_channels, localize, register_channels)
from core.yt_topics import topic_top_videos_text

log = get_logger("youtube")
P = "yt_"   # 這一頁元件 key 的前綴

_today = date.today()
init_state({
    P + "range": (_today - timedelta(days=30), _today - timedelta(days=3)),
    P + "metrics": ["engagedViews"],
    P + "lookback": 30,
    P + "self_only": True,
}, keep_prefixes=(P + "channel", P + "sort_by", P + "provider", P + "model_"))


def _refresh_channels() -> None:
    try:
        st.session_state[P + "channel_list"] = [c["title"] for c in list_channels()]
    except Exception:
        log.exception("讀取頻道清單失敗")
        st.session_state[P + "channel_list"] = []


def _channel_picker() -> str:
    """頻道選擇（左側欄）：有登錄過的頻道就用下拉選單（可打字搜尋），否則手動輸入。"""
    if P + "channel_list" not in st.session_state:
        _refresh_channels()
    options = st.session_state.get(P + "channel_list") or []
    if options:
        opts = [ALL_CHANNELS] + list(options)
        ensure_option(P + "channel_sel", opts, fallback_index=1)   # 預設選第一個頻道，不是「全部頻道」
        name = st.selectbox(f"頻道（已登錄 {len(options)} 個，可打字搜尋）", opts, key=P + "channel_sel")
    else:
        name = st.text_input("頻道名稱", key=P + "channel",
                             placeholder="頻道名稱、@帳號或頻道 ID；也可用下方「加入頻道」批次登錄")

    with st.expander("➕ 加入頻道"):
        names_text = st.text_area("每行一個名稱、@帳號或頻道 ID", height=120, key=P + "add_names",
                                  placeholder="中天新聞\n中天電視\n@大新聞大爆卦HotNewsTalk")
        st.caption("名稱必須與頻道名稱完全相同。每個頻道會用你的內容管理員身分試查一次，通過才會加入。")
        if st.button("加入並驗證", key=P + "add_btn", width="stretch"):
            lines = [x for x in names_text.splitlines() if x.strip()]
            if not lines:
                st.warning("請先貼上至少一個頻道。")
            else:
                try:
                    with st.spinner("正在驗證頻道…（首次會開啟瀏覽器授權）"):
                        st.session_state[P + "add_result"] = register_channels(lines)
                    log.info("加入頻道｜%d 個", len(lines))
                    _refresh_channels()
                    st.rerun()
                except Exception as e:
                    log.exception("加入頻道失敗")
                    st.error(f"加入失敗：{e}")
    return name


def _sidebar() -> dict:
    with st.sidebar:
        st.subheader("📺 下載條件")
        channel_name = _channel_picker()
        self_only = True
        if channel_name == ALL_CHANNELS:
            self_only = st.checkbox("只含自家頻道上傳的影片", key=P + "self_only",
                                    help="排除第三方上傳、被認領的影片")
            st.caption(f"全部頻道＝YT Studio 選「{CONTENT_OWNER_NAME}」的整體數據，並掃描已登錄頻道的上傳清單。"
                       "頻道多，追溯天數越長會越慢，第一次建議先用 7～30 天。")
        picked = st.date_input("日期區間", max_value=_today, key=P + "range")
        metrics = st.multiselect("指標", list(METRIC_LABELS), format_func=METRIC_LABELS.get, key=P + "metrics")
        sort_opts = [m for m in metrics if m in SORTABLE] or ["engagedViews"]
        ensure_option(P + "sort_by", sort_opts)
        sort_by = st.selectbox("排名依據", sort_opts, format_func=METRIC_LABELS.get, key=P + "sort_by",
                               help="用這個指標排名，決定前 5 名與 AI 看到的排序。")
        lookback = st.number_input("往前追溯幾天內發布的影片", min_value=0, max_value=365, step=10, key=P + "lookback",
                                   help="這段期間被觀看的影片，有些是更早發布的。追溯越久越完整，但越慢；"
                                        "排名前 200 的熱門舊片一定會納入。可看涵蓋率來調整。")
        fetch = st.button("⬇️ 下載數據", type="primary", key=P + "fetch", width="stretch")
    return dict(channel_name=channel_name, self_only=self_only, picked=picked, metrics=metrics,
                sort_by=sort_by, lookback=int(lookback), fetch=fetch)


def _download(f: dict) -> None:
    if not (f["channel_name"] or "").strip():
        st.warning("請先在左側選擇或輸入頻道名稱。")
        return
    if not (isinstance(f["picked"], tuple) and len(f["picked"]) == 2):
        st.warning("請在左側選擇完整的起訖日期。")
        return
    if not f["metrics"]:
        st.warning("請在左側至少選擇一個指標。")
        return
    start, end = f["picked"]
    t0 = time.monotonic()
    with st.status("正在從 YouTube 後台取得資料…（首次會開啟瀏覽器授權）", expanded=True) as status:
        bar = st.progress(0.0)

        def _progress(done, total, label):
            bar.progress(done / total if total else 0.0, text=f"{label} {done}/{total}" if total else label)

        try:
            st.session_state[P + "ds"] = fetch_dataset(f["channel_name"], start, end, f["metrics"], f["sort_by"],
                                                       f["lookback"], _progress, f["self_only"])
        except Exception as e:
            log.exception("YouTube 下載失敗｜%s｜%s ~ %s", f["channel_name"], start, end)
            status.update(label="下載失敗", state="error", expanded=True)
            st.error(f"取得資料失敗：{e}")
            return
        status.update(label=f"下載完成（{time.monotonic() - t0:.0f} 秒）", state="complete", expanded=False)
    for k in (P + "topics", P + "chat"):
        st.session_state.pop(k, None)


def render() -> None:
    st.caption("使用官方 YouTube Analytics API；數據通常有 2～3 天延遲。")
    f = _sidebar()
    if st.session_state.get(P + "add_result") is not None:
        with st.expander("➕ 加入頻道的結果", expanded=True):
            st.dataframe(st.session_state.pop(P + "add_result"), hide_index=True, width="stretch")
    if f["fetch"]:
        _download(f)

    ds = st.session_state.get(P + "ds")
    if not ds:
        st.info("👈 在左側選好頻道、日期與指標，按「⬇️ 下載數據」開始。")
        return
    df = ds["df"]

    # ---------- 3. 資料摘要 ----------
    st.success(f"✅ 已載入：{ds['channel_title']}｜{ds['start']} ~ {ds['end']}｜共 {len(df)} 支影片")
    for n in ds["notes"]:
        st.info(n)
    if df.empty:
        st.warning("這個條件下沒有資料，請換個日期區間或頻道。")
        return

    main = next((c for c in ADDITIVE if c in df.columns), None)
    rank = ds.get("sort_metric") if ds.get("sort_metric") in df.columns else main
    ct_all = ds.get("channel_totals") or {}
    label = METRIC_LABELS.get(rank, rank)

    listed = float(df[rank].sum())
    total = ct_all.get(rank)
    cols = st.columns(4)
    cols[0].metric(f"總{label}", f"{listed:,.0f}")
    cols[1].metric("總影片數量", f"{len(df):,}")
    if total and total > 0:
        cols[2].metric("涵蓋率", f"{listed / total:.1%}")
        cols[3].metric("差額", f"{total - listed:,.0f}")
        st.caption(f"頻道總量（API，和後台 Total 同口徑）：{total:,.0f}；差額 = 頻道總量 − 影片表加總。")
    else:
        cols[2].metric("涵蓋率", "—")
        cols[3].metric("差額", "—")

    st.markdown(f"**{label}最高的前 5 支影片**")
    top5 = df.sort_values(rank, ascending=False).head(5)
    top_cols = [c for c in ("title", "published", rank) if c in top5.columns]
    st.dataframe(localize(top5[top_cols]), hide_index=True, width="stretch")

    if ds.get("all_channels"):
        cb = channel_breakdown(df, rank)
        if not cb.empty:
            st.markdown("**各頻道加總**")
            st.dataframe(localize(cb), hide_index=True, width="stretch")

    show = localize(df)
    st.download_button("💾 下載成 CSV", show.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{ds['channel_title']}_{ds['start']}_{ds['end']}_video.csv",
                       mime="text/csv", key=P + "csv")

    # ---------- 4. 選擇 AI ----------
    st.divider()
    st.markdown("### 🤖 選擇 AI")
    provider, model = model_picker(P)
    ask = lambda text, q: ask_llm(provider, model, text, q)

    # ---------- 5. 議題分析（選用）----------
    tp = None
    if main:
        tp = topic_panel(df, prefix=P, ask=ask, provider=provider, model=model,
                         data_key=(ds["channel_title"], str(ds["start"]), str(ds["end"]), rank),
                         metric=rank, labels=METRIC_LABELS, channel_total=ct_all.get(rank),
                         video_cols=["title", "published", rank], display=localize, show_gap=True,
                         intro=f"議題以「{label}」由高到低排序。")

    # ---------- 6. 對話分析 ----------
    def context() -> str:
        ds_ai = {**ds, "df": tp["videos"]} if tp else ds
        return build_dataset_context(
            ds_ai, None,   # None＝整份資料都送給 AI
            topic_summary=tp["summary"] if tp else None,
            topic_top_text=topic_top_videos_text(tp["videos"], 6, tp["metric"]) if tp else "")

    report = {}
    if tp:
        tlabel = METRIC_LABELS.get(tp["metric"], tp["metric"])
        report = dict(
            report_label="📝 一鍵產生議題流量摘要",
            report_help="依議題統計表，用固定格式寫出各議題的流量與影片數",
            report_question=(
                f"請依「議題統計」為《{ds['channel_title']}》寫一份 {ds['start']} ~ {ds['end']} 的議題流量摘要，"
                "風格參考：「《中天新聞》本期主要流量來自「台灣政治」（767 萬觀看數，177 支影片）、"
                "「颱風災害」（602 萬觀看數，123 支影片）。其中台灣政治類影片內容涵蓋某某人物與事件……」\n"
                "規則：\n"
                f"1. 依「{tlabel}」由高到低列出前 3～5 個議題；每個議題都要寫出 {tlabel}（直接使用統計表的「（萬）」欄位）與影片數，"
                "若統計表有「占頻道總量(%)」也一併寫出。\n"
                "2. 每個議題用一句話描述內容，依據「各議題表現最高的影片」的標題，點出代表性的人物或事件。\n"
                "3. 數字一律引用統計表，不要自行重新加總或換算；「其他」只有在占比很高時才簡短提及。\n"
                "4. 最後用一到兩句話總結本期流量特色，並說明對帳涵蓋率（資料是否涵蓋完整、差額有多大）。"))

    chat_panel(prefix=P, ask=ask, provider=provider, model=model, context=context,
               caption=f"AI 會讀到整份資料（全部 {len(df)} 支影片）與上方的總量對帳，直接輸入你的 prompt 即可。",
               placeholder="例如：請找出互動觀看次數最高的 10 支影片，歸納共同的議題與標題特色，並給我下週的選題建議。",
               **report)


render()
