import datetime as dt
import re


def valid_isbn(s):
    d = re.sub(r"[\s-]", "", str(s))
    if len(d) != 13 or not d.isdigit():
        return False
    return sum(int(c) * (1 if i % 2 == 0 else 3) for i, c in enumerate(d)) % 10 == 0


def valid_member_id(s):
    return isinstance(s, str) and re.fullmatch(r"M\d{5}", s) is not None


def normalize_name(s):
    words = " ".join(str(s).split())
    if not words:
        raise ValueError("empty name")
    return re.sub(r"[^\s'-]+", lambda m: m.group(0)[:1].upper() + m.group(0)[1:].lower(), words)


def valid_email(s):
    m = re.fullmatch(r"([A-Za-z0-9._+-]+)@([A-Za-z0-9.-]+)", str(s))
    if not m:
        return False
    labels = m.group(2).split(".")
    return len(labels) >= 2 and all(l and not l.startswith("-") and not l.endswith("-") for l in labels)


def parse_date(s):
    t = str(s).strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", t)
        if not m:
            raise ValueError(f"bad date: {s!r}")
        d, mo, y = map(int, m.groups())
    return dt.date(y, mo, d)


def clean_tags(seq):
    return sorted({t.strip().lower() for t in seq if t and t.strip()})
