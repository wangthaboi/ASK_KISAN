# ADR 004: 15-Day New-User Ultra Trial, FPO Subscription Plans, and Duplicate-Safe Member Import

**Status:** Accepted — 2026-12-21

## Context

1. New `Free` farmers (including manually pre-registered `temp_*` users) should automatically receive 15 days of `Ultra` plan access starting on their **first real chat message** (never on DB insertion or `contacts` metadata sync), unless their FPO has purchased a permanent `Pro` or `Ultra` plan.
2. Partner FPOs may subscribe to `Pro` or `Ultra` and later unsubscribe back to `Free`, while individual farmers inside that FPO may already hold personal `Pro`, `Ultra`, or `FPOHead` tiers prior to the FPO partnership.
3. Importing an FPO member list that includes existing WhatsApp users (e.g., user `XYZ` already chatting under a Meta BSUID) must attach `fpo_id` and replace WhatsApp alias names with the official registered FPO name (`BCD`) without creating duplicate `users` rows.

## Decision

1. **Separate Individual vs. FPO Subscription Columns:**
   - Keep `users.user_type` solely for each user's permanent/individual tier (`Free`, `Pro`, `Ultra`, `FPOHead`).
   - Add `fpos.plan_type` (`Free`, `Pro`, `Ultra`) on the `fpos` table (`014_new_user_ultra_trial_and_fpo_plans.sql`, updating `prune_old_chat_history()` too) and fetch it via `LEFT OUTER JOIN fpos` (`fpos.is_active IS TRUE`) in `get_or_create_user` (zero extra DB round-trips) and `history_service.save_chat_turn` (1 query for standard tiers; 1 small `user_tiers` lookup only when `effective_tier != users.user_type`).
   - Resolve `get_base_user_type(user)` as `max(users.user_type, fpos.plan_type)` by rank (`Free < Pro < Ultra < FPOHead`), so an individual `Pro` user keeps `Pro` even after an FPO upgrades to `Ultra` and later unsubscribes to `Free`.
2. **First-Chat 15-Day Ultra Trial (`trial_service.py`):**
   - Store `trial_started_at`, `trial_ends_at`, and `trial_notice_sent_at` on `users` plus `app_settings.enable_new_user_ultra_trial` kill-switch.
   - Preview eligibility read-only (`preview_effective_user_type`) before LLM/media calls, and activate atomically (`WHERE trial_started_at IS NULL AND user_type = 'Free'`) only after a real agricultural answer or image diagnosis succeeds, when `get_base_user_type(user) == "Free"` and a single combined `EXISTS` query confirms zero prior `chat_history` / `daily_token_usage` rows.
3. **Duplicate-Safe FPO Member Import (`fpo_service.py` + `X-Admin-Key` endpoints):**
   - `POST /admin/fpos/{fpo_id}/members` matches existing users via indexed `_phone_lookup_candidates`, sets `fpo_id`, updates `users.name` with the official non-blank FPO name, and leaves `users.user_type`, `user_id`, and `trial_started_at` untouched.
   - `PATCH /admin/fpos/{fpo_id}/plan` updates `fpos.plan_type` in one row.

## Consequences

- Returning users incur zero extra DB round-trips for FPO plan resolution, and B-tree lookups remain $O(\log N)$ at 100k+ users.
- Admins can toggle an FPO's plan across all members with one `PATCH` call or one row edit in Supabase without losing personal `Pro`/`Ultra`/`FPOHead` tiers.
- Trial behavior can be paused at runtime via `enable_new_user_ultra_trial = 'false'`.
