import csv
import io

from .models import make_customer, make_item

ITEM_COLS = ["sku", "name", "category", "daily_rate", "qty", "tags"]
CUST_COLS = ["cid", "name", "phone", "tier"]


def _w(cols, rows):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(cols)
    w.writerows(rows)
    return out.getvalue()


def _rows(text, cols):
    rd = csv.reader(io.StringIO(text))
    try:
        head = next(rd)
    except StopIteration:
        raise ValueError("empty file") from None
    if head != cols:
        raise ValueError("bad header")
    return rd


def export_items_csv(items):
    return _w(ITEM_COLS, [[i["sku"], i["name"], i["category"], f"{i['daily_rate']:.2f}", i["qty"], ";".join(i["tags"])] for i in items])


def export_rentals_csv(rentals):
    return _w(["sku", "cid", "start", "due", "qty", "returned"],
              [[r["sku"], r["cid"], r["start"].isoformat(), r["due"].isoformat(), r["qty"], r["returned"].isoformat() if r["returned"] else ""] for r in rentals])


def import_items_csv(text):
    rd = _rows(text, ITEM_COLS)
    items, errors, idx = [], [], {}
    for row in rd:
        n = rd.line_num
        if not row:
            continue
        try:
            if len(row) != 6:
                raise ValueError("expected 6 fields")
            i = make_item(row[0], row[1], row[2], float(row[3]), int(row[4]) if row[4].strip() else 1, row[5].split(";") if row[5].strip() else ())
        except ValueError as e:
            errors.append((n, str(e)))
            continue
        if i["sku"] in idx:
            idx[i["sku"]]["qty"] = min(50, idx[i["sku"]]["qty"] + i["qty"])
        else:
            idx[i["sku"]] = i
            items.append(i)
    return items, errors


def import_customers_csv(text):
    rd = _rows(text, CUST_COLS)
    out, errors, seen = [], [], set()
    for row in rd:
        n = rd.line_num
        if not row:
            continue
        try:
            if len(row) != 4:
                raise ValueError("expected 4 fields")
            c = make_customer(row[0], row[1], row[2], row[3].strip() or "regular")
            if c["cid"] in seen:
                raise ValueError("duplicate customer id")
        except ValueError as e:
            errors.append((n, str(e)))
            continue
        seen.add(c["cid"])
        out.append(c)
    return out, errors
