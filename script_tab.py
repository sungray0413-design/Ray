r"""script_tab.py（放在專案根目錄，與 app.py 同層）

render_task_cards：每週 / 每日任務用。任務底下列出實際的 .py，每一支都有自己的執行按鈕。

- 程式在背景執行，畫面每 0.5 秒自動更新：轉圈圈、已執行秒數、即時輸出（像 VS Code 的 Interactive 視窗）。
- 程式跑到 input()（例如「確認沒問題後按 Enter」）時，畫面會提示，按「↵ 送出 Enter」才會繼續；
  需要輸入文字就先打再送出。執行中可以隨時按「⏹ 停止」，操作畫面其他地方也不會中斷程式。
- 工作目錄會切到該 .py 所在的資料夾，所以腳本裡的相對路徑照常運作。
需要 Streamlit 1.37 以上（st.fragment）：pip install -U streamlit
"""
import codecs
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import streamlit as st

LIVE_LINES = 40       # 執行中顯示最後幾行
FINAL_CHARS = 12000   # 結束後最多顯示幾個字元（取最後的部分）
MAX_LINES = 20000     # 記憶體中最多保留幾行
ACTIVE = ("等待", "執行中")
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


def resolve_path(p: str, base_dir: str) -> Path:
    path = Path(str(p).strip().strip('"'))
    return path if path.is_absolute() else Path(base_dir) / path


# =====================================================================
# 背景執行引擎（和畫面無關；重新整理頁面、操作其他元件都不會中斷程式）
# =====================================================================
class Step:
    """一支程式的執行狀態。"""

    def __init__(self, spec: dict, job: "Job"):
        self.spec, self.job = spec, job
        self.status = "等待"          # 等待 / 執行中 / 成功 / 失敗 / 已停止 / 略過
        self.lines: list[str] = []
        self.partial = ""             # 還沒換行的最後一段（通常是 input() 的提示文字）
        self.start = self.end = None
        self.returncode = None
        self.error = ""
        self.last_output = time.time()
        self.proc = None
        self.lock = threading.Lock()
        self.seen_active = self.ui_synced = False

    def elapsed(self) -> float:
        if self.start is None:
            return 0.0
        return (self.end or time.time()) - self.start

    def feed(self, text: str):
        with self.lock:
            parts = (self.partial + text.replace("\r\n", "\n")).split("\n")
            self.lines.extend(p.split("\r")[-1] for p in parts[:-1])
            self.partial = parts[-1].split("\r")[-1]
            self.last_output = time.time()
            if len(self.lines) > MAX_LINES:
                del self.lines[:MAX_LINES // 4]

    def flush_partial(self):
        with self.lock:
            if self.partial:
                self.lines.append(self.partial)
                self.partial = ""

    def waiting_input(self) -> bool:
        """最後一行沒有換行、且超過 1.5 秒沒有新輸出 → 多半是在等 input()。"""
        return self.status == "執行中" and bool(self.partial.strip()) and time.time() - self.last_output > 1.5

    def send(self, text: str):
        p = self.proc
        if self.status != "執行中" or p is None or p.poll() is not None:
            return
        with self.lock:   # 先上鎖再寫入，避免程式的回應比「輸入紀錄」更早進入畫面
            try:
                p.stdin.write((text + "\n").encode("utf-8"))
                p.stdin.flush()
            except Exception:
                return
            self.lines.append(self.partial + text)   # 像終端機一樣，把輸入接在提示後面
            self.partial = ""
            self.last_output = time.time()


class Job:
    """一次執行：單支程式，或「全部執行」的一串程式。"""

    def __init__(self):
        self.steps: list[Step] = []
        self.cancel = False


@st.cache_resource
def _registry() -> dict:
    return {}


def _kill(proc):
    try:
        if os.name == "nt":   # 連同子程序（例如被開啟的瀏覽器）一起結束
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True,
                           creationflags=0x08000000)
        else:
            proc.kill()
    except Exception:
        pass


def _run_step(step: Step, job: Job):
    spec = step.spec
    path: Path = spec["path"]
    step.start, step.status = time.time(), "執行中"
    if not path.is_file():
        step.error, step.status, step.end = f"找不到檔案：{path}", "失敗", time.time()
        return
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "PYTHONUNBUFFERED": "1"}
    cmd = [spec["python"], "-u", str(path)] + [str(a) for a in spec["args"]]
    try:
        proc = subprocess.Popen(cmd, cwd=str(path.parent), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                stdin=subprocess.PIPE, env=env, bufsize=0)
    except Exception as e:
        step.error, step.status, step.end = f"無法執行：{e}", "失敗", time.time()
        return
    step.proc = proc

    def reader():
        dec = codecs.getincrementaldecoder("utf-8")(errors="replace")
        while True:
            chunk = proc.stdout.read(4096)
            if not chunk:
                break
            step.feed(dec.decode(chunk))
        step.feed(dec.decode(b"", final=True))

    t = threading.Thread(target=reader, daemon=True)
    t.start()

    timed_out = cancelled = False
    while proc.poll() is None:
        if job.cancel:
            cancelled = True
            _kill(proc)
            break
        if time.time() - step.start > spec["timeout"]:
            timed_out = True
            _kill(proc)
            break
        time.sleep(0.2)
    try:
        proc.wait(timeout=10)
    except Exception:
        pass
    t.join(timeout=3)
    step.flush_partial()
    step.returncode, step.end = proc.returncode, time.time()
    if timed_out:
        step.error, step.status = f"超過 {spec['timeout']} 秒仍未結束，已強制停止。", "失敗"
    elif cancelled:
        step.status = "已停止"
    else:
        step.status = "成功" if proc.returncode == 0 else "失敗"


def _run_job(job: Job):
    for step in job.steps:
        if job.cancel:
            step.status = "略過"
            continue
        _run_step(step, job)
        if step.status != "成功":
            job.cancel = True   # 前一支沒成功，後面的就不跑


def start_job(items: list[tuple[str, dict]]):
    """items: [(結果鍵, 程式設定), ...]，依序在背景執行。"""
    reg, job = _registry(), Job()
    for rk, spec in items:
        step = Step(spec, job)
        job.steps.append(step)
        reg[rk] = step
    threading.Thread(target=_run_job, args=(job,), daemon=True).start()


# =====================================================================
# 畫面
# =====================================================================
def _view(rk: str):
    """顯示一支程式的狀態與輸出。執行中以 fragment 每 0.5 秒自動更新；結束時整頁重繪一次。"""
    step: Step | None = _registry().get(rk)
    if step is None:
        return
    active = step.status in ACTIVE
    if active:
        step.seen_active = True

    if step.status == "等待":
        st.caption("⏸️ 排隊中，等前一支程式完成…")
    elif step.status == "執行中":
        frame = SPIN[int(time.time() * 6) % len(SPIN)]
        st.markdown(f"**{frame} 執行中**　⏱️ {step.elapsed():.0f} 秒")
        if step.waiting_input():
            st.warning("⌨️ 程式似乎在等你輸入。確認沒問題後，按下方「↵ 送出 Enter」才會繼續。")
    elif step.status == "成功":
        st.success(f"✅ 執行成功，耗時 {step.elapsed():.1f} 秒")
    elif step.status == "已停止":
        st.warning(f"⏹ 已手動停止，耗時 {step.elapsed():.1f} 秒")
    elif step.status == "略過":
        st.caption("⏭️ 前面的程式沒有成功（或已停止），這一支沒有執行。")
    else:
        st.error(step.error or f"❌ 執行失敗（結束代碼 {step.returncode}），耗時 {step.elapsed():.1f} 秒")

    with step.lock:
        shown = step.lines[-LIVE_LINES:] if active else step.lines
        text = "\n".join(shown + ([step.partial] if step.partial else []))
    if step.status != "等待" and step.status != "略過":
        if not active and len(text) > FINAL_CHARS:
            st.caption(f"輸出太長，只顯示最後 {FINAL_CHARS} 個字元")
        st.code(text[-FINAL_CHARS:] or ("（等待程式輸出…）" if active else "（程式沒有任何輸出）"), language="text")

    if not active and step.seen_active and not step.ui_synced:
        step.ui_synced = True
        st.rerun()   # 結束了：整頁重繪一次，停止輪詢並更新按鈕狀態


def normalize_scripts(task: dict, default_python: str | None = None) -> list[dict]:
    """支援新格式 scripts（清單）與舊格式 script（單一檔案）。"""
    scripts = task.get("scripts")
    if scripts is None and task.get("script"):
        scripts = [task["script"]]
    out = []
    for s in scripts or []:
        if isinstance(s, str):
            s = {"path": s}
        if not s.get("path"):
            continue
        out.append({"name": s.get("name") or Path(s["path"]).name, "path": s["path"],
                    "args": s.get("args", []), "timeout": int(s.get("timeout", 600)),
                    # 優先順序：程式自己的 python > 任務的 python > tasks.json 最上層的 python > 執行 Streamlit 的 Python
                    "python": s.get("python") or task.get("python") or default_python or sys.executable})
    return out


def render_task_cards(tasks: list[dict], key_prefix: str, base_dir: str, python: str | None = None):
    reg = _registry()
    for task in tasks:
        scripts = normalize_scripts(task, python)
        rkeys = [f"{key_prefix}|{task['id']}|{i}" for i in range(len(scripts))]
        specs = [{**s, "path": resolve_path(s["path"], base_dir)} for s in scripts]
        task_running = any(reg[k].status in ACTIVE for k in rkeys if k in reg)

        with st.container(border=True):
            head_l, head_r = st.columns([4, 1])
            with head_l:
                st.subheader(task["name"])
                if task.get("description"):
                    st.write(task["description"])
            if len(scripts) > 1 and head_r.button(
                    "▶ 全部執行", key=f"{key_prefix}|{task['id']}|all", use_container_width=True,
                    disabled=task_running, help="依序執行這個任務底下的所有程式；中途失敗或停止，後面就不跑"):
                start_job(list(zip(rkeys, specs)))
                st.rerun()
            if not scripts:
                st.info("這個任務還沒有設定程式。請在 config/tasks.json 的 scripts 加入 .py。")

            for i, (rk, spec) in enumerate(zip(rkeys, specs)):
                step = reg.get(rk)
                row_l, row_r = st.columns([4, 1])
                with row_l:
                    st.markdown(f"**🐍 {spec['name']}**")
                    st.caption(str(spec["path"]) + ("" if spec["path"].is_file() else "　⚠️ 找不到這個檔案"))
                    st.caption(f"使用的 Python：{spec['python']}"
                               + ("" if Path(spec["python"]).is_file() else "　⚠️ 找不到這個 Python"))
                with row_r:
                    if step is not None and step.status == "執行中":
                        if st.button("⏹ 停止", key=f"{rk}|stop", use_container_width=True):
                            step.job.cancel = True
                            _kill(step.proc) if step.proc else None
                            st.rerun()
                    elif st.button("▶ 執行", key=f"{rk}|run", type="primary", use_container_width=True,
                                   disabled=task_running):
                        start_job([(rk, spec)])
                        st.rerun()

                step = reg.get(rk)
                if step is not None:
                    running = step.status in ACTIVE
                    st.fragment(run_every=0.5 if running else None)(_view)(rk)
                    if step.status == "執行中":
                        with st.form(f"{rk}|form", clear_on_submit=True, border=False):
                            c1, c2 = st.columns([4, 1])
                            txt = c1.text_input("給程式的輸入", key=f"{rk}|txt", label_visibility="collapsed",
                                                placeholder="程式在等你確認時，直接按右邊「送出」＝按 Enter；需要輸入文字就先打再送出")
                            sent = c2.form_submit_button("↵ 送出 Enter", use_container_width=True)
                        if sent:
                            step.send(txt)
                            st.rerun()
                if i < len(scripts) - 1:
                    st.divider()