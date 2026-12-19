import datetime as dt
import re


def valid_sku(s):
    return isinstance(s, str) and re.fullmatch(r"[A-Z]{2,4}-\d{3}", s) is not None


def valid_customer_id(s):
    return isinstance(s, str) and re.fullmatch(r"C\d{4}", s) is not None


def valid_phone(s):
    t = re.sub(r"[\s\-()]", "", str(s))
    return re.fullmatch(r"\+?\d{10,12}", t) is not None


def normalize_name(s):
    w = " ".join(str(s).split())
    if not w:
        raise ValueError("empty name")
    return " ".join(p[:1].upper() + p[1:].lower() for p in w.split(" "))


def parse_date(s):
    t = str(s).strip()
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", t)
    if m:
        y, mo, d = map(int, m.groups())
    else:
        m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", t)
        if not m:
            raise ValueError(f"bad date: {s!r}")
        mo, d, y = map(int, m.groups())
    return dt.date(y, mo, d)
