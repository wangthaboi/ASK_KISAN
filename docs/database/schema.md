# Database schema baseline

## Verified facts

- Intended database: external Supabase PostgreSQL / MySQL, configured through `backend/.env`.
- Database name: `postgres` (Supabase).
- Core tables managed via SQLAlchemy in `backend/app/database/schema.py`:
  - `users`: User profiles (BSUID/phone, name, location, tier, onboarding state, name_changes_count, pending_question — encrypted at application layer when `CHAT_ENCRYPTION_KEY` is set).
  - `user_tiers`: Daily token quotas and sliding window history limits (Free, Pro, Ultra, FPOHead).
  - `daily_token_usage`: User token accounting and daily request tracking.
  - `chat_history`: Persistent conversational memory turns (`content` encrypted with `enc:v1:` prefix when `CHAT_ENCRYPTION_KEY` is configured; `user_id` and `role` remain unencrypted for indexing and pruning).
  - `web_chat_history`: Anonymous `session_id`-scoped turn history (no FK to `users`, pruned to 12 rows per session; `content` encrypted with `enc:v1:` prefix when `CHAT_ENCRYPTION_KEY` is configured) used for web `/query` follow-up option resolution.
  - `app_settings`: Key-value application runtime flags (e.g. `enable_groq_fallback`, `primary_llm_provider`, `enable_voice_messaging`, `config_enable_voice_messaging`, `enable_crop_image_diagnosis`, `config_enable_crop_image_diagnosis`, `gemini_circuit_breaker_active`) editable directly via Supabase Table Editor.
- Pending Supabase SQL migration (`database/migrations/008_user_land_registration.sql`, **PLANNED** until executed): `land_registration` reference table (`land_id`, `state_name`, `registration_process`, `required_documents`, `land_record_types`, `mutation_process`, `ownership_transfer_process`, `common_errors`, `helplines`, `official_website`, `created_at`) with initial data for West Bengal and Sikkim.
- Pending Supabase SQL migration (`database/migrations/011_pgvector_index.sql`, **PLANNED** until executed): adds `vector_384 vector(384)` and HNSW cosine index (`idx_vector_embeddings_hnsw_cosine`) to `vector_embeddings` so PostgreSQL executes top-K similarity search natively without loading full vector tables into container RAM.
- The network endpoint accepted a TCP connection.

## Unverified metadata

Table inventory, columns, keys, foreign keys, indexes, enum/status fields, timestamps, row counts, and sensitive/private tables remain **Blocked/Uncertain** pending authenticated read-only metadata queries.

The database is authoritative; update this document from `INFORMATION_SCHEMA`/read-only inspection only.
