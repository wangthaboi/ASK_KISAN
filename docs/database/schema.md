# Database schema baseline

## Verified facts

- Intended database: external Supabase PostgreSQL / MySQL, configured through `backend/.env`.
- Database name: `postgres` (Supabase).
- Core tables managed via SQLAlchemy in `backend/app/database/schema.py`:
  - `fpos`: Farmer Producer Organizations directory (`fpo_id` PK, `fpo_name`, `fpo_code` unique, `district`, `state`, `contact_phone`, `plan_type` defaulting to `'Free'`, `is_active`, timestamps).
  - `users`: User profiles (BSUID/phone, `phone_number`, `name`, `location`, `fpo_id` nullable FK to `fpos.fpo_id` with `ON DELETE SET NULL` and `idx_users_fpo_id`, tier, onboarding state, `name_changes_count`, `pending_question` — encrypted at application layer when `CHAT_ENCRYPTION_KEY` is set, plus nullable `trial_started_at`, `trial_ends_at`, `trial_notice_sent_at`).
  - `user_tiers`: Daily token quotas and sliding window history limits (Free, Pro, Ultra, FPOHead). Multimodal voice/image access is gated in backend code (`TIER_MULTIMODAL_ACCESS` in `user_service.py`) rather than DB columns.
  - `daily_token_usage`: User token accounting and daily request tracking.
  - `chat_history`: Persistent conversational memory turns (`content` encrypted with `enc:v1:` prefix when `CHAT_ENCRYPTION_KEY` is configured; `user_id` and `role` remain unencrypted for indexing and pruning).
  - `web_chat_history`: Anonymous `session_id`-scoped turn history (no FK to `users`, pruned to 12 rows per session; `content` encrypted with `enc:v1:` prefix when `CHAT_ENCRYPTION_KEY` is configured) used for web `/query` follow-up option resolution.
  - `app_settings`: Key-value application runtime flags (`enable_groq_fallback`, `primary_llm_provider`, `gemini_circuit_breaker_active`, `enable_new_user_ultra_trial`) editable directly via Supabase Table Editor.
- Pending Supabase SQL migration (`database/migrations/012_tier_based_multimodal.sql`, **PLANNED** until executed): removes the 4 retired `enable_*`/`config_enable_*` multimodal rows from `app_settings`.
- Pending Supabase SQL migration (`database/migrations/013_fpos_and_user_fpo_id.sql`, **PLANNED** until executed): creates `fpos` table and adds nullable `users.fpo_id` FK (`ON DELETE SET NULL`) with index `idx_users_fpo_id`.
- Pending Supabase SQL migration (`database/migrations/014_new_user_ultra_trial_and_fpo_plans.sql`, **PLANNED** until executed; depends on `013` and `010`): adds `fpos.plan_type` (with `CHECK ('Free', 'Pro', 'Ultra')`), `users.trial_started_at` / `trial_ends_at` / `trial_notice_sent_at`, `app_settings.enable_new_user_ultra_trial`, and updates `prune_old_chat_history()` to honor effective tiers (`max(users.user_type, active fpos.plan_type)` plus active 15-day Ultra trial).
- Pending Supabase SQL migration (`database/migrations/008_user_land_registration.sql`, **PLANNED** until executed): `land_registration` reference table (`land_id`, `state_name`, `registration_process`, `required_documents`, `land_record_types`, `mutation_process`, `ownership_transfer_process`, `common_errors`, `helplines`, `official_website`, `created_at`) with initial data for West Bengal and Sikkim.
- Pending Supabase SQL migration (`database/migrations/011_pgvector_index.sql`, **PLANNED** until executed): adds `vector_384 vector(384)` and HNSW cosine index (`idx_vector_embeddings_hnsw_cosine`) to `vector_embeddings` so PostgreSQL executes top-K similarity search natively without loading full vector tables into container RAM.
- The network endpoint accepted a TCP connection.

## Unverified metadata

Table inventory, columns, keys, foreign keys, indexes, enum/status fields, timestamps, row counts, and sensitive/private tables remain **Blocked/Uncertain** pending authenticated read-only metadata queries.

The database is authoritative; update this document from `INFORMATION_SCHEMA`/read-only inspection only.
