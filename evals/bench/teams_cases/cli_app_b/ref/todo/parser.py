import datetime


def check_due(due):
    if due in (None, ""):
        return None
    if not isinstance(due, str) or len(due) != 10:
        raise ValueError(f"bad due date: {due!r}")
    try:
        datetime.date.fromisoformat(due)
    except ValueError:
        raise ValueError(f"bad due date: {due!r}") from None
    return due


def check_tags(tags):
    return sorted({t.strip().lower() for t in (tags or []) if t and t.strip()})


def parse_line(line):
    s = line.strip()
    if not s or s.startswith("#"):
        return None
    parts = [p.strip() for p in s.split(";")]
    if not 2 <= len(parts) <= 4:
        raise ValueError("expected title;priority[;due[;tags]]")
    title = parts[0]
    if not title:
        raise ValueError("empty title")
    try:
        pr = int(parts[1])
    except ValueError:
        raise ValueError(f"bad priority: {parts[1]!r}") from None
    if not 1 <= pr <= 5:
        raise ValueError("priority must be 1 to 5")
    due = check_due(parts[2]) if len(parts) > 2 else None
    tags = check_tags(parts[3].split(",")) if len(parts) > 3 else []
    return {"title": title, "priority": pr, "due": due, "tags": tags}
