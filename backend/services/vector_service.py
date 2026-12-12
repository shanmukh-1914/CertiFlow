"""ChromaDB vector storage and Hugging Face embedding service for semantic certificate search."""

import logging
import os
import re
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import chromadb
from dotenv import load_dotenv

from backend.models import Certificate

load_dotenv()

logger = logging.getLogger(__name__)

DEFAULT_CHROMA_DIR = "./vector_db"
DEFAULT_HF_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
CERTIFICATES_COLLECTION_NAME = "certificates"

_model_lock = threading.Lock()
_cached_model: Any = None
_cached_model_name: str | None = None


class VectorServiceError(Exception):
    """Base exception for vector embedding and ChromaDB operations."""


class EmbeddingModelError(VectorServiceError):
    """Raised when loading or running the Hugging Face embedding model fails."""


class VectorDatabaseError(VectorServiceError):
    """Raised when ChromaDB initialization, indexing, querying, or deletion fails."""


def is_vector_indexing_enabled() -> bool:
    """Return True unless VECTOR_INDEXING_ENABLED is explicitly disabled."""
    raw = os.getenv("VECTOR_INDEXING_ENABLED", "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _get_chroma_persist_dir(persist_directory: str | Path | None = None) -> Path:
    """Resolve and ensure the ChromaDB persistence directory exists."""
    raw = (
        str(persist_directory)
        if persist_directory is not None
        else (os.getenv("CHROMA_PERSIST_DIRECTORY", DEFAULT_CHROMA_DIR).strip() or DEFAULT_CHROMA_DIR)
    )
    path = Path(raw).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _get_hf_model_name() -> str:
    """Return the configured Hugging Face SentenceTransformer model name."""
    return os.getenv("HF_EMBEDDING_MODEL", DEFAULT_HF_MODEL).strip() or DEFAULT_HF_MODEL


def _get_embedding_model() -> Any:
    """Lazily load and cache the SentenceTransformer model on first use."""
    global _cached_model, _cached_model_name

    model_name = _get_hf_model_name()
    with _model_lock:
        if _cached_model is not None and _cached_model_name == model_name:
            return _cached_model
        try:
            from sentence_transformers import SentenceTransformer

            _cached_model = SentenceTransformer(model_name)
            _cached_model_name = model_name
            return _cached_model
        except Exception as exc:
            logger.error("Failed to load embedding model '%s': %s", model_name, exc.__class__.__name__)
            raise EmbeddingModelError(
                f"Unable to load Hugging Face embedding model '{model_name}'."
            ) from exc


def _generate_embedding(
    text: str,
    embed_fn: Callable[[str], list[float]] | None = None,
) -> list[float]:
    """Generate a float embedding vector for the given text."""
    try:
        if embed_fn is not None:
            vector = embed_fn(text)
            return [float(x) for x in vector]

        from backend.services.testing_fakes import testing_fake_enabled

        if testing_fake_enabled("TESTING_FAKE_AI"):
            return _generate_testing_embedding(text)

        model = _get_embedding_model()
        encoded = model.encode(text, normalize_embeddings=True)
        return [float(x) for x in encoded.tolist()]
    except EmbeddingModelError:
        raise
    except Exception as exc:
        logger.error("Embedding generation failed: %s", exc.__class__.__name__)
        raise EmbeddingModelError("Failed to generate text embedding.") from exc


def _generate_testing_embedding(text: str) -> list[float]:
    """Create stable local embeddings with a small synonym map for E2E search."""
    import hashlib
    import math

    dimensions = 128
    vector = [0.0] * dimensions
    concepts = {
        "security": "secure",
        "secure": "secure",
        "protection": "secure",
        "protect": "secure",
        "cybersecurity": "secure",
        "cyber": "secure",
        "resilience": "resilient",
        "resilient": "resilient",
    }
    for token in re.findall(r"[a-z0-9]+", text.casefold()):
        normalized = concepts.get(token, token)
        digest = hashlib.sha256(normalized.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "big") % dimensions
        weight = 1.0 if normalized in {"secure", "resilient"} else 0.15
        vector[index] += weight

    magnitude = math.sqrt(sum(value * value for value in vector))
    if magnitude:
        return [value / magnitude for value in vector]
    return vector


def _get_certificates_collection(persist_directory: str | Path | None = None) -> Any:
    """Initialize a persistent ChromaDB client and return the certificates collection."""
    try:
        persist_path = _get_chroma_persist_dir(persist_directory)
        client = chromadb.PersistentClient(path=str(persist_path))
        return client.get_or_create_collection(
            name=CERTIFICATES_COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
    except Exception as exc:
        logger.error("ChromaDB initialization failed: %s", exc.__class__.__name__)
        raise VectorDatabaseError("Unable to initialize ChromaDB vector store.") from exc


def build_certificate_document(
    certificate: Certificate,
    extracted_text: str | None = None,
) -> str:
    """Build a clean searchable text document from certificate metadata and optional OCR text."""
    parts: list[str] = []

    if certificate.certificate_title:
        parts.append(f"Title: {certificate.certificate_title}")
    if certificate.person_name:
        parts.append(f"Recipient: {certificate.person_name}")
    if certificate.organizer:
        parts.append(f"Organizer: {certificate.organizer}")
    if certificate.category:
        parts.append(f"Category: {certificate.category}")
    if certificate.duration:
        parts.append(f"Duration: {certificate.duration}")
    if certificate.start_date is not None:
        parts.append(f"Start Date: {certificate.start_date.isoformat()}")
    if certificate.end_date is not None:
        parts.append(f"End Date: {certificate.end_date.isoformat()}")

    cleaned_ocr = (extracted_text or "").strip()
    if cleaned_ocr:
        parts.append(f"Content: {cleaned_ocr}")

    return "\n".join(parts) if parts else f"Certificate #{certificate.id}"


def upsert_certificate_embedding(
    certificate: Certificate,
    extracted_text: str | None = None,
    embed_fn: Callable[[str], list[float]] | None = None,
    persist_directory: str | Path | None = None,
) -> None:
    """Create or update a certificate's vector embedding and metadata in ChromaDB."""
    if not is_vector_indexing_enabled():
        return
    document = build_certificate_document(certificate, extracted_text=extracted_text)
    embedding = _generate_embedding(document, embed_fn=embed_fn)
    collection = _get_certificates_collection(persist_directory)

    metadata: dict[str, str | int] = {
        "user_id": int(certificate.user_id),
        "certificate_id": int(certificate.id),
        "verification_status": str(certificate.verification_status or "pending").lower(),
        "category": str(certificate.category or ""),
        "organizer": str(certificate.organizer or ""),
    }

    try:
        collection.upsert(
            ids=[str(certificate.id)],
            embeddings=[embedding],
            documents=[document],
            metadatas=[metadata],
        )
    except Exception as exc:
        logger.error("ChromaDB upsert failed for certificate %s: %s", certificate.id, exc.__class__.__name__)
        raise VectorDatabaseError("Failed to index certificate in ChromaDB.") from exc


def delete_certificate_embedding(
    certificate_id: int,
    persist_directory: str | Path | None = None,
) -> None:
    """Remove a certificate's vector entry from ChromaDB if present."""
    if not is_vector_indexing_enabled():
        return
    collection = _get_certificates_collection(persist_directory)
    try:
        collection.delete(ids=[str(certificate_id)])
    except Exception as exc:
        logger.error("ChromaDB delete failed for certificate %s: %s", certificate_id, exc.__class__.__name__)
        raise VectorDatabaseError("Failed to remove certificate from ChromaDB.") from exc


DEFAULT_MIN_SIMILARITY_SCORE = 0.48


def get_min_similarity_score() -> float:
    """Return validated minimum cosine similarity threshold from SEMANTIC_SEARCH_MIN_SCORE."""
    raw = os.getenv("SEMANTIC_SEARCH_MIN_SCORE", str(DEFAULT_MIN_SIMILARITY_SCORE)).strip()
    try:
        val = float(raw)
    except ValueError:
        return DEFAULT_MIN_SIMILARITY_SCORE
    if val < 0.0 or val > 1.0:
        return DEFAULT_MIN_SIMILARITY_SCORE
    return val


def _compute_metadata_boost(query: str, metadata: dict[str, Any]) -> float:
    """Compute a small, bounded ranking boost for explicit category or title word matches."""
    import re

    q_lower = query.lower().strip()
    q_tokens = {t for t in re.findall(r"[a-z0-9]+", q_lower) if len(t) >= 3}
    if not q_tokens:
        return 0.0

    boost = 0.0
    category = str(metadata.get("category") or "").lower().strip()
    if category:
        cat_tokens = set(re.findall(r"[a-z0-9]+", category))
        if q_lower == category or (cat_tokens and cat_tokens.issubset(q_tokens)):
            boost += 0.15

    title = str(metadata.get("certificate_title") or "").lower().strip()
    if title:
        title_tokens = {t for t in re.findall(r"[a-z0-9]+", title) if len(t) >= 3}
        overlap = q_tokens & title_tokens
        if overlap:
            ratio = len(overlap) / max(len(q_tokens), 1)
            boost += min(0.10, round(0.10 * ratio, 4))

    return boost


def search_user_certificates(
    user_id: int,
    query: str,
    limit: int = 10,
    embed_fn: Callable[[str], list[float]] | None = None,
    persist_directory: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Semantically search verified certificates owned by user_id."""
    if not is_vector_indexing_enabled():
        return []
    cleaned_query = (query or "").strip()
    if not cleaned_query or limit <= 0:
        return []

    query_embedding = _generate_embedding(cleaned_query, embed_fn=embed_fn)
    collection = _get_certificates_collection(persist_directory)

    try:
        total_items = collection.count()
        if total_items == 0:
            return []

        n_results = min(limit, total_items)
        raw_results = collection.query(
            query_embeddings=[query_embedding],
            n_results=n_results,
            where={
                "$and": [
                    {"user_id": int(user_id)},
                    {"verification_status": "verified"},
                ]
            },
            include=["documents", "metadatas", "distances"],
        )
    except Exception as exc:
        logger.error("ChromaDB query failed for user %s: %s", user_id, exc.__class__.__name__)
        raise VectorDatabaseError("Failed to query ChromaDB for semantic search.") from exc

    ids_list = (raw_results.get("ids") or [[]])[0]
    docs_list = (raw_results.get("documents") or [[]])[0]
    metas_list = (raw_results.get("metadatas") or [[]])[0]
    dists_list = (raw_results.get("distances") or [[]])[0]

    min_score = get_min_similarity_score()
    matches: list[dict[str, Any]] = []
    for idx, doc_id in enumerate(ids_list):
        meta = metas_list[idx] if idx < len(metas_list) and metas_list[idx] else {}
        distance = float(dists_list[idx]) if idx < len(dists_list) else 1.0
        similarity_score = round(max(0.0, 1.0 - distance), 4)
        if similarity_score < min_score:
            continue

        boost = _compute_metadata_boost(cleaned_query, meta)
        ranking_score = round(min(1.0, similarity_score + boost), 4)
        matches.append(
            {
                "certificate_id": int(meta.get("certificate_id", doc_id)),
                "score": similarity_score,
                "ranking_score": ranking_score,
                "document": docs_list[idx] if idx < len(docs_list) else "",
                "metadata": meta,
            }
        )

    matches.sort(key=lambda m: (m["ranking_score"], m["score"]), reverse=True)
    return matches[:limit]

