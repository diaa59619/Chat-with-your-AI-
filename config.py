"""
config.py - all settings in one place, read from environment variables.

Copy .env.example to .env and edit it. Nothing secret is hard-coded here.
"""
import os


def _load_dotenv(path: str = ".env") -> None:
    """Tiny .env reader (so students don't need an extra library).
    Lines look like KEY=value. Existing environment variables win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


# ---- LLM ------------------------------------------------------------------
# LLM_PROVIDER: "offline" (no API key needed, rule-based), "anthropic", or "openai"
# ("openai" also works with any OpenAI-compatible server via LLM_BASE_URL,
#  e.g. a local Ollama server or Groq).
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "offline").lower()
LLM_API_KEY = os.environ.get("LLM_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL", "")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "")
LLM_TIMEOUT_SECONDS = _int("LLM_TIMEOUT_SECONDS", 60)

# ---- Uploads & sessions ---------------------------------------------------
MAX_UPLOAD_MB = _int("MAX_UPLOAD_MB", 50)
SESSION_TTL_MINUTES = _int("SESSION_TTL_MINUTES", 60)
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(__file__), "..", "tmp_sessions"))
STORE_FEEDBACK = os.environ.get("STORE_FEEDBACK", "true").lower() == "true"

# ---- Sandbox --------------------------------------------------------------
SANDBOX_TIMEOUT_SECONDS = _int("SANDBOX_TIMEOUT_SECONDS", 20)
SANDBOX_MEMORY_MB = _int("SANDBOX_MEMORY_MB", 2048)
MAX_RETRIES = _int("MAX_RETRIES", 3)

# ---- Display / safety -----------------------------------------------------
DISPLAY_ROW_LIMIT = 100
RATE_LIMIT_PER_MINUTE = _int("RATE_LIMIT_PER_MINUTE", 60)
PROFILE_SAMPLE_ROWS = 200_000      # profile on a sample for huge files
MAX_COLUMNS_TO_LLM = 60            # very wide files: only send relevant columns

os.makedirs(DATA_DIR, exist_ok=True)
