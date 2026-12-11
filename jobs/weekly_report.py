"""範例每週報表工作。"""
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
source = ROOT / "data" / "raw_data.csv"
if not source.exists():
    raise FileNotFoundError("尚未找到 data/raw_data.csv，請先執行「更新原始資料」。")
df = pd.read_csv(source)
report = ROOT / "data" / "weekly_report.csv"
df.describe(include="all").to_csv(report, encoding="utf-8-sig")
print(f"報表已輸出：{report}")
