import os
import json
from pathlib import Path
import pandas as pd
import streamlit as st
from openai import OpenAI

def _client():
    key = None
    try:
        key = st.secrets.get("OPENAI_API_KEY")
    except Exception:
        pass
    key = key or os.getenv("OPENAI_API_KEY")
    if not key:
        raise RuntimeError("找不到 OPENAI_API_KEY。請設定 .streamlit/secrets.toml 或環境變數。")
    return OpenAI(api_key=key)

def analyze_text(content, question, model=None):
    model = model or os.getenv("OPENAI_MODEL", "gpt-4.1-mini")
    prompt = f"""你是一位嚴謹的資料分析助理。請用繁體中文回答。
請清楚區分資料中可直接觀察的事實、合理推論與尚無法確認的原因；不要捏造數字。
使用者問題：{question}
待分析內容：
{content[:30000]}
請提供：1. 摘要 2. 重要發現 3. 異常或限制 4. 建議的後續檢查。"""
    response = _client().responses.create(model=model, input=prompt)
    return response.output_text

def analyze_uploaded_file(uploaded, question):
    name = uploaded.name.lower()
    raw = uploaded.getvalue()
    if name.endswith(".csv"):
        df = pd.read_csv(uploaded)
        content = f"檔案：{uploaded.name}\n欄位：{list(df.columns)}\n資料筆數：{len(df)}\n\n前 100 列：\n{df.head(100).to_csv(index=False)}\n\n數值欄位摘要：\n{df.describe(include='all').to_string()}"
    elif name.endswith(".xlsx"):
        df = pd.read_excel(uploaded)
        content = f"檔案：{uploaded.name}\n欄位：{list(df.columns)}\n資料筆數：{len(df)}\n\n前 100 列：\n{df.head(100).to_csv(index=False)}\n\n摘要：\n{df.describe(include='all').to_string()}"
    elif name.endswith(".json"):
        try:
            content = json.dumps(json.loads(raw.decode("utf-8-sig")), ensure_ascii=False, indent=2)[:30000]
        except Exception as e:
            raise ValueError(f"JSON 讀取失敗：{e}")
    elif name.endswith(".txt"):
        content = raw.decode("utf-8-sig", errors="replace")[:30000]
    else:
        raise ValueError("不支援的檔案格式")
    return analyze_text(content, question)
