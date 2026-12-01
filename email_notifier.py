"""
MeetBot Personal Job Hunter — Email Notification Builder & SMTP Sender
=======================================================================
Sends concise, readable HTML + plain-text job notifications exclusively to
Meet's configured Gmail (panchalmeet548@gmail.com).
Never emails recruiters or attaches/exposes the resume automatically.
"""

import html
import smtplib
import logging
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from typing import List, Dict, Any, Tuple, Optional

import config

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
    track_label = "TRACK 2: AI / ML (Entry-Level / Intern)" if is_aiml else "TRACK 1: Full Stack / Software Dev"
    badge_bg = "#eef2ff" if is_aiml else "#ecfdf5"
    badge_fg = "#3730a3" if is_aiml else "#065f46"

    company = html.escape(job.get("company", ""))
    position = html.escape(job.get("title", ""))
    location = html.escape(f"{job.get('location', '')} ({job.get('work_mode', '')})".strip())
    salary = html.escape(job.get("salary") or "Not disclosed")
    eligibility = html.escape(job.get("experience_eligibility") or job.get("experience_req") or "See posting")
    match_score = job.get("match_score", 0)
    matched_skills = html.escape(", ".join(job.get("matched_skills", [])[:6]) or "Core profile")
    missing_skills = html.escape(", ".join(job.get("missing_skills", [])[:6]) or "None identified")
    training_notes = html.escape(job.get("training_notes") or "")
    apply_url = html.escape(job.get("apply_url", "#"))
    draft_subject = html.escape(job.get("draft_subject", ""))
    draft_body = html.escape(job.get("draft_body", ""))
    draft_preview = html.escape(_short_preview(job.get("draft_body", ""), 260))
    full_desc = html.escape((job.get("description") or "No extended description available.").strip())
    job_id = job.get("id", "")

    telegram_link_html = ""
    if bot_username and job_id:
        tg_url = f"https://t.me/{html.escape(bot_username)}?start=job_{job_id}"
        telegram_link_html = (
            f' &nbsp;|&nbsp; <a href="{tg_url}" style="color:#2563eb;text-decoration:none;font-weight:600;">'
            f'Open Full Details in Private Telegram (#{job_id})</a>'
        )
    elif job_id:
        telegram_link_html = f' &nbsp;|&nbsp; <span style="color:#475569;">In Telegram: <code>/job {job_id}</code></span>'

    aiml_extra_row = ""
    if is_aiml:
        aiml_extra_row = (
            f'<tr><td style="padding:4px 0;color:#475569;width:155px;"><strong>Skills / Training:</strong></td>'
            f'<td style="padding:4px 0;color:#0f172a;">Required/Learn: {missing_skills}'
            f'{f" — {training_notes}" if training_notes else ""}</td></tr>'
        )

    return f"""
    <div style="border:1px solid #e2e8f0;border-radius:10px;padding:18px;margin-bottom:18px;background:#ffffff;">
      <div style="margin-bottom:10px;">
        <span style="display:inline-block;padding:3px 10px;border-radius:999px;font-size:12px;font-weight:700;background:{badge_bg};color:{badge_fg};">
          {track_label}
        </span>
      </div>
      <h2 style="margin:0 0 10px 0;font-size:18px;color:#0f172a;">{position} — {company}</h2>

      <table style="width:100%;border-collapse:collapse;font-size:14px;line-height:1.45;">
        <tr>
          <td style="padding:4px 0;color:#475569;width:155px;"><strong>Company:</strong></td>
          <td style="padding:4px 0;color:#0f172a;">{company}</td>
        </tr>
        <tr>
          <td style="padding:4px 0;color:#475569;"><strong>Position:</strong></td>
          <td style="padding:4px 0;color:#0f172a;">{position}</td>
        </tr>
        <tr>
          <td style="padding:4px 0;color:#475569;"><strong>Location:</strong></td>
          <td style="padding:4px 0;color:#0f172a;">{location}</td>
        </tr>
        <tr>
          <td style="padding:4px 0;color:#475569;"><strong>Salary / Stipend:</strong></td>
          <td style="padding:4px 0;color:#0f172a;">{salary}</td>
        </tr>
        <tr>
          <td style="padding:4px 0;color:#475569;"><strong>Eligibility:</strong></td>
          <td style="padding:4px 0;color:#0f172a;">{eligibility}</td>
        </tr>
        <tr>
          <td style="padding:4px 0;color:#475569;"><strong>Resume Match:</strong></td>
          <td style="padding:4px 0;color:#0f172a;"><strong>{match_score}%</strong> ({matched_skills})</td>
        </tr>
        {aiml_extra_row}
        <tr>
          <td style="padding:6px 0;color:#475569;"><strong>Application Link:</strong></td>
          <td style="padding:6px 0;">
            <a href="{apply_url}" style="display:inline-block;padding:6px 14px;background:#2563eb;color:#ffffff;text-decoration:none;border-radius:6px;font-weight:600;font-size:13px;">
              Apply / View Posting
            </a>
            {telegram_link_html}
          </td>
        </tr>
      </table>

      <div style="margin-top:14px;padding:12px;background:#f8fafc;border-left:3px solid #2563eb;border-radius:4px;">
        <div style="font-size:12px;font-weight:700;color:#334155;margin-bottom:4px;">
          APPLICATION EMAIL PREVIEW (Subject: {draft_subject})
        </div>
        <div style="font-size:13px;color:#334155;line-height:1.5;">
          {draft_preview}
        </div>
      </div>

      <details style="margin-top:12px;border:1px solid #e2e8f0;border-radius:6px;padding:10px;background:#fafafa;">
        <summary style="cursor:pointer;font-size:13px;font-weight:700;color:#1e40af;">
          Read More — Full Description &amp; Complete Personalized Draft
        </summary>
        <div style="margin-top:10px;font-size:13px;color:#334155;line-height:1.55;">
          <p style="margin:0 0 8px 0;"><strong>Full Description Snippet:</strong><br>{full_desc}</p>
          <p style="margin:8px 0 4px 0;"><strong>Subject:</strong> {draft_subject}</p>
          <pre style="white-space:pre-wrap;font-family:Arial,sans-serif;font-size:13px;background:#ffffff;border:1px solid #e2e8f0;padding:10px;border-radius:6px;margin:0;">{draft_body}</pre>
        </div>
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
    subject = (
        f"MeetBot Job Alert: {len(jobs)} Match(es) "
        f"[Full Stack: {fs_count} | AI/ML: {ai_count}]"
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
        track_lbl = "AI/ML (Entry-Level / Intern)" if j.get("track") == "ai_ml" else "Full Stack / Software Dev"
        plain_lines.extend([
            f"[{track_lbl}]",
            f"Company: {j.get('company')}",
            f"Position: {j.get('title')}",
            f"Location: {j.get('location')} ({j.get('work_mode')})",
            f"Salary/Stipend: {j.get('salary') or 'Not disclosed'}",
            f"Experience Eligibility: {j.get('experience_eligibility') or j.get('experience_req') or 'See posting'}",
            f"Resume Match: {j.get('match_score')}% ({', '.join(j.get('matched_skills', [])[:5])})",
            f"Application Link: {j.get('apply_url')}",
            f"Draft Preview: {_short_preview(j.get('draft_body', ''), 240)}",
            f"Full Draft Subject: {j.get('draft_subject')}",
            j.get("draft_body", ""),
            "-" * 55,
        ])
    plain_lines.append("Reminder: Drafts only. Never sent to recruiters without your approval.")
    return subject, html_body, "\n".join(plain_lines)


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
    if not target_email:
        return False, "NOTIFICATION_EMAIL is not configured."

    if not is_email_configured():
        msg = (
            f"SMTP credentials not configured (SMTP_USER / SMTP_APP_PASSWORD). "
            f"Email notification to {target_email} skipped; job saved in Telegram & DB."
        )
        logger.info(msg)
        return False, msg

    subject, html_body, plain_body = build_job_digest_email(jobs, bot_username=bot_username)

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

        logger.info(f"Sent job notification email ({len(jobs)} jobs) to {target_email}")
        return True, f"Email delivered to {target_email}"
    except Exception as e:
        logger.error(f"Failed sending job notification email to {target_email}: {e}")
        return False, f"SMTP delivery failed: {e}"
