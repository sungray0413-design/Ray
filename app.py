from pathlib import Path
from datetime import datetime
import json
import streamlit as st

from yt_tab import render_youtube_tab  # YouTube 分析分頁
from competitor_tab import render_competitor_tab  # 競頻分析分頁
from script_tab import render_task_cards  # 任務底下的各支 .py

ROOT = Path(__file__).parent
TASKS_FILE = ROOT / "config" / "tasks.json"

st.set_page_config(page_title="每週程式管理與 YouTube 分析平台", page_icon="🗓️", layout="wide")

def load_tasks():
    with open(TASKS_FILE, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data["tasks"], data.get("base_dir", r"D:\詠聰離職交接程式"), data.get("python")

tasks, base_dir, python_exe = load_tasks()

st.title("🗓️ 每週程式管理與 YouTube 分析平台")
st.caption("本機版控制台｜手動執行每週／每日任務與 YouTube 數據分析")

today = datetime.now()
days = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
today_name = days[today.weekday()]
c1, c2 = st.columns(2)
c1.metric("今天", today.strftime("%Y-%m-%d"))
c2.metric("今日任務", sum(1 for t in tasks if today_name in t.get("weekdays", [])))

tab_weekly, tab_daily, tab_yt, tab_cp, tab_settings = st.tabs(
    ["📋 每週任務", "📅 每日任務", "📺 YouTube 分析", "🥊 競頻分析", "⚙️ 設定說明"]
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

with tab_yt:
    render_youtube_tab()

with tab_cp:
    render_competitor_tab()

with tab_settings:
    st.subheader("任務設定")
    st.write("編輯 `config/tasks.json` 設定每個任務的星期與腳本路徑。")
    st.code(json.dumps({"tasks": tasks}, ensure_ascii=False, indent=2), language="json")
    st.info("這裡只能手動執行。若需要定時自動執行，請使用 Windows 工作排程器。")
    st.subheader("API Key")
    st.write("將 OPENAI_API_KEY、ANTHROPIC_API_KEY 或 GEMINI_API_KEY 放入 `.streamlit/secrets.toml` 或環境變數，不要寫死在程式碼或提交到 Git。")