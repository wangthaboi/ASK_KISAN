-- ============================================================================
-- 014: New-User 15-Day Ultra Trial & FPO Subscription Plan Support
-- ============================================================================
-- Prerequisite: 013_fpos_and_user_fpo_id.sql (creates public.fpos and users.fpo_id)
-- and 010_prune_chat_history.sql (creates prune_old_chat_history trigger).
-- Safe to run directly in Supabase SQL Editor (idempotent, metadata-only ALTER).

-- 1. FPO-level subscription plan ('Free', 'Pro', 'Ultra')
ALTER TABLE public.fpos
    ADD COLUMN IF NOT EXISTS plan_type VARCHAR(50) NOT NULL DEFAULT 'Free';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'chk_fpos_plan_type'
          AND conrelid = 'public.fpos'::regclass
    ) THEN
        ALTER TABLE public.fpos
            ADD CONSTRAINT chk_fpos_plan_type CHECK (plan_type IN ('Free', 'Pro', 'Ultra'));
    END IF;
END
$$;

-- 2. Nullable trial lifecycle timestamps on users (NULL until user's first chat)
ALTER TABLE public.users
    ADD COLUMN IF NOT EXISTS trial_started_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS trial_ends_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS trial_notice_sent_at TIMESTAMPTZ;

-- 3. Runtime kill-switch in app_settings
INSERT INTO public.app_settings (key, value, description)
VALUES (
    'enable_new_user_ultra_trial',
    'true',
    'Grant new Free users a 15-day Ultra plan trial on their first chat message'
)
ON CONFLICT (key) DO NOTHING;

-- 4. Update chat_history auto-prune trigger to honor effective tier
--    (max(users.user_type, active fpos.plan_type), plus active 15-day Ultra trial)
CREATE OR REPLACE FUNCTION public.prune_old_chat_history()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
    keep_limit INT;
    effective_tier VARCHAR(50);
BEGIN
    IF NEW.role IS DISTINCT FROM 'assistant' THEN
        RETURN NEW;
    END IF;

    SELECT CASE
        WHEN GREATEST(
            CASE u.user_type
                WHEN 'FPOHead' THEN 3
                WHEN 'Ultra' THEN 2
                WHEN 'Pro' THEN 1
                ELSE 0
            END,
            CASE WHEN f.is_active IS TRUE THEN
                CASE f.plan_type
                    WHEN 'Ultra' THEN 2
                    WHEN 'Pro' THEN 1
                    ELSE 0
                END
            ELSE 0
            END
        ) = 3 THEN 'FPOHead'
        WHEN GREATEST(
            CASE u.user_type WHEN 'FPOHead' THEN 3 WHEN 'Ultra' THEN 2 WHEN 'Pro' THEN 1 ELSE 0 END,
            CASE WHEN f.is_active IS TRUE THEN CASE f.plan_type WHEN 'Ultra' THEN 2 WHEN 'Pro' THEN 1 ELSE 0 END ELSE 0 END
        ) = 2 THEN 'Ultra'
        WHEN GREATEST(
            CASE u.user_type WHEN 'FPOHead' THEN 3 WHEN 'Ultra' THEN 2 WHEN 'Pro' THEN 1 ELSE 0 END,
            CASE WHEN f.is_active IS TRUE THEN CASE f.plan_type WHEN 'Ultra' THEN 2 WHEN 'Pro' THEN 1 ELSE 0 END ELSE 0 END
        ) = 1 THEN 'Pro'
        WHEN u.trial_started_at IS NOT NULL
             AND u.trial_ends_at IS NOT NULL
             AND CURRENT_TIMESTAMP < u.trial_ends_at THEN 'Ultra'
        ELSE 'Free'
    END
    INTO effective_tier
    FROM public.users u
    LEFT JOIN public.fpos f ON f.fpo_id = u.fpo_id
    WHERE u.user_id = NEW.user_id;

    SELECT (COALESCE(t.max_history_messages, 6) + 5) * 2
    INTO keep_limit
    FROM public.user_tiers t
    WHERE t.user_type = COALESCE(effective_tier, 'Free');

    IF keep_limit IS NULL THEN
        keep_limit := 22;
    END IF;

    DELETE FROM public.chat_history
    WHERE user_id = NEW.user_id
      AND id NOT IN (
          SELECT id
          FROM public.chat_history
          WHERE user_id = NEW.user_id
          ORDER BY id DESC
          LIMIT keep_limit
      );

    RETURN NEW;
END;
$$;
