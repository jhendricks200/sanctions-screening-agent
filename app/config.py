"""Settings read from .env (and atlas-credentials.env for the Mongo URI)."""
import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
load_dotenv(ROOT / "atlas-credentials.env")  # does not override values already set

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-4-neon")
MONGODB_URI = os.getenv("MONGODB_URI", "")
MONGODB_DB = os.getenv("MONGODB_DB", "sanctions_demo")
YOU_API_KEY = os.getenv("YOU_API_KEY", "")
RESEARCH_MODE = os.getenv("RESEARCH_MODE", "live")  # live | cache_only
TRIGGER_MODE = os.getenv("TRIGGER_MODE", "change_stream")  # change_stream | polling
NAME_STRONG = int(os.getenv("NAME_STRONG", "90"))
NAME_POSSIBLE = int(os.getenv("NAME_POSSIBLE", "75"))
ENTITY_STRONG = int(os.getenv("ENTITY_STRONG", "95"))
SCREEN_BACKEND = os.getenv("SCREEN_BACKEND", "atlas")  # atlas | memory: where fuzzy name candidates come from
CASE_MEMORY = os.getenv("CASE_MEMORY", "on")  # on | off: Cognee memory of held cases (M4)
# strict | standard | loose: moves only the gate's uncertain zone (close name, no date-of-birth match)
STRICTNESS = os.getenv("STRICTNESS", "standard").strip().lower()
WORKER_PARALLEL = int(os.getenv("WORKER_PARALLEL", "3"))  # payments the worker processes at once
RESEND_API_KEY = os.getenv("RESEND_API_KEY", "")
# Resend's test sender delivers only to the account owner's own address, until a domain is verified.
RESEND_FROM = os.getenv("RESEND_FROM", "Clearhold <onboarding@resend.dev>")
REQUEST_EMAIL_DEFAULT = os.getenv("REQUEST_EMAIL_DEFAULT", "")  # used when a payment has no contact_email
ARCHIL_API_KEY = os.getenv("ARCHIL_API_KEY", "")
ARCHIL_REGION = os.getenv("ARCHIL_REGION", "aws-us-east-1")
ARCHIL_DISK = os.getenv("ARCHIL_DISK", "sanctions-data")  # disk name; holds sdn.csv, alt.csv and Data/

SDN_CSV = ROOT / "sdn.csv"
ALT_CSV = ROOT / "alt.csv"
DATA_DIR = ROOT / "Data"
CACHE_DIR = ROOT / "cache"
