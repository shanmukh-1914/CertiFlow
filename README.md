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

