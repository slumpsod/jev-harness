"""@APP@ server: JSON API + SQLite + static files. python app/server.py --port PORT --db PATH [--rate-window S] [--rate-max N]"""
import argparse
import csv
import hashlib
import hmac
import io
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

STATIC = Path(__file__).resolve().parent / "static"
ENUMS = ["@E1@", "@E2@", "@E3@"]
MAXPP, DEFPP = @MAXPP@, @DEFPP@
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user');
CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS @PS@ (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, @PDESC@ TEXT NOT NULL DEFAULT '', owner_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS @CS@ (id INTEGER PRIMARY KEY AUTOINCREMENT, @P@_id INTEGER NOT NULL REFERENCES @PS@(id) ON DELETE CASCADE, @TEXT@ TEXT NOT NULL, @ENUM@ TEXT NOT NULL, @INT@ INTEGER NOT NULL, created_at TEXT NOT NULL);
"""
P_FIELDS = ["id", "name", "@PDESC@", "owner_id", "created_at"]
C_FIELDS = ["id", "@P@_id", "@TEXT@", "@ENUM@", "@INT@", "created_at"]


def connect(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    return db


def init_db(path):
    db = connect(path)
    db.executescript(SCHEMA)
    db.commit()
    db.close()


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def hash_password(pw):
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 60000).hex()
    return f"pbkdf2_sha256${salt}${h}"


def check_password(pw, stored):
    try:
        _, salt, h = stored.split("$")
        return hmac.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 60000).hex(), h)
    except ValueError:
        return False


class Err(Exception):
    def __init__(self, status, body, headers=None):
        self.status, self.body, self.headers = status, body, headers or {}


def validation(fields):
    return Err(400, {"error": "validation_failed", "fields": fields})


def text_field(body, name, lo, hi, required=True, default=""):
    """-> (value or None, code or None)"""
    if name not in body or body[name] is None or body[name] == "":
        return (None, "required") if required else (default, None)
    v = body[name]
    if not isinstance(v, str):
        return None, "not_string"
    if len(v) < lo:
        return None, "too_short"
    if len(v) > hi:
        return None, "too_long"
    return v, None


def int_field(body, name, lo, hi, default):
    if name not in body:
        return default, None
    v = body[name]
    if isinstance(v, bool) or not isinstance(v, int):
        return None, "not_integer"
    if v < lo or v > hi:
        return None, "out_of_range"
    return v, None


def parse_p_body(body):
    fields, out = {}, {}
    out["name"], c = text_field(body, "name", 1, 50)
    if c:
        fields["name"] = c
    out["@PDESC@"], c = text_field(body, "@PDESC@", 0, 200, required=False)
    if c:
        fields["@PDESC@"] = c
    if fields:
        raise validation(fields)
    return out


def parse_c_body(body):
    fields, out = {}, {}
    out["@TEXT@"], c = text_field(body, "@TEXT@", 1, 80)
    if c:
        fields["@TEXT@"] = c
    v = body.get("@ENUM@", ENUMS[0])
    if "@ENUM@" in body and v not in ENUMS:
        fields["@ENUM@"] = "invalid_choice"
    out["@ENUM@"] = v
    out["@INT@"], c = int_field(body, "@INT@", 1, 5, 3)
    if c:
        fields["@INT@"] = c
    if fields:
        raise validation(fields)
    return out


def qint(q, name, lo, hi, default=None):
    if name not in q:
        return default
    s = q[name][0]
    try:
        v = int(s)
    except ValueError:
        raise validation({name: "not_integer"})
    if v < lo or v > hi:
        raise validation({name: "out_of_range"})
    return v


class Limiter:
    def __init__(self, window, maxn):
        self.window, self.maxn, self.fails, self.lock = window, maxn, {}, threading.Lock()

    def _prune(self, ip):
        t = time.time()
        self.fails[ip] = [x for x in self.fails.get(ip, []) if t - x < self.window]
        return self.fails[ip]

    def blocked(self, ip):
        with self.lock:
            f = self._prune(ip)
            if len(f) >= self.maxn:
                return max(1, int(self.window - (time.time() - f[0])) + 1)
            return 0

    def fail(self, ip):
        with self.lock:
            self._prune(ip).append(time.time())


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "@APP@"

    def log_message(self, *a):
        pass

    # ---- plumbing
    def send(self, status, body=None, headers=None, raw=None, ctype="application/json"):
        self._out = (status, body, headers, raw, ctype)

    def flush(self):
        status, body, headers, raw, ctype = self._out
        data = raw if raw is not None else (b"" if body is None else json.dumps(body).encode())
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data) if status != 204 else 0))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if status != 204:
            self.wfile.write(data)

    def body_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            d = json.loads(raw.decode() or "null")
        except ValueError:
            raise Err(400, {"error": "invalid_json"})
        if not isinstance(d, dict):
            raise Err(400, {"error": "invalid_json"})
        return d

    def user(self, db):
        c = self.headers.get("Cookie") or ""
        m = re.search(r"(?:^|;\s*)session=([^;]+)", c)
        if not m:
            return None
        return db.execute("SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token = ?", (m.group(1),)).fetchone()

    def need_user(self, db):
        u = self.user(db)
        if not u:
            raise Err(401, {"error": "unauthorized"})
        return u

    def handle_any(self, method):
        try:
            url = urlparse(self.path)
            path, q = url.path, parse_qs(url.query)
            if not path.startswith("/api/") and path != "/api":
                if method != "GET":
                    raise Err(405, {"error": "method_not_allowed"})
                self.static(path)
                return self.flush()
            db = connect(self.server.db_path)
            try:
                self.route(db, method, path.rstrip("/"), q)
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()
        except Err as e:
            self.send(e.status, e.body, e.headers)
        except Exception as e:  # noqa: BLE001
            self.send(500, {"error": "server_error", "detail": str(e)})
        self.flush()

    def do_GET(self):
        self.handle_any("GET")

    def do_POST(self):
        self.handle_any("POST")

    def do_PUT(self):
        self.handle_any("PUT")

    def do_DELETE(self):
        self.handle_any("DELETE")

    def do_PATCH(self):
        self.handle_any("PATCH")

    def static(self, path):
        name = "index.html" if path == "/" else path.lstrip("/")
        f = (STATIC / name).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            raise Err(404, {"error": "not_found"})
        self.send(200, raw=f.read_bytes(), ctype=(mimetypes.guess_type(f.name)[0] or "application/octet-stream") + ("; charset=utf-8" if f.suffix in (".html", ".js", ".css") else ""))

    # ---- routes
    def route(self, db, method, path, q):
        routes = [
            (r"/api/health", {"GET": self.health}),
            (r"/api/register", {"POST": self.register}),
            (r"/api/login", {"POST": self.login}),
            (r"/api/logout", {"POST": self.logout}),
            (r"/api/me", {"GET": self.me}),
            (r"/api/@PS@", {"GET": self.list_p, "POST": self.create_p}),
            (r"/api/@PS@/(\d+)", {"GET": self.get_p, "PUT": self.put_p, "DELETE": self.del_p}),
            (r"/api/@PS@/(\d+)/@CS@", {"POST": self.create_c}),
            (r"/api/@CS@", {"GET": self.list_c}),
            (r"/api/@CS@/export\.csv", {"GET": self.export_c}),
            (r"/api/@CS@/(\d+)", {"GET": self.get_c, "PUT": self.put_c, "DELETE": self.del_c}),
            (r"/api/admin/users", {"GET": self.admin_list}),
            (r"/api/admin/users/(\d+)", {"PUT": self.admin_put, "DELETE": self.admin_del}),
        ]
        for pat, methods in routes:
            m = re.fullmatch(pat, path)
            if m:
                if method not in methods:
                    raise Err(405, {"error": "method_not_allowed"})
                return methods[method](db, q, *[int(x) for x in m.groups()])
        raise Err(404, {"error": "not_found"})

    def health(self, db, q):
        self.send(200, {"status": "ok"})

    def register(self, db, q):
        body = self.body_json()
        f = {}
        u, c = text_field(body, "username", 3, 20)
        if c:
            f["username"] = c
        elif not re.fullmatch(r"[a-z0-9_]+", u):
            f["username"] = "invalid_format"
        p, c = text_field(body, "password", 8, 72)
        if c:
            f["password"] = c
        if f:
            raise validation(f)
        if db.execute("SELECT 1 FROM users WHERE lower(username) = ?", (u.lower(),)).fetchone():
            raise Err(409, {"error": "conflict", "fields": {"username": "taken"}})
        cur = db.execute("INSERT INTO users (username, password_hash, role) VALUES (?, ?, 'user')", (u, hash_password(p)))
        self.send(201, {"id": cur.lastrowid, "username": u, "role": "user"})

    def login(self, db, q):
        ip = self.client_address[0]
        wait = self.server.limiter.blocked(ip)
        if wait:
            raise Err(429, {"error": "rate_limited"}, {"Retry-After": str(wait)})
        body = self.body_json()
        f = {}
        for k in ("username", "password"):
            if not isinstance(body.get(k), str) or body.get(k) == "":
                f[k] = "required" if body.get(k) in (None, "") else "not_string"
        if f:
            raise validation(f)
        u = db.execute("SELECT * FROM users WHERE username = ?", (body["username"],)).fetchone()
        ok = check_password(body["password"], u["password_hash"]) if u else (hash_password(body["password"]) and False)
        if not ok:
            self.server.limiter.fail(ip)
            raise Err(401, {"error": "invalid_credentials"})
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)", (token, u["id"], now()))
        self.send(200, {"id": u["id"], "username": u["username"], "role": u["role"]}, {"Set-Cookie": f"session={token}; HttpOnly; Path=/; SameSite=Lax"})

    def logout(self, db, q):
        c = self.headers.get("Cookie") or ""
        m = re.search(r"(?:^|;\s*)session=([^;]+)", c)
        if m:
            db.execute("DELETE FROM sessions WHERE token = ?", (m.group(1),))
        self.send(204, headers={"Set-Cookie": "session=; HttpOnly; Path=/; Max-Age=0"})

    def me(self, db, q):
        u = self.need_user(db)
        self.send(200, {"id": u["id"], "username": u["username"], "role": u["role"]})

    # ---- paging helpers
    def paged(self, db, q, sql_from, where, args, order, cols, shape):
        bad = {}
        page = per = None
        for name, lo, hi, dflt in (("page", 1, 10 ** 9, 1), ("per_page", 1, MAXPP, DEFPP)):
            try:
                v = qint(q, name, lo, hi, dflt)
            except Err as e:
                bad.update(e.body["fields"])
                continue
            if name == "page":
                page = v
            else:
                per = v
        if bad:
            raise validation(bad)
        total = db.execute(f"SELECT COUNT(*) FROM {sql_from} WHERE {where}", args).fetchone()[0]
        rows = db.execute(f"SELECT {cols} FROM {sql_from} WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", args + [per, (page - 1) * per]).fetchall()
        return {"items": [shape(r) for r in rows], "page": page, "per_page": per, "total": total, "pages": -(-total // per)}

    # ---- @PS@
    def p_obj(self, r):
        return {k: r[k] for k in P_FIELDS}

    def c_obj(self, r):
        return {k: r[k] for k in C_FIELDS}

    def own_p(self, db, u, pid):
        r = db.execute("SELECT * FROM @PS@ WHERE id = ?", (pid,)).fetchone()
        if not r:
            raise Err(404, {"error": "not_found"})
        if r["owner_id"] != u["id"] and u["role"] != "admin":
            raise Err(403, {"error": "forbidden"})
        return r

    def list_p(self, db, q):
        u = self.need_user(db)
        where, args = ("1=1", []) if u["role"] == "admin" else ("owner_id = ?", [u["id"]])
        self.send(200, self.paged(db, q, "@PS@", where, args, "id", "*", self.p_obj))

    def create_p(self, db, q):
        u = self.need_user(db)
        d = parse_p_body(self.body_json())
        cur = db.execute("INSERT INTO @PS@ (name, @PDESC@, owner_id, created_at) VALUES (?, ?, ?, ?)", (d["name"], d["@PDESC@"], u["id"], now()))
        self.send(201, self.p_obj(db.execute("SELECT * FROM @PS@ WHERE id = ?", (cur.lastrowid,)).fetchone()))

    def get_p(self, db, q, pid):
        self.send(200, self.p_obj(self.own_p(db, self.need_user(db), pid)))

    def put_p(self, db, q, pid):
        self.own_p(db, self.need_user(db), pid)
        d = parse_p_body(self.body_json())
        db.execute("UPDATE @PS@ SET name = ?, @PDESC@ = ? WHERE id = ?", (d["name"], d["@PDESC@"], pid))
        self.send(200, self.p_obj(db.execute("SELECT * FROM @PS@ WHERE id = ?", (pid,)).fetchone()))

    def del_p(self, db, q, pid):
        self.own_p(db, self.need_user(db), pid)
        db.execute("DELETE FROM @PS@ WHERE id = ?", (pid,))
        self.send(204)

    # ---- @CS@
    def own_c(self, db, u, cid):
        r = db.execute("SELECT c.*, p.owner_id FROM @CS@ c JOIN @PS@ p ON p.id = c.@P@_id WHERE c.id = ?", (cid,)).fetchone()
        if not r:
            raise Err(404, {"error": "not_found"})
        if r["owner_id"] != u["id"] and u["role"] != "admin":
            raise Err(403, {"error": "forbidden"})
        return r

    def create_c(self, db, q, pid):
        u = self.need_user(db)
        self.own_p(db, u, pid)
        d = parse_c_body(self.body_json())
        cur = db.execute("INSERT INTO @CS@ (@P@_id, @TEXT@, @ENUM@, @INT@, created_at) VALUES (?, ?, ?, ?, ?)", (pid, d["@TEXT@"], d["@ENUM@"], d["@INT@"], now()))
        self.send(201, self.c_obj(db.execute("SELECT * FROM @CS@ WHERE id = ?", (cur.lastrowid,)).fetchone()))

    def get_c(self, db, q, cid):
        self.send(200, self.c_obj(self.own_c(db, self.need_user(db), cid)))

    def put_c(self, db, q, cid):
        self.own_c(db, self.need_user(db), cid)
        d = parse_c_body(self.body_json())
        db.execute("UPDATE @CS@ SET @TEXT@ = ?, @ENUM@ = ?, @INT@ = ? WHERE id = ?", (d["@TEXT@"], d["@ENUM@"], d["@INT@"], cid))
        self.send(200, self.c_obj(db.execute("SELECT * FROM @CS@ WHERE id = ?", (cid,)).fetchone()))

    def del_c(self, db, q, cid):
        self.own_c(db, self.need_user(db), cid)
        db.execute("DELETE FROM @CS@ WHERE id = ?", (cid,))
        self.send(204)

    def c_query(self, u, q):
        where, args = ["1=1"], []
        if u["role"] != "admin":
            where.append("p.owner_id = ?")
            args.append(u["id"])
        pid = qint(q, "@P@_id", -(10 ** 12), 10 ** 12)
        if pid is not None:
            where.append("c.@P@_id = ?")
            args.append(pid)
        if "@ENUM@" in q:
            if q["@ENUM@"][0] not in ENUMS:
                raise validation({"@ENUM@": "invalid_choice"})
            where.append("c.@ENUM@ = ?")
            args.append(q["@ENUM@"][0])
        mn = qint(q, "@INT@_min", 1, 5)
        if mn is not None:
            where.append("c.@INT@ >= ?")
            args.append(mn)
        if "q" in q and q["q"][0] != "":
            where.append("instr(lower(c.@TEXT@), lower(?)) > 0")
            args.append(q["q"][0])
        sort = q.get("sort", ["id"])[0]
        orders = {"id": "c.id", "-id": "c.id DESC", "@INT@": "c.@INT@, c.id", "-@INT@": "c.@INT@ DESC, c.id", "@TEXT@": "c.@TEXT@ COLLATE NOCASE, c.id"}
        if sort not in orders:
            raise validation({"sort": "invalid_choice"})
        return " AND ".join(where), args, orders[sort]

    def list_c(self, db, q):
        u = self.need_user(db)
        where, args, order = self.c_query(u, q)
        self.send(200, self.paged(db, q, "@CS@ c JOIN @PS@ p ON p.id = c.@P@_id", where, args, order, "c.*", self.c_obj))

    def export_c(self, db, q):
        u = self.need_user(db)
        where, args, order = self.c_query(u, q)
        rows = db.execute(f"SELECT c.* FROM @CS@ c JOIN @PS@ p ON p.id = c.@P@_id WHERE {where} ORDER BY {order}", args).fetchall()
        buf = io.StringIO(newline="")
        w = csv.writer(buf, lineterminator="\r\n")
        w.writerow(C_FIELDS)
        for r in rows:
            w.writerow([r[k] for k in C_FIELDS])
        self.send(200, raw=buf.getvalue().encode("utf-8"), ctype="text/csv; charset=utf-8", headers={"Content-Disposition": "attachment; filename=@CS@.csv"})

    # ---- admin
    def need_admin(self, db):
        u = self.need_user(db)
        if u["role"] != "admin":
            raise Err(403, {"error": "forbidden"})
        return u

    def admin_list(self, db, q):
        self.need_admin(db)
        self.send(200, self.paged(db, q, "users", "1=1", [], "id", "id, username, role", lambda r: {"id": r["id"], "username": r["username"], "role": r["role"]}))

    def admin_put(self, db, q, uid):
        self.need_admin(db)
        if not db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
            raise Err(404, {"error": "not_found"})
        body = self.body_json()
        role = body.get("role")
        if role in (None, ""):
            raise validation({"role": "required"})
        if role not in ("admin", "user"):
            raise validation({"role": "invalid_choice"})
        db.execute("UPDATE users SET role = ? WHERE id = ?", (role, uid))
        r = db.execute("SELECT id, username, role FROM users WHERE id = ?", (uid,)).fetchone()
        self.send(200, {"id": r["id"], "username": r["username"], "role": r["role"]})

    def admin_del(self, db, q, uid):
        me = self.need_admin(db)
        if not db.execute("SELECT 1 FROM users WHERE id = ?", (uid,)).fetchone():
            raise Err(404, {"error": "not_found"})
        if uid == me["id"]:
            raise validation({"id": "self"})
        db.execute("DELETE FROM users WHERE id = ?", (uid,))
        self.send(204)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--db", required=True)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--rate-window", type=float, default=60)
    ap.add_argument("--rate-max", type=int, default=5)
    a = ap.parse_args()
    init_db(a.db)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    srv.daemon_threads = True
    srv.db_path = a.db
    srv.limiter = Limiter(a.rate_window, a.rate_max)
    srv.serve_forever()


if __name__ == "__main__":
    main()
