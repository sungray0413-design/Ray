"""yt_tab.py（放在專案根目錄，與 app.py 同層）

流程：選頻道 / 日期 / 指標 → 下載（逐支影片＋完整模式）→ 摘要（總量、影片數、涵蓋率、差額、前 5 名）
      → 選 AI（預設 Gemini）→ 在對話框自己下 prompt，AI 會讀到整份資料。
"""
import re
from datetime import date, timedelta

import streamlit as st

from core.llm import PROVIDERS, ask_llm, explain_error, has_key, list_models
from core.youtube_analytics import (ADDITIVE, ALL_CHANNELS, METRIC_LABELS, SORTABLE, build_dataset_context,
                                    channel_breakdown, fetch_dataset, list_channels, localize, register_channels)
from core.yt_topics import auto_classify, classify_videos, summarize_topics, topic_top_videos_text


def _channel_picker() -> str:
    """頻道選擇：有登錄過的頻道就用下拉選單（可打字搜尋），否則手動輸入。"""
    if "yt_channel_list" not in st.session_state:
        try:
            st.session_state["yt_channel_list"] = [c["title"] for c in list_channels()]
        except Exception:
            st.session_state["yt_channel_list"] = []

    with st.expander("➕ 加入頻道（可一次貼上多個，每行一個名稱、@帳號或頻道 ID）"):
        names_text = st.text_area(
            "頻道清單", height=140, key="yt_add_names",
            placeholder="中天新聞\n中天電視\n@大新聞大爆卦HotNewsTalk")
        st.caption("名稱必須與頻道名稱完全相同。每個頻道會用你的內容管理員身分試查一次，通過才會加入。")
        if st.button("加入並驗證", key="yt_add_btn"):
            lines = [x for x in names_text.splitlines() if x.strip()]
            if not lines:
                st.warning("請先貼上至少一個頻道。")
            else:
                try:
                    with st.spinner("正在驗證頻道…（首次會開啟瀏覽器授權）"):
                        results = register_channels(lines)
                    st.dataframe(results, hide_index=True, use_container_width=True)
                    st.session_state["yt_channel_list"] = [c["title"] for c in list_channels()]
                except Exception as e:
                    st.error(f"加入失敗：{e}")

    options = st.session_state.get("yt_channel_list") or []
    if options:
        return st.selectbox(f"頻道名稱（已登錄 {len(options)} 個，可輸入文字搜尋；最上面是「全部頻道」）",
                            [ALL_CHANNELS] + list(options), index=1, key="yt_channel_sel")
    return st.text_input("頻道名稱", key="yt_channel",
                         placeholder="輸入頻道名稱、@帳號或頻道 ID；也可先用上方「加入頻道」批次登錄")


def _model_picker() -> tuple[str, str]:
    """選擇 AI 服務與模型（預設 Gemini）。每個服務各自記住上次的選擇。"""
    providers = list(PROVIDERS)
    default_idx = next((i for i, p in enumerate(providers) if "gemini" in p.lower()), 0)
    c1, c2, c3 = st.columns([1.2, 1.8, 1])
    provider = c1.selectbox("AI 服務", providers, index=default_idx, key="yt_provider")
    cfg = PROVIDERS[provider]
    options = st.session_state.get(f"yt_models_{provider}") or cfg["models"]
    choice = c2.selectbox("模型", list(options) + ["自訂…"], key=f"yt_model_sel_{provider}")
    model = choice
    if choice == "自訂…":
        model = c2.text_input("自訂模型 ID", key=f"yt_model_custom_{provider}", placeholder="貼上模型 ID")
    c3.markdown("<div style='height:1.9rem'></div>", unsafe_allow_html=True)
    if c3.button("🔄 列出可用模型", key=f"yt_list_models_{provider}"):
        try:
            with st.spinner("正在查詢可用模型…"):
                st.session_state[f"yt_models_{provider}"] = list_models(provider)
            st.rerun()
        except Exception as e:
            st.error(f"查詢失敗：{explain_error(provider, e)}")
    if has_key(provider):
        st.caption(f"✅ 已偵測到 {provider} 的 API Key")
    else:
        st.caption(f"⚠️ 找不到 {provider} 的 API Key，請在 .streamlit/secrets.toml 加入 "
                   f"{' 或 '.join(cfg['keys'])}，並重啟 Streamlit。")
    return provider, (model or "").strip()


def render_youtube_tab():
    st.subheader("📺 YouTube 後台數據 → AI 分析")
    st.caption("使用官方 YouTube Analytics API；數據通常有 2～3 天延遲。固定以「逐支影片＋完整模式」下載。")

    # ---------- 1. 條件 ----------
    channel_name = _channel_picker()

    is_all = channel_name == ALL_CHANNELS
    self_only = True
    if is_all:
        self_only = st.checkbox("只含自家頻道上傳的影片（排除第三方上傳、被認領的影片）", value=True, key="yt_self_only")
        st.caption("全部頻道＝YT Studio 選「CtiTV Inc.」的整體數據，並掃描已登錄頻道的上傳清單。"
                   "頻道多，追溯天數越長會越慢，第一次建議先用 7～30 天。")

    today = date.today()
    picked = st.date_input("選擇日期區間",
                           value=(today - timedelta(days=30), today - timedelta(days=3)),
                           max_value=today, key="yt_range")
    metrics = st.multiselect("指標", list(METRIC_LABELS), default=["engagedViews"],
                             format_func=METRIC_LABELS.get, key="yt_metrics")
    sort_opts = [m for m in metrics if m in SORTABLE] or ["engagedViews"]
    sort_by = st.selectbox("排名依據", sort_opts, format_func=METRIC_LABELS.get, key="yt_sort_by",
                           help="用這個指標排名，決定前 5 名與 AI 看到的排序。")
    lookback = st.number_input("往前追溯幾天內發布的影片", 0, 365, 30, step=10, key="yt_lookback",
                               help="這段期間被觀看的影片，有些是更早發布的。追溯越久越完整，但越慢；"
                                    "排名前 200 的熱門舊片一定會納入。可看涵蓋率來調整。")

    # ---------- 2. 下載 ----------
    if st.button("⬇️ 下載數據", type="primary", key="yt_fetch"):
        if not (channel_name or "").strip():
            st.warning("請先選擇或輸入頻道名稱。")
        elif not (isinstance(picked, tuple) and len(picked) == 2):
            st.warning("請選擇完整的起訖日期。")
        elif not metrics:
            st.warning("請至少選擇一個指標。")
        else:
            try:
                bar = st.progress(0.0, text="正在從 YouTube 後台取得資料…（首次會開啟瀏覽器授權）")

                def _progress(done, total, label):
                    bar.progress(done / total if total else 0.0, text=f"{label} {done}/{total}" if total else label)

                try:
                    st.session_state["yt_ds"] = fetch_dataset(channel_name, picked[0], picked[1], metrics,
                                                              sort_by, int(lookback), _progress, self_only)
                finally:
                    bar.empty()
                for k in ("yt_topics", "yt_chat"):
                    st.session_state.pop(k, None)
            except Exception as e:
                st.error(f"取得資料失敗：{e}")

    ds = st.session_state.get("yt_ds")
    if not ds:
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
    st.dataframe(localize(top5[top_cols]), hide_index=True, use_container_width=True)

    if ds.get("all_channels"):
        cb = channel_breakdown(df, rank)
        if not cb.empty:
            st.markdown("**各頻道加總**")
            st.dataframe(localize(cb), hide_index=True, use_container_width=True)

    show = localize(df)
    st.download_button("💾 下載成 CSV", show.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{ds['channel_title']}_{ds['start']}_{ds['end']}_video.csv",
                       mime="text/csv", key="yt_csv")

    # ---------- 4. 選擇 AI ----------
    st.divider()
    st.markdown("### 🤖 選擇 AI")
    provider, model = _model_picker()

    # ---------- 5. 議題分析（選用）----------
    if main:
        with st.expander("🏷️ 議題分析（選用）：AI 找出主要議題並替每支影片貼標籤，各議題的數字由程式精確加總",
                         expanded=bool(st.session_state.get("yt_topics"))):
            st.caption(f"會用上方選的 AI：{provider}｜{model or '（尚未選模型）'}。影片多時會分批呼叫，建議選較便宜的模型。"
                       f"議題以「{label}」由高到低排序。")
            auto = st.radio("議題來源", ["AI 自動找出主要議題（推薦）", "我自己指定議題"], horizontal=True,
                            key="yt_topic_mode").startswith("AI")
            if auto:
                c1, c2 = st.columns([1, 3])
                max_topics = int(c1.number_input("最多幾個議題", 3, 20, 10, key="yt_max_topics"))
                hint = c2.text_input("給 AI 的提示（選填）", key="yt_topic_hint",
                                     placeholder="例如：以新聞事件為主；人物與事件分開")
            else:
                topics_text = st.text_input("議題類別（用逗號分隔）",
                                            "政治, 社會, 財經, 國際, 娛樂, 生活健康, 體育, 其他", key="yt_topics_text")
            if st.button("開始分析議題", key="yt_topic_btn"):
                bar = st.progress(0.0, text="AI 分析中…")
                try:
                    cache = st.session_state.setdefault("yt_topic_cache", {})
                    ask = lambda text, q: ask_llm(provider, model, text, q)
                    prog = lambda d, t: bar.progress(d / t if t else 1.0, text=f"AI 分類中… {d}/{t}")
                    v = df.copy()
                    if auto:
                        bar.progress(0.0, text="AI 正在找出主要議題…")
                        v["topic"], used = auto_classify(v, ask, cache, rank, max_topics, hint, prog)
                    else:
                        used = [x.strip() for x in re.split(r"[,，、]", topics_text) if x.strip()]
                        v["topic"] = classify_videos(v, used, cache, progress=prog, llm=ask)
                    st.session_state["yt_topics"] = {
                        "videos": v, "topics": used, "rank": rank,
                        "summary": summarize_topics(v, METRIC_LABELS, rank, ct_all.get(rank))}
                except Exception as e:
                    st.error(f"議題分析失敗：{explain_error(provider, e)}")
                finally:
                    bar.empty()

            tp = st.session_state.get("yt_topics")
            if tp:
                tr = tp["rank"]
                st.caption("本次使用的議題：" + "、".join(tp["topics"]))
                st.dataframe(localize(tp["summary"]), hide_index=True, use_container_width=True)
                st.bar_chart(tp["summary"].set_index("議題")[tr])
                if ct_all.get(tr):
                    gap = ct_all[tr] - float(tp["videos"][tr].sum())
                    if gap > 0:
                        st.caption(f"影片表未涵蓋的差額：{gap:,.0f}（占頻道總量 {gap / ct_all[tr]:.1%}），不在上表任何議題內。")
                pick = st.selectbox("查看某議題的影片（可檢查分類是否合理）", tp["summary"]["議題"].tolist(), key="yt_topic_pick")
                vt = tp["videos"]
                show_cols = [c for c in ("title", "published", tr) if c in vt.columns]
                st.dataframe(localize(vt[vt["topic"] == pick].sort_values(tr, ascending=False)[show_cols]),
                             hide_index=True, use_container_width=True)
                st.caption("分析結果已加入下方對話的資料中（多一欄「議題」與議題統計表）。")

    # ---------- 6. 對話分析 ----------
    st.divider()
    st.markdown("### 💬 用 AI 分析這份資料")
    st.caption(f"AI 會讀到整份資料（全部 {len(df)} 支影片）與上方的總量對帳，直接輸入你的 prompt 即可。")

    history = st.session_state.setdefault("yt_chat", [])
    for m in history:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            if m.get("by"):
                st.caption(m["by"])

    with st.form("yt_chat_form", clear_on_submit=True):
        prompt = st.text_area("輸入你的 prompt", height=110,
                              placeholder="例如：請找出互動觀看次數最高的 10 支影片，歸納共同的議題與標題特色，並給我下週的選題建議。")
        sent = st.form_submit_button(f"送出（{provider}）")
    if history and st.button("🗑️ 清除對話", key="yt_chat_clear"):
        st.session_state["yt_chat"] = []
        st.rerun()

    tp = st.session_state.get("yt_topics")
    report_prompt = ""
    if tp:
        tlabel = METRIC_LABELS.get(tp["rank"], tp["rank"])
        report_prompt = (
            f"請依「議題統計」為《{ds['channel_title']}》寫一份 {ds['start']} ~ {ds['end']} 的議題流量摘要，"
            "風格參考：「《中天新聞》本期主要流量來自「台灣政治」（767 萬觀看數，177 支影片）、"
            "「颱風災害」（602 萬觀看數，123 支影片）。其中台灣政治類影片內容涵蓋某某人物與事件……」\n"
            "規則：\n"
            f"1. 依「{tlabel}」由高到低列出前 3～5 個議題；每個議題都要寫出 {tlabel}（直接使用統計表的「（萬）」欄位）與影片數，"
            "若統計表有「占頻道總量(%)」也一併寫出。\n"
            "2. 每個議題用一句話描述內容，依據「各議題表現最高的影片」的標題，點出代表性的人物或事件。\n"
            "3. 數字一律引用統計表，不要自行重新加總或換算；「其他」只有在占比很高時才簡短提及。\n"
            "4. 最後用一到兩句話總結本期流量特色，並說明對帳涵蓋率（資料是否涵蓋完整、差額有多大）。")
    report_clicked = bool(tp) and st.button("📝 一鍵產生議題流量摘要", key="yt_report_btn",
                                           help="依議題統計表，用固定格式寫出各議題的流量與影片數")

    run_prompt = prompt.strip() if (sent and prompt.strip()) else (report_prompt if report_clicked else "")
    if run_prompt:
        ds_ai = {**ds, "df": tp["videos"]} if tp else ds
        context = build_dataset_context(
            ds_ai, None,   # None＝整份資料都送給 AI
            topic_summary=tp["summary"] if tp else None,
            topic_top_text=topic_top_videos_text(tp["videos"], 6, tp["rank"]) if tp else "")
        convo = "\n".join(f"{'使用者' if m['role'] == 'user' else 'AI'}：{m['content'][:1500]}" for m in history[-6:])
        text = context + (f"\n\n【先前對話】\n{convo}" if convo else "")
        try:
            with st.spinner(f"{provider} 分析中…"):
                answer = ask_llm(provider, model, text, run_prompt)
            history.append({"role": "user", "content": "（一鍵產生議題流量摘要）" if report_clicked and not sent else run_prompt})
            history.append({"role": "assistant", "content": answer, "by": f"{provider}｜{model}"})
            st.rerun()
        except Exception as e:
            st.error(f"分析失敗：{explain_error(provider, e)}")
            st.caption(f"你剛才的 prompt：{run_prompt[:200]}")