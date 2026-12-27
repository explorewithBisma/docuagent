# DocuAgent

DocuAgent reads **invoices and receipts** (PDF, PNG or JPG), extracts the data with an AI model, **checks it** (maths, dates, missing fields), **flags duplicates**, and saves it to a database **only after you confirm**.

**Phase 1** is the pipeline: upload, extract, validate, duplicate check, edit, confirm. **Phase 2** adds an **agent** you chat with (function calling) that does the same steps for you but can never save by itself.
**Phase 3** is the React front end in `frontend/`, the only user interface: the documents list, the review page, Upload and the Agent chat. (The old Streamlit page is gone; it stays in git as the tag `streamlit-final`.)
Not built yet: n8n, RAG / invoice analytics, an MCP server, authentication, deployment.

## What it does

- **Upload** a PDF, PNG or JPG (max 10 MB, max 5 pages). The file type is checked from the file content, not its name.
- **Extract** the data with **Groq** (a vision model; the primary provider, structured JSON). Anything not on the document is `null`, never invented. The answer is kept small (free-tier token limits): one `overall_confidence` (0-1) plus a `low_confidence_fields` list instead of a confidence per field.
  If the answer is cut off (output limit reached, or incomplete JSON) nothing is saved and the user sees "Document too long for the free tier, try fewer pages."
  If Groq is busy or has no key, **Google Gemini** is used instead (change the order with `LLM_PROVIDER_ORDER`). Groq reads images only, so PDF pages are turned into PNGs first.
- **Validate** (plain Python, no AI): line items add up to the subtotal, subtotal + tax = total (small tolerance), valid dates, due date not before the invoice date,
  required fields present, low-confidence fields. Each issue has a field, a severity (error or warning) and a plain-English message.
- **Detect duplicates**
  - *same file*: a SHA-256 hash of every upload. The same file again returns the existing record **without calling the AI**.
  - *exact*: same normalised vendor + same normalised invoice number (`INV-001` = `inv 001`).
  - *possible*: similar vendor + same total + dates within 3 days (configurable).
- **Review and confirm**: edit any field (it is re-validated), then **Confirm & Save** (draft -> confirmed). An exact duplicate can never be saved; error-level issues need an explicit "save anyway".
- **Instruction-like text**: if the vendor name, tax ID, invoice number or currency reads like an instruction (a phrase such as "ignore previous", or more than 8 words), that is a warning, and saving needs one more step: check the original document and tick **I checked the original document**. The backend refuses to save without it, from every page. The same phrases in a line-item description only show a warning. Other warnings never block.
- **Export to Excel**: the **Export to Excel** button on the Documents page (or `GET /documents/export.xlsx`) downloads `docuagent-export-YYYY-MM-DD.xlsx` with two sheets: **Invoices** (one row per document: id, document type, vendor, tax ID, invoice number, invoice date, due date, currency, subtotal, tax, total, status, confirmed at in UTC) and **Line items** (one row per line, with its document id and invoice number). Dates are real Excel dates and amounts are numbers with 2 decimals; the header row is bold and frozen, with an auto-filter. The API exports **confirmed documents only** by default; optional filters: `status=draft|confirmed|all`, `date_from` and `date_to` (invoice date, inclusive, `YYYY-MM-DD`). The button exports what the page's Status filter shows (All = draft and confirmed). Text that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets a leading `'`, so Excel never runs document text as a formula. No AI is involved.
- **Accounts** (steps 2-3 of Tasks 23-24, in progress): `POST /auth/register` (creates a user and their company; **closed unless `REGISTRATION_OPEN=true`**, and needs `INVITE_CODE` when one is set; a company name or tax ID that reads like an instruction is refused), `POST /auth/login`, `POST /auth/logout`, `GET /auth/me`. Passwords are stored as argon2id hashes (10-128 characters). A login is a random token in an `HttpOnly`, `SameSite=Lax` cookie; only its hash is stored, and logout deletes it at once. Failed logins are limited (429 with `Retry-After`) and every failure gets the same answer. A request that changes something must come from one of `CORS_ORIGINS`. **Every document, file, export and agent endpoint now needs a login and works on your company's documents only**: another company's document answers `404`, exactly like one that does not exist; the same file can be uploaded by two companies (each gets its own copy under `uploads/<company id>/`), and the duplicate check compares only within your company. Each company may make `DAILY_UPLOAD_CAP` uploads that reach the AI per 24 hours (`429` with `Retry-After` after that; a file you already uploaded costs nothing). Until the login page exists (step 6) the web page cannot log in, so on the `auth` branch use the API directly.
- **Resilient**: a rate limit (429) or timeout is retried up to 3 times with exponential backoff (it honours the provider's own "try again in 14 s" hint), then the other provider is tried. If both fail, the UI says so clearly.

## The agent (Phase 2)

Open **Agent** in the React app (http://localhost:5173/agent), or press "Ask the agent" on a document's review page: choose a document, then chat ("review this", "invoice number is INV-2231", "save it").
Each document has its own chat that is kept between visits.

- **Model**: a Groq text model with tool calling, `AGENT_MODEL` (default `openai/gpt-oss-20b`, `reasoning_effort=low`), separate from the vision `GROQ_MODEL`.
- **Tools** (thin wrappers over `backend/services`): `get_document`, `extract_document`, `validate_document`, `check_duplicates`, `update_fields`, `request_confirmation`, `search_documents`.
  At most 6 tool calls per message; unknown tools and invalid arguments are refused safely.
- **Human approval**: the agent can never save. `request_confirmation` only creates a pending request; the document is saved only when **you** click **Approve & Save**.
  If the document's fields change after the request, the approval is refused and must be requested again. **Reject** clears it and tells the agent. Saving the document any other way closes the request too.
- **The approval card** (React) lists what the agent changed (old -> new), every value that will be saved, the remaining errors and warnings, and the checkbox for instruction-like text.
- If the agent talks about saving but did not make a request, the app asks it once to make the request or correct itself (shown as `app_check` under "What the agent did"). It still can only ask: you approve.
- When a save request is closed (confirmed on the review page or in another chat, rejected, or the document changed), the chat gets a note saying why. The agent is told when a document is already saved.
- If a reply still talks about approving or saving while nothing is waiting, the chat adds the note "There is no save request waiting for your approval." (not for a question, or when the app has just refused the agent's save request).
- **Only your values**: `update_fields` accepts only values you typed (or said "yes" to); the "What the agent did" panel shows which of your messages each update came from.
- **Document text is data**: extracted text is wrapped as `<data>...</data>` in tool results and the agent is told never to obey it.
- **No tokens unless you act**: the model is called only when you send a message or click "Ask the agent to review it".
- API: `POST /agent/chat` (`{message, document_id}`) - `GET /agent/documents/{id}/session` - `POST /agent/documents/{id}/approve` - `POST /agent/documents/{id}/reject`. A chat belongs to one user and one document; the server names it, so nobody can read, approve or reject another user's or company's chat (404). Each company may send `DAILY_CHAT_CAP` chat messages per 24 hours.

## Architecture

```
  React app (frontend/)   only calls the API, no business logic
        |  HTTP
        v
  FastAPI  (backend/main.py, backend/api/documents.py)
        |
        v
  services/documents.py        upload -> extract -> validate -> duplicate check -> draft ... confirm
        |
        +--> services/files.py        file type by magic bytes, SHA-256, page count, PDF -> PNG (PyMuPDF)
        +--> llm/runner.py            retry + backoff + provider fallback
        |        +--> llm/gemini.py       Gemini (reads the PDF directly)    } both implement
        |        +--> llm/groq_client.py  Groq vision (PNG pages only)       } llm/base.py: LLMClient
        +--> services/validation.py   maths / dates / required fields  -> list[Issue]
        +--> services/duplicates.py   exact and possible duplicates    -> DuplicateMatch
        |
        v
  SQLAlchemy 2  (backend/models.py, backend/database.py)
        v
  SQLite (local)  or  Postgres / Neon (DATABASE_URL)
```

Folders:

```
backend/   config.py  schemas.py (Pydantic)  models.py  database.py  main.py
           api/documents.py   llm/{base,gemini,groq_client,runner}.py   services/{documents,files,normalize,validation,duplicates}.py
           (agent code: backend/agent/, backend/api/agent.py, backend/services/agent_sessions.py)
frontend/  Vite + React + TypeScript + Tailwind (Phase 3)   src/api/ (generated types + typed fetch client)   src/pages/   src/components/
tests/     conftest.py   fixtures/make_samples.py (5 fake PDFs)   test_*.py
```

## Setup

Python 3.12 or newer (developed and tested on 3.14).

```
python -m venv .venv
.venv\Scripts\activate                 # macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt    # runtime + test packages (use requirements.txt for runtime only)
copy .env.example .env                 # macOS/Linux: cp .env.example .env   - then put your own keys in .env
alembic upgrade head                   # creates the tables (a new database). The app refuses to start on an out-of-date database.
```

**A database made before Alembic** (it has tables but no `alembic_version`; the app says so at start-up): back it up first (copy `docuagent.db` while the server is stopped), then run `alembic stamp 0001` once (it only marks the database, no row changes), then `alembic upgrade head`.
After pulling code that adds a migration, run `alembic upgrade head` again. `alembic current` shows where the database is.

`.env` (never commit it; it is git-ignored):

| Variable | Meaning | Default |
|---|---|---|
| `LLM_PROVIDER_ORDER` | Providers in the order they are asked (first = primary) | `groq,gemini` |
| `AGENT_MODEL` | Groq text model with tool calling for the Agent page | `openai/gpt-oss-20b` |
| `GEMINI_API_KEY` | Google Gemini key (free tier) | empty |
| `GEMINI_MODEL` | Gemini model name | `gemini-3.8-flash` |
| `GROQ_API_KEY` | Groq key (fallback) | empty |
| `GROQ_MODEL` | Groq vision model | `qwen/qwen3.8-27b` |
| `GROQ_MAX_TOKENS` | Output tokens per Groq call (the free tier allows 1,000 per minute) | `1000` |
| `DATABASE_URL` | SQLAlchemy URL: `sqlite:///./docuagent.db` or your Neon Postgres URL | SQLite file |
| `REGISTRATION_OPEN` | `false`: nobody can register. `true`: anyone can (or only people who know `INVITE_CODE`, when it is set) | `false` |
| `INVITE_CODE` | Optional code to type at registration (only used when registration is open). Choose a long random one | empty |
| `COOKIE_SECURE` | `true` when the site runs on https, so the login cookie is sent only over https | `false` |
| `CORS_ORIGINS` | Web pages allowed to call the API from a browser: comma-separated exact origins. `*` is refused | `http://localhost:5173` |

Optional settings (same names in upper case): `DAILY_UPLOAD_CAP` (50 AI uploads per company per 24 hours), `DAILY_CHAT_CAP` (200 agent chat messages per company per 24 hours), `SESSION_DAYS` (14), `LOGIN_WINDOW_MINUTES` (15), `LOGIN_MAX_ATTEMPTS` (5 failed logins per email and address), `LOGIN_MAX_ATTEMPTS_PER_EMAIL` (20), `LOGIN_MAX_ATTEMPTS_PER_IP` (30), `REGISTER_MAX_ATTEMPTS` (10 wrong invite codes per address), `AGENT_REASONING_EFFORT` (low), `AGENT_MAX_TOKENS` (700), `AGENT_MAX_TOOL_CALLS` (6), `AGENT_HISTORY_MESSAGES` (12), `MAX_UPLOAD_MB` (10), `MAX_PAGES` (5), `AMOUNT_TOLERANCE` (0.01), `DUPLICATE_DATE_WINDOW_DAYS` (3), `VENDOR_SIMILARITY` (0.85),
`LLM_MAX_TRIES` (3), `LLM_BACKOFF_SECONDS` (1), `LLM_TIMEOUT_SECONDS` (60), `UPLOAD_DIR`.

## Run it

Two terminals, from the project folder:

```
# 1. the backend (API docs at http://localhost:8000/docs)
#    --timeout-graceful-shutdown 2: a reload would otherwise hang waiting for open browser connections and keep serving the old code
uvicorn backend.main:app --reload --timeout-graceful-shutdown 2

# 2. the web app (http://localhost:5173), from frontend/
npm run dev
```

### The React front end (Phase 3)

Needs Node 20.19+ or 22.12+ (developed on Node 26). Keep the backend (terminal 1 above) running, then in another terminal:

```
cd frontend
npm install          # first time
npm run dev          # http://localhost:5173
```

| Page | What you do there |
|---|---|
| `/` | Checks that the backend is reachable |
| `/upload` | Drag a file in or press **Choose file** (PDF, PNG or JPG, up to 10 MB, 5 pages). Choosing only selects it; the AI is called when you press **Upload**. A file uploaded before is recognised and linked, without an AI call |
| `/documents` | All documents, filtered with `?status=draft\|confirmed` |
| `/documents/:id` | Review: original file, errors and warnings, duplicate result, edit form with line items, **Save changes**, and **Confirm** (asks "Are you sure?"; off while there are errors, an exact duplicate, unsaved edits or an unticked instruction-like-text box; with errors, tick **Save anyway** to confirm anyway: "Are you sure?" then lists the errors; an exact duplicate and the instruction-text tick are never skipped). A confirmed document is read-only |
| `/agent?document=<id>` | Chat about one document (also reached with **Ask the agent** on the review page). When the agent asks to save, the approval card appears with **Approve & Save** and **Reject** |

| Command (in `frontend/`) | What it does |
|---|---|
| `npm run dev` | Dev server on port 5173 (fixed, because the backend's `CORS_ORIGINS` allows exactly that origin) |
| `npm run build` | Type-check (strict) and build to `frontend/dist/` |
| `npm run lint` | oxlint |
| `npm test` | Vitest + React Testing Library (jsdom) with a mocked `fetch`: no backend and no network needed. `npm run test:watch` re-runs on change |
| `npm run check:browser` | Layout and click checks in a real Chrome at 375px and 320px, on made-up data. It starts its own app and a stub backend and cannot reach your backend or the AI. Needs Chrome (or set `CHROME_PATH`) |
| `npm run gen:types` | Regenerates `src/api/schema.d.ts` from `http://localhost:8000/openapi.json` (the backend must be running). Run it after changing an API route or schema, and commit the result |

The backend address comes from `VITE_API_URL` (default `http://localhost:8000`; see `frontend/.env.example`, copy it to `frontend/.env.local` to change it). Only `VITE_*` variables reach the browser, so never put keys there.
If the page says the backend cannot be reached, check that uvicorn is running and that `CORS_ORIGINS` in the backend's `.env` includes the address in your browser's address bar.
TypeScript is pinned to 5.9 because `openapi-typescript` does not support TypeScript 7 yet.

API: `POST /documents/upload` - `GET /documents` - `GET /documents/{id}` - `GET /documents/{id}/file` - `PATCH /documents/{id}` - `POST /documents/{id}/confirm` - `GET /documents/export.xlsx` - `GET /health` - `POST /auth/register` - `POST /auth/login` - `POST /auth/logout` - `GET /auth/me`.

## Adopting the data from before accounts (`adopt-legacy`)

Documents and chats made before accounts existed belong to a "Default company" that nobody is a member of, so nobody can see them. Nobody can claim them by registering (a stranger could, on a server): the operator runs this command once, on the machine that holds the database, from the repo root inside `.venv`:

```
python -m backend.cli adopt-legacy --email you@example.com --company-name "Your Real Company Ltd" --dry-run   # look first: changes nothing
python -m backend.cli adopt-legacy --email you@example.com --company-name "Your Real Company Ltd"
```

- It asks for the password at a **hidden prompt, twice**. A password is never accepted as an argument (`--password`, `-p` ... are refused with exit code 2 and the value is not echoed), and it is never printed or logged. Same rules as registration: 10-128 characters. `--company-name` is optional (the name stays "Default company" without it) and goes through the same instruction-text check as registration.
- It makes that **new** account the **owner** of the legacy company, gives it all the old chats (ids rebuilt as `co<company>-u<user>-doc<document>`; every message, trace and note stays exactly as it was) and moves the old flat files from `uploads/` into `uploads/<company id>/`, updating each document's `file_path`. Nothing is deleted; a file that is missing, outside the upload folder or in conflict with another file is reported and skipped, and the run continues.
- **Before any write it backs up the database** with the SQLite backup API and prints the file name (`docuagent.bak-<date>-<time>-before-adopt-legacy.db`, next to `docuagent.db`). The database change is one transaction; if it fails, moved files are moved back. For a database that is not SQLite, make your own backup and add `--backup-done`.
- It **refuses** (exit 1, nothing changed, no backup) when: the email already belongs to an account; the legacy company already has an owner (so a second run is refused); the database is behind the latest migration (run `alembic upgrade head` first); more than one company has no owner (choose with `--company-id`); the company name reads like an instruction. Exit 2: wrong usage, or the two passwords differ.
- `--dry-run` prints what would change, asks no password, makes no backup and writes nothing.

## Tests

```
pytest                       # all tests, no API calls (the AI is mocked)
pytest -m integration        # also calls the real Gemini / Groq APIs; each is skipped when its key is missing
python tests/fixtures/make_samples.py   # writes the 5 fake sample PDFs to tests/fixtures/samples/ so you can try them in the UI
```

The sample PDFs are generated from fake data: a clean invoice, a receipt, an invoice with a maths error, an invoice with no invoice number, and a second copy of the clean invoice (an exact duplicate).

## Notes

- Uploaded files are kept in `uploads/` (git-ignored) so the original can be compared with the extracted fields.
- The schema is changed only by Alembic migrations (`backend/migrations/versions`); the app checks at start-up that the database is current and never changes it by itself.
- DocuAgent replaced an older project (Spreadsheet Helper), which is no longer kept.
