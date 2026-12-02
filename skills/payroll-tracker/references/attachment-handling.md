# Attachment Handling — Mandatory Workflow

## The Rule (Non-Negotiable)

**Every image, photo, document, or file received for payroll MUST be saved to disk immediately.** Analyze with vision AFTER saving, never before. The Monday cron attaches files from `~/.hermes/payroll/incoming/` — if they're not on disk, Kris doesn't get them.

## Telegram Image Download Workflow

When a user sends images in Telegram (check photos, contracts, rebate apps):

### Step 1: Identify the Image

Telegram messages with images appear as media attachments. The image path is provided in the message context or can be extracted from the message.

### Step 2: Save to Disk Immediately

```python
import shutil
from pathlib import Path

# Determine type and destination
type_map = {
    "check": "checks",
    "contract": "service_agreements",
    "rebate": "enbridge_contracts",
    "application": "enbridge_contracts",
    "checklist": "enbridge_contracts",
}

dest_dir = Path(f"~/.hermes/payroll/incoming/{dest_type}")
dest_dir.mkdir(parents=True, exist_ok=True)

# Save with descriptive name
dest_path = dest_dir / f"{date}_{customer}_{filetype}.jpg"
shutil.copy2(source_path, dest_path)
```

### Step 3: Log the File Path

Record the saved path in `submissions.json`:

```json
{
  "documents": [
    {"type": "check", "path": "~/.hermes/payroll/incoming/checks/2026-05-18_crosby_check.jpg"},
    {"type": "rebate_application", "path": "~/.hermes/payroll/incoming/enbridge_contracts/2026-05-18_crosby_rebate.jpg"}
  ]
}
```

### Step 4: Analyze with Vision (AFTER Saving)

Only after the file is safely on disk, use `vision_analyze` to extract text/data.

## Sending Emails with Attachments (Ad-Hoc)

When sending payroll info to Kris outside the Saturday cron, use Gmail API directly.

**⚠️ ONE EMAIL ONLY:** Kris wants everything in a single email — report body + all attachments bundled together. Do NOT send a report email and then a separate follow-up with attachments. This was explicitly requested (2026-05-25). If attachments are large, compress them first rather than splitting across multiple emails.

### Gmail Token Structure

Token file at `~/.hermes/google_token.json`. Key is **`token`**, NOT `access_token`:

```python
with open('~/.hermes/google_token.json') as f:
    creds = json.load(f)
access_token = creds.get('token', creds.get('access_token', ''))
```

### Gmail OAuth (Auto-Refresh)

The `send_monday_payroll.py` script uses `google.oauth2.credentials.Credentials` which auto-refreshes tokens:

```python
from google.oauth2.credentials import Credentials
from google.auth.transport.requests import Request

creds = Credentials.from_authorized_user_file("~/.hermes/google_token.json")
if creds.expired:
    creds.refresh(Request())
```

Token file key is **`token`**, NOT `access_token`:
```python
with open('~/.hermes/google_token.json') as f:
    creds = json.load(f)
access_token = creds.get('token', creds.get('access_token', ''))
```

### Compressing Large Attachments

Gmail has a **25MB attachment limit**. The `send_monday_payroll.py` script now handles this automatically:

- **Images (JPG/PNG):** Compressed to JPEG at 70% quality, max 2400px on longest side
- **PDFs:** Compressed via Ghostscript (`gs`) with `/ebook` settings (requires `ghostscript` installed)
- **Deduplication:** Files are deduplicated by resolved path before compression

**System requirement:** `sudo apt-get install ghostscript` for PDF compression.

**Real example:** 5 PDFs totaling 38MB → 3.8MB after compression (10x reduction).

### Attaching Files via Gmail API

```python
from email.mime.multipart import MIMEMultipart
from email.mime.application import MIMEApplication
import base64

msg = MIMEMultipart()
msg['From'] = 'jedpharris12@gmail.com'
msg['To'] = 'kristophergrover@icloud.com'
msg['Subject'] = subject
msg.attach(MIMEText(body, 'plain'))

# Attach a file
with open('/path/to/file.zip', 'rb') as f:
    part = MIMEApplication(f.read(), Name='filename.zip')
    part['Content-Disposition'] = 'attachment; filename="filename.zip"'
    msg.attach(part)

raw = base64.urlsafe_b64encode(msg.as_bytes()).decode('utf-8')
# POST to https://gmail.googleapis.com/gmail/v1/users/me/messages/send
```

## Common Failure Modes

### ❌ Vision-Only Analysis (DO NOT DO THIS)

Analyzing an image with vision AI but NOT saving it to disk. The vision analysis extracts text, but the original file is lost. The Monday cron cannot attach what doesn't exist on disk.

**This happened in W21 (May 18-23, 2026) — all document images were analyzed via vision but never saved. User was notified and this was marked as a critical failure.**

### ❌ Saving to Wrong Directory

Files saved to `/tmp/` or `~/.hermes/cache/` instead of `~/.hermes/payroll/incoming/`. The cron only scans `incoming/` and `archive/`.

### ❌ Overwriting Existing Files

Always use unique filenames (date + customer + type) to avoid overwriting.

## Monday Cron Attachment Collection

The `send_monday_payroll.py` script collects attachments using **date-based filtering** to ensure only files relevant to the current week's jobs are attached:

1. `~/.hermes/payroll/archive/{week}/**` — Archived files for the week (no date filter — archive is already organized by week)
2. `~/.hermes/payroll/incoming/checks/**` — Filtered by job dates from the report
3. `~/.hermes/payroll/incoming/service_agreements/**` — Filtered by job dates from the report
4. `~/.hermes/payroll/incoming/enbridge_contracts/**` — Filtered by job dates from the report

**Date filtering works by:**
- Extracting actual submission dates from the report's `jobs[]` array (min/max dates)
- Matching filename prefixes against `YYYY-MM-DD_` or `YYYY-MM-DD-` patterns
- Including only files whose date falls within the job date range

**⚠️ Files without a recognizable date prefix are EXCLUDED.** If a file doesn't follow the `YYYY-MM-DD_customer_type.ext` naming convention, it will NOT be attached. Renamed or undated files from current jobs will be silently dropped.

**⚠️ Bug history (2026-05-25):** The script was previously ONLY scanning `incoming/checks/`. Service agreements and Enbridge contracts in `incoming/` were silently dropped. Fixed to iterate all three subdirectories.

**⚠️ Bug history (2026-06-01):** The script previously grabbed ALL files from `incoming/` regardless of date, causing old files from previous weeks to attach. Fixed with date-based filtering using actual submission dates from the report.

Supported formats: `.pdf`, `.jpg`, `.jpeg`, `.png`, `.doc`, `.docx`

## Verification Checklist

Before the Saturday cron runs, verify:
- [ ] All check photos saved to `incoming/checks/`
- [ ] All service agreements saved to `incoming/service_agreements/`
- [ ] All Enbridge/ThermWise docs saved to `incoming/enbridge_contracts/`
- [ ] File paths logged in `submissions.json`
- [ ] Files are readable and not corrupted
