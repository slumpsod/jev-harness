import argparse
import datetime as dt
import sys

from . import reports, search
from .storage import Shop, ShopError
from .validation import parse_date


class _P(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _build():
    p = _P(prog="rentals")
    p.add_argument("--db", default="shop.json")
    p.add_argument("--today")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add-item")
    a.add_argument("sku")
    a.add_argument("name")
    a.add_argument("category")
    a.add_argument("rate", type=float)
    a.add_argument("--qty", type=int, default=1)
    a.add_argument("--tag", action="append", default=[])
    c = sub.add_parser("add-customer")
    c.add_argument("cid")
    c.add_argument("name")
    c.add_argument("phone")
    c.add_argument("--tier", default="regular")
    r = sub.add_parser("rent")
    r.add_argument("sku")
    r.add_argument("cid")
    r.add_argument("days", type=int)
    r.add_argument("--qty", type=int, default=1)
    t = sub.add_parser("return")
    t.add_argument("sku")
    t.add_argument("cid")
    e = sub.add_parser("extend")
    e.add_argument("sku")
    e.add_argument("cid")
    e.add_argument("days", type=int)
    f = sub.add_parser("find")
    f.add_argument("query")
    f.add_argument("--category")
    f.add_argument("--available", action="store_true")
    sub.add_parser("late")
    return p


def main(argv=None):
    try:
        args = _build().parse_args(argv)
        today = parse_date(args.today) if args.today else dt.date.today()
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except SystemExit as ex:
        return ex.code if isinstance(ex.code, int) and ex.code else 2
    try:
        shop = Shop(args.db)
        if args.cmd == "add-item":
            i = shop.add_item(args.sku, args.name, args.category, args.rate, args.qty, args.tag)
            print(f"Added item {i['sku']} ({i['qty']} in stock)")
        elif args.cmd == "add-customer":
            shop.add_customer(args.cid, args.name, args.phone, args.tier)
            print(f"Added customer {args.cid}")
        elif args.cmd == "rent":
            x = shop.rent(args.sku, args.cid, today, args.days, args.qty)
            print(f"Due {x['due'].isoformat()}, cost ${x['cost']:.2f}, deposit ${x['deposit']:.2f}")
        elif args.cmd == "return":
            x = shop.return_item(args.sku, args.cid, today)
            print(f"Returned, total ${x['total_charge']:.2f}" + (f" (late fee ${x['late_fee']:.2f})" if x["late_fee"] > 0 else ""))
        elif args.cmd == "extend":
            print(f"Extended, due {shop.extend(args.sku, args.cid, today, args.days)['due'].isoformat()}")
        elif args.cmd == "find":
            items = search.find_items(list(shop.items.values()), args.query)
            if args.category:
                items = search.by_category(items, args.category)
            if args.available:
                items = search.available_only(items, shop.rentals)
            if not items:
                print("(no items)")
            for i in items:
                print(f"{i['sku']} | {i['name']} | {i['category']} | ${i['daily_rate']:.2f}/day | {shop.available(i['sku'])}/{i['qty']}")
        elif args.cmd == "late":
            rows = reports.late_report(shop, today)
            if not rows:
                print("(nothing late)")
            for r in rows:
                print(f"{r['cid']} {r['sku']} {r['days_late']}d ${r['fee']:.2f}")
    except ShopError as ex:
        print(f"error: {ex.code}", file=sys.stderr)
        return 1
    except ValueError as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
