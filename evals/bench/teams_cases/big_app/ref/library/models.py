import datetime as dt

from .validation import clean_tags, normalize_name, valid_email, valid_isbn, valid_member_id

TIERS = {"standard": (3, 14), "premium": (8, 28), "student": (5, 21)}


def make_book(isbn, title, author, copies=1, year=None, tags=()):
    if not valid_isbn(isbn):
        raise ValueError("bad isbn")
    title = " ".join(str(title).split())
    if not title:
        raise ValueError("empty title")
    if isinstance(copies, bool) or not isinstance(copies, int) or not 0 <= copies <= 99:
        raise ValueError("copies must be 0 to 99")
    if year is not None and (isinstance(year, bool) or not isinstance(year, int) or not 1450 <= year <= 2100):
        raise ValueError("bad year")
    return {"isbn": "".join(c for c in str(isbn) if c.isdigit()), "title": title, "author": normalize_name(author),
            "copies": copies, "year": year, "tags": clean_tags(tags)}


def make_member(member_id, name, email, tier="standard"):
    if not valid_member_id(member_id):
        raise ValueError("bad member id")
    if not valid_email(email):
        raise ValueError("bad email")
    if tier not in TIERS:
        raise ValueError("bad tier")
    return {"member_id": member_id, "name": normalize_name(name), "email": email.lower(), "tier": tier}


def make_loan(isbn, member_id, start, days):
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 60:
        raise ValueError("days must be 1 to 60")
    return {"isbn": isbn, "member_id": member_id, "start": start, "due": start + dt.timedelta(days=days), "returned": None,
            "renewals": 0, "days": days}


def loan_limit(tier):
    if tier not in TIERS:
        raise ValueError("bad tier")
    return TIERS[tier][0]


def loan_days(tier):
    if tier not in TIERS:
        raise ValueError("bad tier")
    return TIERS[tier][1]


def loan_status(loan, today):
    if loan["returned"] is not None:
        return "returned"
    if today > loan["due"]:
        return "overdue"
    if (loan["due"] - today).days <= 2:
        return "due_soon"
    return "active"


def days_overdue(loan, today):
    end = loan["returned"] if loan["returned"] is not None else today
    return max(0, (end - loan["due"]).days)
