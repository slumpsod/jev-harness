import csv
import io

from .models import make_book, make_member

BOOK_COLS = ["isbn", "title", "author", "copies", "year", "tags"]
MEMBER_COLS = ["member_id", "name", "email", "tier"]


def _write(cols, rows):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(cols)
    w.writerows(rows)
    return out.getvalue()


def export_books_csv(books):
    return _write(BOOK_COLS, [[b["isbn"], b["title"], b["author"], b["copies"], "" if b["year"] is None else b["year"], ";".join(b["tags"])] for b in books])


def export_loans_csv(loans):
    return _write(["isbn", "member_id", "start", "due", "returned", "renewals"],
                  [[l["isbn"], l["member_id"], l["start"].isoformat(), l["due"].isoformat(), l["returned"].isoformat() if l["returned"] else "", l["renewals"]] for l in loans])


def _rows(text, cols):
    rd = csv.reader(io.StringIO(text))
    try:
        head = next(rd)
    except StopIteration:
        raise ValueError("empty file") from None
    if head != cols:
        raise ValueError(f"header must be {','.join(cols)}")
    return rd


def import_books_csv(text):
    rd = _rows(text, BOOK_COLS)
    books, errors, index = [], [], {}
    for row in rd:
        n = rd.line_num
        if not row:
            continue
        try:
            if len(row) != 6:
                raise ValueError("expected 6 fields")
            b = make_book(row[0], row[1], row[2], int(row[3]) if row[3].strip() else 1, int(row[4]) if row[4].strip() else None,
                          row[5].split(";") if row[5].strip() else ())
        except ValueError as e:
            errors.append((n, str(e)))
            continue
        if b["isbn"] in index:
            old = index[b["isbn"]]
            old["copies"] = min(99, old["copies"] + b["copies"])
        else:
            index[b["isbn"]] = b
            books.append(b)
    return books, errors


def import_members_csv(text):
    rd = _rows(text, MEMBER_COLS)
    members, errors, seen = [], [], set()
    for row in rd:
        n = rd.line_num
        if not row:
            continue
        try:
            if len(row) != 4:
                raise ValueError("expected 4 fields")
            m = make_member(row[0], row[1], row[2], row[3].strip() or "standard")
            if m["member_id"] in seen:
                raise ValueError("duplicate member id")
        except ValueError as e:
            errors.append((n, str(e)))
            continue
        seen.add(m["member_id"])
        members.append(m)
    return members, errors
