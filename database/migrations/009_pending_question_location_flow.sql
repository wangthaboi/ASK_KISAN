-- ============================================================================
-- 009: Pending Question Column for Just-in-Time Contextual Location Capture
-- ============================================================================
ALTER TABLE users ADD COLUMN IF NOT EXISTS pending_question TEXT;
