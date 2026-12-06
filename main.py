import sys
import logging

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

import config
from bot import run_resilient_polling, start_health_server

logging.basicConfig(
    format="%(asctime)s - [%(levelname)s] - %(name)s: %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("MeetBotMain")


def main():
    print("""
    ========================================================
       [MEETBOT]: PERSONAL JOB HUNTER AGENT
       Client: Meet Panchal
       Locations: Ahmedabad | Gandhinagar | Remote | Hybrid
       Tracks: Track 1 (Full Stack) | Track 2 (AI/ML Entry-Level)
    ========================================================
    """)

    tok_low = (config.BOT_TOKEN or "").lower()
    if not tok_low or "your_bot_token" in tok_low or "your_telegram_bot_token" in tok_low:
        logger.error("BOT_TOKEN is missing or invalid in .env! Please set your Telegram bot token.")
        sys.exit(1)

    start_health_server()
    logger.info("Initializing MeetBot Personal Job Hunter Application...")
    run_resilient_polling()


if __name__ == "__main__":
    main()
