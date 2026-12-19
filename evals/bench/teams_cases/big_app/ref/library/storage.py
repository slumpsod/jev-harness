import datetime as dt
import json
import os

from . import models, pricing
from .models import make_book, make_loan, make_member


class LibraryError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _d(s):
    return None if s is None else dt.date.fromisoformat(s)


class Library:
    def __init__(self, path):
        self.path = path
        self.books, self.members, self.loans = {}, {}, []
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                self.books = {b["isbn"]: b for b in data["books"]}
                self.members = {m["member_id"]: m for m in data["members"]}
                self.loans = [{**l, "start": _d(l["start"]), "due": _d(l["due"]), "returned": _d(l["returned"])} for l in data["loans"]]
            except (ValueError, KeyError, TypeError, OSError) as e:
                raise ValueError(f"cannot read {path}: {e}") from None

    def _save(self):
        data = {"books": list(self.books.values()), "members": list(self.members.values()),
                "loans": [{**l, "start": l["start"].isoformat(), "due": l["due"].isoformat(),
                           "returned": l["returned"].isoformat() if l["returned"] else None} for l in self.loans]}
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(data, f)

    def add_book(self, isbn, title, author, copies=1, year=None, tags=()):
        b = make_book(isbn, title, author, copies, year, tags)
        old = self.books.get(b["isbn"])
        if old:
            old["copies"] = min(99, old["copies"] + b["copies"])
            b = old
        else:
            self.books[b["isbn"]] = b
        self._save()
        return dict(b)

    def add_member(self, member_id, name, email, tier="standard"):
        m = make_member(member_id, name, email, tier)
        if m["member_id"] in self.members:
            raise LibraryError("duplicate_member")
        self.members[m["member_id"]] = m
        self._save()
        return dict(m)

    def active_loans(self, member_id=None, isbn=None):
        rows = [l for l in self.loans if l["returned"] is None and (member_id is None or l["member_id"] == member_id)
                and (isbn is None or l["isbn"] == isbn)]
        return [dict(l) for l in sorted(rows, key=lambda l: (l["due"], l["isbn"]))]

    def available_copies(self, isbn):
        return self.books[isbn]["copies"] - len(self.active_loans(isbn=isbn))

    def checkout(self, isbn, member_id, today, days=None):
        m = self.members.get(member_id)
        if m is None:
            raise LibraryError("no_member")
        if isbn not in self.books:
            raise LibraryError("no_book")
        mine = self.active_loans(member_id=member_id)
        if any(l["isbn"] == isbn for l in mine):
            raise LibraryError("already")
        if any(models.days_overdue(l, today) > 0 for l in mine):
            raise LibraryError("blocked")
        if len(mine) >= models.loan_limit(m["tier"]):
            raise LibraryError("limit")
        if self.available_copies(isbn) <= 0:
            raise LibraryError("no_copies")
        loan = make_loan(isbn, member_id, today, models.loan_days(m["tier"]) if days is None else days)
        self.loans.append(loan)
        self._save()
        return dict(loan)

    def _find(self, isbn, member_id):
        for l in self.loans:
            if l["isbn"] == isbn and l["member_id"] == member_id and l["returned"] is None:
                return l
        raise LibraryError("no_loan")

    def return_book(self, isbn, member_id, today):
        l = self._find(isbn, member_id)
        l["returned"] = today
        l["fine"] = pricing.fine_for(models.days_overdue(l, today), self.members[member_id]["tier"])
        self._save()
        return dict(l)

    def renew(self, isbn, member_id, today):
        l = self._find(isbn, member_id)
        if today > l["due"]:
            raise LibraryError("overdue")
        if l["renewals"] >= 1:
            raise LibraryError("renewed")
        l["due"] = l["due"] + dt.timedelta(days=l["days"])
        l["renewals"] = 1
        self._save()
        return dict(l)
