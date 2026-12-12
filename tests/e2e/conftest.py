"""Opt-in browser E2E server and artifact fixtures."""

import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Page

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
FRONTEND_ROOT = REPOSITORY_ROOT / "frontend"
API_URL = "http://127.0.0.1:8000"
FRONTEND_URL = "http://127.0.0.1:5500"


def _wait_for_url(url: str, process: subprocess.Popen, log_path: Path) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log = log_path.read_text(encoding="utf-8", errors="replace")
            pytest.fail(f"Server exited before becoming ready:\n{log}")
        try:
            with urllib.request.urlopen(url, timeout=1):
                return
        except (OSError, urllib.error.URLError):
            time.sleep(0.25)
    log = log_path.read_text(encoding="utf-8", errors="replace")
    pytest.fail(f"Server did not become ready at {url}:\n{log}")


def _stop_process(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


@pytest.fixture(scope="session")
def e2e_services(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    """Run isolated FastAPI and static frontend servers on the expected local ports."""
    root = tmp_path_factory.mktemp("certiflow-e2e")
    uploads = root / "uploads"
    uploads.mkdir()
    database = root / "e2e.sqlite"
    otp_file = root / "captured-otp.txt"
    chroma_dir = root / "chroma"
    backend_log = root / "backend.log"
    frontend_log = root / "frontend.log"

    env = os.environ.copy()
    env.update(
        {
            "APP_ENV": "test",
            "ENVIRONMENT": "test",
            "CORS_ORIGINS": "http://127.0.0.1:5500",
            "DATABASE_URL": f"sqlite:///{database.as_posix()}",
            "UPLOAD_DIR": str(uploads),
            "CHROMA_PERSIST_DIRECTORY": str(chroma_dir),
            "JWT_SECRET_KEY": "certiflow-e2e-secret-key-with-at-least-32-bytes",
            "JWT_ALGORITHM": "HS256",
            "JWT_ACCESS_TOKEN_EXPIRE_MINUTES": "60",
            "RATE_LIMIT_ENABLED": "false",
            "AUTHENTICITY_ENABLED": "true",
            "VECTOR_INDEXING_ENABLED": "true",
            "TESTING_FAKE_AI": "true",
            "TESTING_FAKE_EMAIL": "true",
            "TESTING_FAKE_EMAIL_FILE": str(otp_file),
            "GROQ_API_KEY": "",
            "EMAIL_HOST": "",
            "EMAIL_USERNAME": "",
            "EMAIL_PASSWORD": "",
            "EMAIL_FROM": "",
            "PYTHONPATH": str(REPOSITORY_ROOT)
            + os.pathsep
            + os.environ.get("PYTHONPATH", ""),
            "PYTHONUNBUFFERED": "1",
            "NO_PROXY": "127.0.0.1,localhost",
            "no_proxy": "127.0.0.1,localhost",
            "ANONYMIZED_TELEMETRY": "false",
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
        }
    )

    backend_process = None
    frontend_process = None
    backend_stream = backend_log.open("w", encoding="utf-8")
    frontend_stream = frontend_log.open("w", encoding="utf-8")
    try:
        backend_process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "backend.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                "8000",
            ],
            cwd=REPOSITORY_ROOT,
            env=env,
            stdout=backend_stream,
            stderr=subprocess.STDOUT,
        )
        frontend_process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "http.server",
                "5500",
                "--bind",
                "127.0.0.1",
                "--directory",
                str(FRONTEND_ROOT),
            ],
            cwd=REPOSITORY_ROOT,
            env=env,
            stdout=frontend_stream,
            stderr=subprocess.STDOUT,
        )
        backend_stream.close()
        frontend_stream.close()
        _wait_for_url(f"{API_URL}/health", backend_process, backend_log)
        _wait_for_url(f"{FRONTEND_URL}/", frontend_process, frontend_log)
        yield otp_file
    finally:
        _stop_process(frontend_process)
        _stop_process(backend_process)
        if not backend_stream.closed:
            backend_stream.close()
        if not frontend_stream.closed:
            frontend_stream.close()


@pytest.fixture(scope="session")
def certificate_pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Build a parseable certificate PDF with stable OCR/text content."""
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas

    path = tmp_path_factory.mktemp("certiflow-e2e-pdf") / "sample-certificate.pdf"
    document = canvas.Canvas(str(path), pagesize=letter)
    lines = [
        "CERTIFICATE OF COMPLETION",
        "This certifies that E2E Test User completed Cyber Security Foundations.",
        "CertiFlow Testing Academy awarded this credential on October 1, 2026.",
        "Credential ID: E2E-AUTHENTIC-001",
        "Verification URL: https://www.credly.com/badges/E2E-AUTHENTIC-001",
    ]
    for index, line in enumerate(lines):
        document.drawString(72, 720 - index * 36, line)
    document.save()
    return path


@pytest.fixture(autouse=True)
def capture_failure_screenshot(
    request: pytest.FixtureRequest,
    page: Page,
    e2e_services: Path,
) -> Iterator[None]:
    """Save a full-page screenshot for each failed browser journey."""
    yield
    report = getattr(request.node, "rep_call", None)
    if report is None or not report.failed:
        return
    artifacts = Path(__file__).parent / "artifacts"
    artifacts.mkdir(parents=True, exist_ok=True)
    filename = re.sub(r"[^A-Za-z0-9_.-]+", "_", request.node.nodeid) + ".png"
    page.screenshot(path=str(artifacts / filename), full_page=True)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo) -> Iterator[None]:
    outcome = yield
    setattr(item, f"rep_{call.when}", outcome.get_result())
