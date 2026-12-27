"""Black-box tests for the to-do app HTTP API.

Each test starts the real server from app.make_server on a free port with a
fresh SQLite file in a temp directory, and talks to it over HTTP.
"""

import errno
import http.client
import json
import os
import random
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import app  # noqa: E402


def _bind_server(db_path):
    """Start make_server on a free port.

    Port 0 (OS-chosen) is tried first. Some sandboxes forbid binding port 0
    (EACCES), so fall back to scanning explicit high ports from a random start.
    """
    try:
        return app.make_server(db_path, host="127.0.0.1", port=0)
    except PermissionError:
        pass
    start = random.randint(20000, 50000)
    last_err = None
    for offset in range(200):
        try:
            return app.make_server(db_path, host="127.0.0.1", port=start + offset)
        except OSError as e:
            if e.errno not in (errno.EADDRINUSE, errno.EACCES):
                raise
            last_err = e
    raise RuntimeError(f"could not bind a test port: {last_err}")


class ServerHarness:
    """Runs one make_server instance in a background thread."""

    def __init__(self, db_path):
        self.server = _bind_server(db_path)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, body=None, raw_body=None, headers=None):
        """Send a request. `body` is JSON-encoded; `raw_body` is sent as-is.

        Returns (status, headers dict with lower-case keys, body bytes).
        """
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hdrs = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        elif raw_body is not None:
            data = raw_body if isinstance(raw_body, bytes) else raw_body.encode("utf-8")
            hdrs.setdefault("Content-Type", "application/json")
        try:
            conn.request(method, path, body=data, headers=hdrs)
            resp = conn.getresponse()
            payload = resp.read()
            return resp.status, {k.lower(): v for k, v in resp.getheaders()}, payload
        finally:
            conn.close()


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "todo.db")
        self.srv = ServerHarness(self.db_path)

    def tearDown(self):
        self.srv.stop()
        self.tmp.cleanup()

    # helpers -------------------------------------------------------------

    def call(self, method, path, **kw):
        return self.srv.request(method, path, **kw)

    def json_call(self, method, path, **kw):
        status, headers, payload = self.call(method, path, **kw)
        data = json.loads(payload.decode("utf-8")) if payload else None
        return status, headers, data

    def create(self, title):
        status, _, data = self.json_call("POST", "/api/tasks", body={"title": title})
        self.assertEqual(status, 201, data)
        return data

    def list_tasks(self):
        status, _, data = self.json_call("GET", "/api/tasks")
        self.assertEqual(status, 200)
        return data

    def assertError(self, status, data, expected_status):
        self.assertEqual(status, expected_status, data)
        self.assertIsInstance(data, dict, "error response must be a JSON object")
        self.assertIn("error", data)
        self.assertIsInstance(data["error"], str)

    def assertTaskShape(self, task):
        self.assertEqual(set(task), {"id", "title", "done", "created_at"})
        self.assertIsInstance(task["id"], int)
        self.assertNotIsInstance(task["id"], bool)
        self.assertIsInstance(task["title"], str)
        self.assertIsInstance(task["done"], bool)
        self.assertIsInstance(task["created_at"], str)
        self.assertTrue(task["created_at"])


class ListTests(ApiTestCase):
    def test_empty_list(self):
        status, headers, data = self.json_call("GET", "/api/tasks")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers.get("content-type", ""))
        self.assertEqual(data, [])

    def test_list_ordered_by_id_ascending(self):
        ids = [self.create(t)["id"] for t in ("one", "two", "three")]
        listed = self.list_tasks()
        self.assertEqual([t["id"] for t in listed], sorted(ids))
        self.assertEqual([t["title"] for t in listed], ["one", "two", "three"])
        for t in listed:
            self.assertTaskShape(t)


class CreateTests(ApiTestCase):
    def test_create_returns_201_and_task(self):
        status, headers, task = self.json_call("POST", "/api/tasks", body={"title": "Buy milk"})
        self.assertEqual(status, 201)
        self.assertIn("application/json", headers.get("content-type", ""))
        self.assertTaskShape(task)
        self.assertEqual(task["title"], "Buy milk")
        self.assertIs(task["done"], False)
        self.assertEqual(self.list_tasks(), [task])

    def test_create_strips_title(self):
        task = self.create("   padded title \t\n")
        self.assertEqual(task["title"], "padded title")

    def test_ids_are_distinct(self):
        a = self.create("a")
        b = self.create("b")
        self.assertNotEqual(a["id"], b["id"])

    def test_blank_title_400(self):
        for title in ("", "   ", "\t\n"):
            with self.subTest(title=title):
                status, _, data = self.json_call("POST", "/api/tasks", body={"title": title})
                self.assertError(status, data, 400)
        self.assertEqual(self.list_tasks(), [])

    def test_missing_title_400(self):
        status, _, data = self.json_call("POST", "/api/tasks", body={})
        self.assertError(status, data, 400)

    def test_non_string_title_400(self):
        for title in (None, 123, True, ["x"], {"t": "x"}):
            with self.subTest(title=title):
                status, _, data = self.json_call("POST", "/api/tasks", body={"title": title})
                self.assertError(status, data, 400)
        self.assertEqual(self.list_tasks(), [])

    def test_body_not_an_object_400(self):
        for body in (["title"], "title", 5, None):
            with self.subTest(body=body):
                status, _, data = self.json_call(
                    "POST", "/api/tasks", raw_body=json.dumps(body)
                )
                self.assertError(status, data, 400)

    def test_invalid_json_400(self):
        for raw in ("{not json", "", "{\"title\": "):
            with self.subTest(raw=raw):
                status, _, data = self.json_call("POST", "/api/tasks", raw_body=raw)
                self.assertError(status, data, 400)
        self.assertEqual(self.list_tasks(), [])

    def test_html_title_stored_verbatim(self):
        title = '<script>alert("x")</script> & <b>bold</b> \'q\''
        task = self.create(title)
        self.assertEqual(task["title"], title)
        self.assertEqual(self.list_tasks()[0]["title"], title)

    def test_unicode_title_round_trips(self):
        title = "Café ☕ 日本語 🚀"
        task = self.create(title)
        self.assertEqual(task["title"], title)
        self.assertEqual(self.list_tasks()[0]["title"], title)

    def test_sql_like_title_is_just_text(self):
        title = "x'); DROP TABLE tasks; --"
        self.create(title)
        self.create("after")
        self.assertEqual([t["title"] for t in self.list_tasks()], [title, "after"])


class UpdateTests(ApiTestCase):
    def test_toggle_done_and_back(self):
        task = self.create("toggle me")
        status, _, updated = self.json_call(
            "PATCH", f"/api/tasks/{task['id']}", body={"done": True}
        )
        self.assertEqual(status, 200)
        self.assertTaskShape(updated)
        self.assertIs(updated["done"], True)
        self.assertEqual(updated["id"], task["id"])
        self.assertEqual(updated["title"], task["title"])
        self.assertIs(self.list_tasks()[0]["done"], True)

        status, _, updated = self.json_call(
            "PATCH", f"/api/tasks/{task['id']}", body={"done": False}
        )
        self.assertEqual(status, 200)
        self.assertIs(updated["done"], False)
        self.assertIs(self.list_tasks()[0]["done"], False)

    def test_patch_only_affects_target(self):
        a = self.create("a")
        b = self.create("b")
        self.json_call("PATCH", f"/api/tasks/{b['id']}", body={"done": True})
        done = {t["id"]: t["done"] for t in self.list_tasks()}
        self.assertEqual(done, {a["id"]: False, b["id"]: True})

    def test_patch_non_bool_done_400(self):
        task = self.create("x")
        for done in (1, 0, "true", None, [], {}):
            with self.subTest(done=done):
                status, _, data = self.json_call(
                    "PATCH", f"/api/tasks/{task['id']}", body={"done": done}
                )
                self.assertError(status, data, 400)
        self.assertIs(self.list_tasks()[0]["done"], False)

    def test_patch_missing_done_400(self):
        task = self.create("x")
        status, _, data = self.json_call("PATCH", f"/api/tasks/{task['id']}", body={})
        self.assertError(status, data, 400)

    def test_patch_invalid_json_400(self):
        task = self.create("x")
        status, _, data = self.json_call(
            "PATCH", f"/api/tasks/{task['id']}", raw_body="{bad"
        )
        self.assertError(status, data, 400)

    def test_patch_unknown_id_404(self):
        status, _, data = self.json_call("PATCH", "/api/tasks/9999", body={"done": True})
        self.assertError(status, data, 404)


class DeleteTests(ApiTestCase):
    def test_delete_204_and_removed(self):
        keep = self.create("keep")
        gone = self.create("gone")
        status, _, payload = self.call("DELETE", f"/api/tasks/{gone['id']}")
        self.assertEqual(status, 204)
        self.assertEqual(payload, b"")
        self.assertEqual(self.list_tasks(), [keep])

    def test_delete_unknown_id_404(self):
        status, _, data = self.json_call("DELETE", "/api/tasks/9999")
        self.assertError(status, data, 404)

    def test_delete_twice_second_is_404(self):
        task = self.create("x")
        status, _, _ = self.call("DELETE", f"/api/tasks/{task['id']}")
        self.assertEqual(status, 204)
        status, _, data = self.json_call("DELETE", f"/api/tasks/{task['id']}")
        self.assertError(status, data, 404)

    def test_patch_after_delete_404(self):
        task = self.create("x")
        self.call("DELETE", f"/api/tasks/{task['id']}")
        status, _, data = self.json_call(
            "PATCH", f"/api/tasks/{task['id']}", body={"done": True}
        )
        self.assertError(status, data, 404)


class StaticAndRoutingTests(ApiTestCase):
    def test_index_returns_html(self):
        status, headers, payload = self.call("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("text/html", headers.get("content-type", ""))
        self.assertIn(b"<html", payload.lower())

    def test_static_files_served(self):
        for name, ctype in (
            ("app.js", "javascript"),
            ("style.css", "text/css"),
            ("index.html", "text/html"),
        ):
            with self.subTest(name=name):
                status, headers, payload = self.call("GET", f"/static/{name}")
                self.assertEqual(status, 200)
                self.assertIn(ctype, headers.get("content-type", ""))
                self.assertTrue(payload)

    def test_missing_static_file_404(self):
        status, _, _ = self.call("GET", "/static/does-not-exist.js")
        self.assertEqual(status, 404)

    def test_static_path_traversal_blocked(self):
        with open(os.path.join(ROOT, "app.py"), "rb") as f:
            app_source = f.read()
        for path in (
            "/static/../app.py",
            "/static/%2e%2e/app.py",
            "/static/..%2fapp.py",
            "/static/%2e%2e%2fapp.py",
            "/static//etc/passwd",
            "/static/../../../../etc/passwd",
        ):
            with self.subTest(path=path):
                status, _, payload = self.call("GET", path)
                self.assertNotEqual(status, 200, f"{path} was served")
                self.assertNotIn(b"make_server", payload)
                self.assertNotEqual(payload, app_source)
                self.assertNotIn(b"root:", payload)

    def test_unknown_routes_404(self):
        for method, path in (
            ("GET", "/nope"),
            ("GET", "/api/nope"),
            ("GET", "/api/tasks/abc"),
            ("PATCH", "/api/tasks/abc"),
            ("DELETE", "/api/tasks/abc"),
            ("DELETE", "/api/tasks"),
        ):
            with self.subTest(method=method, path=path):
                body = {"done": True} if method == "PATCH" else None
                status, _, _ = self.call(method, path, body=body)
                self.assertEqual(status, 404)


class PersistenceTests(unittest.TestCase):
    def test_tasks_survive_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "todo.db")

            first = ServerHarness(db_path)
            try:
                status, _, payload = first.request("POST", "/api/tasks", body={"title": "persist me"})
                self.assertEqual(status, 201)
                kept = json.loads(payload)
                status, _, payload = first.request("POST", "/api/tasks", body={"title": "delete me"})
                dropped = json.loads(payload)
                first.request("PATCH", f"/api/tasks/{kept['id']}", body={"done": True})
                first.request("DELETE", f"/api/tasks/{dropped['id']}")
            finally:
                first.stop()

            self.assertTrue(os.path.exists(db_path), "DB file was not created at TODO path")

            second = ServerHarness(db_path)
            try:
                status, _, payload = second.request("GET", "/api/tasks")
                self.assertEqual(status, 200)
                tasks = json.loads(payload)
                self.assertEqual(len(tasks), 1)
                self.assertEqual(tasks[0]["id"], kept["id"])
                self.assertEqual(tasks[0]["title"], "persist me")
                self.assertIs(tasks[0]["done"], True)
                self.assertEqual(tasks[0]["created_at"], kept["created_at"])

                # New tasks after restart must not reuse the surviving id.
                status, _, payload = second.request("POST", "/api/tasks", body={"title": "new"})
                self.assertEqual(status, 201)
                self.assertNotEqual(json.loads(payload)["id"], kept["id"])
            finally:
                second.stop()

    def test_separate_db_files_are_isolated(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = ServerHarness(os.path.join(tmp, "a.db"))
            b = ServerHarness(os.path.join(tmp, "b.db"))
            try:
                a.request("POST", "/api/tasks", body={"title": "only in a"})
                status, _, payload = b.request("GET", "/api/tasks")
                self.assertEqual(json.loads(payload), [])
            finally:
                a.stop()
                b.stop()


if __name__ == "__main__":
    unittest.main()
