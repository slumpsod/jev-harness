import argparse
import datetime as dt
import sys

from . import models, reports, search
from .storage import Library, LibraryError
from .validation import parse_date


class _P(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _build():
    p = _P(prog="library")
    p.add_argument("--db", default="library.json")
    p.add_argument("--today")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add-book")
    a.add_argument("isbn")
    a.add_argument("title")
    a.add_argument("author")
    a.add_argument("--copies", type=int, default=1)
    a.add_argument("--year", type=int)
    a.add_argument("--tag", action="append", default=[])
    m = sub.add_parser("add-member")
    m.add_argument("member_id")
    m.add_argument("name")
    m.add_argument("email")
    m.add_argument("--tier", default="standard")
    c = sub.add_parser("checkout")
    c.add_argument("isbn")
    c.add_argument("member_id")
    c.add_argument("--days", type=int)
    for name in ("return", "renew"):
        r = sub.add_parser(name)
        r.add_argument("isbn")
        r.add_argument("member_id")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--tag")
    s.add_argument("--available", action="store_true")
    sub.add_parser("overdue")
    return p


def main(argv=None):
    try:
        args = _build().parse_args(argv)
        today = parse_date(args.today) if args.today else dt.date.today()
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except SystemExit as e:
        return e.code if isinstance(e.code, int) and e.code else 2
    try:
        lib = Library(args.db)
        if args.cmd == "add-book":
            b = lib.add_book(args.isbn, args.title, args.author, args.copies, args.year, args.tag)
            print(f"Added book {b['isbn']} ({b['copies']} copies)")
        elif args.cmd == "add-member":
            lib.add_member(args.member_id, args.name, args.email, args.tier)
            print(f"Added member {args.member_id}")
        elif args.cmd == "checkout":
            print(f"Due {lib.checkout(args.isbn.replace('-', ''), args.member_id, today, args.days)['due'].isoformat()}")
        elif args.cmd == "return":
            l = lib.return_book(args.isbn.replace("-", ""), args.member_id, today)
            print("Returned" + (f" fine ${l['fine']:.2f}" if l["fine"] > 0 else ""))
        elif args.cmd == "renew":
            print(f"Renewed, due {lib.renew(args.isbn.replace('-', ''), args.member_id, today)['due'].isoformat()}")
        elif args.cmd == "search":
            books = search.search_title(list(lib.books.values()), args.query)
            if args.tag:
                books = search.filter_tags(books, [args.tag])
            if args.available:
                books = search.available_only(books, lib.loans)
            if not books:
                print("(no books)")
            for b in books:
                print(f"{b['isbn']} | {b['title']} | {b['author']} | {lib.available_copies(b['isbn'])}/{b['copies']}")
        elif args.cmd == "overdue":
            rows = reports.overdue_report(lib, today)
            if not rows:
                print("(none overdue)")
            for r in rows:
                print(f"{r['member_id']} {r['isbn']} {r['days_overdue']}d ${r['fine']:.2f}")
    except LibraryError as e:
        print(f"error: {e.code}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
