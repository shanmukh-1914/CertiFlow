"""Validate embedded PDF signatures against configured trusted certificate roots."""

import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import certifi
from asn1crypto import pem, x509
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.validation import validate_pdf_signature
from pyhanko_certvalidator import ValidationContext

logger = logging.getLogger(__name__)
_CERTIFICATE_BLOCK = re.compile(
    rb"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----",
    flags=re.DOTALL,
)


class SignatureCheckError(RuntimeError):
    """Raised when a PDF signature or trust-root configuration cannot be read."""


@dataclass(frozen=True)
class SignatureCheckResult:
    """Integrity and trust status for signatures embedded in a PDF."""

    present: bool
    intact: bool
    trusted: bool
    signer_name: str | None = None
    signed_at: datetime | None = None
    coverage: str | None = None


def _certificates_from_bytes(contents: bytes, source: str) -> list[x509.Certificate]:
    certificates: list[x509.Certificate] = []
    pem_blocks = _CERTIFICATE_BLOCK.findall(contents)
    if pem_blocks:
        for block in pem_blocks:
            try:
                _, _, der_bytes = pem.unarmor(block)
                certificates.append(x509.Certificate.load(der_bytes))
            except (ValueError, TypeError) as exc:
                raise SignatureCheckError(
                    f"Unable to parse a trusted certificate in {source}."
                ) from exc
        return certificates

    try:
        return [x509.Certificate.load(contents)]
    except (ValueError, TypeError) as exc:
        raise SignatureCheckError(
            f"Unable to parse a trusted certificate in {source}."
        ) from exc


def _load_trusted_roots(
    trusted_signer_certs_dir: str | Path | None,
) -> list[x509.Certificate]:
    """Load system CA roots and any explicitly configured signer certificates."""
    roots = _certificates_from_bytes(
        Path(certifi.where()).read_bytes(),
        certifi.where(),
    )
    configured_dir = (
        trusted_signer_certs_dir
        or os.getenv("TRUSTED_SIGNER_CERTS_DIR", "").strip()
        or None
    )
    if configured_dir is None:
        return roots

    directory = Path(configured_dir)
    if not directory.is_dir():
        raise SignatureCheckError(
            "TRUSTED_SIGNER_CERTS_DIR must point to a readable directory."
        )

    certificate_files = sorted(
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.casefold() in {".pem", ".crt", ".cer", ".der"}
    )
    for certificate_file in certificate_files:
        try:
            contents = certificate_file.read_bytes()
        except OSError as exc:
            raise SignatureCheckError(
                f"Unable to read trusted certificate file {certificate_file.name}."
            ) from exc
        roots.extend(_certificates_from_bytes(contents, certificate_file.name))
    return roots


def _signature_name(embedded_signature: object) -> str | None:
    signer_certificate = getattr(embedded_signature, "signer_cert", None)
    subject = getattr(signer_certificate, "subject", None)
    native_subject = getattr(subject, "native", {})
    if isinstance(native_subject, dict):
        name = native_subject.get("common_name") or native_subject.get(
            "organization_name"
        )
        return str(name) if name else None
    return None


def _allowed_coverage(status: object) -> tuple[bool, str]:
    coverage_value = getattr(status, "coverage", None)
    coverage = getattr(coverage_value, "name", None)
    coverage_name = str(coverage or coverage_value or "unknown").lower()
    if coverage_name == "entire_file":
        return True, coverage_name

    permitted_modification = bool(
        getattr(status, "docmdp_ok", False)
        and getattr(status, "modification_level", None) is not None
    )
    return permitted_modification, coverage_name


def check_pdf_signature(
    file_path: str | Path,
    trusted_signer_certs_dir: str | Path | None = None,
) -> SignatureCheckResult:
    """Check all embedded signatures; no network fetching is used for trust validation."""
    roots = _load_trusted_roots(trusted_signer_certs_dir)
    validation_context = ValidationContext(
        trust_roots=roots,
        allow_fetching=False,
        revocation_mode="soft-fail",
    )

    with Path(file_path).open("rb") as pdf_file:
        reader = PdfFileReader(pdf_file)
        embedded_signatures = list(reader.embedded_signatures)

    if not embedded_signatures:
        return SignatureCheckResult(
            present=False,
            intact=False,
            trusted=False,
        )

    signature_results: list[tuple[object, object, bool, str]] = []
    for embedded_signature in embedded_signatures:
        status = validate_pdf_signature(
            embedded_signature,
            signer_validation_context=validation_context,
        )
        signature_intact, coverage = _allowed_coverage(status)
        signature_intact = bool(getattr(status, "intact", False) and signature_intact)
        signature_results.append(
            (embedded_signature, status, signature_intact, coverage)
        )

    latest_signature, latest_status, _, latest_coverage = signature_results[-1]
    intact = all(result[2] for result in signature_results)
    trusted = any(
        result[2]
        and bool(getattr(result[1], "trusted", False))
        and bool(getattr(result[1], "valid", False))
        for result in signature_results
    )
    signer_reported_time = getattr(latest_status, "signer_reported_dt", None)
    if signer_reported_time is None:
        signer_reported_time = getattr(latest_signature, "self_reported_timestamp", None)

    logger.info(
        "Validated %d PDF signature(s); intact=%s trusted=%s",
        len(signature_results),
        intact,
        trusted,
    )
    return SignatureCheckResult(
        present=True,
        intact=intact,
        trusted=trusted,
        signer_name=_signature_name(latest_signature),
        signed_at=signer_reported_time,
        coverage=latest_coverage,
    )
