"""
MeetBot Personal Job Hunter — Email Notification Builder & SMTP Sender
=======================================================================
Sends concise, readable HTML + plain-text job notifications exclusively to
Meet's configured Gmail (panchalmeet548@gmail.com).
Never emails recruiters or attaches/exposes the resume automatically.
"""

import html
import datetime
import smtplib
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import List, Dict, Any, Tuple, Optional

import pytz
import config
import job_engine

logger = logging.getLogger("EmailNotifier")


def is_email_configured() -> bool:
    """Returns True when SMTP credentials and target recipient are configured."""
    return bool(
        config.NOTIFICATION_EMAIL
        and config.SMTP_USER
        and config.SMTP_APP_PASSWORD
        and "your_" not in config.SMTP_USER.lower()
        and "your_" not in config.SMTP_APP_PASSWORD.lower()
    )


def _short_preview(text: str, max_chars: int = 240) -> str:
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    joined = " ".join(lines[:4])
    if len(joined) > max_chars:
        return joined[: max_chars - 3].rstrip() + "..."
    return joined


def _render_job_card_html(job: Dict[str, Any], bot_username: str = "") -> str:
    track = job.get("track", "full_stack")
    is_aiml = track == "ai_ml"
    track_label = "CATEGORY B: AI / ML (Entry-Level / Intern)" if is_aiml else "CATEGORY A: Full Stack / Software Dev"
    badge_bg = "#eef2ff" if is_aiml else "#ecfdf5"
    badge_fg = "#3730a3" if is_aiml else "#065f46"

    company = html.escape(job.get("company", ""))
    position = html.escape(job.get("title", ""))
    location = html.escape(job.get("location", ""))
    work_mode = html.escape(job.get("work_mode", ""))
    salary = html.escape(job.get("salary") or "Not disclosed")
    eligibility = html.escape(job.get("experience_eligibility") or job.get("experience_req") or "See posting")
    match_score = job.get("match_score", 0)
    req_skills = html.escape(", ".join((job.get("required_skills") or job.get("matched_skills") or [])[:8]) or "Software Development")
    missing_skills = html.escape(", ".join(job.get("missing_skills", [])[:6]) or "None identified")
    training_notes = html.escape(job.get("training_notes") or "")
    apply_url = html.escape(job.get("apply_url", "#"))
    original_url = html.escape(job.get("original_url") or job.get("apply_url", "#"))
    poster_url = (job.get("poster_url") or "").strip()
    source = html.escape(job.get("source", ""))
    posted_date = html.escape(job.get("first_posted_at") or job.get("posted_date") or "") or "Not specified"
    deadline = html.escape(job.get("application_deadline") or "")
    v_status = html.escape(job.get("vacancy_status") or "OPEN")

    def _fmt_ts(ts_val):
        try:
            v = float(ts_val or 0)
            if v <= 0:
                return "Just now"
            return datetime.datetime.fromtimestamp(v, pytz.timezone(config.TIMEZONE)).strftime("%Y-%m-%d %H:%M IST")
        except Exception:
            return "N/A"

    discovered_str = html.escape(_fmt_ts(job.get("first_discovered_at") or job.get("discovered_at")))
    verified_str = html.escape(_fmt_ts(job.get("last_verified_at")))
    draft_subject = html.escape(job.get("draft_subject", ""))
    draft_body = html.escape(job.get("draft_body", ""))
    desc_raw = (job.get("description") or "See official job posting for full description.").strip()
    desc_preview = html.escape(_short_preview(desc_raw, 260))
    full_desc = html.escape(desc_raw)
    job_id = job.get("id", "")

    poster_html = ""
    if poster_url.startswith(("https://", "http://")):
        poster_html = (
            f'<div style="margin-bottom:10px;">'
            f'<img src="{html.escape(poster_url)}" alt="{company} recruitment poster" '
            f'style="max-height:64px;max-width:220px;border-radius:6px;border:1px solid #e2e8f0;" />'
            f'</div>'
        )

    read_more_link = ""
    if bot_username and job_id:
        tg_url = f"https://t.me/{html.escape(bot_username)}?start=job_{job_id}"
        read_more_link = (
            f'<a href="{tg_url}" style="color:#1e40af;font-weight:700;text-decoration:underline;">'
            f'READ MORE (Full Details in Private Telegram)</a>'
        )
    else:
        read_more_link = (
            f'<a href="{original_url}" style="color:#1e40af;font-weight:700;text-decoration:underline;">'
            f'READ MORE on {source or "Posting"}</a>'
        )

    aiml_extra_row = ""
    if is_aiml:
        aiml_extra_row = (
            f'<tr><td style="padding:4px 0;color:#475569;width:165px;"><strong>AI/ML Skills &amp; Training:</strong></td>'
            f'<td style="padding:4px 0;color:#0f172a;">To learn: {missing_skills}'
            f'{f" — {training_notes}" if training_notes else ""}</td></tr>'
        )

    deadline_row = (
        f'<tr><td style="padding:4px 0;color:#475569;"><strong>Application Deadline:</strong></td>'
        f'<td style="padding:4px 0;color:#0f172a;">{deadline}</td></tr>'
        if deadline else ""
    )

    posted_row = (
        f'<tr><td style="padding:4px 0;color:#475569;"><strong>Posted / Source:</strong></td>'
        f'<td style="padding:4px 0;color:#0f172a;">{posted_date} ({source})</td></tr>'
        f'<tr><td style="padding:4px 0;color:#475569;"><strong>First Discovered:</strong></td>'
        f'<td style="padding:4px 0;color:#0f172a;">{discovered_str}</td></tr>'
        f'<tr><td style="padding:4px 0;color:#475569;"><strong>Last Verified:</strong></td>'
        f'<td style="padding:4px 0;color:#0f172a;">{verified_str} (Status: <strong>{v_status}</strong>)</td></tr>'
        f'{deadline_row}'
    )

    priority = job_engine.evaluate_priority_highlight(job)
    is_red = priority["is_red_priority"]
    card_bg = "#fee2e2" if is_red else "#ffffff"
    card_border = "2px solid #dc2626" if is_red else "1px solid #e2e8f0"
    preview_bg = "#fef2f2" if is_red else "#f8fafc"
    draft_bg = "#ffffff" if is_red else "#f0f9ff"
    draft_border = "4px solid #dc2626" if is_red else "3px solid #0284c7"

    red_banner_html = ""
    if is_red:
        red_banner_html = (
            f'<div style="background:#dc2626;color:#ffffff;padding:8px 12px;border-radius:6px;'
            f'font-size:12px;font-weight:800;letter-spacing:0.3px;margin-bottom:12px;">'
            f'&#128308; PRIORITY RED ALERT: {html.escape(priority["reason"])}'
            f'</div>'
        )

    return f"""
    <div style="border:{card_border};border-radius:10px;padding:18px;margin-bottom:18px;background:{card_bg};">
      {red_banner_html}
      <div style="margin-bottom:10px;">
        <span style="display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;background:{badge_bg};color:{badge_fg};">
          {track_label}
        </span>
      </div>
      {poster_html}
      <h2 style="margin:0 0 10px 0;font-size:18px;color:#0f172a;">{position} — {company}</h2>

      <table style="width:100%;border-collapse:collapse;font-size:14px;line-height:1.45;">
        <tr><td style="padding:4px 0;color:#475569;width:165px;"><strong>Company:</strong></td><td style="padding:4px 0;color:#0f172a;">{company}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;"><strong>Job Title:</strong></td><td style="padding:4px 0;color:#0f172a;">{position}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;"><strong>Location:</strong></td><td style="padding:4px 0;color:#0f172a;">{location}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;"><strong>Work Mode:</strong></td><td style="padding:4px 0;color:#0f172a;">{work_mode}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;"><strong>Salary / Stipend:</strong></td><td style="padding:4px 0;color:#0f172a;">{salary}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;"><strong>Experience Req.:</strong></td><td style="padding:4px 0;color:#0f172a;">{eligibility}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;"><strong>Required Skills:</strong></td><td style="padding:4px 0;color:#0f172a;">{req_skills}</td></tr>
        <tr><td style="padding:4px 0;color:#475569;"><strong>Resume Match:</strong></td><td style="padding:4px 0;color:#0f172a;"><strong>{match_score}%</strong></td></tr>
        {aiml_extra_row}
        {posted_row}
        <tr>
          <td style="padding:6px 0;color:#475569;"><strong>Links:</strong></td>
          <td style="padding:6px 0;">
            <a href="{apply_url}" style="display:inline-block;padding:6px 14px;background:{'#b91c1c' if is_red else '#2563eb'};color:#ffffff;text-decoration:none;border-radius:6px;font-weight:600;font-size:13px;">
              Official Application Link
            </a>
            &nbsp;|&nbsp;
            <a href="{original_url}" style="color:{'#991b1b' if is_red else '#2563eb'};text-decoration:underline;font-size:13px;">Original Posting</a>
            &nbsp;|&nbsp;
            {read_more_link}
          </td>
        </tr>
      </table>

      <div style="margin-top:12px;padding:10px 12px;background:{preview_bg};border-radius:6px;font-size:13px;color:#334155;">
        <strong>Job Description Preview:</strong> {desc_preview} ({read_more_link})
      </div>

      <div style="margin-top:12px;padding:12px;background:{draft_bg};border-left:{draft_border};border-radius:4px;">
        <div style="font-size:12px;font-weight:700;color:{'#991b1b' if is_red else '#0c4a6e'};margin-bottom:6px;">
          READY-TO-USE APPLICATION EMAIL DRAFT (NOT SENT AUTOMATICALLY)
        </div>
        <div style="font-size:13px;color:#0f172a;margin-bottom:6px;"><strong>Subject:</strong> {draft_subject}</div>
        <pre style="white-space:pre-wrap;font-family:Arial,sans-serif;font-size:13px;color:#1e293b;margin:0;">{draft_body}</pre>
      </div>

      <details style="margin-top:10px;border:1px solid #e2e8f0;border-radius:6px;padding:10px;background:#fafafa;">
        <summary style="cursor:pointer;font-size:13px;font-weight:700;color:#1e40af;">
          READ MORE — Full Job Description
        </summary>
        <div style="margin-top:8px;font-size:13px;color:#334155;line-height:1.55;">{full_desc}</div>
      </details>
    </div>
    """


def build_job_digest_email(
    jobs: List[Dict[str, Any]],
    bot_username: str = "",
) -> Tuple[str, str, str]:
    """
    Builds (subject, html_body, plain_text_body) for one or more matched jobs.
    """
    fs_count = sum(1 for j in jobs if j.get("track") == "full_stack")
    ai_count = sum(1 for j in jobs if j.get("track") == "ai_ml")
    red_count = sum(1 for j in jobs if job_engine.evaluate_priority_highlight(j)["is_red_priority"])
    priority_tag = f"🔴 Priority: {red_count} | " if red_count > 0 else ""
    subject = (
        f"MeetBot Job Alert: {len(jobs)} Match(es) "
        f"[{priority_tag}Full Stack: {fs_count} | AI/ML: {ai_count}]"
    )

    cards_html = "\n".join(_render_job_card_html(j, bot_username=bot_username) for j in jobs)
    html_body = f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:20px;background:#f1f5f9;font-family:Arial,Helvetica,sans-serif;color:#0f172a;">
  <div style="max-width:680px;margin:0 auto;">
    <div style="background:#0f172a;color:#ffffff;padding:18px 20px;border-radius:10px;margin-bottom:16px;">
      <h1 style="margin:0;font-size:20px;">MeetBot Personal Job Hunter</h1>
      <p style="margin:6px 0 0 0;font-size:13px;color:#cbd5e1;">
        Ahmedabad • Gandhinagar • Remote (India) • Hybrid | Full Stack ({fs_count}) &amp; AI/ML ({ai_count})
      </p>
    </div>

    {cards_html}

    <div style="padding:12px 16px;background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;font-size:12px;color:#9a3412;">
      <strong>Privacy &amp; Approval Reminder:</strong> This alert was sent only to your configured email
      (<code>{html.escape(config.NOTIFICATION_EMAIL)}</code>). MeetBot never contacts recruiters, attaches
      your resume, or submits applications without your explicit approval.
    </div>
  </div>
</body>
</html>"""

    plain_lines = [
        f"MEETBOT PERSONAL JOB HUNTER ({len(jobs)} matches)",
        f"Locations: Ahmedabad | Gandhinagar | Remote | Hybrid",
        "=" * 55,
    ]
    for j in jobs:
        track_lbl = "Category B: AI/ML (Entry-Level / Intern)" if j.get("track") == "ai_ml" else "Category A: Full Stack / Software Dev"
        req_sk = ", ".join((j.get("required_skills") or j.get("matched_skills") or [])[:8]) or "Software Development"
        plain_lines.extend([
            f"[{track_lbl}]",
            f"Company: {j.get('company')}",
            f"Job Title: {j.get('title')}",
            f"Location: {j.get('location')}",
            f"Work Mode: {j.get('work_mode')}",
            f"Salary/Stipend: {j.get('salary') or 'Not disclosed'}",
            f"Experience Requirements: {j.get('experience_eligibility') or j.get('experience_req') or 'See posting'}",
            f"Required Skills: {req_sk}",
            f"Resume Match: {j.get('match_score')}%",
            f"Vacancy Status: {j.get('vacancy_status') or 'OPEN'}",
            f"Posted Date: {j.get('first_posted_at') or j.get('posted_date') or 'Not specified'}",
            f"Application Deadline: {j.get('application_deadline') or 'Not specified'}",
            f"Description Preview: {_short_preview(j.get('description', ''), 240)}",
            f"Original Posting Link: {j.get('original_url') or j.get('apply_url')}",
            f"Official Application Link: {j.get('apply_url')}",
            f"Draft Subject: {j.get('draft_subject')}",
            j.get("draft_body", ""),
            "-" * 55,
        ])
    plain_lines.append("Reminder: Drafts only. Never sent to recruiters without your approval.")
    return subject, html_body, "\n".join(plain_lines)


def _deliver_smtp_mime(subject: str, plain_body: str, html_body: str, target_email: str) -> Tuple[bool, str]:
    """Shared SMTP sender for job notifications and status change alerts."""
    if not target_email:
        return False, "NOTIFICATION_EMAIL is not configured."

    if not is_email_configured():
        msg = (
            f"SMTP credentials not configured (SMTP_USER / SMTP_APP_PASSWORD). "
            f"Email notification to {target_email} skipped; job saved in Telegram & DB."
        )
        logger.info(msg)
        return False, msg

    mime_msg = MIMEMultipart("alternative")
    mime_msg["Subject"] = subject
    mime_msg["From"] = config.SMTP_USER
    mime_msg["To"] = target_email
    mime_msg.attach(MIMEText(plain_body, "plain", "utf-8"))
    mime_msg.attach(MIMEText(html_body, "html", "utf-8"))

    try:
        if config.SMTP_USE_SSL or config.SMTP_PORT == 465:
            with smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as server:
                server.login(config.SMTP_USER, config.SMTP_APP_PASSWORD)
                server.sendmail(config.SMTP_USER, [target_email], mime_msg.as_string())
        else:
            with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20) as server:
                server.starttls()
                server.login(config.SMTP_USER, config.SMTP_APP_PASSWORD)
                server.sendmail(config.SMTP_USER, [target_email], mime_msg.as_string())

        logger.info(f"Sent email '{subject}' to {target_email}")
        return True, f"Email delivered to {target_email}"
    except Exception as e:
        logger.error(f"Failed sending email to {target_email}: {e}")
        return False, f"SMTP delivery failed: {e}"


def send_job_notification_email(
    jobs: List[Dict[str, Any]],
    recipient_email: Optional[str] = None,
    bot_username: str = "",
) -> Tuple[bool, str]:
    """
    Sends the job digest email exclusively to Meet's configured Gmail address.
    Returns (success, status_message).
    """
    if not jobs:
        return False, "No jobs provided to send."
    target_email = (recipient_email or config.NOTIFICATION_EMAIL).strip()
    subject, html_body, plain_body = build_job_digest_email(jobs, bot_username=bot_username)
    return _deliver_smtp_mime(subject, plain_body, html_body, target_email)


def send_vacancy_status_change_email(
    job: Dict[str, Any],
    previous_status: str,
    current_status: str,
    recipient_email: Optional[str] = None,
) -> Tuple[bool, str]:
    """
    Sends a concise Gmail alert when a previously notified vacancy closes, fills, expires, or reopens.
    """
    target_email = (recipient_email or config.NOTIFICATION_EMAIL).strip()
    company = job.get("company", "")
    title = job.get("title", "")
    evidence = job.get("closure_evidence") or "Verified via official posting"
    try:
        verified_str = datetime.datetime.fromtimestamp(
            float(job.get("last_verified_at") or 0), pytz.timezone(config.TIMEZONE)
        ).strftime("%Y-%m-%d %H:%M IST")
    except Exception:
        verified_str = "Just now"

    is_reopen = (current_status == "OPEN")
    tag = "VACANCY REOPENED" if is_reopen else "VACANCY CLOSED / UPDATED"
    subject = f"MeetBot {tag}: {title} at {company} ({previous_status} -> {current_status})"

    plain_body = (
        f"MEETBOT VACANCY STATUS UPDATE\n"
        f"Company: {company}\n"
        f"Position: {title}\n"
        f"Previous Status: {previous_status}\n"
        f"Current Status: {current_status}\n"
        f"Last Verified: {verified_str}\n"
        f"Evidence: {evidence}\n"
        f"Link: {job.get('apply_url', '')}\n"
    )
    banner_bg = "#ecfdf5" if is_reopen else "#fef2f2"
    banner_fg = "#065f46" if is_reopen else "#991b1b"
    html_body = f"""<!DOCTYPE html>
<html><body style="font-family:Arial,sans-serif;background:#f1f5f9;padding:20px;color:#0f172a;">
  <div style="max-width:600px;margin:0 auto;background:#ffffff;border-radius:10px;border:1px solid #e2e8f0;padding:20px;">
    <div style="padding:10px 14px;border-radius:8px;background:{banner_bg};color:{banner_fg};font-weight:700;margin-bottom:14px;">
      {html.escape(tag)}: {html.escape(previous_status)} &rarr; {html.escape(current_status)}
    </div>
    <p style="margin:4px 0;"><strong>Company:</strong> {html.escape(company)}</p>
    <p style="margin:4px 0;"><strong>Position:</strong> {html.escape(title)}</p>
    <p style="margin:4px 0;"><strong>Last Verified:</strong> {html.escape(verified_str)}</p>
    <p style="margin:4px 0;"><strong>Evidence:</strong> {html.escape(evidence)}</p>
    <p style="margin:12px 0 0 0;"><a href="{html.escape(job.get('apply_url', '#'))}" style="color:#2563eb;">View Original Posting</a></p>
  </div>
</body></html>"""
    return _deliver_smtp_mime(subject, plain_body, html_body, target_email)
