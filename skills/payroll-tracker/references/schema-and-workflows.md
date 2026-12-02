# Submissions Schema & Workflows

## Current submissions.json Schema (as of 2026-W20)

```json
{
  "submissions": [
    {
      "id": "YYYY-MM-DD-customer-city",
      "date": "YYYY-MM-DD",
      "week": "YYYY-Www",
      "submitter": "@mastercheefu",
      "customer": "Full Name",
      "address": "Full Address",
      "contact": {
        "phone": "phone number",
        "email": "email"
      },
      "service": "Service description",
      "details": {
        "pre_r_value": "R-30",
        "installed_r_value": "R-30",
        "final_r_value": "R-60",
        "area_sqft": 1300,
        "rebate_tier": "Tier 1 ($0.32/sq ft)",
        "expected_rebate": 416,
        "year_built": 2016,
        "additional_services": ["Energy Audit", "Air Sealing", ...]
      },
      "required_fields": {
        "service_agreement": "Agreement ID",
        "enbridge_contract": "ThermWise application submitted" | "None",
        "check": {
          "number": "1096",
          "amount": 4550.0,
          "note": "Payment notes"
        },
        "hours": [
          {"person": "Jed", "role": "Setup & Close", "hours": 6},
          {"person": "Talon", "role": "Labor", "hours": 6}
        ]
      },
      "contractor": {
        "name": "Kris Grover",
        "id": "1377",
        "company": "Eco Insulation",
        "ut_license": "8483405-5501"
      },
      "documents": ["List of document descriptions"],
      "notes": ["Freeform notes"],
      "status": "complete",
      "submitted_at": "ISO timestamp"
    }
  ],
  "follow_ups": [],
  "weekly_reports": []
}
```

## Schema Compatibility — ✅ Fixed (2026-05-23)

`payroll.py` `compile_weekly_report()` now supports both the old schema (flat `setup_person`/`close_person` fields) and the new schema (`required_fields.hours` array with `person`/`role`/`hours` objects). Backward compatible — no further code changes needed.

## Handling Scanned PDFs

Service agreements and ThermWise rebate applications are often scanned PDFs with no extractable text. Workflow:

1. Try `pymupdf` text extraction first
2. If empty, convert pages to PNG images at 200 DPI
3. Use `vision_analyze` on each page to extract text
4. Cross-reference handwritten data across pages (names, dates, amounts)

Install pymupdf if missing: `pip3 install pymupdf -q`

## Common Pitfalls

- **Day-of-week errors:** Always verify the day of week for a date (e.g., May 16, 2026 is Saturday, not Thursday). Use `date` command or Python `datetime`.
- **Week calculation:** ISO week vs payroll week (Mon-Sat) can differ. Payroll week key: `YYYY-Www` where www is the Monday's ISO week.
- **Name variations:** Handwritten customer names vary across documents (e.g., "Pugmire" vs "Pugmeyer"). Note discrepancies.
- **Date ambiguity:** Handwritten years like "26" could be 2026 or 2016. Cross-reference with context.
- **Rebate vs discount:** Rebates (Enbridge/ThermWise) go to the customer. Discounts are contractor concessions. Revenue reporting treats them differently.
