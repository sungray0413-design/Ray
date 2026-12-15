"""competitor_snapshot.py（放在專案根目錄，與 app.py 同層）

「競頻快照」腳本：記錄追蹤中頻道近期影片與頻道本身的累計觀看數。
每月分析只需要「月底（或次月 1 日）」拍一次。用法：
  python competitor_snapshot.py                 立即拍一次（追蹤 60 天）
  python competitor_snapshot.py 45              追蹤 45 天內發布的影片
  python competitor_snapshot.py --month-end     排程用：每天執行也沒關係，只在需要時才拍
                                                · 當月最後一天：還沒拍過就拍
                                                · 次月 1～7 日：上個月底沒拍到（電腦沒開、額度不夠）就補拍
                                                · 已經拍過的頻道不會重拍，只補缺的，省額度
                                                · 其他日子直接略過
結束代碼：0＝成功或不需要拍；1＝失敗（Windows 工作排程器的「上次執行結果」會顯示 0x1）。
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from core.competitor_yt import (api_error, channels_missing_snapshot, month_end_window,  # noqa: E402
                                take_snapshot)
from core.log import get_logger, setup_logging  # noqa: E402

setup_logging()
log = get_logger("competitor_snapshot")


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    days = int(args[0]) if args else 60
    ids = None   # None＝全部追蹤中的頻道

    if "--month-end" in argv:
        today = date.today()
        window = month_end_window(today)
        if window is None:
            print("今天不是月底，也不在次月 1～7 日的補拍期間，略過。")
            return 0
        try:
            ids = channels_missing_snapshot(*window)
        except Exception as e:
            log.exception("排程快照：讀取資料庫失敗")
            print(f"❌ 讀取資料庫失敗：{e}")
            return 1
        if not ids:
            print(f"{window[0]} ~ {window[1]} 已經有全部頻道的快照，不用再拍。")
            return 0
        log.info("排程快照開始｜%s｜%d 個頻道待拍", today, len(ids))
        print(f"開始拍月底快照：{len(ids)} 個頻道。")

    try:
        r = take_snapshot(days, ids, progress=lambda d, t, label: print(f"{label} {d}/{t}", flush=True))
    except Exception as e:
        log.exception("排程快照失敗")
        print(f"❌ 快照失敗：{api_error(e)}")
        return 1
    if r.get("stopped"):
        print(f"⚠️ {r['stopped']}（明天排程會再補拍）")
        return 1
    print(f"✅ {r['date']} 快照完成：{r['channels']} 個頻道，新增 {r['new_videos']} 支影片，更新 {r['updated']} 支。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
