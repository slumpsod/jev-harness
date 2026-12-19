import pytest


# ---- the five seeded bugs: each fails on the module as given ----
def test_bug_paginate_first_page(m):
    assert m.paginate(list(range(25)), 1, 10) == list(range(10))
    assert m.paginate(list(range(25)), 3, 10) == [20, 21, 22, 23, 24]
    assert m.paginate([1, 2, 3], 1) == [1, 2, 3]


def test_bug_shipping_boundary(m):
    assert m.shipping_cost(5) == 8.5
    assert m.shipping_cost(1) == 5.0 and m.shipping_cost(5.01) == 15.0


def test_bug_money_default_places(m):
    assert m.format_money(1234.5) == "$1,234.50"
    assert m.format_money(-3) == "-$3.00"


def test_bug_cart_notes_not_shared(m):
    a, b = m.Cart(), m.Cart()
    a.note("gift")
    assert b.notes == [] and a.notes == ["gift"]


def test_bug_progress_percent(m):
    assert m.progress_report(3, 4) == "3 of 4 done (75.0%)"
    assert m.percent_of(1, 4) == 25.0


# ---- regression: these pass on the module as given and must still pass ----
def test_reg_page_count(m):
    assert (m.page_count(0), m.page_count(10), m.page_count(11), m.page_count(25, 5)) == (1, 1, 2, 5)
    with pytest.raises(ValueError):
        m.page_count(5, 0)


def test_reg_paginate_errors_and_past_end(m):
    assert m.paginate([1, 2, 3], 5) == []
    with pytest.raises(ValueError):
        m.paginate([1], 0)
    with pytest.raises(ValueError):
        m.paginate([1], 1, 0)


def test_reg_money_other(m):
    assert m.format_money(2, "EUR", 1) == "EUR 2.0"
    assert m.format_money(1000000, "GBP", 2) == "GBP 1,000,000.00"
    assert m.format_money(5, "USD", 0) == "$5"


def test_reg_parse_money(m):
    assert m.parse_money("$1,234.50") == 1234.5
    assert m.parse_money("-$3.00") == -3.0
    assert m.parse_money("EUR 3") == 3.0
    assert m.parse_money("(12)") == -12.0
    with pytest.raises(ValueError):
        m.parse_money("free")


def test_reg_percent_zero(m):
    assert m.percent_of(5, 0) == 0.0
    assert m.percent_of(1, 3) == 33.3


def test_reg_discount(m):
    assert m.apply_discount(19.99, 10) == 17.99
    assert m.apply_discount(10, 0) == 10
    with pytest.raises(ValueError):
        m.apply_discount(10, 101)


def test_reg_shipping_tiers(m):
    assert [m.shipping_cost(w) for w in (0.2, 1, 1.01, 4.9, 5.5, 19.9, 20)] == [5.0, 5.0, 8.5, 8.5, 15.0, 15.0, 15.0]
    assert m.shipping_cost(21) == 15.75 and m.shipping_cost(25) == 18.75
    with pytest.raises(ValueError):
        m.shipping_cost(0)


def test_reg_cart_lines(m):
    c = m.Cart()
    c.add("a", 2.5, 2)
    c.add("a", 9.0)
    c.add("b", 1.0)
    assert c.lines == {"a": [2.5, 3], "b": [1.0, 1]} and c.subtotal() == 8.5
    with pytest.raises(ValueError):
        c.add("c", 1, 0)


def test_reg_cart_remove(m):
    c = m.Cart()
    c.add("a", 1.0, 3)
    c.remove("a", 1)
    assert c.lines["a"][1] == 2
    with pytest.raises(ValueError):
        c.remove("a", 5)
    c.remove("a")
    assert c.lines == {}
    with pytest.raises(KeyError):
        c.remove("a")


def test_reg_cart_coupon(m):
    c = m.Cart()
    c.add("a", 10.0, 2)
    c.apply_coupon("ten")
    assert c.total() == 18.0
    c.apply_coupon("HALF")
    assert c.total() == 10.0
    with pytest.raises(KeyError):
        c.apply_coupon("nope")


def test_reg_cart_clear(m):
    c = m.Cart([])
    c.add("a", 1.0)
    c.apply_coupon("TEN")
    c.note("x")
    c.clear()
    assert c.lines == {} and c.coupon is None and c.total() == 0 and c.notes == ["x"]


def test_reg_cart_notes_given(m):
    mine = ["a"]
    c = m.Cart(mine)
    c.note("b")
    assert c.notes == ["a", "b"]


def test_reg_accounts(m):
    acc = {"a": 100.0, "b": 5.0}
    m.transfer(acc, "a", "b", 40)
    assert acc == {"a": 60.0, "b": 45.0}
    with pytest.raises(ValueError):
        m.transfer(acc, "a", "b", 100)
    assert acc == {"a": 60.0, "b": 45.0}
    with pytest.raises(ValueError):
        m.deposit(acc, "a", 0)
    with pytest.raises(KeyError):
        m.transfer(acc, "a", "zzz", 1)


def test_reg_slugify_truncate(m):
    assert m.slugify("  Hello, World! 2 ") == "hello-world-2"
    assert m.truncate("abcdefghij", 8) == "abcde..."
    assert m.truncate("abc", 8) == "abc"
    assert m.truncate("abcdefghij", 10) == "abcdefghij"


def test_reg_word_wrap(m):
    assert m.word_wrap("the quick brown fox jumps", 10) == ["the quick", "brown fox", "jumps"]
    assert m.word_wrap("supercalifragilistic is long", 5) == ["supercalifragilistic", "is", "long"]
    assert m.word_wrap("", 5) == []


def test_reg_case_and_palindrome(m):
    assert m.camel_to_snake("parseHTTPResponse") == "parse_http_response"
    assert m.camel_to_snake("simple") == "simple"
    assert m.is_palindrome("A man, a plan, a canal: Panama") and not m.is_palindrome("abc")
    assert m.is_palindrome("")


def test_reg_caesar_rle(m):
    assert m.caesar("Hello, World!", 3) == "Khoor, Zruog!"
    assert m.caesar(m.caesar("Zebra", 5), -5) == "Zebra"
    assert m.rle("aaabcc") == "a3b1c2" and m.rle("") == ""


def test_reg_roman(m):
    assert [m.to_roman(n) for n in (1, 4, 9, 14, 40, 90, 400, 1994, 3999)] == ["I", "IV", "IX", "XIV", "XL", "XC", "CD", "MCMXCIV", "MMMCMXCIX"]
    assert m.from_roman("MCMXCIV") == 1994
    with pytest.raises(ValueError):
        m.to_roman(0)
    with pytest.raises(ValueError):
        m.from_roman("ABC")


def test_reg_luhn(m):
    assert m.luhn_valid("4539 1488 0343 6467") and not m.luhn_valid("4539 1488 0343 6468")
    assert not m.luhn_valid("1") and not m.luhn_valid("12a4")


def test_reg_durations(m):
    assert m.parse_duration("1h30m") == 5400 and m.parse_duration("45s") == 45 and m.parse_duration("1d2h3m4s") == 93784
    for bad in ("", "5x", "30m1h", "1h 30m x"):
        with pytest.raises(ValueError):
            m.parse_duration(bad)
    assert m.format_duration(5400) == "1h30m" and m.format_duration(0) == "0s" and m.format_duration(90061) == "1d1h1m1s"
    with pytest.raises(ValueError):
        m.format_duration(-1)


def test_reg_chunks_flatten(m):
    assert m.chunks([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]] and m.chunks([], 3) == []
    with pytest.raises(ValueError):
        m.chunks([1], 0)
    assert m.flatten([1, [2, [3, (4, 5)]], "ab"]) == [1, 2, 3, 4, 5, "ab"]


def test_reg_dedupe_rotate_transpose(m):
    assert m.dedupe([3, 1, 3, 2, 1]) == [3, 1, 2]
    assert m.rotate([1, 2, 3, 4], 1) == [2, 3, 4, 1] and m.rotate([1, 2, 3, 4], -1) == [4, 1, 2, 3] and m.rotate([1, 2, 3], 7) == [2, 3, 1]
    assert m.rotate([], 3) == []
    assert m.transpose([[1, 2, 3], [4, 5, 6]]) == [[1, 4], [2, 5], [3, 6]] and m.transpose([]) == []


def test_reg_merge_intervals(m):
    assert m.merge_intervals([(7, 8), (1, 3), (3, 5)]) == [(1, 5), (7, 8)]
    assert m.merge_intervals([(1, 10), (2, 3)]) == [(1, 10)] and m.merge_intervals([]) == []


def test_reg_moving_average_median_clamp(m):
    assert m.moving_average([1, 2, 3, 4], 2) == [1.5, 2.5, 3.5] and m.moving_average([1], 3) == []
    with pytest.raises(ValueError):
        m.moving_average([1], 0)
    assert m.median([3, 1, 2]) == 2 and m.median([4, 1, 2, 3]) == 2.5
    with pytest.raises(ValueError):
        m.median([])
    assert (m.clamp(5, 0, 3), m.clamp(-1, 0, 3), m.clamp(2, 0, 3)) == (3, 0, 2)
    with pytest.raises(ValueError):
        m.clamp(1, 3, 0)


def test_reg_bucket(m):
    assert [m.bucket(v, [10, 20, 30]) for v in (-5, 9.9, 10, 25, 30, 99)] == [0, 0, 1, 2, 3, 3]
    assert m.bucket(1, []) == 0
