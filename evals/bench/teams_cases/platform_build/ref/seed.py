"""Seed the database with demo data. python app/seed.py --db PATH (safe to run again)."""
import argparse

import server

ENUMS = ["@E1@", "@E2@", "@E3@"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", required=True)
    a = ap.parse_args()
    server.init_db(a.db)
    db = server.connect(a.db)
    ids = {}
    for name, pw, role in (("@ADMIN@", "@ADMINPW@", "admin"), ("@USER@", "@USERPW@", "user")):
        r = db.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()
        if r:
            ids[name] = r["id"]
        else:
            ids[name] = db.execute("INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)", (name, server.hash_password(pw), role)).lastrowid
    owner = ids["@USER@"]
    for pname in @SEEDPJ@:
        r = db.execute("SELECT id FROM @PS@ WHERE name = ? AND owner_id = ?", (pname, owner)).fetchone()
        if r:
            continue
        pid = db.execute("INSERT INTO @PS@ (name, @PDESC@, owner_id, created_at) VALUES (?, ?, ?, ?)", (pname, "", owner, server.now())).lastrowid
        for i, (st, pr) in enumerate(zip([ENUMS[0], ENUMS[1], ENUMS[2], ENUMS[0]], [1, 3, 5, 4]), 1):
            db.execute("INSERT INTO @CS@ (@P@_id, @TEXT@, @ENUM@, @INT@, created_at) VALUES (?, ?, ?, ?, ?)", (pid, f"{pname} item {i}", st, pr, server.now()))
    db.commit()
    db.close()
    print("seeded")


if __name__ == "__main__":
    main()
