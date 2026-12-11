"""範例資料更新工作。請替換成自己的 API、資料庫或檔案更新程式。"""
from pathlib import Path
from datetime import datetime
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)

# 範例：建立一份資料，確認執行流程可正常運作。
# 實際使用時，請將此區塊替換成真實來源的讀取與更新。
df = pd.DataFrame([
    {"date": datetime.now().date().isoformat(), "source": "demo", "value": 100},
])
out = DATA_DIR / "raw_data.csv"
tmp = DATA_DIR / "raw_data.tmp.csv"
df.to_csv(tmp, index=False, encoding="utf-8-sig")
tmp.replace(out)
print(f"已更新示範資料：{out}")
print(f"資料筆數：{len(df)}")
