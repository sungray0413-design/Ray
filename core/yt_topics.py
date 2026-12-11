"""core/yt_topics.py
AI 只負責替每支影片貼「議題標籤」，觀看數由 pandas 精確加總（避免 AI 算錯數字）。
"""
from __future__ import annotations

import json
import re

import pandas as pd

from core.ai_analysis import analyze_text

CHUNK = 100  # 每次請 AI 分類的影片數


def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


def _classify_chunk(lines: list[str], topics: list[str], ask=None) -> dict:
    ask = ask or analyze_text
    question = (
        f"請替下列每支影片，從這些議題中選一個最適合的：{'、'.join(topics)}。"
        "每行格式為「編號|標題|標籤」。"
        "只輸出一個 JSON 物件，鍵為編號（字串），值為議題名稱（必須是上述議題之一）。"
        "不要輸出任何其他文字、說明或程式碼區塊標記。"
    )
    for _ in range(2):  # 失敗時重試一次
        result = _parse_json(ask("\n".join(lines), question))
        if result:
            return result
    raise RuntimeError("AI 回傳的分類結果無法解析，請稍後再試，或減少日期範圍。")


def classify_videos(videos: pd.DataFrame, topics: list[str], cache: dict, progress=None, llm=None) -> pd.Series:
    """回傳與 videos 同 index 的議題 Series。cache 用來避免重複請 AI 分類同一支影片。
    llm：可選，函式 (text, question) -> str；沒給就用 core.ai_analysis.analyze_text。"""
    topics = [t.strip() for t in topics if t.strip()]
    if "其他" not in topics:
        topics.append("其他")
    key = "|".join(topics)

    v = videos.copy()
    for col, default in (("title", "(無標題)"), ("tags", "")):
        v[col] = v[col].fillna(default) if col in v.columns else default

    todo = [i for i in v.index if (key, v.at[i, "video"]) not in cache]
    for n in range(0, len(todo), CHUNK):
        batch = todo[n:n + CHUNK]
        lines = [f"{j}|{str(v.at[i, 'title'])[:80]}|{str(v.at[i, 'tags'])[:60]}" for j, i in enumerate(batch)]
        result = _classify_chunk(lines, topics, llm)
        for j, i in enumerate(batch):
            t = str(result.get(str(j), "其他")).strip()
            cache[(key, v.at[i, "video"])] = t if t in topics else "其他"
        if progress:
            progress(min(n + CHUNK, len(todo)), len(todo))

    return pd.Series([cache[(key, vid)] for vid in v["video"]], index=v.index)


ADDITIVE = ["views", "engagedViews", "estimatedMinutesWatched", "likes", "comments", "shares",
            "subscribersGained", "subscribersLost"]  # 可直接加總的指標（平均類指標不加總）


def summarize_topics(v: pd.DataFrame, labels: dict | None = None, main: str | None = None,
                     channel_total: float | None = None) -> pd.DataFrame:
    """依議題加總 v 裡存在的指標。v 需含 topic、video 欄位。
    main：用來排序與算占比的指標（預設第一個可加總指標）；channel_total：該指標的頻道整體總量（用來算占頻道總量的比例）。"""
    labels = labels or {}
    cols = [c for c in ADDITIVE if c in v.columns]
    agg = {"影片數": ("video", "count")}
    agg.update({c: (c, "sum") for c in cols})
    g = v.groupby("topic").agg(**agg).reset_index().rename(columns={"topic": "議題"})
    if cols:
        main = main if main in cols else cols[0]
        name = labels.get(main, main)
        total = g[main].sum()
        g[f"{name} 占比(%)"] = (g[main] / total * 100).round(1) if total else 0.0
        if channel_total:
            g[f"{name} 占頻道總量(%)"] = (g[main] / channel_total * 100).round(1)
        g[f"{name}（萬）"] = (g[main] / 10000).round(1)
        g[f"平均每支{name}"] = (g[main] / g["影片數"]).round(0)
        g = g.sort_values(main, ascending=False)
    return g.reset_index(drop=True)


def topic_top_videos_text(v: pd.DataFrame, n: int = 5, metric: str = "views") -> str:
    """每個議題中 metric 最高的 n 支影片（給 AI 解讀用）。"""
    if metric not in v.columns:
        return ""
    out = []
    for topic, grp in v.groupby("topic"):
        top = grp.sort_values(metric, ascending=False).head(n)
        out.append(f"## {topic}")
        out.append(top[["title", metric]].to_csv(index=False))
    return "\n".join(out)


# =====================================================================
# 議題流量分析：AI 歸納議題 → 每支影片貼標籤 → 程式精確加總 → 報告
# =====================================================================
def _parse_json_list(text: str) -> list:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return [str(x).strip() for x in data if str(x).strip()] if isinstance(data, list) else []


def discover_topics(df: pd.DataFrame, metric: str, llm, n_topics: int = 10,
                    top_n: int = 250, rand_n: int = 150, metric_label: str = "觀看次數") -> list[str]:
    """請 AI 從標題歸納出這段期間的主要議題名稱（事件/主題層級，例如「颱風災害」「法國示威」）。
    取 metric 最高的 top_n 支＋其餘影片隨機抽 rand_n 支，讓長尾的議題也有機會被看見。"""
    d = df.copy()
    d["title"] = d["title"].fillna("(無標題)") if "title" in d.columns else "(無標題)"
    d = d.sort_values(metric, ascending=False)
    tail = d.iloc[top_n:]
    pick = pd.concat([d.head(top_n), tail.sample(min(rand_n, len(tail)), random_state=0) if len(tail) else tail])
    lines = [f"{str(r['title'])[:60]}｜{metric_label} {int(r[metric]):,}" for _, r in pick.iterrows()]
    question = (
        f"以上是某個 YouTube 頻道在一段期間內的影片標題（約 {len(lines)} 支，含{metric_label}）。"
        f"請歸納出 {n_topics} 個以內的主要議題。要求：1) 以具體的主題或事件命名（例如「台灣政治」「颱風災害」「法國示威」「名人軼事」），"
        "不要用「新聞」「其他事件」這種籠統名稱；2) 每個名稱不超過 8 個字；3) 議題之間盡量不要重疊；"
        "4) 觀看數高的主題優先；5) 最後一定要有「其他」。"
        "只輸出一個 JSON 陣列，內容是議題名稱字串，不要任何其他文字或程式碼區塊標記。"
    )
    for _ in range(2):
        topics = _parse_json_list(llm("\n".join(lines), question))
        if topics:
            topics = [t for t in dict.fromkeys(topics) if t != "其他"][:n_topics]
            return topics + ["其他"]
    raise RuntimeError("AI 回傳的議題清單無法解析，請再試一次，或改用「我自己指定議題」。")


def analyze_topics(df: pd.DataFrame, topics: list[str], cache: dict, llm, main: str,
                   labels: dict | None = None, progress=None, top_n: int = 6) -> dict:
    """替每支影片貼議題標籤，並精確加總。回傳 videos / summary / top_text。"""
    v = df.copy()
    v["topic"] = classify_videos(v, topics, cache, progress=progress, llm=llm)
    return {"videos": v, "summary": summarize_topics(v, labels, main),
            "top_text": topic_top_videos_text(v, top_n, main)}


DEFAULT_REPORT_INSTRUCTION = (
    "請用繁體中文寫一份「議題流量報告」。依頻道分段，每段以《頻道名》開頭。"
    "每個頻道挑出流量最高的 2～4 個議題，使用我提供的精確數字（以「萬」為單位，例如 767 萬觀看數）並標註影片支數，"
    "再用一兩句話根據該議題熱門影片的標題，說明內容（人物、事件）。"
    "不要自行重算或編造數字與人物；「其他」不當成主要議題；若頻道有「未列入」的差額，請在該頻道末尾簡短註明。"
)


def build_topic_report_prompt(reports: dict, labels: dict, localize) -> str:
    """把各頻道的議題統計整理成給 AI 的文字。reports: {頻道名: {...}}，localize: 欄位中文化函式。"""
    parts = []
    for ch, r in reports.items():
        m = r["metric"]
        head = [f"=== 《{ch}》 ===", f"區間：{r['start']} ~ {r['end']}；主要指標：{labels.get(m, m)}（議題依此排序）"]
        totals, df_sum = r.get("totals") or {}, r.get("sums") or {}
        gap = [f"{labels.get(c, c)}：頻道總量 {t:,.0f}，影片表加總 {df_sum.get(c, 0):,.0f}"
               f"（涵蓋 {df_sum.get(c, 0) / t:.1%}）" for c, t in totals.items() if t]
        if gap:
            head.append("頻道總量對帳（差額為未列入的影片）：" + "；".join(gap))
        head.append("【議題統計（程式精確加總）】\n" + localize(r["summary"]).to_csv(index=False))
        head.append("【各議題熱門影片（標題,指標值）】\n" + r["top_text"])
        parts.append("\n".join(head))
    return "\n\n".join(parts)


# ---------- 讓 AI 自己找出這段期間的主要議題 ----------
def _parse_json_list(text: str) -> list:
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


def discover_topics(videos: pd.DataFrame, ask, metric: str = "views", sample_n: int = 300,
                    max_topics: int = 10, hint: str = "") -> list[str]:
    """用指標最高的前 sample_n 支影片標題，請 AI 歸納出這段期間的主要流量議題名稱。"""
    v = videos.sort_values(metric, ascending=False) if metric in videos.columns else videos
    v = v.head(sample_n)
    values = v[metric] if metric in v.columns else [0] * len(v)
    lines = [f"{str(t)[:80]}｜{int(x):,}" for t, x in zip(v["title"].fillna("(無標題)"), values)]
    question = (
        f"以上是某 YouTube 頻道在一段期間內指標最高的影片（格式：標題｜指標數值）。"
        f"請歸納出最多 {max_topics} 個「主要流量議題」。要求：\n"
        "1. 議題要具體到事件或主題，例如「台灣政治」「颱風災害」「法國示威」「名人軼事」「交通事故」，"
        "不要只寫「社會」「國際」這種過於籠統的詞。\n"
        "2. 以流量大小為優先，盡量涵蓋多數影片。\n"
        "3. 議題之間不要重疊，名稱 2～8 個字。\n"
        + (f"4. 補充提示：{hint}\n" if hint.strip() else "")
        + "只輸出一個 JSON 陣列，例如 [\"台灣政治\",\"颱風災害\"]，不要任何其他文字。")
    for _ in range(2):  # 解析失敗時重試一次
        names = _parse_json_list(ask("\n".join(lines), question))
        topics = []
        for n in names:
            n = str(n).strip()
            if n and n != "其他" and n not in topics:
                topics.append(n)
        if topics:
            return topics[:max_topics]
    return []


def auto_classify(videos: pd.DataFrame, ask, cache: dict, metric: str = "views", max_topics: int = 10,
                  hint: str = "", progress=None) -> tuple[pd.Series, list[str]]:
    """AI 先找出主要議題，再替每支影片貼標籤。若「其他」占比太高，會從「其他」裡再找一輪新議題。"""
    topics = discover_topics(videos, ask, metric, 300, max_topics, hint)
    if not topics:
        raise RuntimeError("AI 沒有回傳可用的議題。請重試、換一個模型，或改用「我自己指定議題」。")
    series = classify_videos(videos, topics, cache, progress=progress, llm=ask)

    if metric in videos.columns:
        total = videos[metric].sum()
        other = series == "其他"
        if total and other.sum() >= 30 and videos.loc[other, metric].sum() / total > 0.25:
            sub = videos[other]
            extra = [t for t in discover_topics(sub, ask, metric, 200, max(3, max_topics // 2), hint) if t not in topics]
            if extra:
                sub_series = classify_videos(sub, extra, cache, progress=progress, llm=ask)
                series = series.copy()
                series.loc[sub_series.index] = sub_series
                topics = topics + extra
    return series, topics