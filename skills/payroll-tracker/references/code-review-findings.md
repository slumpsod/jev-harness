# Code Review Findings (Opus, 2026-06-01)

Claude Code (Opus) performed a comprehensive code review. Findings are organized by severity.

## Status Table

| ID | Severity | Description | Status |
|----|----------|-------------|--------|
| C1 | Critical | Monday cron reports wrong week | **FIXED** 2026-06-01 |
| C2 | Critical | Non-atomic save → data loss risk | **FIXED** 2026-06-01 |
| C3 | Critical | Schema mismatch: add_submission writes dead schema | **FIXED** 2026-06-02 |
| H1 | High | Silent fallback to discounted check amount | **FIXED** 2026-06-01 |
| H2 | High | Notes regex drops cents | **FIXED** 2026-06-01 |
| H3 | High | Float arithmetic for money | **FIXED** 2026-06-01 |
| H4 | High | float() crashes on bad input | **FIXED** 2026-06-01 |
| H5 | High | Deduction for absent person dropped | **FIXED** 2026-06-01 |
| H6 | High | Hardcoded names / substring role matching | **FIXED** 2026-06-01 |
| H7 | High | %W week keys break at year boundaries | **FIXED** 2026-06-02 |
| H8 | High | get_week_range doesn't zero microseconds | **FIXED** 2026-06-02 |
| H9 | High | Customer-stem fallback leaks cross-week attachments | **FIXED** 2026-06-02 |
| H10 | High | Archive vs incoming → duplicate attachments | **FIXED** 2026-06-02 |
| M1 | Medium | Compression never guarantees under 25MB | **FIXED** 2026-06-02 |
| M2 | Medium | Missing attachment files silently dropped | **FIXED** 2026-06-02 |
| M3 | Medium | Temp-file leak on image-compression failure | **FIXED** 2026-06-02 |
| M4 | Medium | Over-broad exception swallowing | **FIXED** 2026-06-02 |
| M5 | Medium | load_tracker crashes on missing/corrupt file | **FIXED** 2026-06-01 |
| M6 | Medium | OAuth token not persisted after refresh | **FIXED** 2026-06-01 |
| M7 | Medium | No Gmail API timeout | **FIXED** 2026-06-01 |
| M8 | Medium | Empty dict passes completeness validation | **FIXED** 2026-06-01 |

---

## Critical

### C1. Monday 5 PM run reports the WRONG week (off-by-one)
`get_week_range()` on Monday returns that Monday through the NEW Saturday -- so the cron reports the current week (barely started) instead of the previous week that just ended. Only Sunday is special-cased to roll back.

**Fix:** Compile the previous week explicitly:
```python
target_week = week_key(now - timedelta(days=2))  # Mon 5PM -> previous Mon-Sat
report = compile_weekly_report(target_week)
```

### C2. Non-atomic save → total data loss risk
`save_tracker()` opens in `"w"` mode, which truncates immediately. A crash mid-write corrupts the entire submissions.json.

**Fix:** Write-temp-then-rename (POSIX atomic):
```python
import os, tempfile
def save_tracker(data):
    fd, tmp = tempfile.mkstemp(dir=TRACKER_PATH.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, TRACKER_PATH)
    except Exception:
        os.unlink(tmp); raise
```

### C3. Schema mismatch: `add_submission` writes old schema
`add_submission()` writes `fields`/`files`/`complete` (old schema). Readers expect `required_fields`/`status` (new schema). Records from `add_submission` are silently counted as incomplete.

**Fix:** Either update `add_submission` to write the new schema, or delete it if it's dead code.

---

## High — Payroll Calculation Correctness

### H1. Silent fallback to discounted check amount underpays commissions
When `total_job_cost` is missing, `get_total_job_cost()` falls back to the check amount (the discounted price). This systematically underpays commissions.

**Fix:** Fail loudly -- `raise ValueError` or log a prominent warning.

### H2. Notes regex drops cents
`r"Total job cost:\s*\$?([\d,]+)"` stops at the decimal point. "$5,000.50" → `5000.00`, dropping cents.

**Fix:** `r"Total job cost:\s*\$?([\d,]+(?:\.\d{1,2})?)"`

### H3. Float arithmetic for money
Plain `float` for commissions accumulates drift. Use `decimal.Decimal` or at least `round(x, 2)`.

### H4. `float()` calls with no guard crash the whole run
`hours = "6h"` or `total_job_cost = None` → `ValueError`/`TypeError`. Wrap with validation naming the offending submission.

### H5. Deduction for absent person silently dropped
If `person` not in `pay`, the deduction vanishes. Initialize the entry instead of skipping.

### H6. Hardcoded "Jed"/"Talon" and substring role matching
- Team cut keys on literal strings. Name variations create duplicate unmerged entries.
- `format_email_body` only prints `["Jed", "Talon"]` -- third workers' pay is computed but never shown.
- `if "Close" in role` matches "Closet". Match against explicit role vocabulary.

---

## High — Date Filtering & Week Keys

### H7. `%W` week keys break at year boundaries
`%W` numbers weeks before first Monday as `00`, and `%Y`+`%W` disagree with ISO weeks across New Year.

**Fix:** `mon.strftime("%G-W%V")` and `datetime.fromisocalendar(year, week, 1)`.

### H8. Microseconds not zeroed in `get_week_range`
`monday` keeps `now`'s microseconds, so range bounds are `00:00:00.523847`. Add `microsecond=0`.

### H9. Customer-stem fallback leaks cross-week attachments
Undated files matched by surname substring have NO date bound. `salomonsen_2024_old.pdf` from a prior job attaches to this week's email.

### H10. Archive vs incoming → duplicate attachments
`collect_attachments` pulls from both `archive/<week>/` (no date filter) AND `incoming/*`. Same document added twice. Dedup by resolved path, not content, so both copies are emailed.

---

## Medium — Attachment Handling

### M1. Compression never guarantees under 25MB limit — **FIXED** 2026-06-02
If images compress but total still exceeds limit (or large .docx files dominate), no warning fired and Gmail rejected silently. **Resolution:** `prepare_attachments()` now re-checks the post-compression total; if still over the limit it prints an explicit ERROR with the overage and the top 3 largest contributing files (sorted by size).

### M2. Missing attachment files silently dropped — **FIXED** 2026-06-02
`if path.exists():` quietly skipped missing files. **Resolution:** `send_email()` now prints `SKIPPED missing attachment: <filename>` for every file that doesn't exist on disk.

### M3. Temp-file leak on image-compression failure — **FIXED** 2026-06-02
When `compress_image` returned the original path, the empty temp file was leaked and never deleted. **Resolution:** `prepare_attachments()` now unlinks the unused temp file whenever compression returns the original input path.

### M4. Over-broad exception swallowing — **FIXED** 2026-06-02
`except (..., Exception): pass` hid real failures. **Resolution:** `compress_pdf()` now catches `TimeoutExpired`, `FileNotFoundError`, and `SubprocessError`/`OSError` separately, logging the actual error with the offending file name instead of passing silently.

---

## Medium — Error Handling & Robustness

### M5. `load_tracker()` crashes on missing/corrupt file
No `FileNotFoundError` or `JSONDecodeError` handling. Provide default skeleton.

### M6. OAuth: no token persistence after refresh
Refreshed credentials are never written back to disk. Should persist with `TOKEN_PATH.write_text(creds.to_json())`. Also should check `creds.valid` not just `creds.expired`.

### M7. No Gmail API timeout
`urllib.request.urlopen(req)` can hang forever. Add timeout and log the actual Gmail error body.

### M8. Empty dict passes completeness validation
`check` present as `{}` satisfies `"check" in fields`. Validate structure, not mere presence.

---

## Quality / Maintainability

- Hardcoded paths in `send_monday_payroll.py` diverge from `config.ini` constants
- `config.ini` is stale (describes old schema)
- No logging (everything is `print`)
- No tests
- f-strings with no placeholders

---

## Architectural Suggestions

1. One schema, validated at the boundary (dataclass/pydantic)
2. Attach files by reference, not by scanning directories
3. Money as `Decimal` end-to-end
4. Separate "compute" from "deliver" -- record send status in tracker
5. Fail loud on money-affecting ambiguity
