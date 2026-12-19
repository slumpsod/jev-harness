"""The business and the given prices.json of the site_build task (variant a: a bike repair shop; b: a bakery)."""
from __future__ import annotations

import json
from pathlib import Path

BIZ = {
    "a": {"name": "Tidewater Bike Repair", "tagline": "Fast, honest repairs for every kind of bike", "address": "14 Quay Lane, Portbury", "phone": "01234 567 890", "currency": "$",
          "services": ["Tune-ups", "Brake and gear repair", "Wheel building", "Puncture and tyre fitting", "Custom builds"],
          "plans": [{"name": "Basic tune-up", "price": 45, "includes": "Brakes and gears checked and adjusted"}, {"name": "Full service", "price": 95, "includes": "Strip, clean, regrease and adjust everything"},
                    {"name": "Wheel true", "price": 25, "includes": "One wheel trued and tensioned"}, {"name": "Puncture fix", "price": 12, "includes": "Tube patched or replaced, tyre checked"}]},
    "b": {"name": "Harbour Lane Bakery", "tagline": "Bread, buns and cakes baked every morning", "address": "3 Harbour Lane, Seaford", "phone": "01987 654 321", "currency": "€",
          "services": ["Sourdough loaves", "Pastries and buns", "Celebration cakes", "Gluten-free baking", "Catering boxes"],
          "plans": [{"name": "Weekly loaf", "price": 4.5, "includes": "One sourdough loaf, collected each Saturday"}, {"name": "Breakfast box", "price": 18, "includes": "Six pastries and two loaves"},
                    {"name": "Party cake", "price": 42.5, "includes": "A cake for up to twelve people, made to order"}, {"name": "Office catering", "price": 120, "includes": "Pastries, bread and cakes for twenty"},
                    {"name": "Bread club", "price": 30, "includes": "Four loaves a month, delivered"}]},
}
PAGES = ["index", "about", "services", "pricing", "gallery", "contact"]


def prices(variant: str) -> dict:
    return {"currency": BIZ[variant]["currency"], "plans": BIZ[variant]["plans"]}


def write_given(folder: Path, variant: str) -> None:
    (folder / "site").mkdir(parents=True, exist_ok=True)
    (folder / "site" / "prices.json").write_text(json.dumps(prices(variant), indent=1, ensure_ascii=False), encoding="utf-8")


def fill(text: str, variant: str, folder: str) -> str:
    b = BIZ[variant]
    return (text.replace("{folder}", folder).replace("{name}", b["name"]).replace("{tagline}", b["tagline"]).replace("{address}", b["address"]).replace("{phone}", b["phone"])
            .replace("{currency}", b["currency"]).replace("{services}", ", ".join(b["services"])).replace("{nplans}", str(len(b["plans"]))))
