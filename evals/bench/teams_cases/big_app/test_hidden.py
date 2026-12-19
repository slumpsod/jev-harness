import datetime as dt
import json
import os
import subprocess
import sys

import pytest

import conftest
from conftest import D, ISBN1, ISBN2, ISBN3, mod


# ---- validation (1-6) ----
@pytest.mark.parametrize("s,ok", [("978-3-16-148410-0", True), ("9780306406157", True), ("978 0 470 05902 9", True), ("9780306406158", False),
                                  ("978030640615", False), ("97803064061570", False), ("97803064O6157", False), ("", False), ("0306406152", False)])
def test_r01_valid_isbn(s, ok):
    assert mod("validation").valid_isbn(s) is ok


@pytest.mark.parametrize("s,ok", [("M00001", True), ("M12345", True), ("m00001", False), ("M0001", False), ("M000012", False), ("M0000a", False), ("X00001", False), (" M00001", False), ("", False)])
def test_r02_valid_member_id(s, ok):
    assert mod("validation").valid_member_id(s) is ok


@pytest.mark.parametrize("s,want", [("ann lee", "Ann Lee"), ("  JOHN   SMITH ", "John Smith"), ("o'neil-smith  jr", "O'Neil-Smith Jr"), ("mary-jane o'hara", "Mary-Jane O'Hara"), ("x", "X")])
def test_r03_normalize_name(s, want):
    assert mod("validation").normalize_name(s) == want


@pytest.mark.parametrize("s", ["", "   "])
def test_r03_normalize_name_empty(s):
    with pytest.raises(ValueError):
        mod("validation").normalize_name(s)


@pytest.mark.parametrize("s,ok", [("a@b.co", True), ("first.last+tag@sub.example.com", True), ("a@b", False), ("@b.com", False), ("a@@b.com", False), ("a b@c.com", False),
                                  ("a@-b.com", False), ("a@b-.com", False), ("a@b..com", False), ("a@b.c-d.com", True), ("a@b.com.", False), ("noat.com", False)])
def test_r04_valid_email(s, ok):
    assert mod("validation").valid_email(s) is ok


@pytest.mark.parametrize("s,want", [("2025-03-09", D(2025, 3, 9)), ("09/03/2025", D(2025, 3, 9)), (" 31/12/1999 ", D(1999, 12, 31)), ("2024-02-29", D(2024, 2, 29))])
def test_r05_parse_date(s, want):
    assert mod("validation").parse_date(s) == want


@pytest.mark.parametrize("s", ["2025-02-30", "9/3/2025", "2025/03/09", "tomorrow", "", "31/02/2025", "2025-13-01"])
def test_r05_parse_date_bad(s):
    with pytest.raises(ValueError):
        mod("validation").parse_date(s)


def test_r06_clean_tags():
    v = mod("validation")
    assert v.clean_tags([" B ", "a", "A", "", "  ", "b"]) == ["a", "b"] and v.clean_tags([]) == []


# ---- models (7-13) ----
def test_r07_make_book():
    m = mod("models")
    assert m.make_book("978-3-16-148410-0", "  Big   Book ", "ann lee", 3, 2001, ["B", "a"]) == {"isbn": ISBN1, "title": "Big Book", "author": "Ann Lee", "copies": 3, "year": 2001, "tags": ["a", "b"]}
    assert m.make_book(ISBN2, "T", "a")["copies"] == 1 and m.make_book(ISBN2, "T", "a")["year"] is None


@pytest.mark.parametrize("kw", [dict(isbn="123"), dict(title=" "), dict(copies=-1), dict(copies=100), dict(copies=1.5), dict(copies=True), dict(year=1449), dict(year=2101), dict(year="1999"), dict(author="")])
def test_r07_make_book_bad(kw):
    args = dict(isbn=ISBN2, title="T", author="a", copies=1, year=None)
    args.update(kw)
    with pytest.raises(ValueError):
        mod("models").make_book(**args)


def test_r07_make_book_edges():
    m = mod("models")
    assert m.make_book(ISBN2, "T", "a", 0, 1450)["copies"] == 0 and m.make_book(ISBN2, "T", "a", 99, 2100)["year"] == 2100


def test_r08_make_member():
    assert mod("models").make_member("M00001", "pat  standard", "Pat@Example.COM", "student") == {"member_id": "M00001", "name": "Pat Standard", "email": "pat@example.com", "tier": "student"}


@pytest.mark.parametrize("args", [("m00001", "a", "a@b.co"), ("M00001", "a", "bad"), ("M00001", "a", "a@b.co", "gold"), ("M00001", " ", "a@b.co")])
def test_r08_make_member_bad(args):
    with pytest.raises(ValueError):
        mod("models").make_member(*args)


def test_r09_make_loan():
    l = mod("models").make_loan(ISBN1, "M00001", D(2025, 3, 10), 14)
    assert l == {"isbn": ISBN1, "member_id": "M00001", "start": D(2025, 3, 10), "due": D(2025, 3, 24), "returned": None, "renewals": 0, "days": 14}


@pytest.mark.parametrize("d,ok", [(1, True), (60, True), (0, False), (61, False), (14.0, False), ("14", False)])
def test_r09_make_loan_days(d, ok):
    if ok:
        assert mod("models").make_loan(ISBN1, "M00001", D(2025, 1, 1), d)["days"] == d
    else:
        with pytest.raises(ValueError):
            mod("models").make_loan(ISBN1, "M00001", D(2025, 1, 1), d)


@pytest.mark.parametrize("t,lim,days", [("standard", 3, 14), ("premium", 8, 28), ("student", 5, 21)])
def test_r10_r11_limits(t, lim, days):
    m = mod("models")
    assert (m.loan_limit(t), m.loan_days(t)) == (lim, days)


def test_r10_r11_bad_tier():
    for f in ("loan_limit", "loan_days"):
        with pytest.raises(ValueError):
            getattr(mod("models"), f)("gold")


@pytest.mark.parametrize("today,ret,want", [(D(2025, 3, 10), None, "active"), (D(2025, 3, 21), None, "active"), (D(2025, 3, 22), None, "due_soon"), (D(2025, 3, 24), None, "due_soon"),
                                            (D(2025, 3, 25), None, "overdue"), (D(2025, 4, 25), None, "overdue"), (D(2025, 3, 25), D(2025, 3, 20), "returned"), (D(2025, 3, 11), D(2025, 3, 30), "returned")])
def test_r12_loan_status(today, ret, want):
    m = mod("models")
    l = m.make_loan(ISBN1, "M00001", D(2025, 3, 10), 14)
    l["returned"] = ret
    assert m.loan_status(l, today) == want


@pytest.mark.parametrize("today,ret,want", [(D(2025, 3, 24), None, 0), (D(2025, 3, 25), None, 1), (D(2025, 4, 3), None, 10), (D(2025, 3, 1), None, 0),
                                            (D(2025, 6, 1), D(2025, 3, 20), 0), (D(2025, 6, 1), D(2025, 3, 27), 3), (D(2025, 6, 1), D(2025, 3, 24), 0)])
def test_r13_days_overdue(today, ret, want):
    m = mod("models")
    l = m.make_loan(ISBN1, "M00001", D(2025, 3, 10), 14)
    l["returned"] = ret
    assert m.days_overdue(l, today) == want


# ---- pricing (14-17) ----
@pytest.mark.parametrize("days,tier,want", [(0, "standard", 0.0), (1, "standard", 0.0), (2, "standard", 0.5), (10, "standard", 2.5), (10, "premium", 1.0), (10, "student", 1.5),
                                            (80, "standard", 20.0), (81, "standard", 20.0), (200, "premium", 20.0), (133, "student", 19.95), (3, "student", 0.45)])
def test_r14_fine_for(days, tier, want):
    assert mod("pricing").fine_for(days, tier) == want


def test_r14_fine_bad_tier():
    with pytest.raises(ValueError):
        mod("pricing").fine_for(5, "gold")


@pytest.mark.parametrize("tier,months,want", [("standard", 12, 0.0), ("premium", 1, 4.5), ("premium", 11, 49.5), ("premium", 12, 48.6), ("student", 6, 9.0), ("student", 36, 48.6), ("premium", 24, 97.2)])
def test_r15_membership_fee(tier, months, want):
    assert mod("pricing").membership_fee(tier, months) == want


@pytest.mark.parametrize("args", [("premium", 0), ("premium", 37), ("premium", 1.5), ("gold", 3), ("premium", "3")])
def test_r15_membership_fee_bad(args):
    with pytest.raises(ValueError):
        mod("pricing").membership_fee(*args)


@pytest.mark.parametrize("price,age,want", [(20.0, 0, 25.0), (20.0, 4, 25.0), (20.0, 5, 23.0), (20.0, 10, 21.0), (20.0, 25, 15.0), (20.0, 100, 15.0), (0.0, 3, 5.0), (19.99, 7, 22.99)])
def test_r16_lost_book_charge(price, age, want):
    assert mod("pricing").lost_book_charge(price, age) == want


@pytest.mark.parametrize("args", [(-1.0, 3), (10.0, -1)])
def test_r16_lost_bad(args):
    with pytest.raises(ValueError):
        mod("pricing").lost_book_charge(*args)


@pytest.mark.parametrize("fine,code,want", [(7.0, "HALF", 3.5), (3.33, "HALF", 1.67), (7.0, "ALL", 0.0), (5.0, "SMALL", 0.0), (5.01, "SMALL", 5.01), (0.0, "SMALL", 0.0)])
def test_r17_apply_waiver(fine, code, want):
    assert mod("pricing").apply_waiver(fine, code) == want


def test_r17_waiver_bad():
    with pytest.raises(ValueError):
        mod("pricing").apply_waiver(5.0, "half")


# ---- storage (18-25) ----
def test_r18_persistence(lib, tmp_path):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10))
    again = mod("storage").Library(lib.path)
    assert set(again.books) == {ISBN1, ISBN2, ISBN3} and set(again.members) == {"M00001", "M00002", "M00003"}
    assert again.loans[0]["due"] == D(2025, 3, 24) and again.loans[0]["returned"] is None and isinstance(again.loans[0]["start"], dt.date)
    assert isinstance(json.load(open(lib.path)), dict)


def test_r18_missing_and_corrupt(tmp_path):
    st = mod("storage")
    assert st.Library(str(tmp_path / "none.json")).books == {}
    for text in ("garbage", "[]", '{"books": 1}'):
        p = tmp_path / "c.json"
        p.write_text(text)
        with pytest.raises(ValueError):
            st.Library(str(p))


def test_r18_library_error_code():
    e = mod("storage").LibraryError("x")
    assert e.code == "x" and isinstance(e, Exception)


def test_r19_add_book_merge(lib):
    b = lib.add_book(ISBN1, "Other Title", "zed", 3, 1888, ["z"])
    assert b["copies"] == 5 and b["title"] == "Alpha Book" and b["tags"] == ["x"] and b["year"] == 1999
    assert lib.add_book(ISBN1, "Alpha Book", "ann lee", 99)["copies"] == 99


def test_r19_add_book_bad(lib):
    with pytest.raises(ValueError):
        lib.add_book("1234", "x", "y")


def test_r20_add_member(lib):
    assert lib.add_member("M00004", "new one", "n@e.org")["name"] == "New One"
    with pytest.raises(mod("storage").LibraryError) as e:
        lib.add_member("M00001", "dup", "d@e.org")
    assert e.value.code == "duplicate_member"
    with pytest.raises(ValueError):
        lib.add_member("bad", "x", "x@e.org")


def _code(fn, *a, **k):
    with pytest.raises(mod("storage").LibraryError) as e:
        fn(*a, **k)
    return e.value.code


def test_r23_checkout_defaults(lib):
    t = D(2025, 3, 10)
    assert lib.checkout(ISBN1, "M00001", t)["due"] == D(2025, 3, 24)
    assert lib.checkout(ISBN1, "M00002", t)["due"] == D(2025, 4, 7)
    assert lib.checkout(ISBN2, "M00003", t)["due"] == D(2025, 3, 31)
    assert lib.checkout(ISBN3, "M00001", t, days=5)["due"] == D(2025, 3, 15)


@pytest.mark.parametrize("days", [0, 61, -3])
def test_r23_checkout_bad_days(lib, days):
    with pytest.raises(ValueError):
        lib.checkout(ISBN1, "M00001", D(2025, 3, 10), days=days)


def test_r23_checkout_error_codes(lib):
    t = D(2025, 3, 10)
    assert _code(lib.checkout, ISBN1, "M09999", t) == "no_member"
    assert _code(lib.checkout, "9780000000002", "M00001", t) == "no_book"
    assert _code(lib.checkout, "9780000000002", "M09999", t) == "no_member"
    lib.checkout(ISBN2, "M00001", t)
    assert _code(lib.checkout, ISBN2, "M00001", t) == "already"
    assert _code(lib.checkout, ISBN2, "M00002", t) == "no_copies"


def test_r23_checkout_limit(lib):
    for isbn in (ISBN2, ISBN3, ISBN1):
        lib.checkout(isbn, "M00001", D(2025, 3, 10))
    lib.add_book("9780131103627", "Delta", "d", 1)
    assert _code(lib.checkout, "9780131103627", "M00001", D(2025, 3, 11)) == "limit"
    assert lib.checkout("9780131103627", "M00002", D(2025, 3, 11))["isbn"] == "9780131103627"


def test_r23_blocked_when_overdue(lib):
    lib.checkout(ISBN2, "M00001", D(2025, 1, 1))
    assert lib.checkout(ISBN3, "M00001", D(2025, 1, 15))["isbn"] == ISBN3
    lib2 = lib
    lib2.return_book(ISBN3, "M00001", D(2025, 1, 15))
    assert _code(lib.checkout, ISBN3, "M00001", D(2025, 1, 16)) == "blocked"


def test_r23_check_order_already_before_blocked(lib):
    lib.checkout(ISBN2, "M00001", D(2025, 1, 1))
    assert _code(lib.checkout, ISBN2, "M00001", D(2025, 6, 1)) == "already"


def test_r23_blocked_before_limit(lib):
    lib.checkout(ISBN2, "M00001", D(2025, 1, 1))
    lib.checkout(ISBN3, "M00001", D(2025, 1, 2))
    lib.checkout(ISBN1, "M00001", D(2025, 1, 3))
    lib.add_book("9780131103627", "Delta", "d", 1)
    assert _code(lib.checkout, "9780131103627", "M00001", D(2025, 6, 1)) == "blocked"


def test_r22_available_copies(lib):
    assert lib.available_copies(ISBN1) == 2
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10))
    assert lib.available_copies(ISBN1) == 1
    lib.return_book(ISBN1, "M00001", D(2025, 3, 11))
    assert lib.available_copies(ISBN1) == 2
    with pytest.raises(KeyError):
        lib.available_copies("9780000000002")


def test_r21_active_loans(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10))
    lib.checkout(ISBN2, "M00001", D(2025, 3, 1))
    lib.checkout(ISBN1, "M00002", D(2025, 3, 5))
    lib.return_book(ISBN1, "M00002", D(2025, 3, 6))
    got = lib.active_loans()
    assert [(l["isbn"], l["member_id"]) for l in got] == [(ISBN2, "M00001"), (ISBN1, "M00001")]
    assert len(lib.active_loans(member_id="M00001")) == 2 and len(lib.active_loans(isbn=ISBN1)) == 1 and lib.active_loans(member_id="M00003") == []
    got[0]["renewals"] = 9
    assert lib.active_loans()[0]["renewals"] == 0


def test_r24_return_book(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10))
    l = lib.return_book(ISBN1, "M00001", D(2025, 3, 24))
    assert l["returned"] == D(2025, 3, 24) and l["fine"] == 0.0
    assert _code(lib.return_book, ISBN1, "M00001", D(2025, 3, 25)) == "no_loan"
    lib.checkout(ISBN2, "M00001", D(2025, 3, 10))
    assert lib.return_book(ISBN2, "M00001", D(2025, 4, 3))["fine"] == 2.5


@pytest.mark.parametrize("member,late,fine", [("M00001", 1, 0.0), ("M00001", 4, 1.0), ("M00002", 4, 0.4), ("M00003", 4, 0.6)])
def test_r24_fine_by_tier(lib, member, late, fine):
    lib.checkout(ISBN3, member, D(2025, 3, 10), days=10)
    assert lib.return_book(ISBN3, member, D(2025, 3, 20) + dt.timedelta(days=late))["fine"] == fine


def test_r24_returning_unknown(lib):
    assert _code(lib.return_book, ISBN1, "M09999", D(2025, 3, 10)) == "no_loan"


def test_r25_renew(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10))
    l = lib.renew(ISBN1, "M00001", D(2025, 3, 20))
    assert l["due"] == D(2025, 4, 7) and l["renewals"] == 1
    assert _code(lib.renew, ISBN1, "M00001", D(2025, 3, 21)) == "renewed"
    assert _code(lib.renew, ISBN2, "M00001", D(2025, 3, 21)) == "no_loan"


def test_r25_renew_overdue_and_on_due_day(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10), days=10)
    assert _code(lib.renew, ISBN1, "M00001", D(2025, 3, 21)) == "overdue"
    assert lib.renew(ISBN1, "M00001", D(2025, 3, 20))["due"] == D(2025, 3, 30)


def test_r25_overdue_before_renewed(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10), days=5)
    lib.renew(ISBN1, "M00001", D(2025, 3, 12))
    assert _code(lib.renew, ISBN1, "M00001", D(2025, 6, 1)) == "overdue"


def test_r25_renew_persists(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10))
    lib.renew(ISBN1, "M00001", D(2025, 3, 11))
    assert mod("storage").Library(lib.path).loans[0]["renewals"] == 1


# ---- search (26-31) ----
@pytest.fixture
def shelf():
    mk = mod("models").make_book
    return [mk(ISBN1, "The Sea", "ann lee", 2, 1999, ["x"]), mk(ISBN2, "Sea Stories", "bob o'neil", 1, 2005, ["y", "x"]), mk(ISBN3, "Deep sea and shore", "cy young", 0, None, []),
            mk("9780131103627", "A Sea", "bob o'neil", 5, 1950, ["y"])]


@pytest.mark.parametrize("q,want", [("sea", ["Sea Stories", "A Sea", "Deep sea and shore", "The Sea"]), ("the sea", ["The Sea"]), ("SEA STORIES", ["Sea Stories"]),
                                    ("shore deep", ["Deep sea and shore"]), ("nothing", []), ("", []), ("   ", []), ("a sea", ["A Sea", "Deep sea and shore", "Sea Stories", "The Sea"])])
def test_r26_search_title(shelf, q, want):
    assert [b["title"] for b in mod("search").search_title(shelf, q)] == want


def test_r26_exact_then_prefix_then_rest():
    mk = mod("models").make_book
    books = [mk(ISBN1, "Zoo Animals Sea", "a"), mk(ISBN2, "Sea", "a"), mk(ISBN3, "Sea Birds", "a"), mk("9780131103627", "Alpha Sea Birds", "a")]
    assert [b["title"] for b in mod("search").search_title(books, "sea")] == ["Sea", "Sea Birds", "Alpha Sea Birds", "Zoo Animals Sea"]


@pytest.mark.parametrize("a,n", [("bob o'neil", 2), ("BOB ONEIL", 2), ("o'neil, bob", 0), ("  bob   o'neil ", 2), ("ann lee", 1), ("nobody", 0)])
def test_r27_by_author(shelf, a, n):
    assert len(mod("search").by_author(shelf, a)) == n


@pytest.mark.parametrize("tags,mode,n", [(["x"], "all", 2), (["x", "y"], "all", 1), (["x", "y"], "any", 3), ([" X "], "all", 2), ([], "all", 4), (["zzz"], "any", 0), (["y"], "any", 2)])
def test_r28_filter_tags(shelf, tags, mode, n):
    assert len(mod("search").filter_tags(shelf, tags, mode)) == n


def test_r28_bad_mode(shelf):
    with pytest.raises(ValueError):
        mod("search").filter_tags(shelf, ["x"], "some")


def test_r29_available_only(shelf):
    loans = [{"isbn": ISBN2, "returned": None}, {"isbn": ISBN1, "returned": None}, {"isbn": "9780131103627", "returned": D(2025, 1, 1)}]
    assert [b["title"] for b in mod("search").available_only(shelf, loans)] == ["The Sea", "A Sea"]


@pytest.mark.parametrize("key,rev,want", [("title", False, ["A Sea", "Deep sea and shore", "Sea Stories", "The Sea"]), ("title", True, ["The Sea", "Sea Stories", "Deep sea and shore", "A Sea"]),
                                          ("author", False, ["The Sea", "A Sea", "Sea Stories", "Deep sea and shore"]), ("year", False, ["A Sea", "The Sea", "Sea Stories", "Deep sea and shore"]),
                                          ("year", True, ["Sea Stories", "The Sea", "A Sea", "Deep sea and shore"]), ("copies", False, ["Deep sea and shore", "Sea Stories", "The Sea", "A Sea"]),
                                          ("copies", True, ["A Sea", "The Sea", "Sea Stories", "Deep sea and shore"])])
def test_r30_sort_books(shelf, key, rev, want):
    assert [b["title"] for b in mod("search").sort_books(shelf, key, rev)] == want


def test_r30_sort_bad_key_and_copy(shelf):
    with pytest.raises(ValueError):
        mod("search").sort_books(shelf, "isbn")
    before = list(shelf)
    mod("search").sort_books(shelf, "year")
    assert shelf == before


@pytest.mark.parametrize("n,page,per,items,pages", [(25, 1, 10, 10, 3), (25, 3, 10, 5, 3), (25, 4, 10, 0, 3), (0, 1, 10, 0, 1), (10, 1, 10, 10, 1), (11, 2, 10, 1, 2), (5, 1, 2, 2, 3)])
def test_r31_paginate(n, page, per, items, pages):
    r = mod("search").paginate(list(range(n)), page, per)
    assert (len(r["items"]), r["page"], r["pages"], r["total"]) == (items, page, pages, n)


def test_r31_paginate_content_and_bad():
    s = mod("search")
    assert s.paginate(list(range(25)), 2)["items"] == list(range(10, 20))
    for a in ((0, 10), (1, 0), (-1, 5)):
        with pytest.raises(ValueError):
            s.paginate([1], *a)


# ---- csvio (32-35) ----
def test_r32_export_books(shelf):
    out = mod("csvio").export_books_csv(shelf[:3])
    assert out.splitlines()[0] == "isbn,title,author,copies,year,tags"
    assert out.splitlines()[2] == f"{ISBN2},Sea Stories,Bob O'Neil,1,2005,x;y" and out.splitlines()[3] == f"{ISBN3},Deep sea and shore,Cy Young,0,,"
    assert out.endswith("\n") and "\r" not in out


def test_r32_export_quotes():
    b = mod("models").make_book(ISBN1, 'A "Quoted", Title', "a")
    assert mod("csvio").export_books_csv([b]).splitlines()[1].startswith(f'{ISBN1},"A ""Quoted"", Title",A,1,,')


def test_r32_export_empty():
    assert mod("csvio").export_books_csv([]) == "isbn,title,author,copies,year,tags\n"


def test_r33_import_books():
    text = f"isbn,title,author,copies,year,tags\n{ISBN1},Alpha,ann lee,2,1999,b;a\n{ISBN2},Beta,bob,,,\n"
    books, errors = mod("csvio").import_books_csv(text)
    assert errors == [] and books[0] == {"isbn": ISBN1, "title": "Alpha", "author": "Ann Lee", "copies": 2, "year": 1999, "tags": ["a", "b"]}
    assert books[1]["copies"] == 1 and books[1]["year"] is None and books[1]["tags"] == []


def test_r33_import_errors_and_merge():
    text = f"isbn,title,author,copies,year,tags\n{ISBN1},A,x,2,,\nbad,B,y,1,,\n\n{ISBN1},A again,x,3,,\n{ISBN2},C,z,abc,,\n{ISBN3},D,w,1,1400,\n"
    books, errors = mod("csvio").import_books_csv(text)
    assert [(b["isbn"], b["copies"]) for b in books] == [(ISBN1, 5)] and [n for n, _ in errors] == [3, 6, 7]


def test_r33_import_merge_cap():
    text = f"isbn,title,author,copies,year,tags\n{ISBN1},A,x,60,,\n{ISBN1},A,x,60,,\n"
    assert mod("csvio").import_books_csv(text)[0][0]["copies"] == 99


@pytest.mark.parametrize("text", ["", "isbn,title\n1,2\n", "title,isbn,author,copies,year,tags\n"])
def test_r33_import_bad_header(text):
    with pytest.raises(ValueError):
        mod("csvio").import_books_csv(text)


def test_r33_short_row_is_error():
    books, errors = mod("csvio").import_books_csv(f"isbn,title,author,copies,year,tags\n{ISBN1},A,x\n")
    assert books == [] and errors[0][0] == 2


def test_r34_export_loans(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 10))
    lib.checkout(ISBN2, "M00002", D(2025, 3, 1))
    lib.return_book(ISBN2, "M00002", D(2025, 3, 15))
    out = mod("csvio").export_loans_csv(lib.loans)
    assert out.splitlines() == ["isbn,member_id,start,due,returned,renewals", f"{ISBN1},M00001,2025-03-10,2025-03-24,,0", f"{ISBN2},M00002,2025-03-01,2025-03-29,2025-03-15,0"]


def test_r35_import_members():
    text = "member_id,name,email,tier\nM00001,pat lee,P@X.org,\nM00002,sam,sam@x.org,premium\nM00001,dup,d@x.org,student\nbad,x,x@y.org,student\nM00003,z,nomail,standard\nM00004,k,k@x.org,gold\n"
    members, errors = mod("csvio").import_members_csv(text)
    assert [m["member_id"] for m in members] == ["M00001", "M00002"] and members[0]["tier"] == "standard" and members[0]["email"] == "p@x.org"
    assert [n for n, _ in errors] == [4, 5, 6, 7] and "duplicate member id" in errors[0][1]


def test_r35_import_members_header():
    with pytest.raises(ValueError):
        mod("csvio").import_members_csv("id,name\n")


# ---- reports (36-39) ----
def _busy(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 1))
    lib.checkout(ISBN2, "M00002", D(2025, 1, 1))
    lib.checkout(ISBN3, "M00003", D(2025, 3, 5))
    lib.checkout(ISBN1, "M00003", D(2025, 3, 5))
    return D(2025, 4, 20)


def test_r36_overdue_report(lib):
    today = _busy(lib)
    rows = mod("reports").overdue_report(lib, today)
    assert [r["member_id"] for r in rows] == ["M00002", "M00001", "M00003", "M00003"]
    assert [r["isbn"] for r in rows][2:] == sorted([ISBN1, ISBN3])
    assert [r["days_overdue"] for r in rows] == [81, 36, 25, 25]


def test_r36_overdue_report_values(lib):
    lib.checkout(ISBN1, "M00001", D(2025, 3, 1))
    r = mod("reports").overdue_report(lib, D(2025, 4, 1))
    assert r == [{"member_id": "M00001", "isbn": ISBN1, "days_overdue": 17, "fine": 4.25}]
    assert mod("reports").overdue_report(lib, D(2025, 3, 15)) == []


def test_r37_popular_books():
    loans = [{"isbn": "b"}, {"isbn": "a"}, {"isbn": "b"}, {"isbn": "c"}, {"isbn": "a"}, {"isbn": "d"}]
    r = mod("reports")
    assert r.popular_books(loans) == [("a", 2), ("b", 2), ("c", 1), ("d", 1)] and r.popular_books(loans, 1) == [("a", 2)] and r.popular_books([], 3) == [] and r.popular_books(loans, 0) == []


def test_r38_member_summary(lib):
    today = _busy(lib)
    assert mod("reports").member_summary(lib, "M00003", today) == {"name": "Stu Student", "tier": "student", "active": 2, "overdue": 2, "fines_due": 7.5}
    assert mod("reports").member_summary(lib, "M00002", today)["fines_due"] == 8.1
    assert mod("reports").member_summary(lib, "M00001", D(2025, 3, 2)) == {"name": "Pat Standard", "tier": "standard", "active": 1, "overdue": 0, "fines_due": 0.0}
    with pytest.raises(KeyError):
        mod("reports").member_summary(lib, "M09999", today)


def test_r39_inventory_summary(lib):
    assert mod("reports").inventory_summary(lib) == {"titles": 3, "copies": 4, "on_loan": 0, "available": 4}
    lib.checkout(ISBN1, "M00001", D(2025, 3, 1))
    assert mod("reports").inventory_summary(lib) == {"titles": 3, "copies": 4, "on_loan": 1, "available": 3}


# ---- cli (40-44) ----
def test_r40_41_add(run):
    assert run("add-book", "978-3-16-148410-0", "Alpha", "ann lee", "--copies", "2", "--year", "1999", "--tag", "x", "--tag", "Y") == (0, f"Added book {ISBN1} (2 copies)\n", "")
    assert run("add-book", ISBN1, "Alpha", "ann lee", "--copies", "3")[1] == f"Added book {ISBN1} (5 copies)\n"
    assert run("add-member", "M00001", "pat", "p@x.org", "--tier", "premium") == (0, "Added member M00001\n", "")


def test_r42_checkout_return_renew(run):
    run("add-book", ISBN1, "Alpha", "ann lee")
    run("add-member", "M00001", "pat", "p@x.org")
    assert run("checkout", "978-3-16-148410-0", "M00001")[:2] == (0, "Due 2025-03-24\n")
    assert run("renew", ISBN1, "M00001", today="2025-03-20")[:2] == (0, "Renewed, due 2025-04-07\n")
    assert run("return", ISBN1, "M00001", today="2025-04-07")[:2] == (0, "Returned\n")
    assert run("checkout", ISBN1, "M00001", "--days", "3")[1] == "Due 2025-03-13\n"
    assert run("return", ISBN1, "M00001", today="2025-03-20")[1] == "Returned fine $1.75\n"


def test_r43_search_and_overdue(run):
    run("add-book", ISBN1, "The Sea", "ann lee", "--copies", "2", "--tag", "x")
    run("add-book", ISBN2, "Sea Stories", "bob", "--tag", "y")
    run("add-member", "M00001", "pat", "p@x.org")
    run("checkout", ISBN2, "M00001")
    assert run("search", "sea")[1].splitlines() == [f"{ISBN2} | Sea Stories | Bob | 0/1", f"{ISBN1} | The Sea | Ann Lee | 2/2"]
    assert run("search", "sea", "--available")[1].splitlines() == [f"{ISBN1} | The Sea | Ann Lee | 2/2"]
    assert run("search", "sea", "--tag", "y")[1].splitlines() == [f"{ISBN2} | Sea Stories | Bob | 0/1"]
    assert run("search", "zzz")[1] == "(no books)\n"
    assert run("overdue")[1] == "(none overdue)\n"
    assert run("overdue", today="2025-04-01")[1] == f"M00001 {ISBN2} 8d $2.00\n"


def test_r44_error_codes(run):
    run("add-book", ISBN1, "Alpha", "ann lee")
    run("add-member", "M00001", "pat", "p@x.org")
    code, out, err = run("checkout", ISBN1, "M09999")
    assert (code, out, err) == (1, "", "error: no_member\n")
    assert run("checkout", ISBN2, "M00001")[2] == "error: no_book\n"
    run("checkout", ISBN1, "M00001")
    assert run("checkout", ISBN1, "M00001")[0:3:2] == (1, "error: already\n")
    assert run("return", ISBN2, "M00001")[0:3:2] == (1, "error: no_loan\n")
    assert run("add-member", "M00001", "dup", "d@x.org")[0:3:2] == (1, "error: duplicate_member\n")


@pytest.mark.parametrize("argv", [("add-book", "123", "t", "a"), ("add-member", "bad", "n", "n@x.org"), ("checkout", ISBN1, "M00001", "--days", "99"), ("bogus",), (), ("add-book", ISBN1)])
def test_r44_value_and_usage_errors(run, argv):
    run("add-book", ISBN1, "Alpha", "ann lee")
    run("add-member", "M00001", "pat", "p@x.org")
    code, out, err = run(*argv)
    assert code == 2 and err.startswith("error: ") and out == ""


def test_r44_bad_today(tmp_path, capsys):
    assert mod("cli").main(["--db", str(tmp_path / "x.json"), "--today", "not-a-date", "overdue"]) == 2


def test_r40_module_entry_point(tmp_path):
    env = {**os.environ, "PYTHONPATH": conftest.OUT}
    r = subprocess.run([sys.executable, "-m", "library.cli", "--db", str(tmp_path / "e.json"), "--today", "2025-03-10", "add-member", "M00001", "pat", "p@x.org"],
                       capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert (r.returncode, r.stdout) == (0, "Added member M00001\n")
    r = subprocess.run([sys.executable, "-m", "library.cli", "--db", str(tmp_path / "e.json"), "overdue", "--bogus"], capture_output=True, text=True, env=env, cwd=str(tmp_path))
    assert r.returncode == 2 and r.stderr.startswith("error: ")
