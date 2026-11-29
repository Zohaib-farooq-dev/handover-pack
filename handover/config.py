"""Environment config. Every secret comes from env vars; nothing is read from the repo."""
import os

from dotenv import load_dotenv

load_dotenv(".env.local")
load_dotenv()


class ConfigError(RuntimeError):
    pass


def require(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigError(f"Missing environment variable {name}. See .env.example.")
    return value


# LLM gateway: any OpenAI-compatible endpoint (LiteLLM, or Anthropic's /v1/ during development).
LLM_BASE_URL = os.getenv("LITELLM_BASE_URL", "").strip()
LLM_API_KEY = os.getenv("LITELLM_API_KEY", "").strip()
LLM_MODEL = os.getenv("LITELLM_MODEL", "").strip()
LLM_MODEL_FAST = os.getenv("LITELLM_MODEL_FAST", "").strip() or LLM_MODEL  # cheaper model for the Quiz Grader (reference-answer matching)
LLM_EFFORT = os.getenv("LLM_EFFORT", "").strip()  # reasoning_effort sent on every call when set (low, medium, high); thinking tokens are output tokens
# Anthropic keys that are not workspace-scoped need this header on the compatibility layer.
LLM_HEADERS = (
    {"anthropic-workspace-id": os.environ["ANTHROPIC_WORKSPACE_ID"]}
    if os.getenv("ANTHROPIC_WORKSPACE_ID")
    else None
)

GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()

# Optional pack storage (Upstash Redis over REST). Without it nothing is stored and share links are not offered.
UPSTASH_URL = os.getenv("UPSTASH_REDIS_REST_URL", "").strip().rstrip("/")
UPSTASH_TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN", "").strip()

JIRA_BASE_URL = os.getenv("JIRA_BASE_URL", "").strip().rstrip("/")
JIRA_EMAIL = os.getenv("JIRA_EMAIL", "").strip()
JIRA_API_TOKEN = os.getenv("JIRA_API_TOKEN", "").strip()

# Email: Gmail SMTP with an app password. Who gets mail is set per pack in the Share popup, never here. Optional.
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "").strip()
SMTP_PASS = os.getenv("SMTP_PASS", "").strip().replace(" ", "")  # Google shows app passwords with spaces
MAIL_FROM = os.getenv("MAIL_FROM", f"Handover Pack <{SMTP_USER}>").strip()
APP_URL = os.getenv("APP_URL", "").strip().rstrip("/")  # absolute links in email and the URL QStash calls back; falls back to the request's own host
QSTASH_URL = os.getenv("QSTASH_URL", "https://qstash.upstash.io").strip().rstrip("/")  # the region's URL from the console; EU is the default
QSTASH_TOKEN = os.getenv("QSTASH_TOKEN", "").strip()  # Upstash QStash: runs the HR brief after the run, no browser needed
# Counter-offer rule: an offer at or above this multiple of current pay is not matched (it breaks the band and pay fairness).
COUNTER_MAX_RAISE = float(os.getenv("COUNTER_MAX_RAISE", "1.5"))

# Budgets keep one run inside Vercel's 300 s limit and the LiteLLM spend cap.
MAX_ITEMS = int(os.getenv("MAX_ITEMS", "25"))            # PRs or commits read in depth by the LLM per run (hard cap in the form and the API; the form defaults to 10)
POOL_ITEMS = int(os.getenv("POOL_ITEMS", "60"))          # PRs or commits scanned (metadata and file lists, no LLM) to pick those
MAX_PATCH_CHARS = int(os.getenv("MAX_PATCH_CHARS", "1500"))  # per file, per item
MAX_FILES_PER_ITEM = int(os.getenv("MAX_FILES_PER_ITEM", "8"))
MAX_TOKENS_PER_RUN = int(os.getenv("MAX_TOKENS_PER_RUN", "400000"))
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "120"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "16000"))
REVISE_DEADLINE_S = float(os.getenv("REVISE_DEADLINE_S", "200"))  # skip the revision round when a run is already this old
RUN_TIMEOUT_S = float(os.getenv("RUN_TIMEOUT_S", "280"))


# A public demo keeps its model budget: so many runs an hour and a day, counted across everyone. Unset = no guard (local).
RUN_LIMIT_HOUR = int(os.getenv("RUN_LIMIT_HOUR", "0"))
RUN_LIMIT_DAY = int(os.getenv("RUN_LIMIT_DAY", "0"))
RUN_COST_ESTIMATE = float(os.getenv("RUN_COST_ESTIMATE", "0.8"))  # dollars one run may cost; a run does not start when the gateway key has less left
AUTHOR_EMAIL = os.getenv("AUTHOR_EMAIL", "").strip()  # told when a limit is reached; nothing else, no pack details
DEMO_PACK_URL = os.getenv("DEMO_PACK_URL", "").strip()  # a finished pack's lead link, offered on the empty page; unset = no button


def llm_configured() -> bool:
    return bool(LLM_BASE_URL and LLM_API_KEY and LLM_MODEL)


def mail_configured() -> bool:
    return bool(SMTP_USER and SMTP_PASS)
