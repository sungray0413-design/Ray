"""competitor_snapshot.py（放在專案根目錄，與 app.py 同層）

「競頻快照」腳本：記錄追蹤中頻道近期影片與頻道本身的累計觀看數。
每月分析只需要「每月最後一天」拍一次。用法：
  python competitor_snapshot.py                 立即拍一次（追蹤 60 天）
  python competitor_snapshot.py 45              追蹤 45 天內發布的影片
  python competitor_snapshot.py --month-end     只有今天是當月最後一天才執行，其他日子直接略過
                                                （可放進每日任務，效果等於每月自動一次）
"""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from core.competitor_yt import api_error, take_snapshot  # noqa: E402
from core.log import get_logger, setup_logging  # noqa: E402

setup_logging()
log = get_logger("competitor_snapshot")

args = [a for a in sys.argv[1:] if not a.startswith("--")]
if "--month-end" in sys.argv and (date.today() + timedelta(days=1)).day != 1:
    print("今天不是當月最後一天，略過。")
    sys.exit(0)

days = int(args[0]) if args else 60
try:
    r = take_snapshot(days, progress=lambda d, t, label: print(f"{label} {d}/{t}", flush=True))
except Exception as e:
    log.exception("排程快照失敗")
    print(f"❌ 快照失敗：{api_error(e)}")
    sys.exit(1)
if r.get("stopped"):
    print(f"⚠️ {r['stopped']}")
    sys.exit(1)
print(f"✅ {r['date']} 快照完成：{r['channels']} 個頻道，新增 {r['new_videos']} 支影片，更新 {r['updated']} 支。")