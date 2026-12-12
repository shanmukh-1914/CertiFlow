"""Route tests for Phase 12 Step 3: authenticated CSV, XLSX, and PDF export endpoints."""

import csv
import io
from collections.abc import Generator
from datetime import date, datetime, timezone
from pathlib import Path

import fitz
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine, get_db
from backend.init_db import init_db
from backend.main import app
from backend.models import Certificate


@pytest.fixture()
def export_api_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[tuple[TestClient, sessionmaker[Session]], None, None]:
    """Provide an isolated SQLite DB and TestClient for export route tests."""
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-for-certiflow-export-32b")
    monkeypatch.setenv("JWT_ALGORITHM", "HS256")

    db_file = tmp_path / "test_export_routes.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}", echo=False)
    init_db(test_engine)

    testing_session_local = sessionmaker(
        bind=test_engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    def override_get_db() -> Generator[Session, None, None]:
        session = testing_session_local()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            yield client, testing_session_local
    finally:
        app.dependency_overrides.clear()
        test_engine.dispose()


def _create_user_and_token(client: TestClient, full_name: str, email: str) -> tuple[int, str]:
    reg = client.post(
        "/api/auth/register",
        json={"full_name": full_name, "email": email, "password": "StrongPassword1!"},
    )
    assert reg.status_code == 201
    user_id = reg.json()["id"]

    login = client.post(
        "/api/auth/login",
        json={"email": email, "password": "StrongPassword1!"},
    )
    assert login.status_code == 200
    return user_id, login.json()["access_token"]


def test_export_endpoints_require_authentication(
    export_api_env: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Unauthenticated export requests must return 401."""
    client, _ = export_api_env
    assert client.get("/api/certificates/export/csv").status_code == 401
    assert client.get("/api/certificates/export/xlsx").status_code == 401
    assert client.get("/api/certificates/export/pdf").status_code == 401


def test_export_csv_xlsx_pdf_headers_isolation_and_filters(
    export_api_env: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Authenticated exports return valid files, respect filters, and isolate users."""
    client, session_factory = export_api_env
    user_a_id, token_a = _create_user_and_token(client, "Alice", "alice@example.com")
    user_b_id, _ = _create_user_and_token(client, "Bob", "bob@example.com")
    headers_a = {"Authorization": f"Bearer {token_a}"}

    with session_factory() as db:
        db.add_all(
            [
                Certificate(
                    user_id=user_a_id,
                    person_name="Alice",
                    certificate_title="Python Workshop",
                    organizer="Google",
                    start_date=date(2026, 2, 1),
                    end_date=date(2026, 2, 3),
                    duration="3 days",
                    category="Workshop",
                    file_path="backend/uploads/secret_alice_1.pdf",
                    verification_status="verified",
                ),
                Certificate(
                    user_id=user_a_id,
                    person_name="Alice",
                    certificate_title="Pending FDP",
                    organizer="IEEE",
                    category="FDP",
                    file_path="backend/uploads/secret_alice_2.pdf",
                    verification_status="pending",
                ),
                Certificate(
                    user_id=user_b_id,
                    person_name="Bob",
                    certificate_title="Bob Secret Cert",
                    organizer="PrivateOrg",
                    file_path="backend/uploads/secret_bob.pdf",
                    verification_status="verified",
                ),
            ]
        )
        db.commit()

    # CSV export with status filter
    csv_res = client.get("/api/certificates/export/csv?status=verified", headers=headers_a)
    assert csv_res.status_code == 200
    assert csv_res.headers["content-type"].startswith("text/csv")
    assert 'filename="certiflow_certificates.csv"' in csv_res.headers["content-disposition"]
    csv_text = csv_res.content.decode("utf-8-sig")
    assert "secret_alice_1.pdf" not in csv_text
    assert "Bob Secret Cert" not in csv_text
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert len(rows) == 2
    assert rows[1][2] == "Python Workshop"

    # XLSX export with category + search filter
    xlsx_res = client.get(
        "/api/certificates/export/xlsx?category=FDP&search=IEEE",
        headers=headers_a,
    )
    assert xlsx_res.status_code == 200
    assert (
        xlsx_res.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert 'filename="certiflow_certificates.xlsx"' in xlsx_res.headers["content-disposition"]
    wb = load_workbook(io.BytesIO(xlsx_res.content))
    sheet = wb["Certificates"]
    assert sheet.max_row == 3
    assert sheet.cell(row=3, column=3).value == "Pending FDP"

    # PDF export
    pdf_res = client.get("/api/certificates/export/pdf", headers=headers_a)
    assert pdf_res.status_code == 200
    assert pdf_res.headers["content-type"] == "application/pdf"
    assert 'filename="certiflow_certificates.pdf"' in pdf_res.headers["content-disposition"]
    assert pdf_res.content.startswith(b"%PDF-")


def test_export_empty_results_and_invalid_sort_422(
    export_api_env: tuple[TestClient, sessionmaker[Session]],
) -> None:
    """Empty results return 200 valid files; invalid sort parameter returns 422."""
    client, _ = export_api_env
    _, token = _create_user_and_token(client, "Ada", "ada@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/api/certificates/export/csv", headers=headers).status_code == 200
    assert client.get("/api/certificates/export/xlsx", headers=headers).status_code == 200
    assert client.get("/api/certificates/export/pdf", headers=headers).status_code == 200

    assert client.get("/api/certificates/export/csv?sort=random", headers=headers).status_code == 422
    assert client.get("/api/certificates/export/xlsx?sort=random", headers=headers).status_code == 422
    assert client.get("/api/certificates/export/pdf?sort=random", headers=headers).status_code == 422


def _export_text(fmt: str, content: bytes) -> str:
    if fmt == "csv":
        rows = csv.reader(io.StringIO(content.decode("utf-8-sig")))
        return "\n".join(" ".join(row) for row in rows)
    if fmt == "xlsx":
        workbook = load_workbook(io.BytesIO(content), read_only=True)
        try:
            return "\n".join(
                " ".join(str(value) for value in row if value is not None)
                for row in workbook.active.iter_rows(values_only=True)
            )
        finally:
            workbook.close()
    with fitz.open(stream=content, filetype="pdf") as document:
        return "\n".join(page.get_text() for page in document)


def test_each_export_format_returns_filtered_content_for_every_filter(
    export_api_env: tuple[TestClient, sessionmaker[Session]],
) -> None:
    client, session_factory = export_api_env
    user_id, token = _create_user_and_token(client, "Alice", "filter-exports@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    with session_factory() as db:
        certificates = [
            Certificate(
                user_id=user_id,
                person_name="Alice",
                certificate_title="Python Workshop",
                organizer="Google",
                category="Workshop",
                file_path="uploads/workshop.pdf",
                verification_status="verified",
                created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            ),
            Certificate(
                user_id=user_id,
                person_name="Alice",
                certificate_title="Pending FDP",
                organizer="IEEE",
                category="FDP",
                file_path="uploads/fdp.pdf",
                verification_status="pending",
                created_at=datetime(2026, 2, 1, tzinfo=timezone.utc),
            ),
            Certificate(
                user_id=user_id,
                person_name="Alice",
                certificate_title="Rejected Cloud Bootcamp",
                organizer="Coursera",
                category="Bootcamp",
                file_path="uploads/bootcamp.pdf",
                verification_status="rejected",
                created_at=datetime(2026, 3, 1, tzinfo=timezone.utc),
            ),
        ]
        db.add_all(certificates)
        db.commit()
        for certificate in certificates:
            db.refresh(certificate)
        verified_id = certificates[0].id

    filters = [
        ("status", "status=verified", "Python Workshop", ("Pending FDP", "Rejected Cloud Bootcamp")),
        ("category", "category=FDP", "Pending FDP", ("Python Workshop", "Rejected Cloud Bootcamp")),
        ("search", "search=Coursera", "Rejected Cloud Bootcamp", ("Python Workshop", "Pending FDP")),
        ("sort", "sort=oldest", "Python Workshop", ()),
        (
            "single certificate",
            f"certificate_id={verified_id}",
            "Python Workshop",
            ("Pending FDP", "Rejected Cloud Bootcamp"),
        ),
    ]
    formats = {
        "csv": "text/csv",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pdf": "application/pdf",
    }

    for fmt, expected_content_type in formats.items():
        for filter_name, query, expected_title, excluded_titles in filters:
            response = client.get(
                f"/api/certificates/export/{fmt}?{query}",
                headers=headers,
            )
            assert response.status_code == 200, (fmt, filter_name, response.text)
            if fmt == "csv":
                assert response.headers["content-type"].startswith(expected_content_type)
            else:
                assert response.headers["content-type"] == expected_content_type
            assert response.content

            exported_text = _export_text(fmt, response.content)
            assert expected_title in exported_text, (fmt, filter_name, exported_text)
            for excluded_title in excluded_titles:
                assert excluded_title not in exported_text, (
                    fmt,
                    filter_name,
                    exported_text,
                )
            if filter_name == "sort":
                assert exported_text.index("Python Workshop") < exported_text.index("Pending FDP")
                assert exported_text.index("Pending FDP") < exported_text.index("Rejected Cloud Bootcamp")

