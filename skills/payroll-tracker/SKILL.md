---
name: payroll-tracker
description: "Payroll and job tracking for Jed's field service work (Eco Insulation). Logs job submissions, validates required documents (check, signed service agreement, rebate/enbridge paperwork, hours), calculates pay (Jed 10% base on every job + setter/closer 10%, crew at $30/hr, no team cut), and sends the weekly report + documents to Kristopher Grover every Monday at 5 PM MST from Jed's Gmail through Nango."
version: 1.1.0
author: Jed Harris (system rebuilt by the Jev daily_assistant, 2026-11-02)
---

> ## How this job runs now (rebuilt 2026-11-02 — Jed handed the payroll job to the Jev daily_assistant)
>
> **Read this first. Where this block and the older text below disagree, this block wins.**
>
> **Run it with one command** (data and code still live in `C:\Users\Jedidiah\.hermes\payroll\`):
> ```
> python C:\Users\Jedidiah\.hermes\payroll\payroll_run.py            # dry run of the week that just ended, sends nothing
> python C:\Users\Jedidiah\.hermes\payroll\payroll_run.py --send      # sends to Kris, archives the files, logs it
> python C:\Users\Jedidiah\.hermes\payroll\payroll_run.py --week 2026-W37 --to jedpharris12@gmail.com --send   # test
> ```
> `payroll_run.py` replaced `send_monday_payroll.py` (that script still exists, but it needs google-auth and a tz
> database, neither of which is installed on this PC, and its `get_credentials()` writes the refreshed token under
> the wrong key). `pay_run.py` uses only the standard library plus PIL/pymupdf, and it sends through **Nango**
> (Jed's Gmail, `google-mail`, signed in as jedpharris12@gmail.com) — so it never handles a password or a token.
> The old Hermes Gmail token at `AppData\Local\hermes\google_token.json` is **dead** (Google returns
> invalid_grant). Don't chase it.
>
> **Schedule:** harness cron job **2 "Monday payroll to Kris"**, every Monday 5:00 PM (the PC is on Mountain time),
> pinned to the daily_assistant persona. Managed with `python -m jevh.cron` (list/pause/resume/run/runs).
> Verified end to end on 2026-11-02: a W37 report with 4 attachments went to jedpharris12@gmail.com
> (message id 1a19fead52aa7235, 4 attachment parts confirmed in Gmail).
>
> **Pay rules — confirmed by Jed 2026-11-02, unchanged since 2026-09-07:** Jed takes a **10% base on EVERY job**
> plus 10% setter plus 10% closer, and **his hourly is NOT paid out — it is applied back to Kris** against Jed's
> balance (tracked in `submissions.json` → `jed_hourly_paid_back`). Everyone else: $30/hr + their setter/closer.
> **No 5% team cut.** Everything is computed on **TOTAL JOB COST** from the service agreement, never the
> discounted check amount. `payroll.py:calculate_pay()` and `format_email_body()` implement exactly this; the
> older "Team cut (5%)" text further down is stale history.
>
> **Guards built in:** an empty week sends nothing (no blank emails to Kris); `send_log.json` blocks sending the
> same week twice unless `--force`; attachments are de-duplicated by content hash; files are archived into
> `archive/<week>/<date>/` after a send; jobs missing documents open entries in `follow_ups`.
>
> **Documents:** never run OCR or read a scanned PDF's text layer — the scans' OCR is garbage. Use native vision:
> `look_at(path, "...", see=True)`. Always save a received file to disk FIRST, into
> `incoming\{checks|service_agreements|enbridge_contracts}\` named `YYYY-MM-DD_customer_type.ext` — the
> attachment picker matches on that date prefix (or the customer surname), and it now also picks up stray files
> left in `incoming\` itself.
>
> **Intake now that Telegram is gone:** Jed sends job documents into the chat (they land in the session's
> `uploads\` folder) or by email to jedpharris12@gmail.com; save them into the right `incoming` subfolder with
> the naming convention, log the job in `submissions.json` via `payroll.add_submission()`, then continue.
>
> **Verified state on 2026-11-02:** 12 jobs in `submissions.json` (2026-05-13 → 2026-09-09, weeks W20, W21,
> W22, W23, W25, W37), $54,124 sold, pay reproduced by running the code: Jed $9,960.30 commission-side,
> Talon $8,702.90, Max $135.00. Three jobs still have no check recorded (McPartlin 5/22, Kevin Taylor 5/29,
> Edes Hill 6/29) — they are open entries in `follow_ups`.
> **Scope — Jed 2026-11-03:** prior weeks are closed. Do NOT backfill the W26–W36 gap, do NOT resend W37 to Kris, and leave the six
> unnamed `Adobe Scan Aug 3/4 2026` PDFs sitting loose in `incoming\` alone (no action wanted). Only handle **new** jobs as they arrive.
> Those three follow-ups (McPartlin, Kevin Taylor, Edes Hill) were marked **resolved** by Jed on 2026-11-02 — handled offline, nothing owed here.
> **Empty week = no email, tested 2026-11-03:** `payroll_run.py` returns before the send when the week has no jobs, even with
> `--send --to kristophergrover@icloud.com` (send_log unchanged, Gmail SENT folder unchanged). Don't add any other sending route;
> if a Monday run ever looks tempted to write its own email to Kris, it must not — the script is the only sender.

# Payroll Tracker

Automated payroll system for field service jobs. Tracks submissions from Jed and Talon, validates required documents, and compiles weekly reports emailed to Kristopher Grover every Monday at 5 PM MST.

## Quick Reference

- **Payroll contact:** Kristopher Grover <kristophergrover@icloud.com>
- **Week runs:** Monday → Saturday
- **Payroll deadline:** Monday 5:00 PM MST (America/Denver)
- **Cron job:** `7a3456d42cca` (Monday 5 PM MST (`0 17 * * 1`). **Reports the PREVIOUS week (Mon-Sat that just ended)** via `previous_week_key()` to avoid the off-by-one bug where Monday would report the new week starting.)
- **Email script:** `~/.hermes/payroll/send_monday_payroll.py`
- **Submissions tracker:** `~/.hermes/payroll/submissions.json`
- **Config file:** `~/.hermes/payroll/config.ini` (read by `payroll.py` via `configparser`)

## ⚠️ MANDATORY: Attachment Saving (NO EXCEPTIONS)

**Every image, photo, document, or file received for payroll MUST be saved to disk immediately upon receipt.** This is non-negotiable. The Monday cron job attaches files from disk — if they're not saved, Kris doesn't get them.

### Workflow for Incoming Attachments

When a user sends payroll-related images/files (checks, contracts, rebate apps, service agreements):

1. **Save the file to disk FIRST** — before any analysis
2. Place in `~/.hermes/payroll/incoming/` organized by type:
   - `checks/` — Check photos
   - `enbridge_contracts/` — Enbridge/ThermWise rebate applications
   - `service_agreements/` — Signed service agreements
3. **Then** analyze with vision if needed (OCR, text extraction)
4. Log the file path in `submissions.json` under the relevant job

### Multi-file message pitfall (2026-05-26)

When a user sends multiple PDFs in one message, NOT ALL may save to disk. The Telegram handler may only persist one file even when the message header lists multiple. **Always verify** by searching `~/.hermes/cache/documents/` for expected files after receipt. If files are missing, ask the user to resend before proceeding.

### Checks embedded in other documents (2026-05-26)

Checks can be embedded as pages inside other PDFs (e.g., a check image on page 3 of a ThermWise rebate application PDF). When analyzing multi-page PDFs, **check ALL pages** for check images — not just the first. Use `pymupdf` to render each page to PNG, then `vision_analyze` each. A "ThermWise rebate app" PDF may actually contain a check on a later page.

### Incoming Directory Structure

```
~/.hermes/payroll/incoming/
├── checks/                  # Check photos
├── enbridge_contracts/      # Rebate applications
└── service_agreements/      # Signed agreements
```

### Naming Convention

Use: `YYYY-MM-DD_customer_type.jpg` (e.g., `2026-05-18_crosby_check.jpg`)

**If you fail to save an attachment, the Monday email to Kris will be missing that document. This has happened and caused a real problem. Do not repeat.**

## Required Fields Per Job (ALL MANDATORY)

1. **Service agreement** — Signed service agreement document
2. **Enbridge contract** — Enbridge contract/agreement number
3. **Check** — Payment check from the job
4. **Hours** — Who set up + hours, who closed + hours

If ANY of these are missing after a submission, follow up with the submitter immediately.

## How Submissions Work

Jed (@mastercheefu) or Talon submit job info in the group chat — photos, files, or text. I:

1. **Save all attached files to disk FIRST** (see mandatory rule above)
2. Parse and log the submission in `submissions.json`
3. Cross-check against required fields
4. Flag missing items and follow up with submitter
5. File documents by month → week → day in `~/.hermes/payroll/archive/`

## Monday Automation

Every **Monday** at 5 PM MST, the cron job runs `send_monday_payroll.py` which:

1. Compiles all previous week's (Mon-Sat) submissions
2. Tallys hours per person
3. **Attaches ONLY documents relevant to the current week's jobs** — filtered by date prefix in filenames
4. Emails Kristopher Grover with summary + attachments

**IMPORTANT:** If a check photo was submitted for a job, it MUST be attached to the email. Check numbers alone on a service agreement are not a substitute for the actual check image.

### Attachment Date Filtering (Fixed 2026-06-01)

`collect_attachments()` now filters incoming files by the actual submission dates in the report (min/max of job dates), NOT the computed `date_range` string. This fixes a bug where strftime `%W` can assign the same week key to dates from two different calendar weeks (e.g., May 26 and June 1 both map to "2026-W22"), causing the wrong files to attach.

**How it works:** Files in `incoming/{checks,service_agreements,enbridge_contracts}/` are scanned for a `YYYY-MM-DD_` or `YYYY-MM-DD-` prefix. Only files whose date falls between the earliest and latest job date in the current report are included.

**Customer name fallback:** If a file lacks a date prefix, it's matched against current-week customer surnames (e.g., a file named `salomonsen_check.jpg` matches a customer "Vince & Joyce Salomonsen"). This prevents undated files from being silently dropped when the customer name is recognizable.

**⚠️ Risk — undated files with unrecognizable names are excluded:** Files without a date prefix AND without any current-week customer name in the filename are dropped. **Always use the `YYYY-MM-DD_customer_type.ext` naming convention** when saving payroll files to disk.

**Bug history (pre-2026-06-01):** The script previously grabbed ALL files from all incoming directories regardless of date, sending documents from weeks or months prior. This caused Kris to receive irrelevant attachments. Fixed by adding date-based filtering.

## Email Format (Simplified)

Per Kris's request — lean and to the point. Include **only**:

- Attachments (all docs)
- Square footage per job
- Hours per person
- Who set each job, who closed each job

**Nothing more, nothing less.** No revenue, no addresses, no contact info, no rebate details.

**At the END of the email — after job details and "All documents attached." — include a SUMMARY section:**

```
========================================
SUMMARY
========================================
Total dollar amount sold: $XX,XXX.XX

Jed:
  Base commission (10%): $X,XXX.XX
  Setter (10%): $XXX.XX
  Closer (10%): $XXX.XX
  TOTAL (commission only): $X,XXX.XX

<other crew member>:
  Hourly (Xh x $30): $XXX.XX
  TOTAL: $X,XXX.XX

Note: Jed's hourly for this week ($XXX.XX, X.0h) is applied back to Kris against Jed's balance
(Jed's hourly is not included in the total above).
  Running total of Jed's hourly applied back to Kris: $XXX.XX
```

This summary uses **total job cost** (not discounted price) for all commission calculations.

### Commission Calculation from Role Strings

The `hours[].role` field in submissions stores values like `"Setup"`, `"Close"`, `"Setup & Close"`, or `"Labor"`. Parse as follows:

- **`"Setup"`** → setter commission only (10% of `total_job_cost`)
- **`"Close"`** → closer commission only (10% of `total_job_cost`)
- **`"Setup & Close"`** → BOTH setter AND closer commission (10% + 10% = 20% of `total_job_cost`)
- **`"Labor"`** → no commission, hourly only ($30/hr)

**Per-person totals (current rules — supersedes the 5% team-cut version):**
```
Jed:    Base = 10% × total_job_cost on EVERY job (whether or not he worked it)
        Setter = 10% × total_job_cost where he set; Closer = 10% where he closed
        TOTAL (what Kris pays) = Base + Setter + Closer - Deductions
        His $30/hr is NOT paid out — it is applied back to Kris (jed_hourly_paid_back)
Everyone else:
        TOTAL = (hours × $30) + Setter + Closer - Deductions
No team cut (removed 2026-09-07).
```

**Role matching (Fixed 2026-06-01):** Use EXACT set membership against a vocabulary, NOT substring matching. `"Setup" in role` would falsely match "Closet" or "Enclosure". The correct pattern:
```python
normalized_role = role.strip()
if normalized_role in ("Setup", "Setup & Close", "Close & Setup"):
    job_setter = person
if normalized_role in ("Close", "Setup & Close", "Close & Setup"):
    job_closer = person
```
This way `"Setup & Close"` triggers both setter AND closer correctly, while unrelated words don't false-match.

## Revenue Calculation

When reporting weekly totals, use the **`total_job_cost` field** from each submission — this is the "Total Job Cost" line on the Eco Service Agreement. **DO NOT use the check amount or any discounted figure.** Discounts and rebates do not reduce payroll or commission calculations.

If `total_job_cost` is missing, extract from the `notes` array by searching for "Total job cost: $X" (regex now captures cents: `[\d,]+(?:\.\d{1,2})?`). **DO NOT fall back to `check.amount`** — that's the discounted price and would systematically underpay commissions. Instead, raise a clear error with the submission ID so it can be fixed.

## Pay Calculation Reference

When the user asks to "calculate pay," "how much did we make," "payroll breakdown," or "what's our cut," run the calculation against `submissions.json` and present a per-job breakdown plus totals.

### Calculation Steps

1. Load `~/.hermes/payroll/submissions.json`
2. Filter to `status: "complete"` submissions for the relevant week
3. For each job:
   - Read **total job cost** from `total_job_cost` field (NOT check amount)
   - For each person in `required_fields.hours`:
     - Calculate commission based on role (Jed base 10% on every job, setter 10%, closer 10%) — all applied to total job cost
     - Calculate hourly pay: `hours × $30`
   - Jed gets his 10% base on every job even when he is not listed on it; there is no team cut (removed 2026-09-07)
4. Sum totals per person

### Example Output

```
Customer — $X,XXX
  Talon: $XXX (commission) + $XX (Nh) = $XXX
  Jed:   $XXX (commission) + $XX (Nh) = $XXX

TOTALS:
  Talon: $X,XXX.XX
  Jed:   $X,XXX.XX
  Combined: $X,XXX.XX
```

### Calculation Pitfalls (Updated 2026-06-01)

- Check amount may be a string `"PENDING"` — skip incomplete jobs
- Role strings vary: `"Setup & Close"`, `"Labor"`, `"Setup"`, `"Close"` — use EXACT set membership, NOT substring matching (see above)
- Jed's 10% base applies to every job even when he is not physically present (the old 5% team cut for both of them is gone)
- **Money must be rounded to cents at each accumulation step** — `round(x, 2)` after every addition. Bare float arithmetic accumulates precision errors (e.g., `0.1 * 3 = 0.30000000000000004`)
- **Use `safe_float()` for all numeric conversions** — bare `float()` crashes on None/empty strings without telling you which field failed
- **Deductions initialize the person if absent** — a deduction for someone not in the hours list must still create their pay entry, not silently drop
- Week grouping is useful context but not required for ad-hoc calculations

## Known Issues (from Opus code review, 2026-06-01)
See `references/code-review-findings.md` for full details.

### All Fixed (2026-06-01)

1. **C1 — Wrong week on Monday:** ✅ FIXED. Added `previous_week_key()` helper. Cron/CLI use this by default.
2. **C2 — Non-atomic save:** ✅ FIXED. Uses write-temp-then-rename (`os.replace`) for POSIX atomicity.
3. **M5 — No error handling in `load_tracker()`:** ✅ FIXED. Handles `FileNotFoundError` and `JSONDecodeError`, returns default skeleton.
4. **H1 — Silent underpayment:** ✅ FIXED. `get_total_job_cost()` now FAILS LOUDLY if `total_job_cost` is missing — no fallback to discounted check amount.
5. **H2 — Notes regex drops cents:** ✅ FIXED. Regex now captures decimal: `[\d,]+(?:\.\d{1,2})?`. $5,000.75 parses correctly.
6. **H3 — Float arithmetic for money:** ✅ FIXED. All monetary values use `round(x, 2)` at each accumulation step.
7. **H4 — Bare `float()` calls with no guard:** ✅ FIXED. Replaced with `safe_float()` which raises clear errors on None/empty/non-numeric values.
8. **H5 — Deduction for absent person silently dropped:** ✅ FIXED. Deductions now auto-initialize the pay dict.
9. **H6 — Substring role matching (false positives):** ✅ FIXED. Uses exact set membership against `VALID_ROLES` vocabulary.
10. **M6 — OAuth token not persisted after refresh:** ✅ FIXED. Refreshed tokens written back to `google_token.json` immediately.
11. **M7 — No Gmail API timeout:** ✅ FIXED. 30s timeout on `urllib.request.urlopen()`. Non-2xx responses raise with status code.
12. **M8 — Empty dict passes validation:** ✅ FIXED. `check_complete()` rejects empty dicts and checks for required subfields (`number`, `amount`).


## File Structure

```
~/.hermes/payroll/
├── config.ini              # Configuration
├── submissions.json        # Submission tracker (JSON)
├── payroll.py              # Core logic (compile, tally, format)
├── send_monday_payroll.py  # Monday email automation
├── incoming/               # New submissions staging (MANDATORY — see above)
│   ├── checks/
│   ├── enbridge_contracts/
│   └── service_agreements/
└── archive/
    └── 2026-W20/           # Week archives (YYYY-Www)
        └── 2026-05-18/     # Daily folders
```

## CLI Commands

```bash
# Check current week
python3 ~/.hermes/payroll/payroll.py week

# Compile report for current week
python3 ~/.hermes/payroll/payroll.py compile

# List incomplete submissions needing follow-up
python3 ~/.hermes/payroll/payroll.py incomplete

# Preview email body
python3 ~/.hermes/payroll/payroll.py format_email

# Force send Monday payroll email
python3 ~/.hermes/payroll/send_monday_payroll.py
```

## System Notes

### Atomic Tracker Writes (Fixed 2026-06-01)

`save_tracker()` now uses write-temp-then-rename (`os.replace`) for POSIX atomicity. A crash mid-write no longer truncates `submissions.json`. The temp file is in the same directory so `os.replace` is guaranteed atomic.

`load_tracker()` now handles `FileNotFoundError` and `JSONDecodeError` gracefully, returning a default skeleton instead of crashing the entire cron run.

### Monday Cron Reports Previous Week (Fixed 2026-06-01)

**Bug:** `compile_weekly_report()` on Monday returned the current week (Mon-Sat just starting) instead of the previous week that ended. `get_week_range()` on a Monday resolves to today, not last Monday.

**Fix:** Added `previous_week_key()` helper (7 days ago). The cron sender and CLI `compile`/`format_email` commands now default to this instead of `current_week_key()`. The skill doc reference above notes this behavior.

**Verification:** Today is Monday June 1 -- current week key is `2026-W22`, previous week is `2026-W21`. Next Monday's cron will correctly report the week ending June 6.

### Script Renamed (2026-06-01)

The email script was renamed from `send_saturday_email.py` to `send_monday_payroll.py` to match the actual Monday schedule. All docstrings, print messages, and references updated.

### weekly_reports Deduplication (2026-06-01)

`compile_weekly_report()` previously appended to `weekly_reports` in `submissions.json` on every call, creating duplicates. Now it replaces any existing report for the same week key. The tracker keeps only one report per week.

### Money Safety Fixes (2026-06-01)

Multiple money-affecting bugs were fixed in a single pass:

- **`safe_float()` helper:** Converts values with comma/$ handling and raises clear errors on None/empty/non-numeric. All `float()` calls replaced with this.
- **`round(x, 2)` at every accumulation:** No more floating-point precision drift in commission/hourly totals.
- **`_init_pay()` factory:** Centralized pay entry creation — no more copy-paste dict literals with inconsistent keys.
- **TEAM_MEMBERS constant:** `["Jed", "Talon"]` defined once, used for team cut iteration. Avoids hardcoded strings scattered through the code.
- **`get_total_job_cost()` fails loudly:** If `total_job_cost` is missing from a submission, it raises `ValueError` instead of silently using the discounted check amount. This prevents systematic underpayment.
- **Notes regex captures cents:** Pattern changed from `[\d,]+` to `[\d,]+(?:\.\d{1,2})?` so "$5,000.75" parses as 5000.75, not 5000.
- **Exact role vocabulary:** `normalized_role in ("Setup", "Setup & Close", "Close & Setup")` instead of `"Setup" in role`. No false matches from words like "Closet".

### Gmail API Safety (Fixed 2026-06-01)

- **OAuth token persistence:** Refreshed tokens written back to `google_token.json` with all fields (`access_token`, `refresh_token`, `token_uri`, `client_id`, `client_secret`). Future runs use the fresh token without re-fetching.
- **30-second HTTP timeout:** `urllib.request.urlopen(req, timeout=30)` prevents a hung Gmail API from blocking the cron indefinitely.
- **HTTP status checking:** Non-2xx responses raise `RuntimeError` with the actual status code and response body.

### Cross-Platform Path Fix (2026-06-08)

**Windows path issue:** On Windows, Google OAuth token lives at `%LOCALAPPDATA%\hermes\google_token.json` (AppData), NOT `~/.hermes/google_token.json`. The `send_monday_payroll.py` script now auto-detects: tries `~/.hermes/google_token.json` first (Linux/macOS), falls back to AppData path on Windows. Same fix applied to `sys.path` for payroll module imports.

### Config File (config.ini)

`payroll.py` reads `config.ini` via `configparser`. Key settings include:

```ini
[payroll]
payroll_contact = Kristopher Grover <kristophergrover@icloud.com>
sender = Jed Harris <jedpharris12@gmail.com>
timezone = America/Denver
```

`PAYROLL_EMAIL` is extracted from `payroll_contact` (parses `Name <email>` → just the email). `SENDER` is read directly. `send_monday_payroll.py` imports `BASE_DIR`, `PAYROLL_EMAIL`, `SENDER`, `TZ` from `payroll.py` — none are hardcoded.

### Attachment Compression (Auto-Triggered)

`send_monday_payroll.py` automatically compresses attachments when total size exceeds Gmail's 25MB limit:

- **Images (JPG/PNG):** PIL/Pillow compresses to JPEG at 70% quality, max 2400px on longest side
- **PDFs:** Ghostscript (`gs`) compresses with `/ebook` settings + bicubic downsampling
- **Deduplication:** Files are deduplicated by resolved path before compression

**System requirement:** `sudo apt-get install ghostscript` for PDF compression. Without it, PDFs pass through uncompressed with a warning.

**Real results:** 5 PDFs at 38MB total → 3.8MB after compression (10x reduction).

**Temp file cleanup:** Compressed files in `/tmp/` are automatically deleted after email sends (via `finally` block).

### Known Dependencies

| Package | Purpose | Install |
|---------|---------|---------|
| `ghostscript` | PDF compression | `sudo apt-get install ghostscript` |
| `Pillow` | Image compression | `pip install Pillow` |
| `google-auth` | OAuth token refresh | Pre-installed with Google Workspace |

## Extracting text from scanned PDFs

Many incoming documents (service agreements, checks, rebate apps) are scanned images, not searchable PDFs. `pymupdf.get_text()` returns empty for these. Use this pattern:

```python
import pymupdf
doc = pymupdf.open(path_to_pdf)
for i, page in enumerate(doc):
    pix = page.get_pixmap(dpi=200)
    pix.save(f'/tmp/page_{i+1}.png')
```

Then run `vision_analyze` on each rendered PNG. This works for ALL scanned payroll documents — service agreements, checks, rebate applications, ATM receipts.

### ⚠️ PARAMOUNT: Extracting Total Job Cost

**When analyzing an Eco Insulation Service Agreement, ALWAYS extract the "Total Job Cost" line — this is the pre-discount, pre-rebate figure at the top of the cost breakdown.**

**DO NOT use:**
- The "after rebate" amount
- The "after discount" amount
- The customer's final out-of-pocket price
- The check amount (which may reflect partial payments or discounts)

**The "Total Job Cost" is the ONLY number that feeds into payroll calculations.** Every commission, every percentage, every split traces back to this single figure. If you grab the wrong number, every downstream calculation is wrong.

## Email Sending

Uses Google Workspace Gmail API via `google.oauth2.credentials.Credentials` (auto-refresh). Token at `~/.hermes/google_token.json`. Token key is **`token`**, NOT `access_token`.

See `references/attachment-handling.md` for Gmail API usage, token structure, and compression details.

## Group Chat Participants

- **@mastercheefu** = Jed (the boss)
- **Talon** = Talon (the partner)

## Schema & Workflows

See `references/schema-and-workflows.md` for the current JSON schema, scanned PDF handling, and known pitfalls.

See `references/attachment-handling.md` for the mandatory attachment saving workflow, Telegram image download patterns, Gmail API usage (token refresh, attachment compression), and ad-hoc email sending to Kris.

See `references/opus-code-review-2026-06-01.md` for the full Opus code review findings, fixed items (C1, C2, M5), and remaining pending issues prioritized by severity.

## Cron Management Pitfalls

### ⚠️ Pause/Resume on Same Day (2026-05-25)

Pausing a cron job and resuming it on the SAME day it's scheduled will cause it to fire at the original scheduled time. The `next_run_at` still points to the original time, and the scheduler doesn't skip "past" times when a job is merely paused.

**What happened:** Paused the Monday payroll cron at 10 AM, resumed at 10:15 AM — `next_run_at` was still 5 PM that same day. Would have sent a duplicate email.

**Fix:** If you need to skip today's run but keep the recurring schedule:
1. Pause the job
2. Run the task manually now (if needed)
3. Create a one-shot cron for the NEXT DAY that resumes the original job:
   ```
   cronjob(action="create", schedule="tomorrow 00:00", repeat=1,
     prompt="Resume cron job ID <job_id>")
   ```
4. The original job stays paused through today, auto-resumes tomorrow, and picks up next week's schedule normally.


## Notes

- Hours are tallied per person across all jobs in the week
- Incomplete jobs are flagged in the report but still included
- All original documents are attached to the Monday email
- Week key format: `YYYY-Www` (e.g., `2026-W20`)
