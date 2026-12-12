"""Tests for the opt-in live issuer diagnostic input and verifier."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from backend.scripts import diagnose_live
from backend.services.authenticity.issuers.base import IssuerRecord
from backend.services.authenticity.safe_fetch import FetchResult


def test_parse_live_urls_accepts_optional_certificate_filename(tmp_path: Path) -> None:
    source = tmp_path / "live_urls.txt"
    source.write_text(
        "# comment\n"
        "https://www.credly.com/badges/example | Ada Lovelace | Cloud course | ada.pdf\n"
        "https://www.credly.com/badges/second | Grace Hopper | Systems course\n",
        encoding="utf-8",
    )

    entries = diagnose_live.parse_live_urls(source)

    assert len(entries) == 2
    assert entries[0].line_number == 2
    assert entries[0].certificate_filename == "ada.pdf"
    assert entries[1].certificate_filename is None


@pytest.mark.parametrize(
    "line",
    [
        "https://issuer.example/record | Holder",
        "file:///etc/passwd | Holder | Title",
        "https://issuer.example/record | Holder | Title | ..\\secret.pdf",
    ],
)
def test_parse_live_urls_rejects_malformed_or_unsafe_rows(
    tmp_path: Path,
    line: str,
) -> None:
    source = tmp_path / "live_urls.txt"
    source.write_text(line, encoding="utf-8")

    with pytest.raises(ValueError):
        diagnose_live.parse_live_urls(source)


def test_diagnose_entry_logs_fetch_evidence_and_returns_verdict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    class FakeAdapter:
        key = "credly"

        def credential_id_from_url(self, _url: str) -> str:
            return "badge-123"

        def lookup(self, url, fetch):
            response = fetch(url)
            return IssuerRecord(
                found=True,
                holder_name="Ada Lovelace",
                title="Cloud course",
                credential_id="badge-123",
                source_url=response.final_url,
            )

    response = FetchResult(
        final_url="https://www.credly.com/badges/example",
        status=200,
        content_type="text/html",
        text="<html><head><title>Badge</title></head><body>Verified record</body></html>",
        bytes=b"<html><head><title>Badge</title></head><body>Verified record</body></html>",
    )
    monkeypatch.setattr(diagnose_live, "find_adapter", lambda *_args: FakeAdapter())
    monkeypatch.setattr(diagnose_live, "safe_get", lambda _url: response)
    entry = diagnose_live.LiveEntry(
        line_number=1,
        url=response.final_url,
        expected_holder="Ada Lovelace",
        expected_title="Cloud course",
    )

    with caplog.at_level("INFO", logger="certiflow.live_diagnostics"):
        result = diagnose_live.diagnose_entry(entry, tmp_path)

    assert result.record_found is True
    assert result.attempts[0].http_status == 200
    assert result.attempts[0].page_title == "Badge"
    assert result.attempts[0].visible_text_preview == "Verified record"
    assert "live_issuer_attempt" in caplog.text


def test_read_certificate_evidence_extracts_text_from_associated_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    certificates_dir = tmp_path / "live_certs"
    certificates_dir.mkdir()
    certificate_path = certificates_dir / "ada.png"
    Image.new("RGB", (4, 4), color="white").save(certificate_path)
    monkeypatch.setattr(
        diagnose_live,
        "extract_text_from_file",
        lambda _path: SimpleNamespace(text="Credential ID: badge-123"),
    )
    entry = diagnose_live.LiveEntry(
        line_number=1,
        url="https://www.credly.com/badges/example",
        expected_holder="Ada Lovelace",
        expected_title="Cloud course",
        certificate_filename="ada.png",
    )

    evidence, path, extracted_text = diagnose_live._read_certificate_evidence(
        entry,
        certificates_dir,
    )

    assert path == certificate_path
    assert extracted_text == "Credential ID: badge-123"
    assert [candidate.value for candidate in evidence.credential_ids] == ["badge-123"]
