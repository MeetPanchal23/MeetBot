import os
import sys
import time
import asyncio
import datetime
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from typing import Optional

import pytz

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.request import HTTPXRequest
try:
    from telegram import InputProfilePhotoStatic
except ImportError:  # pragma: no cover - fallback for older python-telegram-bot
    InputProfilePhotoStatic = None
from telegram.constants import ParseMode
from telegram.error import BadRequest, Conflict, NetworkError, RetryAfter, TelegramError, TimedOut
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    ExtBot,
    filters,
)

import config
import chat_cleaner
import resume_manager
import job_scraper
import job_engine
import email_notifier
import vacancy_verifier

# Setup Logging
logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("MeetBotJobHunter")

# Single-instance scheduler & non-overlapping scan guards
_SCAN_LOCK: Optional[asyncio.Lock] = None
_SCAN_LOCK_LOOP: Optional[asyncio.AbstractEventLoop] = None
_SCHEDULER_TASK: Optional[asyncio.Task] = None
_CLEANER_TASK: Optional[asyncio.Task] = None
_STARTED_AT: float = time.time()
_LAST_SCAN_AT: float = 0.0
_LAST_SCAN_STATUS: str = "initializing"


def _get_scan_lock() -> asyncio.Lock:
    """Returns an asyncio.Lock bound to the current running event loop."""
    global _SCAN_LOCK, _SCAN_LOCK_LOOP
    loop = asyncio.get_running_loop()
    if _SCAN_LOCK is None or _SCAN_LOCK_LOOP is not loop:
        _SCAN_LOCK = asyncio.Lock()
        _SCAN_LOCK_LOOP = loop
    return _SCAN_LOCK


class TrackedBot(ExtBot):
    """Custom ExtBot that automatically logs outgoing messages for 24h auto-deletion."""

    async def send_message(self, *args, **kwargs):
        msg = await super().send_message(*args, **kwargs)
        if msg and msg.chat and msg.message_id:
            sent_at = msg.date.timestamp() if msg.date else None
            chat_cleaner.record_message(msg.chat.id, msg.message_id, sent_at=sent_at)
        return msg

    async def send_photo(self, *args, **kwargs):
        msg = await super().send_photo(*args, **kwargs)
        if msg and msg.chat and msg.message_id:
            sent_at = msg.date.timestamp() if msg.date else None
            chat_cleaner.record_message(msg.chat.id, msg.message_id, sent_at=sent_at)
        return msg

    async def send_document(self, *args, **kwargs):
        msg = await super().send_document(*args, **kwargs)
        if msg and msg.chat and msg.message_id:
            sent_at = msg.date.timestamp() if msg.date else None
            chat_cleaner.record_message(msg.chat.id, msg.message_id, sent_at=sent_at)
        return msg


async def incoming_message_tracker(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Tracks incoming user messages and detects Telegram's native pin actions."""
    if not update.effective_chat or not update.effective_message:
        return
    chat_id = update.effective_chat.id
    msg = update.effective_message

    if msg.pinned_message:
        chat_cleaner.mark_message_pinned(chat_id, msg.pinned_message.message_id, is_pinned=True)
        logger.info(f"User pinned message {msg.pinned_message.message_id} in chat {chat_id}. Protected permanently.")

    sent_at = msg.date.timestamp() if msg.date else None
    chat_cleaner.record_message(chat_id, msg.message_id, sent_at=sent_at)


def get_job_action_keyboard(job_id: int, apply_url: str) -> InlineKeyboardMarkup:
    """Inline controls for a discovered job opportunity (never auto-applies)."""
    keyboard = [
        [
            InlineKeyboardButton("APPLY NOW", url=apply_url or "https://internshala.com"),
            InlineKeyboardButton("JOB DETAILS", callback_data=f"job_detail_{job_id}"),
        ],
        [
            InlineKeyboardButton("SAVE JOB", callback_data=f"job_save_{job_id}"),
            InlineKeyboardButton("MARK APPLIED", callback_data=f"job_apply_{job_id}"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def get_main_keyboard() -> InlineKeyboardMarkup:
    """Quick-action dashboard buttons for MeetBot Personal Job Hunter."""
    keyboard = [
        [
            InlineKeyboardButton("💼 Scan Jobs (Dual Track)", callback_data="cmd_jobs"),
            InlineKeyboardButton("📄 My Resume Profile", callback_data="cmd_resume"),
        ],
        [
            InlineKeyboardButton("💻 Full Stack Jobs", callback_data="cmd_fullstack"),
            InlineKeyboardButton("🤖 AI/ML Intern & Fresher", callback_data="cmd_aiml"),
        ],
        [
            InlineKeyboardButton("📧 Test Email Alert", callback_data="cmd_email_test"),
            InlineKeyboardButton("🧹 Clear Chat", callback_data="cmd_clear"),
        ],
        [
            InlineKeyboardButton("ℹ️ Rules & Commands", callback_data="cmd_rules"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Welcomes Meet, handles job deep-links, and registers chat ID for automated push alerts."""
    chat_id = update.effective_chat.id
    config.add_subscriber(chat_id)

    # Support private deep-links from email notifications: /start job_<id>
    if context.args and context.args[0].startswith("job_"):
        try:
            job_id = int(context.args[0].replace("job_", "").strip())
            job_rec = chat_cleaner.get_job_by_id(job_id)
            if job_rec:
                detail_msg = job_engine.format_telegram_job_detail(job_rec)
                await update.message.reply_text(
                    detail_msg,
                    parse_mode=ParseMode.HTML,
                    reply_markup=get_job_action_keyboard(job_id, job_rec.get("apply_url", "")),
                    disable_web_page_preview=True,
                )
                return
        except ValueError:
            pass

    welcome_text = (
        f"💼 <b>MEETBOT PERSONAL JOB HUNTER | {config.TARGET_USER.upper()}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Meet, your dedicated dual-track AI Job Hunter is active 24/7.\n\n"
        f"📍 <b>Locations:</b> Ahmedabad, Gandhinagar, Remote &amp; Hybrid (India)\n"
        f"💻 <b>Track 1 (Full Stack / Software Dev):</b> Matched to your professional experience\n"
        f"🤖 <b>Track 2 (AI / ML):</b> Entry-level, internships, paid internships, freshers &amp; trainees\n"
        f"🔴 <b>Red Priority Alerts:</b> MNC companies &amp; high-chance matches highlighted in red\n"
        f"⏱️ <b>Auto-Scan:</b> Checks all platforms every 15 minutes (or sends a status update)\n"
        f"📧 <b>Email Notifications:</b> Sent to <code>{config.NOTIFICATION_EMAIL}</code> (drafts only)\n"
        f"📄 <b>Resume:</b> Loaded from <code>assets/Meet_Resume.pdf</code> — upload any PDF/DOCX here to update\n"
        f"⏳ <b>Auto-Clean:</b> Unpinned messages auto-disappear after 24h (pin any message to keep it)\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    await update.message.reply_text(
        welcome_text,
        parse_mode=ParseMode.HTML,
        reply_markup=get_main_keyboard(),
    )

    # If the startup auto-scan saved matches before any subscriber was registered, deliver them now
    pending = chat_cleaner.get_pending_telegram_jobs(limit=config.JOB_MAX_NOTIFY_PER_SCAN)
    if pending:
        for rec in pending:
            try:
                delivered = await broadcast_job_alert(context.application, rec)
                if delivered > 0:
                    chat_cleaner.mark_job_notified(rec["id"], telegram=True)
                    await asyncio.sleep(0.35)
            except Exception as e:
                logger.warning(f"Pending job delivery note for job #{rec.get('id')}: {e}")


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays available Job Hunter commands."""
    help_text = (
        f"📋 <b>MEETBOT AUTOMATIC JOB HUNTER</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 <i>Automatic scanning runs every 15 minutes (24/7, Asia/Kolkata) — no manual action required!</i>\n\n"
        f"<b>Optional Diagnostic &amp; Browse Commands:</b>\n"
        f"• <b>/start</b> — Register chat &amp; open dashboard\n"
        f"• <b>/force_scan</b> (or <b>/jobs</b>) — Optional manual scan &amp; source diagnostics\n"
        f"• <b>/fullstack</b> — Category A: Full Stack / Software Dev matches\n"
        f"• <b>/aiml</b> — Category B: AI / ML Internships, Freshers &amp; Trainees\n"
        f"• <b>/job &lt;id&gt;</b> — View full job details &amp; complete personalized email draft\n"
        f"• <b>/resume</b> — View private parsed resume profile (from <code>assets/</code>)\n"
        f"• <b>/email_test</b> — Send a test notification email to <code>{config.NOTIFICATION_EMAIL}</code>\n"
        f"• <b>/rules</b> — View matching rules &amp; safety safeguards\n"
        f"• <b>/clear</b> — Instantly clear unpinned chat (pinned messages stay safe)\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    await update.message.reply_text(help_text, parse_mode=ParseMode.HTML)


async def cmd_rules(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Explains MeetBot Job Hunter matching and privacy rules."""
    msg_target = update.message if update.message else update.callback_query.message
    rules_text = (
        f"🛡️ <b>MEETBOT JOB HUNTER PROTOCOL | {config.TARGET_USER.upper()}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"1. <b>Locations:</b> Ahmedabad, Gandhinagar, Remote (India), Hybrid (India).\n"
        f"2. <b>Track 1 (Full Stack / Software Dev):</b> Evaluates you as an experienced developer (Decent Infoways, Moltech Pvt. Ltd., TechMicra IT Solution) — never as a fresher.\n"
        f"3. <b>Track 2 (AI / ML):</b> Entry-level/fresher track covering internships, paid internships, freshers, trainees &amp; training-provided roles. Never rejects for lacking prior AI/ML work experience.\n"
        f"4. <b>Strict Separation:</b> Never mixes tracks or misrepresents software dev experience as professional AI/ML experience.\n"
        f"5. <b>Privacy &amp; Approval:</b> Resume is stored privately and never exposed publicly. MeetBot never emails recruiters or applies automatically without your approval.\n"
        f"6. <b>Notifications:</b> Sent to Telegram and <code>{config.NOTIFICATION_EMAIL}</code> with duplicate protection.\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    await msg_target.reply_text(rules_text, parse_mode=ParseMode.HTML)


async def reverify_active_vacancies(
    app: Application,
    notify_telegram: bool = True,
    notify_email: bool = True,
) -> dict:
    """
    Re-verifies previously discovered active/uncertain vacancies (and periodically rechecks
    closed ones for reopenings). Notifies Meet once on important status transitions
    (OPEN -> CLOSED/FILLED/EXPIRED, or CLOSED -> OPEN reopened). Never repeats for OPEN.
    """
    summary = {
        "checked": 0,
        "still_open": 0,
        "closed_transitions": 0,
        "reopened_transitions": 0,
        "uncertain": 0,
    }
    due_jobs = chat_cleaner.get_jobs_for_reverification(
        active_age_seconds=config.VACANCY_REVERIFY_AGE_SECONDS,
        closed_age_seconds=config.VACANCY_CLOSED_RECHECK_SECONDS,
        limit=config.VACANCY_MAX_REVERIFY_PER_CYCLE,
    )
    if not due_jobs:
        return summary

    def _verify_one(rec):
        return rec, vacancy_verifier.verify_vacancy_status(rec)

    def _run_batch():
        with ThreadPoolExecutor(max_workers=6) as pool:
            return list(pool.map(_verify_one, due_jobs))

    try:
        results = await asyncio.wait_for(asyncio.to_thread(_run_batch), timeout=90.0)
    except asyncio.TimeoutError:
        logger.warning("Reverification batch timed out after 90s; continuing cycle.")
        return summary

    for rec, vres in results:
        summary["checked"] += 1
        job_id = rec["id"]
        prev_status, new_status = chat_cleaner.update_vacancy_verification(
            job_id=job_id,
            new_status=vres.vacancy_status,
            is_accepting_applications=vres.is_accepting_applications,
            http_status=vres.http_status,
            confidence=vres.confidence,
            evidence=vres.evidence,
            application_deadline=vres.application_deadline,
            verified_at=vres.verified_at,
        )
        updated_rec = chat_cleaner.get_job_by_id(job_id) or rec

        if new_status == vacancy_verifier.STATUS_OPEN:
            summary["still_open"] += 1
        elif new_status in (vacancy_verifier.STATUS_UNKNOWN, vacancy_verifier.STATUS_UNDER_VERIFICATION):
            summary["uncertain"] += 1

        was_notified_active = bool(rec.get("notified_telegram") or rec.get("notified_email"))
        last_notified_change = rec.get("last_notified_status") or ""

        # Case 1: Previously active/notified vacancy is now CLOSED / FILLED / EXPIRED
        if (
            prev_status != new_status
            and new_status in vacancy_verifier.CLOSED_LIKE_STATUSES
            and (prev_status == vacancy_verifier.STATUS_OPEN or was_notified_active)
        ):
            summary["closed_transitions"] += 1
            if last_notified_change != new_status:
                sent_any = False
                if notify_telegram:
                    msg_html = job_engine.format_telegram_status_update(updated_rec, prev_status, new_status)
                    tg_cnt = await broadcast_message(app, msg_html)
                    if tg_cnt > 0:
                        sent_any = True
                if notify_email:
                    ok, _ = await asyncio.to_thread(
                        email_notifier.send_vacancy_status_change_email,
                        updated_rec,
                        prev_status,
                        new_status,
                        config.NOTIFICATION_EMAIL,
                    )
                    if ok:
                        sent_any = True
                if sent_any or (not notify_telegram and not notify_email):
                    chat_cleaner.mark_status_change_notified(job_id, new_status)

        # Case 2: Previously CLOSED / FILLED / EXPIRED vacancy reopened and verified OPEN
        elif (
            prev_status in vacancy_verifier.CLOSED_LIKE_STATUSES
            and new_status == vacancy_verifier.STATUS_OPEN
            and vres.is_accepting_applications
        ):
            summary["reopened_transitions"] += 1
            if last_notified_change != "REOPENED_OPEN":
                sent_any = False
                if notify_telegram:
                    reopen_msg = job_engine.format_telegram_reopened_alert(updated_rec)
                    tg_cnt = await broadcast_message(
                        app,
                        reopen_msg,
                        reply_markup=get_job_action_keyboard(job_id, updated_rec.get("apply_url", "")),
                    )
                    if tg_cnt > 0:
                        sent_any = True
                if notify_email:
                    ok, _ = await asyncio.to_thread(
                        email_notifier.send_vacancy_status_change_email,
                        updated_rec,
                        prev_status,
                        new_status,
                        config.NOTIFICATION_EMAIL,
                    )
                    if ok:
                        sent_any = True
                if sent_any or (not notify_telegram and not notify_email):
                    chat_cleaner.mark_status_change_notified(job_id, "REOPENED_OPEN")

    return summary


async def execute_job_hunter_scan(
    app: Application,
    trigger_mode: str = "auto",
    notify_telegram: bool = True,
    notify_email: bool = True,
) -> dict:
    """
    Runs a non-overlapping dual-track job scan & ongoing vacancy lifecycle monitor:
    1. Re-verifies existing active/uncertain vacancies (and checks closed jobs for reopenings).
    2. Scans connected sources for newly published opportunities.
    3. Merges cross-platform duplicates into the original vacancy.
    4. Mandatory pre-notification verification before marking any new job OPEN.
    5. Sends notifications ONLY for verified OPEN jobs accepting applications; silent if 0 new OPEN matches.
    """
    lock = _get_scan_lock()
    if lock.locked():
        logger.info(f"[{trigger_mode}] Scan skipped because a previous scan is still running.")
        return {"skipped_overlap": True, "total_scraped": 0, "new_saved": 0, "telegram_sent": 0, "email_sent": False}

    async with lock:
        tz = pytz.timezone(config.TIMEZONE)
        started_at = time.time()
        ist_now = datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S IST")

        stats = {
            "ist_time": ist_now,
            "trigger_mode": trigger_mode,
            "total_scraped": 0,
            "new_saved": 0,
            "new_open": 0,
            "new_closed_skipped": 0,
            "new_uncertain": 0,
            "new_full_stack": 0,
            "new_ai_ml": 0,
            "telegram_sent": 0,
            "email_sent": False,
            "email_status": "",
            "reverify": {},
            "source_report": {},
            "sources_ok": 0,
            "sources_failed": 0,
        }

        try:
            # Step A: Re-verify previously discovered vacancies
            stats["reverify"] = await reverify_active_vacancies(
                app,
                notify_telegram=notify_telegram,
                notify_email=notify_email,
            )

            # Step B: Discover new listings from connected sources
            profile = await asyncio.to_thread(resume_manager.get_candidate_profile)
            listings, source_report = await asyncio.wait_for(
                asyncio.to_thread(
                    job_scraper.fetch_all_jobs_with_report,
                    enrich_internshala=True,
                    verify_links=False,  # Mandatory deep vacancy_verifier runs below
                ),
                timeout=120.0,
            )
            stats["total_scraped"] = len(listings)
            stats["source_report"] = source_report
            stats["sources_ok"] = sum(1 for v in source_report.values() if v.get("status") == "ok")
            stats["sources_failed"] = sum(1 for v in source_report.values() if v.get("status") != "ok")

            # Merge cross-platform duplicates first and collect genuinely unseen candidates
            unseen_jobs = []
            for job in listings:
                match_info = job_engine.score_job_against_profile(job, profile)
                subject, body = job_engine.generate_application_draft(job, profile, match_info)
                is_seen = chat_cleaner.is_job_seen(
                    job.job_uid,
                    platform_job_id=job.platform_job_id,
                    source=job.source,
                    company=job.company,
                    title=job.title,
                    apply_url=job.apply_url,
                    original_url=job.original_url,
                )
                if is_seen:
                    # Merge extra platform source/metadata into the original vacancy
                    chat_cleaner.save_job_opportunity({
                        "job_uid": job.job_uid,
                        "platform_job_id": job.platform_job_id,
                        "source": job.source,
                        "company": job.company,
                        "title": job.title,
                        "apply_url": job.apply_url,
                        "original_url": job.original_url or job.apply_url,
                        "first_posted_at": job.posted_date,
                        "posted_date": job.posted_date,
                        "poster_url": job.poster_url,
                        "description": job.description,
                    })
                    continue
                unseen_jobs.append((job, match_info, subject, body))

            # Step C: Mandatory pre-notification vacancy verification for all unseen candidates
            def _verify_unseen(items):
                def _one(tpl):
                    jb, mi, sj, bd = tpl
                    vres = vacancy_verifier.verify_vacancy_status({
                        "apply_url": jb.apply_url,
                        "original_url": jb.original_url or jb.apply_url,
                    })
                    return jb, mi, sj, bd, vres

                with ThreadPoolExecutor(max_workers=6) as pool:
                    return list(pool.map(_one, items))

            try:
                verified_unseen = (
                    await asyncio.wait_for(asyncio.to_thread(_verify_unseen, unseen_jobs), timeout=120.0)
                    if unseen_jobs else []
                )
            except asyncio.TimeoutError:
                logger.warning("Unseen job verification timed out after 120s; skipping unverified batch.")
                verified_unseen = []

            open_to_notify = []
            for job, match_info, subject, body, vres in verified_unseen:
                record_payload = {
                    "job_uid": job.job_uid,
                    "platform_job_id": job.platform_job_id,
                    "track": job.track,
                    "title": job.title,
                    "company": job.company,
                    "location": job.location,
                    "work_mode": job.work_mode,
                    "salary": job.salary,
                    "experience_req": match_info["experience_eligibility"],
                    "match_score": match_info["match_score"],
                    "matched_skills": match_info["matched_skills"],
                    "missing_skills": match_info["missing_skills"],
                    "required_skills": match_info["required_skills"],
                    "training_notes": match_info["training_notes"],
                    "apply_url": job.apply_url,
                    "original_url": job.original_url or job.apply_url,
                    "source": job.source,
                    "posted_date": job.posted_date,
                    "first_posted_at": job.posted_date,
                    "poster_url": job.poster_url,
                    "description": job.description,
                    "draft_subject": subject,
                    "draft_body": body,
                    "vacancy_status": vres.vacancy_status,
                    "is_accepting_applications": vres.is_accepting_applications,
                    "last_http_status": vres.http_status,
                    "status_confidence": vres.confidence,
                    "closure_evidence": vres.evidence,
                    "application_deadline": vres.application_deadline,
                    "last_verified_at": vres.verified_at,
                }
                job_id, is_new = chat_cleaner.save_job_opportunity(record_payload)
                if is_new and job_id:
                    saved = chat_cleaner.get_job_by_id(job_id)
                    if not saved:
                        continue
                    saved["experience_eligibility"] = match_info["experience_eligibility"]
                    stats["new_saved"] += 1

                    # STRICT GATE: Notify ONLY if confirmed OPEN and accepting applications
                    if vres.vacancy_status == vacancy_verifier.STATUS_OPEN and vres.is_accepting_applications:
                        open_to_notify.append(saved)
                        stats["new_open"] += 1
                        if saved["track"] == "ai_ml":
                            stats["new_ai_ml"] += 1
                        else:
                            stats["new_full_stack"] += 1
                    elif vres.vacancy_status in vacancy_verifier.CLOSED_LIKE_STATUSES:
                        stats["new_closed_skipped"] += 1
                    else:
                        stats["new_uncertain"] += 1

            # SILENT ON EMPTY: If 0 new verified OPEN jobs, send NOTHING to Telegram or Gmail.
            notify_batch = []
            if open_to_notify:
                def _priority_key(r: dict):
                    loc = (r.get("location") or "").lower()
                    local_tier = (
                        2
                        if any(c in loc for c in ("ahmedabad", "gandhinagar", "sanand", "gift city"))
                        else (1 if "india" in loc or job_engine.is_mnc_company(r.get("company", ""), r.get("description", "")) else 0)
                    )
                    return (local_tier, r.get("first_posted_at") or "", int(r.get("match_score") or 0))

                open_to_notify.sort(key=_priority_key, reverse=True)
                seen_batch_companies = set(chat_cleaner.get_recently_notified_companies())
                for rec in open_to_notify:
                    comp_key = chat_cleaner.normalize_company_key(rec.get("company", ""))
                    if comp_key and comp_key in seen_batch_companies:
                        continue
                    if comp_key:
                        seen_batch_companies.add(comp_key)
                    notify_batch.append(rec)
                    if len(notify_batch) >= config.JOB_MAX_NOTIFY_PER_SCAN:
                        break

            if not notify_batch:
                stats["email_status"] = "No new verified OPEN jobs from unseen companies — silent (no notification sent)."
                logger.info(
                    f"[{trigger_mode} @ {ist_now}] Scanned {stats['total_scraped']} | "
                    f"Reverified: {stats['reverify'].get('checked', 0)} | "
                    f"0 new OPEN non-cooldown matches (closed skipped: {stats['new_closed_skipped']}, uncertain: {stats['new_uncertain']}) -> Silent."
                )
            else:
                if notify_telegram:
                    for rec in notify_batch:
                        sent_cnt = await broadcast_job_alert(app, rec)
                        if sent_cnt > 0:
                            chat_cleaner.mark_job_notified(rec["id"], telegram=True)
                            stats["telegram_sent"] += 1
                            await asyncio.sleep(0.6)

                if notify_email:
                    bot_username = getattr(app.bot, "username", "") or ""
                    ok, status_msg = await asyncio.to_thread(
                        email_notifier.send_job_notification_email,
                        notify_batch,
                        config.NOTIFICATION_EMAIL,
                        bot_username,
                    )
                    stats["email_sent"] = ok
                    stats["email_status"] = status_msg
                    if ok:
                        for rec in notify_batch:
                            chat_cleaner.mark_job_notified(rec["id"], email=True)

                logger.info(
                    f"[{trigger_mode} @ {ist_now}] Scanned {stats['total_scraped']} | "
                    f"New OPEN: {stats['new_open']} (FS: {stats['new_full_stack']}, AI/ML: {stats['new_ai_ml']}) | "
                    f"TG sent: {stats['telegram_sent']} | Gmail: {stats['email_sent']} | "
                    f"Reverified: {stats['reverify'].get('checked', 0)} (closed: {stats['reverify'].get('closed_transitions', 0)})"
                )

            finished_at = time.time()
            chat_cleaner.record_scan_log(
                started_at=started_at,
                finished_at=finished_at,
                ist_time=ist_now,
                trigger_mode=trigger_mode,
                sources_ok=stats["sources_ok"],
                sources_failed=stats["sources_failed"],
                total_found=stats["total_scraped"],
                new_matched=stats["new_open"],
                telegram_sent=stats["telegram_sent"],
                email_sent=len(notify_batch) if stats["email_sent"] else 0,
                notes=stats.get("email_status", ""),
            )

        except Exception as e:
            logger.error(f"Error in execute_job_hunter_scan ({trigger_mode}): {e}", exc_info=True)
            stats["error"] = str(e)

        return stats


async def cmd_force_scan(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Optional manual diagnostic command to run a scan and inspect source/scheduler logs."""
    msg_target = update.message if update.message else update.callback_query.message
    chat_id = update.effective_chat.id
    config.add_subscriber(chat_id)

    await msg_target.reply_text(
        "💼 <i>Running diagnostic dual-track scan across connected recruitment sources...</i>",
        parse_mode=ParseMode.HTML,
    )

    stats = await execute_job_hunter_scan(
        context.application,
        trigger_mode="manual",
        notify_telegram=True,
        notify_email=True,
    )
    if stats.get("skipped_overlap"):
        await msg_target.reply_text("⏳ A background scan is already running. Try again in a few seconds.")
        return

    db_stats = chat_cleaner.get_job_stats()
    v_counts = chat_cleaner.get_vacancy_status_counts()
    rv = stats.get("reverify", {})
    src_lines = []
    for sname, sinfo in stats.get("source_report", {}).items():
        icon = "✅" if sinfo.get("status") == "ok" else "⚠️"
        src_lines.append(f"  {icon} {sname}: {sinfo.get('count', 0)} eligible")

    email_line = (
        f"✅ Delivered to <code>{config.NOTIFICATION_EMAIL}</code>"
        if stats.get("email_sent")
        else f"ℹ️ {stats.get('email_status') or 'No email sent'}"
    )

    summary = (
        f"💼 <b>DIAGNOSTIC SCAN &amp; VERIFICATION REPORT ({stats.get('ist_time', '')})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>Total Eligible Jobs Found:</b> {stats['total_scraped']}\n"
        f"• <b>New Verified OPEN:</b> {stats.get('new_open', 0)} "
        f"(Category A Full Stack: {stats['new_full_stack']} | Category B AI/ML: {stats['new_ai_ml']})\n"
        f"• <b>Skipped Closed/Expired:</b> {stats.get('new_closed_skipped', 0)} | <b>Uncertain/Retrying:</b> {stats.get('new_uncertain', 0)}\n"
        f"• <b>Reverified Existing:</b> {rv.get('checked', 0)} checked "
        f"(Still Open: {rv.get('still_open', 0)} | Closed: {rv.get('closed_transitions', 0)} | Reopened: {rv.get('reopened_transitions', 0)})\n"
        f"• <b>Telegram Sent:</b> {stats['telegram_sent']}\n"
        f"• <b>Gmail Status:</b> {email_line}\n\n"
        f"<b>Source Status:</b>\n" + "\n".join(src_lines) + "\n\n"
        f"📊 <b>Vacancy Lifecycle DB:</b> {db_stats['total']} total | "
        f"OPEN: {v_counts.get('OPEN', 0)} | CLOSED: {v_counts.get('CLOSED', 0)} | "
        f"EXPIRED: {v_counts.get('EXPIRED', 0)} | VERIFYING: {v_counts.get('UNDER_VERIFICATION', 0)}\n"
        f"🤖 <i>Automatic scanner + vacancy verifier runs every 15 minutes independently.</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    await msg_target.reply_text(summary, parse_mode=ParseMode.HTML)


async def cmd_verify_jobs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Runs an immediate vacancy reverification check and displays lifecycle summary."""
    msg_target = update.message if update.message else update.callback_query.message
    await msg_target.reply_text("🔎 <i>Re-verifying active and pending job vacancies...</i>", parse_mode=ParseMode.HTML)
    rv = await reverify_active_vacancies(context.application, notify_telegram=True, notify_email=True)
    v_counts = chat_cleaner.get_vacancy_status_counts()
    lines = [f"• <b>{st}:</b> {cnt}" for st, cnt in sorted(v_counts.items())] or ["• No jobs tracked yet."]
    await msg_target.reply_text(
        f"🔎 <b>VACANCY VERIFICATION SUMMARY</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• <b>Checked This Run:</b> {rv['checked']}\n"
        f"• <b>Confirmed Still OPEN:</b> {rv['still_open']}\n"
        f"• <b>Newly Closed/Expired:</b> {rv['closed_transitions']}\n"
        f"• <b>Reopened:</b> {rv['reopened_transitions']}\n\n"
        f"<b>Lifecycle Database Breakdown:</b>\n" + "\n".join(lines) + "\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
        parse_mode=ParseMode.HTML,
    )


async def cmd_jobs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Alias for optional manual diagnostic scan."""
    await cmd_force_scan(update, context)


async def _display_job_track(update: Update, context: ContextTypes.DEFAULT_TYPE, track: str, header_title: str, empty_label: str):
    """Shared helper to display currently OPEN Track 1 (Full Stack) or Track 2 (AI/ML) opportunities."""
    msg_target = update.message if update.message else update.callback_query.message
    jobs = chat_cleaner.get_recent_jobs(track=track, limit=5, open_only=True)
    if not jobs:
        await msg_target.reply_text(f"🔄 <i>Fetching verified OPEN {empty_label} opportunities...</i>", parse_mode=ParseMode.HTML)
        await execute_job_hunter_scan(context.application, trigger_mode="on_demand_browse", notify_telegram=False, notify_email=True)
        jobs = chat_cleaner.get_recent_jobs(track=track, limit=5, open_only=True)

    if not jobs:
        await msg_target.reply_text(
            f"ℹ️ No currently verified OPEN {empty_label} roles found right now.",
            parse_mode=ParseMode.HTML,
        )
        return

    await msg_target.reply_text(f"{header_title} (Top {len(jobs)})</b>", parse_mode=ParseMode.HTML)
    for rec in jobs:
        await msg_target.reply_text(
            job_engine.format_telegram_job_alert(rec),
            parse_mode=ParseMode.HTML,
            reply_markup=get_job_action_keyboard(rec["id"], rec.get("apply_url", "")),
            disable_web_page_preview=True,
        )


async def cmd_fullstack(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays top Track 1 (Full Stack / Software Development) matches."""
    await _display_job_track(
        update,
        context,
        track="full_stack",
        header_title="💻 <b>TRACK 1: FULL STACK / SOFTWARE DEV",
        empty_label="Track 1 (Full Stack)",
    )


async def cmd_aiml(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays top Track 2 (AI/ML Entry-Level, Internships, Freshers & Trainees) matches."""
    await _display_job_track(
        update,
        context,
        track="ai_ml",
        header_title="🤖 <b>TRACK 2: AI / ML ENTRY-LEVEL &amp; INTERNSHIPS",
        empty_label="Track 2 (AI/ML Entry-Level &amp; Internships)",
    )


async def cmd_job_detail(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays full job description, skill/training breakdown, and complete application draft."""
    msg_target = update.message if update.message else update.callback_query.message
    if not context.args:
        await msg_target.reply_text("💡 Usage: <code>/job &lt;job_id&gt;</code> (e.g. <code>/job 1</code>)", parse_mode=ParseMode.HTML)
        return
    try:
        job_id = int(context.args[0].lstrip("#"))
    except ValueError:
        await msg_target.reply_text("⚠️ Please enter a numeric job ID, e.g. <code>/job 1</code>", parse_mode=ParseMode.HTML)
        return

    rec = chat_cleaner.get_job_by_id(job_id)
    if not rec:
        await msg_target.reply_text(f"⚠️ Job <code>#{job_id}</code> not found.", parse_mode=ParseMode.HTML)
        return

    await msg_target.reply_text(
        job_engine.format_telegram_job_detail(rec),
        parse_mode=ParseMode.HTML,
        reply_markup=get_job_action_keyboard(job_id, rec.get("apply_url", "")),
        disable_web_page_preview=True,
    )


async def cmd_resume(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Displays Meet's private parsed resume summary (never exposed publicly)."""
    msg_target = update.message if update.message else update.callback_query.message
    profile = await asyncio.to_thread(resume_manager.get_candidate_profile)
    summary = resume_manager.format_profile_telegram_summary(profile)
    await msg_target.reply_text(summary, parse_mode=ParseMode.HTML)


async def cmd_email_test(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Tests SMTP delivery to Meet's configured Gmail (panchalmeet548@gmail.com)."""
    msg_target = update.message if update.message else update.callback_query.message
    jobs = chat_cleaner.get_recent_jobs(limit=2)
    if not jobs:
        profile = await asyncio.to_thread(resume_manager.get_candidate_profile)
        sample_job = job_scraper.JobListing(
            title="AI/ML Engineer Intern",
            company="MeetBot Test Notification",
            location="Ahmedabad / Remote",
            work_mode="Hybrid",
            salary="₹15,000 /month",
            experience_req="Internship / Entry-Level",
            description="Sample verification email showing Track 2 AI/ML layout and expandable draft.",
            apply_url="https://internshala.com",
            source="Email Test",
            track="ai_ml",
            is_internship=True,
            provides_training=True,
        )
        m = job_engine.score_job_against_profile(sample_job, profile)
        subj, body = job_engine.generate_application_draft(sample_job, profile, m)
        jobs = [{
            "id": 0,
            "track": "ai_ml",
            "title": sample_job.title,
            "company": sample_job.company,
            "location": sample_job.location,
            "work_mode": sample_job.work_mode,
            "salary": sample_job.salary,
            "experience_eligibility": m["experience_eligibility"],
            "match_score": m["match_score"],
            "matched_skills": m["matched_skills"],
            "missing_skills": m["missing_skills"],
            "training_notes": m["training_notes"],
            "apply_url": sample_job.apply_url,
            "description": sample_job.description,
            "draft_subject": subj,
            "draft_body": body,
        }]

    bot_username = getattr(context.bot, "username", "") or ""
    ok, status_msg = await asyncio.to_thread(
        email_notifier.send_job_notification_email,
        jobs,
        config.NOTIFICATION_EMAIL,
        bot_username,
    )
    icon = "✅" if ok else "⚠️"
    await msg_target.reply_text(
        f"{icon} <b>Email Notification Test ({config.NOTIFICATION_EMAIL}):</b>\n<code>{status_msg}</code>",
        parse_mode=ParseMode.HTML,
    )


async def cmd_clear(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Instantly clears unpinned chat history within 1-2 seconds, preserving pinned messages."""
    chat_id = update.effective_chat.id
    trigger_id = (
        update.message.message_id
        if update.message
        else (update.callback_query.message.message_id if update.callback_query else None)
    )

    deleted = await chat_cleaner.clear_chat_instantly(context.bot, chat_id=chat_id, trigger_message_id=trigger_id)
    logger.info(f"Instant clear executed for chat {chat_id} (cleared {deleted} messages).")

    fresh_msg = (
        f"🧹 <b>CHAT CLEARED</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"Chat cleared in 1-2 seconds. Pinned messages remain safe.\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    await context.bot.send_message(
        chat_id=chat_id,
        text=fresh_msg,
        parse_mode=ParseMode.HTML,
        reply_markup=get_main_keyboard(),
    )


async def handle_resume_upload(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles PDF/DOCX resume uploads in private Telegram chat to update Meet's profile."""
    if not update.effective_message or not update.effective_message.document:
        return
    doc = update.effective_message.document
    filename = doc.file_name or "resume.pdf"
    ext = Path(filename).suffix.lower()
    if ext not in resume_manager.ALLOWED_EXTENSIONS:
        await update.effective_message.reply_text(
            "⚠️ Please upload a <b>PDF</b> or <b>DOCX</b> file to update your stored resume.",
            parse_mode=ParseMode.HTML,
        )
        return

    status = await update.effective_message.reply_text(
        f"📄 <i>Parsing and securely storing <b>{filename}</b>...</i>",
        parse_mode=ParseMode.HTML,
    )
    try:
        tg_file = await doc.get_file()
        file_bytes = bytes(await tg_file.download_as_bytearray())
        profile = await asyncio.to_thread(resume_manager.ingest_resume_bytes, file_bytes, filename)
        summary = resume_manager.format_profile_telegram_summary(profile)
        await status.edit_text(
            f"✅ <b>Resume updated &amp; stored privately!</b>\n\n{summary}",
            parse_mode=ParseMode.HTML,
        )
    except Exception as e:
        logger.error(f"Error processing uploaded resume '{filename}': {e}", exc_info=True)
        await status.edit_text(
            f"⚠️ Could not parse <b>{filename}</b>: <code>{e}</code>",
            parse_mode=ParseMode.HTML,
        )


async def handle_user_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Searches saved jobs by keyword or shows the Job Hunter dashboard."""
    if not update.effective_message or not update.effective_message.text:
        return
    text = update.effective_message.text.strip()
    if text.startswith("/"):
        return

    q = text.lower()
    if q in ("hi", "hello", "hey", "ok", "okay", "thanks", "thank you"):
        await update.effective_message.reply_text(
            "👋 Hey Meet! Use the buttons below or send a keyword (e.g. <code>Django</code>, <code>AI</code>, <code>Ahmedabad</code>) to filter saved jobs, or upload a PDF/DOCX to update your resume.",
            parse_mode=ParseMode.HTML,
            reply_markup=get_main_keyboard(),
        )
        return

    recent = chat_cleaner.get_recent_jobs(limit=30)
    matches = [
        j for j in recent
        if q in f"{j.get('title','')} {j.get('company','')} {j.get('location','')} {' '.join(j.get('matched_skills',[]))}".lower()
    ]
    if matches:
        await update.effective_message.reply_text(
            f"🔍 <b>Found {len(matches)} saved match(es) for '{text}' (showing top {min(3, len(matches))}):</b>",
            parse_mode=ParseMode.HTML,
        )
        for rec in matches[:3]:
            await update.effective_message.reply_text(
                job_engine.format_telegram_job_alert(rec),
                parse_mode=ParseMode.HTML,
                reply_markup=get_job_action_keyboard(rec["id"], rec.get("apply_url", "")),
                disable_web_page_preview=True,
            )
    else:
        await update.effective_message.reply_text(
            f"ℹ️ No saved jobs matched <code>{text}</code> yet. Tap <b>Scan Jobs</b> to fetch live listings.",
            parse_mode=ParseMode.HTML,
            reply_markup=get_main_keyboard(),
        )


async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handles inline keyboard navigation."""
    query = update.callback_query
    try:
        await query.answer()
    except TelegramError as e:
        logger.debug(f"Ignoring expired/invalid callback answer: {e}")

    data = query.data
    if data == "cmd_jobs":
        await cmd_jobs(update, context)
    elif data == "cmd_fullstack":
        await cmd_fullstack(update, context)
    elif data == "cmd_aiml":
        await cmd_aiml(update, context)
    elif data == "cmd_resume":
        await cmd_resume(update, context)
    elif data == "cmd_email_test":
        await cmd_email_test(update, context)
    elif data == "cmd_clear":
        await cmd_clear(update, context)
    elif data == "cmd_rules":
        await cmd_rules(update, context)
    elif data.startswith("job_detail_"):
        job_id = int(data.replace("job_detail_", ""))
        rec = chat_cleaner.get_job_by_id(job_id)
        if rec:
            await query.message.reply_text(
                job_engine.format_telegram_job_detail(rec),
                parse_mode=ParseMode.HTML,
                reply_markup=get_job_action_keyboard(job_id, rec.get("apply_url", "")),
                disable_web_page_preview=True,
            )
        else:
            await query.message.reply_text(f"⚠️ Job #{job_id} not found.")
    elif data.startswith("job_save_"):
        job_id = int(data.replace("job_save_", ""))
        chat_cleaner.update_job_status(job_id, "saved")
        rec = chat_cleaner.get_job_by_id(job_id)
        title = rec.get("title", f"#{job_id}") if rec else f"#{job_id}"
        await query.message.reply_text(
            f"💾 Saved <b>{title}</b> (<code>#{job_id}</code>) to your shortlist.",
            parse_mode=ParseMode.HTML,
        )
    elif data.startswith("job_apply_"):
        job_id = int(data.replace("job_apply_", ""))
        chat_cleaner.update_job_status(job_id, "applied")
        rec = chat_cleaner.get_job_by_id(job_id)
        title = rec.get("title", f"#{job_id}") if rec else f"#{job_id}"
        await query.message.reply_text(
            f"✅ Marked <b>{title}</b> as <b>Approved / Applied</b> in your tracker. "
            f"Use the APPLY NOW link above to submit directly with your approved draft!",
            parse_mode=ParseMode.HTML,
        )
    elif data.startswith("job_skip_"):
        job_id = int(data.replace("job_skip_", ""))
        chat_cleaner.update_job_status(job_id, "skipped")
        await query.message.reply_text(f"⏭️ Skipped job <code>#{job_id}</code>.", parse_mode=ParseMode.HTML)


async def _send_text_resilient(
    bot,
    chat_id: int,
    text: str,
    reply_markup: InlineKeyboardMarkup = None,
) -> bool:
    """Sends a Telegram HTML message with RetryAfter backoff and plain-text truncation fallback."""
    for attempt in range(2):
        try:
            await bot.send_message(
                chat_id=chat_id,
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=reply_markup,
                disable_web_page_preview=True,
            )
            return True
        except RetryAfter as ra:
            if attempt == 0:
                wait_s = min(float(ra.retry_after) + 0.5, 30.0)
                logger.warning(f"Telegram rate limit hit for {chat_id}; retrying in {wait_s:.1f}s")
                await asyncio.sleep(wait_s)
                continue
            logger.error(f"Telegram rate limit persisted for {chat_id}: {ra}")
            return False
        except BadRequest as br:
            logger.warning(f"Telegram BadRequest for {chat_id} ({br}); falling back to truncated text.")
            try:
                safe_plain = text[:4000]
                await bot.send_message(
                    chat_id=chat_id,
                    text=safe_plain,
                    reply_markup=reply_markup,
                    disable_web_page_preview=True,
                )
                return True
            except Exception as fallback_err:
                logger.error(f"Fallback send failed for {chat_id}: {fallback_err}")
                return False
        except Exception as e:
            logger.error(f"Failed to send message to {chat_id}: {e}")
            return False
    return False


async def broadcast_job_alert(app: Application, job_rec: dict) -> int:
    """
    Sends a job notification to all registered subscribers.
    Attaches the recruitment poster/logo image when available and caption fits Telegram's 1024-char limit.
    Returns number of subscribers successfully notified.
    """
    msg_html = job_engine.format_telegram_job_alert(job_rec)
    reply_markup = get_job_action_keyboard(job_rec["id"], job_rec.get("apply_url", ""))
    poster_url = (job_rec.get("poster_url") or "").strip()

    subscribers = config.get_subscribers()
    if not subscribers:
        logger.warning("No registered subscribers to broadcast job alert to.")
        return 0

    delivered = 0
    for chat_id in subscribers:
        sent_photo = False
        if poster_url.startswith(("https://", "http://")) and len(msg_html) <= 1020:
            try:
                await app.bot.send_photo(
                    chat_id=chat_id,
                    photo=poster_url,
                    caption=msg_html,
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                )
                sent_photo = True
                delivered += 1
                logger.info(f"Job poster alert sent to {chat_id} (job #{job_rec.get('id')})")
            except RetryAfter as ra:
                await asyncio.sleep(min(float(ra.retry_after) + 0.5, 30.0))
            except Exception as pe:
                logger.debug(f"Poster send fallback to text for job #{job_rec.get('id')}: {pe}")

        if not sent_photo:
            if await _send_text_resilient(app.bot, chat_id, msg_html, reply_markup=reply_markup):
                delivered += 1
                logger.info(f"Job alert sent to {chat_id} (job #{job_rec.get('id')})")
    return delivered


async def broadcast_message(app: Application, message: str, reply_markup: InlineKeyboardMarkup = None) -> int:
    """Broadcasts a notification message to all registered subscribers. Returns delivered count."""
    subscribers = config.get_subscribers()
    if not subscribers:
        logger.warning("No registered subscribers to broadcast to.")
        return 0
    delivered = 0
    for chat_id in subscribers:
        if await _send_text_resilient(app.bot, chat_id, message, reply_markup=reply_markup):
            delivered += 1
            logger.info(f"Broadcast sent successfully to {chat_id}")
    return delivered


_EMPTY_SCAN_MESSAGES = (
    "🕵️‍♂️ <b>Still on the hunt, Meet!</b>\n<i>Checked Ahmedabad, Gandhinagar &amp; Remote India at {ist_now} — no new companies posted yet (skipping already-sent ones). Back in {interval_min} min!</i>",
    "☕ <b>HRs seem to be on a chai break...</b>\n<i>Scanned all 12 job sources at {ist_now} — zero new companies this round. Next scan in {interval_min} min!</i>",
    "🔍 <b>I am trying to find a new company for you...</b>\n<i>Checked all platforms at {ist_now} — no fresh verified openings right now. Next scan in {interval_min} min!</i>",
    "🤖 <b>Radar running 24/7 (no repeats allowed!)</b>\n<i>Scanned Full Stack &amp; AI/ML boards at {ist_now} — waiting for new companies to post. Checking again in {interval_min} min!</i>",
    "🚀 <b>Keeping your inbox spam-free!</b>\n<i>No brand-new Ahmedabad, Gandhinagar, or India Remote companies at {ist_now}. Next scan in {interval_min} min!</i>",
    "🧠 <b>AI radar checked every corner...</b>\n<i>Recruiters are quiet at {ist_now}, no new openings yet. Grab a quick stretch — scanning again in {interval_min} min!</i>",
)


def _build_empty_scan_status_message(ist_now: str, interval_min: int, cycle: int) -> str:
    """Rotates light, friendly status messages when a 15-min scan finds 0 new companies."""
    idx = max(0, (int(cycle) - 1)) % len(_EMPTY_SCAN_MESSAGES)
    return _EMPTY_SCAN_MESSAGES[idx].format(ist_now=ist_now, interval_min=interval_min)


async def job_hunter_watcher_loop(app: Application):
    """
    Fully automatic 24/7 background scheduler (Asia/Kolkata).
    Runs immediately at startup and then repeats every 15 minutes (900s):
    SCAN -> DISCOVER -> FILTER -> MATCH -> SAVE -> NOTIFY TELEGRAM -> NOTIFY GMAIL.
    Sends a concise status update ('I am trying to find a job for you') when 0 new jobs are found.
    """
    tz = pytz.timezone(config.TIMEZONE)
    interval = max(60, int(config.JOB_SCAN_INTERVAL_SECONDS))
    interval_min = max(1, interval // 60)
    logger.info(
        f"💼 Automatic Job Hunter Scheduler started (Interval: {interval}s / {interval_min} min, "
        f"TZ: {config.TIMEZONE}, Gmail: {config.NOTIFICATION_EMAIL})"
    )
    # Brief startup pause so Telegram application finishes initializing polling
    await asyncio.sleep(3)

    cycle = 0
    while True:
        global _LAST_SCAN_AT, _LAST_SCAN_STATUS
        cycle += 1
        ist_now = datetime.datetime.now(tz).strftime("%Y-%m-%d %H:%M:%S IST")
        logger.info(f"[AUTO-SCHEDULER] Starting scheduled scan cycle #{cycle} at {ist_now}...")
        try:
            stats = await execute_job_hunter_scan(
                app,
                trigger_mode=f"auto_cycle_{cycle}",
                notify_telegram=True,
                notify_email=True,
            )
            sent_tg = int(stats.get("telegram_sent", 0))

            # Deliver any queued verified OPEN jobs if > JOB_MAX_NOTIFY_PER_SCAN were discovered earlier
            if sent_tg == 0 and not stats.get("skipped_overlap"):
                pending = chat_cleaner.get_pending_telegram_jobs(limit=config.JOB_MAX_NOTIFY_PER_SCAN)
                for rec in pending:
                    try:
                        delivered = await broadcast_job_alert(app, rec)
                        if delivered > 0:
                            chat_cleaner.mark_job_notified(rec["id"], telegram=True)
                            sent_tg += 1
                            await asyncio.sleep(0.6)
                    except Exception as pend_err:
                        logger.warning(f"Pending batch delivery note for job #{rec.get('id')}: {pend_err}")

            # If still 0 new jobs sent in this 15-min cycle, notify Meet with a rotating status update
            if sent_tg == 0 and not stats.get("skipped_overlap"):
                status_msg = _build_empty_scan_status_message(ist_now, interval_min, cycle)
                await broadcast_message(app, status_msg)

            _LAST_SCAN_AT = time.time()
            _LAST_SCAN_STATUS = "error" if stats.get("error") else "ok"
            logger.info(
                f"[AUTO-SCHEDULER] Cycle #{cycle} finished | Scraped: {stats.get('total_scraped', 0)} | "
                f"New: {stats.get('new_saved', 0)} | TG: {sent_tg} | "
                f"Gmail: {stats.get('email_sent', False)}"
            )
        except asyncio.CancelledError:
            logger.info("Job Hunter scheduler loop cancelled cleanly.")
            raise
        except Exception as e:
            _LAST_SCAN_AT = time.time()
            _LAST_SCAN_STATUS = f"recovered: {e}"
            logger.error(f"[AUTO-SCHEDULER] Cycle #{cycle} error recovered: {e}", exc_info=True)

        await asyncio.sleep(interval)


async def auto_delete_loop(app: Application):
    """Periodically deletes messages older than 24 hours while keeping pinned messages safe."""
    logger.info(
        f"Auto-delete loop active (Lifetime: {config.AUTO_DELETE_HOURS} hours, Interval: {config.CLEANUP_INTERVAL_SECONDS}s)"
    )
    while True:
        try:
            deleted_count = await chat_cleaner.cleanup_expired_messages(app.bot)
            if deleted_count > 0:
                logger.info(f"Auto-delete: cleared {deleted_count} expired messages.")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"Error in auto_delete_loop: {e}")
        await asyncio.sleep(config.CLEANUP_INTERVAL_SECONDS)


async def post_init(app: Application):
    """Initializes DB, loads resume from assets/, and starts single-instance background loops."""
    global _SCHEDULER_TASK, _CLEANER_TASK
    chat_cleaner.init_db()
    try:
        await asyncio.to_thread(resume_manager.ensure_default_resume_loaded)
    except Exception as re_err:
        logger.warning(f"Default resume preload note: {re_err}")

    if _SCHEDULER_TASK is None or _SCHEDULER_TASK.done():
        _SCHEDULER_TASK = asyncio.create_task(job_hunter_watcher_loop(app))
    if _CLEANER_TASK is None or _CLEANER_TASK.done():
        _CLEANER_TASK = asyncio.create_task(auto_delete_loop(app))
    logger.info("MeetBot single-instance 15-min Job Hunter scheduler & auto-delete cleaner launched.")

    try:
        await app.bot.set_my_name(name="MeetBot | Personal Job Hunter")
        await app.bot.set_my_short_description(
            short_description="Meet Panchal's Dual-Track Personal Job Hunter (Full Stack + AI/ML Entry-Level)."
        )
        await app.bot.set_my_description(
            description=(
                "MeetBot is Meet Panchal's Personal Job Hunter Agent.\n\n"
                "• Locations: Ahmedabad, Gandhinagar, Remote & Hybrid (India)\n"
                "• Track 1: Full Stack / Software Development (Professional)\n"
                "• Track 2: AI / ML Entry-Level, Internships, Freshers & Trainees\n"
                "• Red priority alerts for MNC companies & high-chance matches\n"
                "• Auto-scans every 15 minutes; drafts sent to Telegram & panchalmeet548@gmail.com\n"
                "• Auto-disappearing chat after 24 hours (pinned messages stay)"
            )
        )
    except Exception as e:
        logger.warning(f"Could not update bot profile metadata: {e}")

    if InputProfilePhotoStatic is not None and config.BOT_AVATAR_FILE.exists():
        try:
            with open(config.BOT_AVATAR_FILE, "rb") as avatar_f:
                await app.bot.set_my_profile_photo(photo=InputProfilePhotoStatic(avatar_f.read()))
            logger.info("MeetBot Telegram profile photo updated from assets/meetbot_avatar.png.")
        except Exception as photo_err:
            logger.warning(f"Could not update bot profile photo: {photo_err}")


async def post_shutdown(app: Application):
    """Cancels background scheduler and cleaner tasks cleanly on shutdown."""
    global _SCHEDULER_TASK, _CLEANER_TASK
    for task in (_SCHEDULER_TASK, _CLEANER_TASK):
        if task and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _SCHEDULER_TASK = None
    _CLEANER_TASK = None


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log errors from update handlers without crashing polling."""
    if isinstance(context.error, (NetworkError, TimedOut)):
        logger.warning(f"Transient Telegram network issue: {context.error}")
        return
    if isinstance(context.error, Conflict):
        logger.error(
            "Telegram 409 Conflict detected: another bot instance is polling with the same token."
        )
        return
    logger.error("Exception while handling an update:", exc_info=context.error)


def create_bot_app() -> Application:
    """Builds and configures the Telegram Application instance for 24/7 cloud polling."""
    bot_request = HTTPXRequest(
        connect_timeout=15.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=15.0,
    )
    updates_request = HTTPXRequest(
        connect_timeout=15.0,
        read_timeout=30.0,
        write_timeout=30.0,
        pool_timeout=15.0,
    )
    app = (
        ApplicationBuilder()
        .bot(TrackedBot(token=config.BOT_TOKEN, request=bot_request, get_updates_request=updates_request))
        .concurrent_updates(True)
        .post_init(post_init)
        .post_shutdown(post_shutdown)
        .build()
    )

    app.add_error_handler(error_handler)
    app.add_handler(MessageHandler(filters.ALL, incoming_message_tracker, block=False), group=-1)

    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("force_scan", cmd_force_scan))
    app.add_handler(CommandHandler("verify_jobs", cmd_verify_jobs))
    app.add_handler(CommandHandler("jobs", cmd_jobs))
    app.add_handler(CommandHandler("job_scan", cmd_jobs))
    app.add_handler(CommandHandler("fullstack", cmd_fullstack))
    app.add_handler(CommandHandler("aiml", cmd_aiml))
    app.add_handler(CommandHandler("job", cmd_job_detail))
    app.add_handler(CommandHandler("resume", cmd_resume))
    app.add_handler(CommandHandler("email_test", cmd_email_test))
    app.add_handler(CommandHandler("rules", cmd_rules))
    app.add_handler(CommandHandler("clear", cmd_clear))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CallbackQueryHandler(button_callback))

    app.add_handler(MessageHandler(filters.Document.ALL, handle_resume_upload))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_user_text_message))

    return app


class HealthCheckHandler(BaseHTTPRequestHandler):
    def _send_health_headers(self):
        self.send_response(200)
        self.send_header("Content-type", "application/json")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()

    def do_GET(self):
        import json as _json
        self._send_health_headers()
        payload = {
            "status": "ok",
            "bot": "MeetBot Personal Job Hunter",
            "uptime_seconds": int(time.time() - _STARTED_AT),
            "last_scan_at": int(_LAST_SCAN_AT),
            "last_scan_status": _LAST_SCAN_STATUS,
            "scheduler_alive": bool(_SCHEDULER_TASK and not _SCHEDULER_TASK.done()),
        }
        self.wfile.write(_json.dumps(payload).encode("utf-8"))

    def do_HEAD(self):
        self._send_health_headers()

    def log_message(self, format, *args):
        pass


def start_health_server():
    """Starts a lightweight HTTP server on $PORT if specified (required for Render Web Services)."""
    port_env = os.environ.get("PORT")
    if port_env:
        try:
            port = int(port_env)
            server = HTTPServer(("0.0.0.0", port), HealthCheckHandler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            logger.info(f"Render health-check HTTP server active on port {port}.")
        except Exception as e:
            logger.warning(f"Health-check server note: {e}")


def run_resilient_polling():
    """Runs Telegram polling with automatic recovery on transient startup/network/deploy conflicts."""
    backoff = 5
    while True:
        try:
            loop = asyncio.get_event_loop()
            if loop.is_closed():
                asyncio.set_event_loop(asyncio.new_event_loop())
        except RuntimeError:
            asyncio.set_event_loop(asyncio.new_event_loop())

        app = create_bot_app()
        try:
            logger.info("MeetBot Personal Job Hunter online and polling 24/7.")
            app.run_polling(
                drop_pending_updates=False,
                bootstrap_retries=-1,
                timeout=20,
                poll_interval=0.5,
            )
            break
        except (KeyboardInterrupt, SystemExit):
            logger.info("MeetBot shut down gracefully.")
            break
        except (Conflict, NetworkError, TimedOut) as e:
            logger.warning(f"Polling interrupted ({e}); restarting in {backoff}s...")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
        except Exception as e:
            logger.error(f"Unexpected polling failure ({e}); restarting in {backoff}s...", exc_info=True)
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)


def main():
    """Direct entrypoint for background workers and cloud services."""
    tok_low = (config.BOT_TOKEN or "").lower()
    if not tok_low or "your_bot_token" in tok_low or "your_telegram_bot_token" in tok_low:
        logger.error("TELEGRAM_BOT_TOKEN is missing or invalid! Set it in environment variables.")
        sys.exit(1)

    start_health_server()
    logger.info("Initializing MeetBot Personal Job Hunter...")
    run_resilient_polling()


if __name__ == "__main__":
    main()
