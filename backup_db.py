"""backup_db.py（放在專案根目錄，與 app.py 同層）

備份競頻快照資料庫 data/competitor.db。用法：
  python backup_db.py               立即備份一次
  python backup_db.py --if-changed  排程用：資料庫在上次備份後有改過才備份（沒改過就略過，不佔空間）
備份位置與保留份數在 .streamlit/secrets.toml 設定（BACKUP_DIR、BACKUP_KEEP），說明見 core/config.py。
結束代碼：0＝成功或不需要備份；1＝失敗。
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from core.backup import backup_db, needs_backup  # noqa: E402
from core.config import DEFAULT_BACKUP_DIR, backup_dir  # noqa: E402
from core.log import get_logger, setup_logging  # noqa: E402

setup_logging()
log = get_logger("backup_db")


def main(argv: list[str]) -> int:
    dest = backup_dir()
    if dest == DEFAULT_BACKUP_DIR:
        print(f"提醒：尚未設定 BACKUP_DIR，備份放在 {dest}（同一顆硬碟，硬碟壞掉會一起不見）。")
    try:
        if "--if-changed" in argv and not needs_backup():
            print("資料庫在上次備份後沒有改過，略過。")
            return 0
        path = backup_db()
    except Exception as e:
        log.exception("備份失敗")
        print(f"❌ 備份失敗：{e}")
        return 1
    print(f"✅ 已備份：{path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
