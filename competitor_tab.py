"""competitor_tab.py（放在專案根目錄，與 app.py 同層）

競頻分析分頁：和「YouTube 分析」分頁同樣的流程（選頻道／分類 → 日期區間 → 排名 → AI 議題／摘要／對話），
差別是：資料來源是 YouTube「公開數據」＋自己累積的快照，頻道是「不在你自己頻道清單裡」的所有對手。
"""
import re
from datetime import date, timedelta

import pandas as pd
import streamlit as st

from core import competitor_yt as cy
from core.llm import PROVIDERS, ask_llm, explain_error, has_key, list_models
from core.yt_topics import auto_classify, classify_videos, summarize_topics, topic_top_videos_text

K = "cp_"   # session_state / widget key 前綴，避免和 YouTube 分析分頁的元件撞名
LABELS = {"views": "觀看次數"}


# ---------------------------------------------------------------- AI 選擇器
def _model_picker() -> tuple[str, str]:
    providers = list(PROVIDERS)
    default_idx = next((i for i, p in enumerate(providers) if "gemini" in p.lower()), 0)
    c1, c2, c3 = st.columns([1.2, 1.8, 1])
    provider = c1.selectbox("AI 服務", providers, index=default_idx, key=K + "provider")
    cfg = PROVIDERS[provider]
    options = st.session_state.get(f"{K}models_{provider}") or cfg["models"]
    choice = c2.selectbox("模型", list(options) + ["自訂…"], key=f"{K}model_sel_{provider}")
    model = choice
    if choice == "自訂…":
        model = c2.text_input("自訂模型 ID", key=f"{K}model_custom_{provider}", placeholder="貼上模型 ID")
    c3.markdown("<div style='height:1.9rem'></div>", unsafe_allow_html=True)
    if c3.button("🔄 列出可用模型", key=f"{K}list_models_{provider}"):
        try:
            with st.spinner("正在查詢可用模型…"):
                st.session_state[f"{K}models_{provider}"] = list_models(provider)
            st.rerun()
        except Exception as e:
            st.error(f"查詢失敗：{explain_error(provider, e)}")
    if has_key(provider):
        st.caption(f"✅ 已偵測到 {provider} 的 API Key")
    else:
        st.caption(f"⚠️ 找不到 {provider} 的 API Key，請在 .streamlit/secrets.toml 加入 {' 或 '.join(cfg['keys'])}")
    return provider, (model or "").strip()


# ---------------------------------------------------------------- 頻道清單
def _pool_panel():
    pool = cy.pool_df()
    counts = cy.pool_counts()
    pending = counts.get(cy.PENDING, 0)
    title = (f"📚 頻道清單與分類（競頻 {counts.get(cy.RESOLVED, 0) + counts.get(cy.CHECK, 0)} 個｜"
             f"自家 {counts.get(cy.OWN, 0)} 個｜待解析 {pending} 個）") if not pool.empty else "📚 頻道清單與分類（尚未匯入）"
    with st.expander(title, expanded=pool.empty or pending > 0):
        if pool.empty:
            st.info("先匯入預設清單：綜合新聞類、社會獵奇類、生活財經類、健康類、娛樂類、戲劇類，共 150 個頻道。"
                    "已登錄在你自家頻道清單（config/yt_channels.json）的頻道會自動歸為「自家」，其餘全部是競頻。")
            if st.button("📥 匯入預設清單", type="primary", key=K + "seed_btn"):
                try:
                    r = cy.load_pool_seed()
                    st.success(f"已匯入 {r['added']} 個：自動比對為自家頻道 {r['own']} 個（不列入競頻），待解析 {r['pending']} 個。")
                    st.rerun()
                except Exception as e:
                    st.error(f"匯入失敗（找不到 config/competitor_pool.json？）：{e}")
        else:
            c = st.columns(5)
            for col, key in zip(c, (cy.RESOLVED, cy.CHECK, cy.PENDING, cy.NOTFOUND, cy.OWN)):
                col.metric(key, counts.get(key, 0))
            st.caption("**自家**＝在你自己的頻道清單裡，不列入競頻；**需確認**＝用名稱搜尋到的第一個頻道，名稱和清單不太一樣，請核對。")

            todo = pool[pool["狀態"].isin([cy.PENDING, cy.CHECK, cy.NOTFOUND])].drop(columns=["channel_id"]).copy()
            if not todo.empty:
                st.markdown("**尚未確定的頻道**（想精準又省額度：在最右欄貼上該頻道的網址或 @帳號，再按「套用」）")
                todo["網址或@帳號（選填）"] = ""
                edited = st.data_editor(
                    todo, hide_index=True, use_container_width=True, key=K + "pool_editor",
                    disabled=[c for c in todo.columns if c != "網址或@帳號（選填）"])
                overrides = {(r["分類"], r["頻道名稱"]): r["網址或@帳號（選填）"]
                             for _, r in edited.iterrows() if str(r["網址或@帳號（選填）"]).strip()}
                limit = int(st.number_input("每次最多用名稱搜尋幾個", 1, 100, 40, key=K + "resolve_n",
                                            help="用名稱搜尋每個要 100 units，每日免費額度 10,000；40 個約 4,000。"))
                b1, b2 = st.columns(2)
                run_pending = b1.button(f"🔎 搜尋待解析頻道（約 {min(limit, pending) * 101:,} units）",
                                        key=K + "resolve_btn", disabled=pending == 0)
                run_over = b2.button(f"✅ 套用上表填的網址／帳號（{len(overrides)} 個）", key=K + "override_btn",
                                     disabled=not overrides)
                if run_pending or run_over:
                    bar = st.progress(0.0, text="開始…")
                    try:
                        r = cy.resolve_pool(limit if run_pending else 0, overrides,
                                            lambda d, t, label: bar.progress(d / t if t else 1.0, text=f"{label} {d}/{t}"))
                        st.success(f"完成：已解析 {r['resolved']}、需確認 {r['check']}、自家 {r['own']}、"
                                   f"找不到 {r['notfound']}；約用了 {r['units']:,} units。")
                        if r["stopped"]:
                            st.warning(r["stopped"])
                    except Exception as e:
                        st.error(f"解析失敗：{cy.api_error(e)}")
                    finally:
                        bar.empty()
            else:
                st.success("清單裡的頻道都已確定。")

            own_n = counts.get(cy.OWN, 0)
            if own_n:
                with cy._db() as con:
                    tracked_own = con.execute("SELECT COUNT(*) FROM channels WHERE is_own=1 AND tracked=1").fetchone()[0]
                want = st.checkbox(f"也追蹤清單中的我的頻道（{own_n} 個，用公開數據對照；會多花額度）",
                                   value=tracked_own > 0, key=K + "track_own")
                if want != (tracked_own > 0):
                    cy.set_track_own(want)
                    st.rerun()

            with st.expander("完整清單"):
                st.dataframe(pool.drop(columns=["channel_id"]), hide_index=True, use_container_width=True)

        st.markdown("**手動加入其他頻道**（每行一個網址、@帳號或頻道 ID；歸類為「未分類」）")
        text = st.text_area("頻道", height=90, key=K + "add", label_visibility="collapsed",
                            placeholder="https://www.youtube.com/@xxxx\n@xxxx")
        if st.button("加入", key=K + "add_btn"):
            lines = [x for x in text.splitlines() if x.strip()]
            if not lines:
                st.warning("請先貼上至少一個頻道。")
            else:
                try:
                    with st.spinner("查詢頻道中…"):
                        st.dataframe(cy.register_channels(lines), hide_index=True, use_container_width=True)
                except Exception as e:
                    st.error(f"加入失敗：{cy.api_error(e)}")


# ---------------------------------------------------------------- 主畫面
def norm_eq(a: str, b: str) -> bool:
    return cy.norm(str(a)) == cy.norm(str(b))


def _scope_picker(meta: pd.DataFrame):
    opts = {"★ 全部競頻": meta}
    for cat in meta["category"].unique():
        opts[f"分類｜{cat}"] = meta[meta["category"] == cat]
    for r in meta.itertuples():
        # 清單名稱和 YouTube 上的頻道名不同時兩個都列出，用哪個名字都搜得到
        extra = f"（{r.title}）" if r.title and not norm_eq(r.title, r.name) else ""
        opts[f"{r.category}｜{r.name}{extra}"] = meta[meta["channel_id"] == r.channel_id]
    label = st.selectbox(f"頻道／分類（追蹤中 {len(meta)} 個頻道；可輸入文字搜尋）", list(opts), key=K + "scope")
    return label, opts[label]


def render_competitor_tab():
    st.subheader("🥊 競頻分析（YouTube 公開數據）")
    st.caption("對象是「不在你自己頻道清單裡」的所有頻道。用 YouTube 公開觀看數＋自己累積的每日快照，"
               "看不到觀看時長、流量來源等後台指標。")

    if not cy.has_api_key():
        st.error("找不到 YOUTUBE_API_KEY。請把 `YOUTUBE_API_KEY = \"AIza...\"` 加進 .streamlit/secrets.toml"
                 "（或環境變數），然後重啟 Streamlit。")
        return

    _pool_panel()
    if cy.channel_meta(include_own=True).empty:
        n = cy.pool_counts().get(cy.PENDING, 0)
        st.info(f"還沒有可分析的競頻頻道（待解析 {n} 個）。請展開上方「📚 頻道清單與分類」，"
                "按「🔎 搜尋待解析頻道」（每次約 40 個）或貼上頻道網址／@帳號，解析完成後這裡才會出現篩選條件。")
        return

    # ---------- 1. 條件（和「YouTube 分析」分頁一樣）----------
    meta_all = cy.channel_meta(include_own=True)
    has_own = bool(meta_all["is_own"].any())
    include_own = st.checkbox("同時顯示我的頻道（🏠，對照用）", value=False, key=K + "inc_own") if has_own else False
    meta = cy.channel_meta(include_own=include_own)
    if meta.empty:
        st.info("目前沒有追蹤中的競頻頻道。")
        return
    label, scope = _scope_picker(meta)
    ids = scope["channel_id"].tolist()

    today = date.today()
    last_end = today.replace(day=1) - timedelta(days=1)
    picked = st.date_input("選擇日期區間", value=(last_end.replace(day=1), last_end), max_value=today, key=K + "range")
    st.caption("指標：公開數據只有「觀看次數」（沒有互動觀看次數、觀看時長等後台指標），排名依據固定為觀看次數。"
               "區間觀看次數 = 區間末快照 − 區間前快照。")
    lookback = int(st.number_input("往前追溯幾天內發布的影片", 7, 365, 60, step=7, key=K + "lookback",
                                   help="這段期間發布的影片，每次下載都會更新觀看數；更早的舊片長尾流量不追蹤（會反映在涵蓋率）。"
                                        "月報建議 60 天以上，才抓得到上個月發布、這個月還有流量的影片；越久越完整，也越耗時間。"))
    after_days = int(st.number_input("沒有區間內的快照時，最多採用區間結束後幾天內的快照（近似）", 8, 60, 8, key=K + "after_days",
                                     help="例如 10 月的區間，若最近一張快照是 11/9（結束後 9 天），要把這裡調到 9 以上才採用。"
                                          "採用的快照離區間結束越久，會多含越多區間之後的觀看，數字偏高，僅供參考。"))
    compare = st.checkbox("與上一期比較（整月比上個月；其他區間比緊接在前、同樣長度的區間）", value=True, key=K + "cmp")

    dates = cy.snapshot_dates()
    est = cy.estimate_quota(lookback, ids)
    st.caption(f"已累積 {len(dates)} 天快照（{dates[0] + ' ~ ' + dates[-1] if dates else '尚無'}）。"
               + (f"本次下載預估約 {est:,} units（免費每日 10,000，和其他分頁共用）。" if est is not None else
                  f"第一次下載會掃描 {len(ids)} 個頻道的影片清單，額度視發片量而定；一次做不完會停下來，請改選較小的分類、隔天再做。")
               + " 做月報只需每月在月底或次月 1 日按一次「下載數據」，不必每天拍；上個月那張快照同時是這個月的起點。")

    # ---------- 2. 下載 ----------
    b1, b2 = st.columns([1, 2])
    fetch = b1.button("⬇️ 下載數據", type="primary", key=K + "fetch",
                      help="先呼叫 YouTube API 更新今天的快照，再依快照計算區間觀看次數。")
    reuse = b2.button("📊 不更新，直接用已存的快照分析", key=K + "reuse")
    if fetch or reuse:
        if not (isinstance(picked, tuple) and len(picked) == 2):
            st.warning("請選擇完整的起訖日期。")
        else:
            try:
                if fetch:
                    bar = st.progress(0.0, text="正在從 YouTube 取得資料…")
                    try:
                        res = cy.take_snapshot(lookback, ids, lambda d, t, lb: bar.progress(
                            d / t if t else 1.0, text=f"{lb} {d}/{t}" if t else lb))
                    finally:
                        bar.empty()
                    if res.get("stopped"):
                        st.warning(res["stopped"] + "（這次沒有存新快照；以下用已存的快照分析。）")
                    else:
                        st.success(f"快照完成：{res['channels']} 個頻道，新增 {res['new_videos']} 支影片，更新 {res['updated']} 支的觀看數。")
                        if res.get("empty"):
                            st.warning("這些頻道這次一支影片都沒抓到（點網址打開看看是不是你要的頻道、有沒有近期影片）：\n\n" +
                                       "\n".join("- " + x for x in res["empty"][:15]) +
                                       "\n\n可能原因：① 在「往前追溯」天數內沒有發布影片（可調大天數）；"
                                       "② 解析到的頻道不對（請到清單檢查「需確認」，用網址覆蓋）；③ 頻道已停更或影片全部設為非公開。")
                start, end = picked
                df, info = cy.compute_range(start, end, ids, after_days)
                prev_df, prev_ch, notes = None, None, []
                if compare:
                    ps, pe = cy.prev_range(start, end)
                    prev_df, pinfo = cy.compute_range(ps, pe, ids)
                    prev_ch = cy.channel_totals(ps, pe, ids, after_days)
                    if pinfo["mode"] == "無資料":
                        prev_df = None
                        notes.append(f"沒有 {ps} ~ {pe} 的快照，無法計算名次變化。")
                    elif pinfo["mode"] != "快照差值":
                        notes.append(f"上一期（{ps} ~ {pe}）{pinfo['mode']}，名次變化僅供參考。")
                st.session_state[K + "ds"] = {"label": label, "start": start, "end": end, "scope": scope,
                                              "df": df, "info": info, "prev_df": prev_df, "notes": notes,
                                              "ch_tot": cy.channel_totals(start, end, ids, after_days), "prev_ch_tot": prev_ch}
                for k in (K + "topics", K + "chat"):
                    st.session_state.pop(k, None)
            except Exception as e:
                st.error(f"取得資料失敗：{cy.api_error(e)}")

    ds = st.session_state.get(K + "ds")
    if not ds:
        return
    label, start, end, scope = ds["label"], ds["start"], ds["end"], ds["scope"]
    df, info, prev_df = ds["df"], ds["info"], ds["prev_df"]

    # ---------- 3. 資料摘要 ----------
    if info["mode"] == "無資料":
        dts = cy.snapshot_dates(scope["channel_id"].tolist())   # 只看「目前選的頻道」有沒有快照
        later = [d for d in dts if d > end.isoformat()]
        if not dts:
            st.warning("你選的這個範圍的頻道還沒有任何影片快照（別的頻道的快照不算）。可能是：① 在「往前追溯」天數內沒有發布影片，"
                       "請調大天數再按「⬇️ 下載數據」；② 解析到的頻道不對（到清單檢查「需確認」）；③ 還沒下載過。")
        elif later and (date.fromisoformat(later[0]) - end).days > after_days:
            gap = (date.fromisoformat(later[0]) - end).days
            st.warning(f"這個區間內沒有快照；最近一張在區間結束後第 {gap} 天（{later[0]}），超出目前容許的 {after_days} 天。"
                       f"若要用它近似，請把上方「最多採用區間結束後幾天內的快照」調到 {gap} 以上，再按「📊 不更新，直接用已存的快照分析」。"
                       "（離區間結束越久，數字越偏高。）")
        else:
            st.warning(f"這個範圍的快照日期是 {', '.join(dts[-5:])}，都不在這個區間可用的範圍內。"
                       "請改選日期區間，或按「⬇️ 下載數據」拍一張新的。")
        return
    st.success(f"✅ 已載入：{label}｜{start} ~ {end}｜共 {len(df):,} 支影片")
    if info["mode"] == "快照差值":
        st.info(f"計算方式：快照差值（區間末快照 − 區間前快照），共 {info['exact']} 支影片。")
        if info["with_base"] == 0:
            st.caption("目前還沒有區間前的快照，只統計區間內發布的影片（舊影片的長尾流量未納入）。")
    elif info["mode"] == "發布日近似":
        st.warning(f"這個區間內還沒有快照，改用區間結束後最早的快照（{info['snap_to']}）：只統計區間內發布的影片，"
                   "觀看數是累計值（可能含區間結束後的觀看，不含舊影片的長尾流量），僅供參考。")
    else:
        st.warning(f"混合算法：精確 {info['exact']} 支，近似 {info['approx']} 支（區間內缺快照，用結束後最早的快照）。")
    if info["excluded"]:
        st.caption(f"另有 {info['excluded']} 支影片缺少基準快照，未納入（通常是開始追蹤前就發布的舊影片）。")
    for n in ds["notes"]:
        st.caption(n)

    rank = cy.channel_ranking(df, scope, prev_df, ds.get("ch_tot"), ds.get("prev_ch_tot"),
                              cy.channel_subs(scope["channel_id"].tolist()))

    # ---------- 3. 摘要與排名 ----------
    total = int(rank["月觀看"].sum())
    n_data = int((rank["月觀看"] > 0).sum())
    whole = rank[rank["資料來源"] == "頻道整體"]
    m = st.columns(5)
    m[0].metric("月觀看次數（合計）", f"{total:,}")
    m[1].metric("追蹤到的影片數", f"{len(df):,}")
    m[2].metric("SHORTS 占比（追蹤影片）",
                f"{df.loc[df['format'] == 'SHORTS', 'views'].sum() / df['views'].sum():.1%}" if df["views"].sum() else "—")
    cov_den = whole["月觀看"].sum()
    m[3].metric("涵蓋率", f"{whole['追蹤影片觀看'].sum() / cov_den:.1%}" if cov_den else "—",
                help="追蹤到的影片觀看 ÷ 頻道整體月觀看。差額多半是追溯天數外的舊影片長尾流量。")
    m[4].metric("有資料的頻道", f"{n_data} / {len(rank)}")
    n_est = int((rank["資料來源"] != "頻道整體").sum())
    st.caption("**月觀看**＝頻道整體在這個區間內被看的次數（只要區間內有觀看就算，不論影片哪天發布；"
               "頻道公開的累計總觀看數在區間末與區間前相減）。**VOD／SHORTS、涵蓋率、議題**則來自追蹤到的影片。"
               + (f" 目前有 {n_est} 個頻道缺區間前或區間末的頻道快照，「資料來源」顯示為「追蹤影片加總」（近似，只含追蹤期內發布的影片）。" if n_est else ""))
    if n_data < len(rank):
        st.caption("有些頻道沒有資料：可能還沒對它們拍過快照，或這個區間內沒有觀看。")

    show_cols = ["分類", "項次", "頻道", "訂閱人數（萬）", "月觀看（萬）", "與上期比較(%)", "上期觀看（萬）", "名次變化",
                 "資料來源", "涵蓋率(%)", "VOD觀看", "SHORTS觀看", "SHORTS占比(%)", "影片數"]
    show_cols = [c for c in show_cols if c in rank.columns]
    cats = list(dict.fromkeys(rank["分類"]))
    if len(cats) > 1:
        tabs = st.tabs(["全部"] + cats)
        with tabs[0]:
            st.dataframe(rank[show_cols], hide_index=True, use_container_width=True)
        for t, cat in zip(tabs[1:], cats):
            with t:
                st.dataframe(rank[rank["分類"] == cat][show_cols[1:]], hide_index=True, use_container_width=True)
    else:
        st.dataframe(rank[show_cols], hide_index=True, use_container_width=True)
    st.caption("項次是「分類內」的名次。名次變化：▲ 上升、▼ 下降。")

    chart = rank[rank["月觀看"] > 0].sort_values("月觀看", ascending=False).head(20)
    if not chart.empty:
        st.bar_chart(chart.set_index("頻道")[["VOD觀看", "SHORTS觀看"]])

    st.markdown("**觀看次數最高的前 5 支影片**")
    names = dict(zip(scope["channel_id"], scope["name"]))
    top5 = df.sort_values("views", ascending=False).head(5).assign(頻道=lambda d: d["channel_id"].map(names))
    st.dataframe(top5[["頻道", "title", "format", "published", "views"]].rename(
        columns={"title": "標題", "format": "格式", "published": "發布時間", "views": "觀看"}),
        hide_index=True, use_container_width=True)

    d1, d2 = st.columns(2)
    safe = re.sub(r'[\\/:*?"<>|｜★\s]+', "_", label).strip("_")
    d1.download_button("💾 下載排名 CSV", rank[show_cols].to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{safe}_{start}_{end}_rank.csv", mime="text/csv", key=K + "csv_rank")
    cat_of = dict(zip(scope["channel_id"], scope["category"]))
    vids_out = pd.DataFrame({
        "分類": df["channel_id"].map(cat_of), "頻道": df["channel_id"].map(names), "標題": df["title"],
        "格式": df["format"], "發布時間": df["published"], "觀看次數": df["views"], "累計觀看次數": df["total_views"],
        "影片長度(秒)": df["duration_sec"], "影片 ID": df["video"]})
    d2.download_button("💾 下載成 CSV（逐支影片）", vids_out.to_csv(index=False).encode("utf-8-sig"),
                       file_name=f"{safe}_{start}_{end}_video.csv", mime="text/csv", key=K + "csv_vid")

    if df.empty:
        st.warning("這個條件下沒有影片資料。")
        return

    # ---------- 4. 選擇 AI ----------
    st.divider()
    st.markdown("### 🤖 選擇 AI")
    provider, model = _model_picker()
    ask = lambda text, q: ask_llm(provider, model, text, q, system=cy.SYSTEM)

    # ---------- 5. 議題分析 ----------
    with st.expander("🏷️ 議題分析（選用）：AI 找出主要議題並替影片貼標籤，各議題的數字由程式精確加總",
                     expanded=bool(st.session_state.get(K + "topics"))):
        st.caption(f"範圍：{label}。會用上方選的 AI：{provider}｜{model or '（尚未選模型）'}。"
                   "影片很多時，只分類觀看數最高的前 N 支，以免呼叫次數太多。")
        n_vid = int(st.number_input("分類觀看數前幾支影片", 50, 3000, min(300, max(50, len(df))), step=50, key=K + "topic_n"))
        auto = st.radio("議題來源", ["AI 自動找出主要議題（推薦）", "我自己指定議題"], horizontal=True,
                        key=K + "topic_mode").startswith("AI")
        if auto:
            c1, c2 = st.columns([1, 3])
            max_topics = int(c1.number_input("最多幾個議題", 3, 20, 10, key=K + "max_topics"))
            hint = c2.text_input("給 AI 的提示（選填）", key=K + "topic_hint", placeholder="例如：以新聞事件為主；人物與事件分開")
        else:
            topics_text = st.text_input("議題類別（用逗號分隔）", "政治, 社會, 財經, 國際, 娛樂, 生活健康, 體育, 其他",
                                        key=K + "topics_text")
        if st.button("開始分析議題", key=K + "topic_btn"):
            bar = st.progress(0.0, text="AI 分析中…")
            try:
                cache = st.session_state.setdefault(K + "topic_cache", {})
                prog = lambda d, t: bar.progress(d / t if t else 1.0, text=f"AI 分類中… {d}/{t}")
                v = df.sort_values("views", ascending=False).head(n_vid).copy()
                if auto:
                    bar.progress(0.0, text="AI 正在找出主要議題…")
                    v["topic"], used = auto_classify(v, ask, cache, "views", max_topics, hint, prog)
                else:
                    used = [x.strip() for x in re.split(r"[,，、]", topics_text) if x.strip()]
                    v["topic"] = classify_videos(v, used, cache, progress=prog, llm=ask)
                st.session_state[K + "topics"] = {
                    "key": (label, start, end), "videos": v, "topics": used,
                    "summary": summarize_topics(v, LABELS, "views", cov[1] if cov else total)}
            except Exception as e:
                st.error(f"議題分析失敗：{explain_error(provider, e)}")
            finally:
                bar.empty()
        tp = st.session_state.get(K + "topics")
        if tp and tp["key"] == (label, start, end):
            st.caption("本次使用的議題：" + "、".join(tp["topics"]) +
                       f"（涵蓋 {len(tp['videos']):,} 支影片，占全部影片 {len(tp['videos']) / len(df):.0%}）")
            st.dataframe(tp["summary"], hide_index=True, use_container_width=True)
            st.bar_chart(tp["summary"].set_index("議題")["views"])
            pick = st.selectbox("查看某議題的影片（檢查分類是否合理）", tp["summary"]["議題"].tolist(), key=K + "topic_pick")
            vt = tp["videos"]
            st.dataframe(vt[vt["topic"] == pick].sort_values("views", ascending=False)[["title", "format", "views"]]
                         .rename(columns={"title": "標題", "format": "格式", "views": "觀看"}),
                         hide_index=True, use_container_width=True)
            st.caption("分析結果已加入下方對話的資料中。")
        else:
            tp = None

    # ---------- 6. 摘要與對話 ----------
    st.divider()
    st.markdown("### 💬 用 AI 分析這份資料")
    st.caption("AI 會讀到各頻道排名表（程式精確計算）與各頻道熱門影片標題。")

    history = st.session_state.setdefault(K + "chat", [])
    for msg in history:
        with st.chat_message(msg["role"]):
            st.markdown(msg["content"])
            if msg.get("by"):
                st.caption(msg["by"])

    with st.form(K + "chat_form", clear_on_submit=True):
        prompt = st.text_area("輸入你的 prompt", height=110,
                              placeholder="例如：哪些頻道靠 SHORTS 撐起流量？它們的熱門議題有什麼共通點？")
        sent = st.form_submit_button(f"送出（{provider}）")
    c1, c2 = st.columns([1, 1])
    n_top = int(c2.number_input("摘要：每個分類取前幾名", 1, 20, 5, key=K + "n_top"))
    report_clicked = c1.button("📝 一鍵產生各頻道流量重點摘要", key=K + "report_btn",
                               help="依排名，用固定格式為各分類前幾名寫一兩句流量重點（結構與數字由程式提供）")
    if history and st.button("🗑️ 清除對話", key=K + "chat_clear"):
        st.session_state[K + "chat"] = []
        st.rerun()

    run_prompt = prompt.strip() if (sent and prompt.strip()) else (cy.SUMMARY_QUESTION if report_clicked else "")
    if run_prompt:
        if report_clicked and not sent:
            context = f"區間：{start} ~ {end}（{info['mode']}）\n\n" + cy.build_summary_text(rank, df, n_top)
        else:
            context = cy.build_context(rank, df, start, end, info,
                                       topic_summary=tp["summary"] if tp else None)
            if tp:
                context += "\n\n【各議題熱門影片】\n" + topic_top_videos_text(tp["videos"], 6, "views")
        convo = "\n".join(f"{'使用者' if m['role'] == 'user' else 'AI'}：{m['content'][:1500]}" for m in history[-6:])
        text = context + (f"\n\n【先前對話】\n{convo}" if convo else "")
        try:
            with st.spinner(f"{provider} 分析中…"):
                answer = ask_llm(provider, model, text, run_prompt, system=cy.SYSTEM)
            history.append({"role": "user", "content": "（一鍵產生各頻道流量重點摘要）" if report_clicked and not sent else run_prompt})
            history.append({"role": "assistant", "content": answer, "by": f"{provider}｜{model}"})
            st.rerun()
        except Exception as e:
            st.error(f"分析失敗：{explain_error(provider, e)}")