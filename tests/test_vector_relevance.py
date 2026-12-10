"""Tests for semantic search relevance filtering and threshold enforcement."""

from unittest.mock import MagicMock, patch

from backend.services.vector_service import (
    DEFAULT_MIN_SIMILARITY_SCORE,
    search_user_certificates,
)


def test_default_min_similarity_score_is_calibrated():
    assert DEFAULT_MIN_SIMILARITY_SCORE >= 0.45


def test_search_filters_out_low_similarity_even_with_metadata_boost():
    mock_collection = MagicMock()
    mock_collection.count.return_value = 2
    mock_collection.query.return_value = {
        "ids": [["cert_1", "cert_2"]],
        "distances": [[0.25, 0.62]],  # similarities: 0.75 (relevant), 0.38 (irrelevant, < 0.48)
        "metadatas": [[
            {
                "certificate_id": 1,
                "user_id": 10,
                "verification_status": "verified",
                "certificate_title": "Python Data Science Workshop",
                "category": "Workshop",
            },
            {
                "certificate_id": 2,
                "user_id": 10,
                "verification_status": "verified",
                "certificate_title": "Workshop on Pottery",
                "category": "Workshop",
            },
        ]],
    }

    with patch("backend.services.vector_service._get_certificates_collection", return_value=mock_collection):
        results = search_user_certificates(
            user_id=10,
            query="Python Workshop",
            limit=10,
            embed_fn=lambda _q: [0.1, 0.2, 0.3],
        )

    assert len(results) == 1
    assert results[0]["certificate_id"] == 1
    assert results[0]["score"] == 0.75


def test_search_returns_empty_list_when_all_results_below_threshold():
    mock_collection = MagicMock()
    mock_collection.count.return_value = 2
    mock_collection.query.return_value = {
        "ids": [["cert_2"]],
        "distances": [[0.65]],  # similarity: 0.35 < 0.48
        "metadatas": [[
            {
                "certificate_id": 2,
                "user_id": 10,
                "verification_status": "verified",
                "certificate_title": "Music Appreciation",
                "category": "Achievement",
            },
        ]],
    }

    with patch("backend.services.vector_service._get_certificates_collection", return_value=mock_collection):
        results = search_user_certificates(
            user_id=10,
            query="Quantum Physics",
            limit=10,
            embed_fn=lambda _q: [0.1, 0.2, 0.3],
        )

    assert results == []


def test_vector_indexing_enabled_flag_defaults_true_and_skips_when_false(monkeypatch):
    from backend.services.vector_service import (
        delete_certificate_embedding,
        is_vector_indexing_enabled,
        upsert_certificate_embedding,
    )

    monkeypatch.delenv("VECTOR_INDEXING_ENABLED", raising=False)
    assert is_vector_indexing_enabled() is True

    monkeypatch.setenv("VECTOR_INDEXING_ENABLED", "false")
    assert is_vector_indexing_enabled() is False

    with (
        patch("backend.services.vector_service._get_certificates_collection") as mock_col,
        patch("backend.services.vector_service._generate_embedding") as mock_embed,
    ):
        upsert_certificate_embedding(MagicMock(id=1, user_id=1))
        delete_certificate_embedding(1)
        results = search_user_certificates(user_id=1, query="Python")

    mock_col.assert_not_called()
    mock_embed.assert_not_called()
    assert results == []
