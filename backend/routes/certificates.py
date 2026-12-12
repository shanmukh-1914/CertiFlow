"""Certificate upload, listing, retrieval, and deletion API routes."""

import logging
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, Query, Request, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.database import SessionLocal, get_db
from backend.models import Certificate, CertificateAuthenticityCheck, User, utc_now
from backend.services.rate_limit_service import rate_limit
from backend.schemas import (
    CertificateAIExtractionResponse,
    AuthenticityIssuerResponse,
    AuthenticityVerifyRequest,
    CertificateAuthenticityResponse,
    CertificateRenameRequest,
    CertificateResponse,
    CertificateReviewRequest,
    CertificateTextExtractionResponse,
    CertificateUploadResponse,
    MessageResponse,
    ReindexResponse,
    SemanticSearchRequest,
    SemanticSearchResponse,
)
from backend.services.auth_service import get_current_user
from backend.services.certificate_service import (
    delete_owned_certificate,
    get_owned_certificate,
    get_owned_certificate_file,
    list_user_certificates,
    reindex_verified_certificates,
    render_certificate_thumbnail,
    review_owned_certificate,
    semantic_search_owned_certificates,
    to_certificate_response,
    upload_certificates_for_user,
)
from backend.services.export_service import (
    build_single_certificate_filename,
    generate_csv,
    generate_pdf,
    generate_single_certificate_csv,
    generate_single_certificate_pdf,
    generate_single_certificate_xlsx,
    generate_xlsx,
    get_filtered_certificates,
)
from backend.services.vector_service import VectorServiceError
from backend.services.groq_service import (
    EmptyCertificateTextError,
    GroqAPIError,
    GroqAuthenticationError,
    GroqConfigurationError,
    GroqMalformedResponseError,
    GroqRateLimitError,
    extract_certificate_fields_with_groq,
)
from backend.services.ocr_service import (
    EmptyOrCorruptedFileError,
    OCRDependencyError,
    TextExtractionError,
    UnsupportedFileTypeError,
    extract_text_from_file,
)
from backend.services.authenticity.issuers.adapters import ISSUER_ADAPTERS
from backend.services.authenticity.service import (
    authenticity_enabled,
    run_authenticity_check,
)

router = APIRouter(prefix="/api/certificates", tags=["Certificates"])
authenticity_router = APIRouter(tags=["Authenticity"])
logger = logging.getLogger(__name__)


def _create_queued_authenticity_check(
    db: Session,
    certificate_id: int,
) -> CertificateAuthenticityCheck:
    check = CertificateAuthenticityCheck(
        certificate_id=certificate_id,
        verdict="unverifiable",
        confidence=0.0,
        method="none",
        summary="Authenticity verification is queued.",
        status="queued",
        checked_at=utc_now(),
    )
    db.add(check)
    certificate = db.get(Certificate, certificate_id)
    if certificate is not None:
        certificate.authenticity_verdict = check.status
    db.commit()
    db.refresh(check)
    return check


def _run_authenticity_check_background(
    certificate_id: int,
    check_id: int | None = None,
    credential_id_override: str | None = None,
    url_override: str | None = None,
    ocr_text: str | None = None,
) -> None:
    """Run authenticity work in a separate session from request/extraction sessions."""
    db = SessionLocal()
    try:
        if check_id is None:
            if not authenticity_enabled():
                return
            certificate = db.get(Certificate, certificate_id)
            if certificate is None:
                logger.warning(
                    "Automatic authenticity check skipped; certificate_id=%s was not found.",
                    certificate_id,
                )
                return
            check = _create_queued_authenticity_check(db, certificate_id)
            check_id = check.id

        run_authenticity_check(
            db,
            certificate_id,
            credential_id_override,
            url_override,
            _check_id=check_id,
            _ocr_text=ocr_text,
        )
    except Exception as exc:
        logger.error(
            "Authenticity background worker failed certificate_id=%s error_type=%s",
            certificate_id,
            exc.__class__.__name__,
        )
    finally:
        db.close()


def _authenticity_verify_rate_limit(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> None:
    rate_limit(
        "authenticity_verify",
        max_requests=10,
        window_seconds=60,
        identity=f"user:{current_user.id}",
    )(request)


def _apply_extracted_fields_to_record(record, extracted) -> None:
    """Apply validated Groq extraction fields onto a Certificate ORM record without altering verification_status."""
    from datetime import date as date_type

    if extracted.person_name:
        record.person_name = extracted.person_name
    if extracted.certificate_title:
        record.certificate_title = extracted.certificate_title
    if extracted.organizer is not None:
        record.organizer = extracted.organizer
    if extracted.start_date:
        if isinstance(extracted.start_date, date_type):
            record.start_date = extracted.start_date
        else:
            try:
                record.start_date = date_type.fromisoformat(str(extracted.start_date))
            except ValueError:
                pass
    if extracted.end_date:
        if isinstance(extracted.end_date, date_type):
            record.end_date = extracted.end_date
        else:
            try:
                record.end_date = date_type.fromisoformat(str(extracted.end_date))
            except ValueError:
                pass
    if extracted.duration is not None:
        record.duration = extracted.duration
    if extracted.category is not None:
        record.category = extracted.category
    if extracted.additional_details is not None:
        record.additional_details = extracted.additional_details


def _extract_single_certificate(cert_id: int) -> None:
    """Run OCR and Groq extraction for one certificate unless already completed."""
    import logging
    import time
    from backend.database import SessionLocal
    from backend.models import Certificate

    logger = logging.getLogger("certiflow.extraction")
    t_start = time.perf_counter()
    db = SessionLocal()
    try:
        record = db.query(Certificate).filter(Certificate.id == cert_id).first()
        if not record:
            return
        if record.extraction_status == "completed":
            db.close()
            _run_authenticity_check_background(cert_id)
            return
        record.extraction_status = "processing"
        record.extraction_error = None
        db.commit()

        t_ocr_start = time.perf_counter()
        ocr_result = extract_text_from_file(record.file_path)
        ocr_ms = (time.perf_counter() - t_ocr_start) * 1000.0

        t_groq_start = time.perf_counter()
        extracted = extract_certificate_fields_with_groq(ocr_result.text)
        groq_ms = (time.perf_counter() - t_groq_start) * 1000.0

        t_db_start = time.perf_counter()
        _apply_extracted_fields_to_record(record, extracted)
        record.extraction_status = "completed"
        record.extraction_error = None
        db.commit()
        db_ms = (time.perf_counter() - t_db_start) * 1000.0
        total_ms = (time.perf_counter() - t_start) * 1000.0
        logger.info(
            "Extraction completed cert_id=%s ocr_ms=%.1f groq_ms=%.1f db_ms=%.1f total_ms=%.1f",
            cert_id,
            ocr_ms,
            groq_ms,
            db_ms,
            total_ms,
        )
        db.close()
        _run_authenticity_check_background(cert_id, ocr_text=ocr_result.text)
    except Exception as exc:
        db.rollback()
        try:
            record = db.query(Certificate).filter(Certificate.id == cert_id).first()
            if record:
                record.extraction_status = "failed"
                record.extraction_error = str(exc)[:500]
                db.commit()
        except Exception:
            db.rollback()
    finally:
        db.close()


def _run_batch_extraction(certificate_ids: list[int]) -> None:
    """Process uploaded certificates using controlled concurrency (default max 3 workers)."""
    import os
    from concurrent.futures import ThreadPoolExecutor

    if not certificate_ids:
        return
    try:
        max_workers = int(os.getenv("EXTRACTION_MAX_WORKERS", "3"))
    except ValueError:
        max_workers = 3
    max_workers = max(1, min(4, max_workers))
    workers = min(max_workers, len(certificate_ids))
    if workers == 1:
        for cid in certificate_ids:
            _extract_single_certificate(cid)
        return
    with ThreadPoolExecutor(max_workers=workers) as executor:
        list(executor.map(_extract_single_certificate, certificate_ids))


@router.post(
    "/upload",
    response_model=CertificateUploadResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(rate_limit("certificates_upload", max_requests=10, window_seconds=60))],
    summary="Upload one or more certificates",
    description="Accepts PDF, JPG, JPEG, and PNG files (max 10 MB each) for the authenticated user.",
)
async def upload_certificates(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(..., description="One or more certificate files."),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateUploadResponse:
    """Validate, store, and queue automatic OCR/AI extraction for uploaded certificates."""
    records, rejected_files = await upload_certificates_for_user(
        db=db, current_user=current_user, files=files
    )
    if records:
        background_tasks.add_task(_run_batch_extraction, [record.id for record in records])
    items = [to_certificate_response(record) for record in records]
    noun = "certificate" if len(items) == 1 else "certificates"
    message = f"Successfully uploaded {len(items)} {noun}."
    if rejected_files:
        message = (
            f"Uploaded {len(items)} {noun}; "
            f"{len(rejected_files)} file(s) rejected as not supported."
        )
    return CertificateUploadResponse(
        message=message,
        uploaded_count=len(items),
        certificates=items,
        rejected_files=rejected_files,
    )


@router.get(
    "/",
    response_model=list[CertificateResponse],
    status_code=status.HTTP_200_OK,
    summary="List user certificates",
    description="Returns all certificates uploaded by the authenticated user.",
)
def get_my_certificates(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CertificateResponse]:
    """List certificates owned by the authenticated user."""
    records = list_user_certificates(db=db, current_user=current_user)
    return [to_certificate_response(record) for record in records]


@router.get(
    "/analytics",
    status_code=status.HTTP_200_OK,
    summary="Get certificate analytics for current user",
    description="Returns KPI counts and recent certificates for the authenticated user.",
)
def get_my_certificate_analytics(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Compute real-time certificate KPIs and recent activity scoped strictly to the authenticated user."""
    from backend.models import Certificate

    certs = (
        db.query(Certificate)
        .filter(Certificate.user_id == current_user.id)
        .order_by(Certificate.created_at.desc())
        .all()
    )

    total = len(certs)
    verified = sum(1 for c in certs if c.verification_status == "verified")
    pending = sum(1 for c in certs if c.verification_status == "pending")
    rejected = sum(1 for c in certs if c.verification_status == "rejected")

    recent = [
        {
            "id": c.id,
            "certificate_title": c.certificate_title or "Untitled Certificate",
            "custom_display_name": getattr(c, "custom_display_name", None),
            "person_name": c.person_name or "Not Available",
            "category": c.category or "Other",
            "created_at": c.created_at.isoformat() if c.created_at else None,
            "verification_status": c.verification_status or "pending",
        }
        for c in certs[:5]
    ]

    return {
        "total_certificates": total,
        "verified_certificates": verified,
        "pending_certificates": pending,
        "rejected_certificates": rejected,
        "recent_certificates": recent,
    }


@router.get(
    "/export/csv",
    status_code=status.HTTP_200_OK,
    summary="Export certificates as CSV",
    description="Downloads the authenticated user's filtered certificates as a UTF-8 CSV file.",
)
def export_certificates_csv(
    certificate_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    sort: Literal["newest", "oldest"] = Query(default="newest"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export filtered certificates (or a single verified certificate) as CSV."""
    if certificate_id is not None:
        record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
        if (record.verification_status or "").lower() != "verified":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Certificate is not approved yet.",
            )
        filename = build_single_certificate_filename(record, "csv")
        payload = generate_single_certificate_csv(record)
        return Response(
            content=payload,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    records = get_filtered_certificates(
        db=db,
        user_id=current_user.id,
        status=status_filter,
        category=category,
        search=search,
        sort=sort,
    )
    payload = generate_csv(records)
    return Response(
        content=payload,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="certiflow_certificates.csv"'},
    )


@router.get(
    "/export/xlsx",
    status_code=status.HTTP_200_OK,
    summary="Export certificates as Excel (.xlsx)",
    description="Downloads the authenticated user's filtered certificates as an Excel workbook.",
)
def export_certificates_xlsx(
    certificate_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    sort: Literal["newest", "oldest"] = Query(default="newest"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export filtered certificates (or a single verified certificate) as XLSX."""
    if certificate_id is not None:
        record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
        if (record.verification_status or "").lower() != "verified":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Certificate is not approved yet.",
            )
        filename = build_single_certificate_filename(record, "xlsx")
        payload = generate_single_certificate_xlsx(record)
        return Response(
            content=payload,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    records = get_filtered_certificates(
        db=db,
        user_id=current_user.id,
        status=status_filter,
        category=category,
        search=search,
        sort=sort,
    )
    payload = generate_xlsx(records)
    return Response(
        content=payload,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="certiflow_certificates.xlsx"'},
    )


@router.get(
    "/export/pdf",
    status_code=status.HTTP_200_OK,
    summary="Export certificates as PDF",
    description="Downloads the authenticated user's filtered certificates as a formatted PDF report.",
)
def export_certificates_pdf(
    certificate_id: int | None = Query(default=None, ge=1),
    status_filter: str | None = Query(default=None, alias="status"),
    category: str | None = Query(default=None),
    search: str | None = Query(default=None, max_length=200),
    sort: Literal["newest", "oldest"] = Query(default="newest"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Export filtered certificates (or a single verified certificate) as PDF."""
    if certificate_id is not None:
        record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
        if (record.verification_status or "").lower() != "verified":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Certificate is not approved yet.",
            )
        filename = build_single_certificate_filename(record, "pdf")
        payload = generate_single_certificate_pdf(record)
        return Response(
            content=payload,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    records = get_filtered_certificates(
        db=db,
        user_id=current_user.id,
        status=status_filter,
        category=category,
        search=search,
        sort=sort,
    )
    payload = generate_pdf(records)
    return Response(
        content=payload,
        media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="certiflow_certificates.pdf"'},
    )


@router.get(
    "/{certificate_id}/details",
    response_model=CertificateResponse,
    status_code=status.HTTP_200_OK,
    summary="Get approved certificate details",
    description="Returns full details only for verified certificates owned by the authenticated user.",
)
def get_verified_certificate_details(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateResponse:
    """Enforce verified-only access for the Certificate Details view."""
    record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
    if (record.verification_status or "").lower() != "verified":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Certificate is not approved yet.",
        )
    return to_certificate_response(record)


@router.get(
    "/{certificate_id}",
    response_model=CertificateResponse,
    status_code=status.HTTP_200_OK,
    summary="Get certificate details",
    description="Returns metadata for a specific certificate owned by the authenticated user.",
)
def get_certificate_detail(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateResponse:
    """Return a single certificate if owned by the current user."""
    record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
    return to_certificate_response(record)


@router.get(
    "/{certificate_id}/file",
    status_code=status.HTTP_200_OK,
    summary="View original certificate file",
    description="Streams the original uploaded PDF/image for an owned certificate.",
)
def get_certificate_file(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Serve the original uploaded certificate file inline after ownership verification."""
    _, file_path, media_type = get_owned_certificate_file(
        db=db,
        current_user=current_user,
        certificate_id=certificate_id,
    )
    return Response(
        content=file_path.read_bytes(),
        media_type=media_type,
        headers={"Content-Disposition": "inline"},
    )


@router.get(
    "/{certificate_id}/thumbnail",
    status_code=status.HTTP_200_OK,
    summary="Get certificate thumbnail",
    description="Returns an image thumbnail (first-page PNG for PDFs) for an owned certificate.",
)
def get_certificate_thumbnail(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    """Serve a thumbnail preview for an owned certificate."""
    _, file_path, media_type = get_owned_certificate_file(
        db=db,
        current_user=current_user,
        certificate_id=certificate_id,
    )
    thumb_bytes, thumb_mime = render_certificate_thumbnail(file_path, media_type)
    return Response(
        content=thumb_bytes,
        media_type=thumb_mime,
        headers={"Content-Disposition": "inline"},
    )


@router.patch(
    "/{certificate_id}/rename",
    response_model=CertificateResponse,
    status_code=status.HTTP_200_OK,
    summary="Rename certificate display name",
    description="Updates the user-defined custom_display_name without modifying extracted certificate_title or files.",
)
def rename_certificate(
    certificate_id: int,
    payload: CertificateRenameRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateResponse:
    """Persist a custom display name for an owned certificate."""
    record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
    record.custom_display_name = payload.custom_display_name
    db.commit()
    db.refresh(record)
    return to_certificate_response(record)


@router.delete(
    "/{certificate_id}",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Delete a certificate",
    description="Deletes an owned certificate record and removes its stored file.",
)
def delete_certificate(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    """Delete a certificate owned by the current user."""
    delete_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
    return MessageResponse(message="Certificate deleted successfully.")


@router.put(
    "/{certificate_id}/review",
    response_model=CertificateResponse,
    status_code=status.HTTP_200_OK,
    summary="Review and verify or reject a certificate",
    description="Updates reviewed certificate metadata and sets verification_status to verified or rejected.",
)
def review_certificate(
    certificate_id: int,
    payload: CertificateReviewRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateResponse:
    """Persist user-reviewed metadata and explicit verification decision."""
    updated = review_owned_certificate(
        db=db,
        current_user=current_user,
        certificate_id=certificate_id,
        review_data=payload,
    )
    return to_certificate_response(updated)


@router.post(
    "/{certificate_id}/authenticity/verify",
    response_model=CertificateAuthenticityResponse,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_authenticity_verify_rate_limit)],
    summary="Queue certificate authenticity verification",
    description=(
        "Queues an issuer-backed check for an owned certificate. Optional credential values "
        "override identifiers found in the uploaded document."
    ),
)
def verify_certificate_authenticity(
    certificate_id: int,
    payload: AuthenticityVerifyRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateAuthenticityResponse:
    """Create a queued check and run issuer verification in a separate database session."""
    if not authenticity_enabled():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Certificate authenticity verification is disabled.",
        )

    certificate = get_owned_certificate(db, current_user, certificate_id)
    check = _create_queued_authenticity_check(db, certificate.id)
    background_tasks.add_task(
        _run_authenticity_check_background,
        certificate.id,
        check.id,
        payload.credential_id,
        str(payload.verification_url) if payload.verification_url else None,
    )
    return CertificateAuthenticityResponse.model_validate(check)


@router.get(
    "/{certificate_id}/authenticity",
    response_model=CertificateAuthenticityResponse,
    status_code=status.HTTP_200_OK,
    summary="Get latest certificate authenticity check",
    description="Returns the newest authenticity check for an owned certificate.",
)
def get_certificate_authenticity(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateAuthenticityResponse:
    """Return the most recent authenticity check for a certificate owned by the caller."""
    certificate = get_owned_certificate(db, current_user, certificate_id)
    check = db.scalar(
        select(CertificateAuthenticityCheck)
        .where(CertificateAuthenticityCheck.certificate_id == certificate.id)
        .order_by(
            CertificateAuthenticityCheck.checked_at.desc(),
            CertificateAuthenticityCheck.id.desc(),
        )
        .limit(1)
    )
    if check is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No authenticity check exists for this certificate.",
        )
    return CertificateAuthenticityResponse.model_validate(check)


@router.get(
    "/{certificate_id}/authenticity/history",
    response_model=list[CertificateAuthenticityResponse],
    status_code=status.HTTP_200_OK,
    summary="List certificate authenticity history",
    description="Returns all authenticity checks for an owned certificate, newest first.",
)
def get_certificate_authenticity_history(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[CertificateAuthenticityResponse]:
    """Return all persisted authenticity checks in newest-first order."""
    certificate = get_owned_certificate(db, current_user, certificate_id)
    checks = db.scalars(
        select(CertificateAuthenticityCheck)
        .where(CertificateAuthenticityCheck.certificate_id == certificate.id)
        .order_by(
            CertificateAuthenticityCheck.checked_at.desc(),
            CertificateAuthenticityCheck.id.desc(),
        )
    ).all()
    return [CertificateAuthenticityResponse.model_validate(check) for check in checks]


@authenticity_router.get(
    "/api/authenticity/issuers",
    response_model=list[AuthenticityIssuerResponse],
    status_code=status.HTTP_200_OK,
    summary="List supported certificate issuers",
    description="Lists issuer adapters currently supported by CertiFlow without contacting them.",
)
def get_supported_authenticity_issuers() -> list[AuthenticityIssuerResponse]:
    """Return public help text for configured issuer adapters."""
    issuers: list[AuthenticityIssuerResponse] = []
    for adapter in ISSUER_ADAPTERS:
        example_url = adapter.build_verification_url("EXAMPLE-CREDENTIAL-ID")
        if example_url and not adapter.matches_url(example_url):
            example_url = None
        issuers.append(
            AuthenticityIssuerResponse(
                key=adapter.key,
                display_name=adapter.display_name,
                example_url=example_url,
            )
        )
    return issuers


@router.post(
    "/{certificate_id}/extract-text",
    response_model=CertificateTextExtractionResponse,
    status_code=status.HTTP_200_OK,
    summary="Extract text from an uploaded certificate",
    description="Extracts raw text using PyMuPDF and/or Tesseract OCR for an owned certificate.",
)
def extract_certificate_text(
    certificate_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateTextExtractionResponse:
    """Extract text from an uploaded certificate owned by the authenticated user."""
    record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
    try:
        result = extract_text_from_file(record.file_path)
    except (UnsupportedFileTypeError, EmptyOrCorruptedFileError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except OCRDependencyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except TextExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    return CertificateTextExtractionResponse(
        certificate_id=record.id,
        filename=record.certificate_title,
        extraction_method=result.method,
        page_count=result.page_count,
        character_count=result.character_count,
        extracted_text=result.text,
    )


@router.post(
    "/{certificate_id}/extract-ai",
    response_model=CertificateAIExtractionResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("certificates_extract_ai", max_requests=10, window_seconds=60))],
    summary="Extract structured certificate fields with Groq AI",
    description="Extracts raw text and uses Groq AI to return structured fields for user review.",
)
def extract_certificate_ai_fields(
    certificate_id: int,
    force: bool = Query(default=False, description="Force re-extraction even if already completed."),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> CertificateAIExtractionResponse:
    """Run OCR/PDF text extraction followed by Groq structured extraction without auto-verifying."""
    record = get_owned_certificate(db=db, current_user=current_user, certificate_id=certificate_id)
    if record.extraction_status == "completed" and not force:
        return CertificateAIExtractionResponse(
            certificate_id=record.id,
            filename=record.certificate_title,
            verification_status=record.verification_status,
            extraction_method="cached",
            character_count=0,
            extracted_data={
                "person_name": record.person_name,
                "certificate_title": record.certificate_title,
                "organizer": record.organizer,
                "start_date": record.start_date.isoformat() if record.start_date else None,
                "end_date": record.end_date.isoformat() if record.end_date else None,
                "duration": record.duration,
                "category": record.category,
                "additional_details": record.additional_details,
            },
        )
    try:
        ocr_result = extract_text_from_file(record.file_path)
        extracted_data = extract_certificate_fields_with_groq(ocr_result.text)
    except (UnsupportedFileTypeError, EmptyOrCorruptedFileError, EmptyCertificateTextError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except (OCRDependencyError, GroqConfigurationError, GroqAuthenticationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except GroqRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except (GroqMalformedResponseError, GroqAPIError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
    except TextExtractionError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=str(exc),
        ) from exc

    return CertificateAIExtractionResponse(
        certificate_id=record.id,
        filename=record.certificate_title,
        verification_status=record.verification_status,
        extraction_method=ocr_result.method,
        extracted_data=extracted_data,
    )


@router.post(
    "/semantic-search",
    response_model=SemanticSearchResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(rate_limit("certificates_semantic_search", max_requests=30, window_seconds=60))],
    summary="Semantic search over verified certificates",
    description="Searches the authenticated user's verified certificates using natural language.",
)
def semantic_search_certificates(
    payload: SemanticSearchRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SemanticSearchResponse:
    """Run semantic search scoped strictly to the authenticated user's verified certificates."""
    try:
        results = semantic_search_owned_certificates(
            db=db,
            current_user=current_user,
            query=payload.query,
            limit=payload.limit,
        )
    except VectorServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Semantic search is temporarily unavailable.",
        ) from exc

    return SemanticSearchResponse(
        query=payload.query,
        total_results=len(results),
        results=results,
    )


@router.post(
    "/reindex",
    response_model=ReindexResponse,
    status_code=status.HTTP_200_OK,
    summary="Reindex verified certificates",
    description="Rebuilds ChromaDB vector embeddings for the authenticated user's verified certificates.",
)
def reindex_my_certificates(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ReindexResponse:
    """Reindex only the authenticated user's verified certificates into ChromaDB."""
    try:
        result = reindex_verified_certificates(db=db, user_id=current_user.id)
    except VectorServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Vector search index is temporarily unavailable.",
        ) from exc

    return ReindexResponse(
        message="Verified certificates reindexed successfully.",
        indexed_count=result["indexed_count"],
    )

