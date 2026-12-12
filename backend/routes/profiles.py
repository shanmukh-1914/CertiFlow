"""Authenticated public-profile settings and safe public profile endpoints."""

import io
import os
import re
import textwrap
from pathlib import Path
from urllib.parse import urlsplit

import qrcode
from fastapi import APIRouter, Depends, HTTPException, Response, status
from PIL import Image, ImageDraw, ImageFont
from qrcode.constants import ERROR_CORRECT_M
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from backend.database import get_db
from backend.models import Certificate, User
from backend.schemas import (
    ProfileVisibilityRequest,
    PublicCertificateResponse,
    PublicProfileResponse,
    PublicProfileSettingsResponse,
)
from backend.services.auth_service import generate_unique_public_slug, get_current_user
from backend.services.authenticity.issuers.adapters import ISSUER_ADAPTERS
from backend.services.authenticity.issuers.registry import get_allowlisted_hosts
from backend.services.certificate_service import get_upload_dir, render_certificate_thumbnail
from backend.services.rate_limit_service import rate_limit

router = APIRouter(prefix="/api/profile", tags=["Public profiles"])
public_router = APIRouter(prefix="/api/public/profiles", tags=["Public profiles"])

_PUBLIC_CERTIFICATE_VERDICTS = ("authentic", "unverifiable")
_ISSUER_NAMES = {adapter.key: adapter.display_name for adapter in ISSUER_ADAPTERS}


def _profile_url(public_slug: str) -> str:
    base_url = (
        os.getenv("PUBLIC_PROFILE_BASE_URL", "http://127.0.0.1:5500")
        .strip()
        .rstrip("/")
    )
    if not base_url:
        raise RuntimeError("PUBLIC_PROFILE_BASE_URL must not be empty.")
    return f"{base_url}/profile.html?u={public_slug}"


def _new_qr(profile_url: str) -> Image.Image:
    qr = qrcode.QRCode(
        version=None,
        error_correction=ERROR_CORRECT_M,
        box_size=10,
        border=4,
    )
    qr.add_data(profile_url)
    qr.make(fit=True)
    return qr.make_image(fill_color="#081329", back_color="#FFFFFF").convert("RGB")


def _png_response(image: Image.Image, *, disposition: str | None = None) -> Response:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    headers = {"Cache-Control": "private, no-store"}
    if disposition:
        headers["Content-Disposition"] = disposition
    return Response(content=buffer.getvalue(), media_type="image/png", headers=headers)


def _certificate_counts(db: Session, user_id: int) -> tuple[int, int]:
    authentic_count = db.scalar(
        select(func.count(Certificate.id)).where(
            Certificate.user_id == user_id,
            Certificate.verification_status == "verified",
            Certificate.authenticity_verdict == "authentic",
        )
    )
    self_declared_count = db.scalar(
        select(func.count(Certificate.id)).where(
            Certificate.user_id == user_id,
            Certificate.verification_status == "verified",
            Certificate.authenticity_verdict == "unverifiable",
        )
    )
    return int(authentic_count or 0), int(self_declared_count or 0)


def _allowlisted_verification_url(url: str | None) -> str | None:
    if not url:
        return None
    try:
        parsed = urlsplit(url)
        hostname = (parsed.hostname or "").lower().rstrip(".")
    except ValueError:
        return None
    if parsed.scheme.lower() not in {"http", "https"} or hostname not in get_allowlisted_hosts():
        return None
    return url


def _public_certificate(certificate: Certificate) -> PublicCertificateResponse:
    latest_check = certificate.authenticity_checks[0] if certificate.authenticity_checks else None
    verification_url = _allowlisted_verification_url(certificate.verification_url)
    if verification_url is None and latest_check is not None:
        verification_url = _allowlisted_verification_url(latest_check.verification_url)
    issuer = (
        _ISSUER_NAMES.get(latest_check.issuer_key)
        if latest_check is not None and latest_check.issuer_key
        else None
    )
    return PublicCertificateResponse(
        title=certificate.custom_display_name or certificate.certificate_title,
        organizer=certificate.organizer,
        category=certificate.category,
        issue_date=certificate.start_date,
        verdict=certificate.authenticity_verdict or "unverifiable",
        checked_at=latest_check.checked_at if latest_check is not None else None,
        verification_url=verification_url,
        public_id=certificate.public_id,
        issuer=issuer or certificate.organizer,
    )


def _public_profile_certificates(
    db: Session,
    user_id: int,
) -> tuple[list[Certificate], list[Certificate]]:
    certificates = db.scalars(
        select(Certificate)
        .options(selectinload(Certificate.authenticity_checks))
        .where(
            Certificate.user_id == user_id,
            Certificate.verification_status == "verified",
            Certificate.authenticity_verdict.in_(_PUBLIC_CERTIFICATE_VERDICTS),
        )
        .order_by(Certificate.created_at.desc(), Certificate.id.desc())
    ).all()
    issuer_verified = [
        certificate
        for certificate in certificates
        if certificate.authenticity_verdict == "authentic"
    ]
    self_declared = [
        certificate
        for certificate in certificates
        if certificate.authenticity_verdict == "unverifiable"
    ]
    return issuer_verified, self_declared


@router.get(
    "/me",
    response_model=PublicProfileSettingsResponse,
    summary="Get my public profile settings",
)
def get_my_public_profile(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PublicProfileSettingsResponse:
    authentic_count, self_declared_count = _certificate_counts(db, current_user.id)
    return PublicProfileSettingsResponse(
        profile_url=_profile_url(current_user.public_slug),
        public_slug=current_user.public_slug,
        profile_public=current_user.profile_public,
        authentic_count=authentic_count,
        self_declared_count=self_declared_count,
    )


@router.patch(
    "/me",
    response_model=PublicProfileSettingsResponse,
    summary="Update my public profile visibility",
)
def update_my_public_profile(
    payload: ProfileVisibilityRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PublicProfileSettingsResponse:
    current_user.profile_public = payload.profile_public
    db.commit()
    db.refresh(current_user)
    return get_my_public_profile(current_user=current_user, db=db)


@router.post(
    "/me/regenerate-link",
    response_model=PublicProfileSettingsResponse,
    summary="Regenerate my public profile link",
)
def regenerate_my_public_profile_link(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PublicProfileSettingsResponse:
    current_user.public_slug = generate_unique_public_slug(db)
    db.commit()
    db.refresh(current_user)
    return get_my_public_profile(current_user=current_user, db=db)


@router.get("/me/qr.png", summary="Download my public profile QR code")
def download_my_profile_qr(
    current_user: User = Depends(get_current_user),
) -> Response:
    return _png_response(_new_qr(_profile_url(current_user.public_slug)))


@router.get("/me/card.png", summary="Download my CertiFlow profile card")
def download_my_profile_card(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    authentic_count, _ = _certificate_counts(db, current_user.id)
    profile_url = _profile_url(current_user.public_slug)
    name = " ".join(current_user.full_name.split())

    image = Image.new("RGB", (1200, 700), "#081329")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle(
        (36, 36, 1164, 664),
        radius=28,
        fill="#101B35",
        outline="#30476B",
        width=3,
    )
    draw.text((88, 92), "CertiFlow", fill="#F5C84C", font=ImageFont.load_default(size=54))
    draw.text(
        (90, 177),
        "VERIFIED PROFILE",
        fill="#B8C5D9",
        font=ImageFont.load_default(size=20),
    )

    name_size = 48
    name_font = ImageFont.load_default(size=name_size)
    while name_size > 22 and draw.textbbox((0, 0), name, font=name_font)[2] > 610:
        name_size -= 2
        name_font = ImageFont.load_default(size=name_size)
    draw.text((90, 258), name, fill="#FFFFFF", font=name_font)
    draw.text(
        (90, 350),
        f"{authentic_count} issuer-verified certificates",
        fill="#F5C84C",
        font=ImageFont.load_default(size=28),
    )

    qr_image = _new_qr(profile_url)
    if qr_image.width > 390:
        qr_image = qr_image.resize(
            (390, 390),
            resample=Image.Resampling.NEAREST,
        )
    image.paste(qr_image, (764, 116))
    url_font = ImageFont.load_default(size=14)
    for line_number, line in enumerate(textwrap.wrap(profile_url, width=48)):
        draw.text(
            (772, 530 + line_number * 20),
            line,
            fill="#B8C5D9",
            font=url_font,
        )

    first_name = name.split(maxsplit=1)[0] if name else "user"
    filename_name = re.sub(r"[^A-Za-z0-9_-]+", "-", first_name).strip("-_") or "user"
    return _png_response(
        image,
        disposition=f'attachment; filename="certiflow-card-{filename_name}.png"',
    )


@public_router.get(
    "/{slug}",
    response_model=PublicProfileResponse,
    dependencies=[Depends(rate_limit("public_profile", max_requests=60, window_seconds=60))],
    summary="Get a public verified profile",
)
def read_public_profile(
    slug: str,
    response: Response,
    db: Session = Depends(get_db),
) -> PublicProfileResponse:
    response.headers["Cache-Control"] = "private, no-store"
    user = db.scalar(
        select(User).where(User.public_slug == slug, User.profile_public.is_(True))
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found.")

    issuer_verified, self_declared = _public_profile_certificates(db, user.id)
    return PublicProfileResponse(
        full_name=user.full_name,
        member_since=user.created_at,
        issuer_verified=[_public_certificate(cert) for cert in issuer_verified],
        self_declared=[_public_certificate(cert) for cert in self_declared],
    )


@public_router.get(
    "/{slug}/certificates/{public_id}/thumbnail",
    dependencies=[Depends(rate_limit("public_profile", max_requests=60, window_seconds=60))],
    summary="Get a public profile certificate thumbnail",
)
def read_public_certificate_thumbnail(
    slug: str,
    public_id: str,
    db: Session = Depends(get_db),
) -> Response:
    certificate = db.scalar(
        select(Certificate)
        .join(User, User.id == Certificate.user_id)
        .where(
            User.public_slug == slug,
            User.profile_public.is_(True),
            Certificate.public_id == public_id,
            Certificate.verification_status == "verified",
            Certificate.authenticity_verdict.in_(_PUBLIC_CERTIFICATE_VERDICTS),
        )
    )
    if certificate is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Certificate not found.")

    upload_dir = get_upload_dir()
    try:
        file_path = Path(certificate.file_path).resolve()
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Certificate thumbnail not found.",
        ) from exc
    if not file_path.is_relative_to(upload_dir) or not file_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Certificate thumbnail not found.",
        )

    extension = file_path.suffix.lower()
    media_type = {
        ".pdf": "application/pdf",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
    }.get(extension, "application/octet-stream")
    thumbnail, thumbnail_type = render_certificate_thumbnail(file_path, media_type)
    return Response(
        content=thumbnail,
        media_type=thumbnail_type,
        headers={"Cache-Control": "private, no-store"},
    )
