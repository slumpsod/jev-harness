"""The user's Blueprint space, pre-imported as `blueprint`: teams of assistants drawn as a node graph -
you compose them, the user runs them. Use it when a project is several parts that different assistants
should do in order ("make a tower defense game called God Tower, hand-painted style, campaign about
non-believers trying to take down the holy tower" is research, story, build and test - a team, not one
turn). Compose: pick the cast, write the part each worker plays, wire the order, save. The user edits
and runs it on the dashboard's Blueprint page, or asks you to change it. Running is theirs, not yours.

    blueprint.personas()                        # the assistants you can cast, and what each is for
    blueprint.create("God Tower", "hand-painted tower defense campaign", [
        {"title": "Research", "persona": "daily_assistant", "desc": "what tower defense games do well"},
        {"title": "Story", "desc": "the campaign: non-believers vs the holy tower"},   # no persona: Jev routes it
        {"title": "Build", "persona": "high_end_dev", "desc": "build the game"}])      # wired in the order given
    blueprint.create("Branchy", "...", [...], wires=[["Research", "Story"], ["Story", "Build"]])
    blueprint.list()                            # the saved blueprints, with how the last run went
    blueprint.show("God Tower")                 # the whole graph: workers, wires, order
    blueprint.update("God Tower", description="...", workers=[...], wires=[...])
    blueprint.runs("God Tower", 3)              # what the last runs did
    blueprint.delete("God Tower")

`bp` is an id or part of a name (an error lists the candidates when it is ambiguous). A worker may be
plain {"title": "Story", "desc": "..."} (Jev routes the persona at run time), or name one from
personas(), or reuse a saved team as one node: {"title": "Scout", "block": <id or name>}, or lead others:
{"title": "Director", "persona": ..., "team": ["Art", "Code"]} - the team is wired into it, and it gives
them briefs and judges their work instead of them running on their own (any worker can lead; a lead can
be on another lead's team). Titles are
unique within a team (wires name workers by title). An assistant may also carry a `model` dict
({"provider", "model" required; think/effort/thinking/temperature/max_tokens/context_length/native_tools/
extra/fallback optional}) pinning what its turns run on, over Jev's tier pick and the global models swaps;
a block worker cannot. The `desc` is what the worker sees of the request:
carry the user's own words into it. A loop is refused; the store checks the graph before it saves.
"""
from __future__ import annotations

import builtins
import re as _re

from jevh import blueprint as core
from jevh.blueprint import BlueprintError  # noqa: F401 - (the worker sees it as blueprint.BlueprintError)

_store: core.Blueprints | None = None


def _bps() -> core.Blueprints:
    global _store
    if _store is None:
        from jevh.config import load_config
        cfg = load_config()
        _store = core.Blueprints(core.default_path(), core.settings(cfg.raw))
    return _store


def _reset() -> None:
    """Drop the cached store (tests point JEVH_BLUEPRINT_DB at a store of their own)."""
    global _store
    _store = None


def _cast() -> dict[str, str]:
    """The assistants you can cast: {name: description}. Drafts (not yet approved) are not in it."""
    from jevh.config import load_config
    from jevh.personas import load_personas
    return {p.name: p.description for p in load_personas(load_config().personas_dirs).values()}


def personas() -> list[dict]:
    """The assistants a blueprint can cast: [{name, description}]. A worker with no persona is left to
    Jev to route at run time."""
    return [{"name": n, "description": d} for n, d in sorted(_cast().items())]


def _slug(title: str, seen: set[str]) -> str:
    s = _re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:30] or "node"
    nid, i = s, 2
    while nid in seen:
        nid = f"{s}-{i}"
        i += 1
    seen.add(nid)
    return nid


def _norm_workers(workers, cast: dict[str, str], bps: core.Blueprints) -> list[dict]:
    """The workers as nodes: ids from the titles, laid out left to right. A worker is
    {"title", "persona"?, "desc"?, "block"?} or a plain title string."""
    if isinstance(workers, (str, dict)):
        workers = [workers]
    if not isinstance(workers, builtins.list) or not workers:
        raise BlueprintError("workers is a list of {title, persona, desc} - at least one")
    known = set(cast)
    seen: set[str] = set()
    titles: set[str] = set()
    out = []
    for i, w in enumerate(workers):
        if isinstance(w, str):
            w = {"title": w}
        if not isinstance(w, dict):
            raise BlueprintError(f"worker {i + 1} is not a title or a {{title, persona, desc}}")
        title = " ".join(str(w.get("title") or "").split())[:80]
        if not title:
            raise BlueprintError(f"worker {i + 1} has no title")
        if title.lower() in titles:
            raise BlueprintError(f"two workers share the title '{title}'; titles must be distinct so wires can name them")
        titles.add(title.lower())
        desc = str(w.get("desc") or w.get("description") or "")
        block = w.get("block")
        if block is not None and str(block).strip() != "":
            if w.get("model") is not None:
                raise BlueprintError(f"worker {i + 1}: only an assistant can pin a model (a block cannot)")
            bid = _resolve_block(block, bps)
            node = {"id": _slug(title, seen), "kind": "block", "title": title, "desc": desc,
                    "persona": None, "block": bid, "x": 40 + i * 230, "y": 70}
        else:
            persona = w.get("persona")
            if persona is not None and str(persona).strip() != "":
                persona = str(persona).strip()
                if persona not in known:
                    raise BlueprintError(f"'{persona}' is not an assistant here; cast one of: {', '.join(sorted(known))}")
            else:
                persona = None
            node = {"id": _slug(title, seen), "kind": "agent", "title": title, "desc": desc,
                    "persona": persona, "block": None, "x": 40 + i * 230, "y": 70}
            if w.get("model") is not None:      # raw: the store's _norm_nodes validates it on save
                node["model"] = w["model"]
            if w.get("lead") or w.get("team"):
                node["lead"] = True
        out.append(node)
    return out


def _resolve_block(block, bps: core.Blueprints) -> int:
    """A saved blueprint by id or (part of) name, for a worker that uses it as one node."""
    s = str(block).strip()
    if s.lstrip("#").isdigit():
        b = bps.get(int(s.lstrip("#")))
        if b is None:
            have = ", ".join(f"{x['id']} {x['name']}" for x in bps.blueprints())
            raise BlueprintError(f"no saved blueprint {s} to use as a block" + (f"; saved: {have}" if have else " (none saved yet)"))
        return b["id"]
    hits = [b for b in bps.blueprints() if s.lower() in b["name"].lower()]
    if len(hits) == 1:
        return hits[0]["id"]
    if hits:
        raise BlueprintError(f"'{block}' matches {len(hits)} saved blueprints: " + "; ".join(f"{b['id']} {b['name']}" for b in hits))
    have = ", ".join(f"{b['id']} {b['name']}" for b in bps.blueprints())
    raise BlueprintError(f"no saved blueprint '{block}' to use as a block" + (f"; saved: {have}" if have else " (none saved yet)"))


def _team_wires(workers, nodes: list[dict]) -> list[dict]:
    """A worker given as {"title": "Director", "team": ["Art", "Code"]} leads them: each is wired into it."""
    if isinstance(workers, (str, dict)):
        workers = [workers]
    out = []
    for w, n in zip(workers, nodes):
        team = w.get("team") if isinstance(w, dict) else None
        if team:
            if isinstance(team, str):
                team = [team]
            for m in team:
                out.append([m, n["id"]])
    return out


def _norm_wires(wires, nodes: list[dict]) -> list[dict]:
    """The wires as {from, to} node ids: by title or id. None wires them in the order given."""
    by: dict[str, str] = {}
    for n in nodes:
        by.setdefault(n["id"].lower(), n["id"])
        if n["title"]:
            by.setdefault(n["title"].lower(), n["id"])
    if wires is None:
        return [{"from": nodes[i]["id"], "to": nodes[i + 1]["id"]} for i in range(len(nodes) - 1)]
    if not isinstance(wires, builtins.list):
        raise BlueprintError("wires is a list of [from, to] pairs of titles or ids")
    out = []
    for w in wires:
        if isinstance(w, dict):
            a, b = w.get("from"), w.get("to")
        elif isinstance(w, (builtins.list, tuple)) and len(w) == 2:
            a, b = w
        else:
            raise BlueprintError(f"a wire is a [from, to] pair of titles or ids, not {w!r}")
        fa, fb = by.get(str(a).strip().lower()), by.get(str(b).strip().lower())
        if not fa or not fb:
            raise BlueprintError(f"wire {a!r} -> {b!r} names a worker that is not in this team; the workers are: "
                                 + ", ".join(repr(n["title"] or n["id"]) for n in nodes))
        out.append({"from": fa, "to": fb})
    return out


def _find(bp) -> dict:
    """A blueprint by id or (part of) name; an error lists the candidates when it is not one."""
    bps = _bps()
    s = str(bp).strip()
    if s.lstrip("#").isdigit():
        b = bps.get(int(s.lstrip("#")))
        if b is not None:
            return b
    else:
        hits = [b for b in bps.blueprints() if s.lower() in b["name"].lower()]
        if len(hits) == 1:
            return hits[0]
        if hits:
            raise BlueprintError(f"'{bp}' matches {len(hits)} blueprints: " + "; ".join(f"{b['id']} {b['name']}" for b in hits))
    all_b = bps.blueprints()
    tail = "; saved: " + ", ".join(f"{b['id']} {b['name']}" for b in all_b) if all_b else " (none saved yet)"
    raise BlueprintError(f"no blueprint '{bp}'{tail}")


def _summary(b: dict) -> dict:
    titles = {n["id"]: (n["title"] or n["id"]) for n in b["nodes"]}
    return {"id": b["id"], "name": b["name"], "description": b["description"], "is_block": b["is_block"],
            "workers": len(b["nodes"]), "wires": len(b["edges"]), "options": b.get("options") or {},
            "order": [titles[i] for i in core.order(b["nodes"], b["edges"])],
            "last": (b.get("last") or {}).get("status") if b.get("last") else None}


def create(name: str, description: str, workers, wires=None, is_block: bool = False, options=None) -> dict:
    """Compose a blueprint and save it: [{title, persona?, desc?, block?, model?}] workers (an assistant's
    `model` pins the model its turns run on), wired in the order
    given unless you pass wires (pairs of titles or ids). `options` only when the user asks for them:
    {"mode": "lead"} (one assistant plans, briefs and checks the rest; "lead_persona": who), {"parallel": 4}
    (independent branches side by side, 1 to 8 at once; they share a live board of notes unless {"board": False}), {"on_fail": "stop"}, {"check": False},
    {"loop": {"from": "Review", "to": "Lead", "passes": 3}} (when Review is done and does not pass the work, it goes back to
    Lead with the review and everything from Lead to Review works again, at most 3 times in all). -> the summary (id, order)."""
    bps = _bps()
    cast = _cast()
    nodes = _norm_workers(workers, cast, bps)
    team = _team_wires(workers, nodes)
    if team and wires is None:      # (a team given: the lead's wires are those, the rest is not chained)
        wires = []
    edges = _norm_wires(None if wires is None else builtins.list(wires) + team, nodes)
    b = bps.save(name, nodes, edges, description, is_block=is_block, options=options or {})
    return _summary(b)


def list() -> list[dict]:  # noqa: A001 - (the worker reads it as blueprint.list)
    """The saved blueprints: {id, name, description, workers, wires, order, is_block, last}."""
    return [_summary(b) for b in _bps().blueprints()]


def show(bp) -> dict:
    """The whole graph: every worker (title, persona, block, desc), the wires, and the order."""
    b = _find(bp)
    titles = {n["id"]: (n["title"] or n["id"]) for n in b["nodes"]}
    return {"id": b["id"], "name": b["name"], "description": b["description"], "is_block": b["is_block"],
            "workers": [{"id": n["id"], "title": n["title"], "persona": n["persona"], "block": n["block"],
                         "desc": n["desc"], "model": n.get("model"),
                         **({"lead": True, "team": [titles[e["from"]] for e in b["edges"]
                                                                      if e["to"] == n["id"]]} if n.get("lead") else {})}
                        for n in b["nodes"]],
            "wires": [{"from": titles[e["from"]], "to": titles[e["to"]]} for e in b["edges"]],
            "order": [titles[i] for i in core.order(b["nodes"], b["edges"])]}


def update(bp, name=None, description=None, workers=None, wires=None, is_block=None, options=None) -> dict:
    """Change a saved blueprint (the user asked you to edit it). Workers replaced => its wires are
    rebuilt in the order given, unless you pass wires for the new team. -> the summary."""
    bps = _bps()
    b = _find(bp)
    nodes = _norm_workers(workers, _cast(), bps) if workers is not None else b["nodes"]
    team = _team_wires(workers, nodes) if workers is not None else []
    if team and wires is None:
        wires = []
    if wires is not None:
        edges = _norm_wires(builtins.list(wires) + team, nodes)
    elif workers is not None:
        edges = _norm_wires(None, nodes)
    else:
        edges = b["edges"]
    if options is not None:
        old = b.get("options") or {}
        if old.get("loop") and "loop" not in options:   # (new workers without one of its ends: the old loop is over)
            try:
                core._norm_loop(old["loop"], nodes, edges)
            except BlueprintError:
                old = {k: v for k, v in old.items() if k != "loop"}
        options = {**old, **options}
    nb = bps.save(name or b["name"], nodes, edges,
                  b["description"] if description is None else description,
                  is_block=b["is_block"] if is_block is None else bool(is_block), bid=b["id"],
                  options=options)
    return _summary(nb)


def runs(bp, n: int = 5) -> list[dict]:
    """What the last runs did: status, request, when, seconds, the team's answer (truncated), error."""
    b = _find(bp)
    out = []
    for r in _bps().runs(b["id"], max(1, min(int(n), 20))):
        out.append({"id": r["id"], "status": r["status"], "request": r["request"],
                    "when": core.ago(r["finished"] or r["started"]), "seconds": round(r["seconds"] or 0),
                    "answer": (r["answer"] or "")[:300], "error": r["error"], "session": r["session"]})
    return out


def delete(bp) -> dict:
    """Remove a saved blueprint (its runs go with it). -> {deleted: id}."""
    b = _find(bp)
    _bps().delete(b["id"])
    return {"deleted": b["id"]}
