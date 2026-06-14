# TaskManager

A lightweight local task manager that runs as a Flask server on your machine.
Schedule tasks with time blocks, track them through the day, and get Windows toast notifications 15 minutes before each task starts.

---

## Requirements

- Python 3.10+
- Windows (toast notifications use `plyer`; the server works on any OS but notifications are Windows-only)

---

## Setup

**1. Clone the repo**

```bash
git clone <repo-url>
cd task-manager
```

**2. Install dependencies**

Either run the provided script (double-click or from a terminal):

```bat
install.bat
```

Or manually:

```bash
pip install -r requirements.txt
```

---

## Running the server

Double-click `start.bat` — it starts the server and opens the browser automatically.

Or from a terminal:

```bash
python server.py
```

Then open [http://127.0.0.1:5000](http://127.0.0.1:5000).

---

## Running tests

```bat
run_tests.bat
```

Or directly:

```bash
pytest test_server.py -v --tb=short
```

---

## Auto-launch on Windows login (optional)

1. Press `Win + R`, type `shell:startup`, press Enter
2. Copy `start.bat` (or a shortcut to it) into that folder

TaskManager will now start automatically when you log in.

---

## Project structure

```
task-manager/
├── server.py           # Flask app + scheduler + notification engine
├── test_server.py      # pytest suite
├── requirements.txt    # Python dependencies
├── install.bat         # One-time dependency install
├── start.bat           # Launch server + open browser
├── run_tests.bat       # Run pytest
└── templates/
    └── index.html      # Frontend UI
```

> `tasks.json` is created automatically on first use and is gitignored — it stays local to your machine.

---

## API reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/tasks` | Full task tree |
| GET | `/api/tasks/today` | Tasks scheduled for today |
| GET | `/api/tasks/current` | Current + upcoming tasks |
| POST | `/api/tasks` | Create a task or subtask |
| PUT | `/api/tasks/<id>` | Update a task |
| DELETE | `/api/tasks/<id>` | Delete a task and its subtasks |
| POST | `/api/tasks/<id>/complete` | Toggle task completion |
| POST | `/api/notifications/test` | Fire a test toast notification |

---

## Task statuses

`pending` → `in_progress` → `done` / `blocked`
