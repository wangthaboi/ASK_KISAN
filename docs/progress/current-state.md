# Current project state

## Implemented

- Python FastAPI service with root, health, version, and database table-listing endpoints.
- Public `POST /query` endpoint with bounded anonymous request validation, source identifiers, `session_id`-scoped follow-up option resolution (`web_chat_history`), and SlowAPI rate limiting.
- WhatsApp Cloud API integration (`POST /whatsapp/webhook`) supporting text, interactive follow-up Reply Buttons (`Option 1` / `Option 2`, automatic split above 1,024 chars, plain-text fallback, and inbound `interactive` tap resolution), contextual location capture (including actionable scheme queries, subtle missing-location follow-up nudges, and graceful location-refusal answering), tier-gated multimodal analysis (`Free`: text only; `Pro`: voice; `Ultra` & `FPOHead`: voice + crop photo diagnosis, guarded by Gemini availability and daily token quotas), 15-day new-user Ultra free trial on first real chat (`trial_service.py`), and manual user pre-registration (`temp_user_*` → BSUID migration via indexed phone lookup preserving non-blank manual `name`, `fpo_id`, and trial timestamps).
- Normalized `fpos` directory table with `fpos.plan_type` (`Free`/`Pro`/`Ultra`), nullable `users.fpo_id` foreign key (`ON DELETE SET NULL`, `idx_users_fpo_id`), and admin-authenticated FPO plan & duplicate-safe member import endpoints (`PATCH /admin/fpos/{fpo_id}/plan`, `POST /admin/fpos/{fpo_id}/members`) with pending Supabase migrations `013_fpos_and_user_fpo_id.sql` and `014_new_user_ultra_trial_and_fpo_plans.sql`.
- Application-layer chat encryption (`crypto_service.py`) encrypting `chat_history.content`, `web_chat_history.content`, and `users.pending_question` (`enc:v1:` via `MultiFernet`) when `CHAT_ENCRYPTION_KEY` is configured, with `CHAT_ENCRYPTION_REQUIRED` fail-closed support.
- MySQL connection construction from `.env` through SQLAlchemy.
- Terminal OpenAI chat script and embedding-generation script.
- Embedding script logic that expects `vector_embeddings` fields `id`, `content`, and `vector`.
- Development documentation baseline under `docs/`.
- Vite React + Tailwind public Ask Kisan interface under `frontend/`.
- Legal compliance web pages under `pages/` (Compliance Hub `index.html`, Privacy Policy `privacy.html`, Terms & Conditions `terms.html`, User Data Deletion Instructions `data-deletion.html`) with accessible skeleton loaders and GitHub Pages workflow `.github/workflows/pages.yml`.

## In Progress

No application feature is verified as actively in progress in the repository. Product roles and farmer journeys have been documented as design work.

## Planned / Proposed

- Persisted anonymous follow-ups and human-readable/public source details.
- Content review/administration workflow.
- Authentication and consent-based personalized services, after the public MVP.
- Deployment configuration and production security controls.

## Blocked / Uncertain

- Database schema, content, relationships, and vector-table reality are unverified because authenticated read-only inspection could not run from the current environment.
- No repository-local Python virtual environment is present. The declared dependencies were installed in the developer user environment to run targeted tests.
- The MySQL endpoint is TCP-reachable, but query connectivity is unverified.

## Known limitations

The query route requires valid database and OpenAI configuration and has not yet been verified against live dependencies in this environment. CORS is currently open to all origins and therefore unsuitable as a production security boundary. The source identifiers supplied by the API are traceability aids, not a public source-detail API.
