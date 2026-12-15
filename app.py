"""app.py：程式進入點（執行 streamlit run app.py，或雙擊 啟動.bat）

多頁式架構：每個功能是 views/ 底下的一個檔案，左側欄切換頁面。
新增功能時：在 views/ 加一個 .py，再到下方 pages 清單加一行。
"""
import streamlit as st

from components.state import keep_state
from core.log import get_logger, setup_logging

st.set_page_config(page_title="YouTube 頻道與競頻分析平台", page_icon="📊", layout="wide")
setup_logging()
keep_state()   # 保留各頁左側的篩選條件（換頁再回來不會重設）

pages = [
    st.Page("views/youtube.py", title="YouTube 分析", icon="📺", default=True),
    st.Page("views/competitor.py", title="競頻分析", icon="🥊"),
]
page = st.navigation(pages)
st.title("📊 YouTube 頻道與競頻分析平台")
st.subheader(f"{page.icon} {page.title}")
try:
    page.run()
except Exception:
    # 未預期的錯誤：寫進 logs/app.log 方便追查，畫面上仍顯示錯誤訊息
    get_logger("main").exception("頁面發生未預期的錯誤｜%s", page.title)
    raise
#test