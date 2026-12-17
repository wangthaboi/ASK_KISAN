-- ============================================================================
-- 011: Native pgvector(384) Column & HNSW Cosine Index for vector_embeddings
-- ============================================================================
-- Moves similarity search into PostgreSQL/Supabase so the backend container
-- does not scan or cache full vector tables in RAM. Safe to re-run.

CREATE EXTENSION IF NOT EXISTS vector;

ALTER TABLE vector_embeddings
    ADD COLUMN IF NOT EXISTS vector_384 vector(384);

UPDATE vector_embeddings
SET vector_384 = (vector::text)::vector(384)
WHERE vector_384 IS NULL
  AND vector IS NOT NULL
  AND jsonb_typeof(vector::jsonb) = 'array'
  AND jsonb_array_length(vector::jsonb) = 384;

CREATE INDEX IF NOT EXISTS idx_vector_embeddings_hnsw_cosine
    ON vector_embeddings USING hnsw (vector_384 vector_cosine_ops);
