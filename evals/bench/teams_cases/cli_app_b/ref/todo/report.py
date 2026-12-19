def overdue(items, today):
    rows = [i for i in items if not i["done"] and i["due"] and i["due"] < today]
    return sorted(rows, key=lambda i: (i["due"], i["id"]))


def summary(items):
    by = {}
    for i in items:
        if not i["done"]:
            by[i["priority"]] = by.get(i["priority"], 0) + 1
    return {"open": sum(1 for i in items if not i["done"]), "done": sum(1 for i in items if i["done"]),
            "by_priority": {p: by[p] for p in sorted(by)}}


def by_tag(items):
    out = {}
    for i in items:
        if i["done"]:
            continue
        for t in i["tags"]:
            out[t] = out.get(t, 0) + 1
    return {t: out[t] for t in sorted(out)}


def format_list(items):
    if not items:
        return "(nothing to do)"
    lines = []
    for i in items:
        s = f"[{'x' if i['done'] else ' '}] {i['id']} P{i['priority']} {i['title']}"
        if i["due"]:
            s += f" (due {i['due']})"
        for t in i["tags"]:
            s += f" #{t}"
        lines.append(s)
    return "\n".join(lines)
