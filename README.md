# 💼 MEETBOT — Personal Job Hunter Agent

> **Exclusive Career Assistant for Meet Panchal**  
> Dual-Track Job Discovery | Honest Resume-Based Drafts | Telegram + Gmail Alerts

---

## 🎯 Overview

MeetBot runs **automatically 24/7 every 20 minutes** (`Asia/Kolkata`) on startup—discovering, filtering, matching, saving, and pushing new job & internship openings to **Telegram** and **Gmail (`panchalmeet548@gmail.com`)** without any button clicks or manual commands. When zero new matching jobs are found, it stays completely silent.

1. **Track 1 — Full Stack / Software Development**
   - Evaluates Meet as a working professional (**Full Stack Developer** at Decent Infoways; previously Moltech Pvt. Ltd. and TechMicra IT Solution).
   - Targets Full Stack, React.js, Next.js, Python, Django, .NET, C#, Laravel, PHP, Backend, and Software Engineer roles.
2. **Track 2 — AI / Machine Learning (Entry-Level)**
   - Evaluates Meet as an entry-level/fresher candidate transitioning into AI/ML.
   - Includes AI/ML internships, paid internships, fresher hiring, trainee roles, and training-provided programs without rejecting for lack of prior AI/ML work experience.

### 📍 Target Locations
- **Ahmedabad, Gujarat**
- **Gandhinagar, Gujarat**
- **Remote** (India / Worldwide eligible in India)
- **Hybrid** (India)

---

## 📁 System Architecture

```text
├── config.py           # Telegram, Gmail SMTP, private resume storage & location settings
├── resume_manager.py   # PDF/DOCX parser & private persistent resume/profile manager
├── job_scraper.py      # Multi-source job scraper (Internshala, Remotive, RemoteOK, Arbeitnow)
├── job_engine.py       # Dual-track resume matcher & personalized application email generator
├── email_notifier.py   # HTML + plain-text Gmail notification sender (to panchalmeet548@gmail.com)
├── chat_cleaner.py     # SQLite tracker (jobs_seen, candidate_profiles, 24h auto-delete + pin shield)
├── bot.py              # Telegram bot commands, resume upload handler & 24/7 job watcher
├── main.py             # Application entry point
├── verify_status.py    # Diagnostic health check script
├── assets/Meet_Resume.pdf # Default candidate resume loaded securely on startup
├── test_job_hunter.py  # Unit tests for resume parsing, tracks, drafts, dedup & SMTP
└── test_chat_cleaner.py # Unit tests for 24h auto-delete & pin protection
```

---

## 🚀 Setup & Launch

1. **Configure Environment:**
   Copy `.env.example` to `.env` and set your credentials:
   ```env
   TELEGRAM_BOT_TOKEN=your_telegram_bot_token_here
   TELEGRAM_CHAT_ID=your_telegram_chat_id_here
   NOTIFICATION_EMAIL=panchalmeet548@gmail.com
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=465
   SMTP_USE_SSL=true
   SMTP_USER=your_sender_gmail@gmail.com
   SMTP_APP_PASSWORD=your_16_char_gmail_app_password
   ```

2. **Install Dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

3. **Run MeetBot:**
   ```bash
   python main.py
   ```

---

## 💬 Telegram Bot Commands

- `/start` — Register chat & open Job Hunter dashboard
- `/jobs` (or `/job_scan`) — Trigger live dual-track scan (Telegram + Gmail alert)
- `/fullstack` — Browse top Track 1 (Full Stack / Software Dev) matches
- `/aiml` — Browse top Track 2 (AI/ML Internships, Freshers & Trainees) matches
- `/job <id>` — View full job description, required skills & full personalized email draft
- `/resume` — View your private parsed resume profile (or upload a PDF/DOCX file in chat to replace it)
- `/email_test` — Send a test notification email to `panchalmeet548@gmail.com`
- `/rules` — Review matching rules & safety safeguards
- `/clear` — Instantly clear unpinned chat history (pinned messages stay safe)
