import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.port = free_port()
        cls.proc = subprocess.Popen([sys.executable, os.path.join(ROOT, "app", "server.py"), "--port", str(cls.port), "--db", os.path.join(cls.tmp, "t.db")])
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{cls.port}/api/health", timeout=1)
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.terminate()
        cls.proc.wait()

    def call(self, method, path, body=None, cookie=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"Cookie": cookie} if cookie else {})})
        try:
            r = urllib.request.urlopen(req, timeout=5)
        except urllib.error.HTTPError as e:
            r = e
        raw = r.read()
        return r.status, (json.loads(raw) if raw and "json" in (r.headers.get("Content-Type") or "") else raw), r.headers

    def login(self, name):
        self.call("POST", "/api/register", {"username": name, "password": "password123"})
        s, b, h = self.call("POST", "/api/login", {"username": name, "password": "password123"})
        self.assertEqual(s, 200)
        return h["Set-Cookie"].split(";")[0]


class TestAuth(Base):
    def test_health(self):
        self.assertEqual(self.call("GET", "/api/health")[:2], (200, {"status": "ok"}))

    def test_register_validation(self):
        s, b, _ = self.call("POST", "/api/register", {"username": "ab", "password": "x"})
        self.assertEqual((s, b), (400, {"error": "validation_failed", "fields": {"username": "too_short", "password": "too_short"}}))

    def test_register_and_conflict(self):
        self.assertEqual(self.call("POST", "/api/register", {"username": "tester1", "password": "password123"})[0], 201)
        self.assertEqual(self.call("POST", "/api/register", {"username": "tester1", "password": "password123"})[:2], (409, {"error": "conflict", "fields": {"username": "taken"}}))

    def test_login_wrong_password(self):
        self.call("POST", "/api/register", {"username": "tester2", "password": "password123"})
        self.assertEqual(self.call("POST", "/api/login", {"username": "tester2", "password": "nope-nope"})[:2], (401, {"error": "invalid_credentials"}))

    def test_me_needs_login(self):
        self.assertEqual(self.call("GET", "/api/me")[:2], (401, {"error": "unauthorized"}))
        c = self.login("tester3")
        self.assertEqual(self.call("GET", "/api/me", cookie=c)[1]["username"], "tester3")

    def test_logout(self):
        c = self.login("tester4")
        self.assertEqual(self.call("POST", "/api/logout", cookie=c)[0], 204)
        self.assertEqual(self.call("GET", "/api/me", cookie=c)[0], 401)

    def test_unknown_path(self):
        self.assertEqual(self.call("GET", "/api/nothing")[:2], (404, {"error": "not_found"}))


class TestResources(Base):
    def test_create_and_get(self):
        c = self.login("owner1")
        s, b, _ = self.call("POST", "/api/@PS@", {"name": "One"}, c)
        self.assertEqual(s, 201)
        self.assertEqual(self.call("GET", f"/api/@PS@/{b['id']}", cookie=c)[1]["name"], "One")

    def test_validation(self):
        c = self.login("owner2")
        self.assertEqual(self.call("POST", "/api/@PS@", {"name": ""}, c)[:2], (400, {"error": "validation_failed", "fields": {"name": "required"}}))

    def test_forbidden_for_other_user(self):
        a, b = self.login("owner3"), self.login("owner4")
        pid = self.call("POST", "/api/@PS@", {"name": "Mine"}, a)[1]["id"]
        self.assertEqual(self.call("GET", f"/api/@PS@/{pid}", cookie=b)[:2], (403, {"error": "forbidden"}))
        self.assertEqual(self.call("GET", "/api/@PS@/99999", cookie=b)[0], 404)

    def test_children_and_filter(self):
        c = self.login("owner5")
        pid = self.call("POST", "/api/@PS@", {"name": "P"}, c)[1]["id"]
        self.call("POST", f"/api/@PS@/{pid}/@CS@", {"@TEXT@": "a", "@INT@": 5}, c)
        self.call("POST", f"/api/@PS@/{pid}/@CS@", {"@TEXT@": "b", "@ENUM@": "@E3@"}, c)
        s, b, _ = self.call("GET", f"/api/@CS@?@ENUM@=@E3@", cookie=c)
        self.assertEqual((s, b["total"], b["items"][0]["@TEXT@"]), (200, 1, "b"))
        self.assertEqual(self.call("GET", "/api/@CS@?@INT@_min=4", cookie=c)[1]["total"], 1)

    def test_pagination(self):
        c = self.login("owner6")
        for i in range(12):
            self.call("POST", "/api/@PS@", {"name": f"n{i}"}, c)
        b = self.call("GET", "/api/@PS@?per_page=5&page=3", cookie=c)[1]
        self.assertEqual((len(b["items"]), b["pages"], b["total"]), (2, 3, 12))
        self.assertEqual(self.call("GET", "/api/@PS@?page=0", cookie=c)[:2], (400, {"error": "validation_failed", "fields": {"page": "out_of_range"}}))

    def test_csv_export(self):
        c = self.login("owner7")
        pid = self.call("POST", "/api/@PS@", {"name": "P"}, c)[1]["id"]
        self.call("POST", f"/api/@PS@/{pid}/@CS@", {"@TEXT@": 'a, "quoted"'}, c)
        s, raw, h = self.call("GET", "/api/@CS@/export.csv", cookie=c)
        self.assertEqual(s, 200)
        self.assertTrue(raw.decode().startswith("id,@P@_id,@TEXT@,@ENUM@,@INT@,created_at"))
        self.assertIn('"a, ""quoted"""', raw.decode())

    def test_delete_cascade(self):
        c = self.login("owner8")
        pid = self.call("POST", "/api/@PS@", {"name": "P"}, c)[1]["id"]
        cid = self.call("POST", f"/api/@PS@/{pid}/@CS@", {"@TEXT@": "x"}, c)[1]["id"]
        self.assertEqual(self.call("DELETE", f"/api/@PS@/{pid}", cookie=c)[0], 204)
        self.assertEqual(self.call("GET", f"/api/@CS@/{cid}", cookie=c)[0], 404)

    def test_admin_forbidden_for_user(self):
        c = self.login("owner9")
        self.assertEqual(self.call("GET", "/api/admin/users", cookie=c)[:2], (403, {"error": "forbidden"}))


if __name__ == "__main__":
    unittest.main()
