"""Unit tests for Phase 12 Step 2: certificate export service (CSV, XLSX, PDF)."""

import csv
import io
from collections.abc import Generator
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from openpyxl import load_workbook
from sqlalchemy.orm import Session, sessionmaker

from backend.database import create_db_engine
from backend.init_db import init_db
from backend.models import Certificate, User
from backend.services.export_service import (
    EXPORT_HEADERS,
    generate_csv,
    generate_pdf,
    generate_single_certificate_pdf,
    generate_xlsx,
    get_filtered_certificates,
)


@pytest.fixture()
def export_db(tmp_path: Path) -> Generator[tuple[Session, int, int], None, None]:
    """Create an isolated SQLite DB with two users and sample certificates."""
    db_file = tmp_path / "test_export.db"
    test_engine = create_db_engine(f"sqlite:///{db_file.as_posix()}", echo=False)
    init_db(test_engine)

    testing_session_local = sessionmaker(
        bind=test_engine,
        class_=Session,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
    db = testing_session_local()

    user_a = User(full_name="Alice", email="alice@example.com", password_hash="hash_a")
    user_b = User(full_name="Bob", email="bob@example.com", password_hash="hash_b")
    db.add_all([user_a, user_b])
    db.commit()
    db.refresh(user_a)
    db.refresh(user_b)

    now = datetime.now(timezone.utc)
    certs = [
        Certificate(
            user_id=user_a.id,
            person_name="Alice",
            certificate_title="Python Workshop",
            organizer="Google",
            start_date=date(2026, 1, 10),
            end_date=date(2026, 1, 12),
            duration="3 days",
            category="Workshop",
            file_path="backend/uploads/secret_path_1.pdf",
            verification_status="verified",
            created_at=now - timedelta(days=2),
        ),
        Certificate(
            user_id=user_a.id,
            person_name="=cmd|' /C calc'!A0",
            certificate_title="+SUM(1,2)",
            organizer="-TestOrg",
            category="FDP",
            file_path="backend/uploads/secret_path_2.pdf",
            verification_status="pending",
            created_at=now - timedelta(days=1),
        ),
        Certificate(
            user_id=user_b.id,
            person_name="Bob",
            certificate_title="Bob Private Cert",
            organizer="PrivateOrg",
            file_path="backend/uploads/secret_bob.pdf",
            verification_status="verified",
            created_at=now,
        ),
    ]
    db.add_all(certs)
    db.commit()

    try:
        yield db, user_a.id, user_b.id
    finally:
        db.close()
        test_engine.dispose()


def test_get_filtered_certificates_user_isolation_and_filters(
    export_db: tuple[Session, int, int],
) -> None:
    """get_filtered_certificates enforces user_id isolation and applies status, category, search, sort."""
    db, user_a_id, _ = export_db

    all_a = get_filtered_certificates(db, user_id=user_a_id)
    assert len(all_a) == 2
    assert all_a[0].certificate_title == "+SUM(1,2)"  # newest first

    oldest_a = get_filtered_certificates(db, user_id=user_a_id, sort="oldest")
    assert oldest_a[0].certificate_title == "Python Workshop"

    verified_a = get_filtered_certificates(db, user_id=user_a_id, status="verified")
    assert len(verified_a) == 1
    assert verified_a[0].certificate_title == "Python Workshop"

    search_org = get_filtered_certificates(db, user_id=user_a_id, search="google")
    assert len(search_org) == 1
    assert search_org[0].organizer == "Google"

    cat_a = get_filtered_certificates(db, user_id=user_a_id, category="FDP")
    assert len(cat_a) == 1


def test_generate_csv_headers_bom_and_formula_injection_protection(
    export_db: tuple[Session, int, int],
) -> None:
    """CSV output includes UTF-8 BOM, exact headers, formula neutralization, and no file_path."""
    db, user_a_id, _ = export_db
    certs = get_filtered_certificates(db, user_id=user_a_id, sort="oldest")

    csv_bytes = generate_csv(certs)
    assert csv_bytes.startswith(b"\xef\xbb\xbf")  # UTF-8 BOM

    decoded = csv_bytes.decode("utf-8-sig")
    assert "secret_path_1.pdf" not in decoded
    rows = list(csv.reader(io.StringIO(decoded)))
    assert rows[0] == EXPORT_HEADERS
    assert len(rows) == 3

    # Formula injection cells prefixed with apostrophe
    assert rows[2][1].startswith("'=")
    assert rows[2][2].startswith("'+")
    assert rows[2][3].startswith("'-")


def test_generate_xlsx_workbook_content_and_formula_protection(
    export_db: tuple[Session, int, int],
) -> None:
    """XLSX output is a valid workbook with heading, headers, sanitized cells, and no secrets."""
    db, user_a_id, _ = export_db
    certs = get_filtered_certificates(db, user_id=user_a_id, sort="oldest")

    xlsx_bytes = generate_xlsx(certs)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    sheet = wb["Certificates"]

    assert sheet.cell(row=1, column=1).value == "CertiFlow Certificate Report"
    headers = [sheet.cell(row=2, column=i).value for i in range(1, len(EXPORT_HEADERS) + 1)]
    assert headers == EXPORT_HEADERS
    assert sheet.cell(row=3, column=3).value == "Python Workshop"
    assert str(sheet.cell(row=4, column=2).value).startswith("'=")


def test_generate_pdf_returns_valid_non_empty_pdf_and_handles_empty(
    export_db: tuple[Session, int, int],
) -> None:
    """PDF generation returns valid %PDF bytes for both populated and empty certificate lists."""
    db, user_a_id, _ = export_db
    certs = get_filtered_certificates(db, user_id=user_a_id)

    pdf_bytes = generate_pdf(certs)
    assert pdf_bytes.startswith(b"%PDF-")
    assert len(pdf_bytes) > 500

    empty_pdf = generate_pdf([])
    assert empty_pdf.startswith(b"%PDF-")
    assert generate_csv([]).decode("utf-8-sig").splitlines() == [",".join(EXPORT_HEADERS)]
    empty_wb = load_workbook(io.BytesIO(generate_xlsx([])))
    assert empty_wb["Certificates"].max_row == 2


def test_pdf_exports_escape_markup_in_certificate_fields(
    export_db: tuple[Session, int, int],
) -> None:
    db, user_a_id, _ = export_db
    certificate = Certificate(
        user_id=user_a_id,
        person_name="Alice",
        certificate_title="<script>alert(1)</script>",
        custom_display_name="<script>alert(1)</script>",
        file_path="backend/uploads/markup.pdf",
        verification_status="verified",
    )

    report_pdf = generate_pdf([certificate])
    single_pdf = generate_single_certificate_pdf(certificate)

    assert report_pdf.startswith(b"%PDF-")
    assert single_pdf.startswith(b"%PDF-")
    assert len(report_pdf) > 500
    assert len(single_pdf) > 500

