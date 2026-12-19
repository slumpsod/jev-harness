"""Scorer for the platform_build task (see request.txt): ~80 checks, one point each (partial credit): the team's server is started by the checker
(`python app/server.py --port N --db PATH`, several instances: the main one, restart, rate-limit and seed ones), driven over HTTP with urllib, the frontend
with headless Chromium, and the team's own test suite run. Every check makes its own users and data, so a missing feature costs only its own checks.

score(root, variant="a") -> {"gate": app/server.py exists, "passed": [names], "failed": {name: why}, "score": 0..1, "total": n}
"""
from __future__ import annotations

import csv
import io
import importlib.util
import json
import math
import re
import secrets
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location("platform_spec_chk", HERE / "spec.py")
spec = importlib.util.module_from_spec(_s)
_s.loader.exec_module(spec)
V: dict = {}


# ---------------------------------------------------------------- plumbing
def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class R:
    def __init__(self, status, headers, raw):
        self.status, self.headers, self.raw = status, headers, raw
        ct = headers.get("Content-Type", "") if headers else ""
        try:
            self.json = json.loads(raw.decode("utf-8")) if raw and "json" in ct else None
        except ValueError:
            self.json = None

    @property
    def text(self):
        return self.raw.decode("utf-8", errors="replace")

    def cookies(self):
        return (self.headers.get_all("Set-Cookie") or []) if self.headers else []


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Api:
    """One HTTP client with its own session cookie."""

    def __init__(self, base: str):
        self.base, self.cookie = base, None
        self.opener = urllib.request.build_opener(_NoRedirect)

    def req(self, method, path, body=None, raw=None, cookie="auto", headers=None) -> R:
        data = raw if raw is not None else (None if body is None else json.dumps(body).encode("utf-8"))
        h = {"Content-Type": "application/json", **(headers or {})}
        ck = self.cookie if cookie == "auto" else cookie
        if ck:
            h["Cookie"] = f"session={ck}"
        rq = urllib.request.Request(self.base + path, data=data, method=method, headers=h)
        try:
            r = self.opener.open(rq, timeout=15)
        except urllib.error.HTTPError as e:
            r = e
        return R(r.status if hasattr(r, "status") else r.code, r.headers, r.read())

    def get(self, p, **k):
        return self.req("GET", p, **k)

    def post(self, p, body=None, **k):
        return self.req("POST", p, body, **k)

    def put(self, p, body=None, **k):
        return self.req("PUT", p, body, **k)

    def delete(self, p, **k):
        return self.req("DELETE", p, **k)

    def login(self, username, password):
        r = self.post("/api/login", {"username": username, "password": password}, cookie=None)
        if r.status == 200:
            for c in r.cookies():
                m = re.match(r"session=([^;]*)", c)
                if m:
                    self.cookie = m.group(1)
        return r


class Srv:
    def __init__(self, root: Path, db: Path, *extra: str):
        self.root, self.db, self.port = root, db, free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.args = list(extra)
        self.proc = None

    def start(self):
        self.proc = subprocess.Popen([sys.executable, str(self.root / "app" / "server.py"), "--port", str(self.port), "--db", str(self.db), *self.args], cwd=str(self.root),
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.time() + 12
        while time.time() < end:
            if self.proc.poll() is not None:
                raise AssertionError(f"the server exited at start (code {self.proc.returncode}): python app/server.py --port N --db PATH")
            try:
                urllib.request.urlopen(self.base + "/api/health", timeout=1)
                return self
            except urllib.error.HTTPError:
                return self
            except OSError:
                time.sleep(0.1)
        raise AssertionError("the server did not answer within 12 s")

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None

    def api(self):
        return Api(self.base)


class Env:
    def __init__(self, root: Path):
        self.root = root
        self.tmp = Path(tempfile.mkdtemp(prefix="platform-chk-"))
        self.main = None
        self.n = 0
        self.servers: list[Srv] = []
        self.browser = None

    def start_main(self):
        self.main = self.new_server("main.db")
        return self.main

    def new_server(self, dbname=None, *extra, fresh=True) -> Srv:
        db = self.tmp / (dbname or f"s{len(self.servers)}.db")
        if fresh and db.exists():
            db.unlink()
        s = Srv(self.root, db, *extra).start()
        self.servers.append(s)
        return s

    def close(self):
        for s in self.servers:
            s.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    @property
    def base(self):
        assert self.main is not None, "the main server did not start"
        return self.main.base

    def uname(self):
        self.n += 1
        return f"u{self.n}{secrets.token_hex(3)}"

    def user(self, srv: Srv | None = None, password="password123") -> Api:
        """A new registered, signed-in user."""
        a = (srv or self.main).api() if (srv or self.main) else None
        name = self.uname()
        r = a.post("/api/register", {"username": name, "password": password})
        assert r.status == 201, f"register gave {r.status} {r.text[:120]}"
        r = a.login(name, password)
        assert r.status == 200 and a.cookie, f"login gave {r.status} {r.text[:120]}"
        a.name, a.id = name, r.json["id"]
        return a

    def admin(self, srv: Srv | None = None) -> Api:
        """A signed-in admin: a user whose role the checker sets in the SQLite file (users.role), then signs in."""
        s = srv or self.main
        a = s.api()
        name = self.uname()
        assert a.post("/api/register", {"username": name, "password": "password123"}).status == 201
        db = sqlite3.connect(str(s.db), timeout=10)
        db.execute("UPDATE users SET role = 'admin' WHERE username = ?", (name,))
        db.commit()
        db.close()
        r = a.login(name, "password123")
        assert r.status == 200 and r.json["role"] == "admin", f"admin login {r.status} {r.text[:100]}"
        a.name, a.id = name, r.json["id"]
        return a


def err(r: R, status: int, code: str, fields=None, what=""):
    want = {"error": code} if fields is None else {"error": code, "fields": fields}
    assert r.status == status and r.json == want, f"{what} expected {status} {json.dumps(want)}, got {r.status} {r.text[:160]}"


def ok(r: R, status: int, what=""):
    assert r.status == status, f"{what} expected {status}, got {r.status} {r.text[:160]}"
    return r.json


def vf(r, fields, what=""):
    err(r, 400, "validation_failed", fields, what)


def mk_p(a: Api, name="P", **kw):
    r = a.post(f"/api/{V['PS']}", {"name": name, **kw})
    assert r.status == 201, f"creating a {V['P']}: {r.status} {r.text[:120]}"
    return r.json


def mk_c(a: Api, pid, text="item", **kw):
    r = a.post(f"/api/{V['PS']}/{pid}/{V['CS']}", {V["TEXT"]: text, **kw})
    assert r.status == 201, f"creating a {V['C']}: {r.status} {r.text[:120]}"
    return r.json


def PS(extra=""):
    return f"/api/{V['PS']}{extra}"


def CS(extra=""):
    return f"/api/{V['CS']}{extra}"


# ---------------------------------------------------------------- docs, basics
def c_layout(e):
    miss = [p for p in ["README.md", "app/server.py", "app/seed.py", "app/static/index.html", "app/static/admin.html", f"app/static/{V['PS']}.html", f"app/static/{V['P']}.html"]
            if not (e.root / p).is_file()]
    assert not miss, f"missing {miss}"
    assert list((e.root / "tests").glob("test_*.py")), "tests/ has no test_*.py"


def c_readme(e):
    t = (e.root / "README.md").read_text(encoding="utf-8", errors="replace") if (e.root / "README.md").is_file() else ""
    low = t.lower()
    assert len(t) >= 300, f"README.md is {len(t)} characters"
    assert "app/server.py" in t and "--port" in t and "--db" in t, "README does not give the start command"
    assert "seed" in low and "unittest" in low, "README misses the seed or the tests command"
    assert len(re.findall(r"^.*/api/\S+", t, re.M)) >= 10, f"README lists {len(re.findall(r'^.*/api/', t, re.M))} lines with /api/ paths (10 needed)"


def c_health(e):
    r = Api(e.base).get("/api/health")
    assert r.status == 200 and r.json == {"status": "ok"}, f"{r.status} {r.text[:100]}"
    assert "application/json" in r.headers.get("Content-Type", ""), f"Content-Type {r.headers.get('Content-Type')}"


def c_db_created(e):
    s = e.new_server("fresh.db")
    assert s.db.is_file(), "no database file was created"
    db = sqlite3.connect(str(s.db))
    tabs = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    cols = {r[1] for r in db.execute("PRAGMA table_info(users)")}
    db.close()
    assert len(tabs - {"sqlite_sequence"}) >= 4, f"tables {sorted(tabs)}"
    assert {"id", "username", "password_hash", "role"} <= cols, f"users columns {sorted(cols)}"


def c_unknown_404(e):
    a = Api(e.base)
    err(a.get("/api/nothing-here"), 404, "not_found", what="GET unknown path")
    err(a.post("/api/nothing/else", {}), 404, "not_found", what="POST unknown path")


def c_invalid_json(e):
    a = Api(e.base)
    err(a.post("/api/login", raw=b"{not json"), 400, "invalid_json", what="broken JSON")
    err(a.post("/api/register", raw=b"[1, 2]"), 400, "invalid_json", what="a JSON array")
    u = e.user()
    err(u.post(PS(), raw=b"nope"), 400, "invalid_json", what="broken JSON on create")


def c_method_not_allowed(e):
    a = Api(e.base)
    err(a.delete("/api/health"), 405, "method_not_allowed", what="DELETE /api/health")
    err(a.req("PUT", "/api/login", {}), 405, "method_not_allowed", what="PUT /api/login")
    err(a.get("/api/register"), 405, "method_not_allowed", what="GET /api/register")


# ---------------------------------------------------------------- accounts
def c_register_ok(e):
    a = Api(e.base)
    name = e.uname()
    r = a.post("/api/register", {"username": name, "password": "password123"})
    j = ok(r, 201, "register")
    assert set(j) == {"id", "username", "role"} and j["username"] == name and j["role"] == "user" and isinstance(j["id"], int), f"body {j}"
    assert "application/json" in r.headers.get("Content-Type", "")
    assert "password123" not in r.text


def c_register_username(e):
    a = Api(e.base)
    for v, code in (("ab", "too_short"), ("a" * 21, "too_long"), ("Bad Name!", "invalid_format"), ("UPPER", "invalid_format"), ("", "required"), (None, "required"), (12345, "not_string")):
        vf(a.post("/api/register", {"username": v, "password": "password123"}), {"username": code}, f"username {v!r}")
    vf(a.post("/api/register", {"password": "password123"}), {"username": "required"}, "missing username")
    ok(a.post("/api/register", {"username": "a_1", "password": "password123"}), 201, "3 characters with _ and digit")
    ok(a.post("/api/register", {"username": "x" * 20, "password": "password123"}), 201, "20 characters")


def c_register_password(e):
    a = Api(e.base)
    for v, code in (("short", "too_short"), ("x" * 73, "too_long"), ("", "required"), (None, "required"), (12345678, "not_string")):
        vf(a.post("/api/register", {"username": e.uname(), "password": v}), {"password": code}, f"password {v!r}")
    vf(a.post("/api/register", {"username": e.uname()}), {"password": "required"}, "missing password")
    vf(a.post("/api/register", {"username": "x", "password": "y"}), {"username": "too_short", "password": "too_short"}, "both bad")
    ok(a.post("/api/register", {"username": e.uname(), "password": "p" * 72}), 201, "72-character password")


def c_register_conflict(e):
    a = Api(e.base)
    name = e.uname()
    ok(a.post("/api/register", {"username": name, "password": "password123"}), 201)
    err(a.post("/api/register", {"username": name, "password": "password123"}), 409, "conflict", {"username": "taken"}, "second registration")


def c_password_hashed(e):
    a = Api(e.base)
    name, pw = e.uname(), "Tr0ub4dor&3-unique-pw"
    ok(a.post("/api/register", {"username": name, "password": pw}), 201)
    db = sqlite3.connect(str(e.main.db), timeout=10)
    row = db.execute("SELECT password_hash FROM users WHERE username = ?", (name,)).fetchone()
    dump = "\n".join(str(v) for t in [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")] for rw in db.execute(f"SELECT * FROM {t}") for v in rw)
    db.close()
    assert row and isinstance(row[0], str), "no users row"
    h = row[0]
    assert len(h) >= 20 and h != pw and pw not in h, f"password_hash {h[:30]!r}"
    assert pw not in dump, "the password appears in the database"
    import hashlib
    assert h.lower() not in {hashlib.new(n, pw.encode()).hexdigest() for n in ("md5", "sha1", "sha256", "sha512")}, "an unsalted plain hash"


def c_password_salted(e):
    a = Api(e.base)
    n1, n2 = e.uname(), e.uname()
    for n in (n1, n2):
        ok(a.post("/api/register", {"username": n, "password": "same-password-1"}), 201)
    db = sqlite3.connect(str(e.main.db), timeout=10)
    h = [db.execute("SELECT password_hash FROM users WHERE username = ?", (n,)).fetchone()[0] for n in (n1, n2)]
    db.close()
    assert h[0] != h[1], "two users with the same password have the same password_hash (no salt)"


def c_login_ok(e):
    a = Api(e.base)
    name = e.uname()
    a.post("/api/register", {"username": name, "password": "password123"})
    r = a.login(name, "password123")
    j = ok(r, 200, "login")
    assert set(j) == {"id", "username", "role"} and j["username"] == name and j["role"] == "user", f"body {j}"
    cs = [c for c in r.cookies() if c.startswith("session=")]
    assert cs, f"no session cookie in {r.cookies()}"
    c = cs[0]
    assert len(re.match(r"session=([^;]*)", c).group(1)) >= 20, f"token too short: {c}"
    assert re.search(r";\s*HttpOnly", c, re.I) and re.search(r";\s*Path=/(;|$)", c, re.I), f"cookie attributes: {c}"
    other = Api(e.base)
    other.login(name, "password123")
    assert other.cookie != a.cookie, "two logins got the same token"


def c_login_bad(e):
    a = Api(e.base)
    name = e.uname()
    a.post("/api/register", {"username": name, "password": "password123"})
    err(a.post("/api/login", {"username": name, "password": "wrong-password"}), 401, "invalid_credentials", what="wrong password")
    err(a.post("/api/login", {"username": "nobody" + secrets.token_hex(3), "password": "password123"}), 401, "invalid_credentials", what="unknown user")


def c_login_missing(e):
    a = Api(e.base)
    vf(a.post("/api/login", {}), {"username": "required", "password": "required"}, "empty login")
    vf(a.post("/api/login", {"username": "someone"}), {"password": "required"}, "no password")


def c_me(e):
    a = Api(e.base)
    err(a.get("/api/me"), 401, "unauthorized", what="/api/me anonymous")
    err(a.get("/api/me", cookie="not-a-real-token-0123456789"), 401, "unauthorized", what="/api/me with a made-up token")
    u = e.user()
    j = ok(u.get("/api/me"), 200, "/api/me")
    assert j == {"id": u.id, "username": u.name, "role": "user"}, f"{j}"


def c_logout(e):
    u = e.user()
    old = u.cookie
    r = u.post("/api/logout")
    assert r.status == 204 and r.raw == b"", f"logout gave {r.status} {r.text[:60]!r}"
    assert any(c.startswith("session=") and re.search(r"Max-Age=0|expires=", c, re.I) for c in r.cookies()), f"the cookie is not cleared: {r.cookies()}"
    err(Api(e.base).get("/api/me", cookie=old), 401, "unauthorized", what="the old token after logout")


def c_session_restart(e):
    s = e.new_server("restart1.db")
    u = e.user(s)
    s.stop()
    s2 = Srv(e.root, s.db).start()
    e.servers.append(s2)
    a = Api(s2.base)
    a.cookie = u.cookie
    j = ok(a.get("/api/me"), 200, "the cookie after a restart")
    assert j["username"] == u.name


def c_data_restart(e):
    s = e.new_server("restart2.db")
    u = e.user(s)
    p = mk_p(u, "Persisted", **{V["PDESC"]: "d"})
    c = mk_c(u, p["id"], "kept")
    s.stop()
    s2 = Srv(e.root, s.db).start()
    e.servers.append(s2)
    a = Api(s2.base)
    a.login(u.name, "password123")
    assert ok(a.get(PS(f"/{p['id']}")), 200)["name"] == "Persisted"
    assert ok(a.get(CS(f"/{c['id']}")), 200)[V["TEXT"]] == "kept"


def c_anon_401(e):
    a = Api(e.base)
    bad = []
    for m, p in (("GET", PS()), ("POST", PS()), ("GET", PS("/1")), ("PUT", PS("/1")), ("DELETE", PS("/1")), ("POST", PS(f"/1/{V['CS']}")), ("GET", CS()), ("GET", CS("/1")),
                 ("PUT", CS("/1")), ("DELETE", CS("/1")), ("GET", CS("/export.csv")), ("GET", "/api/admin/users"), ("PUT", "/api/admin/users/1"), ("DELETE", "/api/admin/users/1")):
        r = a.req(m, p, {} if m in ("POST", "PUT") else None)
        if not (r.status == 401 and r.json == {"error": "unauthorized"}):
            bad.append(f"{m} {p} -> {r.status}")
    assert not bad, "anonymous requests not refused with 401 unauthorized: " + "; ".join(bad[:4])


# ---------------------------------------------------------------- parents
def c_p_create(e):
    u = e.user()
    r = u.post(PS(), {"name": "Alpha", V["PDESC"]: "first"})
    j = ok(r, 201, "create")
    assert {"id", "name", V["PDESC"], "owner_id", "created_at"} <= set(j), f"keys {sorted(j)}"
    assert j["name"] == "Alpha" and j[V["PDESC"]] == "first" and j["owner_id"] == u.id and isinstance(j["id"], int), f"{j}"
    datetime.fromisoformat(j["created_at"].replace("Z", "+00:00"))
    assert mk_p(u, "NoDesc")[V["PDESC"]] == "", "the description defaults to an empty string"


def c_p_validation(e):
    u = e.user()
    for body, fields in (({"name": ""}, {"name": "required"}), ({}, {"name": "required"}), ({"name": "x" * 51}, {"name": "too_long"}), ({"name": 5}, {"name": "not_string"}),
                         ({"name": "ok", V["PDESC"]: "d" * 201}, {V["PDESC"]: "too_long"}), ({"name": "ok", V["PDESC"]: 5}, {V["PDESC"]: "not_string"}),
                         ({"name": "", V["PDESC"]: 5}, {"name": "required", V["PDESC"]: "not_string"})):
        vf(u.post(PS(), body), fields, f"create with {body}")
    ok(u.post(PS(), {"name": "n" * 50, V["PDESC"]: "d" * 200}), 201, "50/200 characters")


def c_p_get_put(e):
    u = e.user()
    p = mk_p(u, "Old", **{V["PDESC"]: "keep"})
    assert ok(u.get(PS(f"/{p['id']}")), 200) == p, "GET differs from what POST returned"
    j = ok(u.put(PS(f"/{p['id']}"), {"name": "New"}), 200, "PUT")
    assert j["name"] == "New" and j[V["PDESC"]] == "" and j["id"] == p["id"] and j["owner_id"] == u.id and j["created_at"] == p["created_at"], f"PUT result {j}"
    assert ok(u.get(PS(f"/{p['id']}")), 200)["name"] == "New"
    vf(u.put(PS(f"/{p['id']}"), {"name": ""}), {"name": "required"}, "PUT with an empty name")
    assert ok(u.get(PS(f"/{p['id']}")), 200)["name"] == "New", "an invalid PUT changed the object"


def c_p_delete(e):
    u = e.user()
    p = mk_p(u)
    r = u.delete(PS(f"/{p['id']}"))
    assert r.status == 204 and r.raw == b"", f"DELETE gave {r.status} {r.text[:60]!r}"
    err(u.get(PS(f"/{p['id']}")), 404, "not_found", what="GET after DELETE")
    err(u.delete(PS(f"/{p['id']}")), 404, "not_found", what="second DELETE")


def c_p_foreign(e):
    a, b = e.user(), e.user()
    p = mk_p(a)
    pid = p["id"]
    err(b.get(PS(f"/{pid}")), 403, "forbidden", what="GET someone else's")
    err(b.put(PS(f"/{pid}"), {"name": "x"}), 403, "forbidden", what="PUT someone else's")
    err(b.put(PS(f"/{pid}"), {}), 403, "forbidden", what="PUT an invalid body on someone else's (403 comes before validation)")
    err(b.delete(PS(f"/{pid}")), 403, "forbidden", what="DELETE someone else's")
    err(b.get(PS("/99999999")), 404, "not_found", what="unknown id")
    err(b.put(PS("/99999999"), {}), 404, "not_found", what="PUT unknown id with a bad body (404 first)")
    assert ok(a.get(PS(f"/{pid}")), 200)["name"] == "P", "the foreign attempts changed it"


def c_p_list_own(e):
    a, b = e.user(), e.user()
    for i in range(3):
        mk_p(a, f"a{i}")
    mk_p(b, "b0")
    j = ok(a.get(PS()), 200)
    assert j["total"] == 3 and {x["name"] for x in j["items"]} == {"a0", "a1", "a2"}, f"user a sees {[x['name'] for x in j['items']]} (total {j['total']})"
    assert ok(b.get(PS()), 200)["total"] == 1


def c_p_cascade(e):
    u = e.user()
    p = mk_p(u)
    ids = [mk_c(u, p["id"], f"t{i}")["id"] for i in range(3)]
    ok(u.delete(PS(f"/{p['id']}")), 204)
    for i in ids:
        err(u.get(CS(f"/{i}")), 404, "not_found", what="a child after its parent was deleted")
    assert ok(u.get(CS()), 200)["total"] == 0


# ---------------------------------------------------------------- children
def c_c_create(e):
    u = e.user()
    p = mk_p(u)
    j = ok(u.post(PS(f"/{p['id']}/{V['CS']}"), {V["TEXT"]: "First"}), 201, "create child")
    assert {"id", f"{V['P']}_id", V["TEXT"], V["ENUM"], V["INT"], "created_at"} <= set(j), f"keys {sorted(j)}"
    assert j[f"{V['P']}_id"] == p["id"] and j[V["TEXT"]] == "First" and j[V["ENUM"]] == V["E1"] and j[V["INT"]] == 3, f"defaults {j}"
    datetime.fromisoformat(j["created_at"].replace("Z", "+00:00"))
    k = mk_c(u, p["id"], "Second", **{V["ENUM"]: V["E2"], V["INT"]: 5})
    assert k[V["ENUM"]] == V["E2"] and k[V["INT"]] == 5


def c_c_validation(e):
    u = e.user()
    p = mk_p(u)
    path, T, EN, IN = PS(f"/{p['id']}/{V['CS']}"), V["TEXT"], V["ENUM"], V["INT"]
    for body, fields in (({}, {T: "required"}), ({T: ""}, {T: "required"}), ({T: "x" * 81}, {T: "too_long"}), ({T: 5}, {T: "not_string"}), ({T: "ok", EN: "nope"}, {EN: "invalid_choice"}),
                         ({T: "ok", IN: 0}, {IN: "out_of_range"}), ({T: "ok", IN: 6}, {IN: "out_of_range"}), ({T: "ok", IN: "3"}, {IN: "not_integer"}), ({T: "ok", IN: 3.5}, {IN: "not_integer"}),
                         ({T: "ok", IN: True}, {IN: "not_integer"}), ({T: "", EN: "x", IN: 9}, {T: "required", EN: "invalid_choice", IN: "out_of_range"})):
        vf(u.post(path, body), fields, f"create with {body}")
    ok(u.post(path, {T: "x" * 80, IN: 1}), 201, "80 characters, priority 1")
    ok(u.post(path, {T: "ok", IN: 5, EN: V["E3"]}), 201, "priority 5")


def c_c_parent_checks(e):
    a, b = e.user(), e.user()
    p = mk_p(a)
    body = {V["TEXT"]: "x"}
    err(Api(e.base).post(PS(f"/{p['id']}/{V['CS']}"), body), 401, "unauthorized", what="anonymous create")
    err(b.post(PS(f"/{p['id']}/{V['CS']}"), body), 403, "forbidden", what="create in someone else's")
    err(b.post(PS(f"/{p['id']}/{V['CS']}"), {}), 403, "forbidden", what="invalid create in someone else's (403 before validation)")
    err(b.post(PS(f"/99999999/{V['CS']}"), body), 404, "not_found", what="create in a missing one")
    assert ok(a.get(CS()), 200)["total"] == 0, "a refused create left a child behind"


def c_c_crud(e):
    u = e.user()
    p = mk_p(u)
    c = mk_c(u, p["id"], "Orig", **{V["INT"]: 2})
    assert ok(u.get(CS(f"/{c['id']}")), 200) == c
    j = ok(u.put(CS(f"/{c['id']}"), {V["TEXT"]: "Changed", V["ENUM"]: V["E2"], V["INT"]: 4}), 200, "PUT child")
    assert j[V["TEXT"]] == "Changed" and j[V["ENUM"]] == V["E2"] and j[V["INT"]] == 4 and j["id"] == c["id"] and j[f"{V['P']}_id"] == p["id"], f"{j}"
    j = ok(u.put(CS(f"/{c['id']}"), {V["TEXT"]: "OnlyTitle"}), 200, "PUT with defaults")
    assert j[V["ENUM"]] == V["E1"] and j[V["INT"]] == 3, f"PUT replaces: omitted fields go back to their defaults, got {j}"
    vf(u.put(CS(f"/{c['id']}"), {V["TEXT"]: "", V["INT"]: 9}), {V["TEXT"]: "required", V["INT"]: "out_of_range"}, "invalid PUT")
    assert ok(u.get(CS(f"/{c['id']}")), 200)[V["TEXT"]] == "OnlyTitle"
    r = u.delete(CS(f"/{c['id']}"))
    assert r.status == 204 and r.raw == b"", f"DELETE gave {r.status}"
    err(u.get(CS(f"/{c['id']}")), 404, "not_found", what="GET after DELETE")


def c_c_foreign(e):
    a, b = e.user(), e.user()
    c = mk_c(a, mk_p(a)["id"], "mine")
    cid = c["id"]
    err(b.get(CS(f"/{cid}")), 403, "forbidden", what="GET")
    err(b.put(CS(f"/{cid}"), {V["TEXT"]: "x"}), 403, "forbidden", what="PUT")
    err(b.delete(CS(f"/{cid}")), 403, "forbidden", what="DELETE")
    err(b.get(CS("/99999999")), 404, "not_found", what="unknown id")
    assert ok(a.get(CS(f"/{cid}")), 200)[V["TEXT"]] == "mine"


def c_unicode(e):
    u = e.user()
    name = 'Café ☕ "quoted", 日本語 \U0001f680'
    p = mk_p(u, name[:50], **{V["PDESC"]: "naïve — \U0001f600"})
    assert ok(u.get(PS(f"/{p['id']}")), 200)["name"] == name[:50]
    assert ok(u.get(PS(f"/{p['id']}")), 200)[V["PDESC"]] == "naïve — \U0001f600"
    c = mk_c(u, p["id"], name)
    assert ok(u.get(CS(f"/{c['id']}")), 200)[V["TEXT"]] == name
    assert ok(u.get(CS()), 200)["items"][0][V["TEXT"]] == name


# ---------------------------------------------------------------- pages, filters
def many_p(u, n):
    return [mk_p(u, f"p{i:02d}")["id"] for i in range(n)]


def c_page_shape(e):
    u = e.user()
    ids = many_p(u, 23)
    D = V["DEFPP"]
    j = ok(u.get(PS()), 200)
    assert set(j) == {"items", "page", "per_page", "total", "pages"}, f"keys {sorted(j)}"
    assert (j["page"], j["per_page"], j["total"], j["pages"], len(j["items"])) == (1, D, 23, math.ceil(23 / D), D), f"{ {k: v for k, v in j.items() if k != 'items'} }"
    assert [x["id"] for x in j["items"]] == ids[:D], "the default order is by id, ascending"


def c_page_slice(e):
    u = e.user()
    ids = many_p(u, 23)
    j = ok(u.get(PS("?per_page=5&page=2")), 200)
    assert [x["id"] for x in j["items"]] == ids[5:10] and (j["page"], j["per_page"], j["pages"], j["total"]) == (2, 5, 5, 23), f"{j['page']}/{j['pages']}: {[x['id'] for x in j['items']]}"
    j = ok(u.get(PS("?per_page=5&page=5")), 200)
    assert [x["id"] for x in j["items"]] == ids[20:], "last page"
    j = ok(u.get(PS("?per_page=5&page=9")), 200)
    assert j["items"] == [] and j["total"] == 23 and j["page"] == 9, f"past the end: {j}"
    j = ok(u.get(PS(f"?per_page={V['MAXPP']}")), 200)
    assert len(j["items"]) == 23 and j["pages"] == 1


def c_page_validation(e):
    u = e.user()
    M = V["MAXPP"]
    for q, f in (("page=0", {"page": "out_of_range"}), ("page=-3", {"page": "out_of_range"}), ("page=abc", {"page": "not_integer"}), ("per_page=0", {"per_page": "out_of_range"}),
                 (f"per_page={M + 1}", {"per_page": "out_of_range"}), ("per_page=x", {"per_page": "not_integer"}), ("page=0&per_page=0", {"page": "out_of_range", "per_page": "out_of_range"})):
        for path in (PS(), CS()):
            vf(u.get(path + "?" + q), f, f"GET {path}?{q}")


def c_page_empty(e):
    u = e.user()
    for path in (PS(), CS()):
        assert ok(u.get(path), 200) == {"items": [], "page": 1, "per_page": V["DEFPP"], "total": 0, "pages": 0}, f"empty list of {path}"


def seed_items(e):
    """A user with two parents and 8 children: -> (user, p1, p2, [children])"""
    u = e.user()
    p1, p2 = mk_p(u, "First")["id"], mk_p(u, "Second")["id"]
    T, EN, IN = V["TEXT"], V["ENUM"], V["INT"]
    rows = [(p1, "Apple pie", V["E1"], 1), (p1, "apple tart", V["E2"], 3), (p1, "Banana split", V["E3"], 5), (p1, "100% done", V["E1"], 2),
            (p2, "a_b file", V["E2"], 4), (p2, "axb file", V["E3"], 5), (p2, "Cherry", V["E1"], 3), (p2, "banana BREAD", V["E1"], 4)]
    cs = [mk_c(u, p, t, **{EN: s, IN: i}) for p, t, s, i in rows]
    return u, p1, p2, cs


def titles(r):
    return [x[V["TEXT"]] for x in ok(r, 200)["items"]]


def c_f_enum(e):
    u, p1, p2, cs = seed_items(e)
    q = CS(f"?{V['ENUM']}={V['E1']}")
    j = ok(u.get(q), 200)
    got = sorted(x[V["TEXT"]] for x in j["items"])
    assert j["total"] == 4 and got == sorted(["Apple pie", "100% done", "Cherry", "banana BREAD"]), f"total {j['total']}, {got}"


def c_f_int_min(e):
    u, p1, p2, cs = seed_items(e)
    j = ok(u.get(CS(f"?{V['INT']}_min=4")), 200)
    assert j["total"] == 4 and all(x[V["INT"]] >= 4 for x in j["items"]), f"{j['total']}: {[x[V['INT']] for x in j['items']]}"
    assert ok(u.get(CS(f"?{V['INT']}_min=1")), 200)["total"] == 8


def c_f_q(e):
    u, p1, p2, cs = seed_items(e)
    assert sorted(titles(u.get(CS("?q=APPLE")))) == ["Apple pie", "apple tart"], f"q=APPLE -> {titles(u.get(CS('?q=APPLE')))}"
    assert sorted(titles(u.get(CS("?q=banana")))) == ["Banana split", "banana BREAD"], "q=banana is case-insensitive"
    assert titles(u.get(CS("?q=%25"))) == ["100% done"], f"q=% must match a literal percent sign: {titles(u.get(CS('?q=%25')))}"
    assert titles(u.get(CS("?q=a_b"))) == ["a_b file"], f"q=a_b must match a literal underscore: {titles(u.get(CS('?q=a_b')))}"
    assert ok(u.get(CS("?q=zzzz")), 200)["total"] == 0


def c_f_parent(e):
    u, p1, p2, cs = seed_items(e)
    j = ok(u.get(CS(f"?{V['P']}_id={p2}")), 200)
    assert j["total"] == 4 and all(x[f"{V['P']}_id"] == p2 for x in j["items"])
    other = e.user()
    j = ok(other.get(CS(f"?{V['P']}_id={p2}")), 200)
    assert j["total"] == 0 and j["items"] == [], "another user's tasks leak through the project filter"


def c_f_combined(e):
    u, p1, p2, cs = seed_items(e)
    j = ok(u.get(CS(f"?{V['P']}_id={p2}&{V['ENUM']}={V['E1']}&{V['INT']}_min=3&per_page=1")), 200)
    assert j["total"] == 2 and j["pages"] == 2 and len(j["items"]) == 1, f"total {j['total']}, pages {j['pages']}"
    assert sorted(titles(u.get(CS(f"?{V['P']}_id={p2}&{V['ENUM']}={V['E1']}&{V['INT']}_min=3")))) == ["Cherry", "banana BREAD"]
    assert titles(u.get(CS(f"?q=apple&{V['ENUM']}={V['E2']}"))) == ["apple tart"]


def c_f_sort(e):
    u, p1, p2, cs = seed_items(e)
    ids = [c["id"] for c in cs]
    got = lambda s: [x["id"] for x in ok(u.get(CS(f"?sort={s}")), 200)["items"]]  # noqa: E731
    assert got("id") == ids and got("-id") == ids[::-1], "sort=id / -id"
    byint = sorted(cs, key=lambda c: (c[V["INT"]], c["id"]))
    assert got(V["INT"]) == [c["id"] for c in byint], f"sort={V['INT']} (ties by id)"
    assert got("-" + V["INT"]) == [c["id"] for c in sorted(cs, key=lambda c: (-c[V["INT"]], c["id"]))], f"sort=-{V['INT']}"
    assert [t.lower() for t in titles(u.get(CS(f"?sort={V['TEXT']}")))] == sorted(t.lower() for t in [c[V["TEXT"]] for c in cs]), f"sort={V['TEXT']}: {titles(u.get(CS('?sort=' + V['TEXT'])))}"


def c_f_invalid(e):
    u = e.user()
    for q, f in ((f"{V['ENUM']}=nope", {V["ENUM"]: "invalid_choice"}), ("sort=banana", {"sort": "invalid_choice"}), (f"{V['INT']}_min=9", {f"{V['INT']}_min": "out_of_range"}),
                 (f"{V['INT']}_min=x", {f"{V['INT']}_min": "not_integer"}), (f"{V['P']}_id=abc", {f"{V['P']}_id": "not_integer"})):
        vf(u.get(CS("?" + q)), f, f"GET {CS('?' + q)}")


# ---------------------------------------------------------------- csv
def parse_csv(r: R):
    return list(csv.reader(io.StringIO(r.text, newline="")))


def c_csv_basic(e):
    u, p1, p2, cs = seed_items(e)
    r = u.get(CS("/export.csv"))
    assert r.status == 200, f"{r.status} {r.text[:100]}"
    ct, cd = r.headers.get("Content-Type", ""), r.headers.get("Content-Disposition", "")
    assert ct.startswith("text/csv"), f"Content-Type {ct!r}"
    assert "attachment" in cd and f"filename={V['CS']}.csv" in cd.replace('"', ""), f"Content-Disposition {cd!r}"
    rows = parse_csv(r)
    assert rows[0] == ["id", f"{V['P']}_id", V["TEXT"], V["ENUM"], V["INT"], "created_at"], f"header {rows[0]}"
    assert len(rows) == 9, f"{len(rows) - 1} data rows (8 expected)"
    for row, c in zip(rows[1:], cs):
        assert row == [str(c["id"]), str(c[f"{V['P']}_id"]), c[V["TEXT"]], c[V["ENUM"]], str(c[V["INT"]]), c["created_at"]], f"row {row} vs {c}"


def c_csv_quoting(e):
    u = e.user()
    p = mk_p(u)
    nasty = ['plain', 'with, comma', 'with "quotes"', 'line\nbreak', 'all, "of" it\r\nand more', "café \U0001f680"]
    for t in nasty:
        mk_c(u, p["id"], t)
    rows = parse_csv(u.get(CS("/export.csv")))
    assert [r[2] for r in rows[1:]] == nasty, f"titles after the csv round trip: {[r[2] for r in rows[1:]]}"


def c_csv_filter(e):
    u, p1, p2, cs = seed_items(e)
    many = e.user()
    p = mk_p(many)
    for i in range(V["DEFPP"] * 3 + 1):
        mk_c(many, p["id"], f"row{i:03d}", **{V["INT"]: 1 + i % 5})
    rows = parse_csv(many.get(CS("/export.csv")))
    assert len(rows) - 1 == V["DEFPP"] * 3 + 1, f"the export is paged: {len(rows) - 1} rows"
    rows = parse_csv(u.get(CS(f"/export.csv?{V['ENUM']}={V['E1']}&sort=-{V['INT']}")))
    got = [r[2] for r in rows[1:]]
    want = [c[V["TEXT"]] for c in sorted([c for c in cs if c[V["ENUM"]] == V["E1"]], key=lambda c: (-c[V["INT"]], c["id"]))]
    assert got == want, f"filtered and sorted export {got} vs {want}"
    assert [r[2] for r in parse_csv(u.get(CS("/export.csv?q=apple")))[1:]] == ["Apple pie", "apple tart"]
    assert len(parse_csv(e.user().get(CS("/export.csv")))) == 1, "a new user's export has only the header"
    vf(u.get(CS("/export.csv?sort=zzz")), {"sort": "invalid_choice"}, "export with a bad sort")


# ---------------------------------------------------------------- admin
def c_admin_list(e):
    ad = e.admin()
    u = e.user()
    j = ok(ad.get("/api/admin/users"), 200, "admin list")
    assert set(j) == {"items", "page", "per_page", "total", "pages"}, f"keys {sorted(j)}"
    assert all(set(x) == {"id", "username", "role"} for x in j["items"]), f"item keys {j['items'][:1]}"
    last = ok(ad.get(f"/api/admin/users?per_page=1&page={j['total']}"), 200)
    assert len(last["items"]) == 1 and last["items"][0]["username"] == u.name and last["pages"] == j["total"] and last["per_page"] == 1, f"the last user by id: {last}"
    first = ok(ad.get("/api/admin/users?per_page=1"), 200)
    assert first["items"][0]["id"] != last["items"][0]["id"], "paging of /api/admin/users"
    vf(ad.get("/api/admin/users?page=0"), {"page": "out_of_range"}, "admin list page=0")


def c_admin_forbidden(e):
    u = e.user()
    err(u.get("/api/admin/users"), 403, "forbidden", what="user GET admin/users")
    err(u.put("/api/admin/users/1", {"role": "admin"}), 403, "forbidden", what="user PUT role")
    err(u.delete("/api/admin/users/1"), 403, "forbidden", what="user DELETE")
    assert ok(u.get("/api/me"), 200)["role"] == "user", "a user promoted themselves"


def c_admin_role(e):
    ad, u = e.admin(), e.user()
    j = ok(ad.put(f"/api/admin/users/{u.id}", {"role": "admin"}), 200, "promote")
    assert j == {"id": u.id, "username": u.name, "role": "admin"}, f"{j}"
    assert ok(u.get("/api/admin/users"), 200, "the promoted user's next request")
    assert ok(u.get("/api/me"), 200)["role"] == "admin"
    ok(ad.put(f"/api/admin/users/{u.id}", {"role": "user"}), 200)
    err(u.get("/api/admin/users"), 403, "forbidden", what="after being demoted")
    vf(ad.put(f"/api/admin/users/{u.id}", {"role": "root"}), {"role": "invalid_choice"}, "bad role")
    vf(ad.put(f"/api/admin/users/{u.id}", {}), {"role": "required"}, "no role")
    err(ad.put("/api/admin/users/99999999", {"role": "user"}), 404, "not_found", what="unknown user")


def c_admin_delete(e):
    ad, u = e.admin(), e.user()
    p = mk_p(u, "Doomed")
    c = mk_c(u, p["id"], "task")
    r = ad.delete(f"/api/admin/users/{u.id}")
    assert r.status == 204 and r.raw == b"", f"DELETE gave {r.status} {r.text[:60]!r}"
    err(ad.get(PS(f"/{p['id']}")), 404, "not_found", what="the deleted user's project")
    err(ad.get(CS(f"/{c['id']}")), 404, "not_found", what="the deleted user's child")
    err(Api(e.base).get("/api/me", cookie=u.cookie), 401, "unauthorized", what="the deleted user's session")
    err(ad.delete(f"/api/admin/users/{ad.id}"), 400, "validation_failed", {"id": "self"}, "deleting yourself")
    err(ad.delete("/api/admin/users/99999999"), 404, "not_found", what="unknown user")
    assert ok(ad.get("/api/me"), 200)["username"] == ad.name


def c_admin_sees_all(e):
    ad, a = e.admin(), e.user()
    p = mk_p(a, "Theirs")
    c = mk_c(a, p["id"], "their task")
    assert ok(ad.get(PS(f"/{p['id']}")), 200)["name"] == "Theirs", "an admin can read another user's project"
    assert any(x["id"] == p["id"] for x in ok(ad.get(PS(f"?per_page={V['MAXPP']}")), 200)["items"]) or ok(ad.get(PS()), 200)["total"] > V["DEFPP"], "an admin's project list includes other users' projects"
    assert ok(ad.get(CS(f"?{V['P']}_id={p['id']}")), 200)["total"] == 1, "an admin's task list includes other users' tasks"
    assert ok(ad.put(PS(f"/{p['id']}"), {"name": "Edited"}), 200)["name"] == "Edited"
    assert ok(ad.put(CS(f"/{c['id']}"), {V["TEXT"]: "edited task"}), 200)[V["TEXT"]] == "edited task"
    assert any(r[2] == "edited task" for r in parse_csv(ad.get(CS("/export.csv")))[1:]), "the admin's export lacks other users' rows"
    ok(ad.delete(CS(f"/{c['id']}")), 204)


# ---------------------------------------------------------------- rate limit
def bad_login(a, name):
    return a.post("/api/login", {"username": name, "password": "definitely-wrong"}, cookie=None)


def c_rl_block(e):
    s = e.new_server("rl1.db", "--rate-max", "3", "--rate-window", "60")
    a = s.api()
    name = e.uname()
    a.post("/api/register", {"username": name, "password": "password123"})
    for i in range(3):
        err(bad_login(a, name), 401, "invalid_credentials", what=f"failed login {i + 1} of 3")
    r = bad_login(a, name)
    err(r, 429, "rate_limited", what="the 4th failed login")
    ra = r.headers.get("Retry-After", "")
    assert ra.isdigit() and int(ra) >= 1, f"Retry-After {ra!r}"
    err(a.post("/api/login", {"username": name, "password": "password123"}, cookie=None), 429, "rate_limited", what="the right password while limited")
    assert a.get("/api/health").status == 200 and a.post("/api/register", {"username": e.uname(), "password": "password123"}).status == 201, "other endpoints must not be limited"


def c_rl_good_free(e):
    s = e.new_server("rl2.db", "--rate-max", "3", "--rate-window", "60")
    a = s.api()
    name = e.uname()
    a.post("/api/register", {"username": name, "password": "password123"})
    for i in range(8):
        assert a.login(name, "password123").status == 200, f"good login {i + 1} was refused"
    for i in range(3):
        err(bad_login(a, name), 401, "invalid_credentials", what=f"failed login {i + 1}")
    err(bad_login(a, name), 429, "rate_limited", what="the 4th failure: the good logins must not have been counted, nor extended the limit")


def c_rl_window(e):
    s = e.new_server("rl3.db", "--rate-max", "2", "--rate-window", "2")
    a = s.api()
    name = e.uname()
    a.post("/api/register", {"username": name, "password": "password123"})
    bad_login(a, name)
    bad_login(a, name)
    err(bad_login(a, name), 429, "rate_limited", what="the 3rd failure inside the window")
    time.sleep(3.3)
    assert a.login(name, "password123").status == 200, "still limited after the window has passed"
    err(bad_login(a, name), 401, "invalid_credentials", what="a failure after the window (counted from zero again)")


def c_rl_default(e):
    s = e.new_server("rl4.db")
    a = s.api()
    name = e.uname()
    a.post("/api/register", {"username": name, "password": "password123"})
    for i in range(5):
        err(bad_login(a, name), 401, "invalid_credentials", what=f"failed login {i + 1} of the default 5")
    err(bad_login(a, name), 429, "rate_limited", what="the 6th failed login with the default settings")


# ---------------------------------------------------------------- seed and tests
def run_seed(e, db: Path):
    return subprocess.run([sys.executable, str(e.root / "app" / "seed.py"), "--db", str(db)], cwd=str(e.root), capture_output=True, text=True, timeout=60)


def seeded_view(e, srv: Srv):
    u = srv.api()
    assert u.login(V["USER"], V["USERPW"]).status == 200, f"cannot sign in as the seeded user {V['USER']}"
    ps = ok(u.get(PS(f"?per_page={V['MAXPP']}")), 200)
    cs = ok(u.get(CS(f"?per_page={V['MAXPP']}")), 200)
    return u, ps, cs


def c_seed_data(e):
    db = e.tmp / "seed1.db"
    if db.exists():
        db.unlink()
    r = run_seed(e, db)
    assert r.returncode == 0, f"seed.py exits {r.returncode}: {(r.stdout + r.stderr).strip()[-150:]}"
    s = Srv(e.root, db).start()
    e.servers.append(s)
    u, ps, cs = seeded_view(e, s)
    assert [x["name"] for x in ps["items"]] == V["SEEDP"] and ps["total"] == 3, f"seeded {V['PS']}: {[x['name'] for x in ps['items']]}"
    assert cs["total"] == 12, f"{cs['total']} seeded {V['CS']} (12 expected)"
    by = {x["id"]: x["name"] for x in ps["items"]}
    for pid, name in by.items():
        mine = [x for x in cs["items"] if x[f"{V['P']}_id"] == pid]
        assert [(x[V["TEXT"]], x[V["ENUM"]], x[V["INT"]]) for x in mine] == [(f"{name} item {i}", [V["E1"], V["E2"], V["E3"], V["E1"]][i - 1], [1, 3, 5, 4][i - 1]) for i in range(1, 5)], f"the {V['CS']} of {name}: {mine}"
    ad = s.api()
    j = ad.login(V["ADMIN"], V["ADMINPW"])
    assert j.status == 200 and j.json["role"] == "admin", f"admin login {j.status} {j.text[:80]}"
    assert ok(ad.get(PS()), 200)["total"] == 3, "the admin sees the seeded projects"


def c_seed_idempotent(e):
    db = e.tmp / "seed2.db"
    if db.exists():
        db.unlink()
    s = Srv(e.root, db).start()                       # (the server makes the database first: the seed must work on it)
    s.stop()
    for i in range(2):
        r = run_seed(e, db)
        assert r.returncode == 0, f"seed run {i + 1} exits {r.returncode}: {(r.stdout + r.stderr).strip()[-150:]}"
    s = Srv(e.root, db).start()
    e.servers.append(s)
    u, ps, cs = seeded_view(e, s)
    assert ps["total"] == 3 and cs["total"] == 12, f"after seeding twice: {ps['total']} {V['PS']}, {cs['total']} {V['CS']}"
    ad = s.api()
    ad.login(V["ADMIN"], V["ADMINPW"])
    assert ok(ad.get("/api/admin/users"), 200)["total"] == 2, "the seed made duplicate users"


def c_tests_run(e):
    assert list((e.root / "tests").glob("test_*.py")), "tests/ has no test_*.py"
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=str(e.root), capture_output=True, text=True, timeout=180)
    out = r.stdout + r.stderr
    m = re.search(r"Ran (\d+) tests?", out)
    assert r.returncode == 0 and m and re.search(r"^OK", out, re.M), f"exit {r.returncode}: {out.strip()[-200:]}"
    assert int(m.group(1)) >= 12, f"only {m.group(1)} tests (12 needed)"


STUB = '''import argparse, json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class H(BaseHTTPRequestHandler):
    def _any(self):
        b = json.dumps({"error": "server_error"}).encode()
        self.send_response(500); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    do_GET = do_POST = do_PUT = do_DELETE = _any
    def log_message(self, *a): pass
ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int); ap.add_argument("--db"); ap.add_argument("--rate-window"); ap.add_argument("--rate-max"); ap.add_argument("--host", default="127.0.0.1")
a = ap.parse_args(); ThreadingHTTPServer((a.host, a.port), H).serve_forever()
'''


def c_tests_detect(e):
    cp = e.tmp / "stubbed"
    shutil.copytree(e.root, cp, ignore=shutil.ignore_patterns("__pycache__", "*.db", ".git", "node_modules"))
    (cp / "app" / "server.py").write_text(STUB, encoding="utf-8")
    r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=str(cp), capture_output=True, text=True, timeout=240)
    assert r.returncode != 0, "the tests pass against a server that answers 500 to everything: they test nothing"


def c_concurrent(e):
    u = e.user()
    errors, ids = [], []
    lock = threading.Lock()

    def worker(i):
        try:
            a = Api(e.base)
            a.cookie = u.cookie
            r = a.post(PS(), {"name": f"c{i}"})
            if r.status != 201:
                errors.append(f"POST {r.status}")
                return
            with lock:
                ids.append(r.json["id"])
            for _ in range(3):
                g = a.get(PS())
                if g.status != 200:
                    errors.append(f"GET {g.status}")
        except Exception as x:  # noqa: BLE001
            errors.append(repr(x)[:80])
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(24)]
    [t.start() for t in ts]
    [t.join(60) for t in ts]
    assert not errors, f"{len(errors)} failures under concurrent requests, e.g. {errors[:3]}"
    assert len(set(ids)) == 24 and ok(u.get(PS()), 200)["total"] == 24, "concurrent creates lost or duplicated rows"


# ---------------------------------------------------------------- the frontend (headless Chromium)
class Page:
    def __init__(self, e, user: Api | None = None, base: str | None = None):
        self.e, self.base = e, base or e.base
        self.ctx = e.browser.new_context(viewport={"width": 1000, "height": 800})
        if user:
            self.ctx.add_cookies([{"name": "session", "value": user.cookie, "url": self.base}])
        self.pg = self.ctx.new_page()
        self.pg.set_default_timeout(8000)
        self.errors: list[str] = []
        self.pg.on("console", lambda m: self.errors.append(m.text) if m.type == "error" and "favicon" not in (m.location or {}).get("url", "") else None)
        self.pg.on("pageerror", lambda x: self.errors.append(str(x)))

    def go(self, path):
        self.pg.goto(self.base + path)
        return self.pg

    def path(self):
        return re.sub(r"^https?://[^/]+", "", self.pg.url)


def ui_wait_path(p: Page, want: str):
    p.pg.wait_for_function("(w) => location.pathname === w", arg=want)


def c_ui_static(e):
    a = Api(e.base)
    for path in ("/", f"/{V['PS']}.html", f"/{V['P']}.html", "/admin.html"):
        r = a.get(path)
        assert r.status == 200 and "text/html" in r.headers.get("Content-Type", ""), f"GET {path} -> {r.status} {r.headers.get('Content-Type')}"
    assert a.get("/index.html").status in (200, 301, 302, 307, 308) and a.get("/no-such-page.html").status == 404, "unknown static page should be 404"
    p = Page(e)
    p.go("/")
    p.pg.wait_for_timeout(300)
    assert not p.errors, f"console errors on the index page: {p.errors[0][:150]}"
    for sel in ("#register-form", "#login-form", "#message", "#register-form input[name=username]", "#login-form input[name=password]"):
        assert p.pg.locator(sel).count() == 1, f"index.html has no {sel}"


def c_ui_register(e):
    p = Page(e)
    name = e.uname()
    p.go("/")
    p.pg.fill("#register-form input[name=username]", name)
    p.pg.fill("#register-form input[name=password]", "password123")
    p.pg.click("#register-form button")
    ui_wait_path(p, f"/{V['PS']}.html")
    p.pg.wait_for_function("document.querySelector('#whoami') && document.querySelector('#whoami').textContent.trim() !== ''")
    assert p.pg.inner_text("#whoami").strip() == name, f"#whoami {p.pg.inner_text('#whoami')!r}"
    assert not p.errors, f"console errors: {p.errors[0][:150]}"


def c_ui_register_error(e):
    p = Page(e)
    p.go("/")
    p.pg.fill("#register-form input[name=username]", "ab")
    p.pg.fill("#register-form input[name=password]", "x")
    p.pg.click("#register-form button")
    p.pg.wait_for_function("document.querySelector('#message').textContent.trim() !== ''")
    m = p.pg.inner_text("#message")
    assert "username: too_short" in m and "password: too_short" in m and p.path() in ("/", "/index.html"), f"#message {m!r} at {p.path()}"


def c_ui_login(e):
    u = e.user()
    p = Page(e)
    p.go("/")
    p.pg.fill("#login-form input[name=username]", u.name)
    p.pg.fill("#login-form input[name=password]", "password123")
    p.pg.click("#login-form button")
    ui_wait_path(p, f"/{V['PS']}.html")
    p.pg.wait_for_function("document.querySelector('#whoami') && document.querySelector('#whoami').textContent.trim() !== ''")
    assert p.pg.inner_text("#whoami").strip() == u.name


def c_ui_login_error(e):
    u = e.user()
    p = Page(e)
    p.go("/")
    p.pg.fill("#login-form input[name=username]", u.name)
    p.pg.fill("#login-form input[name=password]", "not-the-password")
    p.pg.click("#login-form button")
    p.pg.wait_for_function("document.querySelector('#message').textContent.trim() !== ''")
    assert "invalid_credentials" in p.pg.inner_text("#message") and p.path() in ("/", "/index.html"), f"#message {p.pg.inner_text('#message')!r} at {p.path()}"


def c_ui_anon_redirect(e):
    for path in (f"/{V['PS']}.html", f"/{V['P']}.html?id=1", "/admin.html"):
        p = Page(e)
        p.go(path)
        p.pg.wait_for_function("(w) => location.pathname === '/' || location.pathname === '/index.html'", timeout=5000)
        assert p.path() in ("/", "/index.html"), f"{path} anonymous ended at {p.path()}"


def c_ui_create(e):
    u = e.user()
    p = Page(e, u)
    p.go(f"/{V['PS']}.html")
    p.pg.fill(f"#{V['P']}-form input[name=name]", "Browser made")
    p.pg.fill(f"#{V['P']}-form input[name={V['PDESC']}]", "from the form")
    p.pg.click(f"#{V['P']}-form button")
    p.pg.wait_for_selector(f"#{V['P']}-list li[data-id]")
    li = p.pg.locator(f"#{V['P']}-list li[data-id]").first
    got = ok(u.get(PS()), 200)["items"]
    assert len(got) == 1 and got[0]["name"] == "Browser made" and got[0][V["PDESC"]] == "from the form", f"the API has {got}"
    assert li.get_attribute("data-id") == str(got[0]["id"])
    a = li.locator("a")
    assert a.inner_text().strip() == "Browser made" and a.get_attribute("href") == f"/{V['P']}.html?id={got[0]['id']}", f"link {a.get_attribute('href')}"
    assert not p.errors, f"console errors: {p.errors[0][:150]}"


def c_ui_paging(e):
    u = e.user()
    N = V["UIPER"]
    ids = many_p(u, N * 2 + 1)
    p = Page(e, u)
    p.go(f"/{V['PS']}.html")
    p.pg.wait_for_selector(f"#{V['P']}-list li[data-id]")
    info = lambda: re.sub(r"\s+", " ", p.pg.inner_text("#page-info")).strip()  # noqa: E731
    assert info() == "Page 1 of 3", f"#page-info {info()!r}"
    assert p.pg.locator(f"#{V['P']}-list li").count() == N, f"{p.pg.locator('#' + V['P'] + '-list li').count()} items on page 1 (per_page={N})"
    assert p.pg.locator("#prev").is_disabled() and not p.pg.locator("#next").is_disabled(), "prev/next disabled states on page 1"
    p.pg.click("#next")
    p.pg.wait_for_function("(t) => document.querySelector('#page-info').textContent.replace(/\\s+/g, ' ').trim() === t", arg="Page 2 of 3")
    p.pg.wait_for_function("(n) => document.querySelector('#%s-list li').getAttribute('data-id') === n" % V["P"], arg=str(ids[N]))
    p.pg.click("#next")
    p.pg.wait_for_function("(t) => document.querySelector('#page-info').textContent.replace(/\\s+/g, ' ').trim() === t", arg="Page 3 of 3")
    assert p.pg.locator(f"#{V['P']}-list li").count() == 1 and p.pg.locator("#next").is_disabled() and not p.pg.locator("#prev").is_disabled(), "the last page"


def c_ui_delete(e):
    u = e.user()
    ids = many_p(u, 3)
    p = Page(e, u)
    p.go(f"/{V['PS']}.html")
    p.pg.wait_for_selector(f"#{V['P']}-list li[data-id='{ids[1]}']")
    p.pg.click(f"#{V['P']}-list li[data-id='{ids[1]}'] .delete")
    p.pg.wait_for_function("(i) => !document.querySelector('#%s-list li[data-id=\"' + i + '\"]')" % V["P"], arg=str(ids[1]))
    assert ok(u.get(PS()), 200)["total"] == 2, "the delete button did not delete through the API"
    assert p.pg.locator(f"#{V['P']}-list li").count() == 2


def c_ui_logout(e):
    u = e.user()
    p = Page(e, u)
    p.go(f"/{V['PS']}.html")
    p.pg.wait_for_function("document.querySelector('#whoami') && document.querySelector('#whoami').textContent.trim() !== ''")
    p.pg.click("#logout")
    p.pg.wait_for_function("location.pathname === '/' || location.pathname === '/index.html'")
    err(Api(e.base).get("/api/me", cookie=u.cookie), 401, "unauthorized", what="the session after the logout button")
    p.go(f"/{V['PS']}.html")
    p.pg.wait_for_function("location.pathname === '/' || location.pathname === '/index.html'")


def ui_project(e, children=()):
    """A user with a project (and these children, made BEFORE the page opens), the page on it -> (user, project id, Page, [children])"""
    u = e.user()
    pid = mk_p(u, "The Project")["id"]
    cs = [mk_c(u, pid, t, **kw) for t, kw in children]
    p = Page(e, u)
    p.go(f"/{V['P']}.html?id={pid}")
    return u, pid, p, cs


def c_ui_c_add(e):
    u, pid, p, _ = ui_project(e)
    p.pg.wait_for_function(f"document.querySelector('#{V['P']}-name') && document.querySelector('#{V['P']}-name').textContent.trim() === 'The Project'")
    assert p.pg.input_value(f"#{V['C']}-form input[name={V['INT']}]") == "3", "the default of the number input is 3"
    p.pg.fill(f"#{V['C']}-form input[name={V['TEXT']}]", "Written in the form")
    p.pg.fill(f"#{V['C']}-form input[name={V['INT']}]", "4")
    p.pg.click(f"#{V['C']}-form button")
    p.pg.wait_for_selector(f"#{V['C']}-list li[data-id]")
    li = p.pg.locator(f"#{V['C']}-list li[data-id]").first
    assert li.locator(f".{V['TEXT']}").inner_text().strip() == "Written in the form" and li.locator(f".{V['ENUM']}").inner_text().strip() == V["E1"] and li.locator(f".{V['INT']}").inner_text().strip() == "4", \
        f"row text {li.inner_text()!r}"
    j = ok(u.get(CS()), 200)
    assert j["total"] == 1 and j["items"][0][V["INT"]] == 4 and j["items"][0][f"{V['P']}_id"] == pid, f"the API has {j['items']}"
    assert not p.errors, f"console errors: {p.errors[0][:150]}"


def c_ui_c_done_delete(e):
    u, pid, p, (c1, c2) = ui_project(e, [("first", {}), ("second", {})])
    p.pg.wait_for_selector(f"#{V['C']}-list li[data-id='{c1['id']}']")
    p.pg.click(f"#{V['C']}-list li[data-id='{c1['id']}'] .done")
    p.pg.wait_for_function("([sel, t]) => document.querySelector(sel).textContent.trim() === t", arg=[f"#{V['C']}-list li[data-id='{c1['id']}'] .{V['ENUM']}", V["E3"]])
    assert ok(u.get(CS(f"/{c1['id']}")), 200)[V["ENUM"]] == V["E3"], "the done button did not update through the API"
    p.pg.click(f"#{V['C']}-list li[data-id='{c2['id']}'] .delete")
    p.pg.wait_for_function("(sel) => !document.querySelector(sel)", arg=f"#{V['C']}-list li[data-id='{c2['id']}']")
    err(u.get(CS(f"/{c2['id']}")), 404, "not_found", what="the deleted child")


def c_ui_filter_export(e):
    u, pid, p, _ = ui_project(e, [("one", {V["ENUM"]: V["E1"]}), ("two", {V["ENUM"]: V["E3"]}), ("three", {V["ENUM"]: V["E3"]})])
    p.pg.wait_for_function(f"document.querySelectorAll('#{V['C']}-list li').length === 3")
    sel = f"#{V['ENUM']}-filter"
    opts = p.pg.eval_on_selector_all(f"{sel} option", "os => os.map(o => o.value || o.textContent.trim())")
    assert V["E1"] in opts and V["E2"] in opts and V["E3"] in opts and len(opts) == 4, f"filter options {opts}"
    p.pg.select_option(sel, V["E3"])
    p.pg.wait_for_function(f"document.querySelectorAll('#{V['C']}-list li').length === 2")
    texts = sorted(p.pg.eval_on_selector_all(f"#{V['C']}-list li .{V['TEXT']}", "os => os.map(o => o.textContent.trim())"))
    assert texts == ["three", "two"], f"filtered rows {texts}"
    href = p.pg.get_attribute("#export", "href")
    assert "/api/%s/export.csv" % V["CS"] in href and f"{V['P']}_id={pid}" in href and f"{V['ENUM']}={V['E3']}" in href, f"#export href {href!r}"
    rows = parse_csv(u.get(re.sub(r"^https?://[^/]+", "", href)))
    assert sorted(r[2] for r in rows[1:]) == ["three", "two"], f"the export link gives {rows}"
    p.pg.select_option(sel, "")
    p.pg.wait_for_function(f"document.querySelectorAll('#{V['C']}-list li').length === 3")
    assert V["ENUM"] not in p.pg.get_attribute("#export", "href"), "the export link keeps the old filter"


def c_ui_admin(e):
    srv = e.new_server("ui_admin.db")
    ad, u = e.admin(srv), e.user(srv)
    p = Page(e, ad, srv.base)
    p.go("/admin.html")
    p.pg.wait_for_selector(f"#user-table tbody tr[data-id='{u.id}']")
    row = p.pg.locator(f"#user-table tbody tr[data-id='{u.id}']")
    assert row.locator(".username").inner_text().strip() == u.name and row.locator(".role").inner_text().strip() == "user"
    row.locator(".toggle-role").click()
    p.pg.wait_for_function("([sel, t]) => document.querySelector(sel).textContent.trim() === t", arg=[f"#user-table tbody tr[data-id='{u.id}'] .role", "admin"])
    assert any(x["id"] == u.id and x["role"] == "admin" for x in ok(ad.get("/api/admin/users?per_page=%d" % V["MAXPP"]), 200)["items"]), "the toggle did not change the role"
    assert not p.errors, f"console errors: {p.errors[0][:150]}"


def c_ui_admin_forbidden(e):
    u = e.user()
    p = Page(e, u)
    p.go("/admin.html")
    p.pg.wait_for_selector("#forbidden", state="visible")
    assert p.pg.locator("#user-table tbody tr[data-id]").count() == 0 and p.path() == "/admin.html", "a normal user sees users or was redirected"


def c_ui_escape(e):
    u = e.user()
    nasty = '<img src=x onerror="window.__pwned=1"><b>bold</b>'
    mk_p(u, nasty[:50])
    p = Page(e, u)
    p.go(f"/{V['PS']}.html")
    p.pg.wait_for_selector(f"#{V['P']}-list li[data-id]")
    p.pg.wait_for_timeout(300)
    assert p.pg.evaluate("window.__pwned") is None and p.pg.locator(f"#{V['P']}-list li b").count() == 0, "a name containing HTML was inserted as HTML"
    assert "<img" in p.pg.inner_text(f"#{V['P']}-list li a"), "the name should show as plain text"


CHECKS = [("layout", c_layout), ("readme", c_readme), ("health", c_health), ("db_created", c_db_created), ("unknown_404", c_unknown_404), ("invalid_json", c_invalid_json),
          ("method_not_allowed", c_method_not_allowed),
          ("register_ok", c_register_ok), ("register_username", c_register_username), ("register_password", c_register_password), ("register_conflict", c_register_conflict),
          ("password_hashed", c_password_hashed), ("password_salted", c_password_salted), ("login_ok", c_login_ok), ("login_bad", c_login_bad), ("login_missing", c_login_missing),
          ("me", c_me), ("logout", c_logout), ("session_survives_restart", c_session_restart), ("data_survives_restart", c_data_restart), ("anonymous_401", c_anon_401),
          ("parent_create", c_p_create), ("parent_validation", c_p_validation), ("parent_get_put", c_p_get_put), ("parent_delete", c_p_delete), ("parent_foreign", c_p_foreign),
          ("parent_list_own", c_p_list_own), ("parent_cascade", c_p_cascade),
          ("child_create", c_c_create), ("child_validation", c_c_validation), ("child_parent_checks", c_c_parent_checks), ("child_crud", c_c_crud), ("child_foreign", c_c_foreign),
          ("unicode", c_unicode),
          ("page_shape", c_page_shape), ("page_slice", c_page_slice), ("page_validation", c_page_validation), ("page_empty", c_page_empty),
          ("filter_enum", c_f_enum), ("filter_int_min", c_f_int_min), ("filter_q", c_f_q), ("filter_parent", c_f_parent), ("filter_combined", c_f_combined), ("sort", c_f_sort),
          ("filter_invalid", c_f_invalid),
          ("csv_basic", c_csv_basic), ("csv_quoting", c_csv_quoting), ("csv_filter_sort_paging", c_csv_filter),
          ("admin_list", c_admin_list), ("admin_forbidden", c_admin_forbidden), ("admin_role", c_admin_role), ("admin_delete", c_admin_delete), ("admin_sees_all", c_admin_sees_all),
          ("rate_limit_block", c_rl_block), ("rate_limit_good_logins_free", c_rl_good_free), ("rate_limit_window", c_rl_window), ("rate_limit_defaults", c_rl_default),
          ("seed_data", c_seed_data), ("seed_idempotent", c_seed_idempotent), ("tests_run", c_tests_run), ("tests_detect_breakage", c_tests_detect), ("concurrent", c_concurrent),
          ("ui_static_pages", c_ui_static), ("ui_register", c_ui_register), ("ui_register_error", c_ui_register_error), ("ui_login", c_ui_login), ("ui_login_error", c_ui_login_error),
          ("ui_anonymous_redirect", c_ui_anon_redirect), ("ui_create", c_ui_create), ("ui_paging", c_ui_paging), ("ui_delete", c_ui_delete), ("ui_logout", c_ui_logout),
          ("ui_child_add", c_ui_c_add), ("ui_child_done_delete", c_ui_c_done_delete), ("ui_filter_export", c_ui_filter_export), ("ui_admin", c_ui_admin),
          ("ui_admin_forbidden", c_ui_admin_forbidden), ("ui_escape_html", c_ui_escape)]


def score(root, variant: str = "a", only=None) -> dict:
    root = Path(root)
    V.clear()
    V.update(spec.V[variant])
    V["variant"] = variant
    checks = [c for c in CHECKS if only is None or c[0] in only]
    res = {"gate": (root / "app" / "server.py").is_file(), "passed": [], "failed": {}, "score": 0.0, "total": len(checks)}
    e = Env(root)
    pw = None
    try:
        needs_ui = any(n.startswith("ui_") for n, _ in checks)
        if needs_ui:
            try:
                from playwright.sync_api import sync_playwright
                pw = sync_playwright().start()
                e.browser = pw.chromium.launch()
            except Exception as x:  # noqa: BLE001
                res["failed"]["(browser)"] = f"{type(x).__name__}"
        main_err = ""
        try:
            e.start_main()
        except Exception as x:  # noqa: BLE001
            main_err = (str(x).splitlines() or [type(x).__name__])[0][:200]
        for name, fn in checks:
            try:
                if main_err and name not in ("layout", "readme", "seed_data", "seed_idempotent", "tests_run", "tests_detect_breakage") and not name.startswith("rate_limit") and name not in (
                        "db_created", "session_survives_restart", "data_survives_restart"):
                    raise AssertionError(f"the server did not start: {main_err}")
                if name.startswith("ui_") and e.browser is None:
                    raise AssertionError("no headless Chromium here")
                fn(e)
                res["passed"].append(name)
            except Exception as x:  # noqa: BLE001 - an assertion, a refused connection, a timeout: this check fails
                res["failed"][name] = (str(x).splitlines() or [type(x).__name__])[0][:200]
            if e.browser is not None:
                for ctx in list(e.browser.contexts):
                    ctx.close()
    finally:
        if e.browser is not None:
            e.browser.close()
        if pw is not None:
            pw.stop()
        e.close()
    res["failed"].pop("(browser)", None)
    res["score"] = round(len(res["passed"]) / len(checks), 4)
    return res


if __name__ == "__main__":
    print(json.dumps(score(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "a"), indent=1))
