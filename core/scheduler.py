from datetime import datetime
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from core.runner import run_task

_scheduler = None

def start_scheduler(tasks):
    """Start one in-process scheduler per Streamlit Python process."""
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return _scheduler
    scheduler = BackgroundScheduler(timezone="Asia/Taipei")
    for task in tasks:
        schedule = task.get("schedule", {})
        if not schedule.get("enabled", False):
            continue
        weekdays = task.get("weekdays", [])
        day_map = {"星期一":"mon","星期二":"tue","星期三":"wed","星期四":"thu",
                   "星期五":"fri","星期六":"sat","星期日":"sun"}
        days = ",".join(day_map[d] for d in weekdays if d in day_map)
        if not days:
            continue
        scheduler.add_job(
            run_task, CronTrigger(day_of_week=days,
                hour=int(schedule.get("hour", 9)),
                minute=int(schedule.get("minute", 0)),
                timezone="Asia/Taipei"),
            args=[task], id=task["id"], replace_existing=True,
            max_instances=1, coalesce=True,
        )
    scheduler.start()
    _scheduler = scheduler
    return scheduler
