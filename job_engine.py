"""
MeetBot Personal Job Hunter — Matching & Personalized Application Draft Engine
===============================================================================
Evaluates Track 1 (Full Stack / Software Dev) and Track 2 (AI / ML Entry-Level)
opportunities against Meet Panchal's parsed resume without ever mixing tracks
or misrepresenting software development experience as professional AI/ML experience.
"""

import re
import html
import datetime
import logging
from typing import Dict, Any, List, Tuple

import pytz
import config
from job_scraper import JobListing

logger = logging.getLogger("JobEngine")

# Core developer skills aligned with Meet's profile & spec
DEV_SKILL_CATALOG = [
    "React.js", "React", "Next.js", "JavaScript", "HTML", "CSS", "Bootstrap",
    "Python", "Django", "C#", ".NET", "ASP.NET Core", "Laravel", "PHP",
    "SQL Server", "MySQL", "MongoDB", "Django ORM", "SQLite", "SQL",
    "Node.js", "Express.js", "REST API", "Git", "GitHub", "TypeScript"
]

# AI/ML skills to detect in Track 2 job descriptions (to highlight required skills & learning paths)
AIML_SKILL_CATALOG = [
    "Python", "Machine Learning", "Artificial Intelligence", "Deep Learning",
    "Generative AI", "LLM", "RAG", "LangChain", "NLP", "Computer Vision",
    "PyTorch", "TensorFlow", "Scikit-learn", "Pandas", "NumPy", "OpenAI",
    "Hugging Face", "Data Science", "Prompt Engineering", "SQL", "FastAPI"
]

# Known MNC & global enterprise tech employers (matched cleanly by word boundaries)
MNC_COMPANY_PATTERNS = [
    "tata consultancy", "tcs", "infosys", "wipro", "hcl", "hcltech", "tech mahindra",
    "cognizant", "accenture", "capgemini", "ibm", "microsoft", "google", "amazon",
    "aws", "meta", "apple", "oracle", "sap", "cisco", "adobe", "salesforce",
    "intel", "nvidia", "qualcomm", "amd", "dell", "hewlett packard", "hp", "hpe",
    "vmware", "broadcom", "servicenow", "workday", "atlassian", "intuit", "paypal",
    "visa", "mastercard", "jpmorgan", "jp morgan", "goldman sachs", "morgan stanley",
    "barclays", "citibank", "citi", "deutsche bank", "siemens", "bosch", "honeywell",
    "philips", "samsung", "lg", "sony", "deloitte", "ey", "ernst & young", "pwc",
    "kpmg", "zoho", "freshworks", "postman", "browserstack", "gitlab", "elastic",
    "canonical", "mongodb", "cloudflare", "databricks", "snowflake", "stripe",
    "twilio", "uber", "airbnb", "netflix", "spotify", "zscaler", "crowdstrike",
    "palo alto networks", "fortinet", "juniper", "netapp", "red hat", "redhat",
    "thoughtworks", "persistent", "ltimindtree", "l&t infotech", "mphasis", "coforge",
    "hexaware", "mindtree", "cyient", "birlasoft", "zensar", "kpit", "tata elxsi",
    "einfochips", "arrow electronics", "datadog", "coinbase", "figma", "rubrik",
    "palantir", "meesho", "paytm", "razorpay", "phonepe", "flipkart", "swiggy",
    "zomato", "cred", "groww", "zeta", "epam", "luxoft", "publicis sapient",
    "rakuten", "paypal", "expedia", "booking.com", "thomson reuters", "ge healthcare"
]
_MNC_REGEX = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(re.escape(p) for p in MNC_COMPANY_PATTERNS) + r")(?![a-z0-9])",
    re.IGNORECASE,
)


def is_mnc_company(company_name: str, description: str = "") -> bool:
    """Returns True when the hiring company is a recognized MNC or global enterprise."""
    comp = (company_name or "").strip()
    if comp and _MNC_REGEX.search(comp):
        return True
    desc_head = (description or "")[:300].lower()
    if any(tok in desc_head for tok in ("fortune 500", "multinational", "global mnc")):
        return True
    return False


def evaluate_priority_highlight(job_record: Dict[str, Any]) -> Dict[str, Any]:
    """
    Determines whether a job should receive a RED priority highlight in email & Telegram:
    1) Recognized MNC / global enterprise hiring, OR
    2) High selection chance for Meet based on resume match score, matched skills & local city fit.
    """
    company = job_record.get("company", "") or ""
    description = job_record.get("description", "") or ""
    match_score = int(job_record.get("match_score") or 0)
    matched_skills = job_record.get("matched_skills") or []
    location = (job_record.get("location") or "").lower()
    is_local = any(city in location for city in ("ahmedabad", "gandhinagar"))

    is_mnc = is_mnc_company(company, description)
    is_high_chance = (
        match_score >= config.HIGH_CHANCE_MATCH_SCORE
        or (len(matched_skills) >= 3 and match_score >= 75)
        or (is_local and match_score >= 72)
    )
    badges: List[str] = []
    if is_mnc:
        badges.append("MNC COMPANY")
    if is_high_chance:
        badges.append(f"HIGH CHANCE ({match_score}% Match)")

    return {
        "is_mnc": is_mnc,
        "is_high_chance": is_high_chance,
        "is_red_priority": is_mnc or is_high_chance,
        "badges": badges,
        "reason": " • ".join(badges),
    }


def _normalize_candidate_skills(profile: Dict[str, Any]) -> List[str]:
    """Combines extracted resume skills with canonical aliases for accurate matching."""
    skills = list(profile.get("skills", {}).get("all", []))
    # Normalize React <-> React.js alias check
    lower_set = {s.lower() for s in skills}
    if "react.js" in lower_set and "React" not in skills:
        skills.append("React")
    if "react" in lower_set and "React.js" not in skills:
        skills.append("React.js")
    return skills


def _find_skills_in_text(text: str, catalog: List[str]) -> List[str]:
    text_low = (text or "").lower()
    found: List[str] = []
    for skill in catalog:
        s_low = skill.lower()
        if s_low in ("c#", ".net"):
            hit = s_low in text_low
        elif s_low == "sql":
            hit = bool(re.search(r"\bsql\b", text_low))
        elif s_low == "rag":
            hit = bool(re.search(r"\brag\b", text_low))
        elif s_low == "llm":
            hit = bool(re.search(r"\bllms?\b", text_low))
        elif s_low == "nlp":
            hit = bool(re.search(r"\bnlp\b", text_low))
        else:
            hit = bool(re.search(rf"(?<![a-z0-9]){re.escape(s_low)}(?![a-z0-9])", text_low))
        if hit and skill not in found:
            found.append(skill)
    return found


def score_job_against_profile(job: JobListing, profile: Dict[str, Any]) -> Dict[str, Any]:
    """
    Scores a job listing against the parsed candidate profile.
    Keeps Track 1 (Full Stack) and Track 2 (AI/ML) evaluations strictly separate.
    """
    candidate_skills = _normalize_candidate_skills(profile)
    candidate_low = {s.lower() for s in candidate_skills}
    combined_text = f"{job.title} {' '.join(job.raw_tags)} {job.description}"

    if job.track == "ai_ml":
        required_skills = _find_skills_in_text(combined_text, AIML_SKILL_CATALOG)
        matched = [s for s in required_skills if s.lower() in candidate_low]
        missing = [s for s in required_skills if s.lower() not in candidate_low]

        # Base readiness from Python + backend + SQL foundation (never penalize lack of AI experience)
        base_score = 60
        if "python" in candidate_low:
            base_score += 15
        if any(db in candidate_low for db in ("sql", "mysql", "sql server", "django orm")):
            base_score += 5
        if job.is_internship or job.is_fresher:
            base_score += 8
        if job.provides_training:
            base_score += 8
        sal_low = (job.salary or "").lower()
        if "unpaid" in sal_low:
            base_score -= 12
        elif any(sym in sal_low for sym in ("₹", "$", "lpa", "/month", "/year")):
            base_score += 6
        if any(city in job.location.lower() for city in ("ahmedabad", "gandhinagar")):
            base_score += 4
        score = min(98, max(45, base_score + min(10, len(matched) * 4)))

        training_parts = []
        if job.is_internship:
            training_parts.append("Internship track")
        if job.is_fresher:
            training_parts.append("Fresher / Entry-level friendly")
        if job.provides_training:
            training_parts.append("Company mentions training / mentorship")
        if missing:
            training_parts.append(f"Skills to pick up: {', '.join(missing[:5])}")
        if not training_parts:
            training_parts.append("Beginner-friendly AI/ML entry opportunity; Python & software foundation applies.")

        exp_label = job.experience_req or (
            "Internship / Fresher / Trainee (No prior AI/ML experience required)"
        )
        return {
            "match_score": score,
            "matched_skills": matched or ["Python", "Software Engineering Basics"],
            "missing_skills": missing,
            "required_skills": required_skills or ["Python", "Machine Learning"],
            "training_notes": " | ".join(training_parts),
            "experience_eligibility": exp_label,
        }

    # Track 1: Full Stack / Software Development (working professional)
    required_skills = _find_skills_in_text(combined_text, DEV_SKILL_CATALOG)
    matched = [s for s in required_skills if s.lower() in candidate_low]
    missing = [s for s in required_skills if s.lower() not in candidate_low]

    if required_skills:
        ratio = len(matched) / len(required_skills)
        score = int(55 + (ratio * 40))
    else:
        score = 68

    if any(city in job.location.lower() for city in ("ahmedabad", "gandhinagar")):
        score = min(99, score + 5)

    exp_label = job.experience_req or "Working Professional (Full Stack Experience)"
    return {
        "match_score": min(99, max(45, score)),
        "matched_skills": matched or ["Full Stack Web Development"],
        "missing_skills": missing,
        "required_skills": required_skills or ["Full Stack Web Development"],
        "training_notes": "Matches active Full Stack experience (Decent Infoways, Moltech Pvt. Ltd., TechMicra).",
        "experience_eligibility": exp_label,
    }


def generate_application_draft(
    job: JobListing,
    profile: Dict[str, Any],
    match_info: Dict[str, Any],
) -> Tuple[str, str]:
    """
    Generates a tailored, company-specific application email (subject, body).
    Strictly preserves honest facts from the parsed resume and separates Track 1 vs Track 2.
    """
    full_name = profile.get("full_name") or config.CANDIDATE_NAME
    phone = profile.get("phone") or config.CANDIDATE_PHONE
    email = profile.get("email") or config.CANDIDATE_EMAIL
    current_company = profile.get("current_company") or "Decent Infoways"
    matched_skills = match_info.get("matched_skills", [])

    if job.track == "ai_ml":
        subject = f"Application for {job.title} (AI/ML Entry-Level / Internship) — {full_name}"
        skills_to_learn = match_info.get("missing_skills", [])
        learn_line = (
            f" I am particularly eager to build hands-on experience in {', '.join(skills_to_learn[:4])}."
            if skills_to_learn
            else ""
        )
        body = (
            f"Dear Hiring Manager,\n\n"
            f"I am {full_name}, a Full Stack Developer with a Bachelor's degree background in Computer Science "
            f"and Information Technology and professional software development experience.\n\n"
            f"I have hands-on experience with Python, React, backend development, and relational databases. "
            f"I am interested in transitioning into Artificial Intelligence and Machine Learning and developing "
            f"practical expertise in this field.{learn_line}\n\n"
            f"I am actively looking for an AI/ML internship, fresher, or entry-level opportunity such as the "
            f"{job.title} role at {job.company}, where I can contribute my existing Python and software "
            f"development skills while learning and working on real-world AI/ML projects.\n\n"
            f"I would appreciate the opportunity to discuss any suitable openings at {job.company}.\n\n"
            f"Best regards,\n"
            f"{full_name}\n"
            f"{phone}\n"
            f"{email}"
        )
        return subject, body

    # Track 1: Full Stack / Software Development (Professional)
    subject = f"Application for {job.title} — {full_name}"
    skill_str = ", ".join(matched_skills[:6]) if matched_skills else "React.js, Python, Django, C#/.NET, Laravel, PHP, and SQL"

    # Pull verified project names without inventing anything
    project_names = [p.get("name", "") for p in profile.get("projects", []) if p.get("name")]
    proj_sentence = ""
    if project_names:
        proj_sentence = (
            f" My hands-on project work includes building and deploying live applications such as "
            f"{', '.join(project_names[:3])}."
        )

    body = (
        f"Dear Hiring Manager,\n\n"
        f"I am writing to express my interest in the {job.title} position at {job.company}.\n\n"
        f"I am currently working as a Full Stack Developer at {current_company}, and previously gained "
        f"professional full-stack experience at Moltech Pvt. Ltd. (C#, .NET, React, SQL) and as a Python "
        f"Django Intern at TechMicra IT Solution. Across these roles, I have built and deployed production "
        f"web applications, REST APIs, MVC backends, and database schemas using {skill_str}.{proj_sentence}\n\n"
        f"I would welcome the opportunity to contribute to {job.company}'s engineering team and discuss "
        f"how my full-stack background aligns with your requirements.\n\n"
        f"Best regards,\n"
        f"{full_name}\n"
        f"{phone}\n"
        f"{email}"
    )
    return subject, body


def _fmt_ist(ts: Any) -> str:
    """Formats a UNIX timestamp into readable IST date/time."""
    try:
        val = float(ts)
        if val <= 0:
            return "Just now"
        tz = pytz.timezone(config.TIMEZONE)
        return datetime.datetime.fromtimestamp(val, tz).strftime("%Y-%m-%d %H:%M IST")
    except Exception:
        return "N/A"


def format_telegram_job_alert(job_record: Dict[str, Any]) -> str:
    """Formats a concise Telegram job notification including lifecycle, freshness & RED priority alerts."""
    track = job_record.get("track", "full_stack")
    track_tag = "Category B — AI / ML (Entry-Level / Intern)" if track == "ai_ml" else "Category A — Full Stack / Software Dev"
    req_list = job_record.get("required_skills") or job_record.get("matched_skills") or []
    skills_bullets = "\n".join(f"• {html.escape(s)}" for s in req_list[:6]) or "• Software Development"
    posted = (job_record.get("first_posted_at") or job_record.get("posted_date") or "").strip() or "Not specified"
    discovered = _fmt_ist(job_record.get("first_discovered_at") or job_record.get("discovered_at"))
    verified = _fmt_ist(job_record.get("last_verified_at"))
    deadline = (job_record.get("application_deadline") or "").strip()
    v_status = job_record.get("vacancy_status", "OPEN")
    deadline_line = f"<b>Deadline:</b> {html.escape(deadline)}\n" if deadline else ""
    apply_url = html.escape(job_record.get("apply_url", ""))
    priority = evaluate_priority_highlight(job_record)

    priority_banner = ""
    header_icon = "🚀"
    if priority["is_red_priority"]:
        header_icon = "🔴"
        priority_banner = (
            f"🟥🟥🟥 <b>RED PRIORITY: {html.escape(priority['reason'])}</b> 🟥🟥🟥\n"
        )

    extra_ai = ""
    if track == "ai_ml" and job_record.get("training_notes"):
        extra_ai = f"<b>AI/ML Note:</b> {html.escape(job_record.get('training_notes', ''))}\n"

    return (
        f"{priority_banner}"
        f"{header_icon} <b>NEW JOB FOUND!</b>\n"
        f"<i>{track_tag}</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>Company:</b> {html.escape(job_record.get('company', ''))}\n"
        f"<b>Position:</b> {html.escape(job_record.get('title', ''))}\n"
        f"<b>Location:</b> {html.escape(job_record.get('location', ''))}\n"
        f"<b>Work Mode:</b> {html.escape(job_record.get('work_mode', ''))}\n"
        f"<b>Salary:</b> {html.escape(job_record.get('salary') or 'Not disclosed')}\n"
        f"<b>Experience:</b> {html.escape(job_record.get('experience_eligibility') or job_record.get('experience_req') or 'See posting')}\n"
        f"<b>Resume Match:</b> <b>{job_record.get('match_score', 0)}%</b>\n"
        f"<b>Vacancy Status:</b> ✅ <b>{html.escape(v_status)}</b>\n\n"
        f"<b>Required Skills:</b>\n{skills_bullets}\n\n"
        f"{extra_ai}"
        f"<b>Source:</b> {html.escape(job_record.get('source', ''))}\n"
        f"<b>Posted:</b> {html.escape(posted)}\n"
        f"<b>First Discovered:</b> {html.escape(discovered)}\n"
        f"<b>Last Verified:</b> {html.escape(verified)}\n"
        f"{deadline_line}"
        f"<b>Application Link:</b> {apply_url}"
    )


def format_telegram_status_update(job_record: Dict[str, Any], previous_status: str, current_status: str) -> str:
    """Formats Telegram notification when a previously sent vacancy closes/fills/expires."""
    verified_str = _fmt_ist(job_record.get("last_verified_at"))
    evidence = (job_record.get("closure_evidence") or "").strip()
    evidence_line = f"\n<b>Evidence:</b> <i>{html.escape(evidence)}</i>" if evidence else ""
    return (
        f"⚠️ <b>VACANCY STATUS UPDATE</b>\n\n"
        f"<b>Company:</b> {html.escape(job_record.get('company', ''))}\n"
        f"<b>Position:</b> {html.escape(job_record.get('title', ''))}\n"
        f"<b>Previous Status:</b> {html.escape(previous_status)}\n"
        f"<b>Current Status:</b> <b>{html.escape(current_status)}</b>\n"
        f"<b>Last Verified:</b> {html.escape(verified_str)}\n\n"
        f"This opportunity is no longer accepting applications.{evidence_line}"
    )


def format_telegram_reopened_alert(job_record: Dict[str, Any]) -> str:
    """Formats Telegram notification when a previously closed vacancy reopens."""
    verified_str = _fmt_ist(job_record.get("last_verified_at"))
    return (
        f"🔄 <b>VACANCY REOPENED &amp; VERIFIED OPEN!</b>\n\n"
        f"<b>Company:</b> {html.escape(job_record.get('company', ''))}\n"
        f"<b>Position:</b> {html.escape(job_record.get('title', ''))}\n"
        f"<b>Location:</b> {html.escape(job_record.get('location', ''))} ({html.escape(job_record.get('work_mode', ''))})\n"
        f"<b>Resume Match:</b> <b>{job_record.get('match_score', 0)}%</b>\n"
        f"<b>Last Verified:</b> {html.escape(verified_str)}\n"
        f"<b>Application Link:</b> {html.escape(job_record.get('apply_url', ''))}"
    )


def format_telegram_job_detail(job_record: Dict[str, Any]) -> str:
    """Formats complete job description, lifecycle audit, and full personalized email draft in private Telegram."""
    track = job_record.get("track", "full_stack")
    track_label = "Category B — AI / ML (Entry-Level / Internship)" if track == "ai_ml" else "Category A — Full Stack / Software Dev"
    matched = ", ".join(job_record.get("matched_skills", [])) or "N/A"
    missing = ", ".join(job_record.get("missing_skills", [])) or "None identified"
    posted = (job_record.get("first_posted_at") or job_record.get("posted_date") or "").strip() or "Not specified"
    discovered = _fmt_ist(job_record.get("first_discovered_at") or job_record.get("discovered_at"))
    verified = _fmt_ist(job_record.get("last_verified_at"))
    deadline = (job_record.get("application_deadline") or "").strip() or "Not specified"
    v_status = job_record.get("vacancy_status", "UNKNOWN")
    evidence = (job_record.get("closure_evidence") or "").strip() or "N/A"
    merged_sources = ", ".join(job_record.get("merged_sources") or []) or job_record.get("source", "")
    desc = (job_record.get("description") or "No extended description extracted from source.").strip()
    if len(desc) > 900:
        desc = desc[:897] + "..."
    priority = evaluate_priority_highlight(job_record)
    priority_line = (
        f"🟥 <b>Priority Highlight:</b> 🔴 <b>{html.escape(priority['reason'])}</b>\n"
        if priority["is_red_priority"]
        else ""
    )

    return (
        f"📋 <b>JOB DETAILS &amp; FULL DRAFT (#{job_record.get('id', '')})</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"{priority_line}"
        f"🏷️ <b>Track:</b> {track_label}\n"
        f"🏢 <b>Company:</b> {html.escape(job_record.get('company', ''))}\n"
        f"💼 <b>Position:</b> {html.escape(job_record.get('title', ''))}\n"
        f"📍 <b>Location:</b> {html.escape(job_record.get('location', ''))} ({html.escape(job_record.get('work_mode', ''))})\n"
        f"💰 <b>Salary / Stipend:</b> {html.escape(job_record.get('salary', 'Not disclosed'))}\n"
        f"🪪 <b>Eligibility:</b> {html.escape(job_record.get('experience_req', 'Not specified'))}\n"
        f"📊 <b>Resume Match:</b> <b>{job_record.get('match_score', 0)}%</b>\n"
        f"📌 <b>Vacancy Status:</b> <b>{html.escape(v_status)}</b>\n"
        f"🔎 <b>Verification Evidence:</b> {html.escape(evidence)}\n"
        f"📅 <b>Posted:</b> {html.escape(posted)} | <b>Deadline:</b> {html.escape(deadline)}\n"
        f"🕒 <b>Discovered:</b> {html.escape(discovered)} | <b>Verified:</b> {html.escape(verified)}\n"
        f"🌐 <b>Sources:</b> {html.escape(merged_sources)}\n"
        f"✅ <b>Matched Skills:</b> {html.escape(matched)}\n"
        f"📚 <b>Additional / Required Skills:</b> {html.escape(missing)}\n"
        f"🎓 <b>Notes:</b> {html.escape(job_record.get('training_notes', ''))}\n"
        f"🔗 <b>Apply Link:</b> {html.escape(job_record.get('apply_url', ''))}\n\n"
        f"📝 <b>Description Summary:</b>\n<i>{html.escape(desc)}</i>\n\n"
        f"✉️ <b>FULL APPLICATION EMAIL DRAFT:</b>\n"
        f"<b>Subject:</b> <code>{html.escape(job_record.get('draft_subject', ''))}</code>\n"
        f"<pre>{html.escape(job_record.get('draft_body', ''))}</pre>"
    )
