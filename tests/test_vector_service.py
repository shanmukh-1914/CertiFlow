"""Unit tests for Phase 11 Step 2: ChromaDB vector_service with mocked embeddings."""

from datetime import date
from pathlib import Path

import pytest

from backend.models import Certificate
from backend.services.vector_service import (
    EmbeddingModelError,
    build_certificate_document,
    delete_certificate_embedding,
    search_user_certificates,
    upsert_certificate_embedding,
)


def _fake_embed(text: str) -> list[float]:
    """Deterministic 4D keyword embedding for offline unit tests (no HF download)."""
    lowered = text.lower()
    vec = [
        1.0 if ("python" in lowered or "programming" in lowered) else 0.05,
        1.0 if ("machine learning" in lowered or "ai" in lowered) else 0.05,
        1.0 if ("google" in lowered or "cloud" in lowered) else 0.05,
        1.0 if ("fdp" in lowered or "web" in lowered) else 0.05,
    ]
    norm = sum(v * v for v in vec) ** 0.5
    return [v / norm for v in vec]


def _make_cert(
    cert_id: int,
    user_id: int,
    title: str,
    person_name: str = "Ada Lovelace",
    organizer: str | None = None,
    category: str | None = None,
    duration: str | None = None,
    status: str = "verified",
) -> Certificate:
    return Certificate(
        id=cert_id,
        user_id=user_id,
        person_name=person_name,
        certificate_title=title,
        organizer=organizer,
        start_date=date(2026, 1, 10) if organizer else None,
        end_date=date(2026, 1, 15) if organizer else None,
        duration=duration,
        category=category,
        file_path=f"backend/uploads/cert_{cert_id}.pdf",
        verification_status=status,
    )


def test_build_certificate_document_handles_full_and_missing_metadata() -> None:
    """build_certificate_document should include available fields and skip None values."""
    full_cert = _make_cert(
        1,
        user_id=10,
        title="Applied Python Workshop",
        organizer="Google",
        category="Workshop",
        duration="5 days",
    )
    doc = build_certificate_document(full_cert, extracted_text="Hands-on Python & ML")
    assert "Title: Applied Python Workshop" in doc
    assert "Recipient: Ada Lovelace" in doc
    assert "Organizer: Google" in doc
    assert "Category: Workshop" in doc
    assert "Duration: 5 days" in doc
    assert "Start Date: 2026-01-10" in doc
    assert "Content: Hands-on Python & ML" in doc

    minimal_cert = _make_cert(2, user_id=10, title="Minimal Cert")
    minimal_doc = build_certificate_document(minimal_cert)
    assert "Title: Minimal Cert" in minimal_doc
    assert "Organizer:" not in minimal_doc
    assert "Category:" not in minimal_doc


def test_upsert_is_idempotent_and_search_filters_by_user_and_verified(tmp_path: Path) -> None:
    """Upsert overwrites by certificate ID; search returns only verified certs owned by user."""
    chroma_dir = tmp_path / "chroma"

    cert_python = _make_cert(
        1, user_id=1, title="Python Programming Bootcamp", organizer="Coursera", category="Training"
    )
    cert_google = _make_cert(
        2, user_id=1, title="Cloud Architecture", organizer="Google", category="Professional Certification"
    )
    cert_pending = _make_cert(
        3, user_id=1, title="Python Pending Cert", status="pending"
    )
    cert_other_user = _make_cert(
        4, user_id=2, title="Python for Machine Learning", organizer="Google", status="verified"
    )

    for cert in (cert_python, cert_google, cert_pending, cert_other_user):
        upsert_certificate_embedding(
            cert,
            embed_fn=_fake_embed,
            persist_directory=chroma_dir,
        )

    # Idempotent upsert on ID=1 updates document without duplicating
    cert_python.organizer = "MIT"
    upsert_certificate_embedding(
        cert_python,
        extracted_text="Advanced Python systems",
        embed_fn=_fake_embed,
        persist_directory=chroma_dir,
    )

    results = search_user_certificates(
        user_id=1,
        query="Show my Python certificates",
        limit=10,
        embed_fn=_fake_embed,
        persist_directory=chroma_dir,
    )

    returned_ids = [item["certificate_id"] for item in results]
    assert returned_ids[0] == 1
    assert 3 not in returned_ids  # pending excluded
    assert 4 not in returned_ids  # other user excluded
    assert results[0]["metadata"]["organizer"] == "MIT"


def test_delete_certificate_embedding_and_empty_query(tmp_path: Path) -> None:
    """Deleting a certificate removes it from ChromaDB; empty queries return []."""
    chroma_dir = tmp_path / "chroma"
    cert = _make_cert(10, user_id=5, title="Machine Learning FDP", category="FDP")

    upsert_certificate_embedding(cert, embed_fn=_fake_embed, persist_directory=chroma_dir)
    assert (
        len(
            search_user_certificates(
                user_id=5,
                query="machine learning",
                embed_fn=_fake_embed,
                persist_directory=chroma_dir,
            )
        )
        == 1
    )

    delete_certificate_embedding(10, persist_directory=chroma_dir)
    assert (
        search_user_certificates(
            user_id=5,
            query="machine learning",
            embed_fn=_fake_embed,
            persist_directory=chroma_dir,
        )
        == []
    )
    assert (
        search_user_certificates(
            user_id=5,
            query="   ",
            embed_fn=_fake_embed,
            persist_directory=chroma_dir,
        )
        == []
    )


def test_embedding_error_raises_clear_exception(tmp_path: Path) -> None:
    """Embedding failures should raise EmbeddingModelError."""
    chroma_dir = tmp_path / "chroma"
    cert = _make_cert(11, user_id=5, title="Broken Embed")

    def failing_embed(_text: str) -> list[float]:
        raise RuntimeError("boom")

    with pytest.raises(EmbeddingModelError):
        upsert_certificate_embedding(cert, embed_fn=failing_embed, persist_directory=chroma_dir)



def test_semantic_search_threshold_and_metadata_ranking(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from backend.services.vector_service import (
        get_min_similarity_score,
        search_user_certificates,
        upsert_certificate_embedding,
    )

    monkeypatch.setenv("SEMANTIC_SEARCH_MIN_SCORE", "0.35")
    assert get_min_similarity_score() == 0.35

    monkeypatch.setenv("SEMANTIC_SEARCH_MIN_SCORE", "invalid")
    assert get_min_similarity_score() == 0.35

    monkeypatch.setenv("SEMANTIC_SEARCH_MIN_SCORE", "0.35")

    def fake_embed(text: str) -> list[float]:
        t = text.lower()
        if "achievement" in t and "participation" not in t and "unrelated" not in t:
            return [1.0, 0.0, 0.0]
        if "participation" in t:
            return [0.6, 0.8, 0.0]  # cosine similarity with [1,0,0] = 0.60 (>= 0.35)
        return [0.1, 0.99, 0.0]      # cosine similarity with [1,0,0] ~ 0.10 (< 0.35)

    for cid, cat, title in [
        (101, "Participation", "Annual Participation"),
        (102, "Achievement", "Top Achievement"),
        (103, "Other", "Unrelated"),
    ]:
        cert = SimpleNamespace(
            id=cid,
            user_id=1,
            verification_status="verified",
            category=cat,
            certificate_title=title,
            person_name="Alice",
            organizer="Org",
            start_date=None,
            end_date=None,
            duration=None,
            additional_details=None,
        )
        upsert_certificate_embedding(
            cert,
            embed_fn=fake_embed,
            persist_directory=tmp_path,
        )

    results = search_user_certificates(
        user_id=1,
        query="achievement",
        limit=10,
        embed_fn=fake_embed,
        persist_directory=tmp_path,
    )
    ids = [r["certificate_id"] for r in results]
    assert 102 in ids
    assert 103 not in ids  # below 0.35 threshold
    assert results[0]["certificate_id"] == 102
    assert results[0]["ranking_score"] <= 1.0
    assert results[0]["score"] <= results[0]["ranking_score"]
