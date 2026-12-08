"""Unit tests verifying upload content validation runs in a worker thread, not the event-loop thread."""

import asyncio
import threading
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from backend.schemas import ExtractedCertificateFields
from backend.services.certificate_service import upload_certificates_for_user


def test_upload_offloads_validation_via_asyncio_to_thread():
    thread_ids = []

    def sync_validate(content: bytes, extension: str):
        thread_ids.append(threading.get_ident())
        return (
            "Certificate of Participation",
            ExtractedCertificateFields(certificate_title="Certificate of Participation"),
        )

    fake_upload = MagicMock()
    fake_upload.filename = "cert.png"
    fake_upload.close = AsyncMock(return_value=None)

    fake_db = MagicMock()
    fake_user = MagicMock(id=7, full_name="Test User")
    fake_dest = MagicMock()
    fake_dest.is_relative_to.return_value = True
    fake_dest.__str__ = lambda self: "uploads/user_7_test.png"

    fake_upload_dir = MagicMock(spec=Path)
    fake_upload_dir.__truediv__.return_value.resolve.return_value = fake_dest

    async def _run():
        main_thread_id = threading.get_ident()
        with (
            patch(
                "backend.services.certificate_service._read_and_validate_file",
                new_callable=AsyncMock,
                return_value=("cert", ".png", b"\x89PNG\r\n\x1a\n" + b"0" * 50),
            ),
            patch(
                "backend.services.certificate_service.validate_certificate_content",
                side_effect=sync_validate,
            ),
            patch("backend.services.certificate_service.get_upload_dir", return_value=fake_upload_dir),
        ):
            records, rejected = await asyncio.wait_for(
                upload_certificates_for_user(
                    db=fake_db,
                    current_user=fake_user,
                    files=[fake_upload],
                ),
                timeout=5.0,
            )
        return records, rejected, main_thread_id

    records, rejected, main_thread_id = asyncio.run(_run())
    assert len(records) == 1
    assert rejected == []
    assert len(thread_ids) == 1
    assert thread_ids[0] != main_thread_id
