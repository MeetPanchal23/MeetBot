"""
MeetBot Personal Job Hunter — Resume Parser & Secure Persistent Profile Manager
===============================================================================
Parses PDF and DOCX resumes, extracts structured candidate information without
inventing dates, projects, or experience durations, and stores the original
resume securely in persistent private storage.
"""

import re
import hashlib
import logging
import shutil
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from pypdf import PdfReader
from docx import Document

import config
import chat_cleaner

logger = logging.getLogger("ResumeManager")

ALLOWED_EXTENSIONS = {".pdf", ".docx"}

# Canonical skill buckets for accurate matching against job descriptions
FRONTEND_SKILLS = [
    "React.js", "React", "Next.js", "JavaScript", "HTML", "CSS",
    "Bootstrap", "Vite", "TypeScript", "Tailwind CSS"
]
BACKEND_SKILLS = [
    "Python", "Django", "C#", ".NET", "ASP.NET Core", "Dapper",
    "Laravel", "PHP", "Node.js", "Express.js", "REST API", "MVC"
]
DATABASE_SKILLS = [
    "SQL Server", "MySQL", "SQLite", "SQL", "Django ORM", "MongoDB", "PostgreSQL"
]
OTHER_TECH_SKILLS = [
    "Git", "GitHub", "JWT", "AES-256", "Problem Solving", "Communication"
]


def _sanitize_filename(filename: str) -> str:
    base = Path(filename).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", base)
    return cleaned or "resume.pdf"


def extract_text_from_pdf(file_path: Path) -> str:
    """Extracts plain text from a PDF resume using pypdf."""
    reader = PdfReader(str(file_path))
    pages_text = []
    for page in reader.pages:
        txt = page.extract_text() or ""
        if txt.strip():
            pages_text.append(txt)
    return "\n".join(pages_text)


def extract_text_from_docx(file_path: Path) -> str:
    """Extracts plain text from a DOCX resume including paragraphs and tables."""
    doc = Document(str(file_path))
    chunks: List[str] = []
    for para in doc.paragraphs:
        t = para.text.strip()
        if t:
            chunks.append(t)
    for table in doc.tables:
        for row in table.rows:
            row_vals = [cell.text.strip() for cell in row.cells if cell.text.strip()]
            if row_vals:
                chunks.append(" | ".join(row_vals))
    return "\n".join(chunks)


def extract_text_from_resume(file_path: Path) -> str:
    """Dispatches PDF or DOCX text extraction based on file suffix."""
    ext = file_path.suffix.lower()
    if ext == ".pdf":
        return extract_text_from_pdf(file_path)
    if ext == ".docx":
        return extract_text_from_docx(file_path)
    raise ValueError(f"Unsupported resume format: {ext}. Please upload PDF or DOCX.")


def _extract_contact_info(raw_text: str) -> Tuple[str, str, str]:
    """Extracts email, phone, and location directly from resume text."""
    email_match = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw_text)
    email = email_match.group(0) if email_match else config.CANDIDATE_EMAIL

    phone_match = re.search(r"(?:\+?91[\s-]*)?[6-9]\d{9}", raw_text)
    if phone_match:
        digits = re.sub(r"\D", "", phone_match.group(0))
        if len(digits) >= 10:
            phone = f"+91 {digits[-10:]}"
        else:
            phone = config.CANDIDATE_PHONE
    else:
        phone = config.CANDIDATE_PHONE

    loc_match = re.search(r"Location\s*:\s*([^\n|]+)", raw_text, re.IGNORECASE)
    location = loc_match.group(1).strip() if loc_match else "Ahmedabad"
    return email, phone, location


def _split_sections(raw_text: str) -> Dict[str, List[str]]:
    """Splits resume text into logical sections based on uppercase headings."""
    section_headers = {
        "SUMMARY": "summary",
        "EXPERIENCE": "experience",
        "WORK EXPERIENCE": "experience",
        "EDUCATION": "education",
        "TECHNICAL SKILLS": "skills",
        "SKILLS": "skills",
        "PROJECTS": "projects",
        "CERTIFICATE": "certificates",
        "CERTIFICATES": "certificates",
        "CERTIFICATIONS": "certificates",
    }
    sections: Dict[str, List[str]] = {"header": []}
    current_key = "header"

    for line in raw_text.splitlines():
        clean = line.strip()
        if not clean:
            continue
        upper = clean.rstrip(":").upper()
        if upper in section_headers:
            current_key = section_headers[upper]
            sections.setdefault(current_key, [])
        else:
            sections.setdefault(current_key, []).append(clean)

    return sections


def _extract_skills_from_text(raw_text: str) -> Dict[str, List[str]]:
    """Extracts verified skills present in the resume text without inventing unseen skills."""
    # Separate PDF table label suffixes like Express.jsTools/Frameworks without breaking MySQL/PostgreSQL
    cleaned_raw = re.sub(r"(?i)(Languages|Tools/Frameworks|Databases|Other Skills)", r" \1 ", raw_text)
    text_lower = cleaned_raw.lower()

    def _find_matching(candidates: List[str]) -> List[str]:
        found = []
        for skill in candidates:
            s_low = skill.lower()
            if s_low in ("c#", ".net", "rest api"):
                matched = (s_low in text_lower) or (s_low == "rest api" and ("rest api" in text_lower or "restful" in text_lower))
            elif s_low == "sql":
                matched = bool(re.search(r"\bsql\b", text_lower))
            else:
                matched = bool(re.search(rf"(?<![a-z0-9]){re.escape(s_low)}(?![a-z0-9])", text_lower))
            if matched and skill not in found:
                found.append(skill)
        return found

    frontend = _find_matching(FRONTEND_SKILLS)
    backend = _find_matching(BACKEND_SKILLS)
    databases = _find_matching(DATABASE_SKILLS)
    other = _find_matching(OTHER_TECH_SKILLS)

    # Normalize React / React.js display consistency
    all_skills = []
    for bucket in (frontend, backend, databases, other):
        for s in bucket:
            if s not in all_skills:
                all_skills.append(s)

    return {
        "frontend": frontend,
        "backend": backend,
        "databases": databases,
        "other": other,
        "all": all_skills,
    }


def _parse_experience_blocks(exp_lines: List[str], edu_lines: List[str]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Parses experience and education blocks directly from extracted lines.
    Handles PDF column layouts where an experience entry may appear adjacent to education.
    """
    month_pat = r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    date_pattern = re.compile(
        rf"((?:{month_pat}\s*)?\d{{4}}\s*[-–]\s*(?:Present|(?:{month_pat}\s*)?\d{{4}}))",
        re.IGNORECASE
    )
    single_date_pattern = re.compile(rf"({month_pat}\s*[-–]\s*\d{{4}})", re.IGNORECASE)

    combined_exp = list(exp_lines)
    clean_edu: List[str] = []

    # In multi-column PDFs, an experience block (e.g. Decent Infoways) can follow Education lines
    in_trailing_exp = False
    for line in edu_lines:
        if any(marker in line for marker in ("Full Stack Developer", "Decent Infoways", "PHP, Laravel, MySQL")):
            in_trailing_exp = True
        if in_trailing_exp:
            combined_exp.append(line)
        else:
            clean_edu.append(line)

    experiences: List[Dict[str, Any]] = []
    current_exp: Optional[Dict[str, Any]] = None

    for line in combined_exp:
        dm = date_pattern.search(line)
        if dm and not line.startswith("•"):
            if current_exp:
                experiences.append(current_exp)
            duration = dm.group(1).strip()
            role = line[:dm.start()].strip(" |-–")
            current_exp = {
                "role": role or "Software Developer",
                "company": "",
                "duration": duration,
                "highlights": []
            }
        elif current_exp is not None:
            if not current_exp["company"] and not line.startswith("•"):
                current_exp["company"] = line
            else:
                current_exp["highlights"].append(line.lstrip("• ").strip())

    if current_exp:
        experiences.append(current_exp)

    education: List[Dict[str, Any]] = []
    current_edu: Optional[Dict[str, Any]] = None
    for line in clean_edu:
        dm = date_pattern.search(line) or single_date_pattern.search(line)
        if dm:
            if current_edu:
                education.append(current_edu)
            duration = dm.group(1).strip()
            before = line[:dm.start()].strip(" |-–")
            after = line[dm.end():].strip(" |-–")
            degree = before or after
            current_edu = {
                "degree": degree,
                "institution": "",
                "duration": duration,
                "details": []
            }
        elif current_edu is not None:
            if not current_edu["institution"]:
                current_edu["institution"] = line
            else:
                current_edu["details"].append(line)

    if current_edu:
        education.append(current_edu)

    return experiences, education


def _parse_projects(project_lines: List[str]) -> List[Dict[str, str]]:
    """Extracts project entries directly from the Projects section."""
    projects: List[Dict[str, str]] = []
    # Heuristic: lines with known tech stack patterns belong to the previous project title
    tech_indicators = ("PHP", "Laravel", "MySQL", "React", "ASP.NET", "Django", "Python", "JavaScript", "Vite", "HTML", "SQLite", "SQL Server")

    current: Optional[Dict[str, str]] = None
    for line in project_lines:
        if any(ind in line for ind in tech_indicators) and "," in line and current and not current["tech_stack"]:
            current["tech_stack"] = line
        elif current and current["tech_stack"] and not current["description"]:
            current["description"] = line
        else:
            if current:
                projects.append(current)
            parts = line.split()
            url = parts[-1] if parts and "." in parts[-1] and " " not in parts[-1] and not parts[-1].endswith(".") else ""
            title = line[:-len(url)].strip() if url else line
            current = {"name": title, "url": url, "tech_stack": "", "description": ""}

    if current:
        projects.append(current)
    return projects


def parse_resume_text(raw_text: str, source_filename: str = "") -> Dict[str, Any]:
    """
    Parses extracted PDF/DOCX text into a structured candidate profile.
    Never invents dates, project details, qualifications, or experience duration.
    """
    sections = _split_sections(raw_text)
    email, phone, location = _extract_contact_info(raw_text)

    # Candidate name from first non-empty header line (before Location/Email)
    full_name = config.CANDIDATE_NAME
    header_lines = sections.get("header", [])
    if header_lines:
        first_line = header_lines[0]
        if "Location:" in first_line:
            candidate_part = first_line.split("Location:")[0].strip()
            if candidate_part:
                full_name = candidate_part.title() if candidate_part.isupper() else candidate_part
        elif len(first_line) <= 50 and "@" not in first_line:
            full_name = first_line.title() if first_line.isupper() else first_line

    summary = " ".join(sections.get("summary", []))
    experiences, education = _parse_experience_blocks(
        sections.get("experience", []),
        sections.get("education", [])
    )
    skills = _extract_skills_from_text(raw_text)
    projects = _parse_projects(sections.get("projects", []))
    certificates = sections.get("certificates", [])

    # Determine current company/role from active ("Present") experience entry
    current_company = ""
    current_role = ""
    for exp in experiences:
        if "present" in exp.get("duration", "").lower():
            current_company = exp.get("company", "")
            current_role = exp.get("role", "")
            break
    if not current_company and experiences:
        current_company = experiences[-1].get("company", "")
        current_role = experiences[-1].get("role", "")

    return {
        "full_name": full_name,
        "email": email,
        "phone": phone,
        "location": location,
        "summary": summary,
        "current_company": current_company,
        "current_role": current_role,
        "experiences": experiences,
        "education": education,
        "skills": skills,
        "projects": projects,
        "certificates": certificates,
        "source_filename": source_filename,
        "raw_text_length": len(raw_text),
    }


def _ensure_storage_dir() -> Path:
    storage_dir = config.RESUME_STORAGE_DIR
    storage_dir.mkdir(parents=True, exist_ok=True)
    return storage_dir


def store_resume_bytes(file_bytes: bytes, original_filename: str) -> Tuple[Path, str]:
    """Saves resume bytes securely to persistent private storage and returns (path, sha256_hash)."""
    storage_dir = _ensure_storage_dir()
    safe_name = _sanitize_filename(original_filename)
    file_hash = hashlib.sha256(file_bytes).hexdigest()
    target_name = f"{file_hash[:12]}_{safe_name}"
    target_path = storage_dir / target_name
    target_path.write_bytes(file_bytes)
    return target_path, file_hash


def ingest_resume_file(file_path: Path, original_filename: Optional[str] = None) -> Dict[str, Any]:
    """Reads, stores securely, parses, and persists a PDF/DOCX resume into SQLite."""
    if not file_path.exists():
        raise FileNotFoundError(f"Resume file not found: {file_path}")
    ext = file_path.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported resume format '{ext}'. Only PDF and DOCX are supported.")

    file_bytes = file_path.read_bytes()
    orig_name = original_filename or file_path.name
    stored_path, file_hash = store_resume_bytes(file_bytes, orig_name)
    raw_text = extract_text_from_resume(stored_path)
    parsed = parse_resume_text(raw_text, source_filename=orig_name)

    chat_cleaner.init_db()
    profile_id = chat_cleaner.save_candidate_profile(
        full_name=parsed["full_name"],
        email=parsed["email"],
        phone=parsed["phone"],
        location=parsed["location"],
        current_company=parsed["current_company"],
        current_role=parsed["current_role"],
        resume_filename=orig_name,
        resume_path=str(stored_path),
        resume_hash=file_hash,
        parsed_profile=parsed,
    )
    parsed["profile_id"] = profile_id
    parsed["stored_path"] = str(stored_path)
    parsed["resume_hash"] = file_hash
    logger.info(f"Ingested resume '{orig_name}' (profile_id={profile_id}, skills={len(parsed['skills']['all'])})")
    return parsed


def ingest_resume_bytes(file_bytes: bytes, original_filename: str) -> Dict[str, Any]:
    """Stores uploaded resume bytes securely, parses them, and updates active candidate profile."""
    ext = Path(original_filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise ValueError(f"Unsupported file type '{ext}'. Please send a PDF or DOCX resume.")

    stored_path, file_hash = store_resume_bytes(file_bytes, original_filename)
    raw_text = extract_text_from_resume(stored_path)
    parsed = parse_resume_text(raw_text, source_filename=original_filename)

    chat_cleaner.init_db()
    profile_id = chat_cleaner.save_candidate_profile(
        full_name=parsed["full_name"],
        email=parsed["email"],
        phone=parsed["phone"],
        location=parsed["location"],
        current_company=parsed["current_company"],
        current_role=parsed["current_role"],
        resume_filename=original_filename,
        resume_path=str(stored_path),
        resume_hash=file_hash,
        parsed_profile=parsed,
    )
    parsed["profile_id"] = profile_id
    parsed["stored_path"] = str(stored_path)
    parsed["resume_hash"] = file_hash
    logger.info(f"Updated active resume from upload '{original_filename}' (profile_id={profile_id})")
    return parsed


def ensure_default_resume_loaded() -> Optional[Dict[str, Any]]:
    """
    Ensures the active candidate profile is loaded in SQLite.
    If no active profile exists (or assets/Meet_Resume.pdf changed), ingests assets/Meet_Resume.pdf.
    """
    chat_cleaner.init_db()
    active = chat_cleaner.get_active_candidate_profile()
    asset_path = config.DEFAULT_RESUME_ASSET

    if active and active.get("parsed"):
        # If the asset file matches or user already uploaded a newer resume, keep active
        if active.get("resume_filename") != asset_path.name:
            return active["parsed"]
        if asset_path.exists():
            asset_hash = hashlib.sha256(asset_path.read_bytes()).hexdigest()
            if active.get("resume_hash") == asset_hash and Path(active.get("resume_path", "")).exists():
                return active["parsed"]

    if asset_path.exists():
        return ingest_resume_file(asset_path, original_filename=asset_path.name)

    return active["parsed"] if active else None


def get_candidate_profile() -> Dict[str, Any]:
    """Returns the current structured candidate profile, loading default asset if needed."""
    profile = ensure_default_resume_loaded()
    if profile:
        return profile
    # Minimal fallback if no resume file exists at all
    return {
        "full_name": config.CANDIDATE_NAME,
        "email": config.CANDIDATE_EMAIL,
        "phone": config.CANDIDATE_PHONE,
        "location": "Ahmedabad",
        "summary": "",
        "current_company": "Decent Infoways",
        "current_role": "Full Stack Developer",
        "experiences": [],
        "education": [],
        "skills": {"frontend": [], "backend": [], "databases": [], "other": [], "all": []},
        "projects": [],
        "certificates": [],
        "source_filename": "",
    }


def format_profile_telegram_summary(profile: Dict[str, Any]) -> str:
    """Formats a private Telegram summary of Meet's parsed resume (never exposes file paths publicly)."""
    skills = profile.get("skills", {})
    exp_lines = []
    for exp in profile.get("experiences", []):
        exp_lines.append(f"• <b>{exp.get('role')}</b> — {exp.get('company')} (<i>{exp.get('duration')}</i>)")
    edu_lines = []
    for edu in profile.get("education", []):
        edu_lines.append(f"• <b>{edu.get('degree')}</b> — {edu.get('institution')} (<i>{edu.get('duration')}</i>)")

    exp_block = "\n".join(exp_lines) if exp_lines else "• Extracted from uploaded resume"
    edu_block = "\n".join(edu_lines) if edu_lines else "• See uploaded resume"

    return (
        f"📄 <b>MEETBOT CANDIDATE PROFILE (PRIVATE)</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>Name:</b> {profile.get('full_name')}\n"
        f"📧 <b>Resume Contact:</b> {profile.get('email')}\n"
        f"📱 <b>Phone:</b> {profile.get('phone')}\n"
        f"📍 <b>Base Location:</b> {profile.get('location')}\n"
        f"🏢 <b>Current Role:</b> {profile.get('current_role')} @ {profile.get('current_company')}\n"
        f"🗂️ <b>Active Resume:</b> <code>{profile.get('source_filename')}</code> (stored privately)\n\n"
        f"💼 <b>EXPERIENCE (EXTRACTED):</b>\n{exp_block}\n\n"
        f"🎓 <b>EDUCATION (EXTRACTED):</b>\n{edu_block}\n\n"
        f"🛠️ <b>SKILLS:</b>\n"
        f"• <b>Frontend:</b> {', '.join(skills.get('frontend', [])) or 'N/A'}\n"
        f"• <b>Backend:</b> {', '.join(skills.get('backend', [])) or 'N/A'}\n"
        f"• <b>Databases:</b> {', '.join(skills.get('databases', [])) or 'N/A'}\n\n"
        f"📬 <b>Notification Email:</b> <code>{config.NOTIFICATION_EMAIL}</code>\n"
        f"💡 <i>Send any new PDF or DOCX file in this chat anytime to replace your resume.</i>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
