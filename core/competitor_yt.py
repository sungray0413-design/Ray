"""core/competitor_yt.py
競頻分析：只用「公開數據」（YouTube Data API v3 + API Key），不需要對方的後台。

頻道清單依「分類」管理（config/competitor_pool.json：綜合新聞類、社會獵奇類…），
其中已登錄在 config/yt_channels.json 的「自家頻道」會自動排除，其餘全部視為競頻。

原理：公開資料只有「累計觀看數」，所以每天拍一次快照（每支影片當下的累計觀看數）存進
data/competitor.db，「某區間觀看數 = 區間末快照 − 區間前快照」。
還沒累積到區間前快照時，對區間內發布的影片用「累計觀看數」近似。

API Key：YOUTUBE_API_KEY（讀取方式見 core/config.py）。
額度：免費每日 10,000 units（整個 Cloud 專案共用）。list 類每次 1 unit（最多 50 筆）；
      用「名稱」搜尋頻道的 search.list 每次 100 units；有網址或 @帳號就只要 1 unit。
"""
from __future__ import annotations

import json
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import unquote

import pandas as pd

from core.config import COMPETITOR_DB, COMPETITOR_POOL_FILE, OWN_CHANNELS_FILE, get_secret
from core.log import get_logger

log = get_logger(__name__)

DB_PATH = COMPETITOR_DB
POOL_SEED = COMPETITOR_POOL_FILE   # {分類: [頻道名稱, ...]}（順序＝項次）
OWN_CACHE = OWN_CHANNELS_FILE      # 自家頻道登錄簿（YouTube 分析分頁產生）

CHANNEL_ID_RE = re.compile(r"UC[\w-]{22}")
HANDLE_RE = re.compile(r"@([^\s/?&#]+)")
SHORTS_MAX_SEC = 180   # 超過這個長度不可能是 Shorts（2024/10 起上限 3 分鐘）
UNCATEGORIZED = "未分類"
PENDING, RESOLVED, CHECK, NOTFOUND, OWN = "待解析", "已解析", "需確認", "找不到", "自家"

SYSTEM = (
    "你是新聞頻道的競爭對手分析助理。資料是從 YouTube 公開數據整理的各頻道觀看數，"
    "數字都已由程式精確計算。請以繁體中文回答，引用數字時以提供的為準，不要自己重新加總或編造；"
    "資料不足以回答時要明說。"
)

SUMMARY_QUESTION = (
    "請依資料，依「分類」分段，每個分類內依排名順序編號，為每個頻道各寫一段簡短的流量重點，格式參考：\n"
    "「1.《中天新聞》以尼泊爾山洪為主軸，包括 VOD 與 SHORTS 都有不錯的流量績效表現。\n"
    "2.《民視新聞網》靠著 SHORTS 撐起頻道流量，議題集中在陳幸妤婚變。」\n"
    "規則：\n"
    "1. 每個頻道一到兩句話，開頭用《頻道名》。\n"
    "2. 流量結構（VOD 與 SHORTS 的比重）請依資料中標示的「結構」描述，不要自行判斷或重算。\n"
    "3. 議題請依該頻道熱門影片標題，歸納最集中的 1～3 個事件或人物；不確定就不要寫，不要編造。\n"
    "4. 不要輸出觀看數以外的推測（例如原因、演算法），只根據標題與數字。"
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS channels(
    channel_id TEXT PRIMARY KEY, title TEXT, handle TEXT, uploads_id TEXT, added_at TEXT,
    is_own INTEGER DEFAULT 0, tracked INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS pool(
    category TEXT, order_no INTEGER, name TEXT, channel_id TEXT, matched_title TEXT, status TEXT,
    PRIMARY KEY(category, name));
CREATE TABLE IF NOT EXISTS videos(
    video_id TEXT PRIMARY KEY, channel_id TEXT, title TEXT, tags TEXT,
    published TEXT, duration_sec INTEGER, is_short INTEGER);
CREATE TABLE IF NOT EXISTS snapshots(
    snap_date TEXT, video_id TEXT, views INTEGER, PRIMARY KEY(snap_date, video_id));
CREATE TABLE IF NOT EXISTS channel_stats(
    snap_date TEXT, channel_id TEXT, views INTEGER, PRIMARY KEY(snap_date, channel_id));
CREATE INDEX IF NOT EXISTS idx_videos_channel ON videos(channel_id);
CREATE INDEX IF NOT EXISTS idx_snap_video ON snapshots(video_id);
"""


# ---------------------------------------------------------------- 基礎
def get_api_key() -> str:
    return get_secret("YOUTUBE_API_KEY")


def has_api_key() -> bool:
    return bool(get_api_key())


def _youtube():
    key = get_api_key()
    if not key:
        raise ValueError("找不到 YOUTUBE_API_KEY。請在 .streamlit/secrets.toml 加入 YOUTUBE_API_KEY = \"AIza...\"，然後重啟 Streamlit。")
    if not key.isascii():
        raise ValueError("YOUTUBE_API_KEY 含有中文或全形字元，請重新貼上金鑰。")
    from googleapiclient.discovery import build
    return build("youtube", "v3", developerKey=key, cache_discovery=False)


def is_quota_error(e: Exception) -> bool:
    return "quotaexceeded" in str(e).lower().replace(" ", "")


def api_error(e: Exception) -> str:
    msg = str(e)
    low = msg.lower()
    if is_quota_error(e):
        return "今日 YouTube API 額度已用完（太平洋時間午夜重置，約台灣下午 3～4 點）。可明天再繼續，已完成的部分不會重做。"
    if "api key not valid" in low or "keyinvalid" in low:
        return "YOUTUBE_API_KEY 無效，請確認金鑰，並確認 Cloud Console 已啟用 YouTube Data API v3。"
    if "accessnotconfigured" in low or "has not been used" in low:
        return "這個 Google Cloud 專案尚未啟用 YouTube Data API v3。"
    return msg[:300]


_schema_ready = False


def _ensure_schema(con) -> None:
    """建表與舊版資料庫補欄位。每個程序只需要做一次（以前每次連線都做，拖慢每一次畫面更新）。"""
    global _schema_ready
    if _schema_ready:
        return
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(channels)")}   # 舊版資料庫補欄位
    for col, ddl in (("is_own", "INTEGER DEFAULT 0"), ("tracked", "INTEGER DEFAULT 1")):
        if col not in cols:
            con.execute(f"ALTER TABLE channels ADD COLUMN {col} {ddl}")
    cs = {r[1] for r in con.execute("PRAGMA table_info(channel_stats)")}
    if "subs" not in cs:
        con.execute("ALTER TABLE channel_stats ADD COLUMN subs INTEGER")
    con.execute("CREATE INDEX IF NOT EXISTS idx_snap_date ON snapshots(snap_date)")   # 依日期挑快照時用
    con.commit()
    _schema_ready = True


@contextmanager
def _db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    _ensure_schema(con)
    try:
        yield con
        con.commit()
    finally:
        con.close()


def parse_duration(iso: str) -> int:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m:
        return 0
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


# ---------------------------------------------------------------- 名稱處理
def base_name(name: str) -> str:
    """去掉括號、斜線、｜之後的補充說明，例如「台灣大搜索(中天社會頻道)」→「台灣大搜索」。"""
    return re.split(r"[(（/｜|]", name, maxsplit=1)[0].strip() or name.strip()


def norm(s: str) -> str:
    return re.sub(r"[\s\-_·・.,，。!！?？:：'\"“”]+", "", base_name(s)).lower()


def own_channels() -> list[dict]:
    """自家頻道登錄簿 → [{id, title}]。讀不到就回空清單。"""
    try:
        data = json.loads(OWN_CACHE.read_text(encoding="utf-8"))
        return [{"id": c["id"], "title": c["title"]} for c in data if c.get("id")]
    except Exception:
        return []


def _uploads_id(channel_id: str) -> str:
    return "UU" + channel_id[2:]   # 上傳清單 ID＝頻道 ID 把開頭 UC 換成 UU，不必呼叫 API


def _upsert_channel(con, cid: str, title: str, handle: str, uploads: str, is_own: bool) -> None:
    con.execute(
        "INSERT INTO channels(channel_id,title,handle,uploads_id,added_at,is_own,tracked) VALUES (?,?,?,?,?,?,?) "
        "ON CONFLICT(channel_id) DO UPDATE SET title=excluded.title, handle=excluded.handle, "
        "uploads_id=excluded.uploads_id, is_own=excluded.is_own, "
        "tracked=CASE WHEN excluded.is_own=0 THEN 1 ELSE channels.tracked END",   # 競頻一律追蹤（避免舊資料停在 0）
        (cid, title, handle, uploads, date.today().isoformat(), int(is_own), 0 if is_own else 1))


# ---------------------------------------------------------------- 頻道清單（分類）
def load_pool_seed(path: Path | None = None) -> dict:
    """把 competitor_pool.json 匯入資料庫（已存在的不會覆蓋），並自動比對自家頻道。"""
    path = path or POOL_SEED
    seed = json.loads(Path(path).read_text(encoding="utf-8"))
    own = {norm(c["title"]): c for c in own_channels()}
    added = own_hit = 0
    with _db() as con:
        for cat, names in seed.items():
            for i, name in enumerate(names, 1):
                if con.execute("SELECT 1 FROM pool WHERE category=? AND name=?", (cat, name)).fetchone():
                    continue
                hit = own.get(norm(name))
                if hit:
                    _upsert_channel(con, hit["id"], hit["title"], "", _uploads_id(hit["id"]), True)
                    con.execute("INSERT INTO pool VALUES (?,?,?,?,?,?)", (cat, i, name, hit["id"], hit["title"], OWN))
                    own_hit += 1
                else:
                    con.execute("INSERT INTO pool VALUES (?,?,?,?,?,?)", (cat, i, name, None, None, PENDING))
                added += 1
    return {"added": added, "own": own_hit, "pending": added - own_hit}


def pool_df() -> pd.DataFrame:
    with _db() as con:
        return pd.read_sql(
            "SELECT category AS 分類, order_no AS 項次, name AS 頻道名稱, matched_title AS 比對到的頻道, "
            "status AS 狀態, channel_id FROM pool ORDER BY rowid", con)


def pool_counts() -> dict:
    d = pool_df()
    return d["狀態"].value_counts().to_dict() if not d.empty else {}


def _lookup(yt, text: str) -> tuple[dict | None, int]:
    """回傳 (頻道 item, 花費 units)。網址／@帳號／ID＝1 unit；純名稱搜尋＝101 units。"""
    kw = dict(part="snippet,contentDetails", maxResults=1)
    cost = 1
    m = CHANNEL_ID_RE.search(text)
    if m:
        r = yt.channels().list(id=m.group(0), **kw).execute()
    else:
        h = HANDLE_RE.search(unquote(text))
        if h:
            r = yt.channels().list(forHandle="@" + h.group(1), **kw).execute()
        else:
            s = yt.search().list(part="snippet", q=text, type="channel", maxResults=1).execute()
            cost += 100
            items = s.get("items") or []
            if not items:
                return None, cost
            r = yt.channels().list(id=items[0]["snippet"]["channelId"], **kw).execute()
    items = r.get("items") or []
    return (items[0] if items else None), cost


def resolve_pool(limit: int = 40, overrides: dict | None = None, progress=None) -> dict:
    """解析清單中「待解析」的頻道（最多 limit 個）。overrides: {(分類, 頻道名稱): 網址/@帳號/ID}，
    有填的一律重新解析（只花 1 unit）。額度用完會停下，已完成的不會重做。"""
    overrides = {k: v.strip() for k, v in (overrides or {}).items() if v and v.strip()}
    yt = _youtube()
    own_ids = {c["id"] for c in own_channels()}
    with _db() as con:
        rows = con.execute("SELECT category, name, status FROM pool").fetchall()
    todo = [(c, n) for c, n, s in rows if (c, n) in overrides]
    todo += [(c, n) for c, n, s in rows if s == PENDING and (c, n) not in overrides][:max(0, limit)]
    stats = {"resolved": 0, "check": 0, "own": 0, "notfound": 0, "units": 0, "stopped": ""}
    for i, (cat, name) in enumerate(todo):
        if progress:
            progress(i, len(todo), f"解析：{name}")
        text = overrides.get((cat, name)) or base_name(name)
        try:
            item, cost = _lookup(yt, text)
        except Exception as e:
            if is_quota_error(e):
                stats["stopped"] = api_error(e)
                break
            with _db() as con:
                con.execute("UPDATE pool SET status=?, matched_title=? WHERE category=? AND name=?",
                            (NOTFOUND, api_error(e)[:80], cat, name))
            stats["notfound"] += 1
            continue
        stats["units"] += cost
        with _db() as con:
            if not item:
                con.execute("UPDATE pool SET status=?, matched_title=NULL, channel_id=NULL WHERE category=? AND name=?",
                            (NOTFOUND, cat, name))
                stats["notfound"] += 1
                continue
            cid, title = item["id"], item["snippet"]["title"]
            uploads = item["contentDetails"]["relatedPlaylists"]["uploads"]
            is_own = cid in own_ids
            _upsert_channel(con, cid, title, item["snippet"].get("customUrl", ""), uploads, is_own)
            if is_own:
                status = OWN
            elif (cat, name) in overrides or norm(name) in norm(title) or norm(title) in norm(name):
                status = RESOLVED
            else:
                status = CHECK
            con.execute("UPDATE pool SET channel_id=?, matched_title=?, status=? WHERE category=? AND name=?",
                        (cid, title, status, cat, name))
            stats[{OWN: "own", RESOLVED: "resolved", CHECK: "check"}[status]] += 1
    log.info("解析頻道｜已解析 %d｜需確認 %d｜自家 %d｜找不到 %d｜約 %d units%s", stats["resolved"], stats["check"],
             stats["own"], stats["notfound"], stats["units"], f"｜中止：{stats['stopped']}" if stats["stopped"] else "")
    return stats


def register_channels(lines: list[str], category: str = UNCATEGORIZED) -> list[dict]:
    """手動加入：每行一個網址、@帳號、頻道 ID（或名稱，耗額度較多）。"""
    yt = _youtube()
    own_ids = {c["id"] for c in own_channels()}
    rows = []
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            item, _ = _lookup(yt, raw)
        except Exception as e:
            rows.append({"輸入": raw, "結果": "❌", "頻道": "", "說明": api_error(e)})
            continue
        if not item:
            rows.append({"輸入": raw, "結果": "❌", "頻道": "", "說明": "找不到這個頻道"})
            continue
        cid, title = item["id"], item["snippet"]["title"]
        is_own = cid in own_ids
        with _db() as con:
            _upsert_channel(con, cid, title, item["snippet"].get("customUrl", ""),
                            item["contentDetails"]["relatedPlaylists"]["uploads"], is_own)
            exists = con.execute("SELECT category, name, status FROM pool WHERE channel_id=? ORDER BY rowid",
                                 (cid,)).fetchone()
            if not exists:
                con.execute("INSERT OR IGNORE INTO pool VALUES (?,?,?,?,?,?)",
                            (category, 999, title, cid, title, OWN if is_own else RESOLVED))
            elif exists[2] == CHECK and not is_own:   # 手動貼了同一個頻道＝確認比對正確
                con.execute("UPDATE pool SET status=? WHERE channel_id=? AND status=?", (RESOLVED, cid, CHECK))
        if is_own:
            note = "這是你的自家頻道，已歸入自家（不列入競頻）"
        elif exists:
            note = f"清單裡已有這個頻道：{exists[0]}｜{exists[1]}（下拉選單用這個名稱顯示）"
        else:
            note = "已加入競頻（歸類為「未分類」）"
        rows.append({"輸入": raw, "結果": "✅", "頻道": title, "說明": note})
    return rows


def own_tracked_count() -> int:
    """自家頻道中，目前有被追蹤（用公開數據對照）的數量。"""
    with _db() as con:
        return con.execute("SELECT COUNT(*) FROM channels WHERE is_own=1 AND tracked=1").fetchone()[0]


def set_track_own(flag: bool) -> None:
    with _db() as con:
        con.execute("UPDATE channels SET tracked=? WHERE is_own=1", (int(flag),))


def channel_meta(include_own: bool = False) -> pd.DataFrame:
    """目前追蹤中的頻道：channel_id, name(顯示名稱), title(YouTube 頻道名), category, order_no, is_own, cat_ord。"""
    with _db() as con:
        ch = pd.read_sql("SELECT channel_id, title, is_own, tracked FROM channels", con)
        pl = pd.read_sql("SELECT category, order_no, name, channel_id FROM pool WHERE channel_id IS NOT NULL ORDER BY rowid", con)
        cats = [r[0] for r in con.execute("SELECT category FROM pool GROUP BY category ORDER BY MIN(rowid)")]
    ch = ch[ch["tracked"] == 1]
    if not include_own:
        ch = ch[ch["is_own"] == 0]
    pl = pl.drop_duplicates("channel_id")
    m = ch.merge(pl, on="channel_id", how="left")
    m["category"] = m["category"].fillna(UNCATEGORIZED)
    m["name"] = m["name"].fillna(m["title"])
    m["order_no"] = m["order_no"].fillna(999).astype(int)
    order = {c: i for i, c in enumerate(cats)}
    m["cat_ord"] = m["category"].map(order).fillna(len(order)).astype(int)
    m["title"] = m["title"].fillna(m["name"])
    return m[["channel_id", "name", "title", "category", "order_no", "is_own", "cat_ord"]].sort_values(
        ["cat_ord", "order_no"]).reset_index(drop=True)


# ---------------------------------------------------------------- 抓資料
def _discover(yt, uploads_id: str, since: date) -> list[str]:
    """列出上傳清單中 since 之後發布的影片 ID（清單由新到舊，遇到整頁都太舊就停）。"""
    ids, token, since_s = [], None, since.isoformat()
    for _ in range(400):
        r = yt.playlistItems().list(part="contentDetails", playlistId=uploads_id,
                                    maxResults=50, pageToken=token).execute()
        items = r.get("items", [])
        old = 0
        for it in items:
            cd = it.get("contentDetails", {})
            pub = cd.get("videoPublishedAt")
            if not pub:
                continue
            if pub[:10] < since_s:
                old += 1
            else:
                ids.append(cd["videoId"])
        token = r.get("nextPageToken")
        if not token or (items and old == len(items)):
            break
    return ids


def _details(yt, ids: list[str], progress=None) -> list[dict]:
    out = []
    for i in range(0, len(ids), 50):
        r = yt.videos().list(part="snippet,contentDetails,statistics", id=",".join(ids[i:i + 50])).execute()
        for it in r.get("items", []):
            sn = it["snippet"]
            out.append({
                "id": it["id"], "channel_id": sn["channelId"], "title": sn.get("title", ""),
                "tags": ",".join(sn.get("tags", []))[:300], "published": sn["publishedAt"],
                "duration": parse_duration(it["contentDetails"].get("duration", "")),
                "views": int(it.get("statistics", {}).get("viewCount", 0) or 0)})
        if progress:
            progress(min(i + 50, len(ids)), len(ids), "取得影片觀看數")
    return out


def _channel_totals(yt, ids: list[str]) -> dict:
    """頻道公開的「累計總觀看數」與訂閱人數：{channel_id: (views, subs 或 None)}。50 個頻道 1 unit。
    區間內累計總觀看數的差值＝頻道整體的月觀看（含所有影片，不論發布多久）。"""
    out = {}
    for i in range(0, len(ids), 50):
        r = yt.channels().list(part="statistics", id=",".join(ids[i:i + 50])).execute()
        for it in r.get("items", []):
            st_ = it.get("statistics", {})
            subs = None if st_.get("hiddenSubscriberCount") else int(st_.get("subscriberCount", 0) or 0) or None
            out[it["id"]] = (int(st_.get("viewCount", 0) or 0), subs)
    return out


def check_shorts(video_ids: list[str], workers: int = 32, progress=None) -> dict:
    """用 youtube.com/shorts/<id> 判斷是不是 Shorts：是 → 200；不是 → 被導向 /watch。
    回傳 {video_id: 1/0/None}；None＝查不到，呼叫端再用長度判斷。progress(done, total, label)。"""
    import requests
    headers = {"User-Agent": "Mozilla/5.0"}
    local = __import__("threading").local()

    def one(vid):
        try:
            if not hasattr(local, "s"):
                local.s = requests.Session()   # 每個執行緒重用連線，比每支影片重新連線快很多
            r = local.s.head(f"https://www.youtube.com/shorts/{vid}", allow_redirects=False,
                             timeout=8, headers=headers)
            if r.status_code == 200:
                return vid, 1
            if r.status_code in (301, 302, 303, 307, 308):
                return vid, 0
        except Exception:
            pass
        return vid, None

    out: dict = {}
    total = len(video_ids)
    with ThreadPoolExecutor(workers) as ex:
        for i in range(0, total, 500):   # 分批，才能回報進度
            out.update(ex.map(one, video_ids[i:i + 500]))
            if progress:
                progress(min(i + 500, total), total, "判斷是否為 Shorts")
    return out


def estimate_quota(days_back: int, channel_ids: list[str] | None = None) -> int | None:
    """預估一次快照的額度。還沒有任何影片資料時（第一次）無法估算，回傳 None。"""
    with _db() as con:
        rows = con.execute("SELECT channel_id FROM channels WHERE tracked=1").fetchall()
        n_ch = len([r for r in rows if channel_ids is None or r[0] in set(channel_ids)])
        cutoff = (date.today() - timedelta(days=days_back)).isoformat()
        vids = con.execute("SELECT channel_id FROM videos WHERE substr(published,1,10)>=?", (cutoff,)).fetchall()
    n_vid = len([r for r in vids if channel_ids is None or r[0] in set(channel_ids)])
    if n_vid == 0:
        return None
    return n_ch * 2 + 2 * (n_vid // 50 + 1)


def take_snapshot(days_back: int = 35, channel_ids: list[str] | None = None, progress=None) -> dict:
    """掃描追蹤中頻道的新影片，並更新「近 days_back 天發布」的影片的累計觀看數，存成今天的快照。
    channel_ids 有給就只處理這些頻道（額度不夠時可分批、分天做）。同一天重複執行會覆蓋當天快照。"""
    yt = _youtube()
    today = date.today()
    window_start = today - timedelta(days=days_back)
    with _db() as con:
        chans = [r for r in con.execute("SELECT channel_id, title, uploads_id FROM channels WHERE tracked=1")
                 if channel_ids is None or r[0] in set(channel_ids)]
        if not chans:
            raise ValueError("沒有可追蹤的頻道。請先匯入清單並解析頻道。")
        ids_in = {c[0] for c in chans}
        known = {r[0] for r in con.execute("SELECT video_id FROM videos")}
        tracked = [r[0] for r in con.execute(
            "SELECT video_id FROM videos WHERE substr(published,1,10)>=? AND channel_id IN (%s)"
            % ",".join("?" * len(ids_in)), (window_start.isoformat(), *ids_in))]
        latest = dict(con.execute("SELECT channel_id, MAX(substr(published,1,10)) FROM videos GROUP BY channel_id"))

    new_ids: set[str] = set()
    stopped = ""
    try:
        for n, (cid, title, up) in enumerate(chans):
            if progress:
                progress(n, len(chans), f"掃描新影片：{title}")
            last = latest.get(cid)
            since = max(date.fromisoformat(last) - timedelta(days=1), window_start) if last else window_start
            new_ids.update(v for v in _discover(yt, up, since) if v not in known)
        details = _details(yt, sorted(set(tracked) | new_ids), progress)
        ch_views = _channel_totals(yt, [c[0] for c in chans])
    except Exception as e:
        if not is_quota_error(e):
            raise
        stopped = api_error(e)   # 額度用完：本次不存快照，請隔天再做或縮小範圍
        log.warning("快照中止（額度用完）｜%d 個頻道｜%s", len(chans), stopped)
        return {"date": today.isoformat(), "channels": len(chans), "new_videos": 0, "updated": 0, "stopped": stopped, "empty": []}

    fresh = [d for d in details if d["id"] in new_ids]
    short_map = check_shorts([d["id"] for d in fresh if d["duration"] <= SHORTS_MAX_SEC], progress=progress)
    with _db() as con:
        for d in fresh:
            if d["duration"] > SHORTS_MAX_SEC:
                is_short = 0
            else:
                is_short = short_map.get(d["id"])
                if is_short is None:   # 查不到時，退而用長度判斷
                    is_short = 1 if d["duration"] <= 60 else 0
            con.execute("INSERT OR REPLACE INTO videos VALUES (?,?,?,?,?,?,?)",
                        (d["id"], d["channel_id"], d["title"], d["tags"], d["published"], d["duration"], is_short))
        con.executemany("INSERT OR REPLACE INTO snapshots VALUES (?,?,?)",
                        [(today.isoformat(), d["id"], d["views"]) for d in details])
        con.executemany("INSERT OR REPLACE INTO channel_stats(snap_date, channel_id, views, subs) VALUES (?,?,?,?)",
                        [(today.isoformat(), cid, v[0], v[1]) for cid, v in ch_views.items()])
    got = {d["channel_id"] for d in details}
    empty = [f"{t}（https://www.youtube.com/channel/{cid}）" for cid, t, _ in chans if cid not in got]   # 這次一支影片都沒抓到的頻道
    log.info("快照完成｜%s｜%d 個頻道｜新增 %d 支｜更新 %d 支｜%d 個頻道沒抓到影片",
             today.isoformat(), len(chans), len(fresh), len(details), len(empty))
    return {"date": today.isoformat(), "channels": len(chans), "new_videos": len(fresh),
            "updated": len(details), "stopped": stopped, "empty": empty}


# ---------------------------------------------------------------- 月底自動快照（排程用）
CATCHUP_DAYS = 7   # 月底那天電腦沒開時，次月 1～7 日補拍（1 日是精確值；2～7 日在分析時屬於「結束後幾天內」的近似）


def month_end_window(today: date) -> tuple[date, date] | None:
    """今天要不要拍「月底快照」，以及哪段日期內的快照算數。
    當月最後一天 → (今天, 今天)；次月 1～7 日 → (上個月最後一天, 今天)，用來補拍；其他日子 → None（不用拍）。"""
    if (today + timedelta(days=1)).day == 1:
        return today, today
    if today.day <= CATCHUP_DAYS:
        return today.replace(day=1) - timedelta(days=1), today
    return None


def channels_missing_snapshot(lo: date, hi: date) -> list[str]:
    """追蹤中、但在 [lo, hi] 期間還沒有頻道快照的頻道 ID（排程只補拍這些，省額度）。"""
    with _db() as con:
        tracked = [r[0] for r in con.execute("SELECT channel_id FROM channels WHERE tracked=1 ORDER BY channel_id")]
        done = {r[0] for r in con.execute("SELECT DISTINCT channel_id FROM channel_stats WHERE snap_date BETWEEN ? AND ?",
                                          (lo.isoformat(), hi.isoformat()))}
    return [c for c in tracked if c not in done]


# ---------------------------------------------------------------- 區間統計
def snapshot_dates(channel_ids: list[str] | None = None) -> list[str]:
    """有快照的日期。給 channel_ids 就只看這些頻道（別的頻道的快照不算）。"""
    with _db() as con:
        if channel_ids is None:
            return [r[0] for r in con.execute("SELECT DISTINCT snap_date FROM snapshots ORDER BY snap_date")]
        if not channel_ids:
            return []
        q = ("SELECT DISTINCT s.snap_date FROM snapshots s JOIN videos v ON v.video_id=s.video_id "
             "WHERE v.channel_id IN (%s) ORDER BY s.snap_date" % ",".join("?" * len(channel_ids)))
        return [r[0] for r in con.execute(q, channel_ids)]


def _pick(con, lo: str, hi: str, latest: bool) -> pd.DataFrame:
    """每支影片在 [lo, hi] 內「最新」或「最早」的一張快照。"""
    agg = "MAX" if latest else "MIN"
    return pd.read_sql(
        f"SELECT s.video_id AS video, s.snap_date AS d, s.views AS v FROM snapshots s JOIN "
        f"(SELECT video_id, {agg}(snap_date) AS d FROM snapshots WHERE snap_date BETWEEN ? AND ? GROUP BY video_id) m "
        f"ON s.video_id=m.video_id AND s.snap_date=m.d", con, params=(lo, hi))


def compute_range(start: date, end: date, channel_ids: list[str] | None = None,
                  after_days: int = 8) -> tuple[pd.DataFrame, dict]:
    """每支影片在 [start, end] 的觀看數增量。
    快照日期 D 視為「D−1 結束時」，所以月底或次月 1 日拍的快照都算精確。
    精確：區間末快照 − 區間前快照（start 前 10 天～start 當天最新的一張）；區間內發布的影片基準為 0，也是精確值。
    近似：區間內沒有快照時，改用 end 後 2～after_days 天內最早的一張（觀看數會含區間結束後的觀看，天數越多誤差越大）。
    沒有區間前快照的舊影片無法計算，會被排除（info["excluded"]）。
    回傳 (DataFrame, info)。欄位：video, channel_id, title, tags, published, duration_sec, format, views, total_views。"""
    cols = ["video", "channel_id", "title", "tags", "published", "duration_sec", "format", "views", "total_views"]
    info = {"mode": "無資料", "exact": 0, "approx": 0, "excluded": 0, "with_base": 0, "snap_from": None, "snap_to": None}
    day = timedelta(days=1)
    with _db() as con:
        # 快照日期 D 視為「D−1 結束時」的數字：區間末＝[start+1, end+1]，區間前＝[start−10, start]
        # → 月底或次月 1 日拍的快照都算精確，且同一張同時是上月的結尾、下月的起點
        end_in = _pick(con, (start + day).isoformat(), (end + day).isoformat(), True)
        end_after = _pick(con, (end + 2 * day).isoformat(), (end + after_days * day).isoformat(), False)
        start_v = _pick(con, (start - 10 * day).isoformat(), start.isoformat(), True)
        vids = pd.read_sql("SELECT video_id AS video, channel_id, title, tags, published, duration_sec, is_short FROM videos", con)
    end_in["after"] = False
    end_after = end_after[~end_after["video"].isin(end_in["video"])].assign(after=True)
    end_v = pd.concat([end_in, end_after], ignore_index=True).rename(columns={"d": "end_d", "v": "total_views"})
    if end_v.empty:
        return pd.DataFrame(columns=cols), info
    if channel_ids is not None:
        vids = vids[vids["channel_id"].isin(channel_ids)]
    df = vids.merge(end_v, on="video", how="inner").merge(
        start_v.rename(columns={"d": "start_d", "v": "start_views"}), on="video", how="left")
    if df.empty:
        return pd.DataFrame(columns=cols), info

    pub = pd.to_datetime(df["published"].str[:10]).dt.date
    has_start = df["start_views"].notna()
    in_range = (pub >= start) & (pub <= end)
    base = df["start_views"].where(has_start, pd.Series(0.0, index=df.index).where(in_range))
    df["views"] = df["total_views"] - base
    exact = (has_start | in_range) & ~df["after"]   # 區間內發布的影片基準為 0，同樣是精確值
    info["with_base"] = int((has_start & ~df["after"]).sum())   # 有區間前快照可做差值的影片數
    info["exact"], info["excluded"] = int(exact.sum()), int(df["views"].isna().sum())
    info["approx"] = int((df["views"].notna() & ~exact).sum())
    info["snap_from"], info["snap_to"] = df["end_d"].min(), df["end_d"].max()
    info["mode"] = ("快照差值" if info["approx"] == 0 and info["exact"] else
                    "發布日近似" if info["exact"] == 0 else "混合（部分近似）")
    df = df[df["views"].notna()].copy()
    df["views"] = df["views"].clip(lower=0).astype(int)
    df["format"] = df["is_short"].map({1: "SHORTS", 0: "VOD"}).fillna("VOD")
    return df[cols].reset_index(drop=True), info


def _pick_ch(con, lo: str, hi: str, latest: bool) -> pd.DataFrame:
    agg = "MAX" if latest else "MIN"
    return pd.read_sql(
        f"SELECT s.channel_id, s.snap_date AS d, s.views AS v FROM channel_stats s JOIN "
        f"(SELECT channel_id, {agg}(snap_date) AS d FROM channel_stats WHERE snap_date BETWEEN ? AND ? GROUP BY channel_id) m "
        f"ON s.channel_id=m.channel_id AND s.snap_date=m.d", con, params=(lo, hi))


def channel_totals(start: date, end: date, ids: list[str] | None = None, after_days: int = 8) -> pd.Series:
    """各頻道在區間內的「整體」觀看增量（頻道累計總觀看數相減，含舊影片的長尾流量）。
    index＝channel_id；缺區間前快照的頻道不會出現。用來當涵蓋率的分母。"""
    day = timedelta(days=1)
    with _db() as con:
        e_in = _pick_ch(con, (start + day).isoformat(), (end + day).isoformat(), True)
        e_af = _pick_ch(con, (end + 2 * day).isoformat(), (end + after_days * day).isoformat(), False)
        b = _pick_ch(con, (start - 10 * day).isoformat(), start.isoformat(), True)
    e = pd.concat([e_in, e_af[~e_af["channel_id"].isin(e_in["channel_id"])]], ignore_index=True)
    m = e.merge(b, on="channel_id", suffixes=("_e", "_b"))
    out = pd.Series((m["v_e"] - m["v_b"]).clip(lower=0).values, index=m["channel_id"].values, dtype="float64")
    return out[out.index.isin(ids)] if ids is not None else out


def channel_subs(ids: list[str] | None = None) -> pd.Series:
    """各頻道最近一次記錄的訂閱人數（公開；頻道隱藏訂閱數就沒有）。"""
    with _db() as con:
        rows = con.execute("SELECT channel_id, subs FROM channel_stats WHERE subs IS NOT NULL AND subs>0 "
                           "ORDER BY snap_date").fetchall()
    out = pd.Series({c: v for c, v in rows}, dtype="float64")
    return out[out.index.isin(ids)] if ids is not None else out


def prev_range(start: date, end: date) -> tuple[date, date]:
    """上一期：整月 → 上個月；其他 → 緊接在前、同樣長度的區間。"""
    nxt = date(end.year + 1, 1, 1) if end.month == 12 else date(end.year, end.month + 1, 1)
    if start.day == 1 and end == nxt - timedelta(days=1):
        pe = start - timedelta(days=1)
        return pe.replace(day=1), pe
    n = (end - start).days + 1
    return start - timedelta(days=n), start - timedelta(days=1)


def _agg(df: pd.DataFrame, meta: pd.DataFrame) -> pd.DataFrame:
    """影片層級：追蹤到的影片各頻道加總（VOD / SHORTS 結構用）。"""
    if df.empty:
        g = pd.DataFrame(0, index=meta["channel_id"], columns=["VOD", "SHORTS"])
        n = pd.Series(0, index=meta["channel_id"])
    else:
        g = df.groupby(["channel_id", "format"])["views"].sum().unstack(fill_value=0)
        g = g.reindex(index=meta["channel_id"], columns=["VOD", "SHORTS"], fill_value=0)
        n = df.groupby("channel_id").size().reindex(meta["channel_id"], fill_value=0)
    out = meta[["channel_id", "category", "name", "is_own", "cat_ord"]].copy().reset_index(drop=True)
    out["VOD觀看"] = g["VOD"].values
    out["SHORTS觀看"] = g["SHORTS"].values
    out["影片數"] = n.values
    out["追蹤影片觀看"] = out["VOD觀看"] + out["SHORTS觀看"]
    out["SHORTS占比(%)"] = (out["SHORTS觀看"] / out["追蹤影片觀看"].where(out["追蹤影片觀看"] > 0) * 100).round(1).fillna(0.0)
    return out


def _month_rank(df: pd.DataFrame, meta: pd.DataFrame, ch_totals: pd.Series | None) -> pd.DataFrame:
    """月觀看＝頻道整體在區間內的觀看增量（含舊影片長尾，只要區間內有被看就算）；
    缺區間前／後快照算不出來的頻道，退而用「追蹤影片加總」（近似）。分類內排名。"""
    out = _agg(df, meta)
    ch = out["channel_id"].map(ch_totals) if ch_totals is not None and len(ch_totals) else pd.Series(float("nan"), index=out.index)
    out["月觀看"] = pd.concat([ch, out["追蹤影片觀看"].astype("float64")], axis=1).max(axis=1)   # 取較大者，NaN 自動略過
    out["資料來源"] = ["頻道整體" if pd.notna(c) else "追蹤影片加總" for c in ch]
    out["涵蓋率(%)"] = (out["追蹤影片觀看"] / out["月觀看"].where(out["月觀看"] > 0) * 100).where(ch.notna()).round(1)
    out = out.sort_values(["cat_ord", "月觀看"], ascending=[True, False]).reset_index(drop=True)
    out["項次"] = out.groupby("category").cumcount() + 1   # 分類內名次
    return out


def channel_ranking(df: pd.DataFrame, meta: pd.DataFrame, prev_df: pd.DataFrame | None = None,
                    ch_totals: pd.Series | None = None, prev_ch_totals: pd.Series | None = None,
                    subs: pd.Series | None = None) -> pd.DataFrame:
    """各頻道月觀看排名（分類內名次），格式對應你的報表：訂閱人數、月觀看、與上期比較、上期觀看。
    排名依據是「月觀看」（頻道整體增量）；VOD／SHORTS 與涵蓋率來自追蹤到的影片。"""
    cur = _month_rank(df, meta, ch_totals)
    cur["月觀看（萬）"] = (cur["月觀看"] / 10000).round(1)
    cur["頻道"] = [("🏠 " if o else "") + n for n, o in zip(cur["name"], cur["is_own"])]
    if subs is not None and len(subs):
        cur["訂閱人數（萬）"] = (cur["channel_id"].map(subs) / 10000).round(1)
    if prev_df is not None:
        p = _month_rank(prev_df, meta, prev_ch_totals).set_index("channel_id")
        pv = cur["channel_id"].map(p["月觀看"])
        cur["上期觀看（萬）"] = (pv / 10000).round(1)
        cur["與上期比較(%)"] = ((cur["月觀看"] - pv) / pv.where(pv > 0) * 100).round(0)
        cur["上期名次"] = cur["channel_id"].map(p["項次"])
        diff = cur["上期名次"] - cur["項次"]   # 正＝名次上升
        cur["名次變化"] = ["—" if pd.isna(d) else ("▲%d" % d if d > 0 else "▼%d" % -d if d < 0 else "—") for d in diff]
    cur = cur.rename(columns={"category": "分類"})
    keep = ["分類", "項次", "頻道", "訂閱人數（萬）", "月觀看（萬）", "與上期比較(%)", "上期觀看（萬）", "名次變化",
            "資料來源", "涵蓋率(%)", "VOD觀看", "SHORTS觀看", "SHORTS占比(%)", "影片數", "追蹤影片觀看", "月觀看",
            "上期名次", "channel_id", "name"]
    return cur[[c for c in keep if c in cur.columns]]


def mix_label(shorts_pct: float) -> str:
    if shorts_pct >= 60:
        return "以 SHORTS 為主（SHORTS 撐起多數流量）"
    if shorts_pct <= 40:
        return "以 VOD 為主"
    return "VOD 與 SHORTS 並重"


def build_summary_text(rank: pd.DataFrame, df: pd.DataFrame, top_per_cat: int = 5, top_videos: int = 20) -> str:
    """整理給 AI 的文字：各分類前幾名的排名、VOD/SHORTS 結構（程式算好）、熱門影片標題。"""
    parts = []
    for cat, g in rank.groupby("分類", sort=False):
        for _, r in g[g["項次"] <= top_per_cat].iterrows():
            if r["月觀看"] <= 0:
                continue
            d = df[df["channel_id"] == r["channel_id"]].sort_values("views", ascending=False).head(top_videos)
            lines = [f"[{x.format}] {str(x.title)[:60]}｜{x.views:,}" for x in d.itertuples()]
            parts.append(
                f"=== 【{cat}】第 {r['項次']} 名《{r['name']}》 ===\n"
                f"月觀看 {r['月觀看']:,.0f} 次（{r['月觀看'] / 10000:.1f} 萬；資料來源：{r['資料來源']}）。\n"
                f"其中追蹤到的 {r['影片數']} 支影片共 {r['追蹤影片觀看']:,} 次：VOD {r['VOD觀看']:,}、"
                f"SHORTS {r['SHORTS觀看']:,}（SHORTS 占 {r['SHORTS占比(%)']}%）\n"
                f"結構：{mix_label(r['SHORTS占比(%)'])}\n"
                f"【熱門影片（格式｜標題｜觀看）】\n" + "\n".join(lines))
    return "\n\n".join(parts)


def build_context(rank: pd.DataFrame, df: pd.DataFrame, start: date, end: date, info: dict,
                  per_channel: int = 15, max_channels: int = 20, topic_summary: pd.DataFrame | None = None) -> str:
    """給對話用的完整背景：區間、算法、排名表，以及各頻道（或單一頻道）熱門影片。"""
    show = rank.drop(columns=[c for c in ("channel_id", "name") if c in rank.columns])
    head = [f"區間：{start} ~ {end}；計算方式：{info['mode']}"
            f"（精確 {info['exact']} 支、近似 {info['approx']} 支、缺基準未納入 {info['excluded']} 支）。",
            "資料是 YouTube 公開觀看數（區間內的觀看增量）；沒有觀看時長與流量來源。",
            "【各頻道排名】\n" + show.to_csv(index=False)]
    single = rank["channel_id"].nunique() == 1
    n_each = 300 if single else per_channel
    for _, r in rank[rank["月觀看"] > 0].sort_values("月觀看", ascending=False).head(max_channels).iterrows():
        d = df[df["channel_id"] == r["channel_id"]].sort_values("views", ascending=False).head(n_each)
        head.append(f"【《{r['name']}》熱門影片（格式,標題,觀看）{'' if single else f'（僅列前 {n_each} 支）'}】\n"
                    + d[["format", "title", "views"]].to_csv(index=False, header=False))
    if topic_summary is not None:
        head.append("【議題統計（程式精確加總）】\n" + topic_summary.to_csv(index=False))
    return "\n\n".join(head)