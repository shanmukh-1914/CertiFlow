from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.services.authenticity import signature_checker


class _FakeReader:
    signatures: list[object] = []

    def __init__(self, pdf_file: object) -> None:
        self.pdf_file = pdf_file
        self.embedded_signatures = self.signatures


def _signature() -> SimpleNamespace:
    return SimpleNamespace(
        signer_cert=SimpleNamespace(
            subject=SimpleNamespace(native={"common_name": "Trusted Signer"})
        ),
        self_reported_timestamp=datetime(2025, 1, 2, tzinfo=timezone.utc),
    )


def _status(
    *,
    intact: bool = True,
    trusted: bool = True,
    valid: bool = True,
    coverage: str = "ENTIRE_FILE",
    docmdp_ok: bool = False,
    modification_level: object | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        intact=intact,
        trusted=trusted,
        valid=valid,
        coverage=SimpleNamespace(name=coverage),
        docmdp_ok=docmdp_ok,
        modification_level=modification_level,
        signer_reported_dt=None,
    )


def _validate_with(status: SimpleNamespace) -> Callable[..., SimpleNamespace]:
    def validate(
        embedded_signature: object,
        *,
        signer_validation_context: object,
    ) -> SimpleNamespace:
        assert embedded_signature in _FakeReader.signatures
        assert signer_validation_context is not None
        return status

    return validate


@pytest.fixture
def fake_pdf_reader(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    pdf_path = tmp_path / "signed.pdf"
    pdf_path.write_bytes(b"mocked PDF input")

    def empty_roots(configured_path: str | Path | None) -> list[object]:
        assert configured_path is None
        return []

    monkeypatch.setattr(signature_checker, "_load_trusted_roots", empty_roots)
    monkeypatch.setattr(signature_checker, "PdfFileReader", _FakeReader)
    _FakeReader.signatures = []
    return pdf_path


def test_signature_checker_reports_absent_signature(fake_pdf_reader: Path) -> None:
    result = signature_checker.check_pdf_signature(fake_pdf_reader)

    assert result.present is False
    assert result.intact is False
    assert result.trusted is False


def test_signature_checker_reports_intact_trusted_signature(
    fake_pdf_reader: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeReader.signatures = [_signature()]
    monkeypatch.setattr(
        signature_checker,
        "validate_pdf_signature",
        _validate_with(_status()),
    )

    result = signature_checker.check_pdf_signature(fake_pdf_reader)

    assert result.present is True
    assert result.intact is True
    assert result.trusted is True
    assert result.signer_name == "Trusted Signer"
    assert result.signed_at == datetime(2025, 1, 2, tzinfo=timezone.utc)
    assert result.coverage == "entire_file"


def test_signature_checker_accepts_only_reported_permitted_modifications(
    fake_pdf_reader: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeReader.signatures = [_signature()]
    monkeypatch.setattr(
        signature_checker,
        "validate_pdf_signature",
        _validate_with(
            _status(
                coverage="ENTIRE_REVISION",
                docmdp_ok=True,
                modification_level=SimpleNamespace(name="FORM_FILLING"),
            )
        ),
    )

    result = signature_checker.check_pdf_signature(fake_pdf_reader)

    assert result.intact is True
    assert result.coverage == "entire_revision"


def test_signature_checker_marks_broken_integrity(
    fake_pdf_reader: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _FakeReader.signatures = [_signature()]
    monkeypatch.setattr(
        signature_checker,
        "validate_pdf_signature",
        _validate_with(_status(intact=False)),
    )

    result = signature_checker.check_pdf_signature(fake_pdf_reader)

    assert result.present is True
    assert result.intact is False


def test_empty_trusted_signer_directory_is_treated_as_unset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle_path = tmp_path / "ca-bundle.pem"
    bundle_path.write_bytes(b"test certificate bundle")
    loaded_sources: list[str] = []

    def fake_certificates(_contents: bytes, source: str) -> list[object]:
        loaded_sources.append(source)
        return []

    monkeypatch.setattr(signature_checker.certifi, "where", lambda: str(bundle_path))
    monkeypatch.setattr(signature_checker, "_certificates_from_bytes", fake_certificates)
    monkeypatch.setenv("TRUSTED_SIGNER_CERTS_DIR", "")

    roots = signature_checker._load_trusted_roots(None)

    assert roots == []
    assert loaded_sources == [str(bundle_path)]
