# ADR 003: Normalized `fpos` Table, `users.fpo_id` Foreign Key, and Manual User Identity Preservation

**Status:** Accepted — 2026-12-17

## Context

Admins manually pre-register farmers in the `users` table using placeholder primary keys (such as `temp_user_001`) alongside their `phone_number`, official `name`, and Farmer Producer Organization (FPO) membership before the farmer sends their first WhatsApp message (at which point Meta supplies a BSUID). Previously:
1. Phone matching during `temp_user_*` → BSUID migration used exact equality (`users.phone_number == phone`), so manual rows entered as `+91...`, `10-digit`, or spaced numbers missed the temp row and created a duplicate BSUID row with the WhatsApp profile display name.
2. There was no schema structure to record whether a user belongs to a specific FPO.

## Decision

1. **Normalized `fpos` Directory & Nullable `users.fpo_id` Foreign Key**:
   - Create `fpos` (`fpo_id` PK, `fpo_name`, `fpo_code` unique, `district`, `state`, `contact_phone`, `is_active`, timestamps) instead of storing unvalidated free-text FPO names directly on `users`.
   - Add nullable `users.fpo_id` (`REFERENCES fpos(fpo_id) ON DELETE SET NULL`, indexed via `idx_users_fpo_id`) so `NULL` denotes an independent user and non-null references an FPO without cascading user deletions if an FPO record is removed.
2. **Indexed Phone Candidate Matching & Permanent Non-Blank Name Preservation**:
   - In `get_or_create_user`, generate exact-match candidates (`_phone_lookup_candidates`) for common formatting variants (`91...`, `+91...`, `10-digit`, leading `0`, and spaced formats) and query `IN (...)` across `users.user_id` and `users.phone_number` to preserve $O(\log N)$ B-tree index performance on large `users` tables without `REGEXP_REPLACE` full-table scans.
   - Preserve any non-null, non-blank `users.name` permanently across direct lookup, `temp_user_*` → BSUID migration, and DB-outage fallback, and carry `fpo_id` over during BSUID migration.

## Consequences

- Pre-registered `temp_user_*` farmers retain their manually entered `name` and `fpo_id` when their `user_id` migrates to a WhatsApp BSUID.
- Adding nullable `users.fpo_id` in PostgreSQL 11+ is a metadata-only DDL operation (`013_fpos_and_user_fpo_id.sql`) and keeps per-message lookups indexed.
- Admins creating FPO-linked users in Supabase create the FPO row in `fpos` first (or leave `fpo_id` `NULL` for non-FPO users).
