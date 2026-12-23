# Backend

## Implemented

- Python FastAPI application at `backend/app/main.py`, including anonymous `POST /query`.
- Database engine construction through SQLAlchemy at `backend/app/database/db.py`.
- Environment loading at `backend/app/config.py`.
- OpenAI terminal chat and embedding scripts in `backend/app/scripts/`.
- Query orchestration at `backend/app/services/query.py`, which uses existing retrieval, limits answer generation to supplied context, and returns table/record source references.
- Effective user tier and trial lifecycle resolution at `backend/app/services/trial_service.py` (computing `max(users.user_type, fpos.plan_type)` and granting a 15-day Ultra free trial on first real chat for eligible `Free` users, toggleable via `app_settings.enable_new_user_ultra_trial`).
- FPO plan management and duplicate-safe member import at `backend/app/services/fpo_service.py` (linking existing WhatsApp users by phone, updating official FPO names, and leaving `users.user_type` untouched).
- SlowAPI rate limiting at 10 requests/minute per client IP for the public query endpoint.

## Current limitations

The API has no persisted conversation layer or authentication. CORS is configured through the `CORS_ORIGINS` environment variable and defaults to local Vite origins. The `/tables` endpoint calls `SHOW TABLES` when invoked; it is a development helper and not a public product endpoint.

## Planned

Persisted conversations, authentication, auditable source details, and deployment operations remain planned. Basic Render and Vercel deployment configuration is implemented in `render.yaml` and `docs/deployment.md`.
