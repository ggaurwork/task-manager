"""
Full test suite for TaskManager server.
Run:  pytest test_server.py -v

Covers:
  - Data layer (load/save/find/flatten)
  - All REST endpoints (CRUD, complete, today, current)
  - Notification logic (15-min window, dedup)
  - Edge cases (missing title, bad IDs, deep nesting)
"""

import json
import os
import pytest
from datetime import datetime, timedelta
from unittest.mock import patch, MagicMock

# ── point server at a temp tasks file before import ───────────────────────────
import tempfile
TMP_DIR  = tempfile.mkdtemp()
TMP_FILE = os.path.join(TMP_DIR, "tasks.json")

import server  # noqa: E402 – import after env setup
server.TASKS_FILE = TMP_FILE


# ═══════════════════════════════════════════════════════════════════════════════
# FIXTURES
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.fixture(autouse=True)
def clean_tasks():
    """Reset tasks file before each test."""
    if os.path.exists(TMP_FILE):
        os.remove(TMP_FILE)
    yield
    if os.path.exists(TMP_FILE):
        os.remove(TMP_FILE)


@pytest.fixture
def client():
    server.app.config["TESTING"] = True
    with server.app.test_client() as c:
        yield c


@pytest.fixture
def today_str():
    return datetime.now().strftime("%Y-%m-%d")


@pytest.fixture
def now_hhmm():
    return datetime.now().strftime("%H:%M")


# ═══════════════════════════════════════════════════════════════════════════════
# DATA LAYER UNIT TESTS
# ═══════════════════════════════════════════════════════════════════════════════

class TestDataLayer:

    def test_load_tasks_missing_file(self):
        result = server.load_tasks()
        assert result == {"tasks": []}

    def test_load_tasks_corrupt_file(self):
        with open(TMP_FILE, "w") as f:
            f.write("not valid json{{")
        result = server.load_tasks()
        assert result == {"tasks": []}

    def test_save_and_load_roundtrip(self):
        data = {"tasks": [{"id": "abc", "title": "Test"}]}
        server.save_tasks(data)
        loaded = server.load_tasks()
        assert loaded == data

    def test_make_task_defaults(self):
        t = server.make_task("Write tests")
        assert t["title"]  == "Write tests"
        assert t["status"] == "pending"
        assert t["subtasks"] == []
        assert t["id"]     != ""

    def test_make_task_all_fields(self):
        t = server.make_task("Deploy", "2026-06-14", "10:00", "11:00", "parent-1")
        assert t["date"]       == "2026-06-14"
        assert t["start_time"] == "10:00"
        assert t["end_time"]   == "11:00"
        assert t["parent_id"]  == "parent-1"

    def test_find_task_by_id_top_level(self):
        tasks = [server.make_task("Root")]
        found = server.find_task_by_id(tasks, tasks[0]["id"])
        assert found is not None
        assert found["title"] == "Root"

    def test_find_task_by_id_deep_nested(self):
        root  = server.make_task("Root")
        child = server.make_task("Child")
        grand = server.make_task("Grandchild")
        child["subtasks"].append(grand)
        root["subtasks"].append(child)
        tasks = [root]

        found = server.find_task_by_id(tasks, grand["id"])
        assert found is not None
        assert found["title"] == "Grandchild"

    def test_find_task_by_id_not_found(self):
        tasks = [server.make_task("Root")]
        assert server.find_task_by_id(tasks, "nonexistent-id") is None

    def test_find_parent_top_level(self):
        t     = server.make_task("Root")
        tasks = [t]
        lst, i = server.find_parent(tasks, t["id"])
        assert lst is tasks
        assert i == 0

    def test_find_parent_nested(self):
        root  = server.make_task("Root")
        child = server.make_task("Child")
        root["subtasks"].append(child)
        tasks = [root]
        lst, i = server.find_parent(tasks, child["id"])
        assert lst is root["subtasks"]
        assert i == 0

    def test_find_parent_not_found(self):
        tasks    = [server.make_task("Root")]
        lst, i   = server.find_parent(tasks, "nope")
        assert lst is None
        assert i  is None

    def test_flatten_tasks_no_date(self):
        t = server.make_task("No date")
        assert server.flatten_tasks([t]) == []

    def test_flatten_tasks_with_date(self):
        t        = server.make_task("Has date")
        t["date"] = "2026-06-14"
        result   = server.flatten_tasks([t])
        assert len(result) == 1

    def test_flatten_tasks_deep(self):
        root           = server.make_task("Root")
        root["date"]   = "2026-06-14"
        child          = server.make_task("Child")
        child["date"]  = "2026-06-15"
        grand          = server.make_task("Grand")   # no date → excluded
        child["subtasks"].append(grand)
        root["subtasks"].append(child)
        result = server.flatten_tasks([root])
        assert len(result) == 2


# ═══════════════════════════════════════════════════════════════════════════════
# REST API INTEGRATION TESTS
# ═══════════════════════════════════════════════════════════════════════════════

class TestGetTasks:

    def test_get_empty(self, client):
        r = client.get("/api/tasks")
        assert r.status_code == 200
        assert r.get_json()  == []

    def test_get_returns_all(self, client):
        client.post("/api/tasks", json={"title": "T1"})
        client.post("/api/tasks", json={"title": "T2"})
        r = client.get("/api/tasks")
        assert len(r.get_json()) == 2


class TestCreateTask:

    def test_create_top_level(self, client):
        r = client.post("/api/tasks", json={"title": "New task"})
        assert r.status_code == 201
        body = r.get_json()
        assert body["title"]  == "New task"
        assert body["status"] == "pending"

    def test_create_requires_title(self, client):
        r = client.post("/api/tasks", json={})
        assert r.status_code == 400

    def test_create_empty_title(self, client):
        r = client.post("/api/tasks", json={"title": "  "})
        assert r.status_code == 400

    def test_create_subtask(self, client):
        parent = client.post("/api/tasks", json={"title": "Parent"}).get_json()
        r      = client.post("/api/tasks", json={
            "title": "Child", "parent_id": parent["id"]
        })
        assert r.status_code == 201
        assert r.get_json()["parent_id"] == parent["id"]

    def test_create_subtask_bad_parent(self, client):
        r = client.post("/api/tasks", json={
            "title": "Child", "parent_id": "bad-id"
        })
        assert r.status_code == 404

    def test_create_with_time_block(self, client):
        r = client.post("/api/tasks", json={
            "title": "Deep Work", "date": "2026-06-14",
            "start_time": "09:00", "end_time": "10:00"
        })
        body = r.get_json()
        assert body["start_time"] == "09:00"
        assert body["end_time"]   == "10:00"

    def test_deep_nesting(self, client):
        """Three levels deep (root → child → grandchild)."""
        root  = client.post("/api/tasks", json={"title": "Root"}).get_json()
        child = client.post("/api/tasks", json={
            "title": "Child", "parent_id": root["id"]
        }).get_json()
        grand = client.post("/api/tasks", json={
            "title": "Grand", "parent_id": child["id"]
        })
        assert grand.status_code == 201


class TestUpdateTask:

    def test_update_title(self, client):
        t = client.post("/api/tasks", json={"title": "Old"}).get_json()
        r = client.put(f"/api/tasks/{t['id']}", json={"title": "New"})
        assert r.status_code  == 200
        assert r.get_json()["title"] == "New"

    def test_update_status_to_done(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        r = client.put(f"/api/tasks/{t['id']}", json={"status": "done"})
        body = r.get_json()
        assert body["status"]       == "done"
        assert body["completed_at"] != ""

    def test_update_status_clears_completion(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        client.put(f"/api/tasks/{t['id']}", json={"status": "done"})
        r = client.put(f"/api/tasks/{t['id']}", json={"status": "pending"})
        assert r.get_json()["completed_at"] == ""

    def test_update_actual_times(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        r = client.put(f"/api/tasks/{t['id']}", json={
            "actual_start": "09:15", "actual_end": "10:30"
        })
        body = r.get_json()
        assert body["actual_start"] == "09:15"
        assert body["actual_end"]   == "10:30"

    def test_update_notes(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        r = client.put(f"/api/tasks/{t['id']}", json={"notes": "Ran late"})
        assert r.get_json()["notes"] == "Ran late"

    def test_update_not_found(self, client):
        r = client.put("/api/tasks/nonexistent", json={"title": "X"})
        assert r.status_code == 404


class TestDeleteTask:

    def test_delete_top_level(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        r = client.delete(f"/api/tasks/{t['id']}")
        assert r.status_code == 200
        assert client.get("/api/tasks").get_json() == []

    def test_delete_subtask(self, client):
        root  = client.post("/api/tasks", json={"title": "Root"}).get_json()
        child = client.post("/api/tasks", json={
            "title": "Child", "parent_id": root["id"]
        }).get_json()
        r = client.delete(f"/api/tasks/{child['id']}")
        assert r.status_code == 200
        tree = client.get("/api/tasks").get_json()
        assert tree[0]["subtasks"] == []

    def test_delete_not_found(self, client):
        r = client.delete("/api/tasks/bad-id")
        assert r.status_code == 404


class TestCompleteTask:

    def test_complete_toggles_done(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        r = client.post(f"/api/tasks/{t['id']}/complete")
        assert r.get_json()["status"] == "done"

    def test_complete_double_toggle_returns_pending(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        client.post(f"/api/tasks/{t['id']}/complete")
        r = client.post(f"/api/tasks/{t['id']}/complete")
        assert r.get_json()["status"] == "pending"

    def test_complete_stamps_timestamp(self, client):
        t = client.post("/api/tasks", json={"title": "T"}).get_json()
        r = client.post(f"/api/tasks/{t['id']}/complete")
        assert r.get_json()["completed_at"] != ""

    def test_complete_not_found(self, client):
        r = client.post("/api/tasks/bad-id/complete")
        assert r.status_code == 404


class TestTodayEndpoint:

    def test_today_empty(self, client):
        r = client.get("/api/tasks/today")
        assert r.status_code == 200
        assert r.get_json()  == []

    def test_today_returns_only_today(self, client, today_str):
        client.post("/api/tasks", json={"title": "Today", "date": today_str})
        client.post("/api/tasks", json={"title": "Tomorrow",
                                        "date": "2099-01-01"})
        r    = client.get("/api/tasks/today")
        data = r.get_json()
        assert len(data) == 1
        assert data[0]["title"] == "Today"

    def test_today_sorted_by_start_time(self, client, today_str):
        client.post("/api/tasks", json={
            "title": "Late",  "date": today_str, "start_time": "14:00"
        })
        client.post("/api/tasks", json={
            "title": "Early", "date": today_str, "start_time": "08:00"
        })
        data = client.get("/api/tasks/today").get_json()
        assert data[0]["title"] == "Early"
        assert data[1]["title"] == "Late"


class TestCurrentEndpoint:

    def _make_block(self, client, title, today, start, end):
        client.post("/api/tasks", json={
            "title": title, "date": today,
            "start_time": start, "end_time": end
        })

    def test_current_returns_structure(self, client):
        r    = client.get("/api/tasks/current")
        body = r.get_json()
        assert "current"  in body
        assert "upcoming" in body

    def test_current_task_detected(self, client, today_str):
        now   = datetime.now()
        start = (now - timedelta(minutes=30)).strftime("%H:%M")
        end   = (now + timedelta(minutes=30)).strftime("%H:%M")
        self._make_block(client, "Active Task", today_str, start, end)

        r    = client.get("/api/tasks/current")
        body = r.get_json()
        assert body["current"] is not None
        assert body["current"]["title"] == "Active Task"

    def test_upcoming_tasks(self, client, today_str):
        now = datetime.now()
        # Use +1h but clamp to 23:59 so we never generate an invalid time string
        future = now + timedelta(hours=1)
        if future.day != now.day:          # rolled past midnight — use 23:00 instead
            future = now.replace(hour=23, minute=0, second=0)
        start = future.strftime("%H:%M")
        end   = (future + timedelta(hours=1)).strftime("%H:%M") if future.hour < 23 else "23:59"

        self._make_block(client, "Future Task", today_str, start, end)

        r    = client.get("/api/tasks/current")
        body = r.get_json()
        assert any(t["title"] == "Future Task" for t in body["upcoming"])

    def test_no_current_when_no_blocks(self, client):
        r = client.get("/api/tasks/current")
        assert r.get_json()["current"] is None


# ═══════════════════════════════════════════════════════════════════════════════
# NOTIFICATION UNIT TESTS
# ═══════════════════════════════════════════════════════════════════════════════

class TestNotifications:

    def setup_method(self):
        server._notified.clear()

    def test_fire_notification_no_plyer(self):
        with patch.object(server, "NOTIFY_AVAILABLE", False):
            assert server.fire_notification("T", "M") is False

    def test_fire_notification_with_plyer(self):
        mock_notify = MagicMock()
        with patch.object(server, "NOTIFY_AVAILABLE", True), \
             patch.object(server, "plyer_notify", mock_notify, create=True):
            result = server.fire_notification("Title", "Message")
            assert result is True

    def test_check_upcoming_fires_at_14min(self, today_str=None):
        today   = datetime.now().strftime("%Y-%m-%d")
        in_14   = (datetime.now() + timedelta(minutes=14)).strftime("%H:%M")
        data    = {"tasks": [
            {**server.make_task("Soon"), "date": today,
             "start_time": in_14, "end_time": "99:00"}
        ]}
        server.save_tasks(data)

        fired = []
        def _capture(*args, **kwargs):
            fired.append(kwargs or args)
            return True

        with patch.object(server, "fire_notification", side_effect=_capture):
            server.check_upcoming_notifications()

        assert len(fired) == 1

    def test_check_upcoming_no_fire_outside_window(self):
        today  = datetime.now().strftime("%Y-%m-%d")
        in_60  = (datetime.now() + timedelta(hours=1)).strftime("%H:%M")
        data   = {"tasks": [
            {**server.make_task("Far away"), "date": today,
             "start_time": in_60, "end_time": "99:00"}
        ]}
        server.save_tasks(data)

        fired = []
        with patch.object(server, "fire_notification",
                          side_effect=lambda t, m: fired.append(True) or True):
            server.check_upcoming_notifications()

        assert len(fired) == 0

    def test_check_upcoming_deduplication(self):
        today  = datetime.now().strftime("%Y-%m-%d")
        in_10  = (datetime.now() + timedelta(minutes=10)).strftime("%H:%M")
        task   = {**server.make_task("Dedupe task"), "date": today,
                  "start_time": in_10, "end_time": "99:00"}
        server.save_tasks({"tasks": [task]})

        fired = []
        def _capture(*args, **kwargs):
            fired.append(kwargs or args)
            return True

        with patch.object(server, "fire_notification", side_effect=_capture):
            server.check_upcoming_notifications()
            server.check_upcoming_notifications()   # second call should not fire

        assert len(fired) == 1

    def test_notification_test_endpoint(self, client=None):
        # bootstrap a client if called standalone
        server.app.config["TESTING"] = True
        with server.app.test_client() as c:
            with patch.object(server, "fire_notification", return_value=True):
                r = c.post("/api/notifications/test")
                assert r.status_code == 200
                assert r.get_json()["sent"] is True


# ═══════════════════════════════════════════════════════════════════════════════
# PERSISTENCE STRESS TEST
# ═══════════════════════════════════════════════════════════════════════════════

class TestPersistence:

    def test_survives_multiple_writes(self):
        for i in range(20):
            data = {"tasks": [server.make_task(f"Task {i}")]}
            server.save_tasks(data)
        loaded = server.load_tasks()
        assert loaded["tasks"][0]["title"] == "Task 19"

    def test_subtasks_persist(self, client):
        root  = client.post("/api/tasks", json={"title": "Root"}).get_json()
        child = client.post("/api/tasks", json={
            "title": "Child", "parent_id": root["id"]
        }).get_json()
        grand = client.post("/api/tasks", json={
            "title": "Grand", "parent_id": child["id"]
        }).get_json()

        # reload from disk
        loaded = server.load_tasks()
        found  = server.find_task_by_id(loaded["tasks"], grand["id"])
        assert found is not None
        assert found["title"] == "Grand"
