import argparse
import sys

from . import report
from .store import Store


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _build():
    p = _Parser(prog="inventory")
    p.add_argument("--db", default="inventory.json")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("name")
    a.add_argument("qty", type=int)
    a.add_argument("price", type=float)
    a.add_argument("--category", default="general")
    r = sub.add_parser("remove")
    r.add_argument("name")
    r.add_argument("qty", type=int, nargs="?")
    ls = sub.add_parser("list")
    ls.add_argument("--category")
    ls.add_argument("--sort", choices=["name", "qty", "price"], default="name")
    rp = sub.add_parser("report")
    rp.add_argument("--threshold", type=int, default=5)
    im = sub.add_parser("import")
    im.add_argument("file")
    return p


def main(argv=None):
    try:
        args = _build().parse_args(argv)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except SystemExit as e:
        return e.code if isinstance(e.code, int) and e.code else 2
    try:
        st = Store(args.db)
        if args.cmd == "add":
            st.add(args.name, args.qty, args.price, args.category)
            print(f"Added {args.qty} x {args.name}")
        elif args.cmd == "remove":
            before = st.get(args.name)
            if before is None:
                raise KeyError(args.name)
            n = before["qty"] if args.qty is None else args.qty
            st.remove(args.name, args.qty)
            print(f"Removed {n} x {before['name']}")
        elif args.cmd == "list":
            items = st.items()
            if args.category:
                items = [i for i in items if i["category"] == args.category.lower()]
            if args.sort == "qty":
                items.sort(key=lambda i: (i["qty"], i["name"].lower()))
            elif args.sort == "price":
                items.sort(key=lambda i: (i["price"], i["name"].lower()))
            print(report.format_table(items))
        elif args.cmd == "report":
            items = st.items()
            low = report.low_stock(items, args.threshold)
            print(f"Items: {len(items)}")
            print(f"Units: {sum(i['qty'] for i in items)}")
            print(f"Total value: {report.total_value(items):.2f}")
            print(f"Low stock (< {args.threshold}): " + (", ".join(i["name"] for i in low) or "none"))
        elif args.cmd == "import":
            try:
                with open(args.file, encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except OSError as e:
                raise ValueError(f"cannot read {args.file}: {e}") from None
            added, errors = st.import_lines(lines)
            print(f"Imported {added} items")
            for n, msg in errors:
                print(f"line {n}: {msg}")
            return 1 if errors else 0
    except KeyError as e:
        print(f"error: no such item: {e.args[0]}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
