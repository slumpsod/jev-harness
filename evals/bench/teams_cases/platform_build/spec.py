"""The shared facts of the platform_build task: what differs between the main task (a, projects and tasks) and the held-out one (b, shelves and books),
and the request filler. Used by check.py, make_ref.py and teams.py. Reference-solution templates use the same @KEY@ tokens."""
from __future__ import annotations

import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent

V = {
    "a": {
        "APP": "Tasklane", "P": "project", "PS": "projects", "C": "task", "CS": "tasks", "TEXT": "title", "ENUM": "status", "E1": "todo", "E2": "doing", "E3": "done",
        "INT": "priority", "PDESC": "description", "MAXPP": 50, "DEFPP": 10, "UIPER": 5,
        "ADMIN": "admin", "ADMINPW": "Admin#pass1", "USER": "demo", "USERPW": "Demo#pass1", "SEEDP": ["Alpha", "Beta", "Gamma"],
        "THEME": "a small team's task tracker: projects that own tasks",
    },
    "b": {
        "APP": "Shelfmark", "P": "shelf", "PS": "shelves", "C": "book", "CS": "books", "TEXT": "title", "ENUM": "state", "E1": "available", "E2": "loaned", "E3": "lost",
        "INT": "rating", "PDESC": "note", "MAXPP": 30, "DEFPP": 8, "UIPER": 4,
        "ADMIN": "root", "ADMINPW": "Root#pass9", "USER": "guest", "USERPW": "Guest#pass9", "SEEDP": ["North", "South", "East"],
        "THEME": "a small library's catalogue: shelves that hold books",
    },
}


def tokens(variant: str) -> dict:
    v = V[variant]
    return {**v, "SEEDPJ": json.dumps(v["SEEDP"]), "ENUMS": f"{v['E1']}, {v['E2']}, {v['E3']}"}


def fill(text: str, variant: str) -> str:
    for k, val in tokens(variant).items():
        text = text.replace(f"@{k}@", str(val))
    left = re.search(r"@[A-Z0-9]+@", text)
    assert not left, left.group(0)
    return text
