from pathlib import Path
import sys
from types import SimpleNamespace

import pytest
import qrcode

from backend.services.authenticity.evidence_extractor import (
    CertificateEvidence,
    CredentialIdCandidate,
    URLCandidate,
    extract_evidence,
    normalize_verification_url,
)
from backend.services.authenticity.service import (
    _credential_candidate_from_evidence,
    _url_candidate_from_evidence,
)


def _write_qr_image(path: Path, payload: str) -> Path:
    """Create a QR image fixture using the test-only qrcode dependency."""
    qrcode.make(payload).save(path)
    return path


def _require_native_module(module_name: str):
    """Skip native-module tests when the host application-control policy blocks its wheel."""
    try:
        return __import__(module_name)
    except (ImportError, OSError) as exc:
        pytest.skip(f"{module_name} cannot load in this environment: {exc}")


def test_image_evidence_extracts_labelled_ids_spaced_urls_and_qr(tmp_path: Path) -> None:
    """Images yield normalized credential IDs, OCR URLs, and decoded QR payloads."""
    _require_native_module("zxingcpp")
    qr_url = "https://verify.example.org/credential/QR-123"
    image_path = _write_qr_image(tmp_path / "certificate.png", qr_url)
    ocr_text = (
        "Certificate ID: CERT-2026-001\n"
        "UC-ABC123XYZ\n"
        "Verification URL: https : // coursera . org /verify/ABC123"
    )

    evidence = extract_evidence(image_path, "image/png", ocr_text)

    assert ("Certificate ID", "CERT-2026-001", "ocr_text") in {
        (candidate.label, candidate.value, candidate.source)
        for candidate in evidence.credential_ids
    }
    assert ("Udemy credential ID", "UC-ABC123XYZ", "ocr_text") in {
        (candidate.label, candidate.value, candidate.source)
        for candidate in evidence.credential_ids
    }
    assert "https://coursera.org/verify/ABC123" in evidence.urls
    assert qr_url in evidence.urls
    assert qr_url in evidence.qr_payloads
    assert evidence.pdf_metadata is None
    assert evidence.has_signature_fields is False


def test_pdf_evidence_collects_links_metadata_fonts_and_rendered_qr(tmp_path: Path) -> None:
    """PDF evidence includes annotations, PDF text, metadata, fonts, and page QR codes."""
    fitz = _require_native_module("fitz")
    _require_native_module("zxingcpp")
    pdf_path = tmp_path / "certificate.pdf"
    qr_path = _write_qr_image(tmp_path / "qr.png", "https://verify.example.org/pdf/QR-9")
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "Credential ID: COURSE123456789\nhttps://text.example.org/id/1")
    page.insert_link(
        {
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(72, 90, 300, 110),
            "uri": "https://verify.example.org/annotation/1",
        }
    )
    page.insert_image(fitz.Rect(72, 130, 220, 278), filename=str(qr_path))
    document.set_metadata(
        {
            "producer": "Test Producer",
            "creator": "Test Creator",
            "creationDate": "D:20261211000000Z",
            "modDate": "D:20261211000000Z",
        }
    )
    document.save(pdf_path)
    document.close()

    evidence = extract_evidence(pdf_path, "application/pdf", "")

    assert "https://verify.example.org/annotation/1" in evidence.urls
    assert "https://text.example.org/id/1" in evidence.urls
    assert "https://verify.example.org/pdf/QR-9" in evidence.qr_payloads
    assert any(candidate.value == "COURSE123456789" for candidate in evidence.credential_ids)
    assert evidence.pdf_metadata is not None
    assert evidence.pdf_metadata["producer"] == "Test Producer"
    assert evidence.pdf_metadata["creator"] == "Test Creator"
    assert evidence.pdf_metadata["page_count"] == 1
    assert evidence.pdf_metadata["xref_sections"] == 1
    assert evidence.pdf_metadata["incremental_updates"] == 0
    assert evidence.pdf_metadata["embedded_fonts"]


def test_qr_decode_failure_returns_empty_payloads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A QR decoder failure must not make evidence extraction fail."""
    image_path = tmp_path / "plain.png"
    qrcode.make("not used").save(image_path)

    def fail_decode(_image):
        raise RuntimeError("decoder failure")

    monkeypatch.setitem(
        sys.modules,
        "zxingcpp",
        SimpleNamespace(read_barcodes=fail_decode),
    )
    evidence = extract_evidence(image_path, "image/png", "")
    assert evidence.qr_payloads == []


def test_verification_url_normalization_upgrades_and_removes_tracking_data() -> None:
    normalized = normalize_verification_url(
        "http://WWW.Coursera.org/verify/ABC123/?utm_source=mail&fbclid=click&lang=en#details"
    )

    assert normalized == "https://www.coursera.org/verify/ABC123?lang=en"


def test_qr_and_link_evidence_take_precedence_over_ocr_candidates() -> None:
    evidence = CertificateEvidence(
        urls=[
            "https://text.example.org/credential/OCR",
            "https://verify.example.org/credential/PDF",
            "https://verify.example.org/credential/QR",
        ],
        url_candidates=[
            URLCandidate("https://text.example.org/credential/OCR", "ocr_text"),
            URLCandidate("https://verify.example.org/credential/PDF", "pdf_annotation"),
            URLCandidate("https://verify.example.org/credential/QR", "qr_code"),
        ],
        credential_ids=[
            CredentialIdCandidate("Certificate ID", "OCR-123", "ocr_text"),
            CredentialIdCandidate("QR credential ID", "QR-456", "qr_code"),
        ],
    )

    assert _url_candidate_from_evidence(evidence) == (
        "https://verify.example.org/credential/QR",
        "qr_code",
    )
    assert _credential_candidate_from_evidence(evidence) == ("QR-456", "qr_code")
    evidence.url_candidates = [
        candidate
        for candidate in evidence.url_candidates
        if candidate.source != "qr_code"
    ]
    assert _url_candidate_from_evidence(evidence) == (
        "https://verify.example.org/credential/PDF",
        "pdf_annotation",
    )
