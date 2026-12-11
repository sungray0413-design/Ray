from pathlib import Path
from datetime import datetime
import json
import pandas as pd
import streamlit as st

from core.db import init_db, list_runs, get_run, add_run
from core.scheduler import start_scheduler
from yt_tab import render_youtube_tab  # YouTube 分析分頁
from competitor_tab import render_competitor_tab  # 競頻分析分頁
from script_tab import render_task_cards  # 任務底下的各支 .py

ROOT = Path(__file__).parent
TASKS_FILE = ROOT / "config" / "tasks.json"

st.set_page_config(page_title="每週程式管理與 YouTube 分析平台", page_icon="🗓️", layout="wide")
init_db()

def load_tasks():
    with open(TASKS_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data["tasks"], data.get("schedule_enabled", False), data.get("base_dir", r"D:\詠聰離職交接程式"), data.get("python")

tasks, schedule_enabled, base_dir, python_exe = load_tasks()
# Scheduler is opt-in and only starts when enabled in config.
if schedule_enabled:
    start_scheduler(tasks)

st.title("🗓️ 每週程式管理與 YouTube 分析平台")
st.caption("本機版控制台｜手動執行、每週排程、執行紀錄與 YouTube 數據分析")

today = datetime.now()
days = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
today_name = days[today.weekday()]
all_runs = list_runs(limit=100)
c1, c2, c3 = st.columns(3)
c1.metric("今天", today.strftime("%Y-%m-%d"))
c2.metric("今日任務", sum(1 for t in tasks if today_name in t.get("weekdays", [])))
c3.metric("近期執行紀錄", len(all_runs))

tab_weekly, tab_daily, tab_history, tab_yt, tab_cp, tab_settings = st.tabs(
    ["📋 每週任務", "📅 每日任務", "🧾 執行紀錄", "📺 YouTube 分析", "🥊 競頻分析", "⚙️ 設定說明"]
)

with tab_weekly:
    selected_day = st.selectbox("選擇星期", days, index=today.weekday())
    # 每天都要執行（7 天全選）的任務只放在「每日任務」分頁
    day_tasks = [t for t in tasks if selected_day in t.get("weekdays", []) and len(t.get("weekdays", [])) < 7]
    if not day_tasks:
        st.info("這一天尚未設定任務。可在 config/tasks.json 新增任務。")
    render_task_cards(day_tasks, f"weekly_{selected_day}", base_dir, python_exe)

with tab_daily:
    st.subheader("📅 每日例行任務")
    # 這裡會自動篩選出 weekdays 包含全部 7 天的任務
    daily_tasks = [t for t in tasks if len(t.get("weekdays", [])) == 7]
    if not daily_tasks:
        st.info("目前沒有設定每天執行的任務。你可以到 config/tasks.json 把任務的 weekdays 設為 7 天。")
    render_task_cards(daily_tasks, "daily", base_dir, python_exe)

with tab_history:
    history = list_runs(limit=200)
    if history:
        df = pd.DataFrame(history)
        show_cols = [c for c in ["id", "task_name", "status", "started_at", "duration_seconds", "error_message"] if c in df.columns]
        st.dataframe(df[show_cols], use_container_width=True, hide_index=True)
        run_ids = [r["id"] for r in history]
        chosen = st.selectbox("查看詳細紀錄", run_ids, format_func=lambda x: f"#{x}｜{next((r['task_name'] for r in history if r['id']==x), '')}")
        detail = get_run(chosen)
        if detail:
            st.write(f"**狀態：** {detail['status']}　**開始：** {detail['started_at']}")
            st.text_area("標準輸出", detail.get("stdout", ""), height=180)
            st.text_area("錯誤輸出", detail.get("stderr", ""), height=120)
            if detail.get("error_message"):
                st.error(detail["error_message"])
    else:
        st.info("尚無執行紀錄。")

with tab_yt:
    render_youtube_tab()

with tab_cp:
    render_competitor_tab()

with tab_settings:
    st.subheader("排程設定")
    st.write("編輯 `config/tasks.json` 設定每個任務的星期、腳本路徑與排程時間。")
    st.code(json.dumps({"schedule_enabled": False, "tasks": tasks}, ensure_ascii=False, indent=2), language="json")
    st.warning("自動排程只會在此 Streamlit 程序持續運行時觸發。若需要關機後仍執行，請使用 Windows 工作排程器、cron 或伺服器排程。")
    st.subheader("API Key")
    st.write("將 OPENAI_API_KEY、ANTHROPIC_API_KEY 或 GEMINI_API_KEY 放入 `.streamlit/secrets.toml` 或環境變數，不要寫死在程式碼或提交到 Git。")