import argparse
import sys

from . import report
from .store import Store


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def _build():
    p = _Parser(prog="todo")
    p.add_argument("--db", default="todo.json")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add")
    a.add_argument("title")
    a.add_argument("--priority", type=int, default=3)
    a.add_argument("--due")
    a.add_argument("--tag", action="append", default=[])
    sub.add_parser("done").add_argument("id", type=int)
    ls = sub.add_parser("list")
    ls.add_argument("--all", action="store_true")
    ls.add_argument("--tag")
    od = sub.add_parser("overdue")
    od.add_argument("--today", required=True)
    sub.add_parser("summary")
    sub.add_parser("import").add_argument("file")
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
            it = st.add(args.title, args.priority, args.due, args.tag)
            print(f"Added #{it['id']}: {it['title']}")
        elif args.cmd == "done":
            st.done(args.id)
            print(f"Done #{args.id}")
        elif args.cmd == "list":
            items = st.items(include_done=args.all)
            if args.tag:
                items = [i for i in items if args.tag.lower() in i["tags"]]
            print(report.format_list(items))
        elif args.cmd == "overdue":
            from .parser import check_due
            today = check_due(args.today)
            rows = report.overdue(st.items(include_done=False), today)
            print(report.format_list(rows) if rows else "(nothing overdue)")
        elif args.cmd == "summary":
            s = report.summary(st.items(include_done=True))
            print(f"Open: {s['open']}")
            print(f"Done: {s['done']}")
            print("By priority: " + (", ".join(f"P{p}={n}" for p, n in s["by_priority"].items()) or "none"))
        elif args.cmd == "import":
            try:
                with open(args.file, encoding="utf-8") as f:
                    lines = f.read().splitlines()
            except OSError as e:
                raise ValueError(f"cannot read {args.file}: {e}") from None
            added, errors = st.import_lines(lines)
            print(f"Imported {added} tasks")
            for n, msg in errors:
                print(f"line {n}: {msg}")
            return 1 if errors else 0
    except KeyError as e:
        print(f"error: no such task: {e.args[0]}", file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
