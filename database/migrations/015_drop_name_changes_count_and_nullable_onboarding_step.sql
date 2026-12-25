-- ========================================================================
-- 015: Drop name_changes_count and make onboarding_step NULL until location is provided
-- ========================================================================

-- 1. Remove retired one-time name-change counter column
ALTER TABLE users DROP COLUMN IF EXISTS name_changes_count;

-- 2. Allow onboarding_step to remain NULL until a farmer provides their location
ALTER TABLE users ALTER COLUMN onboarding_step DROP NOT NULL;
ALTER TABLE users ALTER COLUMN onboarding_step SET DEFAULT NULL;

-- 3. Normalize any existing rows carrying retired onboarding states
UPDATE users
SET onboarding_step = CASE
    WHEN NULLIF(BTRIM(COALESCE(location, '')), '') IS NOT NULL THEN 'completed'
    ELSE NULL
END
WHERE onboarding_step IN ('ask_name', 'ask_location', 'updating_name');
