"""
Background scheduler — uses APScheduler to run periodic scans.
Integrates with Windows Task Scheduler for persistent scheduling.
Sends Windows tray notifications when significant junk is found.
"""

import os
import subprocess
from pathlib import Path
from typing import Optional

from database import get_setting


try:
    from apscheduler.schedulers.background import BackgroundScheduler
    from apscheduler.triggers.cron import CronTrigger
    HAS_APSCHEDULER = True
except ImportError:
    HAS_APSCHEDULER = False


_scheduler: Optional["BackgroundScheduler"] = None

DEFAULT_THRESHOLD_GB = 5.0


def _run_background_scan():
    """Scan all drives and notify if the junk threshold is exceeded."""
    import time
    from scanner import list_drives, start_scan, get_scan_status
    from junk_cleaner import scan_junk

    drives = [d["path"] for d in list_drives()]
    session_id = start_scan(drives)

    # Wait for the scan (up to 2 hours).
    deadline = time.monotonic() + 2 * 3600
    while time.monotonic() < deadline:
        status = get_scan_status(session_id).get("status")
        if status != "running":
            break
        time.sleep(5)
    else:
        return
    if status != "complete":
        return

    junk = scan_junk(session_id)
    total_junk_bytes = sum(c.get("size_bytes", 0) for c in junk if c.get("can_clean"))
    try:
        threshold_gb = float(get_setting("junk_threshold_gb", str(DEFAULT_THRESHOLD_GB)))
    except ValueError:
        threshold_gb = DEFAULT_THRESHOLD_GB

    if total_junk_bytes >= threshold_gb * 1_073_741_824:
        gb = total_junk_bytes / 1_073_741_824
        _send_notification(
            "WindowsStorageSense",
            f"You have {gb:.1f} GB of cleanable files. Open the app to review them.",
        )


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _send_notification(title: str, message: str):
    """Display a Windows system tray notification via PowerShell."""
    script = f"""
Add-Type -AssemblyName System.Windows.Forms
$notify = New-Object System.Windows.Forms.NotifyIcon
$notify.Icon = [System.Drawing.SystemIcons]::Information
$notify.BalloonTipIcon = 'Info'
$notify.BalloonTipTitle = {_ps_quote(title)}
$notify.BalloonTipText = {_ps_quote(message)}
$notify.Visible = $true
$notify.ShowBalloonTip(5000)
Start-Sleep -Seconds 6
$notify.Dispose()
"""
    try:
        subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", script],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        pass


def start_scheduler(cron_hour: int = 2, cron_day_of_week: str = "sun"):
    global _scheduler
    if not HAS_APSCHEDULER:
        return {"error": "apscheduler not installed"}
    if _scheduler and _scheduler.running:
        return {"status": "already_running"}

    _scheduler = BackgroundScheduler()
    _scheduler.add_job(
        _run_background_scan,
        CronTrigger(day_of_week=cron_day_of_week, hour=cron_hour),
        id="weekly_scan",
        replace_existing=True,
    )
    _scheduler.start()
    return {"status": "started", "schedule": f"weekly on {cron_day_of_week} at {cron_hour}:00"}


def stop_scheduler():
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown()
        return {"status": "stopped"}
    return {"status": "not_running"}


def background_scan_command() -> tuple[str, str]:
    """(program, arguments) that run one background scan, frozen or not."""
    import sys
    if getattr(sys, "frozen", False):
        # PyInstaller build: main.exe is the backend itself.
        return sys.executable, "--background-scan"
    script = Path(__file__).parent / "main.py"
    return sys.executable, f'"{script}" --background-scan'


def build_task_xml(interval_days: int) -> str:
    from xml.sax.saxutils import escape
    program, arguments = background_scan_command()
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>2024-01-01T02:00:00</StartBoundary>
      <ScheduleByDay>
        <DaysInterval>{interval_days}</DaysInterval>
      </ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Settings>
    <StartWhenAvailable>true</StartWhenAvailable>
    <DisallowStartIfOnBatteries>true</DisallowStartIfOnBatteries>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <ExecutionTimeLimit>PT4H</ExecutionTimeLimit>
  </Settings>
  <Actions>
    <Exec>
      <Command>{escape(program)}</Command>
      <Arguments>{escape(arguments)}</Arguments>
    </Exec>
  </Actions>
</Task>"""


def register_windows_task(interval_days: int = 7):
    """
    Register a Windows Task Scheduler task for persistent background scanning.
    Runs as the current user without elevation.
    """
    import tempfile
    if not 1 <= interval_days <= 365:
        return {"success": False, "error": "interval_days must be between 1 and 365"}
    task_name = "WindowsStorageSense_WeeklyScan"
    fd, tmp = tempfile.mkstemp(suffix=".xml", prefix="wss_task_")
    os.close(fd)
    xml_path = Path(tmp)
    xml_path.write_text(build_task_xml(interval_days), encoding="utf-16")

    try:
        result = subprocess.run(
            ["schtasks", "/Create", "/TN", task_name, "/XML", str(xml_path), "/F"],
            capture_output=True, text=True, timeout=30,
        )
        return {
            "success": result.returncode == 0,
            "output": result.stdout,
            "error": result.stderr.strip() or None,
        }
    except Exception as e:
        return {"success": False, "error": str(e)}
    finally:
        xml_path.unlink(missing_ok=True)


def add_interval_job(func, hours: float, job_id: str):
    """Run *func* every *hours* on the shared scheduler (replaces a job with the same id)."""
    if not HAS_APSCHEDULER or not _scheduler or not _scheduler.running:
        return False
    from apscheduler.triggers.interval import IntervalTrigger
    _scheduler.add_job(func, IntervalTrigger(hours=hours), id=job_id, replace_existing=True)
    return True
