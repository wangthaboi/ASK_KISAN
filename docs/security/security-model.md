# Security model

## Current state

- **Implemented (`CURRENT / IMPLEMENTED`):**
  - Database, LLM (`GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENAI_API_KEY`), WhatsApp, and `ADMIN_API_KEY` secrets are loaded from environment variables / `.env`.
  - Gemini REST calls in `multimodal_service.py` pass `GEMINI_API_KEY` via the `x-goog-api-key` header (not in URL query strings).
  - Operational/diagnostic endpoints (`GET /tables`, `POST /sync-embeddings`) require the `X-Admin-Key` header verified with `hmac.compare_digest` and fail closed (`503`) if `ADMIN_API_KEY` is unset; `/sync-embeddings` returns generic 500 error messages without internal trace leakage.
  - Public `POST /query` does not accept `user_id` from request payloads (preventing unauthenticated user/BSUID impersonation) and is rate-limited via SlowAPI (`10/minute` per IP). CORS is restricted via `CORS_ORIGINS` with `allow_credentials=False`.
  - WhatsApp webhook (`POST /whatsapp/webhook`) uses Meta's HMAC SHA-256 signature verification when `WHATSAPP_APP_SECRET` is configured and derives `user_id` exclusively from the verified webhook payload (BSUID / phone).
  - Daily user token quotas (`token_service.py`) use dialect-aware atomic SQL upserts (`record_token_usage`), check quotas before WhatsApp voice/image downloads and Gemini calls, and fail closed when quota verification encounters database errors.
  - Application-layer chat encryption (`crypto_service.py`) uses `cryptography.fernet.MultiFernet` (`enc:v1:` prefix, supporting comma-separated keys in `CHAT_ENCRYPTION_KEY` for key rotation and legacy plaintext backward compatibility) to encrypt `chat_history.content`, `web_chat_history.content`, and `users.pending_question` before database writes and decrypt them on read; `CHAT_ENCRYPTION_REQUIRED=true` fails closed when the key is unset.
- **Known remaining gaps:**
  - `WHATSAPP_APP_SECRET` bypasses signature validation if unset in `.env`.
  - `CHAT_ENCRYPTION_KEY` defaults to plaintext pass-through if `CHAT_ENCRYPTION_REQUIRED` is not enabled (`true` in `render.yaml`).
  - `users.name`, `users.location`, and `users.phone_number` remain unencrypted in `users` for profile lookup and personalization.
  - Public `/query` does not enforce an authenticated user login or per-IP daily token quota yet (`PLANNED`).

## Proposed MVP controls

Treat chat input and retrieved content as untrusted; enforce `WHATSAPP_APP_SECRET` in production, add user authentication for web personalization/paid tiers, use Redis-backed rate limiting with proxy headers behind load balancers, and keep administrator and private farmer-data workflows isolated behind explicit authorization.
