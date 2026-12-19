import json
import os

from .parser import check_due, check_tags, parse_line


class Store:
    def __init__(self, path):
        self.path = path
        self._items, self._next = [], 1
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
                self._items, self._next = data["items"], int(data["next_id"])
            except (ValueError, KeyError, TypeError, OSError) as e:
                raise ValueError(f"cannot read {path}: {e}") from None

    def _save(self):
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump({"next_id": self._next, "items": self._items}, f)

    @staticmethod
    def _title(t):
        if not isinstance(t, str) or not t.strip():
            raise ValueError("empty title")
        return t.strip()

    @staticmethod
    def _prio(p):
        if isinstance(p, bool) or not isinstance(p, int) or not 1 <= p <= 5:
            raise ValueError("priority must be an int from 1 to 5")
        return p

    def _find(self, tid):
        for it in self._items:
            if it["id"] == tid:
                return it
        raise KeyError(tid)

    def add(self, title, priority=3, due=None, tags=None):
        it = {"id": self._next, "title": self._title(title), "priority": self._prio(priority),
              "due": check_due(due), "tags": check_tags(tags), "done": False}
        self._next += 1
        self._items.append(it)
        self._save()
        return json.loads(json.dumps(it))

    def get(self, tid):
        try:
            return json.loads(json.dumps(self._find(tid)))
        except KeyError:
            return None

    def done(self, tid):
        it = self._find(tid)
        it["done"] = True
        self._save()
        return json.loads(json.dumps(it))

    def delete(self, tid):
        it = self._find(tid)
        self._items.remove(it)
        self._save()
        return json.loads(json.dumps(it))

    def edit(self, tid, **fields):
        it = self._find(tid)
        new = dict(it)
        for k, v in fields.items():
            if k == "title":
                new[k] = self._title(v)
            elif k == "priority":
                new[k] = self._prio(v)
            elif k == "due":
                new[k] = check_due(v)
            elif k == "tags":
                new[k] = check_tags(v)
            else:
                raise ValueError(f"cannot edit {k}")
        it.update(new)
        self._save()
        return json.loads(json.dumps(it))

    def items(self, include_done=False):
        rows = [i for i in self._items if include_done or not i["done"]]
        rows.sort(key=lambda i: (i["priority"], i["due"] is None, i["due"] or "", i["id"]))
        return json.loads(json.dumps(rows))

    def import_lines(self, lines):
        added, errors = 0, []
        for n, line in enumerate(lines, 1):
            try:
                rec = parse_line(line)
                if rec is None:
                    continue
                self.add(rec["title"], rec["priority"], rec["due"], rec["tags"])
                added += 1
            except ValueError as e:
                errors.append((n, str(e)))
        return added, errors
