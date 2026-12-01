import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import sqlite3
import config
import chat_cleaner
import resume_manager
import email_notifier


def run_diagnostics():
    print("=" * 60)
    print(" 💼 MEETBOT PERSONAL JOB HUNTER — DIAGNOSTIC CHECK")
    print("=" * 60)

    # 1. Telegram Notification Recipients
    print("\n1. 📡 TELEGRAM NOTIFICATION RECIPIENTS:")
    subscribers = config.get_subscribers()
    if subscribers:
        print(f"   ✅ Registered Chat IDs: {list(subscribers)}")
    else:
        print("   ⚠️ No chat IDs registered yet! Open your bot in Telegram and send /start.")

    # 2. SQLite Database & 24-Hour Chat Cleaner
    print("\n2. 🗄️ DATABASE & 24-HOUR CHAT CLEANER:")
    db_path = config.DB_FILE
    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM messages;")
        total_msgs = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM messages WHERE is_pinned = 1;")
        pinned_msgs = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM messages WHERE is_pinned = 0;")
        unpinned_msgs = cursor.fetchone()[0]
        conn.close()

        job_stats = chat_cleaner.get_job_stats()
        v_counts = chat_cleaner.get_vacancy_status_counts()
        print(f"   ✅ Database Active: {db_path.name}")
        print(f"   • Tracked Messages       : {total_msgs} (Auto-expiring: {unpinned_msgs}, Pinned: {pinned_msgs})")
        print(
            f"   • Tracked Jobs           : {job_stats['total']} "
            f"(Full Stack: {job_stats['full_stack']} | AI/ML: {job_stats['ai_ml']} | Applied: {job_stats['applied']})"
        )
        print(f"   • Vacancy Statuses       : {v_counts}")
    else:
        print("   ℹ️ Database not created yet. It initializes automatically on startup.")

    # 3. Resume & Profile Extraction
    print("\n3. 📄 RESUME PROFILE & PRIVATE STORAGE:")
    profile = resume_manager.ensure_default_resume_loaded()
    if profile:
        print(f"   ✅ Active Resume         : {profile.get('source_filename')} ({len(profile.get('skills', {}).get('all', []))} skills)")
        print(f"   • Current Role          : {profile.get('current_role')} @ {profile.get('current_company')}")
        print(f"   • Candidate Contact     : {profile.get('phone')} | {profile.get('email')}")
    else:
        print("   ⚠️ No resume found in assets/ or private storage.")

    # 4. Location, Track & Gmail Config
    print("\n4. 📬 JOB HUNTER SCHEDULE & GMAIL DELIVERY:")
    print(f"   • Timezone              : {config.TIMEZONE}")
    print(f"   • Target Locations      : {', '.join(config.JOB_TARGET_LOCATIONS)}")
    print(f"   • Scan Interval         : Every {config.JOB_SCAN_INTERVAL_SECONDS}s")
    print(f"   • Notification Gmail    : {config.NOTIFICATION_EMAIL} (SMTP Configured: {email_notifier.is_email_configured()})")
    print(f"   • Auto-Delete Cleaner   : Every {config.CLEANUP_INTERVAL_SECONDS}s (Deletes unpinned messages > {config.AUTO_DELETE_HOURS}h)")

    print("\n" + "=" * 60)
    print(" Ready! Run 'python main.py' or 'python bot.py' to run MeetBot 24/7.")
    print("=" * 60)


if __name__ == "__main__":
    run_diagnostics()
