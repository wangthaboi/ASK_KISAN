-- ============================================================================
-- 013: FPO Directory Table and Nullable users.fpo_id Foreign Key
-- ============================================================================
-- Safe to run directly in Supabase SQL Editor (idempotent, metadata-only ALTER).

-- 1. Farmer Producer Organizations (FPOs) Directory
CREATE TABLE IF NOT EXISTS fpos (
    fpo_id SERIAL PRIMARY KEY,
    fpo_name VARCHAR(255) NOT NULL,
    fpo_code VARCHAR(64) UNIQUE,
    district VARCHAR(100),
    state VARCHAR(100),
    contact_phone VARCHAR(32),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP
);

-- 2. Nullable FPO association on users (NULL = independent / non-FPO user)
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS fpo_id INT REFERENCES fpos(fpo_id) ON DELETE SET NULL;

-- 3. Index for FPO member lookups (for very large live tables, run CONCURRENTLY standalone if preferred)
CREATE INDEX IF NOT EXISTS idx_users_fpo_id ON users(fpo_id);
