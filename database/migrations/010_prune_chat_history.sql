-- ============================================================================
-- 010: Auto-Prune Chat History Beyond (User Tier Limit + 5) Q&A Pairs
-- ============================================================================
-- Keeps the newest (user_tiers.max_history_messages + 5) * 2 rows per user
-- (e.g., 22 rows = 11 Q&A pairs for Free, 30 = 15 pairs for Pro,
-- 42 = 21 pairs for Ultra, 50 = 25 pairs for FPOHead).
-- Fires on assistant answers so each oldest question + answer pair is pruned together.
-- Safe: only deletes older rows in chat_history for NEW.user_id; no other tables are modified.

CREATE INDEX IF NOT EXISTS idx_chat_history_user_id_desc
    ON public.chat_history (user_id, id DESC);

CREATE OR REPLACE FUNCTION public.prune_old_chat_history()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = public
AS $$
DECLARE
    keep_limit INT;
BEGIN
    IF NEW.role IS DISTINCT FROM 'assistant' THEN
        RETURN NEW;
    END IF;

    SELECT (COALESCE(t.max_history_messages, 6) + 5) * 2
    INTO keep_limit
    FROM public.users u
    LEFT JOIN public.user_tiers t ON t.user_type = u.user_type
    WHERE u.user_id = NEW.user_id;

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

DROP TRIGGER IF EXISTS trg_prune_chat_history ON public.chat_history;

CREATE TRIGGER trg_prune_chat_history
AFTER INSERT ON public.chat_history
FOR EACH ROW
EXECUTE FUNCTION public.prune_old_chat_history();
