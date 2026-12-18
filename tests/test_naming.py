"""Names that silently shadow something else (two gotchas that each cost a debugging session):

- a file named after a stdlib module (json.py, time.py, calendar.py ...) in a folder that ends up on sys.path (a bench
  script's folder is sys.path[0]) is imported by the stdlib's own `import calendar` (via email/http) instead of the
  real module, far from the cause;
- a tool module that defines a builtin's name (`def list()`, `def open()`) shadows it for the whole module, so a later
  `isinstance(x, list)` or `list(...)` calls the tool instead. Such a module must say `builtins.list` for the builtin.
"""
from __future__ import annotations

import ast
import builtins
import sys
from pathlib import Path

from jevh.config import ROOT

# modules that share a stdlib name on purpose, and why that is safe
STDLIB_NAMED_OK = {
    "jevh/calendar.py": "a submodule of the jevh package (jevh.calendar): jevh/ is never on sys.path itself",
    "jevh/tools/calendar.py": "a submodule of jevh.tools: that folder is never on sys.path itself",
    "evals/bench/calendar.py": "a script run by path, so its folder IS sys.path[0]: it removes that entry before "
                               "importing anything (see the top of the file)",
}


def _py_files(*dirs: str):
    for d in dirs:
        for p in sorted((ROOT / d).rglob("*.py")):
            if "__pycache__" not in p.parts and p.stem != "__init__":
                yield p


def test_no_module_is_named_after_a_stdlib_module_without_a_reason():
    clash = [p.relative_to(ROOT).as_posix() for p in _py_files("jevh", "evals")
             if p.stem in sys.stdlib_module_names]
    new = [c for c in clash if c not in STDLIB_NAMED_OK]
    assert not new, f"{new} shadow a stdlib module when their folder is on sys.path: rename, or list it in STDLIB_NAMED_OK"
    gone = [c for c in STDLIB_NAMED_OK if c not in clash]
    assert not gone, f"{gone} no longer exist or no longer clash: drop them from STDLIB_NAMED_OK"


def test_the_allowed_stdlib_named_bench_really_removes_its_own_folder_from_sys_path():
    src = (ROOT / "evals" / "bench" / "calendar.py").read_text(encoding="utf-8")
    assert "sys.path" in src, "evals/bench/calendar.py is allowed to share a stdlib name only because it fixes sys.path"


def _builtin_defs(tree: ast.Module) -> set[str]:
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            names |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names.add(node.target.id)
    return {n for n in names if hasattr(builtins, n) and not n.startswith("_")}


def _bare_uses(tree: ast.Module, name: str) -> list[int]:
    """Line numbers where `name` is read as a plain name in code that runs (annotations are strings under
    `from __future__ import annotations` and are skipped)."""
    skip: set[int] = set()
    lazy = any(isinstance(n, ast.ImportFrom) and n.module == "__future__" and any(a.name == "annotations" for a in n.names)
               for n in tree.body)
    if lazy:
        for n in ast.walk(tree):
            anns = []
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                anns = [a.annotation for a in n.args.posonlyargs + n.args.args + n.args.kwonlyargs
                        + [x for x in (n.args.vararg, n.args.kwarg) if x] if a.annotation] + ([n.returns] if n.returns else [])
            elif isinstance(n, ast.AnnAssign):
                anns = [n.annotation]
            for a in anns:
                skip |= {id(x) for x in ast.walk(a)}
    own = {n.name: n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name}.get(name)
    own_args = len(own.args.args) if own else 0
    callee = {id(n.func): n for n in ast.walk(tree) if isinstance(n, ast.Call)}
    out = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load) and id(n) not in skip:
            call = callee.get(id(n))
            # `list()` with no argument is the tool's own call (devices.get calls its own list()); anything else, such
            # as isinstance(x, list), list(items) or a bare reference, meant the builtin
            if call is None or (call.args or call.keywords) and not own_args:
                out.append(n.lineno)
    return out


def test_a_tool_that_defines_a_builtins_name_does_not_use_the_builtin_by_that_bare_name():
    bad = []
    for p in _py_files("jevh/tools"):
        tree = ast.parse(p.read_text(encoding="utf-8"))
        for name in _builtin_defs(tree):
            for line in _bare_uses(tree, name):
                bad.append(f"{p.relative_to(ROOT).as_posix()}:{line} uses `{name}` but the module defines its own {name}: "
                           f"say builtins.{name}")
    assert not bad, "\n".join(bad)


def test_the_builtin_shadow_check_catches_a_bare_use():
    tree = ast.parse("def list():\n    return 1\n\ndef f(x):\n    return isinstance(x, list)\n")
    assert _builtin_defs(tree) == {"list"} and _bare_uses(tree, "list") == [5]
    ok = ast.parse("import builtins\ndef list():\n    return 1\n\ndef f(x):\n    return isinstance(x, builtins.list)\n")
    assert _bare_uses(ok, "list") == []
