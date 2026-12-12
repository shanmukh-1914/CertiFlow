"""Certificate upload validation, secure file storage, and SQLite CRUD operations."""

import asyncio
import logging
import os
import re
import uuid
from pathlib import Path

import fitz

from dotenv import load_dotenv
from fastapi import HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import Certificate, User
from backend.schemas import CertificateResponse, CertificateReviewRequest, SemanticSearchResult
from backend.services.auth_service import ensure_user_owns_resource
from backend.services.certificate_validation_service import validate_certificate_content
from backend.services.vector_service import (
    VectorServiceError,
    delete_certificate_embedding,
    search_user_certificates,
    upsert_certificate_embedding,
)

load_dotenv()

logger = logging.getLogger(__name__)

MAX_UPLOAD_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB
READ_CHUNK_SIZE_BYTES = 64 * 1024  # 64 KB

ALLOWED_EXTENSIONS: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".jpg": {"image/jpeg", "image/pjpeg"},
    ".jpeg": {"image/jpeg", "image/pjpeg"},
    ".png": {"image/png"},
}


def get_upload_dir() -> Path:
    """Resolve and create the configured certificate upload directory."""
    configured = os.getenv("UPLOAD_DIR", "./backend/uploads").strip() or "./backend/uploads"
    upload_path = Path(configured).resolve()
    upload_path.mkdir(parents=True, exist_ok=True)
    return upload_path


def _sanitize_filename(raw_filename: str | None) -> str:
    """Strip directory components and unsafe characters from an uploaded filename."""
    basename = Path(raw_filename or "").name.strip()
    if not basename:
        return "certificate"
    cleaned = re.sub(r"[^A-Za-z0-9._ -]", "_", basename).strip(" .")
    return (cleaned or "certificate")[:255]


def _matches_magic_bytes(extension: str, content_prefix: bytes) -> bool:
    """Verify the uploaded file header matches its declared extension."""
    if extension == ".pdf":
        return content_prefix.startswith(b"%PDF-")
    if extension == ".png":
        return content_prefix.startswith(b"\x89PNG\r\n\x1a\n")
    if extension in {".jpg", ".jpeg"}:
        return content_prefix.startswith(b"\xff\xd8\xff")
    return False


async def _read_and_validate_file(upload_file: UploadFile) -> tuple[str, str, bytes]:
    """Validate filename, extension, MIME type, magic bytes, and 10 MB size limit."""
    safe_name = _sanitize_filename(upload_file.filename)
    extension = Path(safe_name).suffix.lower()

    if extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Unsupported file type for '{safe_name}'. "
                "Allowed formats: PDF, JPG, JPEG, and PNG."
            ),
        )

    content_type = (upload_file.content_type or "").split(";")[0].strip().lower()
    allowed_mimes = ALLOWED_EXTENSIONS[extension]
    if content_type and content_type not in allowed_mimes and content_type != "application/octet-stream":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid content type '{content_type}' for '{safe_name}'.",
        )

    chunks: list[bytes] = []
    total_size = 0
    while True:
        chunk = await upload_file.read(READ_CHUNK_SIZE_BYTES)
        if not chunk:
            break
        total_size += len(chunk)
        if total_size > MAX_UPLOAD_FILE_SIZE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"File '{safe_name}' exceeds the maximum allowed size of 10 MB.",
            )
        chunks.append(chunk)

    content = b"".join(chunks)
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File '{safe_name}' is empty.",
        )

    if not _matches_magic_bytes(extension, content[:16]):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"File '{safe_name}' does not match a valid {extension.lstrip('.').upper()} signature.",
        )

    return safe_name, extension, content


def to_certificate_response(certificate: Certificate) -> CertificateResponse:
    """Map a SQLAlchemy Certificate ORM instance to CertificateResponse."""
    return CertificateResponse(
        id=certificate.id,
        user_id=certificate.user_id,
        filename=certificate.certificate_title,
        person_name=certificate.person_name,
        certificate_title=certificate.certificate_title,
        custom_display_name=getattr(certificate, "custom_display_name", None),
        organizer=certificate.organizer,
        start_date=certificate.start_date,
        end_date=certificate.end_date,
        duration=certificate.duration,
        category=certificate.category,
        additional_details=certificate.additional_details,
        credential_id=certificate.credential_id,
        verification_url=certificate.verification_url,
        authenticity_verdict=certificate.authenticity_verdict,
        verification_status=certificate.verification_status,
        extraction_status=getattr(certificate, "extraction_status", "queued") or "queued",
        extraction_error=getattr(certificate, "extraction_error", None),
        created_at=certificate.created_at,
    )


async def upload_certificates_for_user(
    db: Session,
    current_user: User,
    files: list[UploadFile],
) -> tuple[list[Certificate], list[dict[str, str]]]:
    """Validate each file independently, persist valid certificates, and report rejected files."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please select at least one certificate file to upload.",
        )

    validated_items: list[tuple[str, str, bytes, str, object]] = []
    rejected_files: list[dict[str, str]] = []
    first_error: HTTPException | None = None

    for upload_file in files:
        filename = upload_file.filename or "file"
        try:
            safe_name, extension, content = await _read_and_validate_file(upload_file)
            extracted_text, fields = await asyncio.to_thread(
                validate_certificate_content, content, extension
            )
            validated_items.append((safe_name, extension, content, extracted_text, fields))
        except HTTPException as exc:
            if first_error is None:
                first_error = exc
            rejected_files.append({"filename": filename, "reason": str(exc.detail)})
        finally:
            await upload_file.close()

    if not validated_items:
        if first_error is not None:
            raise first_error
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="No valid certificates were uploaded.",
        )

    upload_dir = get_upload_dir()
    written_paths: list[Path] = []
    created_records: list[Certificate] = []

    try:
        for safe_name, extension, content, extracted_text, fields in validated_items:
            unique_filename = f"user_{current_user.id}_{uuid.uuid4().hex}{extension}"
            destination = (upload_dir / unique_filename).resolve()
            if not destination.is_relative_to(upload_dir):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Invalid storage path for uploaded file.",
                )

            destination.write_bytes(content)
            written_paths.append(destination)

            has_extracted = any(
                [
                    fields.person_name,
                    fields.certificate_title,
                    fields.organizer,
                    fields.start_date,
                    fields.end_date,
                    fields.duration,
                    fields.category,
                    fields.additional_details,
                ]
            )
            certificate = Certificate(
                user_id=current_user.id,
                person_name=fields.person_name or current_user.full_name,
                certificate_title=fields.certificate_title or safe_name,
                organizer=fields.organizer,
                start_date=fields.start_date,
                end_date=fields.end_date,
                duration=fields.duration,
                category=fields.category,
                additional_details=fields.additional_details,
                extraction_status="completed" if has_extracted else "queued",
                extraction_error=None,
                file_path=str(destination),
                verification_status="pending",
            )
            db.add(certificate)
            created_records.append(certificate)

        db.commit()
        for record in created_records:
            db.refresh(record)
        return created_records, rejected_files
    except Exception:
        db.rollback()
        for path in written_paths:
            path.unlink(missing_ok=True)
        raise


def list_user_certificates(db: Session, current_user: User) -> list[Certificate]:
    """Return all certificates owned by the authenticated user, newest first."""
    return list(
        db.scalars(
            select(Certificate)
            .where(Certificate.user_id == current_user.id)
            .order_by(Certificate.created_at.desc(), Certificate.id.desc())
        ).all()
    )


def get_owned_certificate(
    db: Session,
    current_user: User,
    certificate_id: int,
) -> Certificate:
    """Fetch a certificate by ID and enforce owner-only access."""
    certificate = db.get(Certificate, certificate_id)
    if certificate is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Certificate not found.",
        )
    ensure_user_owns_resource(current_user, certificate.user_id)
    return certificate


def get_owned_certificate_file(
    db: Session,
    current_user: User,
    certificate_id: int,
) -> tuple[Certificate, Path, str]:
    """Resolve an owned certificate's stored file path and MIME type safely."""
    certificate = get_owned_certificate(db, current_user, certificate_id)
    upload_dir = get_upload_dir()
    try:
        resolved = Path(certificate.file_path).resolve()
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Original certificate file is unavailable.",
        ) from exc

    if not resolved.is_relative_to(upload_dir) or not resolved.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Original certificate file is unavailable.",
        )

    ext = resolved.suffix.lower()
    mime_map = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
    }
    media_type = mime_map.get(ext, "application/octet-stream")
    return certificate, resolved, media_type


def render_certificate_thumbnail(file_path: Path, media_type: str) -> tuple[bytes, str]:
    """Return thumbnail bytes and MIME type (first-page PNG for PDFs, image bytes for images)."""
    if media_type != "application/pdf":
        return file_path.read_bytes(), media_type

    try:
        with fitz.open(file_path) as doc:
            if doc.page_count == 0:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Original certificate PDF has no pages.",
                )
            page = doc[0]
            pix = page.get_pixmap(matrix=fitz.Matrix(1.2, 1.2), alpha=False)
            return pix.tobytes("png"), "image/png"
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Unable to render PDF thumbnail.",
        ) from exc


def review_owned_certificate(
    db: Session,
    current_user: User,
    certificate_id: int,
    review_data: CertificateReviewRequest,
) -> Certificate:
    """Atomically update reviewed metadata, status, and ChromaDB index for an owned certificate."""
    certificate = get_owned_certificate(db, current_user, certificate_id)

    try:
        certificate.person_name = review_data.person_name
        certificate.certificate_title = review_data.certificate_title
        certificate.organizer = review_data.organizer
        certificate.start_date = review_data.start_date
        certificate.end_date = review_data.end_date
        certificate.duration = review_data.duration
        certificate.category = review_data.category
        certificate.additional_details = review_data.additional_details
        certificate.verification_status = review_data.verification_status

        db.commit()
        db.refresh(certificate)
    except Exception:
        db.rollback()
        raise

    try:
        if certificate.verification_status == "verified":
            upsert_certificate_embedding(certificate)
        else:
            delete_certificate_embedding(certificate.id)
    except VectorServiceError as exc:
        logger.warning(
            "Vector indexing failed for certificate_id=%s status=%s: %s",
            certificate.id,
            certificate.verification_status,
            exc,
        )

    return certificate


def delete_owned_certificate(
    db: Session,
    current_user: User,
    certificate_id: int,
) -> None:
    """Delete an owned certificate from ChromaDB, SQLite, and disk safely."""
    certificate = get_owned_certificate(db, current_user, certificate_id)
    stored_path = Path(certificate.file_path)
    upload_dir = get_upload_dir()

    try:
        db.delete(certificate)
        db.flush()
        delete_certificate_embedding(certificate_id)
        db.commit()
    except VectorServiceError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vector search index is temporarily unavailable. Certificate was not deleted.",
        ) from exc
    except Exception:
        db.rollback()
        raise

    try:
        resolved_file = stored_path.resolve()
        if resolved_file.is_relative_to(upload_dir) and resolved_file.is_file():
            resolved_file.unlink(missing_ok=True)
    except OSError as exc:
        logger.exception(
            "Certificate file cleanup failed after record deletion certificate_id=%s",
            certificate_id,
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Certificate was deleted, but its uploaded file could not be removed.",
        ) from exc


def reindex_verified_certificates(
    db: Session,
    user_id: int | None = None,
) -> dict[str, int]:
    """Reindex all verified certificates (optionally scoped to one user) into ChromaDB."""
    stmt = select(Certificate).where(Certificate.verification_status == "verified")
    if user_id is not None:
        stmt = stmt.where(Certificate.user_id == user_id)

    verified_certs = list(db.scalars(stmt.order_by(Certificate.id.asc())).all())
    for cert in verified_certs:
        upsert_certificate_embedding(cert)

    return {"indexed_count": len(verified_certs)}


def semantic_search_owned_certificates(
    db: Session,
    current_user: User,
    query: str,
    limit: int = 10,
) -> list[SemanticSearchResult]:
    """Search ChromaDB for current_user's verified certificates and hydrate from SQLite."""
    matches = search_user_certificates(
        user_id=current_user.id,
        query=query,
        limit=limit,
    )
    if not matches:
        return []

    matched_ids = [int(item["certificate_id"]) for item in matches if "certificate_id" in item]
    if not matched_ids:
        return []

    owned_verified = list(
        db.scalars(
            select(Certificate).where(
                Certificate.id.in_(matched_ids),
                Certificate.user_id == current_user.id,
                Certificate.verification_status == "verified",
            )
        ).all()
    )
    by_id = {cert.id: cert for cert in owned_verified}

    results: list[SemanticSearchResult] = []
    for item in matches:
        cert_id = int(item["certificate_id"])
        cert = by_id.get(cert_id)
        if cert is None:
            continue
        results.append(
            SemanticSearchResult(
                certificate_id=cert.id,
                certificate_title=cert.certificate_title,
                custom_display_name=getattr(cert, "custom_display_name", None),
                person_name=cert.person_name,
                organizer=cert.organizer,
                category=cert.category,
                duration=cert.duration,
                start_date=cert.start_date,
                end_date=cert.end_date,
                verification_status=cert.verification_status,
                similarity_score=float(item.get("score", 0.0)),
                ranking_score=min(1.0, max(0.0, float(item.get("ranking_score", item.get("score", 0.0))))),
            )
        )

    return results

