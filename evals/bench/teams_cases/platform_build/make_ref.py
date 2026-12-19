"""Builds the reference platform project (what a team should deliver) into a folder: the offline tests use it to prove the scorer gives 1.0.

build(dest, variant="a") -> dest.  Pure file writing (no browser needed).
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
_s = importlib.util.spec_from_file_location("platform_spec", HERE / "spec.py")
spec = importlib.util.module_from_spec(_s)
_s.loader.exec_module(spec)


def build(dest: Path, variant: str = "a") -> Path:
    dest = Path(dest)
    ref = HERE / "ref"
    for sub in ("app/static", "tests"):
        (dest / sub).mkdir(parents=True, exist_ok=True)
    out = {"server.py": "app/server.py", "seed.py": "app/seed.py", "README.md": "README.md", "tests/test_api.py": "tests/test_api.py", "static/index.html": "app/static/index.html",
           "static/app.js": "app/static/app.js", "static/admin.html": "app/static/admin.html", "static/PSHTML.tmpl": f"app/static/{spec.V[variant]['PS']}.html",
           "static/PHTML.tmpl": f"app/static/{spec.V[variant]['P']}.html"}
    for src, dst in out.items():
        (dest / dst).write_text(spec.fill((ref / src).read_text(encoding="utf-8"), variant), encoding="utf-8")
    return dest


if __name__ == "__main__":
    import sys
    print(build(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "a"))
