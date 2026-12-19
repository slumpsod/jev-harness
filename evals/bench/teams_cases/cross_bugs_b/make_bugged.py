"""Writes shipping_bugged/ from shipping_ref/ by 6 seeded edits (3 local, 3 across module interfaces). Run once; the output is committed."""
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
EDITS = [
    ("pricing.py", "    if weight_kg <= 5:\n", "    if weight_kg < 5:\n"),
    ("parser.py", "for n, line in enumerate(text.splitlines(), 1):", "for n, line in enumerate(text.splitlines()):"),
    ("pricing.py", "def line_total(unit_price: float, qty: int, discount: float = 0.0)", "def line_total(unit_price: float, qty: int, discount: float = 5.0)"),
    ("invoice.py", "weights.fmt_kg(order['weight_kg'] * order['qty'])", "weights.fmt_kg(weights.kg_to_lb(order['weight_kg'] * order['qty']))"),
    ("invoice.py", "total = pricing.apply_discount(total, coupon_percent)", "total = pricing.apply_discount(coupon_percent, total)"),
    ("stock.py", '"left": stock[sku]}', '"lft": stock[sku]}'),
]
src, dst = HERE / "shipping_ref", HERE / "shipping_bugged"
if dst.exists():
    shutil.rmtree(dst)
shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
for f, a, b in EDITS:
    t = (dst / f).read_text()
    assert t.count(a) == 1, (f, a)
    (dst / f).write_bytes(t.replace(a, b).encode())
