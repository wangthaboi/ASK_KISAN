# Development log

## 2026-08-24 — Establish project documentation baseline

### Objective

Create a living documentation structure for the existing ASK_KISAN proof of concept without modifying application code, configuration, or database data.

### Changes Made

- Added the requested documentation hierarchy under `docs/`.
- Added project vision, scope, roadmap, architecture, database, API, frontend, security, testing, and progress baseline documents.
- Preserved the existing `docs/project/user-roles-and-primary-journeys.md` design document.
- Recorded only repository-verified facts and explicit unknowns.

### Reason

Provide an accurate shared foundation while ASK_KISAN evolves from terminal proof of concept to a farmer-facing product.

### Testing

- Inspected project structure and relevant Python source.
- Verified the documentation file inventory after creation.
- Did not run the backend, chat script, embedding script, or database metadata queries.

### Documentation

Created the documentation system represented by `docs/README.md` and its linked sections.

### Status

Completed.

### Notes

Authenticated MySQL schema inspection remains blocked by missing local client/driver packages. The database is authoritative; schema documents intentionally avoid invented table details.

## 2026-08-25 — Public query API and farmer frontend

### Objective

Expose the existing grounded retrieval capability through a bounded public development API and provide the focused Ask Kisan farmer-query interface.

### Changes Made

- Added `POST /query`, Pydantic request/response schemas, a 1,000-character question limit, and 10 requests/minute/IP SlowAPI limiting.
- Added contextual answer generation that uses the existing retrieval layer and returns stable source identifiers.
- Added the Vite React + Tailwind single-page frontend with responsive glass-panel states and environment-configured API URL.
- Added API validation tests and an ADR documenting the interface decision.

### Status

Implemented and locally verified with targeted mocked API tests, rate-limit checks, and a production frontend build. The live database/OpenAI query path remains unverified because it was intentionally not called.

## 2026-08-25 — Live query verification and framed photo hero

### Objective

Verify that the rendered frontend uses the real query path before applying the requested high-impact visual restyle.

### Changes Made

- Traced the existing test-chat and retrieval code. The public API retains the existing retrieval and model services rather than returning mock data.
- Submitted a real rice-irrigation query through `/query` and through the rendered frontend; both returned grounded answers and database source identifiers.
- Restyled the one-screen hero as an inset, layered photo frame with image bleed, dark overlay, floating minimal navigation, guidance badge, high-contrast headline, and search-pill primary action.
- Added a local Unsplash golden-wheat hero image and visible attribution.

### Status

Implemented and verified end to end after the restyle.

## 2026-11-26 — Google Gemini integration with dynamic Supabase Groq fallback

### Objective

Transition ASK KISAN chat completions and general advisory fallover to Google Gemini (`gemini-3.5-flash-lite`) to maximize free-tier token quotas, improve Indic language fluency, and achieve zero downtime through automatic Groq fallback when rate limits or quotas are reached, configurable dynamically in Supabase.

### Changes Made

- Configured `gemini-3.5-flash-lite` as the primary LLM provider in `backend/app/config.py` and `backend/.env.example`.
- Created the `app_settings` table in Supabase (`backend/app/database/schema.py`) to manage application flags live, seeded with `enable_groq_fallback = 'true'`, complete with a 30s TTL in-memory cache to minimize database load.
- Implemented `execute_chat_completion` in `backend/app/services/query.py` with automatic error detection for HTTP 429 and `RESOURCE_EXHAUSTED` to seamlessly fall back to Groq without interrupting farmer sessions.
- Added comprehensive unit tests in `backend/tests/test_query.py` covering Gemini answer generation, rate limit detection, Groq fallback triggering, and disabled fallback behavior.
- Updated documentation in `docs/` and synced static privacy policy contacts with DPDP test fixtures.

### Status

Implemented and verified. 51 unit and integration tests passing.

## 2026-12-09 — Application-layer chat history encryption

### Objective

Encrypt stored farmer chat turns (`chat_history.content`, `web_chat_history.content`) and temporary `users.pending_question` values before database persistence while keeping LLM context assembly, follow-up option resolution, BSUID migration, and pruning workflows intact.

### Changes Made

- Added `backend/app/services/crypto_service.py` (`MultiFernet` with `enc:v1:` prefix, comma-separated key-rotation support via `CHAT_ENCRYPTION_KEY`, legacy plaintext pass-through, graceful skipping of undecryptable payloads, and `CHAT_ENCRYPTION_REQUIRED` fail-closed guard).
- Updated `backend/app/config.py`, `backend/requirements.txt` (`cryptography>=50.0.2`), and `render.yaml`.
- Integrated `encrypt_text` / `decrypt_text` into `backend/app/services/history_service.py` (`save_chat_turn`, `get_recent_history`, `save_web_session_turn`, `get_web_session_history`) and `backend/app/services/user_service.py` (`set_pending_location_question`, `get_or_create_user`).
- Added unit and integration tests in `backend/tests/test_crypto_and_history.py` and updated living docs in `docs/security/`, `docs/database/schema.md`, and `docs/progress/`.

### Status

Implemented and verified. 130 backend tests passing (`cd backend && venv/bin/python -m pytest tests/ -v`).

## 2026-12-10 — WhatsApp interactive reply buttons for follow-up options

### Objective

Send tappable WhatsApp Reply Buttons (`Option 1`, `Option 2`) with follow-up suggestions and handle inbound `interactive` tap callbacks seamlessly through the existing option-resolution flow.

### Changes Made

- Updated `backend/app/api/whatsapp.py`: added `split_followup_section`, `build_text_payload`, `build_interactive_button_payload`, `_post_whatsapp_payload`, and `extract_interactive_reply_text`; updated `send_whatsapp_message` to attach Reply Buttons (splitting `> 1024`-char replies into sequential `text` + `interactive` messages and falling back to plain text on error); updated `receive_webhook` to route `msg_type == "interactive"` (`button_reply` / `list_reply`) into `process_inbound_message`.
- Added 11 unit and end-to-end tests in `backend/tests/test_whatsapp.py` covering single interactive replies, `> 1024`-char splitting, option-preserving compaction, split failure/fallback branches, interactive send error fallback, voice advisories, inbound `interactive` button/list webhook taps, empty interactive payloads, and end-to-end `"Option 1"` tap resolution.
- Updated `docs/api/endpoints.md`, `docs/progress/current-state.md`, `docs/progress/change-log.md`, and `docs/progress/development-log.md`.

### Status

Implemented and verified. 141 backend tests passing (`cd backend && venv/bin/python -m pytest tests/ -v`).

## 2026-12-10 — Contextual location nudges, actionable scheme triggers, and graceful decline flow

### Objective

Trigger location capture for actionable/eligibility/subsidy/listing scheme queries (without triggering on generic `"What is PM-KISAN?"` definitions), subtly guide `💡 You can also ask:` follow-ups when `users.location` is `NULL` for WhatsApp users, and answer saved pending questions with a helpful accuracy note when a farmer declines to share location.

### Changes Made

- Updated `backend/app/services/user_service.py`: added `SCHEME_ENTITY_PATTERN`, `SCHEME_ACTION_PATTERN`, `_has_named_place`, `is_location_declined`, Hindi/transliterated local & scheme patterns, refusal guard in `is_valid_location_reply`, and refusal handling in `handle_location_update_turn`.
- Updated `backend/app/services/query.py`: added `LOCATION_DECLINE_NOTE`, subtle `LOCATION FOLLOW-UP NUDGE` in `build_user_context` (only for identified users missing `location` who did not just decline), and `awaiting_location_for_query` decline handling answering `saved_pending` with the accuracy note without overwriting `users.location`.
- Added 5 unit and integration tests in `backend/tests/test_users_and_history.py` and updated living docs in `docs/progress/`.

### Status

Implemented and verified. 146 backend tests passing (`cd backend && venv/bin/python -m pytest tests/ -v`).

## 2026-12-10 — Tier-based multimodal access (voice & image) and global flag removal

### Objective

Replace global `app_settings` voice/image feature flags with code-defined plan entitlements (`Free`: none, `Pro`: voice, `Ultra` & `FPOHead`: voice + image) while retaining Gemini availability/circuit-breaker protection and avoiding extra DB schema columns.

### Changes Made

- Removed the 4 retired `app_settings` multimodal keys from `backend/app/database/schema.py` (evicting cache and deleting legacy keys in `init_db`), `database/seed_reference_data.sql`, and SQL cleanup migration `database/migrations/012_tier_based_multimodal.sql`.
- Defined `TIER_MULTIMODAL_ACCESS`, `_db_fallback` outage marker, and `get_tier_multimodal_access` purely in code inside `backend/app/services/user_service.py`.
- Removed `is_voice_messaging_enabled`, `is_crop_image_diagnosis_enabled`, `set_multimodal_feature_config`, and legacy flag mutations from `backend/app/services/query.py` while keeping `is_gemini_available` (aligned with `LLM_PROVIDER` precedence) and `gemini_circuit_breaker_active`.
- Added `_ensure_multimodal_access` in `backend/app/api/whatsapp.py` to fail closed on DB outage and enforce tier entitlement, Gemini availability, and daily token quota before downloading audio or image media, updating plan-upgrade and temporary-unavailable fallback replies.
- Rewrote `backend/tests/test_multimodal_failover.py` and updated `backend/tests/test_whatsapp.py` for code-defined tier access, legacy `app_settings` cleanup, `LLM_PROVIDER` precedence, and DB-outage handling, and updated `docs/database/schema.md` and `docs/progress/`.

### Status

Implemented and verified. 150 backend tests passing (`cd backend && venv/bin/python -m pytest tests/ -v`).

## 2026-12-17 — Normalized `fpos` schema and manual user name preservation

### Objective

Ensure manually pre-registered `users.name` values (e.g., rows seeded with placeholder IDs like `temp_user_001`) are never overwritten by WhatsApp webhook profile names during phone-to-BSUID migration, and add an `fpos` table with nullable `users.fpo_id` FK.

### Changes Made

- Updated `backend/app/database/schema.py`: added `fpos_table`, nullable `users_table.c.fpo_id` (`REFERENCES fpos.fpo_id ON DELETE SET NULL`, indexed), and `init_db()` backwards-compatible `fpo_id` column migration.
- Created `database/migrations/013_fpos_and_user_fpo_id.sql` (idempotent Supabase PostgreSQL DDL for `fpos`, `users.fpo_id`, and `idx_users_fpo_id`; pending Supabase execution).
- Updated `backend/app/services/user_service.py`: added `_phone_lookup_candidates` for indexed `IN (...)` matching across common phone formats (`91...`, `+91...`, `10-digit`, spaced/hyphenated), ensured non-blank `name` is preserved permanently across direct lookup, BSUID migration, and DB fallback, and propagated `fpo_id` during BSUID migration.
- Added unit and end-to-end webhook tests in `backend/tests/test_users_and_history.py` and `backend/tests/test_whatsapp.py`, plus `docs/database/schema.md`, `docs/adr/003-fpos-table-and-manual-user-identity.md`, and `docs/progress/`.

### Status

Implemented and verified. 160 backend tests passing (`cd backend && venv/bin/python -m pytest tests/ -v`). Migration `013_fpos_and_user_fpo_id.sql` ready for Supabase SQL Editor execution.

## 2026-12-21 — 15-day new-user Ultra trial, FPO plans, and duplicate-safe member import

### Objective

Implement the 15-day new-user Ultra free trial (starting only on a user's first real chat, including manually pre-added `Free` users), support single-row FPO-level `Pro`/`Ultra` plans that preserve individual paid tiers (`Pro` → FPO `Ultra` → FPO `Free`), and prevent duplicate rows while updating WhatsApp aliases (`XYZ`) to official FPO names (`BCD`) during partner FPO list imports.

### Changes Made

- Updated `backend/app/database/schema.py` and created `database/migrations/014_new_user_ultra_trial_and_fpo_plans.sql`: added `fpos.plan_type`, `users.trial_started_at`, `users.trial_ends_at`, `users.trial_notice_sent_at`, and `app_settings.enable_new_user_ultra_trial`.
- Updated `backend/app/services/user_service.py`: joined `fpos.plan_type` in `get_or_create_user` (`_select_user_with_fpo`, zero extra round-trips) and propagated `trial_*` columns during BSUID migration.
- Created `backend/app/services/trial_service.py`: effective tier resolution `max(users.user_type, fpos.plan_type)` vs. 15-day Ultra trial, single combined `EXISTS` eligibility check, atomic conditional trial activation & notice claim/release, and `build_trial_active_message`.
- Created `backend/app/services/fpo_service.py` and added `X-Admin-Key` endpoints `PATCH /admin/fpos/{fpo_id}/plan` and `POST /admin/fpos/{fpo_id}/members` in `backend/app/main.py`.
- Wired `trial_service` into `backend/app/services/query.py`, `backend/app/services/history_service.py`, and `backend/app/api/whatsapp.py` (guarding against burning trial days when Gemini is unavailable on multimodal first messages).
- Added comprehensive unit/integration tests in `backend/tests/test_trial_service.py`, updated `backend/tests/test_whatsapp.py`, and documented ADR `004` + living docs.

### Status

Implemented and verified. 176 backend tests passing (`cd backend && venv/bin/python -m pytest tests/ -v`). Migration `014_new_user_ultra_trial_and_fpo_plans.sql` ready for Supabase SQL Editor execution.

## 2026-12-17 — WhatsApp `ConnectTimeout` retry resilience

### Objective

Diagnose and mitigate `httpx.ConnectTimeout` failures in `_post_whatsapp_payload` (`backend/app/api/whatsapp.py`) when dispatching outbound WhatsApp messages to `graph.facebook.com`.

### Changes Made

- Updated `backend/app/api/whatsapp.py`: configured `httpx.Timeout(WHATSAPP_READ_TIMEOUT_SECONDS, connect=WHATSAPP_CONNECT_TIMEOUT_SECONDS)` (`15.0`s each) in `send_whatsapp_message` and added bounded retry with linear backoff (`WHATSAPP_CONNECT_MAX_ATTEMPTS = 3`, `WHATSAPP_RETRY_BACKOFF_SECONDS = 0.5`) specifically for `httpx.ConnectTimeout` in `_post_whatsapp_payload`.
- Preserved single-attempt behavior for `httpx.ReadTimeout` (preventing duplicate WhatsApp message delivery) and non-timeout exceptions / 4xx responses (preserving interactive-to-text fallback).
- Added unit tests in `backend/tests/test_whatsapp.py` covering `ConnectTimeout` retry recovery, bounded exhaustion returning `False`, and no-retry on `ReadTimeout`.

### Status

Implemented and verified. 163 backend tests passing (`cd backend && ./venv/bin/python -m pytest -q`).
