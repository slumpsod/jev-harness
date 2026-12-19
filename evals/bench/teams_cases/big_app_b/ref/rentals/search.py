def find_items(items, query):
    q = query.strip().lower()
    if not q:
        return []
    hits = [i for i in items if q in i["name"].lower() or q in i["sku"].lower()]
    return sorted(hits, key=lambda i: (0 if i["sku"].lower() == q else 1, i["name"].lower()))


def by_category(items, category):
    return [i for i in items if i["category"] == category]


def filter_tags(items, tags, mode="all"):
    if mode not in ("all", "any"):
        raise ValueError("mode is all or any")
    want = {t.strip().lower() for t in tags}
    if not want:
        return list(items)
    fn = all if mode == "all" else any
    return [i for i in items if fn(t in i["tags"] for t in want)]


def available_only(items, rentals):
    return [i for i in items if i["qty"] - sum(r["qty"] for r in rentals if r["sku"] == i["sku"] and r["returned"] is None) > 0]


def sort_items(items, key="name", reverse=False):
    if key not in ("name", "rate", "qty"):
        raise ValueError("bad key")
    k = {"name": lambda i: (i["name"].lower(),), "rate": lambda i: (i["daily_rate"], i["name"].lower()), "qty": lambda i: (i["qty"], i["name"].lower())}[key]
    return sorted(items, key=k, reverse=reverse)


def paginate(items, page, per_page=5):
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page start at 1")
    pages = max(1, -(-len(items) // per_page))
    return list(items[(page - 1) * per_page: page * per_page]), pages
