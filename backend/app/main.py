import asyncio
import hmac
import logging
from contextlib import asynccontextmanager
from uuid import uuid4

logger = logging.getLogger(__name__)

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from slowapi import Limiter, _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.util import get_remote_address

from app.api.query import QueryRequest, QueryResponse
from app.api.whatsapp import router as whatsapp_router
from app.config import ADMIN_API_KEY, CORS_ORIGINS
from app.database.test_db import get_tables
from app.services.embedding_service import auto_sync_embeddings_worker, run_sync_pipeline
from app.services.crypto_service import ensure_encryption_ready
from app.services.fpo_service import import_fpo_members, set_fpo_plan
from app.services.history_service import get_web_session_history, save_web_session_turn
from app.services.query import (
    answer_question,
    extract_followup_questions,
    normalize_whatsapp_formatting,
    resolve_followup_selection,
)
from app.services.redis_service import cache_faq_answer, get_cached_faq_answer


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifecycle: background tasks startup and clean termination."""
    try:
        from app.database.schema import init_db
        init_db()
    except Exception as exc:
        logger.warning("Database init_db on startup encountered an issue: %s", exc)
    try:
        ensure_encryption_ready()
    except Exception as exc:
        logger.error("Chat encryption configuration error on startup: %s", exc)
    sync_task = asyncio.create_task(auto_sync_embeddings_worker())
    yield
    sync_task.cancel()
    try:
        await sync_task
    except asyncio.CancelledError:
        pass


app = FastAPI(
    title="ASK KISAN API",
    description="Backend API for the ASK KISAN chatbot",
    version="1.0.0",
    lifespan=lifespan,
)

limiter = Limiter(key_func=get_remote_address)
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.get("/")
async def root():
    return {
        "message": "Welcome to ASK KISAN API",
        "status": "running"
    }


@app.get("/health")
async def health():
    return {
        "status": "healthy",
        "server": "online"
    }

app.include_router(whatsapp_router)


@app.get("/version")
async def version():
    return {
        "api": "ASK KISAN",
        "version": "1.0.0"
    }


def require_admin_key(x_admin_key: str | None = Header(default=None, alias="X-Admin-Key")) -> None:
    """Protect operational and diagnostic endpoints using a server-configured admin key."""
    expected = (ADMIN_API_KEY or "").strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Operational endpoint is disabled because ADMIN_API_KEY is not configured.",
        )
    if not x_admin_key or not hmac.compare_digest(x_admin_key.strip(), expected):
        raise HTTPException(
            status_code=403,
            detail="Invalid or missing admin credentials.",
        )


@app.get("/tables", dependencies=[Depends(require_admin_key)])
def tables():
    return get_tables()


@app.post("/sync-embeddings", dependencies=[Depends(require_admin_key)])
@limiter.limit("5/minute")
async def sync_embeddings(request: Request):
    """Manually or webhook-triggered on-demand sync of database records to vector_embeddings."""
    try:
        results = run_sync_pipeline()
        return {
            "status": "success",
            **results
        }
    except Exception as error:
        logger.exception("Embedding synchronization failed: %s", error)
        raise HTTPException(
            status_code=500,
            detail="Embedding synchronization failed.",
        ) from error


class FpoPlanUpdateRequest(BaseModel):
    plan_type: str = Field(..., min_length=1, max_length=50)


class FpoMemberInput(BaseModel):
    phone_number: str = Field(..., min_length=1, max_length=32)
    name: str | None = Field(default=None, max_length=255)
    location: str | None = Field(default=None, max_length=255)
    user_type: str | None = Field(default=None, max_length=50)


class FpoMemberImportRequest(BaseModel):
    members: list[FpoMemberInput] = Field(..., min_length=1, max_length=5000)


@app.patch("/admin/fpos/{fpo_id}/plan", dependencies=[Depends(require_admin_key)])
def update_fpo_plan(fpo_id: int, payload: FpoPlanUpdateRequest):
    """Set an FPO's subscription tier ('Free', 'Pro', 'Ultra') without altering personal paid tiers."""
    try:
        return set_fpo_plan(fpo_id, payload.plan_type)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err)) from err
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err


@app.post("/admin/fpos/{fpo_id}/members", dependencies=[Depends(require_admin_key)])
def add_fpo_members(fpo_id: int, payload: FpoMemberImportRequest):
    """Bulk-link or pre-register FPO farmers by phone number without creating duplicates."""
    try:
        return import_fpo_members(fpo_id, [m.model_dump() for m in payload.members])
    except LookupError as err:
        raise HTTPException(status_code=404, detail=str(err)) from err


@app.post("/query", response_model=QueryResponse)
@limiter.limit("10/minute")
async def query(request: Request, payload: QueryRequest) -> QueryResponse:
    """Answer an anonymous farmer question using retrieved source content."""
    session_id = (payload.session_id or "").strip() or str(uuid4())
    try:
        ensure_encryption_ready()
        web_history = get_web_session_history(session_id)
        resolved_question, option_error = resolve_followup_selection(payload.question, web_history)
        if option_error:
            save_web_session_turn(session_id, "user", payload.question)
            save_web_session_turn(session_id, "assistant", option_error)
            return QueryResponse(
                answer=option_error,
                sources=["followup-clarification"],
                session_id=session_id,
            )

        cached_faq = get_cached_faq_answer(resolved_question, payload.language) if not web_history else None
        if cached_faq is not None:
            answer, sources = cached_faq
        else:
            answer, sources = answer_question(resolved_question, payload.language)
            answer = normalize_whatsapp_formatting(answer)
            if not web_history:
                cache_faq_answer(resolved_question, payload.language, answer, sources)
        save_web_session_turn(session_id, "user", payload.question)
        save_web_session_turn(session_id, "assistant", answer)
    except Exception as error:
        logger.exception("Error processing /query request: %s", error)
        # Configuration and upstream/database failures must not leak to public clients.
        raise HTTPException(
            status_code=503,
            detail="Ask Kisan is temporarily unable to answer questions. Please try again shortly.",
        ) from error

    return QueryResponse(
        answer=answer,
        sources=sources,
        session_id=session_id,
        follow_up_questions=extract_followup_questions(answer) or None,
    )
