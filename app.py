import streamlit as st

from yt_tab import render_youtube_tab  # YouTube 分析分頁
from competitor_tab import render_competitor_tab  # 競頻分析分頁

st.set_page_config(page_title="YouTube 頻道與競頻分析平台", page_icon="📊", layout="wide")

st.title("📊 YouTube 頻道與競頻分析平台")

tab_yt, tab_cp = st.tabs(["📺 YouTube 分析", "🥊 競頻分析"])

with tab_yt:
    render_youtube_tab()

with tab_cp:
    render_competitor_tab()
