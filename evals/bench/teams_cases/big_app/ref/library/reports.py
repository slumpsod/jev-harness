from . import models, pricing


def overdue_report(lib, today):
    rows = []
    for l in lib.active_loans():
        d = models.days_overdue(l, today)
        if d > 0:
            rows.append({"member_id": l["member_id"], "isbn": l["isbn"], "days_overdue": d,
                         "fine": pricing.fine_for(d, lib.members[l["member_id"]]["tier"])})
    return sorted(rows, key=lambda r: (-r["days_overdue"], r["member_id"], r["isbn"]))


def popular_books(loans, n=5):
    counts = {}
    for l in loans:
        counts[l["isbn"]] = counts.get(l["isbn"], 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:max(0, n)]


def member_summary(lib, member_id, today):
    m = lib.members[member_id]
    act = lib.active_loans(member_id=member_id)
    over = [l for l in act if models.days_overdue(l, today) > 0]
    return {"name": m["name"], "tier": m["tier"], "active": len(act), "overdue": len(over),
            "fines_due": round(sum(pricing.fine_for(models.days_overdue(l, today), m["tier"]) for l in over), 2)}


def inventory_summary(lib):
    on = len(lib.active_loans())
    copies = sum(b["copies"] for b in lib.books.values())
    return {"titles": len(lib.books), "copies": copies, "on_loan": on, "available": copies - on}
