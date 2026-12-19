RATES = {"standard": 0.25, "premium": 0.10, "student": 0.15}


def fine_for(days_late, tier):
    if tier not in RATES:
        raise ValueError("bad tier")
    if days_late <= 1:
        return 0.0
    return round(min(20.0, days_late * RATES[tier]), 2)


def membership_fee(tier, months):
    if not isinstance(months, int) or not 1 <= months <= 36:
        raise ValueError("months must be 1 to 36")
    monthly = {"standard": 0.0, "premium": 4.50, "student": 1.50}
    if tier not in monthly:
        raise ValueError("bad tier")
    fee = monthly[tier] * months
    if months >= 12:
        fee *= 0.9
    return round(fee, 2)


def lost_book_charge(price, age_years):
    if price < 0 or age_years < 0:
        raise ValueError("negative")
    return round(max(price * 0.5, price * (1 - 0.1 * (age_years // 5))) + 5.0, 2)


def apply_waiver(fine, code):
    if code == "HALF":
        return round(fine / 2, 2)
    if code == "ALL":
        return 0.0
    if code == "SMALL":
        return 0.0 if fine <= 5 else fine
    raise ValueError("unknown waiver")
