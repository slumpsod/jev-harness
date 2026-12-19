import json
import os

from .parser import parse_line


class Store:
    def __init__(self, path):
        self.path = path
        self._items = []
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, list):
                    raise ValueError("not a list")
                self._items = data
            except (json.JSONDecodeError, ValueError, OSError) as e:
                raise ValueError(f"cannot read {path}: {e}") from None

    def _save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self._items, f)

    def _find(self, name):
        key = name.strip().lower()
        for it in self._items:
            if it["name"].lower() == key:
                return it
        return None

    def add(self, name, qty, price, category="general"):
        name = name.strip() if isinstance(name, str) else ""
        if not name:
            raise ValueError("empty name")
        if isinstance(qty, bool) or not isinstance(qty, int) or qty < 0:
            raise ValueError("quantity must be a non-negative integer")
        if isinstance(price, bool) or not isinstance(price, (int, float)) or price < 0:
            raise ValueError("price must be a non-negative number")
        it = self._find(name)
        if it is None:
            it = {"name": name, "qty": qty, "price": float(price), "category": (category or "general").lower()}
            self._items.append(it)
        else:
            it["qty"] += qty
            it["price"] = float(price)
        self._save()
        return dict(it)

    def remove(self, name, qty=None):
        it = self._find(name)
        if it is None:
            raise KeyError(name)
        if qty is None:
            self._items.remove(it)
            self._save()
            return dict(it)
        if isinstance(qty, bool) or not isinstance(qty, int) or qty <= 0:
            raise ValueError("quantity must be a positive integer")
        if qty > it["qty"]:
            raise ValueError("not enough stock")
        it["qty"] -= qty
        self._save()
        return dict(it)

    def get(self, name):
        it = self._find(name)
        return dict(it) if it else None

    def items(self):
        return [dict(i) for i in sorted(self._items, key=lambda i: i["name"].lower())]

    def import_lines(self, lines):
        added, errors = 0, []
        for n, line in enumerate(lines, 1):
            try:
                rec = parse_line(line)
                if rec is None:
                    continue
                self.add(rec["name"], rec["qty"], rec["price"], rec["category"])
                added += 1
            except ValueError as e:
                errors.append((n, str(e)))
        return added, errors
