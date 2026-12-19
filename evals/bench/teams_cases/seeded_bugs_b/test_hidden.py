import datetime as dt

import pytest

D = dt.date


# ---- the five seeded bugs ----
def test_bug_leap_century(m):
    assert m.is_leap(2000) and m.is_leap(2024) and not m.is_leap(1900) and not m.is_leap(2023)
    assert m.days_in_month(2000, 2) == 29


def test_bug_last_n_days_count(m):
    assert m.last_n_days(D(2025, 3, 10), 3) == [D(2025, 3, 8), D(2025, 3, 9), D(2025, 3, 10)]
    assert len(m.last_n_days(D(2025, 3, 10), 7)) == 7


def test_bug_schedule_cancel_frees_slot(m):
    s = m.Schedule()
    s.book("a", 9, 10)
    s.cancel("a")
    assert not s.overlaps(9, 10)
    s.book("b", 9, 10)
    assert s.agenda() == ["09:00-10:00 b"]


def test_bug_next_weekday_default(m):
    mon = D(2025, 3, 10)
    assert m.next_weekday(mon) == D(2025, 3, 17)
    assert m.next_weekday(D(2025, 3, 12)) == D(2025, 3, 17)


def test_bug_age_on(m):
    assert m.age_on(D(2000, 5, 17), D(2025, 5, 16)) == 24
    assert m.age_on(D(2000, 5, 17), D(2025, 5, 17)) == 25
    assert m.age_on(D(2000, 5, 17), D(2000, 5, 17)) == 0


# ---- regression ----
def test_reg_days_in_month(m):
    assert [m.days_in_month(2025, x) for x in range(1, 13)] == [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    assert m.days_in_month(2024, 2) == 29
    for bad in (0, 13):
        with pytest.raises(ValueError):
            m.days_in_month(2025, bad)


def test_reg_leap_simple(m):
    assert m.is_leap(2024) and not m.is_leap(2023) and not m.is_leap(2100)


def test_reg_quarter_weekday(m):
    assert [m.quarter_of(D(2025, mo, 1)) for mo in range(1, 13)] == [1, 1, 1, 2, 2, 2, 3, 3, 3, 4, 4, 4]
    assert m.weekday_name(D(2025, 3, 10)) == "Monday" and m.weekday_name(D(2025, 3, 16)) == "Sunday"


def test_reg_parse_date(m):
    assert m.parse_date("2025-03-09") == D(2025, 3, 9)
    assert m.parse_date("03/09/2025") == D(2025, 3, 9)
    assert m.parse_date("09/03/2025", dayfirst=True) == D(2025, 3, 9)
    assert m.parse_date(" 3/9/2025 ") == D(2025, 3, 9)
    for bad in ("2025-02-30", "hello", "2025/03/09", "13/13/2025", ""):
        with pytest.raises(ValueError):
            m.parse_date(bad)


def test_reg_days_between(m):
    assert m.days_between(D(2025, 3, 1), D(2025, 3, 10)) == 9 and m.days_between(D(2025, 3, 10), D(2025, 3, 1)) == -9


def test_reg_add_months(m):
    assert m.add_months(D(2025, 1, 31)) == D(2025, 2, 28)
    assert m.add_months(D(2024, 1, 31)) == D(2024, 2, 29)
    assert m.add_months(D(2025, 11, 15), 3) == D(2026, 2, 15)
    assert m.add_months(D(2025, 3, 31), -1) == D(2025, 2, 28)
    assert m.add_months(D(2025, 1, 15), -13) == D(2023, 12, 15)


def test_reg_next_weekday_other(m):
    assert m.next_weekday(D(2025, 3, 10), 0, include_today=True) == D(2025, 3, 10)
    assert m.next_weekday(D(2025, 3, 10), 4) == D(2025, 3, 14)
    assert m.next_weekday(D(2025, 3, 15), 0, include_today=False) == D(2025, 3, 17)


def test_reg_last_n_zero(m):
    assert m.last_n_days(D(2025, 3, 10), 0) == [] and m.last_n_days(D(2025, 3, 10), -2) == []


def test_reg_business_days(m):
    assert m.business_days_between(D(2025, 3, 10), D(2025, 3, 17)) == 5
    assert m.business_days_between(D(2025, 3, 14), D(2025, 3, 17)) == 1
    assert m.business_days_between(D(2025, 3, 15), D(2025, 3, 17)) == 0
    assert m.business_days_between(D(2025, 3, 17), D(2025, 3, 10)) == 0


def test_reg_format_range(m):
    assert m.format_range(D(2025, 3, 3), D(2025, 3, 7)) == "3-7 Mar 2025"
    assert m.format_range(D(2025, 2, 28), D(2025, 3, 3)) == "28 Feb - 3 Mar 2025"
    assert m.format_range(D(2025, 12, 30), D(2026, 1, 2)) == "30 Dec 2025 - 2 Jan 2026"
    assert m.format_range(D(2025, 3, 3), D(2025, 3, 3)) == "3 Mar 2025"
    with pytest.raises(ValueError):
        m.format_range(D(2025, 3, 3), D(2025, 3, 2))


def test_reg_schedule_booking(m):
    s = m.Schedule()
    s.book("a", 9, 10.5)
    s.book("b", 10.5, 12)
    assert s.overlaps(10, 11) and not s.overlaps(12, 13) and not s.overlaps(8, 9)
    with pytest.raises(ValueError):
        s.book("c", 10, 11)
    with pytest.raises(ValueError):
        s.book("a", 14, 15)
    for bad in ((5, 5), (-1, 3), (23, 25), (7, 6)):
        with pytest.raises(ValueError):
            s.book("x", *bad)


def test_reg_schedule_agenda_and_free(m):
    s = m.Schedule()
    s.book("late", 14, 15)
    s.book("Standup", 9.5, 10)
    assert s.agenda() == ["09:30-10:00 Standup", "14:00-15:00 late"]
    assert s.free_hours() == 22.5
    s.cancel("late")
    assert s.free_hours() == 23.5
    with pytest.raises(KeyError):
        s.cancel("late")
