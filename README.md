# CertiFlow

CertiFlow is a certificate processing and management application designed to ingest certificate files (PDFs and images), extract structured text using PDF parsing and OCR, generate embeddings for semantic search, store metadata and vector indices locally, and leverage AI for intelligent analysis and workflows.

## Technology Stack

- **Frontend:** HTML, CSS, Vanilla JavaScript
- **Backend:** Python, FastAPI
- **Database:** SQLite
- **AI:** Groq API
- **OCR:** Tesseract (`pytesseract`)
- **PDF Processing:** PyMuPDF (`fitz`)
- **Embeddings:** Hugging Face (`sentence-transformers`)
- **Vector Database:** ChromaDB

## Project Structure

```text
CertiFlow/
├── frontend/
│   ├── css/            # Stylesheets
│   ├── js/             # Vanilla JavaScript modules
│   └── assets/         # Static images, icons, and fonts
├── backend/
│   ├── routes/         # FastAPI API route handlers
│   ├── services/       # Business logic (OCR, PDF, AI, embeddings, DB)
│   └── uploads/        # Local storage for uploaded certificates (gitignored)
├── tests/              # Automated unit and integration tests
├── vector_db/          # Persisted ChromaDB vector store (gitignored)
├── .env.example        # Environment variable template
├── .gitignore          # Git ignore rules
├── README.md           # Project documentation
└── requirements.txt    # Python dependencies
```

## Getting Started

1. **Create and activate a Python virtual environment:**
   ```bash
   python -m venv .venv
   # Windows (PowerShell)
   .venv\Scripts\Activate.ps1
   # macOS / Linux
   source .venv/bin/activate
   ```

2. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Configure environment variables:**
   Copy `.env.example` to `.env` and fill in your credentials (such as `GROQ_API_KEY`) and local paths (such as `TESSERACT_CMD` if Tesseract is not on your `PATH`).

4. **System prerequisites:**
   Ensure [Tesseract OCR](https://github.com/tesseract-ocr/tesseract) is installed on your machine.

## Running Locally

1. **Initialize or migrate the SQLite database:**
   ```bash
   python -m backend.init_db
   ```

2. **Start the FastAPI backend:**
   ```bash
   uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
   ```

3. **Serve the frontend:**
   ```bash
   python -m http.server 5500 --bind 127.0.0.1 --directory frontend
   ```

4. **Run the automated test suite:**
   ```bash
   python -m pytest -v
   ```

## Implemented API Endpoints

- `GET /` & `GET /health` — Service info and health check
- `POST /api/auth/register` — Register a new user
- `POST /api/auth/login` — Authenticate and obtain a JWT bearer token
- `GET /api/auth/me` — Get current authenticated user profile
- `POST /api/auth/forgot-password`, `POST /api/auth/verify-reset-otp`, `POST /api/auth/reset-password` — Email OTP password reset flow
- `POST /api/certificates/upload` — Upload one or more certificates (`PDF`, `JPG`, `JPEG`, `PNG`, max 10 MB each)
- `GET /api/certificates/` — List certificates owned by the authenticated user
- `GET /api/certificates/{certificate_id}` — Fetch details for an owned certificate
- `DELETE /api/certificates/{certificate_id}` — Delete an owned certificate and its stored file
- `POST /api/certificates/{certificate_id}/authenticity/verify` — Queue issuer-backed verification for an owned certificate; optional credential ID and verification URL overrides
- `GET /api/certificates/{certificate_id}/authenticity` — Fetch the latest authenticity check
- `GET /api/certificates/{certificate_id}/authenticity/history` — Fetch check history, newest first
- `GET /api/authenticity/issuers` — List supported issuers (public)

## Certificate Authenticity

After certificate extraction, CertiFlow can check the credential against an issuer-controlled verification page or API. A user can also start or repeat a check from the certificate details page and supply an ID or verification URL. Printed URLs are treated as untrusted: the backend only fetches hosts in the reviewed issuer allowlist and uses SSRF-safe DNS, redirect, timeout, and response-size checks.

The verdict engine is deterministic. OCR, document appearance, metadata, and AI output alone can never establish authenticity. A positive verdict requires an official matching issuer record or a cryptographically valid PDF signature from a trusted signer.

### Verdict meanings

- **Authentic** — The issuer's record matches the certificate's credential ID, holder, and title, or a trusted PDF signature validates and the holder matches the account.
- **Mismatch** — An issuer record exists, but one or more certificate details or the holder's account name disagree.
- **Likely fake** — The official issuer source says the credential was not found, a known issuer's lookalike URL was printed, or a PDF signature is broken.
- **Suspicious** — Critical forensic evidence or other warnings exist without sufficient issuer confirmation. This is a warning, not proof of fraud.
- **Unverifiable** — No official record or trusted signature could be checked, for example because a page is unavailable or the certificate has no usable ID or URL. It does not mean fake.
- **Error** — The check encountered an unexpected failure; its stored error is available in the check response.

Every check stores a plain-language summary, per-field comparison, method, and human-readable evidence signals. The authenticity verdict is separate from the user's `verification_status` review decision.

### Supported issuers

The current adapters cover Coursera, Credly, Udemy, NPTEL, Microsoft Learn, Google Skillshop / Google Cloud credentials hosted by Credly or Accredible, Accredible, LinkedIn Learning, and generic Open Badges 2.0 / 3.0 assertions. `GET /api/authenticity/issuers` exposes the configured issuer list for UI help.

### Adding an issuer adapter

1. Implement an `IssuerAdapter` in `backend/services/authenticity/issuers/adapters.py`. Give it a stable key, display name, exact official `allowed_hosts`, evidence matching, and a verification URL builder only where the official route is known.
2. Add the instance to `ISSUER_ADAPTERS`. The safe-fetch allowlist is derived from these adapters' exact hosts; do not broaden it with substring or parent-domain matching.
3. Use documented public JSON / Open Badges data when available, otherwise parse official structured HTML data before visible text. Do not invent endpoints. Return `found=False` only when the official source clearly says the record is invalid or missing; raise `IssuerUnavailableError` for CAPTCHA, JavaScript-only pages, network errors, or unreadable responses.
4. Add genuine captured valid and not-found samples under `tests/fixtures/issuers/<key>/` and parser tests in `tests/test_issuer_adapters.py`. Tests must use fixtures and must not contact issuer websites.
5. Test the adapter manually with real certificates before relying on any code marked `TODO verify against live page`.

### Authenticity environment variables

- `AUTHENTICITY_ENABLED=true` — Enables automatic and user-triggered checks. Set to `false` to disable both.
- `AUTHENTICITY_FETCH_TIMEOUT_SECONDS=10` — Configured per-request timeout; the service caps it at 10 seconds.
- `AUTHENTICITY_MAX_FETCH_BYTES=2000000` — Maximum response size for an issuer fetch.
- `TRUSTED_SIGNER_CERTS_DIR=` — Optional directory of PEM/CRT/CER/DER certificates to trust in addition to the `certifi` CA bundle.

### Known limitations

- JavaScript-only issuer pages are reported as unavailable; no headless browser is used. CAPTCHA-protected pages are also unverifiable.
- An issuer may change its public verification-page structure or block automated requests. Such a page must remain unverifiable rather than being treated as an invalid credential.
- Certificates without a credential ID or an official verification URL may not be checkable against an issuer.
- PDF signatures count as strong evidence only if intact and chained to configured trusted roots. A signature's mere presence is not proof.
- Forensic metadata and OCR/text-layer disagreements are warning signals, not standalone proof that a certificate is fake.

### Issuer pages requiring manual live verification

The following adapter routes/parsing assumptions are explicitly marked `TODO verify against live page` and should be checked with real certificates before production reliance:

- **Coursera** — Public `/verify/{credential_id}` route may redirect to a changed route.
- **Udemy** — The public certificate route and response could not be confirmed during initial inspection.
- **NPTEL** — Verification currently depends on an official iframe/form; there is no confirmed ID-based route.
- **Microsoft Learn** — The official verification client is JavaScript-rendered.
- **Google** — Google credentials may be hosted by Credly or Accredible; the issuer-specific routing needs live confirmation.
- **Accredible** — The public verification client is JavaScript-rendered.
- **LinkedIn Learning** — Share URLs exist, but no ID lookup endpoint is confirmed.

Credly's public Open Graph record parsing and the NPTEL wrapper/iframe not-found case have captured fixtures, but live issuer behavior can still change and should be periodically rechecked.

