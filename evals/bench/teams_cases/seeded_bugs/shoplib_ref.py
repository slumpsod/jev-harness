"""shoplib: small helpers for a shop back end (paging, money, shipping, a cart, accounts, text and list utilities).

Every function's docstring says what it is meant to do.
"""
from __future__ import annotations

import math
import re

# ---------------------------------------------------------------- paging


def page_count(total: int, per_page: int = 10) -> int:
    """How many pages `total` items fill, `per_page` to a page (at least 1, even for no items)."""
    if per_page < 1:
        raise ValueError("per_page must be at least 1")
    return max(1, math.ceil(total / per_page))


def paginate(items: list, page: int, per_page: int = 10) -> list:
    """The items on `page` (pages count from 1): page 1 is the first `per_page` items. A page past the end is empty.
    ValueError if page < 1 or per_page < 1."""
    if page < 1 or per_page < 1:
        raise ValueError("page and per_page start at 1")
    start = (page - 1) * per_page
    return list(items[start:start + per_page])


# ---------------------------------------------------------------- money

SYMBOLS = {"USD": "$", "EUR": "EUR ", "GBP": "GBP "}


def format_money(amount: float, currency: str = "USD", places: int = 2) -> str:
    """Format an amount with thousands separators and `places` decimals (2 by default), led by the currency's
    symbol: format_money(1234.5) -> '$1,234.50'; a negative amount puts the minus first: '-$3.00'."""
    sign = "-" if amount < 0 else ""
    body = f"{abs(amount):,.{places}f}"
    return f"{sign}{SYMBOLS.get(currency, currency + ' ')}{body}"


def parse_money(text: str) -> float:
    """Read an amount written like '$1,234.50', 'EUR 3', '-$3.00' or '12'. ValueError if there is no number."""
    t = text.strip()
    neg = t.startswith("-") or t.endswith("-") or (t.startswith("(") and t.endswith(")"))
    digits = re.sub(r"[^0-9.]", "", t)
    if not digits or digits.count(".") > 1 or digits == ".":
        raise ValueError(f"no amount in {text!r}")
    v = float(digits)
    return -v if neg else v


def percent_of(part: float, whole: float) -> float:
    """`part` as a percentage of `whole`, rounded to 1 decimal (0 when whole is 0): percent_of(1, 4) -> 25.0."""
    if whole == 0:
        return 0.0
    return round(part / whole * 100, 1)


def progress_report(done: int, total: int) -> str:
    """'3 of 4 done (75.0%)' for done=3, total=4."""
    return f"{done} of {total} done ({percent_of(done, total)}%)"


def apply_discount(price: float, percent: float) -> float:
    """The price after `percent` off, rounded to cents. ValueError if percent is outside 0..100."""
    if not 0 <= percent <= 100:
        raise ValueError("percent must be between 0 and 100")
    return round(price * (1 - percent / 100), 2)


# ---------------------------------------------------------------- shipping


def shipping_cost(weight_kg: float) -> float:
    """Shipping for a parcel: up to and including 1 kg costs 5.00; up to and including 5 kg 8.50; up to and including
    20 kg 15.00; heavier parcels cost 15.00 plus 0.75 for each started kilogram above 20. ValueError for a weight of
    0 or less."""
    if weight_kg <= 0:
        raise ValueError("weight must be positive")
    if weight_kg <= 1:
        return 5.0
    if weight_kg <= 5:
        return 8.5
    if weight_kg <= 20:
        return 15.0
    return round(15.0 + 0.75 * math.ceil(weight_kg - 20), 2)


# ---------------------------------------------------------------- cart

COUPONS = {"TEN": 10, "HALF": 50, "FREE": 100}


class Cart:
    """A shopping cart: lines of (price, quantity) by sku, a list of notes, and at most one coupon."""

    def __init__(self, notes: list | None = None):
        self.lines: dict[str, list] = {}
        self.notes = notes if notes is not None else []
        self.coupon: str | None = None

    def add(self, sku: str, price: float, qty: int = 1) -> None:
        """Add `qty` of a sku (adding to a sku already there keeps its first price). ValueError if qty < 1."""
        if qty < 1:
            raise ValueError("qty must be at least 1")
        if sku in self.lines:
            self.lines[sku][1] += qty
        else:
            self.lines[sku] = [price, qty]

    def remove(self, sku: str, qty: int | None = None) -> None:
        """Take `qty` of a sku out (all of it when qty is None); a line that reaches 0 goes. KeyError if the sku is
        not there; ValueError if qty is more than the cart holds."""
        line = self.lines[sku]
        if qty is None or qty == line[1]:
            del self.lines[sku]
        elif qty > line[1]:
            raise ValueError("not that many in the cart")
        else:
            line[1] -= qty

    def note(self, text: str) -> None:
        """Attach a note to this cart."""
        self.notes.append(text)

    def apply_coupon(self, code: str) -> None:
        """Use a coupon (case-insensitive); it replaces any coupon used before. KeyError for an unknown code."""
        code = code.upper()
        if code not in COUPONS:
            raise KeyError(code)
        self.coupon = code

    def subtotal(self) -> float:
        return round(sum(p * q for p, q in self.lines.values()), 2)

    def total(self) -> float:
        """The subtotal less the coupon's percentage."""
        if self.coupon is None:
            return self.subtotal()
        return apply_discount(self.subtotal(), COUPONS[self.coupon])

    def clear(self) -> None:
        """Empty the cart: no lines and no coupon (notes stay)."""
        self.lines.clear()
        self.coupon = None


# ---------------------------------------------------------------- accounts


def deposit(accounts: dict, name: str, amount: float) -> None:
    """Add money to an account. ValueError if the amount is not positive; KeyError for an unknown account."""
    if amount <= 0:
        raise ValueError("amount must be positive")
    accounts[name] += amount


def withdraw(accounts: dict, name: str, amount: float) -> None:
    """Take money out of an account. ValueError if the amount is not positive or the balance is too low."""
    if amount <= 0:
        raise ValueError("amount must be positive")
    if accounts[name] < amount:
        raise ValueError("insufficient funds")
    accounts[name] -= amount


def transfer(accounts: dict, src: str, dst: str, amount: float) -> None:
    """Move money from `src` to `dst`; if the withdrawal fails nothing changes."""
    withdraw(accounts, src, amount)
    deposit(accounts, dst, amount)


# ---------------------------------------------------------------- text


def slugify(text: str) -> str:
    """Lowercase, runs of anything but letters and digits become one '-', no leading or trailing '-'."""
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def truncate(text: str, n: int, suffix: str = "...") -> str:
    """The text cut to at most n characters including the suffix, which is added only when something was cut."""
    if len(text) <= n:
        return text
    return text[:max(0, n - len(suffix))] + suffix


def word_wrap(text: str, width: int) -> list[str]:
    """Lines of at most `width` characters, broken at spaces (a word longer than width gets a line of its own)."""
    lines, cur = [], ""
    for w in text.split():
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines


def camel_to_snake(name: str) -> str:
    """'parseHTTPResponse' -> 'parse_http_response'."""
    s = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", s).lower()


def is_palindrome(text: str) -> bool:
    """True if the letters and digits read the same both ways, ignoring case and anything else."""
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    return s == s[::-1]


def caesar(text: str, shift: int) -> str:
    """Shift letters by `shift` places (negative goes back), keeping case; other characters stay."""
    out = []
    for ch in text:
        if ch.isalpha() and ch.isascii():
            base = ord("A") if ch.isupper() else ord("a")
            out.append(chr((ord(ch) - base + shift) % 26 + base))
        else:
            out.append(ch)
    return "".join(out)


def rle(text: str) -> str:
    """Run-length encode: 'aaabcc' -> 'a3b1c2'. '' -> ''."""
    out, i = [], 0
    while i < len(text):
        j = i
        while j < len(text) and text[j] == text[i]:
            j += 1
        out.append(f"{text[i]}{j - i}")
        i = j
    return "".join(out)


ROMAN = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"),
         (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]


def to_roman(n: int) -> str:
    """1..3999 as a Roman numeral; ValueError outside that."""
    if not 1 <= n <= 3999:
        raise ValueError("1 to 3999")
    out = []
    for v, s in ROMAN:
        while n >= v:
            out.append(s)
            n -= v
    return "".join(out)


def from_roman(s: str) -> int:
    """The number a Roman numeral (capital letters) stands for."""
    total, i = 0, 0
    for v, sym in ROMAN:
        while s.startswith(sym, i):
            total += v
            i += len(sym)
    if i != len(s):
        raise ValueError(f"not a Roman numeral: {s!r}")
    return total


def luhn_valid(number: str) -> bool:
    """The Luhn check for a string of digits (spaces allowed): False for anything else or for fewer than 2 digits."""
    digits = number.replace(" ", "")
    if not digits.isdigit() or len(digits) < 2:
        return False
    total = 0
    for i, d in enumerate(reversed(digits)):
        n = int(d)
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def parse_duration(text: str) -> int:
    """Seconds in a duration written like '1h30m', '45s', '2h' or '1d2h3m4s' (d h m s, in that order, each at most
    once). ValueError for anything else, including ''."""
    m = re.fullmatch(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", text.strip())
    if not text.strip() or not m:
        raise ValueError(f"not a duration: {text!r}")
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


def format_duration(seconds: int) -> str:
    """The shortest d/h/m/s text for a number of seconds: 5400 -> '1h30m', 0 -> '0s', 90061 -> '1d1h1m1s'."""
    if seconds < 0:
        raise ValueError("negative duration")
    parts = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        q, seconds = divmod(seconds, size)
        if q:
            parts.append(f"{q}{unit}")
    return "".join(parts) or "0s"


# ---------------------------------------------------------------- lists and numbers


def chunks(items: list, size: int) -> list[list]:
    """Split into lists of `size` (the last may be shorter). ValueError if size < 1."""
    if size < 1:
        raise ValueError("size must be at least 1")
    return [list(items[i:i + size]) for i in range(0, len(items), size)]


def flatten(nested: list) -> list:
    """Flatten lists nested to any depth, keeping order (strings are not flattened)."""
    out = []
    for x in nested:
        if isinstance(x, (list, tuple)):
            out.extend(flatten(list(x)))
        else:
            out.append(x)
    return out


def dedupe(items: list) -> list:
    """Remove repeats, keeping the first of each, in order."""
    seen, out = set(), []
    for x in items:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def rotate(items: list, k: int) -> list:
    """Rotate left by k places (negative rotates right); k may be larger than the list."""
    if not items:
        return []
    k %= len(items)
    return list(items[k:]) + list(items[:k])


def transpose(rows: list[list]) -> list[list]:
    """Swap rows and columns of a rectangular list of lists ([] gives [])."""
    return [list(c) for c in zip(*rows)]


def merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or touching (start, end) intervals, sorted by start: [(1,3),(3,5),(7,8)] -> [(1,5),(7,8)]."""
    out: list[tuple[int, int]] = []
    for s, e in sorted(intervals):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def moving_average(values: list[float], window: int) -> list[float]:
    """The average of each full window of `window` consecutive values, rounded to 2 decimals (so len - window + 1
    results; none if the list is shorter). ValueError if window < 1."""
    if window < 1:
        raise ValueError("window must be at least 1")
    return [round(sum(values[i:i + window]) / window, 2) for i in range(len(values) - window + 1)]


def median(values: list[float]) -> float:
    """The middle value (the mean of the two middle ones for an even count). ValueError for no values."""
    if not values:
        raise ValueError("no values")
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


def clamp(x: float, lo: float, hi: float) -> float:
    """x limited to lo..hi. ValueError if lo > hi."""
    if lo > hi:
        raise ValueError("lo > hi")
    return max(lo, min(hi, x))


def bucket(value: float, edges: list[float]) -> int:
    """Which bucket `value` falls in, given ascending edges: below edges[0] is 0, from edges[i-1] up to (not
    including) edges[i] is i, and edges[-1] or more is len(edges)."""
    for i, e in enumerate(edges):
        if value < e:
            return i
    return len(edges)
