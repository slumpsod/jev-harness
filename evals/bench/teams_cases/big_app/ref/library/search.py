import re


def search_title(books, query):
    toks = query.lower().split()
    if not toks:
        return []
    hits = [b for b in books if all(t in b["title"].lower() for t in toks)]
    q = " ".join(toks)

    def rank(b):
        t = " ".join(b["title"].lower().split())
        return (0 if t == q else 1 if t.startswith(q) else 2, t)
    return sorted(hits, key=rank)


def _flat(s):
    return " ".join(re.sub(r"[^a-z0-9 ]", "", s.lower()).split())


def by_author(books, author):
    a = _flat(author)
    return [b for b in books if _flat(b["author"]) == a]


def filter_tags(books, tags, mode="all"):
    want = {t.strip().lower() for t in tags}
    if mode not in ("all", "any"):
        raise ValueError("mode is all or any")
    if not want:
        return list(books)
    fn = all if mode == "all" else any
    return [b for b in books if fn(t in b["tags"] for t in want)]


def available_only(books, loans):
    out = []
    for b in books:
        on = sum(1 for l in loans if l["isbn"] == b["isbn"] and l["returned"] is None)
        if b["copies"] - on > 0:
            out.append(b)
    return out


def sort_books(books, key="title", reverse=False):
    if key not in ("title", "author", "year", "copies"):
        raise ValueError("bad key")
    if key == "year":
        have = sorted((b for b in books if b["year"] is not None), key=lambda b: (b["year"], b["title"].lower()), reverse=reverse)
        return have + sorted((b for b in books if b["year"] is None), key=lambda b: b["title"].lower())
    k = (lambda b: (b[key].lower(), b["title"].lower())) if key in ("title", "author") else (lambda b: (b[key], b["title"].lower()))
    return sorted(books, key=k, reverse=reverse)


def paginate(items, page, per_page=10):
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page start at 1")
    total = len(items)
    pages = max(1, -(-total // per_page))
    start = (page - 1) * per_page
    return {"items": list(items[start:start + per_page]), "page": page, "pages": pages, "total": total}
