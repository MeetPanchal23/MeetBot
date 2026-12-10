import os
import json
from pathlib import Path
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Base Bot Config (Reads production or legacy env vars)
BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN") or os.environ.get("BOT_TOKEN", "")
ADMIN_USER_ID = os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("ADMIN_USER_ID") or os.environ.get("CHAT_ID", "")

# Target User Profile
TARGET_USER = os.getenv("TARGET_USER", "Meet Panchal")

# Timezone & Schedule Settings
TIMEZONE = os.getenv("TIMEZONE", "Asia/Kolkata")

# Storage for dynamic notification subscribers
SUBSCRIBERS_FILE = Path(__file__).parent / "subscribers.json"

# Auto-Disappearing Chat Configuration (Default: 24 Hours)
AUTO_DELETE_HOURS = float(os.getenv("AUTO_DELETE_HOURS", "24"))
CLEANUP_INTERVAL_SECONDS = int(os.getenv("CLEANUP_INTERVAL_SECONDS", "60"))

# Database path (configurable for persistent volumes)
db_env = os.environ.get("DATABASE_PATH")
if db_env:
    DB_FILE = Path(db_env)
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
else:
    DB_FILE = Path(__file__).parent / "chat_history.db"

# =======================================================
# PERSONAL JOB HUNTER CONFIGURATION
# =======================================================
CANDIDATE_NAME = os.getenv("CANDIDATE_NAME", TARGET_USER)
CANDIDATE_PHONE = os.getenv("CANDIDATE_PHONE", "+91 8160182439")
CANDIDATE_EMAIL = os.getenv("CANDIDATE_EMAIL", "panchalmeet23450@gmail.com")

# Bot Notification Email Recipient (Meet's configured Gmail)
NOTIFICATION_EMAIL = os.getenv("NOTIFICATION_EMAIL", "panchalmeet548@gmail.com")

# SMTP Settings for sending email notifications to NOTIFICATION_EMAIL
SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com")
SMTP_PORT = int(os.getenv("SMTP_PORT", "465"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_APP_PASSWORD = os.getenv("SMTP_APP_PASSWORD", "")
SMTP_USE_SSL = os.getenv("SMTP_USE_SSL", "true").lower() in ("1", "true", "yes")

# Secure Persistent Resume & Bot Asset Storage (never exposed via HTTP)
DEFAULT_RESUME_ASSET = Path(__file__).parent / "assets" / "Meet_Resume.pdf"
BOT_AVATAR_FILE = Path(__file__).parent / "assets" / "meetbot_avatar.png"
resume_dir_env = os.environ.get("RESUME_STORAGE_DIR")
if resume_dir_env:
    RESUME_STORAGE_DIR = Path(resume_dir_env)
else:
    RESUME_STORAGE_DIR = DB_FILE.parent / "private_resumes"

# Job Hunter Schedule & Location Preferences
JOB_SCAN_INTERVAL_SECONDS = int(os.getenv("JOB_SCAN_INTERVAL_SECONDS", "900"))  # 15 minutes
JOB_VERIFY_LINKS = os.getenv("JOB_VERIFY_LINKS", "true").lower() in ("1", "true", "yes")
JOB_RETRY_ATTEMPTS = int(os.getenv("JOB_RETRY_ATTEMPTS", "2"))
JOB_MAX_NOTIFY_PER_SCAN = int(os.getenv("JOB_MAX_NOTIFY_PER_SCAN", "15"))
COMPANY_COOLDOWN_HOURS = float(os.getenv("COMPANY_COOLDOWN_HOURS", "24"))
HIGH_CHANCE_MATCH_SCORE = int(os.getenv("HIGH_CHANCE_MATCH_SCORE", "80"))
VACANCY_REVERIFY_AGE_SECONDS = int(os.getenv("VACANCY_REVERIFY_AGE_SECONDS", "900"))
VACANCY_CLOSED_RECHECK_SECONDS = int(os.getenv("VACANCY_CLOSED_RECHECK_SECONDS", "21600"))
VACANCY_MAX_REVERIFY_PER_CYCLE = int(os.getenv("VACANCY_MAX_REVERIFY_PER_CYCLE", "35"))
JOB_TARGET_LOCATIONS = ["Ahmedabad", "Gandhinagar", "Remote", "Hybrid"]

def get_subscribers() -> set:
    """Returns set of chat IDs to receive automated push alerts."""
    subscribers = set()
    
    # Check env TELEGRAM_CHAT_ID, ADMIN_USER_ID, or CHAT_ID
    for env_key in ["TELEGRAM_CHAT_ID", "ADMIN_USER_ID", "CHAT_ID"]:
        env_val = os.getenv(env_key)
        if env_val and env_val.strip():
            try:
                subscribers.add(int(env_val.strip()))
            except ValueError:
                pass

    if SUBSCRIBERS_FILE.exists():
        try:
            with open(SUBSCRIBERS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list):
                    for cid in data:
                        subscribers.add(int(cid))
        except Exception:
            pass
            
    return subscribers

def add_subscriber(chat_id: int):
    """Registers a chat ID to receive automated alerts."""
    subscribers = get_subscribers()
    subscribers.add(int(chat_id))
    try:
        with open(SUBSCRIBERS_FILE, "w", encoding="utf-8") as f:
            json.dump(list(subscribers), f)
    except Exception as e:
        print(f"Error saving subscriber: {e}")
