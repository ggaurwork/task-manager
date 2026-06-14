"""
TaskManager Local Server
Flask + APScheduler + Windows Notifications
"""

import json
import os
import uuid
from datetime import datetime, date, timedelta
from threading import Lock

from flask import Flask, jsonify, request, render_template, abort
from apscheduler.schedulers.background import BackgroundScheduler

# ── optional Windows toast notifications ──────────────────────────────────────
try:
    from plyer import notification as plyer_notify
    NOTIFY_AVAILABLE = True
except ImportError:
    NOTIFY_AVAILABLE = False

# ── constants ─────────────────────────────────────────────────────────────────
BASE_DIR   = os.path.dirname(os.path.abspath(__file__))
TASKS_FILE = os.path.join(BASE_DIR, "tasks.json")
LOCK       = Lock()

app = Flask(__name__, template_folder=os.path.join(BASE_DIR, "templates"))

# ═══════════════════════════════════════════════════════════════════════════════
# DATA LAYER
# ═══════════════════════════════════════════════════════════════════════════════

def load_tasks() -> dict:
    """Load tasks from JSON file. Returns empty structure on missing file."""
    if not os.path.exists(TASKS_FILE):
        return {"tasks": []}
    with open(TASKS_FILE, "r", encoding="utf-8") as f:
        try:
            return json.load(f)
        except json.JSONDecodeError:
            return {"tasks": []}


def save_tasks(data: dict) -> None:
    """Atomically save tasks to JSON file."""
    with LOCK:
        tmp = TASKS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, TASKS_FILE)


def find_task_by_id(tasks: list, task_id: str) -> dict | None:
    """DFS search through unlimited-depth task tree."""
    for t in tasks:
        if t.get("id") == task_id:
            return t
        found = find_task_by_id(t.get("subtasks", []), task_id)
        if found:
            return found
    return None


def find_parent(tasks: list, task_id: str) -> tuple[list, int] | tuple[None, None]:
    """Return (sibling_list, index) for a given task id."""
    for i, t in enumerate(tasks):
        if t.get("id") == task_id:
            return tasks, i
        result = find_parent(t.get("subtasks", []), task_id)
        if result[0] is not None:
            return result
    return None, None


def make_task(title: str, date_str: str = "", start_time: str = "",
              end_time: str = "", parent_id: str = "") -> dict:
    """Create a new task node."""
    return {
        "id":           str(uuid.uuid4()),
        "title":        title,
        "date":         date_str,
        "start_time":   start_time,
        "end_time":     end_time,
        "parent_id":    parent_id,
        "status":       "pending",       # pending | in_progress | done | blocked
        "actual_start": "",
        "actual_end":   "",
        "notes":        "",
        "created_at":   datetime.now().isoformat(),
        "completed_at": "",
        "subtasks":     [],
    }


def flatten_tasks(tasks: list) -> list[dict]:
    """Return flat list of all tasks (all depths) that have a scheduled date."""
    result = []
    for t in tasks:
        if t.get("date"):
            result.append(t)
        result.extend(flatten_tasks(t.get("subtasks", [])))
    return result


# ═══════════════════════════════════════════════════════════════════════════════
# NOTIFICATION ENGINE
# ═══════════════════════════════════════════════════════════════════════════════

# in-memory store: task_id → notification already fired?
_notified: set[str] = set()


def check_upcoming_notifications() -> None:
    """Called by scheduler every minute. Fire toast 15 min before task start."""
    now    = datetime.now()
    today  = now.strftime("%Y-%m-%d")
    data   = load_tasks()
    flat   = flatten_tasks(data["tasks"])

    for task in flat:
        if task.get("date") != today:
            continue
        start = task.get("start_time", "")
        if not start:
            continue
        try:
            task_dt = datetime.strptime(f"{today} {start}", "%Y-%m-%d %H:%M")
        except ValueError:
            continue

        delta = (task_dt - now).total_seconds()
        key   = f"15min:{task['id']}:{today}"

        if 0 < delta <= 900 and key not in _notified:   # 900s = 15 min
            _notified.add(key)
            fire_notification(
                title="⏰ Task in 15 minutes",
                message=f"{task['title']}  ·  {start}",
            )


def fire_notification(title: str, message: str) -> bool:
    """Send a Windows toast notification if plyer is available."""
    if not NOTIFY_AVAILABLE:
        return False
    try:
        plyer_notify.notify(
            title=title,
            message=message,
            app_name="TaskManager",
            timeout=0,          # stays until dismissed
        )
        return True
    except Exception:
        return False


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — PAGES
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/")
def index():
    return render_template("index.html")


# ═══════════════════════════════════════════════════════════════════════════════
# ROUTES — TASKS API
# ═══════════════════════════════════════════════════════════════════════════════

@app.route("/api/tasks", methods=["GET"])
def api_get_tasks():
    """Return full task tree."""
    data = load_tasks()
    return jsonify(data["tasks"])


@app.route("/api/tasks/today", methods=["GET"])
def api_today_tasks():
    """Return flat list of tasks scheduled for today, sorted by start_time."""
    today = date.today().isoformat()
    data  = load_tasks()
    flat  = [t for t in flatten_tasks(data["tasks"]) if t.get("date") == today]
    flat.sort(key=lambda t: t.get("start_time") or "99:99")
    return jsonify(flat)


@app.route("/api/tasks/current", methods=["GET"])
def api_current_task():
    """Return the task whose time block contains right now, plus upcoming tasks."""
    now   = datetime.now()
    today = now.strftime("%Y-%m-%d")
    hhmm  = now.strftime("%H:%M")
    data  = load_tasks()
    flat  = [t for t in flatten_tasks(data["tasks"]) if t.get("date") == today]
    flat.sort(key=lambda t: t.get("start_time") or "99:99")

    current  = None
    upcoming = []

    for t in flat:
        s, e = t.get("start_time", ""), t.get("end_time", "")
        if s and e and s <= hhmm < e:
            current = t
        elif s and s > hhmm:
            upcoming.append(t)

    return jsonify({"current": current, "upcoming": upcoming[:5]})


@app.route("/api/tasks", methods=["POST"])
def api_create_task():
    """Create a top-level task or a subtask (if parent_id provided)."""
    body = request.get_json(silent=True) or {}
    title = (body.get("title") or "").strip()
    if not title:
        abort(400, description="title is required")

    task      = make_task(
        title     = title,
        date_str  = body.get("date", ""),
        start_time= body.get("start_time", ""),
        end_time  = body.get("end_time", ""),
        parent_id = body.get("parent_id", ""),
    )
    data      = load_tasks()
    parent_id = body.get("parent_id", "")

    if parent_id:
        parent = find_task_by_id(data["tasks"], parent_id)
        if not parent:
            abort(404, description="parent task not found")
        parent.setdefault("subtasks", []).append(task)
    else:
        data["tasks"].append(task)

    save_tasks(data)
    return jsonify(task), 201


@app.route("/api/tasks/<task_id>", methods=["PUT"])
def api_update_task(task_id: str):
    """Update any field of a task by id."""
    body = request.get_json(silent=True) or {}
    data = load_tasks()
    task = find_task_by_id(data["tasks"], task_id)
    if not task:
        abort(404, description="task not found")

    editable = ["title", "date", "start_time", "end_time", "status",
                "actual_start", "actual_end", "notes"]
    for field in editable:
        if field in body:
            task[field] = body[field]

    # auto-stamp completion time
    if body.get("status") == "done" and not task.get("completed_at"):
        task["completed_at"] = datetime.now().isoformat()
    elif body.get("status") != "done":
        task["completed_at"] = ""

    save_tasks(data)
    return jsonify(task)


@app.route("/api/tasks/<task_id>", methods=["DELETE"])
def api_delete_task(task_id: str):
    """Delete a task (and all its subtasks) by id."""
    data       = load_tasks()
    sibling, i = find_parent(data["tasks"], task_id)
    if sibling is None:
        abort(404, description="task not found")
    sibling.pop(i)
    save_tasks(data)
    return jsonify({"deleted": task_id})


@app.route("/api/tasks/<task_id>/complete", methods=["POST"])
def api_complete_task(task_id: str):
    """Toggle task completion."""
    data = load_tasks()
    task = find_task_by_id(data["tasks"], task_id)
    if not task:
        abort(404, description="task not found")

    if task["status"] == "done":
        task["status"]       = "pending"
        task["completed_at"] = ""
    else:
        task["status"]       = "done"
        task["completed_at"] = datetime.now().isoformat()

    save_tasks(data)
    return jsonify(task)


@app.route("/api/notifications/test", methods=["POST"])
def api_test_notification():
    """Manually fire a test notification (smoke test endpoint)."""
    ok = fire_notification("TaskManager", "Notification test ✓")
    return jsonify({"sent": ok, "plyer_available": NOTIFY_AVAILABLE})


# ═══════════════════════════════════════════════════════════════════════════════
# ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════════

def create_app() -> Flask:
    """Factory used by tests."""
    return app


def run_server() -> None:
    scheduler = BackgroundScheduler()
    scheduler.add_job(check_upcoming_notifications, "interval", minutes=1)
    scheduler.start()
    app.run(host="127.0.0.1", port=5000, debug=False, use_reloader=False)


if __name__ == "__main__":
    run_server()
