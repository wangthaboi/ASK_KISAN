# Endpoint reference

| Method | Path | Current behavior | Status |
| --- | --- | --- | --- |
| GET | `/` | Returns welcome message and running status. | Implemented |
| GET | `/health` | Returns healthy/online status. | Implemented |
| GET | `/version` | Returns API name and version `1.0.0`. | Implemented |
| GET | `/tables` | Protected by `X-Admin-Key`; calls database helper to return table names. | Implemented; admin-authenticated |
| POST | `/sync-embeddings` | Protected by `X-Admin-Key` and `5/minute` IP limit; syncs unindexed records to `vector_embeddings`. | Implemented; admin-authenticated |
| PATCH | `/admin/fpos/{fpo_id}/plan` | Protected by `X-Admin-Key`; updates `fpos.plan_type` (`Free`, `Pro`, `Ultra`) for all non-higher-tier FPO members without overwriting personal `users.user_type`. | Implemented; admin-authenticated |
| POST | `/admin/fpos/{fpo_id}/members` | Protected by `X-Admin-Key`; duplicate-safe bulk link/pre-registration of FPO farmers by phone (updating official `name` and `fpo_id` on existing users without overwriting `users.user_type` or starting trials on insert). | Implemented; admin-authenticated |
| POST | `/query` | Validates an anonymous farmer question, retrieves grounded source material, and returns an AI answer with source identifiers. | Implemented; anonymous only (`user_id` not accepted) |
| GET / POST | `/whatsapp/webhook` | Verifies Meta webhook challenge and processes HMAC-verified WhatsApp text, interactive reply button/list taps, voice, and crop image messages asynchronously using BSUID/phone identity; outbound advisories with follow-up options attach Reply Buttons (`Option 1` / `Option 2`, splitting messages >1,024 chars with plain-text fallback). | Implemented |

## `POST /query`

This development-only public endpoint has no authentication. It is limited to **10 requests per minute per client IP**.

Request:

```json
{
  "question": "How should I water rice?",
  "language": "en",
  "session_id": "optional-client-session-id"
}
```

- `question` is required, trimmed, and limited to 1,000 characters.
- `language` is optional and defaults to `en`.
- `session_id` is optional and limited to 128 characters. It enables anonymous, session-scoped follow-up option resolution (`"1"`, `"Option 1"`, `"One"`, `"two"`, etc.) against recent turns persisted in `web_chat_history` without creating user accounts or storing PII.

Successful response:

```json
{
  "answer": "…",
  "sources": ["crop_production_guides:8"],
  "session_id": "2fc0d539-1f2b-4e86-8f95-5c6876285dca",
  "follow_up_questions": ["Question 1?", "Question 2?"]
}
```

`sources` is `null` when no retrieved record supported the response. Source values identify the authoritative table and record ID without exposing database connection details. The route returns `422` for invalid input, `429` when rate-limited, and `503` when its retrieval, database, or model dependency is unavailable.
