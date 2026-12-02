# Opus Code Review — 2026-06-01

Comprehensive review by Claude Code (Opus model). Full findings below.

## Status

| ID | Severity | Description | Status |
|----|----------|-------------|--------|
| C1 | Critical | Monday cron reports wrong week | **FIXED** 2026-06-01 |
| C2 | Critical | Non-atomic writes → data loss risk | **FIXED** 2026-06-01 |
| C3 | Critical | Schema mismatch: add_submission writes dead schema | **FIXED** 2026-06-02 |
| H1 | High | Silent fallback to discounted check amount | **FIXED** 2026-06-01 |
| H2 | High | Notes regex drops cents ([\d,]+ stops at decimal) | **FIXED** 2026-06-01 |
| H3 | High | Float arithmetic for money (use Decimal) | **FIXED** 2026-06-01 |
| H4 | High | float() crashes on bad input (no validation) | **FIXED** 2026-06-01 |
| H5 | High | Deduction for absent person silently dropped | **FIXED** 2026-06-01 |
| H6 | High | Hardcoded "Jed"/"Talon", fragile substring roles | **FIXED** 2026-06-01 |
| H7 | High | %W week keys buggy at year boundaries | **FIXED** 2026-06-02 |
| H8 | High | get_week_range doesn't zero microseconds | **FIXED** 2026-06-02 |
| H9 | High | Customer-stem fallback leaks cross-week attachments | **FIXED** 2026-06-02 |
| H10 | High | Archive vs incoming → duplicate attachments | **FIXED** 2026-06-02 |
| M1-M8 | Medium | Various error handling, compression, OAuth issues | **FIXED** 2026-06-02 |

## Remaining Critical Items (Priority Order)

### C3 — Schema Mismatch — **FIXED** 2026-06-02
`add_submission()` wrote `"fields"`, `"files"`, `"complete": bool` -- the old schema. Readers expect `"required_fields"`, `"status"`. A record created by `add_submission` had `complete=True` but no `status`, so `compile_weekly_report` counted it as not complete. **Resolution:** `add_submission()` now writes the new schema — `customer`, `details.area_sqft`, `total_job_cost`, `required_fields` (service_agreement, enbridge_contract, check{number, amount}, hours[]), `notes`, `commission_deductions`, and `status` set from `check_complete()`.

### H1 — Silent Underpayment (Money Bug)
When `total_job_cost` is missing, silently falls back to discounted check amount. This systematically underpays commissions on every discounted job. Should fail loudly instead. **Action:** Remove the fallback; raise ValueError or at minimum log a prominent warning.

### H2 — Cents Dropped in Regex
`r"Total job cost:\s*\$?([\d,]+)"` stops at decimal point. "$5,000.50" parses as 5000.00. **Action:** Use `([\d,]+(?:\.\d{1,2})?)`.

### H3 — Float Arithmetic
All money is plain float -- accumulation drift is real. `:,.2f` hides it in email but stored totals are raw floats. **Action:** Use `decimal.Decimal` or at least `round(x, 2)` at each step.

## Architectural Suggestions (from Opus)

1. One schema, validated at the boundary (dataclass/pydantic)
2. Attach files by reference in submission record, not by scanning directories
3. Money as Decimal end-to-end
4. Separate "compute" from "deliver" -- record send status back in tracker
5. Fail loud on money-affecting ambiguity rather than falling back silently

## Top 3 to fix before next send

1. C3 (schema mismatch poisoning live data)
2. H1 (silent underpayment)
3. H2 (cents dropped in regex -- actual money error)
