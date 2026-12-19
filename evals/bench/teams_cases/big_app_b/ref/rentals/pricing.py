def rental_cost(daily_rate, days, qty=1):
    if days < 1 or qty < 1:
        raise ValueError("days and qty start at 1")
    billable = (days // 7) * 5 + days % 7
    return round(daily_rate * billable * qty, 2)


def late_fee(daily_rate, late_days, qty=1):
    if late_days <= 0:
        return 0.0
    return round(min(100.0 * qty, 1.5 * daily_rate * late_days * qty), 2)


def deposit_for(daily_rate, qty=1):
    return round(min(200.0, max(20.0, 2 * daily_rate * qty)), 2)


def apply_code(total, code):
    c = code.strip().upper()
    if c == "WELCOME10":
        return round(total * 0.9, 2)
    if c == "FLAT5":
        return round(max(0.0, total - 5.0), 2)
    if c == "HALFOFF":
        return round(total / 2, 2)
    raise ValueError("unknown code")
