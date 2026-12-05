# GST Recon

**GST Recon – Automated GST Reconciliation Using Robotic Process Automation** is a final-year project for reconciling purchase invoices with locally supplied GSTR-2B records. It automates file monitoring, extraction, validation, comparison, and reporting. Accountants review uncertain records and suggested pairs in the same workspace.

[Run locally](#run-locally) · [Try the demo](#demonstrate-the-complete-workflow) · [Run the tests](#testing) · [Download the project report](docs/GST%20Recon%20Project%20Report.docx)

## Problem and objectives

Manual comparisons across invoice PDFs, purchase registers, and GST statements take time and can miss duplicate records, differences in tax amounts, and documents missing from either source. GST Recon preserves the original invoice identifier, compares financial values with a configurable decimal tolerance, and produces a reviewable record of each decision. The dashboard measures execution time and benchmark accuracy and labels manual processing estimates separately.

GST and ITC figures in this application are reconciliation indicators. Legal ITC eligibility requires separate assessment.

## Stack and architecture

React, Vite, Tailwind CSS, Recharts, and Lucide power the interface. FastAPI handles authentication, imports, data access, and report generation. SQLAlchemy maps the SQLite database. Python's CSV reader validates column and row structure, NumPy calculates OCR confidence, OpenPyXL reads and writes Excel with defusedxml protecting import parsing, PyMuPDF extracts or renders PDF pages, and Tesseract reads scans. ReportLab generates printable PDFs. A Python worker polls configured folders and claims persistent database jobs.

```mermaid
flowchart LR
    UI["React workspace"] --> API["FastAPI"]
    API --> Auth["JWT sessions and role checks"]
    API --> Import["Extraction and validation"]
    API --> DB[("SQLite via SQLAlchemy")]
    Input["Local purchase and GSTR-2B folders"] --> Bot["Python automation worker"]
    Bot --> Import
    Bot --> Match["Decimal reconciliation engine"]
    Import --> DB
    Match --> DB
    DB --> Reports["PDF, Excel and CSV reports"]
    Reports --> UI
    Bot --> Archive["Completed, failed and report folders"]
```

### Use cases

```mermaid
flowchart LR
    Admin["Administrator"] --> Account["Manage workspace members and policy"]
    Admin --> Bot["Start, stop, schedule and retry automation"]
    Admin --> Audit["Inspect audit events and manage period data"]
    Admin --> Imports["Import and correct invoices and statements"]
    Accountant["Accountant"] --> Imports
    Admin --> Run["Run and review reconciliation"]
    Accountant --> Run
    Admin --> Reports["Export reports and view notifications"]
    Accountant --> Reports
```

## Run locally

Run the setup commands from the project root. Use Python 3.11 or later, Node.js 22 or later, and Tesseract with English language data for scanned documents. The application can process spreadsheets and searchable PDFs without Tesseract.

### Windows PowerShell

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Use the Windows installer linked from the [Tesseract installation documentation](https://tesseract-ocr.github.io/tessdoc/Installation.html). If the executable is outside your PATH or the default installation directory, set its path before starting the server.

```powershell
$env:TESSERACT_CMD = 'C:\Program Files\Tesseract-OCR\tesseract.exe'
```

### Linux

```bash
sudo apt-get install tesseract-ocr tesseract-ocr-eng
python3 -m venv .venv
.venv/bin/python -m pip install -r backend/requirements.txt
npm --prefix frontend ci
npm --prefix frontend run build
.venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

Open [GST Recon](http://127.0.0.1:8000). For frontend development, run `npm --prefix frontend run dev` in a second terminal and open [Vite](http://localhost:5173). Vite proxies API requests to port 8000. The production build uses the FastAPI origin for both the app and API. Restart FastAPI after the first frontend build so it can discover the generated assets.

### Docker

```bash
docker compose up --build
```

Open [GST Recon](http://127.0.0.1:8000). Compose uses a persistent `gst-data` volume and binds the web port to loopback. The container's automation folders are under `/app/data/automation`. To supply a local file to the bot in Docker, copy it into the purchase or GSTR-2B folder shown on the Automation page.

```bash
docker compose cp purchase.csv 'gst-recon:/app/data/automation/<company-id>/<YYYY-MM>/purchase/'
```

Replace `<company-id>` and `<YYYY-MM>` with the values from the Automation page.

### Environment configuration

| Variable | Purpose | Default |
| --- | --- | --- |
| `GST_DATA_DIR` | Private directory for SQLite and the local signing key | `data` |
| `GST_WATCH_DIR` | Base directory for company automation folders | `<data>/automation` |
| `GST_JWT_SECRET` | JWT signing key of at least 32 characters | Random key created under the private data directory |
| `TESSERACT_CMD` | Absolute path to the Tesseract executable | PATH or common Windows installation directory |
| `GST_FRONTEND_DIR` | Absolute path to the built React app | `frontend/dist` |

PowerShell sets environment variables with `$env:VARIABLE = 'value'`. Bash uses `export VARIABLE=value`. Docker Compose reads `GST_JWT_SECRET` from the shell or a local `.env` file. Restrict access to the configured data and watch directories at the OS level. Set a dedicated secret and use HTTPS if deploying beyond localhost. Run a single application process for SQLite and the embedded scheduler.

The server limits each client address to 20 sign-in requests, 20 registration requests, and five demo launches per minute. Password hashing is limited to four simultaneous operations. Behind a reverse proxy, configure Uvicorn to trust forwarded client addresses only from the proxy.

Keep local invoice files, generated reports, the database, and the signing key under `data/` or in a private directory outside the repository. The `.gitignore` covers the default runtime directory and local environment files. Use `.env.example` as the shareable Compose configuration template.

## Demonstrate the complete workflow

1. Open the local app and choose **Explore demo workspace**. The server creates an isolated workspace, loads 100 labeled purchase entries and 92 labeled GSTR-2B records for April 2026, and queues reconciliation. New regular workspaces open in the current month.
2. Open **Reconciliation** to inspect 60 fully matched purchase invoices, 15 tax mismatches, 10 missing from the statement, 5 date mismatches, 5 duplicate purchase entries, and 5 partial matches. The statement includes 5 additional records missing from purchases and 2 records associated with duplicate keys. Dashboard duplicate counts include both sources.
3. For a reusable login, choose **Create a workspace** with your own email and password. Use the synthetic recipient GSTIN `27DEMOX1234A1Z9` for a demonstration workspace. Select an empty period and choose **Load demo data**, or run an upload workflow with the downloadable examples.
4. To test manual entry, choose a different empty period. In **Purchase Invoices**, download a PDF, scanned PNG, Excel register, or CSV register generated for that period and workspace GSTIN. Upload one register or one invoice, review the extracted values, and import. A single invoice file contains the first invoice from the register. In **GSTR-2B Records**, download and upload the JSON or Excel statement, review it, and import.
5. To test unattended automation, select an empty period and open **RPA Automation**. Download **Sample invoice** and **Matching sample statement** from the watch-folders panel. Enable monitoring with **Start bot** or save a shorter interval using **Schedule automation**. Put the PDF in the purchase input folder and the JSON in the GSTR-2B input folder. Copy each to a temporary filename ending in `.part`, then rename it to its final name once the copy completes. The bot archives the files, reconciles them, and saves the PDF in the **Generated reports** folder. The job's PDF link opens the same report. **Stop bot** pauses monitoring and requests cancellation at the next safe boundary.
6. Open **Import history** to review incomplete or low-confidence files. The full demo statement intentionally contains partial records. The bot stages that file for review. Once you approve the rows, **Retry failed tasks** checks both the input and failure folders, archives the already imported statement without reinserting it, and reconciles the latest records.
7. Download the archived job PDF, export selected results, or use the PDF, Excel, CSV, and print options in **Reports**. Run **Test OCR** on the dashboard to measure the accuracy of scanned field extraction on the included synthetic invoice.

Use an empty period for each demonstration path so example source files stay distinct from the preloaded labeled dataset. Repeat file uploads within a company, source, and period are identified by SHA-256. A new file with duplicate invoice identities is retained for duplicate review.

## Project layout

| Path | Contents |
| --- | --- |
| [`backend/`](backend/) | FastAPI service, import validation, reconciliation, folder worker, and exports |
| [`frontend/`](frontend/) | React workspace and Vite build configuration |
| [`tests/`](tests/) | Regression and integration tests, including the labeled reconciliation fixtures |
| [`docs/`](docs/) | Editable project report with methodology, design, evaluation, and references |

## Database schema

| Tables | Contents |
| --- | --- |
| `companies`, `users`, `login_sessions` | Workspace recipient, administrators and accountants, revocable sessions |
| `suppliers` | Company-local supplier contacts, unique by company and supplier GSTIN |
| `purchase_invoices`, `gstr2b_records` | Scoped identity, original invoice values, import lineage, and optional benchmark labels |
| `uploaded_files` | Unique content hashes by source and period, editable previews, extraction method and confidence |
| `automation_jobs`, `automation_job_retries`, `automation_logs` | Persistent status, scheduled retries, timestamps, run duration, counters, and redacted logs |
| `reconciliation_results` | Comparison snapshots, decision, confidence, and one-to-one source constraints per run |
| `reconciliation_run_policy` | Tolerance and manual time estimate inputs used at execution time |
| `notifications`, `audit_logs` | Company events and actor-attributed records of manual changes |
| `application_settings` | Per-company tolerance, schedule, estimate inputs, and latest OCR measurement |

```mermaid
erDiagram
    COMPANIES ||--o{ USERS : employs
    USERS ||--o{ LOGIN_SESSIONS : authenticates
    COMPANIES ||--|| APPLICATION_SETTINGS : configures
    COMPANIES ||--o{ SUPPLIERS : manages
    COMPANIES ||--o{ UPLOADED_FILES : owns
    COMPANIES ||--o{ PURCHASE_INVOICES : owns
    COMPANIES ||--o{ GSTR2B_RECORDS : owns
    UPLOADED_FILES o|--o{ PURCHASE_INVOICES : imports
    UPLOADED_FILES o|--o{ GSTR2B_RECORDS : imports
    COMPANIES ||--o{ AUTOMATION_JOBS : runs
    AUTOMATION_JOBS ||--o{ AUTOMATION_LOGS : records
    AUTOMATION_JOBS ||--o| AUTOMATION_JOB_RETRIES : schedules
    AUTOMATION_JOBS ||--o{ RECONCILIATION_RESULTS : produces
    AUTOMATION_JOBS ||--o| RECONCILIATION_RUN_POLICY : records
    PURCHASE_INVOICES o|--o{ RECONCILIATION_RESULTS : compared_in
    GSTR2B_RECORDS o|--o{ RECONCILIATION_RESULTS : compared_in
    COMPANIES ||--o{ NOTIFICATIONS : receives
    USERS ||--o{ AUDIT_LOGS : creates
```

The company ID comes from the signed session. Source and result access also check company ownership. Workspace signup creates a new company even when the same GSTIN is used by another tenant. Accountants join an existing company through administrator-created accounts. Passwords use salted scrypt hashes and JWTs expire after eight hours. Logout revokes the token's server-side session. The admin data deletion control clears records and archived files for the selected period while retaining execution and audit history.

## Reconciliation algorithm

1. Scope candidates to the authenticated company, recipient GSTIN, and selected return period. Purchases can include earlier dates in the same fiscal year when explicitly imported into that period. The statement's filing period and the original invoice date are separate.
2. Group standard invoices by supplier GSTIN and the invoice number after trimming and uppercasing. Preserve the original number, separators, internal whitespace, and leading zeros from source text.
3. Flag duplicate groups on either side before comparing one-to-one pairs. Separate credit notes, debit notes, and amendments for manual review.
4. Compare invoice dates and all known money fields using decimal amounts. Differences greater than the configured tolerance classify as tax, taxable/invoice value, or date mismatches, in that order. Missing required comparison values yield a partial match. The report stores the detailed reason and field differences.
5. Suggest a GSTIN correction when exactly one remaining record on each side shares the invoice number, the dates agree, and comparable taxable/GST amounts corroborate the match within tolerance. At least one comparable amount must be nonzero on both sides with the same sign. Flag ambiguous candidate groups for manual review. Treat unsupported pairs as records missing from the opposite source.
6. Keep the original classification when a reviewer approves or rejects a suggested pair. Carry forward the decision when the source values and classification agree with the preceding run. Previous runs and their decisions are available from the results screen. Corrections use the current record version and stale edits are rejected.

The default tolerance is ₹1 per comparable field. When all four tax components are present, the app also checks the declared GST total against their sum. Match confidence is a rule-based classification score. Labeled accuracy compares independently assigned demo labels against the observed classification for each labeled source record. OCR accuracy compares each parsed field with the generated sample's reference value. Estimated manual time uses the recorded seconds per invoice and purchase count from the latest published run. Legacy runs without a policy snapshot use the current manual time setting. Bot duration adds measured execution time across attempts and excludes time waiting for automatic retries. Job success and failure rates use recorded outcomes for the selected period and exclude idle scans, queued, running, cancelled, and review-pending runs.

The dashboard uses live source totals and the latest published reconciliation snapshot. It flags source or monetary-tolerance changes that require a rerun. The potential ITC report and dashboard use the same rule and total known nonzero GST differences on flagged purchase invoices outside duplicate groups. This amount is a reconciliation indicator.

## RPA workflow

```mermaid
flowchart TD
    Start["Start, schedule, or retry job"] --> Scan["Find finalized files in the selected company and period"]
    Scan --> Hash["Check the content hash"]
    Hash -->|Previously imported| Archive["Move to completed archive"]
    Hash -->|New file| Extract["Extract and validate rows"]
    Extract -->|Valid and sufficient confidence| Save["Commit invoice or statement rows"]
    Save --> Archive
    Extract -->|Incomplete or low confidence| Review["Save editable preview and send review notice"]
    Extract -->|Unreadable or unsupported| Failure["Log failure and send notice"]
    Review --> Failed["Move to failed archive"]
    Failure --> Failed
    Archive --> Run["Reconcile the committed source records"]
    Failed --> Run
    Run --> PDF["Write PDF and publish results, job state, and notifications"]
```

Cancellation is cooperative between files and before publication. Already committed imports remain available for subsequent runs. The worker requeues interrupted jobs during startup and uses file hashes to skip already imported records. It ignores temporary filenames and defers files that change during reading or extraction. A scheduled watch job retries temporary folder or report-storage failures up to three times. Archive failures count once per file attempt. An explicit retry checks both the input and failed folders. Use File Explorer or the host filesystem to place files in the folders shown in the control panel. Monitoring continues while the application server runs, including when the browser is closed.

## API documentation

[Swagger UI](http://127.0.0.1:8000/docs) and [OpenAPI](http://127.0.0.1:8000/openapi.json) describe the request schemas. Protected endpoints use `Authorization: Bearer <token>`. Period arguments use `YYYY-MM`.

| Routes | Purpose |
| --- | --- |
| `POST /api/auth/register`, `/login`, `/logout` | Create workspace, start and revoke sessions |
| `POST /api/auth/demo` | Create an isolated, labeled demonstration workspace and queue reconciliation |
| `GET/PATCH /api/auth/me`, `GET/POST /api/auth/members` | Profile and administrator-managed accountant accounts |
| `POST /api/uploads/{source}`, `GET /api/uploads/{source}` | Stage a multipart upload batch and list import history |
| `GET/DELETE /api/upload/{id}`, `POST /api/upload/{id}/commit` | Review, discard, and save validated previews |
| `GET /api/documents/{source}`, `GET/PATCH /api/documents/{source}/{id}` | Read and correct actual source records |
| `GET /api/dashboard`, `GET /api/results`, `GET /api/results/query`, `GET /api/results/runs`, `PATCH /api/results/{id}` | Metrics, run history, paginated and filtered results, and review decisions |
| `GET /api/jobs`, `POST /api/jobs/{action}` | Job status, scheduling, run, stop, and retry |
| `GET /api/jobs/{id}/logs`, `GET /api/jobs/{id}/report` | Execution details and the archived PDF |
| `GET /api/reports/{category}/{fmt}`, `POST /api/reports/selected` | Export by report type or selected result IDs |
| `GET/POST /api/suppliers`, `PUT /api/suppliers/{id}` | Supplier directory and editing |
| `GET /api/notifications`, `GET /api/notifications/unread`, `POST /api/notifications/read`, `GET /api/audit` | Notifications, unread count, and admin audit history |
| `GET/PATCH /api/settings`, `DELETE /api/period/{period}` | Workspace policy and deletion |
| `POST /api/demo`, `GET /api/samples/{sample}`, `POST /api/evaluation/ocr` | Labeled data, files, and OCR measurement |

## Testing

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm.cmd --prefix frontend run build
```

On Linux, use `.venv/bin/python -m pytest -q` and `npm --prefix frontend run build`. Tests use separate temporary storage. They cover login and revocation, access control, labeled matching, duplicate and missing records, decimal tolerance, ambiguity, document extraction, editable import, reports, and real folder-based automation. The scanned invoice test checks for the Tesseract executable and skips when it is unavailable.

The [labeled reconciliation dataset](tests/fixtures/reconciliation_cases.json) stores purchase and statement records with expected pairings, statuses, and GST differences for all ten categories. The focused suite also builds a purchase CSV and GSTR-2B JSON from the cases and verifies import, worker results, filters, dashboard totals, and Excel output. Run it with `python -m pytest -q tests/test_reconciliation_cases.py` from the activated virtual environment.

## Limitations and future enhancements

- The app uses local files in a single-recipient workspace. It has no GST portal connection. An authorized integration could supply documents through the same import and validation layer after implementing consent and credential management.
- PDFs represent one invoice per file, across up to ten pages. OCR uses English text and field labels that can vary across supplier layouts. Review the extracted data against the original invoice. Multi-layout models and line-item parsing are future improvements.
- GSTR-2B JSON supports flat records and registered B2B invoices, amendments, and credit/debit note sections. Recognized unsupported JSON sections such as import and ISD records trigger an import validation error. For other workbook layouts, use a supported individual table or a normalized CSV. GSTIN validation checks structure. [GSTR-2B download guide](https://tutorial.gst.gov.in/userguide/returns/Manual_gstr2b.htm)
- Credits, debits, amendments and ambiguous groups use separate review outcomes. Linking these to original invoices, carrying unmatched invoices across periods automatically, and advanced ITC analysis require additional domain rules.
- SQLite, the embedded scheduler, and local folder access suit a single-instance deployment. PostgreSQL, an external queue, deployment-grade request throttling, a hardened file-scanning layer, backup automation, and optional email delivery are future enhancements.
