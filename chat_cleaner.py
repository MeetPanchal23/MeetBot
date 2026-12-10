import re
import time
import json
import datetime
import sqlite3
import logging
from typing import List, Tuple, Dict, Optional, Any
from collections import defaultdict

import config

logger = logging.getLogger("ChatCleaner")

def get_connection() -> sqlite3.Connection:
    """Returns a SQLite connection with timeout and row factory."""
    conn = sqlite3.connect(str(config.DB_FILE), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    """Initializes SQLite tables and indexes for tracking messages."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id INTEGER NOT NULL,
                message_id INTEGER NOT NULL,
                sent_at REAL NOT NULL,
                is_pinned INTEGER NOT NULL DEFAULT 0,
                UNIQUE(chat_id, message_id)
            );
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_lookup 
            ON messages (chat_id, message_id);
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_messages_expiry 
            ON messages (sent_at, is_pinned);
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS candidate_profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL,
                phone TEXT NOT NULL,
                location TEXT DEFAULT '',
                current_company TEXT DEFAULT '',
                current_role TEXT DEFAULT '',
                resume_filename TEXT NOT NULL,
                resume_path TEXT NOT NULL,
                resume_hash TEXT NOT NULL,
                parsed_json TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                updated_at REAL NOT NULL
            );
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS jobs_seen (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_uid TEXT NOT NULL UNIQUE,
                platform_job_id TEXT DEFAULT '',
                track TEXT NOT NULL,
                title TEXT NOT NULL,
                company TEXT NOT NULL,
                location TEXT NOT NULL,
                work_mode TEXT DEFAULT '',
                salary TEXT DEFAULT 'Not disclosed',
                experience_req TEXT DEFAULT '',
                match_score INTEGER DEFAULT 0,
                matched_skills TEXT DEFAULT '',
                missing_skills TEXT DEFAULT '',
                required_skills TEXT DEFAULT '',
                training_notes TEXT DEFAULT '',
                apply_url TEXT NOT NULL,
                original_url TEXT DEFAULT '',
                source TEXT NOT NULL,
                posted_date TEXT DEFAULT '',
                poster_url TEXT DEFAULT '',
                description TEXT DEFAULT '',
                draft_subject TEXT DEFAULT '',
                draft_body TEXT DEFAULT '',
                notified_telegram INTEGER NOT NULL DEFAULT 0,
                notified_email INTEGER NOT NULL DEFAULT 0,
                notified_at REAL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'new',
                discovered_at REAL NOT NULL,
                updated_at REAL NOT NULL,
                first_posted_at TEXT DEFAULT '',
                last_verified_at REAL DEFAULT 0,
                last_status_change_at REAL DEFAULT 0,
                vacancy_status TEXT NOT NULL DEFAULT 'UNDER_VERIFICATION',
                application_deadline TEXT DEFAULT '',
                closure_evidence TEXT DEFAULT '',
                verification_attempts INTEGER NOT NULL DEFAULT 0,
                last_http_status INTEGER DEFAULT 0,
                status_confidence REAL DEFAULT 0.0,
                is_accepting_applications INTEGER NOT NULL DEFAULT 0,
                last_notified_status TEXT DEFAULT '',
                status_change_notified_at REAL DEFAULT 0,
                merged_sources TEXT DEFAULT '[]'
            );
        """)
        # Safe forward migration if DB already existed before new columns
        cursor.execute("PRAGMA table_info(jobs_seen);")
        existing_cols = {r["name"] for r in cursor.fetchall()}
        for col_name, col_def in (
            ("platform_job_id", "TEXT DEFAULT ''"),
            ("required_skills", "TEXT DEFAULT ''"),
            ("original_url", "TEXT DEFAULT ''"),
            ("posted_date", "TEXT DEFAULT ''"),
            ("poster_url", "TEXT DEFAULT ''"),
            ("first_posted_at", "TEXT DEFAULT ''"),
            ("last_verified_at", "REAL DEFAULT 0"),
            ("last_status_change_at", "REAL DEFAULT 0"),
            ("vacancy_status", "TEXT NOT NULL DEFAULT 'UNDER_VERIFICATION'"),
            ("application_deadline", "TEXT DEFAULT ''"),
            ("closure_evidence", "TEXT DEFAULT ''"),
            ("verification_attempts", "INTEGER NOT NULL DEFAULT 0"),
            ("last_http_status", "INTEGER DEFAULT 0"),
            ("status_confidence", "REAL DEFAULT 0.0"),
            ("is_accepting_applications", "INTEGER NOT NULL DEFAULT 0"),
            ("last_notified_status", "TEXT DEFAULT ''"),
            ("status_change_notified_at", "REAL DEFAULT 0"),
            ("merged_sources", "TEXT DEFAULT '[]'"),
            ("notified_at", "REAL DEFAULT 0"),
        ):
            if col_name not in existing_cols:
                cursor.execute(f"ALTER TABLE jobs_seen ADD COLUMN {col_name} {col_def};")

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_jobs_track_status
            ON jobs_seen (track, status, discovered_at);
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_jobs_vacancy_status
            ON jobs_seen (vacancy_status, last_verified_at);
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_jobs_dedup_keys
            ON jobs_seen (platform_job_id, apply_url, company, title);
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS vacancy_status_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL,
                previous_status TEXT NOT NULL,
                new_status TEXT NOT NULL,
                http_status INTEGER DEFAULT 0,
                confidence REAL DEFAULT 0.0,
                evidence TEXT DEFAULT '',
                verified_at REAL NOT NULL
            );
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS scan_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                started_at REAL NOT NULL,
                finished_at REAL NOT NULL,
                ist_time TEXT NOT NULL,
                trigger_mode TEXT NOT NULL,
                sources_ok INTEGER DEFAULT 0,
                sources_failed INTEGER DEFAULT 0,
                total_found INTEGER DEFAULT 0,
                new_matched INTEGER DEFAULT 0,
                telegram_sent INTEGER DEFAULT 0,
                email_sent INTEGER DEFAULT 0,
                notes TEXT DEFAULT ''
            );
        """)
        conn.commit()
    finally:
        conn.close()
    logger.info("MeetBot database initialized (messages, candidate_profiles, jobs_seen).")

def record_message(chat_id: int, message_id: int, sent_at: float = None, is_pinned: bool = False):
    """
    Records a message into the tracking database.
    If already exists, preserves pinned status if previously pinned.
    """
    if sent_at is None:
        sent_at = time.time()
    pinned_val = 1 if is_pinned else 0

    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO messages (chat_id, message_id, sent_at, is_pinned)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                is_pinned = MAX(messages.is_pinned, excluded.is_pinned);
        """, (chat_id, message_id, sent_at, pinned_val))
        conn.commit()
    except Exception as e:
        logger.error(f"Error recording message {message_id} in chat {chat_id}: {e}")
    finally:
        conn.close()

def mark_message_pinned(chat_id: int, message_id: int, is_pinned: bool = True):
    """
    Flags a message as pinned or unpinned.
    Pinned messages are completely exempted from automatic deletion.
    """
    pinned_val = 1 if is_pinned else 0
    now = time.time()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO messages (chat_id, message_id, sent_at, is_pinned)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(chat_id, message_id) DO UPDATE SET
                is_pinned = ?;
        """, (chat_id, message_id, now, pinned_val, pinned_val))
        conn.commit()
        logger.info(f"Message {message_id} in chat {chat_id} pinned status updated to: {is_pinned}")
    except Exception as e:
        logger.error(f"Error updating pinned status for message {message_id} in chat {chat_id}: {e}")
    finally:
        conn.close()

def is_message_pinned(chat_id: int, message_id: int) -> bool:
    """Checks whether a message is marked as pinned."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT is_pinned FROM messages
            WHERE chat_id = ? AND message_id = ?;
        """, (chat_id, message_id))
        row = cursor.fetchone()
        if row:
            return bool(row["is_pinned"])
    except Exception as e:
        logger.error(f"Error checking pinned status for {message_id}: {e}")
    finally:
        conn.close()
    return False

def get_expired_unpinned_messages(max_age_seconds: float, limit: int = 200) -> List[Tuple[int, int]]:
    """
    Retrieves unpinned messages older than max_age_seconds.
    Returns list of (chat_id, message_id).
    """
    cutoff = time.time() - max_age_seconds
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT chat_id, message_id FROM messages
            WHERE is_pinned = 0 AND sent_at <= ?
            ORDER BY sent_at ASC
            LIMIT ?;
        """, (cutoff, limit))
        rows = cursor.fetchall()
        return [(r["chat_id"], r["message_id"]) for r in rows]
    except Exception as e:
        logger.error(f"Error querying expired messages: {e}")
        return []
    finally:
        conn.close()

def delete_recorded_messages(chat_id: int, message_ids: List[int]):
    """Removes message records from the tracking database."""
    if not message_ids:
        return
    conn = get_connection()
    try:
        cursor = conn.cursor()
        placeholders = ",".join("?" for _ in message_ids)
        cursor.execute(f"""
            DELETE FROM messages
            WHERE chat_id = ? AND message_id IN ({placeholders});
        """, [chat_id] + list(message_ids))
        conn.commit()
    except Exception as e:
        logger.error(f"Error deleting records for chat {chat_id}: {e}")
    finally:
        conn.close()

async def cleanup_expired_messages(bot, max_age_seconds: float = None) -> int:
    """
    Deletes messages older than max_age_seconds (default: AUTO_DELETE_HOURS).
    Guarantees that pinned messages are never deleted.
    Returns the count of successfully deleted messages.
    """
    if max_age_seconds is None:
        max_age_seconds = config.AUTO_DELETE_HOURS * 3600

    expired = get_expired_unpinned_messages(max_age_seconds=max_age_seconds, limit=200)
    if not expired:
        return 0

    # Group messages by chat_id
    chats_map: Dict[int, List[int]] = defaultdict(list)
    for chat_id, msg_id in expired:
        chats_map[chat_id].append(msg_id)

    total_deleted = 0

    for chat_id, msg_ids in chats_map.items():
        # Double check currently pinned message from Telegram ChatFullInfo
        try:
            chat_info = await bot.get_chat(chat_id=chat_id)
            if chat_info and chat_info.pinned_message:
                pinned_id = chat_info.pinned_message.message_id
                mark_message_pinned(chat_id, pinned_id, is_pinned=True)
                if pinned_id in msg_ids:
                    msg_ids.remove(pinned_id)
        except Exception as e:
            logger.debug(f"Could not verify chat pinned message for {chat_id}: {e}")

        if not msg_ids:
            continue

        # Attempt batch deletion (chunks of up to 100)
        chunk_size = 100
        for i in range(0, len(msg_ids), chunk_size):
            chunk = msg_ids[i:i + chunk_size]
            deleted_in_chunk = []
            try:
                # Telegram Bot API delete_messages
                await bot.delete_messages(chat_id=chat_id, message_ids=chunk)
                deleted_in_chunk = chunk
                total_deleted += len(chunk)
                logger.info(f"Batch deleted {len(chunk)} messages in chat {chat_id}")
            except Exception as batch_err:
                logger.debug(f"Batch deletion failed for chat {chat_id} ({batch_err}), falling back to individual: {batch_err}")
                for msg_id in chunk:
                    try:
                        await bot.delete_message(chat_id=chat_id, message_id=msg_id)
                        deleted_in_chunk.append(msg_id)
                        total_deleted += 1
                    except Exception as single_err:
                        # Message might already be deleted by user or expired
                        err_str = str(single_err).lower()
                        if "message to delete not found" in err_str or "message can't be deleted" in err_str:
                            deleted_in_chunk.append(msg_id)
                        else:
                            logger.debug(f"Single deletion error for msg {msg_id} in chat {chat_id}: {single_err}")
                            # Clean up from DB to prevent infinite retry loop
                            deleted_in_chunk.append(msg_id)

            if deleted_in_chunk:
                delete_recorded_messages(chat_id, deleted_in_chunk)

    return total_deleted


def get_all_unpinned_messages(chat_id: int) -> List[int]:
    """Retrieves all tracked unpinned message IDs for a chat."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT message_id FROM messages
            WHERE chat_id = ? AND is_pinned = 0
            ORDER BY sent_at DESC;
        """, (chat_id,))
        rows = cursor.fetchall()
        return [r["message_id"] for r in rows]
    except Exception as e:
        logger.error(f"Error querying all unpinned messages for chat {chat_id}: {e}")
        return []
    finally:
        conn.close()


async def clear_chat_instantly(bot, chat_id: int, trigger_message_id: int = None) -> int:
    """
    Clears all unpinned messages in a chat within 1-2 seconds using batch deletion.
    Guarantees pinned messages remain untouched and protected.
    """
    # 1. Double check current pinned message from Telegram API to protect it
    try:
        chat_info = await bot.get_chat(chat_id=chat_id)
        if chat_info and chat_info.pinned_message:
            pinned_id = chat_info.pinned_message.message_id
            mark_message_pinned(chat_id, pinned_id, is_pinned=True)
    except Exception as e:
        logger.debug(f"Could not verify pinned message for {chat_id}: {e}")

    # 2. Collect all unpinned message IDs
    msg_ids = get_all_unpinned_messages(chat_id)
    if trigger_message_id and trigger_message_id not in msg_ids:
        if not is_message_pinned(chat_id, trigger_message_id):
            msg_ids.insert(0, trigger_message_id)

    if not msg_ids:
        return 0

    total_deleted = 0
    chunk_size = 100
    for i in range(0, len(msg_ids), chunk_size):
        chunk = msg_ids[i:i + chunk_size]
        deleted_in_chunk = []
        try:
            await bot.delete_messages(chat_id=chat_id, message_ids=chunk)
            deleted_in_chunk = chunk
            total_deleted += len(chunk)
            logger.info(f"Instant clear: deleted {len(chunk)} messages in chat {chat_id}")
        except Exception as batch_err:
            logger.debug(f"Batch clear failed for {chat_id} ({batch_err}), falling back to single delete: {batch_err}")
            for msg_id in chunk:
                try:
                    await bot.delete_message(chat_id=chat_id, message_id=msg_id)
                    deleted_in_chunk.append(msg_id)
                    total_deleted += 1
                except Exception as single_err:
                    err_str = str(single_err).lower()
                    if "not found" in err_str or "can't be deleted" in err_str:
                        deleted_in_chunk.append(msg_id)
                    else:
                        deleted_in_chunk.append(msg_id)

        if deleted_in_chunk:
            delete_recorded_messages(chat_id, deleted_in_chunk)

    return total_deleted


# =======================================================
# CANDIDATE PROFILE & JOB HUNTER TRACKING STORAGE
# =======================================================

def save_candidate_profile(
    full_name: str,
    email: str,
    phone: str,
    location: str,
    current_company: str,
    current_role: str,
    resume_filename: str,
    resume_path: str,
    resume_hash: str,
    parsed_profile: Dict[str, Any],
) -> int:
    """Stores a parsed candidate resume profile and marks previous versions inactive."""
    now = time.time()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("UPDATE candidate_profiles SET is_active = 0 WHERE is_active = 1;")
        cursor.execute("""
            INSERT INTO candidate_profiles (
                full_name, email, phone, location, current_company, current_role,
                resume_filename, resume_path, resume_hash, parsed_json, is_active, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?);
        """, (
            full_name, email, phone, location, current_company, current_role,
            resume_filename, resume_path, resume_hash, json.dumps(parsed_profile, ensure_ascii=False), now
        ))
        conn.commit()
        return cursor.lastrowid
    except Exception as e:
        logger.error(f"Error saving candidate profile: {e}")
        return 0
    finally:
        conn.close()


def get_active_candidate_profile() -> Optional[Dict[str, Any]]:
    """Returns the latest active candidate profile including parsed JSON."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM candidate_profiles
            WHERE is_active = 1
            ORDER BY id DESC LIMIT 1;
        """)
        row = cursor.fetchone()
        if not row:
            return None
        result = dict(row)
        try:
            result["parsed"] = json.loads(result.get("parsed_json") or "{}")
        except Exception:
            result["parsed"] = {}
        return result
    except Exception as e:
        logger.error(f"Error fetching active candidate profile: {e}")
        return None
    finally:
        conn.close()


def _normalize_url_key(url: str) -> str:
    """Normalizes URLs for duplicate detection while stripping common tracking query params."""
    raw = (url or "").strip()
    if not raw:
        return ""
    base = raw.split("#")[0]
    if "?" in base:
        path, qs = base.split("?", 1)
        kept = [
            p for p in qs.split("&")
            if p and not p.lower().startswith(("utm_", "ref=", "trk=", "source=", "gh_src=", "lever-"))
        ]
        base = f"{path}?{'&'.join(kept)}" if kept else path
    return base.rstrip("/").lower()


def normalize_company_key(company: str) -> str:
    """Normalizes company names so legal suffixes or punctuation don't bypass dedup/cooldown."""
    s = re.sub(r"[^a-z0-9\s]", " ", (company or "").lower())
    s = re.sub(r"\s+", " ", s).strip()
    suffixes = (
        "private limited", "pvt ltd", "pvt limited", "limited",
        "ltd", "llp", "inc", "corp", "corporation", "llc",
    )
    changed = True
    while changed and s:
        changed = False
        for suf in suffixes:
            if s.endswith(" " + suf):
                s = s[: -(len(suf) + 1)].strip()
                changed = True
    return s


def _normalize_title_key(title: str) -> str:
    """Normalizes job titles by stripping trailing location tags/noise for cross-portal dedup."""
    s = (title or "").lower().strip()
    s = re.sub(r"\s*[\(\[]\s*(?:remote|hybrid|ahmedabad|gandhinagar|india|wfh)\s*[\)\]]\s*$", "", s)
    s = re.sub(r"\s+[-–|]\s+(?:ahmedabad|gandhinagar|remote|hybrid|india)\s*$", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _find_duplicate_job_id(
    cursor: sqlite3.Cursor,
    job_uid: str,
    platform_job_id: str = "",
    source: str = "",
    company: str = "",
    title: str = "",
    apply_url: str = "",
    original_url: str = "",
) -> Optional[int]:
    """
    Strict multi-key persistent duplicate check using:
    1) job_uid
    2) (source, platform_job_id)
    3) normalized apply_url / original_url (tracking params stripped on both sides)
    4) normalized (company, title)
    """
    cursor.execute("SELECT id FROM jobs_seen WHERE job_uid = ? LIMIT 1;", (job_uid,))
    row = cursor.fetchone()
    if row:
        return int(row["id"])

    if platform_job_id and source:
        cursor.execute(
            "SELECT id FROM jobs_seen WHERE source = ? AND platform_job_id = ? LIMIT 1;",
            (source.strip(), str(platform_job_id).strip()),
        )
        row = cursor.fetchone()
        if row:
            return int(row["id"])

    url_keys = {u for u in (_normalize_url_key(apply_url), _normalize_url_key(original_url)) if u}
    if url_keys:
        # Check exact base first, then compare stripped query-string URLs across recent rows
        for u in url_keys:
            cursor.execute(
                "SELECT id FROM jobs_seen WHERE lower(rtrim(apply_url, '/')) = ? OR lower(rtrim(original_url, '/')) = ? LIMIT 1;",
                (u, u),
            )
            row = cursor.fetchone()
            if row:
                return int(row["id"])
        cursor.execute("SELECT id, apply_url, original_url FROM jobs_seen;")
        for r in cursor.fetchall():
            if (
                _normalize_url_key(r["apply_url"]) in url_keys
                or _normalize_url_key(r["original_url"]) in url_keys
            ):
                return int(r["id"])

    comp_key = normalize_company_key(company)
    title_key = _normalize_title_key(title)
    if comp_key and title_key:
        cursor.execute(
            "SELECT id FROM jobs_seen WHERE lower(trim(company)) = ? AND lower(trim(title)) = ? LIMIT 1;",
            (company.lower().strip(), title.lower().strip()),
        )
        row = cursor.fetchone()
        if row:
            return int(row["id"])

        cursor.execute("SELECT id, company, title FROM jobs_seen;")
        for r in cursor.fetchall():
            if (
                normalize_company_key(r["company"]) == comp_key
                and _normalize_title_key(r["title"]) == title_key
            ):
                return int(r["id"])

    return None


def is_job_seen(
    job_uid: str,
    platform_job_id: str = "",
    source: str = "",
    company: str = "",
    title: str = "",
    apply_url: str = "",
    original_url: str = "",
) -> bool:
    """Checks whether a job opportunity has already been recorded across restarts."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        return _find_duplicate_job_id(
            cursor,
            job_uid=job_uid,
            platform_job_id=platform_job_id,
            source=source,
            company=company,
            title=title,
            apply_url=apply_url,
            original_url=original_url,
        ) is not None
    except Exception as e:
        logger.error(f"Error checking duplicate job '{job_uid}': {e}")
        return False
    finally:
        conn.close()


def _merge_duplicate_job_record(cursor: sqlite3.Cursor, existing_id: int, job_data: Dict[str, Any], now: float):
    """
    Merges metadata from a duplicate cross-platform sighting into the original vacancy
    without creating a second record or resetting notification flags.
    """
    cursor.execute("SELECT * FROM jobs_seen WHERE id = ? LIMIT 1;", (existing_id,))
    row = cursor.fetchone()
    if not row:
        return
    existing = dict(row)
    try:
        merged_sources = json.loads(existing.get("merged_sources") or "[]")
    except Exception:
        merged_sources = []
    if existing.get("source") and existing["source"] not in merged_sources:
        merged_sources.append(existing["source"])
    new_src = (job_data.get("source") or "").strip()
    if new_src and new_src not in merged_sources:
        merged_sources.append(new_src)

    updates = ["merged_sources = ?", "updated_at = ?"]
    params: List[Any] = [json.dumps(merged_sources, ensure_ascii=False), now]

    for col, key in (
        ("first_posted_at", "first_posted_at"),
        ("posted_date", "posted_date"),
        ("application_deadline", "application_deadline"),
        ("poster_url", "poster_url"),
        ("original_url", "original_url"),
    ):
        if not existing.get(col) and job_data.get(key):
            updates.append(f"{col} = ?")
            params.append(job_data[key])

    if len(job_data.get("description") or "") > len(existing.get("description") or ""):
        updates.append("description = ?")
        params.append(job_data["description"])

    params.append(existing_id)
    cursor.execute(f"UPDATE jobs_seen SET {', '.join(updates)} WHERE id = ?;", params)


def save_job_opportunity(job_data: Dict[str, Any]) -> Tuple[int, bool]:
    """
    Saves a new job opportunity if unseen across all duplicate keys.
    If seen from another platform, merges sources/metadata into the original vacancy.
    Returns (job_id, is_new).
    """
    job_uid = job_data["job_uid"]
    now = time.time()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        existing_id = _find_duplicate_job_id(
            cursor,
            job_uid=job_uid,
            platform_job_id=str(job_data.get("platform_job_id") or ""),
            source=str(job_data.get("source") or ""),
            company=str(job_data.get("company") or ""),
            title=str(job_data.get("title") or ""),
            apply_url=str(job_data.get("apply_url") or ""),
            original_url=str(job_data.get("original_url") or ""),
        )
        if existing_id is not None:
            _merge_duplicate_job_record(cursor, existing_id, job_data, now)
            conn.commit()
            return existing_id, False

        first_posted = (job_data.get("first_posted_at") or job_data.get("posted_date") or "").strip()
        src = (job_data.get("source") or "").strip()
        merged_sources = [src] if src else []
        v_status = job_data.get("vacancy_status", "UNDER_VERIFICATION")
        last_verified = float(job_data.get("last_verified_at") or now)

        cursor.execute("""
            INSERT INTO jobs_seen (
                job_uid, platform_job_id, track, title, company, location, work_mode, salary,
                experience_req, match_score, matched_skills, missing_skills, required_skills,
                training_notes, apply_url, original_url, source, posted_date, poster_url,
                description, draft_subject, draft_body, notified_telegram, notified_email,
                status, discovered_at, updated_at, first_posted_at, last_verified_at,
                last_status_change_at, vacancy_status, application_deadline, closure_evidence,
                verification_attempts, last_http_status, status_confidence,
                is_accepting_applications, last_notified_status, status_change_notified_at,
                merged_sources
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            job_uid,
            str(job_data.get("platform_job_id") or ""),
            job_data.get("track", "full_stack"),
            job_data.get("title", ""),
            job_data.get("company", ""),
            job_data.get("location", ""),
            job_data.get("work_mode", ""),
            job_data.get("salary", "Not disclosed"),
            job_data.get("experience_req", ""),
            int(job_data.get("match_score", 0)),
            json.dumps(job_data.get("matched_skills", []), ensure_ascii=False),
            json.dumps(job_data.get("missing_skills", []), ensure_ascii=False),
            json.dumps(job_data.get("required_skills", []), ensure_ascii=False),
            job_data.get("training_notes", ""),
            (job_data.get("apply_url") or "").strip(),
            (job_data.get("original_url") or job_data.get("apply_url") or "").strip(),
            src,
            first_posted,
            job_data.get("poster_url", ""),
            job_data.get("description", ""),
            job_data.get("draft_subject", ""),
            job_data.get("draft_body", ""),
            int(job_data.get("notified_telegram", 0)),
            int(job_data.get("notified_email", 0)),
            job_data.get("status", "new"),
            now,
            now,
            first_posted,
            last_verified,
            now,
            v_status,
            job_data.get("application_deadline", ""),
            job_data.get("closure_evidence", ""),
            int(job_data.get("verification_attempts", 1)),
            int(job_data.get("last_http_status", 0)),
            float(job_data.get("status_confidence", 0.0)),
            int(bool(job_data.get("is_accepting_applications", False))),
            job_data.get("last_notified_status", ""),
            float(job_data.get("status_change_notified_at", 0)),
            json.dumps(merged_sources, ensure_ascii=False),
        ))
        new_id = int(cursor.lastrowid)
        cursor.execute("""
            INSERT INTO vacancy_status_history (
                job_id, previous_status, new_status, http_status, confidence, evidence, verified_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?);
        """, (
            new_id,
            "DISCOVERED",
            v_status,
            int(job_data.get("last_http_status", 0)),
            float(job_data.get("status_confidence", 0.0)),
            job_data.get("closure_evidence", ""),
            last_verified,
        ))
        conn.commit()
        return new_id, True
    except Exception as e:
        logger.error(f"Error saving job opportunity '{job_data.get('title')}': {e}")
        return 0, False
    finally:
        conn.close()


def _deserialize_job_row(row: sqlite3.Row) -> Dict[str, Any]:
    d = dict(row)
    for field in ("matched_skills", "missing_skills", "required_skills", "merged_sources"):
        try:
            d[field] = json.loads(d.get(field) or "[]")
        except Exception:
            d[field] = []
    # Explicit lifecycle field aliases per specification
    d["job_id"] = d.get("platform_job_id") or str(d.get("id", ""))
    d["company_name"] = d.get("company", "")
    d["job_title"] = d.get("title", "")
    d["original_source"] = d.get("source", "")
    d["original_job_url"] = d.get("original_url") or d.get("apply_url", "")
    d["official_application_url"] = d.get("apply_url", "")
    d["first_discovered_at"] = d.get("discovered_at", 0)
    d["first_posted_at"] = d.get("first_posted_at") or d.get("posted_date", "")
    d["is_accepting_applications"] = bool(d.get("is_accepting_applications", 0))
    return d


def get_job_by_id(job_id: int) -> Optional[Dict[str, Any]]:
    """Fetches a single job record by integer ID."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM jobs_seen WHERE id = ? LIMIT 1;", (job_id,))
        row = cursor.fetchone()
        return _deserialize_job_row(row) if row else None
    except Exception as e:
        logger.error(f"Error fetching job {job_id}: {e}")
        return None
    finally:
        conn.close()


def get_recent_jobs(track: Optional[str] = None, limit: int = 10, open_only: bool = False) -> List[Dict[str, Any]]:
    """Returns most recent discovered jobs, prioritizing OPEN and newly posted roles."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        clauses = []
        params: List[Any] = []
        if track:
            clauses.append("track = ?")
            params.append(track)
        if open_only:
            clauses.append("vacancy_status = 'OPEN' AND is_accepting_applications = 1")
        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        cursor.execute(f"""
            SELECT * FROM jobs_seen
            {where_sql}
            ORDER BY
                CASE vacancy_status WHEN 'OPEN' THEN 0 WHEN 'UNDER_VERIFICATION' THEN 1 ELSE 2 END,
                first_posted_at DESC,
                discovered_at DESC,
                match_score DESC
            LIMIT ?;
        """, params)
        return [_deserialize_job_row(r) for r in cursor.fetchall()]
    except Exception as e:
        logger.error(f"Error listing jobs: {e}")
        return []
    finally:
        conn.close()


def get_recently_notified_companies(cooldown_hours: Optional[float] = None) -> set:
    """Returns normalized company keys notified to Telegram within the cooldown window."""
    if cooldown_hours is None:
        cooldown_hours = float(getattr(config, "COMPANY_COOLDOWN_HOURS", 24))
    if cooldown_hours <= 0:
        return set()
    cutoff = time.time() - (cooldown_hours * 3600.0)
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT company FROM jobs_seen
            WHERE notified_telegram = 1
              AND COALESCE(NULLIF(notified_at, 0), updated_at, discovered_at) >= ?;
        """, (cutoff,))
        return {normalize_company_key(r["company"]) for r in cursor.fetchall() if r["company"]}
    except Exception as e:
        logger.error(f"Error querying recently notified companies: {e}")
        return set()
    finally:
        conn.close()


def was_company_notified_recently(company: str, cooldown_hours: Optional[float] = None) -> bool:
    """Returns True if this company already received a Telegram job alert within cooldown_hours."""
    key = normalize_company_key(company)
    if not key:
        return False
    return key in get_recently_notified_companies(cooldown_hours=cooldown_hours)


def get_pending_telegram_jobs(limit: int = 15) -> List[Dict[str, Any]]:
    """
    Returns verified OPEN jobs saved while no Telegram subscriber was registered yet,
    filtering out companies already notified within COMPANY_COOLDOWN_HOURS and keeping
    at most one pending alert per company.
    """
    conn = get_connection()
    try:
        recent_companies = get_recently_notified_companies()
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM jobs_seen
            WHERE notified_telegram = 0
              AND status = 'new'
              AND vacancy_status = 'OPEN'
              AND is_accepting_applications = 1
            ORDER BY
                CASE
                    WHEN lower(location) LIKE '%ahmedabad%' OR lower(location) LIKE '%gandhinagar%' OR lower(location) LIKE '%sanand%' OR lower(location) LIKE '%gift city%' THEN 0
                    WHEN lower(location) LIKE '%india%' THEN 1
                    ELSE 2
                END,
                first_posted_at DESC,
                match_score DESC,
                discovered_at DESC
            LIMIT ?;
        """, (max(limit * 4, 40),))
        picked: List[Dict[str, Any]] = []
        seen_companies = set(recent_companies)
        for r in cursor.fetchall():
            rec = _deserialize_job_row(r)
            comp_key = normalize_company_key(rec.get("company", ""))
            if comp_key and comp_key in seen_companies:
                continue
            if comp_key:
                seen_companies.add(comp_key)
            picked.append(rec)
            if len(picked) >= limit:
                break
        return picked
    except Exception as e:
        logger.error(f"Error listing pending Telegram jobs: {e}")
        return []
    finally:
        conn.close()


def get_jobs_for_reverification(
    active_age_seconds: int = 900,
    closed_age_seconds: int = 21600,
    limit: int = 35,
) -> List[Dict[str, Any]]:
    """
    Returns jobs due for reverification:
    - Active / uncertain jobs not verified within active_age_seconds.
    - Previously notified CLOSED/FILLED/EXPIRED jobs not rechecked within closed_age_seconds (to detect reopenings).
    """
    now = time.time()
    active_cutoff = now - active_age_seconds
    closed_cutoff = now - closed_age_seconds
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            SELECT * FROM jobs_seen
            WHERE (
                vacancy_status IN ('OPEN', 'UNDER_VERIFICATION', 'UNKNOWN', 'APPLICATIONS_PAUSED', 'ON_HOLD')
                AND last_verified_at <= ?
            ) OR (
                vacancy_status IN ('CLOSED', 'EXPIRED', 'FILLED')
                AND (notified_telegram = 1 OR notified_email = 1)
                AND last_verified_at <= ?
            )
            ORDER BY
                CASE WHEN vacancy_status IN ('OPEN', 'UNDER_VERIFICATION', 'UNKNOWN') THEN 0 ELSE 1 END,
                last_verified_at ASC
            LIMIT ?;
        """, (active_cutoff, closed_cutoff, limit))
        return [_deserialize_job_row(r) for r in cursor.fetchall()]
    except Exception as e:
        logger.error(f"Error fetching jobs for reverification: {e}")
        return []
    finally:
        conn.close()


def update_vacancy_verification(
    job_id: int,
    new_status: str,
    is_accepting_applications: bool,
    http_status: int,
    confidence: float,
    evidence: str,
    application_deadline: str = "",
    verified_at: Optional[float] = None,
) -> Tuple[str, str]:
    """
    Updates a job's verification metadata and appends a vacancy_status_history row
    whenever status transitions. Returns (previous_status, new_status).
    """
    now = verified_at or time.time()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT vacancy_status, verification_attempts, application_deadline FROM jobs_seen WHERE id = ? LIMIT 1;", (job_id,))
        row = cursor.fetchone()
        if not row:
            return "", new_status

        prev_status = row["vacancy_status"] or "UNDER_VERIFICATION"
        attempts = int(row["verification_attempts"] or 0) + 1
        deadline_val = application_deadline or (row["application_deadline"] or "")
        status_changed = (new_status != prev_status)

        if status_changed:
            cursor.execute("""
                UPDATE jobs_seen SET
                    vacancy_status = ?,
                    is_accepting_applications = ?,
                    last_verified_at = ?,
                    last_status_change_at = ?,
                    verification_attempts = ?,
                    last_http_status = ?,
                    status_confidence = ?,
                    closure_evidence = ?,
                    application_deadline = ?,
                    updated_at = ?
                WHERE id = ?;
            """, (
                new_status, int(bool(is_accepting_applications)), now, now,
                attempts, int(http_status), float(confidence), evidence,
                deadline_val, now, job_id,
            ))
            cursor.execute("""
                INSERT INTO vacancy_status_history (
                    job_id, previous_status, new_status, http_status, confidence, evidence, verified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?);
            """, (job_id, prev_status, new_status, int(http_status), float(confidence), evidence, now))
        else:
            cursor.execute("""
                UPDATE jobs_seen SET
                    is_accepting_applications = ?,
                    last_verified_at = ?,
                    verification_attempts = ?,
                    last_http_status = ?,
                    status_confidence = ?,
                    closure_evidence = ?,
                    application_deadline = ?,
                    updated_at = ?
                WHERE id = ?;
            """, (
                int(bool(is_accepting_applications)), now, attempts,
                int(http_status), float(confidence), evidence, deadline_val, now, job_id,
            ))

        conn.commit()
        return prev_status, new_status
    except Exception as e:
        logger.error(f"Error updating vacancy verification for job {job_id}: {e}")
        return "", new_status
    finally:
        conn.close()


def mark_status_change_notified(job_id: int, notified_status_key: str):
    """Records the last status transition notified so closure/reopen alerts are sent once."""
    now = time.time()
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE jobs_seen SET last_notified_status = ?, status_change_notified_at = ?, updated_at = ? WHERE id = ?;",
            (notified_status_key, now, now, job_id),
        )
        conn.commit()
    except Exception as e:
        logger.error(f"Error recording status change notification for job {job_id}: {e}")
    finally:
        conn.close()


def get_vacancy_status_counts() -> Dict[str, int]:
    """Returns count breakdown by vacancy_status."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT vacancy_status, COUNT(*) AS cnt FROM jobs_seen GROUP BY vacancy_status;")
        return {r["vacancy_status"]: int(r["cnt"]) for r in cursor.fetchall()}
    except Exception:
        return {}
    finally:
        conn.close()


def mark_job_notified(job_id: int, telegram: Optional[bool] = None, email: Optional[bool] = None):
    """Updates Telegram/Email notification delivery flags for a job."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        now = time.time()
        updates = ["updated_at = ?"]
        params: List[Any] = [now]
        if telegram is not None:
            updates.append("notified_telegram = ?")
            params.append(1 if telegram else 0)
            if telegram:
                updates.append("notified_at = ?")
                params.append(now)
        if email is not None:
            updates.append("notified_email = ?")
            params.append(1 if email else 0)
        params.append(job_id)
        cursor.execute(f"UPDATE jobs_seen SET {', '.join(updates)} WHERE id = ?;", params)
        conn.commit()
    except Exception as e:
        logger.error(f"Error updating notification flags for job {job_id}: {e}")
    finally:
        conn.close()


def update_job_status(job_id: int, status: str) -> bool:
    """Updates application tracking status ('new', 'approved', 'applied', 'skipped')."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE jobs_seen SET status = ?, updated_at = ? WHERE id = ?;",
            (status, time.time(), job_id)
        )
        conn.commit()
        return cursor.rowcount > 0
    except Exception as e:
        logger.error(f"Error updating status for job {job_id}: {e}")
        return False
    finally:
        conn.close()


def get_job_stats() -> Dict[str, int]:
    """Returns summary counts of tracked jobs by track and status."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) FROM jobs_seen;")
        total = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM jobs_seen WHERE track = 'full_stack';")
        full_stack = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM jobs_seen WHERE track = 'ai_ml';")
        ai_ml = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM jobs_seen WHERE status = 'applied';")
        applied = cursor.fetchone()[0]
        cursor.execute("SELECT COUNT(*) FROM jobs_seen WHERE status = 'approved';")
        approved = cursor.fetchone()[0]
        return {
            "total": total,
            "full_stack": full_stack,
            "ai_ml": ai_ml,
            "applied": applied,
            "approved": approved,
        }
    except Exception:
        return {"total": 0, "full_stack": 0, "ai_ml": 0, "applied": 0, "approved": 0}
    finally:
        conn.close()


def record_scan_log(
    started_at: float,
    finished_at: float,
    ist_time: str,
    trigger_mode: str,
    sources_ok: int,
    sources_failed: int,
    total_found: int,
    new_matched: int,
    telegram_sent: int,
    email_sent: int,
    notes: str = "",
) -> int:
    """Persists automatic/manual scan execution logs into SQLite."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO scan_logs (
                started_at, finished_at, ist_time, trigger_mode,
                sources_ok, sources_failed, total_found, new_matched,
                telegram_sent, email_sent, notes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
        """, (
            started_at, finished_at, ist_time, trigger_mode,
            sources_ok, sources_failed, total_found, new_matched,
            telegram_sent, email_sent, notes,
        ))
        conn.commit()
        return int(cursor.lastrowid)
    except Exception as e:
        logger.error(f"Error recording scan log: {e}")
        return 0
    finally:
        conn.close()


def get_recent_scan_logs(limit: int = 10) -> List[Dict[str, Any]]:
    """Returns latest scan execution logs."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM scan_logs ORDER BY id DESC LIMIT ?;", (limit,))
        return [dict(r) for r in cursor.fetchall()]
    except Exception:
        return []
    finally:
        conn.close()



