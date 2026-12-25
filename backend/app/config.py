from pathlib import Path
from dotenv import load_dotenv
import os

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DATABASE_URL = os.getenv("DATABASE_URL")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME")
DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")

# Vector Retrieval Config (Local FastEmbed all-MiniLM-L6-v2)
RAG_SIMILARITY_THRESHOLD = float(os.getenv("RAG_SIMILARITY_THRESHOLD", "0.45"))

# LLM Provider Configuration ("gemini" or "groq")
LLM_PROVIDER = os.getenv(
    "LLM_PROVIDER",
    "gemini" if os.getenv("GEMINI_API_KEY") else ("groq" if os.getenv("GROQ_API_KEY") else "gemini"),
).lower()

# Google Gemini Configs (Primary Chat Completions)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

# GroqCloud Configs (Fallback / Secondary Chat Completions)
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
GROQ_MODEL = os.getenv("GROQ_MODEL", os.getenv("CHAT_MODEL", "qwen/qwen3.8-27b"))

# Fallback Flag (default fallback if Supabase DB is unreachable)
ENABLE_GROQ_FALLBACK = os.getenv("ENABLE_GROQ_FALLBACK", "true").lower() in ("true", "1", "yes")
GEMINI_FAILOVER_COOLDOWN_SECONDS = int(os.getenv("GEMINI_FAILOVER_COOLDOWN_SECONDS", "60"))

# WhatsApp API Configs
WHATSAPP_TOKEN = os.getenv("WHATSAPP_TOKEN")
WHATSAPP_PHONE_NUMBER_ID = os.getenv("WHATSAPP_PHONE_NUMBER_ID")
WHATSAPP_VERIFY_TOKEN = os.getenv("WHATSAPP_VERIFY_TOKEN")
WHATSAPP_APP_SECRET = os.getenv("WHATSAPP_APP_SECRET")

# Admin / Operational Endpoint Auth
ADMIN_API_KEY = os.getenv("ADMIN_API_KEY")

# Application-layer Chat History Encryption
CHAT_ENCRYPTION_KEY = os.getenv("CHAT_ENCRYPTION_KEY")
CHAT_ENCRYPTION_REQUIRED = os.getenv("CHAT_ENCRYPTION_REQUIRED", "false").lower() in ("true", "1", "yes")

# Upstash Redis (Optional fail-open backend cache via REST API)
UPSTASH_REDIS_REST_URL = os.getenv("UPSTASH_REDIS_REST_URL")
UPSTASH_REDIS_REST_TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN")
UPSTASH_REDIS_CACHE_TTL_SECONDS = int(os.getenv("UPSTASH_REDIS_CACHE_TTL_SECONDS", "300"))
UPSTASH_REDIS_SETTINGS_TTL_SECONDS = int(os.getenv("UPSTASH_REDIS_SETTINGS_TTL_SECONDS", "30"))
UPSTASH_REDIS_FAQ_TTL_SECONDS = int(os.getenv("UPSTASH_REDIS_FAQ_TTL_SECONDS", "3600"))

CORS_ORIGINS = [
	origin.strip()
	for origin in os.getenv(
		"CORS_ORIGINS",
		"http://localhost:5173,http://127.0.0.1:5173",
	).split(",")
	if origin.strip()
]


