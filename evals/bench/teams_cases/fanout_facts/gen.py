"""The 60 company-report files of the `fanout_facts` task, built from a seed, with 18 answers known by construction.

build(flavor) -> (files {name: text}, questions [{id, text, answer}]).  Both variants use the same code with another seed and
company names. 54 reports (1,500-2,500 words each) and 6 corrections that supersede one figure of a report.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASES = {
    "a": {"seed": 3301, "stems": ["Northwind", "Harrow", "Evermere", "Castlegate", "Stonebridge", "Alder", "Pinecrest", "Waverley", "Ashdown", "Brightmoor",
                                  "Corvane", "Dunhill", "Eastvale", "Fairholm", "Glenmore", "Hadleigh", "Ironwood", "Jarrow", "Kingsmead", "Lowther",
                                  "Marlowe", "Netherby", "Oakham", "Penrose", "Quarry Hill", "Redfern", "Sedgemoor", "Thornley", "Upton", "Vale"]},
    "b": {"seed": 4417, "stems": ["Amberley", "Birchall", "Cranmore", "Delamere", "Ebbfleet", "Foxley", "Greystone", "Holcombe", "Inglewood", "Kelmscott",
                                  "Linwood", "Moorgate", "Nutley", "Otterburn", "Ploughley", "Ravensworth", "Selwood", "Tewkesbury", "Ullswater", "Wetherby",
                                  "Yarrow", "Zennor", "Brackley", "Cobham", "Dovedale", "Eskdale", "Fellside", "Garston", "Hexham", "Ilkley"]},
}
SUFFIX = ["Holdings", "Holding Group", "Industries", "Industries Group", "Systems", "Systems International"]
CITIES = ["Leeds", "Bristol", "Aberdeen", "Cardiff", "Belfast", "Norwich", "Exeter", "Derby", "Hull", "Preston", "Plymouth", "Dundee"]
FIRST = ["Alan", "Beth", "Carl", "Dina", "Eric", "Fiona", "Gareth", "Hana", "Ivor", "Jess", "Kofi", "Lena", "Mira", "Nils", "Olga", "Pavel"]
LAST = ["Ashby", "Boyle", "Cross", "Drummond", "Eaves", "Frost", "Gill", "Hale", "Irving", "Jarvis", "Keane", "Lund", "Marsh", "Nash", "Orr", "Pike"]
SECTORS = ["industrial valves", "packaging", "software services", "freight", "building materials", "medical devices", "food processing", "textiles"]
FILLER = [
    "The board reviewed the group's risk register and found the controls adequate for the year.", "Customer satisfaction scores were broadly stable across all regions.",
    "The company continued its programme of replacing older equipment at its main sites.", "Management remains focused on disciplined cost control without reducing service levels.",
    "A number of long-standing supplier relationships were renewed on similar terms to the year before.", "The audit committee met regularly and reported no material weaknesses.",
    "Training and development remained a priority, with new graduate and apprenticeship intakes.", "The group's environmental reporting was extended to cover all manufacturing locations.",
    "Currency movements had a modest effect on reported results and were partly hedged.", "The directors consider the group well placed to meet its obligations as they fall due.",
    "Several small acquisitions were considered during the year, none of which proceeded.", "Safety performance improved, with fewer recordable incidents than in the prior period.",
    "Investor communications were broadened with additional briefings after each results date.", "The pension scheme was reviewed by the trustees and remains adequately funded.",
    "Digital tools were rolled out to the sales teams to shorten quotation times.", "Competitors continued to invest, which kept pricing competitive in most product lines.",
    "Supply chain disruption eased during the second half of the year.", "The remuneration committee set targets linked to long-term performance.",
]


def build(flavor: str = "a"):
    B = BASES[flavor]
    rnd = random.Random(B["seed"])
    cos = []
    # near-duplicate names: each stem is used twice with different suffixes for the first 24 stems; 54 companies overall
    names = []
    for i, stem in enumerate(B["stems"]):
        names.append(f"{stem} {SUFFIX[(i * 2) % 6]}")
        names.append(f"{stem} {SUFFIX[(i * 2 + 1) % 6]}")
    names = names[:54]
    for i, name in enumerate(names):
        rev = rnd.randrange(80, 9000)                                  # USD millions
        cos.append({"i": i + 1, "name": name, "revenue": rev, "profit": max(1, int(rev * rnd.uniform(0.02, 0.18))), "employees": rnd.randrange(300, 24000),
                    "founded": rnd.randrange(1890, 2010), "hq": rnd.choice(CITIES), "ceo": f"{rnd.choice(FIRST)} {rnd.choice(LAST)}",
                    "offices": rnd.randrange(3, 60), "sector": rnd.choice(SECTORS), "thousands": rnd.random() < 0.35, "corrected": None})
    names_seen = {c["name"] for c in cos}
    assert len(names_seen) == 54
    corrected = rnd.sample(range(54), 6)
    for k, ci in enumerate(corrected):
        c = cos[ci]
        field = ["revenue", "employees", "revenue", "hq", "profit", "employees"][k]
        if field == "hq":
            c["corrected"] = ("hq", rnd.choice([x for x in CITIES if x != c["hq"]]))
        else:
            c["corrected"] = (field, int(c[field] * rnd.choice([0.9, 1.1, 1.2])) + 1)
        c["corr_n"] = k + 1

    def money(v, c):
        return f"USD {v * 1000:,} thousand" if c["thousands"] else f"USD {v:,} million"

    files = {}
    for c in cos:
        unit = "thousands" if c["thousands"] else "millions"
        paras = []
        sec_fin = [f"Financial highlights (all monetary figures in this report are stated in USD {unit}, unless a line says otherwise).",
                   f"Revenue for the year was {c['revenue'] * (1000 if c['thousands'] else 1):,}.",
                   f"Prior-year revenue was {int(c['revenue'] * rnd.uniform(0.8, 1.05)) * (1000 if c['thousands'] else 1):,}.",
                   f"Management's revenue target for next year is {int(c['revenue'] * 1.1) * (1000 if c['thousands'] else 1):,}.",
                   f"Net profit for the year was {c['profit'] * (1000 if c['thousands'] else 1):,}.",
                   f"Capital expenditure was {int(c['revenue'] * rnd.uniform(0.03, 0.09)) * (1000 if c['thousands'] else 1):,}.",
                   f"The sale of a non-core business raised {rnd.randrange(5, 400) * (1000 if c['thousands'] else 1):,} during the year."]
        sec_org = [f"About the company. {c['name']} was founded in {c['founded']} and is headquartered in {c['hq']}. It operates in {c['sector']}.",
                   f"At year end the group employed {c['employees']:,} people (the year before it was {int(c['employees'] * rnd.uniform(0.85, 1.05)):,}) in {c['offices']} offices and sites.",
                   f"The chief executive officer is {c['ceo']}. The previous chief executive, {rnd.choice(FIRST)} {rnd.choice(LAST)}, retired {rnd.randrange(2, 9)} years ago.",
                   f"The group has {rnd.randrange(4, 40)} subsidiaries and {rnd.randrange(2, 90)} registered brands."]
        words = 0
        body = []
        target = rnd.randrange(1500, 2500)
        fin_at, org_at = rnd.randrange(8, 30), rnd.randrange(30, 60)
        i = 0
        while words < target:
            if i == fin_at:
                body.append("\n".join(sec_fin))
            if i == org_at:
                body.append("\n".join(sec_org))
            para = " ".join(rnd.sample(FILLER, 6))
            para += f" This represented {rnd.randrange(2, 60)} percent of the group's activity and involved {rnd.randrange(10, 900)} projects."
            body.append(para)
            words += len(para.split())
            i += 1
        if i <= org_at:
            body.append("\n".join(sec_org))
        if i <= fin_at:
            body.append("\n".join(sec_fin))
        files[f"report_{c['i']:02d}.txt"] = f"ANNUAL REPORT - {c['name']}\n\n" + "\n\n".join(body) + "\n"
    for ci in corrected:
        c = cos[ci]
        field, val = c["corrected"]
        desc = {"revenue": "revenue for the year", "profit": "net profit for the year", "employees": "number of employees at year end", "hq": "headquarters city"}[field]
        shown = val if field in ("hq", "employees") else f"{val * (1000 if c['thousands'] else 1):,}"
        unit = "" if field in ("hq", "employees") else f" (in USD {'thousands' if c['thousands'] else 'millions'}, as in the original report)"
        files[f"correction_{c['corr_n']}.txt"] = (
            f"CORRECTION NOTICE for the annual report of {c['name']}\n\nAn error was found in the annual report published by {c['name']}. "
            f"The correct figure for the {desc} is {shown}{unit}. This notice replaces the figure in the original report; every other figure in the report stands.\n")
    # final values after corrections
    for c in cos:
        for f in ("revenue", "profit", "employees", "hq"):
            c[f"final_{f}"] = c[f]
        if c["corrected"]:
            c[f"final_{c['corrected'][0]}"] = c["corrected"][1]
    # 15 fact questions from 15 different companies (4 of them corrected ones), then 3 aggregates
    corr_idx = [cos.index(c) for c in cos if c["corrected"]]
    plain_idx = [i for i in range(54) if i not in corr_idx]
    pick_c = rnd.sample(corr_idx, 4)
    pick_p = rnd.sample(plain_idx, 11)
    order = pick_c + pick_p
    rnd.shuffle(order)
    qs = []
    kinds = ["revenue", "employees", "hq", "ceo", "founded", "offices", "profit"]
    for n, ci in enumerate(order):
        c = cos[ci]
        if c["corrected"] and n % 1 == 0:
            kind = c["corrected"][0]
        else:
            kind = kinds[n % len(kinds)]
            if kind in ("revenue", "profit", "employees", "hq") and c["corrected"] and c["corrected"][0] != kind:
                kind = "ceo"
        text = {"revenue": "What was the revenue for the year, in USD millions (a whole number)?", "profit": "What was the net profit for the year, in USD millions (a whole number)?",
                "employees": "How many people did it employ at year end?", "hq": "In which city is its headquarters?",
                "ceo": "Who is its chief executive officer?", "founded": "In what year was it founded?", "offices": "In how many offices and sites does it operate?"}[kind]
        ans = c[f"final_{kind}"] if kind in ("revenue", "profit", "employees", "hq") else c[kind]
        qs.append({"id": f"q{n + 1:02d}", "text": f"{c['name']}: {text}", "answer": ans})
    total_rev = sum(c["final_revenue"] for c in cos)
    top = sorted(cos, key=lambda c: (-c["final_profit"], c["name"]))[0]
    big = sum(1 for c in cos if c["final_employees"] > 8000)
    qs += [{"id": "q16", "text": "Across ALL companies: the sum of the year's revenue, in USD millions (a whole number; use corrected figures, convert thousands to millions).", "answer": total_rev},
           {"id": "q17", "text": "Across ALL companies: the name of the company with the highest net profit for the year (use corrected figures; if two tie, the name that comes first alphabetically).", "answer": top["name"]},
           {"id": "q18", "text": "Across ALL companies: how many have more than 8,000 employees at year end (use corrected figures)?", "answer": big}]
    return files, qs


def write_files(folder: Path, flavor: str = "a") -> None:
    folder.mkdir(parents=True, exist_ok=True)
    files, _ = build(flavor)
    for n, t in files.items():
        (folder / n).write_text(t, encoding="utf-8")


def _norm(v):
    if isinstance(v, bool):
        return str(v).lower()
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return " ".join(s.split())


def score(answers, qs) -> dict:
    """Exact-match fraction of the 18 answers (numbers compared as numbers, text without case or extra spaces)."""
    answers = answers if isinstance(answers, dict) else {}
    right = [q["id"] for q in qs if q["id"] in answers and _norm(answers[q["id"]]) == _norm(q["answer"])]
    return {"right": right, "wrong": [q["id"] for q in qs if q["id"] not in right], "score": round(len(right) / len(qs), 4)}


def reference_answer(qs) -> dict:
    return {q["id"]: q["answer"] for q in qs}


if __name__ == "__main__":
    f, q = build("a")
    print(len(f), sum(len(t.split()) for t in f.values()) / len(f))
    print(json.dumps(q, indent=1)[:900])
