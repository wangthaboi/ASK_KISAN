"""Shared vector retrieval for ASK KISAN's embedding store."""

from __future__ import annotations

from array import array
from dataclasses import dataclass
import heapq
import json
import logging
import math
import threading
import time
from typing import Any

from sqlalchemy import text

from app.config import RAG_SIMILARITY_THRESHOLD, UPSTASH_REDIS_CACHE_TTL_SECONDS
from app.database.db import engine
from app.services import redis_service

logger = logging.getLogger(__name__)

_fastembed_model = None
_model_lock = threading.Lock()

# Memory-bounded fallback cache for non-pgvector engines (<= ~3 MB for 2000 x 384-dim float32 vectors)
MAX_CACHED_VECTORS = 2000
CACHE_TTL_SECONDS = 300.0
_VECTOR_INDEX_CACHE: dict[str, Any] = {
    "entries": None,
    "expires_at": 0.0,
    "dimension": 0,
    "engine_id": None,
}
_PGVECTOR_AVAILABLE: bool | None = None


def clear_retrieval_cache(invalidate_shared: bool = True) -> None:
    """Reset the in-memory vector cache, pgvector probe, and optionally shared Redis RAG cache."""
    global _PGVECTOR_AVAILABLE
    _VECTOR_INDEX_CACHE["entries"] = None
    _VECTOR_INDEX_CACHE["expires_at"] = 0.0
    _VECTOR_INDEX_CACHE["dimension"] = 0
    _VECTOR_INDEX_CACHE["engine_id"] = None
    _PGVECTOR_AVAILABLE = None
    if invalidate_shared and not _is_mocked_engine():
        redis_service.bump_rag_cache_version()


def get_embedding_model():
    """Thread-safely load and share the FastEmbed model (sentence-transformers/all-MiniLM-L6-v2)."""
    global _fastembed_model
    if _fastembed_model is None:
        with _model_lock:
            if _fastembed_model is None:
                from fastembed import TextEmbedding
                _fastembed_model = TextEmbedding(model_name="sentence-transformers/all-MiniLM-L6-v2")
    return _fastembed_model


@dataclass(frozen=True)
class RetrievedRecord:
    source_table: str
    source_id: int
    content: str
    score: float


def embed_text(text_to_embed: str) -> list[float]:
    """Generate a vector embedding using the shared local FastEmbed model."""
    model = get_embedding_model()
    embeddings = list(model.embed([text_to_embed]))
    return [float(val) for val in embeddings[0]]


def embed_query(query: str) -> list[float]:
    """Generate query embedding via the shared local FastEmbed model."""
    try:
        return embed_text(query)
    except Exception as exc:
        logger.warning("Local FastEmbed embedding failed: %s", exc)
        return []


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left or not right:
        return -1.0
    denominator = math.sqrt(sum(value * value for value in left)) * math.sqrt(sum(value * value for value in right))
    return sum(a * b for a, b in zip(left, right)) / denominator if denominator else -1.0


def _normalize_to_float_array(values: list[float]) -> array | None:
    """Convert a numeric vector to a unit-normalized compact float32 array."""
    if not values:
        return None
    try:
        arr = array("f", (float(v) for v in values))
    except (TypeError, ValueError):
        return None
    norm = math.sqrt(sum(v * v for v in arr))
    if not norm:
        return None
    inv_norm = 1.0 / norm
    for idx in range(len(arr)):
        arr[idx] *= inv_norm
    return arr


def _dot_unit_arrays(left: array, right: array) -> float:
    if len(left) != len(right) or not left:
        return -1.0
    return sum(a * b for a, b in zip(left, right))


def _is_mocked_engine() -> bool:
    return getattr(getattr(engine, "connect", None), "mock_calls", None) is not None


def _can_use_pgvector(query_dim: int) -> bool:
    """Check whether PostgreSQL pgvector(384) search can be used directly."""
    global _PGVECTOR_AVAILABLE
    if query_dim != 384 or _is_mocked_engine():
        return False
    dialect_name = getattr(getattr(engine, "dialect", None), "name", None)
    if dialect_name != "postgresql":
        return False
    if _PGVECTOR_AVAILABLE is not None:
        return _PGVECTOR_AVAILABLE
    try:
        with engine.connect() as conn:
            has_col = conn.execute(text("""
                SELECT 1
                FROM information_schema.columns
                WHERE table_name = 'vector_embeddings'
                  AND column_name = 'vector_384'
                LIMIT 1
            """)).fetchone()
            _PGVECTOR_AVAILABLE = has_col is not None
    except Exception as exc:
        logger.warning("Could not probe pgvector column: %s", exc)
        _PGVECTOR_AVAILABLE = False
    return _PGVECTOR_AVAILABLE


def _retrieve_via_pgvector(
    query_vector: list[float],
    limit: int,
    min_score: float,
) -> list[RetrievedRecord] | None:
    """Run top-K cosine similarity inside PostgreSQL via pgvector without caching vectors in RAM."""
    global _PGVECTOR_AVAILABLE
    fetch_limit = max(limit * 3, 15)
    qvec_literal = json.dumps(query_vector)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text("""
                    SELECT source_table, source_id, content,
                           1.0 - (vector_384 <=> CAST(:qvec AS vector)) AS score
                    FROM vector_embeddings
                    WHERE vector_384 IS NOT NULL
                    ORDER BY vector_384 <=> CAST(:qvec AS vector)
                    LIMIT :fetch_limit
                """),
                {"qvec": qvec_literal, "fetch_limit": fetch_limit},
            ).mappings().all()
    except Exception as exc:
        logger.warning("pgvector retrieval failed (%s); falling back to Python similarity.", exc)
        _PGVECTOR_AVAILABLE = False
        return None

    ranked: list[RetrievedRecord] = []
    seen_sources: set[tuple[str, int]] = set()
    for row in rows:
        source_key = (row["source_table"], int(row["source_id"]))
        if source_key in seen_sources:
            continue
        score = float(row["score"])
        if score >= min_score:
            seen_sources.add(source_key)
            ranked.append(RetrievedRecord(source_key[0], source_key[1], row["content"], score))
        if len(ranked) >= limit:
            break
    return ranked


def _fetch_contents_for_matches(
    matches: list[tuple[float, str, int]],
) -> list[RetrievedRecord]:
    """Load content only for the top matched (source_table, source_id) keys."""
    if not matches:
        return []
    clauses = []
    params: dict[str, Any] = {}
    for idx, (_, source_table, source_id) in enumerate(matches):
        clauses.append(f"(source_table = :t{idx} AND source_id = :id{idx})")
        params[f"t{idx}"] = source_table
        params[f"id{idx}"] = source_id

    where_sql = " OR ".join(clauses)
    try:
        with engine.connect() as conn:
            rows = conn.execute(
                text(f"SELECT source_table, source_id, content FROM vector_embeddings WHERE {where_sql}"),
                params,
            ).mappings().all()
    except Exception as exc:
        logger.warning("Failed fetching matched retrieval contents: %s", exc)
        return []

    content_map = {
        (row["source_table"], int(row["source_id"])): row["content"]
        for row in rows
    }
    results: list[RetrievedRecord] = []
    for score, source_table, source_id in matches:
        content = content_map.get((source_table, source_id))
        if content is not None:
            results.append(RetrievedRecord(source_table, source_id, content, score))
    return results


def _retrieve_direct_unindexed(
    query_vector: list[float],
    limit: int,
    min_score: float,
) -> list[RetrievedRecord]:
    """Stream rows directly without caching (used for mocked unit tests or oversized tables)."""
    query_arr = _normalize_to_float_array(query_vector)
    if query_arr is None:
        return []

    try:
        with engine.connect() as conn:
            sql = text("""
                SELECT source_table, source_id, content, vector
                FROM vector_embeddings
                WHERE vector IS NOT NULL
            """)
            if _is_mocked_engine():
                rows = conn.execute(sql).mappings().all()
            else:
                rows = conn.execution_options(stream_results=True).execute(sql).mappings()
            top_heap: list[tuple[float, str, int, str]] = []
            seen_sources: set[tuple[str, int]] = set()
            for row in rows:
                source_key = (row["source_table"], int(row["source_id"]))
                if source_key in seen_sources:
                    continue
                try:
                    raw_vec = row["vector"] if isinstance(row["vector"], list) else json.loads(row["vector"])
                    vec_arr = _normalize_to_float_array(raw_vec) if isinstance(raw_vec, list) else None
                    if vec_arr is None:
                        continue
                    score = _dot_unit_arrays(query_arr, vec_arr)
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                if score >= min_score:
                    seen_sources.add(source_key)
                    item = (score, source_key[0], source_key[1], row["content"])
                    if len(top_heap) < limit:
                        heapq.heappush(top_heap, item)
                    elif score > top_heap[0][0]:
                        heapq.heapreplace(top_heap, item)
    except Exception as exc:
        logger.warning("Database retrieval failed: %s", exc)
        return []

    top_sorted = sorted(top_heap, key=lambda item: item[0], reverse=True)
    return [RetrievedRecord(t, sid, content, score) for score, t, sid, content in top_sorted]


def _load_compact_vector_cache(query_dim: int) -> list[tuple[str, int, array]] | None:
    """Load compact float32 vectors (no content text) up to MAX_CACHED_VECTORS."""
    now = time.time()
    cached_entries = _VECTOR_INDEX_CACHE["entries"]
    if (
        cached_entries is not None
        and now < _VECTOR_INDEX_CACHE["expires_at"]
        and _VECTOR_INDEX_CACHE["dimension"] == query_dim
        and _VECTOR_INDEX_CACHE["engine_id"] == id(engine)
    ):
        return cached_entries

    entries: list[tuple[str, int, array]] = []
    seen_sources: set[tuple[str, int]] = set()
    try:
        with engine.connect() as conn:
            result_proxy = conn.execution_options(stream_results=True).execute(text("""
                SELECT source_table, source_id, vector
                FROM vector_embeddings
                WHERE vector IS NOT NULL
            """))
            for row in result_proxy.mappings():
                source_key = (row["source_table"], int(row["source_id"]))
                if source_key in seen_sources:
                    continue
                try:
                    raw_vec = row["vector"] if isinstance(row["vector"], list) else json.loads(row["vector"])
                    vec_arr = _normalize_to_float_array(raw_vec) if isinstance(raw_vec, list) else None
                    if vec_arr is None or len(vec_arr) != query_dim:
                        continue
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                seen_sources.add(source_key)
                entries.append((source_key[0], source_key[1], vec_arr))
                if len(entries) > MAX_CACHED_VECTORS:
                    logger.info(
                        "Vector count exceeded MAX_CACHED_VECTORS (%d); bypassing RAM cache.",
                        MAX_CACHED_VECTORS,
                    )
                    clear_retrieval_cache(invalidate_shared=False)
                    return None
    except Exception as exc:
        logger.warning("Database retrieval cache load failed: %s", exc)
        return None

    _VECTOR_INDEX_CACHE["entries"] = entries
    _VECTOR_INDEX_CACHE["expires_at"] = now + CACHE_TTL_SECONDS
    _VECTOR_INDEX_CACHE["dimension"] = query_dim
    _VECTOR_INDEX_CACHE["engine_id"] = id(engine)
    return entries


def _serialize_results(results: list[RetrievedRecord]) -> list[dict[str, Any]]:
    return [
        {
            "source_table": r.source_table,
            "source_id": int(r.source_id),
            "content": r.content,
            "score": float(r.score),
        }
        for r in results
    ]


def _deserialize_results(payload: Any) -> list[RetrievedRecord] | None:
    if not isinstance(payload, list):
        return None
    try:
        return [
            RetrievedRecord(
                source_table=str(item["source_table"]),
                source_id=int(item["source_id"]),
                content=str(item["content"]),
                score=float(item["score"]),
            )
            for item in payload
        ]
    except (KeyError, TypeError, ValueError):
        return None


def retrieve(query: str, limit: int = 5, min_score: float = RAG_SIMILARITY_THRESHOLD) -> list[RetrievedRecord]:
    """Rank embeddings via Redis cache, native pgvector on PostgreSQL, or memory-bounded fallback."""
    cache_key: str | None = None
    use_mock = _is_mocked_engine()
    if not use_mock and query and query.strip():
        cache_version = redis_service.get_rag_cache_version()
        if cache_version is not None:
            cache_key = redis_service.build_rag_cache_key(query, limit, min_score, cache_version)
            cached = _deserialize_results(redis_service.redis_get_json(cache_key))
            if cached is not None:
                return cached

    query_vector = embed_query(query)
    if not query_vector:
        return []

    results: list[RetrievedRecord] | None = None
    if _can_use_pgvector(len(query_vector)):
        pg_results = _retrieve_via_pgvector(query_vector, limit, min_score)
        if pg_results is not None:
            results = pg_results

    if results is None:
        if use_mock:
            return _retrieve_direct_unindexed(query_vector, limit, min_score)

        entries = _load_compact_vector_cache(len(query_vector))
        if entries is None:
            results = _retrieve_direct_unindexed(query_vector, limit, min_score)
        else:
            query_arr = _normalize_to_float_array(query_vector)
            if query_arr is None:
                return []

            top_heap: list[tuple[float, str, int]] = []
            for source_table, source_id, vec_arr in entries:
                score = _dot_unit_arrays(query_arr, vec_arr)
                if score >= min_score:
                    item = (score, source_table, source_id)
                    if len(top_heap) < limit:
                        heapq.heappush(top_heap, item)
                    elif score > top_heap[0][0]:
                        heapq.heapreplace(top_heap, item)

            top_sorted = sorted(top_heap, key=lambda item: item[0], reverse=True)
            results = _fetch_contents_for_matches(top_sorted)

    if cache_key is not None:
        redis_service.redis_set_json(cache_key, _serialize_results(results), UPSTASH_REDIS_CACHE_TTL_SECONDS)
    return results


def format_context(results: list[RetrievedRecord]) -> str:
    return "\n\n".join(
        f"Source: {result.source_table}:{result.source_id} (similarity {result.score:.3f})\n{result.content}"
        for result in results
    )
