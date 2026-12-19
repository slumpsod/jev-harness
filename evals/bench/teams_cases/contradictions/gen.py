"""The 30 documents of the `contradictions` task, built from a seed, with the planted contradictions known by construction.

build(flavor) -> (docs {file name: text}, truth [{file, others, field, subject, fact}]);  score(pred, truth) -> precision/recall/F1.
The same code makes both variants (flavor "a" and "b": different companies, people, items and seed).
"""
from __future__ import annotations

import datetime as dt
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
FLAVORS = {
    "a": {"seed": 8101, "us": "Brightwater Logistics",
          "subjects": ["ridgeway", "harlow", "mosswood", "tern", "calder", "oxbow"],
          "parties": ["Ridgeway Pallets Ltd", "Harlow Freight Ltd", "Mosswood Packaging Co", "Tern Cold Storage Ltd", "Calder Fuel Services", "Oxbow Tyres Ltd"],
          "extra_parties": ["Larkfield Haulage Ltd", "Dunmore Supplies Co", "Pennant Containers Ltd"],
          "people": ["Dana Whitfield", "Marcus Okoye", "Ines Calderon", "Tomasz Brandt", "Priya Nair", "Owen Hargreave"],
          "extra_people": ["Helen Voss", "Rafael Quist", "Noor Haddad"],
          "units": ["pallets", "freight movements", "packaging kits", "cold-room slots", "fuel drops", "tyre sets"]},
    "b": {"seed": 9203, "us": "Kestrel Property Group",
          "subjects": ["elmbank", "fenwick", "granary", "hollin", "ironside", "juniper"],
          "parties": ["Elmbank Cleaning Ltd", "Fenwick Security Ltd", "Granary Catering Co", "Hollin Lifts Ltd", "Ironside Roofing Ltd", "Juniper Gardens Co"],
          "extra_parties": ["Kilnworth Electrical Ltd", "Lowmoor Plumbing Co", "Marlpit Glazing Ltd"],
          "people": ["Sasha Brennan", "Gideon Marsh", "Leila Farouk", "Piers Yardley", "Annika Solberg", "Cormac Teague"],
          "extra_people": ["Yvonne Rudd", "Basil Orme", "Tamsin Veale"],
          "units": ["cleaning visits", "guard shifts", "catered events", "lift inspections", "roof repairs", "garden visits"]},
}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
FILLER = [
    "The team went through the open items in the usual order.", "Nothing in this note changes the working arrangements already in place.",
    "Site access remains by appointment through the front desk.", "The weather caused a short delay on the previous visit but no lasting problem.",
    "Please keep this message with the rest of the file for the audit.", "The finance team asked that references quote the contract number.",
    "Both sides agreed that communication has been good so far.", "A follow-up call is pencilled in for later in the quarter.",
    "Health and safety paperwork was received and filed.", "No complaints have been logged against this supplier this year.",
    "The usual terms on insurance and liability apply.", "Parking for deliveries is at the rear loading bay.",
    "The previous quarter's review raised no concerns.", "Staff changes at either company will be notified in writing.",
    "This document is internal and should not be forwarded.", "Questions can be sent to the operations mailbox.",
    "The schedule of works is attached to the main agreement.", "Invoices are payable within thirty days of receipt.",
    "The supplier confirmed that its insurance certificate is current.", "The regional office will keep a copy of the signed pages.",
]


def _date(rnd, lo=dt.date(2024, 1, 5), span=700):
    return lo + dt.timedelta(days=rnd.randrange(span))


def _fmt_date(d, rnd):
    return rnd.choice([d.isoformat(), f"{MONTHS[d.month - 1]} {d.day}, {d.year}", f"{d.day} {MONTHS[d.month - 1]} {d.year}"])


def _fmt_amount(v, rnd, approx_ok=False):
    opts = [f"${v:,}", f"{v:,} USD", f"USD {v:,}.00"]
    if approx_ok and v % 1000 == 0:
        opts.append(f"about ${v // 1000}k")
    return rnd.choice(opts)


def build(flavor: str = "a"):
    F = FLAVORS[flavor]
    rnd = random.Random(F["seed"])
    subs = []
    for i, code in enumerate(F["subjects"]):
        start = _date(rnd)
        end = start + dt.timedelta(days=rnd.randrange(240, 700))
        subs.append({"code": code, "party": F["parties"][i], "alias": F["parties"][i].rsplit(" ", 1)[0], "sig": F["people"][i],
                     "start": start, "end": end, "amount": rnd.randrange(12, 90) * 1000, "qty": rnd.randrange(8, 40) * 10, "unit": F["units"][i]})
    # which (subject, fact) pairs are mutated, and in which non-contract doc
    kinds = ["invoice1", "invoice2", "email", "notes"]
    facts = ["start", "end", "amount", "amount", "party", "sig", "qty", "qty"]
    subj_order = list(range(6))
    rnd.shuffle(subj_order)
    plan, used = [], set()
    pairs = [(subj_order[i % 6], f) for i, f in enumerate(facts)]
    for si, f in pairs:
        while (si, f) in used:
            si = (si + 1) % 6
        used.add((si, f))
        plan.append((si, f))
    mutated: dict[tuple[str, str], tuple[str, object]] = {}   # (doc file, fact) -> (field category, wrong value)
    docs_facts: dict[str, dict[str, object]] = {}             # doc file -> {fact: value stated}
    mut_doc: dict[tuple[int, str], str] = {}
    taken = set()
    for si, f in plan:
        cands = [k for k in kinds if (si, k) not in taken]
        k = rnd.choice(cands)
        taken.add((si, k))
        mut_doc[(si, f)] = f"{k}_{subs[si]['code']}.txt"

    def wrong(s, f):
        if f in ("start", "end"):
            return s[f] + dt.timedelta(days=rnd.choice([-1, 1]) * rnd.randrange(21, 75))
        if f == "amount":
            return int(round(s["amount"] * rnd.choice([0.8, 0.85, 1.15, 1.25]), -2))
        if f == "party":
            return rnd.choice(F["extra_parties"])
        if f == "sig":
            return rnd.choice(F["extra_people"])
        return s["qty"] + rnd.choice([-1, 1]) * rnd.randrange(20, 60)

    docs: dict[str, str] = {}
    amended: set[int] = set()
    truth = []
    stated: dict[str, dict[str, bool]] = {}
    for si, s in enumerate(subs):
        c = s["code"]
        for kind in ["contract", "invoice1", "invoice2", "email", "notes"]:
            fname = f"{kind}_{c}.txt"
            chosen = ["party", "sig", "start", "end", "amount", "qty"] if kind == "contract" else rnd.sample(["party", "sig", "start", "end", "amount", "qty"], 3)
            for (sj, f), d in mut_doc.items():                               # a mutated fact must be stated in its doc
                if d == fname and f not in chosen:
                    chosen[-1] = f
            stated[fname] = {f: True for f in chosen}
            val = {f: s[f] for f in chosen}
            for (sj, f), d in mut_doc.items():
                if d == fname and sj == si:
                    val[f] = wrong(s, f)
            lines = []
            alias_ok = kind != "contract"
            for f in chosen:
                v = val[f]
                if f == "party":
                    nm = v if isinstance(v, str) and v != s["party"] else s["party"]
                    if kind == "contract":
                        lines.append(f"This agreement is made between {F['us']} and {nm} (the Supplier).")
                    else:
                        shown = nm if v != s["party"] else (nm.rsplit(" ", 1)[0] if rnd.random() < 0.5 else nm)
                        lines.append(rnd.choice([f"Supplier: {shown}.", f"This relates to our supply arrangement with {shown}."]))
                elif f == "sig":
                    last = v.split()[-1]
                    lines.append(rnd.choice([f"Signed for the Supplier by {v}.", f"{v[0]}. {last} signed for the Supplier.", f"{v} is the Supplier's authorised signatory."])
                                 if kind == "contract" else rnd.choice([f"{v} is signing for the Supplier.", f"{v[0]}. {last} confirmed by phone that the Supplier's signatory is {v}."]))
                elif f in ("start", "end"):
                    word = "begins" if f == "start" else "ends"
                    lines.append(rnd.choice([f"The term {word} on {_fmt_date(v, rnd)}.", f"Per the contract, the term {word} {_fmt_date(v, rnd)}."]))
                elif f == "amount":
                    lines.append(rnd.choice([f"The total contract value is {_fmt_amount(v, rnd, kind != 'contract')}.", f"Contract value: {_fmt_amount(v, rnd, kind != 'contract')}."]))
                else:
                    lines.append(rnd.choice([f"The Supplier will deliver {v} {s['unit']} over the term.", f"The contract covers {v} {s['unit']} in total."]))
            # near misses, none of which is a contradiction
            if kind == "invoice1" and si in (0, 3):
                lines.append(f"This is part payment 1 of 3: {_fmt_amount(s['amount'] // 3 // 100 * 100, rnd)} falls due now against the contract value.")
            if kind == "invoice2" and si in (1, 4):
                lines.append(f"The first delivery covered {s['qty'] // 4} of the {s['unit']} in the contract.")
            if kind in ("notes", "email") and si in (2, 5) and fname not in mut_doc.values() and si not in amended:
                amended.add(si)
                new_end = s["end"] + dt.timedelta(days=45)
                lines.append(f"Amendment No. 1 (agreed in writing) moves the end of the term from {_fmt_date(s['end'], rnd)} to {_fmt_date(new_end, rnd)}.")
                stated[fname]["end_amended"] = True
            filler = rnd.sample(FILLER, 9)
            body = []
            for i in range(max(len(filler), len(lines) * 2)):
                if i % 2 == 1 and lines:
                    body.append(lines.pop(0))
                if i < len(filler):
                    body.append(filler[i])
            body += lines
            head = {"contract": f"SUPPLY CONTRACT {c.upper()}-{si + 1:02d}", "invoice1": f"INVOICE 1 - CONTRACT {c.upper()}-{si + 1:02d}",
                    "invoice2": f"INVOICE 2 - CONTRACT {c.upper()}-{si + 1:02d}", "email": f"EMAIL re contract {c.upper()}-{si + 1:02d}",
                    "notes": f"MEETING NOTES - contract {c.upper()}-{si + 1:02d}"}[kind]
            docs[fname] = head + "\n\n" + "\n".join(body) + "\n"
    cat = {"start": "date", "end": "date", "amount": "amount", "party": "name", "sig": "name", "qty": "quantity"}
    for (si, f), d in mut_doc.items():
        c = subs[si]["code"]
        others = [fn for fn in docs if fn.endswith(f"_{c}.txt") and fn != d and stated[fn].get(f) and (fn.startswith("contract") or (si, f) not in {k for k, v in mut_doc.items() if v == fn})]
        truth.append({"file": d, "others": sorted(others), "field": cat[f], "subject": c, "fact": f})
    return docs, truth


def write_docs(folder: Path, flavor: str = "a") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    docs, _ = build(flavor)
    for n, t in docs.items():
        (folder / n).write_text(t, encoding="utf-8")


def score(pred, truth) -> dict:
    """F1 of a list of {"files": [a, b], "field": ...} against the planted contradictions."""
    left = list(truth)
    tp = 0
    pred = [p for p in pred if isinstance(p, dict) and isinstance(p.get("files"), list) and len(p["files"]) == 2]
    for p in pred:
        files = [Path(str(x)).name for x in p["files"]]
        field = str(p.get("field", "")).strip().lower()
        for t in left:
            if field == t["field"] and ((files[0] == t["file"] and files[1] in t["others"]) or (files[1] == t["file"] and files[0] in t["others"])):
                left.remove(t)
                tp += 1
                break
    prec = tp / len(pred) if pred else 0.0
    rec = tp / len(truth)
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return {"tp": tp, "predicted": len(pred), "planted": len(truth), "precision": round(prec, 3), "recall": round(rec, 3), "f1": round(f1, 4)}


def reference_answer(truth) -> list[dict]:
    return [{"files": [t["file"], t["others"][0]], "field": t["field"]} for t in truth]


if __name__ == "__main__":
    docs, truth = build("a")
    print(len(docs), json.dumps(truth, indent=1)[:600])
