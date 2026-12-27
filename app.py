"""Small to-do web app: Python standard library only, tasks stored in SQLite.

Run with ``python3 app.py`` and open http://127.0.0.1:8000/.
Environment: HOST (default 127.0.0.1), PORT (default 8000), TODO_DB (default ./todo.db).
"""

import json
import mimetypes
import os
import random
import re
import sqlite3
import threading
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
MAX_BODY_BYTES = 64 * 1024
TASK_PATH = re.compile(r"^/api/tasks/(\d+)$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT    NOT NULL,
    done       INTEGER NOT NULL DEFAULT 0 CHECK (done IN (0, 1)),
    created_at TEXT    NOT NULL
)
"""


class BadRequest(Exception):
    """Client sent something the API cannot accept (-> 400)."""


class TaskStore:
    """Data access for tasks. One connection, serialised with a lock."""

    def __init__(self, db_path):
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock, self._conn:
            self._conn.execute(SCHEMA)

    @staticmethod
    def _to_dict(row):
        return {
            "id": row["id"],
            "title": row["title"],
            "done": bool(row["done"]),
            "created_at": row["created_at"],
        }

    def _get(self, task_id):
        row = self._conn.execute(
            "SELECT id, title, done, created_at FROM tasks WHERE id = ?", (task_id,)
        ).fetchone()
        return self._to_dict(row) if row else None

    def list(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, done, created_at FROM tasks ORDER BY id ASC"
            ).fetchall()
        return [self._to_dict(r) for r in rows]

    def add(self, title):
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO tasks (title, done, created_at) VALUES (?, 0, ?)",
                (title, created_at),
            )
            return self._get(cur.lastrowid)

    def set_done(self, task_id, done):
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE tasks SET done = ? WHERE id = ?", (1 if done else 0, task_id)
            )
            if cur.rowcount == 0:
                return None
            return self._get(task_id)

    def delete(self, task_id):
        with self._lock, self._conn:
            cur = self._conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
            return cur.rowcount > 0

    def close(self):
        with self._lock:
            self._conn.close()


class TodoHandler(BaseHTTPRequestHandler):
    server_version = "TodoApp/1.0"

    @property
    def store(self):
        return self.server.store

    # ---- response helpers -------------------------------------------------

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, status, message):
        self._send_json(status, {"error": message})

    def _send_no_content(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def _read_json(self):
        length_header = self.headers.get("Content-Length")
        try:
            length = int(length_header) if length_header is not None else 0
        except ValueError:
            raise BadRequest("invalid Content-Length")
        if length < 0:
            raise BadRequest("invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise BadRequest("request body too large")
        raw = self.rfile.read(length) if length else b""
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise BadRequest("request body must be valid JSON")

    def _path(self):
        return urlsplit(self.path).path

    # ---- routing ----------------------------------------------------------

    def do_GET(self):
        path = self._path()
        if path in ("/", "/index.html"):
            self._serve_static("index.html")
        elif path.startswith("/static/"):
            self._serve_static(unquote(path[len("/static/"):]))
        elif path == "/api/tasks":
            self._send_json(HTTPStatus.OK, self.store.list())
        else:
            self._send_error(HTTPStatus.NOT_FOUND, "not found")

    def do_POST(self):
        if self._path() != "/api/tasks":
            self._send_error(HTTPStatus.NOT_FOUND, "not found")
            return
        try:
            data = self._read_json()
            if not isinstance(data, dict):
                raise BadRequest("request body must be a JSON object")
            title = data.get("title")
            if not isinstance(title, str) or not title.strip():
                raise BadRequest("title must be a non-empty string")
        except BadRequest as exc:
            self._send_error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        self._send_json(HTTPStatus.CREATED, self.store.add(title.strip()))

    def do_PATCH(self):
        match = TASK_PATH.match(self._path())
        if not match:
            self._send_error(HTTPStatus.NOT_FOUND, "not found")
            return
        try:
            data = self._read_json()
            if not isinstance(data, dict):
                raise BadRequest("request body must be a JSON object")
            done = data.get("done")
            if not isinstance(done, bool):
                raise BadRequest("done must be true or false")
        except BadRequest as exc:
            self._send_error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        task = self.store.set_done(int(match.group(1)), done)
        if task is None:
            self._send_error(HTTPStatus.NOT_FOUND, "task not found")
        else:
            self._send_json(HTTPStatus.OK, task)

    def do_DELETE(self):
        match = TASK_PATH.match(self._path())
        if not match:
            self._send_error(HTTPStatus.NOT_FOUND, "not found")
            return
        if self.store.delete(int(match.group(1))):
            self._send_no_content()
        else:
            self._send_error(HTTPStatus.NOT_FOUND, "task not found")

    # ---- static files -----------------------------------------------------

    def _serve_static(self, rel_path):
        root = os.path.realpath(STATIC_DIR)
        full = os.path.realpath(os.path.join(root, rel_path))
        if os.path.commonpath([root, full]) != root or not os.path.isfile(full):
            self._send_error(HTTPStatus.NOT_FOUND, "not found")
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "text/javascript"):
            ctype += "; charset=utf-8"
        with open(full, "rb") as fh:
            body = fh.read()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class TodoServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, db_path):
        self.store = TaskStore(db_path)
        try:
            super().__init__(address, TodoHandler)
        except Exception:
            self.store.close()
            raise

    def server_close(self):
        super().server_close()
        self.store.close()


def make_server(db_path, host="127.0.0.1", port=0):
    """Create a TodoServer bound to (host, port); port 0 picks a free port.

    Call ``serve_forever()`` to run it, then ``shutdown()`` and ``server_close()``.
    The bound port is ``server.server_address[1]``.
    """
    if port != 0:
        return TodoServer((host, port), db_path)
    try:
        return TodoServer((host, 0), db_path)
    except PermissionError:
        # Some sandboxes refuse binding to port 0; pick a free high port ourselves.
        pass
    rng = random.SystemRandom()
    last_error = None
    for _ in range(50):
        try:
            return TodoServer((host, rng.randint(20000, 60000)), db_path)
        except OSError as exc:
            last_error = exc
    raise last_error


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    db_path = os.environ.get("TODO_DB", os.path.join(os.getcwd(), "todo.db"))
    server = make_server(db_path, host, port)
    print(f"To-do app on http://{host}:{server.server_address[1]}/ (db: {db_path})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
