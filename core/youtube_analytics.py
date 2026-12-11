"""core/youtube_analytics.py
透過官方 YouTube Analytics API 取得頻道數據（等同 YT Studio 後台資料）。

支援兩種模式：
1. 內容擁有者模式（YT Studio「進階模式」）：帳號是 CMS 內容管理員，可管理多個頻道。
2. 一般模式：帳號直接擁有該頻道。
"""
from __future__ import annotations

import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path

import pandas as pd
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

ROOT = Path(__file__).parent.parent
CLIENT_SECRET = ROOT / "config" / "client_secret.json"   # 從 Google Cloud 下載
TOKEN_FILE = ROOT / "config" / "yt_token.json"           # 首次授權後自動產生
SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
    "https://www.googleapis.com/auth/youtubepartner",    # 內容擁有者（CMS）模式需要
]
PARTNER_OWNERS_URL = "https://youtubepartner.googleapis.com/youtube/partner/v1/contentOwners"
CHANNEL_ID_RE = re.compile(r"UC[\w-]{22}")
CHANNEL_CACHE = ROOT / "config" / "yt_channels.json"   # 頻道清單快取
ALL_CHANNELS = "★ 全部頻道（CtiTV Inc.）"   # 下拉選單的特殊選項：以內容擁有者身分一次下載所有頻道

TRAFFIC_LABELS = {
    "YT_SEARCH": "YouTube 搜尋",
    "RELATED_VIDEO": "建議影片",
    "SUGGESTED_VIDEO": "建議影片",
    "BROWSE_FEATURES": "瀏覽功能（首頁/訂閱內容）",
    "EXT_URL": "外部網站",
    "NO_LINK_EMBEDDED": "嵌入式播放器",
    "NO_LINK_OTHER": "直接輸入或不明",
    "PLAYLIST": "播放清單",
    "YT_CHANNEL": "頻道頁面",
    "NOTIFICATION": "通知",
    "SHORTS": "Shorts 動態",
    "END_SCREEN": "結束畫面",
    "YT_OTHER_PAGE": "其他 YouTube 頁面",
}

# ---------- 多執行緒：googleapiclient 的 service 物件不是 thread-safe，每個執行緒各建一份 ----------
_tls = threading.local()


def _thread_service(creds: Credentials, name: str, version: str):
    cache = getattr(_tls, "svc", None)
    if cache is None:
        cache = _tls.svc = {}
    key = (name, version)
    if key not in cache:
        cache[key] = build(name, version, credentials=creds, cache_discovery=False)
    return cache[key]


# ---------- 認證 ----------
def get_credentials() -> Credentials:
    """取得憑證（一個 Google 帳號一份，之後可查詢該帳號可管理的所有頻道）。"""
    creds = None
    if TOKEN_FILE.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)

    changed = False
    if creds and creds.expired and creds.refresh_token:
        try:
            creds.refresh(Request())
            changed = True
        except Exception:
            creds = None

    if not creds or not creds.valid:
        if not CLIENT_SECRET.exists():
            raise FileNotFoundError(f"找不到 {CLIENT_SECRET}，請先從 Google Cloud 下載 OAuth 用戶端 JSON。")
        flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
        creds = flow.run_local_server(port=0)  # 開瀏覽器：請用有 YT 後台權限的 Google 帳號登入
        changed = True

    if changed:
        TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
    return creds


# ---------- 頻道解析 ----------
def _get_content_owner_ids(creds: Credentials) -> tuple[list[str], str]:
    """回傳 (內容擁有者 ID 清單, 錯誤訊息)。不是 CMS 帳號時清單為空。"""
    try:
        resp = AuthorizedSession(creds).get(PARTNER_OWNERS_URL, params={"fetchMine": "true"}, timeout=30)
    except Exception as e:
        return [], str(e)
    if resp.status_code != 200:
        return [], f"HTTP {resp.status_code}：{resp.text[:300]}"
    return [it["id"] for it in resp.json().get("items", [])], ""


def _list_managed_channels(youtube, owner_id: str) -> list[dict]:
    """（選用）managedByMe：部分帳號會被 403 拒絕，所以只當作補充來源。"""
    resp = youtube.channels().list(part="snippet", managedByMe=True,
                                   onBehalfOfContentOwner=owner_id, maxResults=50).execute(num_retries=4)
    return [{"id": it["id"], "title": it["snippet"]["title"], "owner": owner_id} for it in resp.get("items", [])]


# ---------- 頻道登錄簿（config/yt_channels.json）----------
def _load_cache() -> list[dict]:
    try:
        return json.loads(CHANNEL_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _save_cache(channels: list[dict]) -> None:
    CHANNEL_CACHE.parent.mkdir(parents=True, exist_ok=True)
    CHANNEL_CACHE.write_text(json.dumps(channels, ensure_ascii=False, indent=1), encoding="utf-8")


def _remember_channel(ch: dict) -> None:
    cache = {c["id"]: c for c in _load_cache()}
    cache[ch["id"]] = {"id": ch["id"], "title": ch["title"], "owner": ch["owner"]}
    _save_cache(list(cache.values()))


def list_channels(refresh: bool = False) -> list[dict]:
    """列出已登錄、可查詢的頻道。refresh=True 時另外嘗試 managedByMe 補充（失敗會略過）。"""
    channels = {c["id"]: c for c in _load_cache()}
    if refresh:
        creds = get_credentials()
        owners, _ = _get_content_owner_ids(creds)
        youtube = build("youtube", "v3", credentials=creds)
        for oid in owners:
            try:
                for c in _list_managed_channels(youtube, oid):
                    channels.setdefault(c["id"], c)
            except Exception:
                pass
        if channels:
            _save_cache(list(channels.values()))
    return sorted(channels.values(), key=lambda c: c["title"])


# ---------- 依名稱 / @帳號 / ID 找頻道，並確認有權限 ----------
def _probe_channel(analytics, owner_id: str, channel_id: str) -> str:
    """用內容擁有者身分試查一次。回傳空字串＝可查詢，否則回傳錯誤訊息。"""
    end = date.today() - timedelta(days=3)
    start = end - timedelta(days=6)
    try:
        analytics.reports().query(ids=f"contentOwner=={owner_id}", startDate=start.isoformat(),
                                  endDate=end.isoformat(), metrics="views",
                                  filters=f"channel=={channel_id}").execute(num_retries=4)
        return ""
    except Exception as e:
        return str(e)[:200]


def _lookup_channel(youtube, analytics, owners: list[str], name: str) -> dict:
    """回傳 {id, title, owner}。名稱只接受『完全相同』的頻道，且必須通過內容擁有者權限試查。"""
    name = name.strip()
    if CHANNEL_ID_RE.fullmatch(name):
        items = youtube.channels().list(part="snippet", id=name).execute(num_retries=4).get("items", [])
        candidates = [{"id": it["id"], "title": it["snippet"]["title"]} for it in items] or \
            [{"id": name, "title": name}]
    elif name.startswith("@"):
        try:
            items = youtube.channels().list(part="snippet", forHandle=name).execute(num_retries=4).get("items", [])
        except TypeError:
            raise ValueError("google-api-python-client 版本太舊，請執行：pip install -U google-api-python-client")
        if not items:
            raise ValueError(f"找不到帳號 {name}，請確認 @ 後面的名稱。")
        candidates = [{"id": it["id"], "title": it["snippet"]["title"]} for it in items]
    else:
        resp = youtube.search().list(part="snippet", q=name, type="channel", maxResults=10).execute(num_retries=4)
        key = name.casefold()
        found = []
        for it in resp.get("items", []):
            cid = it["snippet"].get("channelId") or it.get("id", {}).get("channelId")
            if cid and it["snippet"]["title"].strip().casefold() == key:
                found.append({"id": cid, "title": it["snippet"]["title"]})
        if not found:
            raise ValueError(f"搜尋不到名稱完全相同的頻道「{name}」。請確認名稱，或改輸入 @帳號 / 頻道 ID。")
        candidates = found

    errors = []
    for c in candidates[:5]:  # 可能有同名頻道，逐一試查，第一個有權限的就是你要的
        for oid in owners:
            err = _probe_channel(analytics, oid, c["id"])
            if not err:
                return {"id": c["id"], "title": c["title"], "owner": oid}
            errors.append(f"{c['title']}（{c['id']}）：{err}")
    raise ValueError(f"找到頻道「{name}」，但用內容管理員身分查詢失敗，可能不屬於 CtiTV Inc. 或帳號沒有該頻道權限。\n"
                     + "\n".join(errors[:3]))


def register_channels(names: list[str]) -> list[dict]:
    """批次登錄頻道（驗證後存入 config/yt_channels.json），回傳每一行的結果。"""
    creds = get_credentials()
    owners, err = _get_content_owner_ids(creds)
    if not owners:
        raise ValueError("這個帳號沒有內容擁有者（CMS）權限。" + (f"\n原因：{err}" if err else ""))
    youtube = build("youtube", "v3", credentials=creds)
    analytics = build("youtubeAnalytics", "v2", credentials=creds)
    results = []
    for raw in names:
        name = raw.strip()
        if not name:
            continue
        try:
            ch = _lookup_channel(youtube, analytics, owners, name)
            _remember_channel(ch)
            results.append({"輸入": name, "狀態": "✅ 已加入", "頻道": ch["title"], "頻道 ID": ch["id"], "原因": ""})
        except Exception as e:
            results.append({"輸入": name, "狀態": "❌ 失敗", "頻道": "", "頻道 ID": "", "原因": str(e)[:200]})
    return results


def _match_channel(channels: list[dict], name: str) -> dict | None:
    key = name.strip().casefold()
    exact = [c for c in channels if c["title"].strip().casefold() == key]
    if len(exact) == 1:
        return exact[0]
    partial = [c for c in channels if key in c["title"].casefold()]
    return partial[0] if len(partial) == 1 else None


def _find_in_cache(owners: list[str], name: str) -> dict | None:
    cache = [c for c in _load_cache() if c.get("owner") in owners]
    if CHANNEL_ID_RE.fullmatch(name):
        return next((c for c in cache if c["id"] == name), None)
    if name.startswith("@"):
        return None
    return _match_channel(cache, name)


def _owner_ctx(owner_id: str, channel_id: str, title: str) -> dict:
    return {"mode": "內容擁有者", "ids": f"contentOwner=={owner_id}",
            "filter": f"channel=={channel_id}", "title": title, "channel_id": channel_id}


def _all_channels_ctx(creds: Credentials, self_only: bool = True) -> dict:
    """CtiTV Inc.（內容擁有者）整體查詢：不指定 channel，等同 YT Studio 選「CtiTV Inc.」＋ Breakdown「Content」。"""
    owners, err = _get_content_owner_ids(creds)
    if not owners:
        raise ValueError("這個帳號沒有內容擁有者（CMS）權限，無法下載全部頻道。" + (f"\n原因：{err}" if err else ""))
    cache = _load_cache()
    owner = max(owners, key=lambda o: sum(1 for c in cache if c.get("owner") == o))  # 多個擁有者時，選登錄頻道最多的
    ctx = {"mode": "內容擁有者（全部頻道）", "ids": f"contentOwner=={owner}", "filter": None, "video_filter": None,
           "title": "CtiTV Inc.（全部頻道）", "channel_id": None, "all": True, "owner": owner}
    if self_only:   # 只算自家頻道上傳的影片；先試查一次，API 不接受就退回不篩選
        analytics = build("youtubeAnalytics", "v2", credentials=creds)
        end = date.today() - timedelta(days=3)
        try:
            analytics.reports().query(ids=ctx["ids"], startDate=(end - timedelta(days=6)).isoformat(),
                                      endDate=end.isoformat(), metrics="views",
                                      filters="uploaderType==self").execute(num_retries=2)
            ctx["filter"] = ctx["video_filter"] = "uploaderType==self"
        except Exception:
            ctx["uploader_filter_failed"] = True
    return ctx


def resolve_channel(creds: Credentials, channel_name: str, self_only: bool = True) -> dict:
    """把頻道名稱 / @帳號 / 頻道 ID 轉成 Analytics 查詢用的 ids / filter。"""
    name = channel_name.strip()
    if not name:
        raise ValueError("請輸入頻道名稱。")
    if name == ALL_CHANNELS:
        return _all_channels_ctx(creds, self_only)
    youtube = build("youtube", "v3", credentials=creds)
    owners, owner_err = _get_content_owner_ids(creds)

    # --- 內容擁有者模式 ---
    if owners:
        ch = _find_in_cache(owners, name)
        if ch is None:
            analytics = build("youtubeAnalytics", "v2", credentials=creds)
            ch = _lookup_channel(youtube, analytics, owners, name)
            _remember_channel(ch)
        return _owner_ctx(ch["owner"], ch["id"], ch["title"])

    # --- 一般模式（帳號本身就是頻道擁有者）---
    items = youtube.channels().list(part="snippet", mine=True).execute(num_retries=4).get("items", [])
    title = items[0]["snippet"]["title"] if items else ""
    if title.strip().casefold() != name.casefold():
        hint = f"\n（內容擁有者查詢失敗原因：{owner_err}）" if owner_err else ""
        raise ValueError(f"你授權的帳號對應的頻道是「{title}」，與輸入的「{name}」不符。{hint}")
    return {"mode": "一般", "ids": "channel==MINE", "filter": None, "title": title,
            "channel_id": items[0]["id"]}


# ---------- 查詢 ----------
def _query(analytics, ctx: dict, start: date, end: date, metrics: str, dimensions=None,
           filters=None, sort=None, max_results=None, start_index=None) -> pd.DataFrame:
    all_filters = ";".join(f for f in (ctx["filter"], filters) if f)
    params = dict(ids=ctx["ids"], startDate=start.isoformat(), endDate=end.isoformat(), metrics=metrics)
    if dimensions:
        params["dimensions"] = dimensions
    if all_filters:
        params["filters"] = all_filters
    if sort:
        params["sort"] = sort
    if max_results:
        params["maxResults"] = max_results
    if start_index:
        params["startIndex"] = start_index
    resp = analytics.reports().query(**params).execute(num_retries=4)
    cols = [h["name"] for h in resp.get("columnHeaders", [])]
    return pd.DataFrame(resp.get("rows", []), columns=cols)


def _video_info(youtube, video_ids: list[str]) -> pd.DataFrame:
    rows = []
    for i in range(0, len(video_ids), 50):
        chunk = video_ids[i:i + 50]
        resp = youtube.videos().list(part="snippet", id=",".join(chunk)).execute(num_retries=4)
        for it in resp.get("items", []):
            sn = it["snippet"]
            rows.append({
                "video": it["id"],
                "title": sn.get("title", ""),
                "published": sn.get("publishedAt", "")[:10],
                "tags": ", ".join(sn.get("tags", [])[:10]),
                "channelTitle": sn.get("channelTitle", ""),
            })
    return pd.DataFrame(rows, columns=["video", "title", "published", "tags", "channelTitle"])


def _video_info_parallel(creds: Credentials, video_ids: list[str], workers: int = 8) -> pd.DataFrame:
    """同 _video_info，但每 50 支一批、多批同時查詢。"""
    chunks = [video_ids[i:i + 50] for i in range(0, len(video_ids), 50)]
    if not chunks:
        return pd.DataFrame(columns=["video", "title", "published", "tags", "channelTitle"])

    def run(chunk):
        return _video_info(_thread_service(creds, "youtube", "v3"), chunk)

    with ThreadPoolExecutor(max_workers=min(workers, len(chunks))) as pool:
        frames = list(pool.map(run, chunks))
    return pd.concat(frames, ignore_index=True)


VIDEO_METRICS = ("views,estimatedMinutesWatched,averageViewDuration,averageViewPercentage,"
                 "likes,comments,subscribersGained")
TOP_LIMIT = 200  # Top videos 報表單次最多 200 筆，而且不支援 startIndex 翻頁（翻頁會得到 400）
AVERAGE_METRICS = ("averageViewDuration", "averageViewPercentage")  # 平均類指標：合併時用觀看次數加權


def _merge_video_frames(frames: list, metrics: str, sort: str) -> pd.DataFrame:
    """把不同日期區間查到的影片表依影片加總。加總類指標直接相加，平均類指標以觀看次數加權。"""
    frames = [f for f in frames if f is not None and not f.empty]
    if not frames:
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    cols = metrics.split(",")
    sums = [c for c in cols if c in ADDITIVE and c in df.columns]
    avgs = [c for c in cols if c in AVERAGE_METRICS and c in df.columns]
    if "views" in df.columns:
        for a in avgs:
            df[a] = df[a] * df["views"]
    g = df.groupby("video", as_index=False)[sums + avgs].sum()
    if "views" in g.columns:
        for a in avgs:
            g[a] = (g[a] / g["views"]).where(g["views"] > 0, 0.0)
    return g.sort_values(sort.lstrip("-"), ascending=not sort.startswith("-")).reset_index(drop=True)


def _query_all_videos(analytics, ctx: dict, start: date, end: date, metrics: str = VIDEO_METRICS,
                      sort: str = "-views", stats: dict | None = None) -> pd.DataFrame:
    """取得區間內的影片表。單次最多 200 支且不能翻頁，所以回傳滿 200 筆時把日期區間對半切開，
    分別查詢後依影片加總，直到每一段都不滿 200 筆（或已縮到單日）。（fetch_report 使用）"""
    stats = stats if stats is not None else {}
    page = None
    try:
        page = _query(analytics, ctx, start, end, metrics, dimensions="video", sort=sort, max_results=TOP_LIMIT)
    except HttpError as e:
        status = int(getattr(getattr(e, "resp", None), "status", 0) or 0)
        if status < 500 or start >= end:   # 4xx 或已縮到單日：不是切小能解決的，直接丟出
            raise
        stats["server_errors"] = stats.get("server_errors", 0) + 1   # YouTube 伺服器暫時出錯：切小再試
    if page is not None:
        if len(page) < TOP_LIMIT:
            return page
        if start >= end:  # 單日仍滿 200 支：只能取前 200，名次很後面的影片會漏掉
            stats["truncated_days"] = stats.get("truncated_days", 0) + 1
            return page
        stats["splits"] = stats.get("splits", 0) + 1
    mid = start + (end - start) // 2
    left = _query_all_videos(analytics, ctx, start, mid, metrics, sort, stats)
    right = _query_all_videos(analytics, ctx, mid + timedelta(days=1), end, metrics, sort, stats)
    return _merge_video_frames([left, right], metrics, sort)


UPLOAD_BATCH = 200   # 每批用 video==ID1,ID2,... 查詢的影片數（文件上限 500，保守用 200 避免網址過長）


def _uploads_in_window(youtube, channel_id: str, since: date, until: date, max_pages: int = 3000) -> list[dict]:
    """列出頻道在 [since, until] 之間上傳的影片。uploads 播放清單由新到舊，所以讀到比 since 更舊的就停止。"""
    playlist = "UU" + channel_id[2:]  # 頻道的「上傳影片」播放清單 ID
    out: list[dict] = []
    token, pages = None, 0
    while pages < max_pages:
        resp = youtube.playlistItems().list(part="snippet,contentDetails", playlistId=playlist,
                                            maxResults=50, pageToken=token).execute(num_retries=4)
        stop = False
        for it in resp.get("items", []):
            cd = it.get("contentDetails", {})
            pub = (cd.get("videoPublishedAt") or it["snippet"].get("publishedAt") or "")[:10]
            if not pub:
                continue
            d = date.fromisoformat(pub)
            if d > until:
                continue
            if d < since - timedelta(days=2):   # 留 2 天緩衝（排程發布、首播等可能略微亂序）
                stop = True
                break
            if d >= since:
                vid = cd.get("videoId") or it["snippet"].get("resourceId", {}).get("videoId")
                if vid:
                    out.append({"video": vid, "title": it["snippet"].get("title", ""), "published": pub})
        token = resp.get("nextPageToken")
        pages += 1
        if stop or not token:
            break
    return out


def _query_videos_exact(creds: Credentials, ctx: dict, start: date, end: date, metrics: str,
                        video_ids: list[str], sort: str, progress=None, workers: int = 6) -> pd.DataFrame:
    """指定一批影片 ID，查詢它們在區間內的精確數字。不走『影片排行』報表，所以沒有 200 支的上限。
    各批次同時查詢（每個執行緒各用一份 service），進度回報只在主執行緒進行。"""
    ctx_v = {**ctx, "filter": ctx.get("video_filter")}   # video 與 channel 篩選只能擇一；全部頻道模式只保留 uploaderType
    batches = [video_ids[i:i + UPLOAD_BATCH] for i in range(0, len(video_ids), UPLOAD_BATCH)]
    if not batches:
        return pd.DataFrame()

    def run(ids):
        analytics = _thread_service(creds, "youtubeAnalytics", "v2")
        return _query(analytics, ctx_v, start, end, metrics, dimensions="video", filters="video==" + ",".join(ids))

    frames, done = [], 0
    with ThreadPoolExecutor(max_workers=min(workers, len(batches))) as pool:
        for fut in as_completed([pool.submit(run, b) for b in batches]):
            frames.append(fut.result())
            done += 1
            if progress:
                progress(done, len(batches))
    return _merge_video_frames(frames, metrics, sort)


def fetch_report(channel_name: str, start: date, end: date) -> dict:
    """回傳：daily / traffic / search_terms / videos 四張表，以及 channel_title、mode"""
    creds = get_credentials()
    ctx = resolve_channel(creds, channel_name)
    analytics = build("youtubeAnalytics", "v2", credentials=creds)
    youtube = build("youtube", "v3", credentials=creds)

    daily = _query(analytics, ctx, start, end, "views,estimatedMinutesWatched,subscribersGained",
                   dimensions="day", sort="day")

    traffic = _query(analytics, ctx, start, end, "views,estimatedMinutesWatched",
                     dimensions="insightTrafficSourceType", sort="-views")
    if not traffic.empty:
        traffic["來源"] = traffic["insightTrafficSourceType"].map(TRAFFIC_LABELS).fillna(
            traffic["insightTrafficSourceType"])

    try:  # 搜尋字詞（資料量太小時可能為空）
        search_terms = _query(analytics, ctx, start, end, "views,estimatedMinutesWatched",
                              dimensions="insightTrafficSourceDetail",
                              filters="insightTrafficSourceType==YT_SEARCH",
                              sort="-views", max_results=25)
    except Exception:
        search_terms = pd.DataFrame()

    videos = _query_all_videos(analytics, ctx, start, end)
    if not videos.empty:
        info = _video_info(youtube, videos["video"].tolist())
        videos = videos.merge(info, on="video", how="left")

    return {"daily": daily, "traffic": traffic, "search_terms": search_terms, "videos": videos,
            "channel_title": ctx["title"], "mode": ctx["mode"]}


# ---------- 給 AI 的文字 ----------
def build_ai_prompt(report: dict, start: date, end: date, channel_name: str = "",
                    topic_summary: pd.DataFrame | None = None, topic_top_text: str = "") -> str:
    d, t, s, v = report["daily"], report["traffic"], report["search_terms"], report["videos"]
    parts = [f"YouTube 頻道「{channel_name}」數據，區間 {start} ~ {end}", f"總觀看數：{int(d['views'].sum()) if not d.empty else 0}"]
    if topic_summary is not None:
        parts += ["\n[議題流量占比（由程式精確加總，請直接引用這些數字，不要自行重算）]",
                  topic_summary.to_csv(index=False),
                  "\n[各議題觀看數最高的影片]", topic_top_text]
    if not t.empty:
        parts += ["\n[流量來源]", t[["來源", "views", "estimatedMinutesWatched"]].to_csv(index=False)]
    if not s.empty:
        parts += ["\n[YouTube 搜尋字詞]", s.to_csv(index=False)]
    if not v.empty:
        # 有議題統計時，總量已由程式加總，明細只需少量範例；否則取前 150 支避免內容過長
        ai_max_videos = 30 if topic_summary is not None else 150
        cols = ["title", "published", "tags", "views", "averageViewPercentage", "likes", "comments", "subscribersGained"]
        top = v.head(ai_max_videos)
        parts += [f"\n[影片表現（依觀看數排序，共 {len(v)} 支，以下列出前 {len(top)} 支；"
                  f"這 {len(top)} 支合計 {int(top['views'].sum())} 次觀看，全部影片合計 {int(v['views'].sum())} 次）]",
                  top[[c for c in cols if c in top.columns]].to_csv(index=False)]
    if not d.empty:
        parts += ["\n[每日觀看數]", d[["day", "views"]].to_csv(index=False)]
    return "\n".join(parts)


# =====================================================================
# 自選日期 / 頻道 / 指標 的下載（給「下載 → 對話分析」流程使用）
# 固定為「逐支影片」＋「完整模式」，並盡量並行查詢以縮短等待時間。
# =====================================================================
METRIC_LABELS = {
    "views": "觀看次數",
    "engagedViews": "互動觀看次數",
    "estimatedMinutesWatched": "觀看時間（分鐘）",
    "averageViewDuration": "平均觀看時長（秒）",
    "averageViewPercentage": "平均觀看百分比(%)",
    "likes": "喜歡次數",
    "comments": "留言數",
    "shares": "分享次數",
    "subscribersGained": "新增訂閱",
    "subscribersLost": "流失訂閱",
}
COLUMN_LABELS = {**METRIC_LABELS, "video": "影片ID", "title": "標題", "published": "發布日", "tags": "標籤",
                 "day": "日期", "insightTrafficSourceType": "來源代碼",
                 "insightTrafficSourceDetail": "搜尋字詞", "topic": "議題", "channelTitle": "頻道"}
ADDITIVE = ["views", "engagedViews", "estimatedMinutesWatched", "likes", "comments", "shares",
            "subscribersGained", "subscribersLost"]            # 可以直接加總的指標
SORTABLE = ["engagedViews", "views", "estimatedMinutesWatched", "subscribersGained", "subscribersLost"]
REPORT_TYPES = {"video": "逐支影片"}


def channel_breakdown(df: pd.DataFrame, rank: str | None = None) -> pd.DataFrame:
    """依「頻道」加總（全部頻道模式用）。回傳含影片數、各可加總指標與占比的表。"""
    cols = [c for c in ADDITIVE if c in df.columns]
    if "channelTitle" not in df.columns or not cols:
        return pd.DataFrame()
    rank = rank if rank in cols else cols[0]
    v = df.assign(channelTitle=df["channelTitle"].replace("", pd.NA).fillna("(未知)"))
    g = v.groupby("channelTitle")[cols].sum()
    g.insert(0, "影片數", v.groupby("channelTitle")["video"].count())
    g = g.sort_values(rank, ascending=False).reset_index()
    total = g[rank].sum()
    g[f"{METRIC_LABELS[rank]} 占比(%)"] = (g[rank] / total * 100).round(1) if total else 0.0
    return g


def localize(df: pd.DataFrame) -> pd.DataFrame:
    """欄位改成中文，供畫面顯示、CSV 與 AI 使用。"""
    return df.rename(columns={c: COLUMN_LABELS[c] for c in df.columns if c in COLUMN_LABELS})


def fetch_dataset(channel_name: str, start: date, end: date, metrics: list[str],
                  sort_by: str | None = None, lookback_days: int = 30, progress=None,
                  self_only: bool = True) -> dict:
    """下載「逐支影片」資料表（完整模式）。

    流程（能並行的都並行）：
      A. 區間內排名前 200 的影片（抓回更早發布的熱門舊片）
      B. 頻道層級總量（對帳用）
      C. 列出頻道在「區間往前 lookback_days 天」內上傳的影片
      → 合併 A + C 的影片 ID，分批同時查詢精確數字 → 同時補齊標題 / 發布日 / 標籤。
    """
    creds = get_credentials()
    ctx = resolve_channel(creds, channel_name, self_only)

    notes: list[str] = []
    metrics = [m for m in metrics if m in METRIC_LABELS] or ["engagedViews"]
    sort_metric = sort_by if (sort_by in metrics and sort_by in SORTABLE) else \
        next((m for m in metrics if m in SORTABLE), None)
    if sort_metric is None:  # 喜歡/留言等不能當排序依據，自動補上觀看次數
        metrics = metrics + ["views"]
        sort_metric = "views"
        notes.append("你選的指標無法作為排序依據，已自動加入「觀看次數」。")

    req_metrics = ",".join(metrics)
    drop_views = False
    if any(m in AVERAGE_METRICS for m in metrics) and "views" not in metrics:
        req_metrics += ",views"  # 平均類指標跨批合併時需要觀看次數加權
        drop_views = True
    sort = f"-{sort_metric}"
    tot_metrics = [m for m in metrics if m in ADDITIVE]

    def top_known() -> pd.DataFrame:
        a = _thread_service(creds, "youtubeAnalytics", "v2")
        return _query(a, ctx, start, end, req_metrics, dimensions="video", sort=sort, max_results=TOP_LIMIT)

    def channel_totals_q() -> dict:
        if not tot_metrics:
            return {}
        a = _thread_service(creds, "youtubeAnalytics", "v2")
        t = _query(a, ctx, start, end, ",".join(tot_metrics))
        return {m: float(t.iloc[0][m]) for m in tot_metrics} if not t.empty else {}

    all_info: dict = {}

    def uploads_q() -> list[dict]:
        since = start - timedelta(days=lookback_days)
        if ctx.get("all"):   # 全部頻道：逐一讀取已登錄頻道的上傳清單（同時查詢）
            chans = [c for c in _load_cache() if c.get("owner") == ctx["owner"]]
            all_info["scanned"], all_info["errs"] = len(chans), []

            def one(c):
                try:
                    return _uploads_in_window(_thread_service(creds, "youtube", "v3"), c["id"], since, end), ""
                except Exception as e:
                    return [], f"{c['title']}：{str(e)[:80]}"

            out: list[dict] = []
            if chans:
                with ThreadPoolExecutor(max_workers=min(8, len(chans))) as p2:
                    for u, err in p2.map(one, chans):
                        out.extend(u)
                        if err:
                            all_info["errs"].append(err)
            return out
        yt = _thread_service(creds, "youtube", "v3")
        return _uploads_in_window(yt, ctx["channel_id"], since, end)

    if progress:
        progress(0, 0, "同步查詢排名、頻道總量與上傳清單…")
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_known, f_tot, f_up = pool.submit(top_known), pool.submit(channel_totals_q), pool.submit(uploads_q)
        known_df = f_known.result()          # 失敗就直接丟出（連最基本的查詢都不行）
        try:
            channel_totals = f_tot.result()
        except Exception:
            channel_totals = {}
        try:
            ups = f_up.result()
        except Exception as e:
            ups = []
            notes.append("列出上傳影片失敗，只使用排名前 200 的影片：" + str(e)[:150])

    if ctx.get("all"):
        n = all_info.get("scanned", 0)
        if n == 0:
            notes.append("全部頻道模式：還沒有登錄任何頻道，只能使用排名前 200 的影片。請先用「加入頻道」登錄。")
        else:
            notes.append(f"全部頻道模式：以內容擁有者身分查詢，並掃描已登錄的 {n} 個頻道的上傳清單。"
                         "未登錄的頻道只會有排名前 200 內的影片，涵蓋率偏低時請先登錄。")
        if all_info.get("errs"):
            notes.append("部分頻道的上傳清單讀取失敗：" + "；".join(all_info["errs"][:3]))
        if ctx.get("uploader_filter_failed"):
            notes.append("無法套用「只含自家頻道上傳」篩選，結果可能包含第三方上傳、被認領的影片。")
    known = known_df["video"].tolist() if not known_df.empty else []
    ids = list(dict.fromkeys(known + [u["video"] for u in ups]))

    df = known_df
    try:
        exact = _query_videos_exact(
            creds, ctx, start, end, req_metrics, ids, sort,
            progress=(lambda d, t: progress(d, t, "逐批精確查詢…")) if progress else None)
        if not exact.empty:
            df = exact
        notes.append(f"完整模式：候選影片 {len(ids)} 支（上傳於 {lookback_days} 天內 {len(ups)} 支＋排名前 200 中 "
                     f"{len(known)} 支），其中 {len(df)} 支在這段期間有觀看。")
    except Exception as e:
        notes.append("精確查詢失敗，已改用排名前 200 的結果：" + str(e)[:200])

    if drop_views and "views" in df.columns:
        df = df.drop(columns=["views"])
    if not df.empty:
        if progress:
            progress(0, 0, "取得影片標題與標籤…")
        df = df.merge(_video_info_parallel(creds, df["video"].tolist()), on="video", how="left")
        front = [c for c in ("title", "channelTitle", "published", "video", "tags") if c in df.columns]
        df = df[front + [c for c in df.columns if c not in front]]

    return {"df": df, "channel_title": ctx["title"], "mode": ctx["mode"], "notes": notes,
            "sort_metric": sort_metric, "metrics": metrics, "report_type": "video",
            "start": start, "end": end, "channel_totals": channel_totals, "content_types": None,
            "all_channels": bool(ctx.get("all"))}


def build_dataset_context(ds: dict, max_rows: int | None = None, topic_summary: pd.DataFrame | None = None,
                          topic_top_text: str = "") -> str:
    """把已下載的資料整理成給 AI 的文字：精確加總 + 完整資料 CSV（max_rows=None 代表整份都送）。"""
    df = ds["df"]
    parts = [f"頻道：{ds['channel_title']}",
             f"區間：{ds['start']} ~ {ds['end']}",
             f"報表：{REPORT_TYPES.get(ds['report_type'], ds['report_type'])}（共 {len(df)} 列）"]
    totals = [f"{METRIC_LABELS[c]}：{df[c].sum():,.0f}" for c in ADDITIVE if c in df.columns]
    if totals:
        parts.append("【全部列的加總（程式精確計算）】\n" + "；".join(totals))
    recon = []
    for c, total in (ds.get("channel_totals") or {}).items():
        if c in df.columns and total > 0:
            listed = float(df[c].sum())
            recon.append(f"{METRIC_LABELS[c]}：頻道總量 {total:,.0f}，影片表加總 {listed:,.0f}"
                         f"（涵蓋 {listed / total:.1%}，差額 {total - listed:,.0f}）")
    if recon:
        parts.append("【頻道總量對帳（頻道總量＝不拆影片、直接向 API 查詢的頻道加總；差額為未列出的影片或其他內容）】\n"
                     + "\n".join(recon))
    if ds.get("all_channels"):
        cb = channel_breakdown(df, ds.get("sort_metric"))
        if not cb.empty:
            parts.append("【各頻道加總（程式精確計算）】\n" + localize(cb).to_csv(index=False))
    if topic_summary is not None:
        parts.append("【議題統計（程式精確加總，請直接引用，不要自行重算）】\n" + localize(topic_summary).to_csv(index=False))
        if topic_top_text:
            parts.append("【各議題表現最高的影片】\n" + topic_top_text)
    shown = df if max_rows is None else df.head(max_rows)
    note = f"，僅列出前 {len(shown)} 列，其餘省略（上方加總涵蓋全部列）" if len(df) > len(shown) else "，已包含全部列"
    parts.append(f"【資料（CSV{note}）】\n" + localize(shown).to_csv(index=False))
    return "\n\n".join(parts)