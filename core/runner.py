from pathlib import Path
import subprocess
import sys
import time
from datetime import datetime
from core.db import add_run

ROOT = Path(__file__).resolve().parents[1]
JOBS_DIR = (ROOT / "jobs").resolve()

def run_task(task, timeout_seconds=None):
    """Execute only configured Python scripts inside jobs/; never accept arbitrary shell commands."""
    started = datetime.now().astimezone().isoformat(timespec="seconds")
    t0 = time.monotonic()
    stdout = stderr = ""
    status = "failed"
    error_message = ""
    try:
        rel = Path(task["script"])
        script_path = (JOBS_DIR / rel).resolve()
        if not script_path.is_relative_to(JOBS_DIR):
            raise ValueError("不允許執行 jobs/ 目錄以外的檔案。")
        if script_path.suffix.lower() != ".py" or not script_path.is_file():
            raise FileNotFoundError(f"找不到 Python 腳本：{task['script']}")
        timeout = int(timeout_seconds or task.get("timeout_seconds", 300))
        proc = subprocess.run(
            [sys.executable, str(script_path)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            shell=False,
        )
        stdout, stderr = proc.stdout[-20000:], proc.stderr[-20000:]
        if proc.returncode == 0:
            status = "success"
        else:
            error_message = f"程式結束碼為 {proc.returncode}"
    except subprocess.TimeoutExpired as e:
        stdout = (e.stdout or "")
        stderr = (e.stderr or "")
        error_message = f"執行超過時間限制（{task.get('timeout_seconds', 300)} 秒）"
    except Exception as e:
        error_message = f"{type(e).__name__}: {e}"
    finished = datetime.now().astimezone().isoformat(timespec="seconds")
    duration = round(time.monotonic() - t0, 3)
    add_run(task.get("id", "unknown"), task.get("name", "未命名任務"), status,
            started, finished, duration, stdout, stderr, error_message)
    return {"status": status, "stdout": stdout, "stderr": stderr,
            "error_message": error_message, "duration_seconds": duration}
