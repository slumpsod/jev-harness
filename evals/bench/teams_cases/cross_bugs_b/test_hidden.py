import pytest


def order(sku="widget", qty=2, w=0.5, id="A1"):
    return {"id": id, "sku": sku, "qty": qty, "weight_kg": w}


# ---------------- the six seeded bugs (3 local, 3 across modules) ----------------
def test_bug_shipping_boundary_at_5kg(pricing):
    assert pricing.shipping_rate(5) == 7.5 and pricing.shipping_rate(5.01) == 12.0


def test_bug_batch_line_numbers_start_at_1(parser):
    _, errors = parser.parse_batch("bad\nA;w;1;1kg\nalso bad\n")
    assert [n for n, _ in errors] == [1, 3]


def test_bug_no_discount_by_default(pricing):
    assert pricing.line_total(10.0, 3) == 30.0


def test_bug_invoice_weight_is_kilograms(invoice):
    out = invoice.render(order(qty=4, w=0.625), {"widget": 10})
    assert out.splitlines()[1] == "Weight: 2.5kg"


def test_bug_invoice_coupon_argument_order(invoice):
    out = invoice.render(order(qty=2, w=0.5), {"widget": 10}, coupon_percent=10)
    assert out.splitlines()[-1] == "Total: $11.70"          # (items 9.00 + shipping 4.00 = 13.00, less 10 per cent)


def test_bug_invoice_reports_what_is_left(invoice):
    out = invoice.render(order(qty=2), {"widget": 7})
    assert "Left in stock: 5" in out.splitlines()


# ---------------- regression ----------------
@pytest.mark.parametrize("v,u,want", [(1, "kg", 1), (500, "g", 0.5), (2.2046226218, "lb", 1.0), (0, "g", 0)])
def test_reg_to_kg(weights, v, u, want):
    assert weights.to_kg(v, u) == pytest.approx(want, rel=1e-6)


def test_reg_to_kg_bad_unit(weights):
    with pytest.raises(ValueError):
        weights.to_kg(1, "oz")


def test_reg_lb_roundtrip(weights):
    assert weights.kg_to_lb(weights.lb_to_kg(10)) == pytest.approx(10)


@pytest.mark.parametrize("kg,want", [(0, "0g"), (0.25, "250g"), (0.9996, "1000g"), (1, "1.0kg"), (2.54, "2.5kg"), (12, "12.0kg")])
def test_reg_fmt_kg(weights, kg, want):
    assert weights.fmt_kg(kg) == want


def test_reg_parse_order(parser):
    assert parser.parse_order("A1;widget;3;500g") == {"id": "A1", "sku": "widget", "qty": 3, "weight_kg": 0.5}
    assert parser.parse_order(" B2 ; gadget ; 1 ; 2.5kg ")["weight_kg"] == 2.5
    assert parser.parse_order("C3;gizmo;2;10lb")["weight_kg"] == pytest.approx(4.5359237)


@pytest.mark.parametrize("line", ["", "a;b;1", "a;b;1;2kg;x", ";b;1;1kg", "a;;1;1kg", "a;b;x;1kg", "a;b;0;1kg", "a;b;1.5;1kg", "a;b;1;1oz", "a;b;1;kg", "a;b;1;-1kg"])
def test_reg_parse_order_bad(parser, line):
    with pytest.raises(ValueError):
        parser.parse_order(line)


def test_reg_parse_batch_skips_and_counts(parser):
    orders, errors = parser.parse_batch("# header\n\nA;w;1;1kg\nB;w;2;2kg\n")
    assert [o["id"] for o in orders] == ["A", "B"] and errors == []


@pytest.mark.parametrize("w,want", [(0.1, 4.0), (1, 4.0), (1.01, 7.5), (4.9, 7.5), (5.5, 12.0), (20, 12.0), (20.01, 12.5), (22, 13.0), (25.5, 15.0)])
def test_reg_shipping_rate(pricing, w, want):
    assert pricing.shipping_rate(w) == want


@pytest.mark.parametrize("w", [0, -1])
def test_reg_shipping_rate_bad(pricing, w):
    with pytest.raises(ValueError):
        pricing.shipping_rate(w)


@pytest.mark.parametrize("p,pc,want", [(100, 10, 90.0), (19.99, 15, 16.99), (10, 0, 10.0), (10, 100, 0.0)])
def test_reg_apply_discount(pricing, p, pc, want):
    assert pricing.apply_discount(p, pc) == want


@pytest.mark.parametrize("pc", [-1, 100.1])
def test_reg_apply_discount_bad(pricing, pc):
    with pytest.raises(ValueError):
        pricing.apply_discount(10, pc)


def test_reg_line_total_with_discount(pricing):
    assert pricing.line_total(10.0, 3, 10) == 27.0 and pricing.line_total(0.333, 3, 0.0) == 1.0


@pytest.mark.parametrize("q,want", [(1, 0.0), (9, 0.0), (10, 5.0), (49, 5.0), (50, 10.0), (500, 10.0)])
def test_reg_volume_discount(pricing, q, want):
    assert pricing.volume_discount(q) == want


def test_reg_order_cost(pricing):
    assert pricing.order_cost(order("gadget", 10, 0.3)) == {"items": 114.0, "shipping": 7.5, "total": 121.5}
    assert pricing.order_cost(order("widget", 2, 0.4))["shipping"] == 4.0
    with pytest.raises(ValueError):
        pricing.order_cost(order("nope"))


def test_reg_stock(stock):
    s = {"a": 3}
    assert stock.available(s, "a") == 3 and stock.available(s, "zzz") == 0
    r = stock.reserve(s, "a", 2)
    assert r["reserved"] == 2 and s == {"a": 1}
    r = stock.reserve(s, "a", 5)
    assert r["reserved"] == 1 and s == {"a": 0}
    assert stock.reserve(s, "never", 1)["reserved"] == 0 and s["never"] == 0
    for bad in (0, -1):
        with pytest.raises(ValueError):
            stock.reserve(s, "a", bad)


def test_reg_release_and_restock(stock):
    s = {"a": 1, "b": 5, "c": 4}
    stock.release(s, "a", 3)
    stock.release(s, "d", 1)
    assert s == {"a": 4, "b": 5, "c": 4, "d": 1}
    assert stock.restock_needed(s) == ["a", "c", "d"] and stock.restock_needed(s, 2) == ["d"] and stock.restock_needed({}) == []
    with pytest.raises(ValueError):
        stock.release(s, "a", 0)


def test_reg_invoice_pieces(invoice):
    s = {"widget": 1}
    out = invoice.render(order(qty=3, w=0.2), s).splitlines()
    assert out[0] == "Order A1: widget x 3" and out[2] == "Reserved: 1 of 3 (backorder: 2)"
    assert out[-3] == "Items: $13.50" and out[-2] == "Shipping: $4.00" and out[-1] == "Total: $17.50"
    assert s == {"widget": 0}


def test_reg_invoice_no_coupon_line(invoice):
    assert not any(l.startswith("Coupon") for l in invoice.render(order(), {"widget": 5}).splitlines())
