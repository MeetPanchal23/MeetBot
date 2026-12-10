"""
MeetBot Personal Job Hunter — Vacancy Status Verification & Lifecycle Engine
============================================================================
Verifies whether a discovered job vacancy is genuinely OPEN and actively
accepting applications before notifying Meet, and re-verifies previously
discovered vacancies across 20-minute scan cycles.

Supported Vacancy Statuses:
  - OPEN
  - CLOSED
  - EXPIRED
  - APPLICATIONS_PAUSED
  - ON_HOLD
  - FILLED
  - UNKNOWN
  - UNDER_VERIFICATION
"""

import re
import json
import time
import datetime
import logging
from dataclasses import dataclass
from typing import Dict, Any, Optional, Tuple
from urllib.parse import urlparse

import pytz
import requests
from bs4 import BeautifulSoup

import config

logger = logging.getLogger("VacancyVerifier")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

STATUS_OPEN = "OPEN"
STATUS_CLOSED = "CLOSED"
STATUS_EXPIRED = "EXPIRED"
STATUS_PAUSED = "APPLICATIONS_PAUSED"
STATUS_ON_HOLD = "ON_HOLD"
STATUS_FILLED = "FILLED"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_UNDER_VERIFICATION = "UNDER_VERIFICATION"

CLOSED_LIKE_STATUSES = {STATUS_CLOSED, STATUS_EXPIRED, STATUS_FILLED}

FILLED_PHRASES = (
    "position has been filled",
    "role has been filled",
    "vacancy has been filled",
    "this position is filled",
    "vacancy filled",
    "position filled",
)

PAUSED_PHRASES = (
    "applications are paused",
    "hiring is paused",
    "temporarily paused",
    "not accepting applications at this time",
    "applications paused",
)

ON_HOLD_PHRASES = (
    "position is on hold",
    "role is on hold",
    "hiring is on hold",
    "hiring on hold",
    "this job is on hold",
    "vacancy on hold",
)

CLOSED_PHRASES = (
    "no longer accepting applications",
    "applications are closed",
    "application closed",
    "this job is closed",
    "this internship is closed",
    "job has been closed",
    "posting has been removed",
    "this job is no longer available",
    "this posting is no longer available",
    "hiring is closed",
    "hiring closed",
    "vacancy closed",
    "position closed",
    "no longer open for applications",
)

EXPIRED_PHRASES = (
    "this job has expired",
    "this internship has expired",
    "posting has expired",
    "listing has expired",
    "application deadline has passed",
    "last date to apply has passed",
    "deadline expired",
)

RESTRICTED_PHRASES = (
    "verify you are human",
    "enable javascript and cookies",
    "cf-turnstile",
    "sign in to apply",
    "log in to view this job",
)

ACTIVE_APPLY_PHRASES = (
    "apply now",
    "apply for this job",
    "apply for this position",
    "submit application",
    "apply on company",
    "apply directly",
    "easy apply",
    "apply today",
)


@dataclass
class VacancyVerificationResult:
    vacancy_status: str
    is_accepting_applications: bool
    http_status: int
    confidence: float
    evidence: str
    application_deadline: str = ""
    verified_at: float = 0.0


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _parse_deadline_str(raw_deadline: str) -> Optional[datetime.date]:
    """Attempts to parse YYYY-MM-DD or common DD MMM YYYY / DD MMM' YY deadline strings."""
    s = _clean_text(raw_deadline)
    if not s:
        return None
    # ISO prefix
    m_iso = re.match(r"(\d{4}-\d{2}-\d{2})", s)
    if m_iso:
        try:
            return datetime.date.fromisoformat(m_iso.group(1))
        except ValueError:
            pass
    # Internshala style: "15 Dec' 26" or "15 Dec 2026"
    s_norm = s.replace("'", " ").replace(",", " ")
    for fmt in ("%d %b %y", "%d %b %Y", "%d %B %Y", "%b %d %Y", "%B %d %Y"):
        try:
            return datetime.datetime.strptime(_clean_text(s_norm), fmt).date()
        except ValueError:
            continue
    return None


def _extract_deadline_from_soup(soup: BeautifulSoup, page_text: str) -> str:
    """Extracts application deadline from JSON-LD validThrough or visible 'Apply by' text."""
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            raw = script.string or ""
            if "validThrough" not in raw:
                continue
            data = json.loads(raw)
            items = data if isinstance(data, list) else [data]
            for it in items:
                if isinstance(it, dict) and it.get("validThrough"):
                    return str(it["validThrough"])[:25]
        except Exception:
            continue

    m = re.search(
        r"(?:apply\s*by|application\s*deadline|last\s*date\s*to\s*apply)\s*[:\-]?\s*([0-9]{1,2}\s+[A-Za-z]{3,9}(?:'?\s*[0-9]{2,4})|[0-9]{4}-[0-9]{2}-[0-9]{2})",
        page_text,
        re.IGNORECASE,
    )
    if m:
        return _clean_text(m.group(1))
    return ""


def _is_deadline_passed(deadline_str: str) -> Optional[bool]:
    parsed = _parse_deadline_str(deadline_str)
    if not parsed:
        return None
    tz = pytz.timezone(config.TIMEZONE)
    today_ist = datetime.datetime.now(tz).date()
    return parsed < today_ist


def _check_greenhouse_api(url: str) -> Optional[VacancyVerificationResult]:
    """Queries Greenhouse official Boards API when URL is a Greenhouse job link."""
    m = re.search(r"greenhouse\.io/([^/]+)/jobs/(\d+)", url, re.IGNORECASE)
    if not m:
        return None
    board, job_id = m.group(1), m.group(2)
    api_url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
    now = time.time()
    try:
        r = requests.get(api_url, headers=HEADERS, timeout=7)
        if r.status_code == 200:
            data = r.json()
            if data.get("id") and data.get("title"):
                return VacancyVerificationResult(
                    vacancy_status=STATUS_OPEN,
                    is_accepting_applications=True,
                    http_status=200,
                    confidence=0.95,
                    evidence=f"Greenhouse API verified active job #{job_id} ({data.get('title')})",
                    verified_at=now,
                )
        if r.status_code == 404:
            return VacancyVerificationResult(
                vacancy_status=STATUS_CLOSED,
                is_accepting_applications=False,
                http_status=404,
                confidence=0.95,
                evidence=f"Greenhouse API returned 404 for job #{job_id} (vacancy closed/removed)",
                verified_at=now,
            )
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=r.status_code,
            confidence=0.35,
            evidence=f"Greenhouse API returned temporary HTTP {r.status_code}",
            verified_at=now,
        )
    except requests.RequestException as e:
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=0,
            confidence=0.30,
            evidence=f"Greenhouse API temporary network error: {e}",
            verified_at=now,
        )


def _check_lever_api(url: str) -> Optional[VacancyVerificationResult]:
    """Queries Lever official Postings API when URL is a Lever job link."""
    m = re.search(r"lever\.co/(?:v0/postings/)?([^/]+)/([0-9a-fA-F-]{8,})", url, re.IGNORECASE)
    if not m:
        return None
    company, job_id = m.group(1), m.group(2)
    api_url = f"https://api.lever.co/v0/postings/{company}/{job_id}"
    now = time.time()
    try:
        r = requests.get(api_url, headers=HEADERS, timeout=7)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict) and data.get("id") and (data.get("applyUrl") or data.get("hostedUrl")):
                return VacancyVerificationResult(
                    vacancy_status=STATUS_OPEN,
                    is_accepting_applications=True,
                    http_status=200,
                    confidence=0.95,
                    evidence=f"Lever API verified active posting {job_id}",
                    verified_at=now,
                )
        if r.status_code == 404:
            return VacancyVerificationResult(
                vacancy_status=STATUS_CLOSED,
                is_accepting_applications=False,
                http_status=404,
                confidence=0.95,
                evidence=f"Lever API returned 404 for posting {job_id} (vacancy closed/removed)",
                verified_at=now,
            )
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=r.status_code,
            confidence=0.35,
            evidence=f"Lever API returned temporary HTTP {r.status_code}",
            verified_at=now,
        )
    except requests.RequestException as e:
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=0,
            confidence=0.30,
            evidence=f"Lever API temporary network error: {e}",
            verified_at=now,
        )


def _check_smartrecruiters_api(url: str) -> Optional[VacancyVerificationResult]:
    """Queries SmartRecruiters official postings API when URL is a SmartRecruiters job link."""
    m = re.search(r"smartrecruiters\.com/([^/]+)/([0-9]+)", url, re.IGNORECASE)
    if not m:
        return None
    company, job_id = m.group(1), m.group(2)
    api_url = f"https://api.smartrecruiters.com/v1/companies/{company}/postings/{job_id}"
    now = time.time()
    try:
        r = requests.get(api_url, headers=HEADERS, timeout=7)
        if r.status_code == 200:
            data = r.json()
            if isinstance(data, dict) and data.get("id") and data.get("name"):
                return VacancyVerificationResult(
                    vacancy_status=STATUS_OPEN,
                    is_accepting_applications=True,
                    http_status=200,
                    confidence=0.95,
                    evidence=f"SmartRecruiters API verified active posting #{job_id}",
                    verified_at=now,
                )
        if r.status_code == 404:
            return VacancyVerificationResult(
                vacancy_status=STATUS_CLOSED,
                is_accepting_applications=False,
                http_status=404,
                confidence=0.95,
                evidence=f"SmartRecruiters API returned 404 for posting #{job_id}",
                verified_at=now,
            )
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=r.status_code,
            confidence=0.35,
            evidence=f"SmartRecruiters API returned temporary HTTP {r.status_code}",
            verified_at=now,
        )
    except requests.RequestException as e:
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=0,
            confidence=0.30,
            evidence=f"SmartRecruiters API temporary network error: {e}",
            verified_at=now,
        )


def _check_ashby_api(url: str) -> Optional[VacancyVerificationResult]:
    """Queries Ashby public job-board API when URL is an Ashby job link."""
    m = re.search(r"jobs\.ashbyhq\.com/([^/]+)/([0-9a-fA-F-]{8,})", url, re.IGNORECASE)
    if not m:
        return None
    board, job_id = m.group(1), m.group(2)
    api_url = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
    now = time.time()
    try:
        r = requests.get(api_url, headers=HEADERS, timeout=7)
        if r.status_code == 200:
            jobs = r.json().get("jobs", [])
            for item in jobs:
                if str(item.get("id", "")).lower() == job_id.lower() and item.get("isListed") is not False:
                    return VacancyVerificationResult(
                        vacancy_status=STATUS_OPEN,
                        is_accepting_applications=True,
                        http_status=200,
                        confidence=0.95,
                        evidence=f"Ashby API verified active posting {job_id}",
                        verified_at=now,
                    )
            return VacancyVerificationResult(
                vacancy_status=STATUS_CLOSED,
                is_accepting_applications=False,
                http_status=404,
                confidence=0.92,
                evidence=f"Ashby API no longer lists posting {job_id}",
                verified_at=now,
            )
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=r.status_code,
            confidence=0.35,
            evidence=f"Ashby API returned temporary HTTP {r.status_code}",
            verified_at=now,
        )
    except requests.RequestException as e:
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=0,
            confidence=0.30,
            evidence=f"Ashby API temporary network error: {e}",
            verified_at=now,
        )


def _has_active_apply_evidence(soup: BeautifulSoup, page_text_low: str, url: str) -> Tuple[bool, str]:
    """Inspects parsed HTML for genuine active application buttons, forms, or structured job markup."""
    # Internshala active indicator
    if "internshala.com" in url.lower():
        if soup.select_one("#easy_apply_button, #apply_now, .apply_now_btn, button#continue_button"):
            return True, "Internshala active apply button present"
        for el in soup.select("button, a"):
            txt = _clean_text(el.get_text(" ", strip=True)).lower()
            if txt in ("apply now", "apply"):
                return True, "Internshala Apply CTA active"

    # Freshersworld active indicator (ensure not archived)
    if "freshersworld.com" in url.lower():
        if soup.select_one(".archive_job"):
            return False, ""
        if soup.select_one(".apply-btn, .apply_now, a[href*='apply'], button[onclick*='apply']"):
            return True, "Freshersworld active apply control present"

    # Generic HTML <form> or apply button/link
    for el in soup.select("a, button, input[type='submit']"):
        label = _clean_text(el.get_text(" ", strip=True) or el.get("value") or "").lower()
        if any(p in label for p in ACTIVE_APPLY_PHRASES):
            return True, f"Active application control found ('{label[:40]}')"

    for form in soup.find_all("form"):
        form_txt = _clean_text(form.get_text(" ", strip=True)).lower()
        if any(k in form_txt for k in ("resume", "cv", "submit application", "apply")):
            return True, "Active application form detected on page"

    # Schema.org JobPosting structured metadata on working job boards (e.g. Remotive/WWR/Jobicy)
    for script in soup.find_all("script", type="application/ld+json"):
        raw = (script.string or "").lower()
        if "jobposting" in raw and "title" in raw:
            return True, "Structured schema.org JobPosting verified on page"

    return False, ""


def _analyze_html_page(
    html_text: str,
    http_status: int,
    url: str,
    prior_attempts: int = 0,
    existing_deadline: str = "",
) -> VacancyVerificationResult:
    """Evaluates HTML content using strict multi-signal evidence rules."""
    now = time.time()
    soup = BeautifulSoup(html_text or "", "html.parser")
    page_text = _clean_text(soup.get_text(" ", strip=True))
    page_low = page_text.lower()

    deadline_str = _extract_deadline_from_soup(soup, page_text) or existing_deadline

    # 1. Explicit login / CAPTCHA / access restriction -> UNKNOWN
    if any(p in page_low for p in RESTRICTED_PHRASES):
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNKNOWN,
            is_accepting_applications=False,
            http_status=http_status,
            confidence=0.25,
            evidence="Page requires login or CAPTCHA verification; status marked UNKNOWN",
            application_deadline=deadline_str,
            verified_at=now,
        )

    # 2. Explicit closure / filled / paused / on-hold / expired text (even on HTTP 200!)
    for phrase in FILLED_PHRASES:
        if phrase in page_low:
            return VacancyVerificationResult(
                vacancy_status=STATUS_FILLED,
                is_accepting_applications=False,
                http_status=http_status,
                confidence=0.95,
                evidence=f"Explicit filled notice found: '{phrase}'",
                application_deadline=deadline_str,
                verified_at=now,
            )

    for phrase in PAUSED_PHRASES:
        if phrase in page_low:
            return VacancyVerificationResult(
                vacancy_status=STATUS_PAUSED,
                is_accepting_applications=False,
                http_status=http_status,
                confidence=0.90,
                evidence=f"Applications paused notice found: '{phrase}'",
                application_deadline=deadline_str,
                verified_at=now,
            )

    for phrase in ON_HOLD_PHRASES:
        if phrase in page_low:
            return VacancyVerificationResult(
                vacancy_status=STATUS_ON_HOLD,
                is_accepting_applications=False,
                http_status=http_status,
                confidence=0.90,
                evidence=f"Role on hold notice found: '{phrase}'",
                application_deadline=deadline_str,
                verified_at=now,
            )

    for phrase in CLOSED_PHRASES:
        if phrase in page_low:
            return VacancyVerificationResult(
                vacancy_status=STATUS_CLOSED,
                is_accepting_applications=False,
                http_status=http_status,
                confidence=0.95,
                evidence=f"Explicit closure evidence found: '{phrase}'",
                application_deadline=deadline_str,
                verified_at=now,
            )

    for phrase in EXPIRED_PHRASES:
        if phrase in page_low:
            return VacancyVerificationResult(
                vacancy_status=STATUS_EXPIRED,
                is_accepting_applications=False,
                http_status=http_status,
                confidence=0.92,
                evidence=f"Explicit expiry notice found: '{phrase}'",
                application_deadline=deadline_str,
                verified_at=now,
            )

    # 3. Check 404/410 only after confirming with multiple attempts or removal text
    if http_status in (404, 410):
        if prior_attempts >= 1:
            return VacancyVerificationResult(
                vacancy_status=STATUS_CLOSED,
                is_accepting_applications=False,
                http_status=http_status,
                confidence=0.88,
                evidence=f"Confirmed HTTP {http_status} across {prior_attempts + 1} verification attempts",
                application_deadline=deadline_str,
                verified_at=now,
            )
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNDER_VERIFICATION,
            is_accepting_applications=False,
            http_status=http_status,
            confidence=0.40,
            evidence=f"Single HTTP {http_status} observed; awaiting repeat verification before marking CLOSED",
            application_deadline=deadline_str,
            verified_at=now,
        )

    # 4. Check active apply evidence & published deadline
    has_active, active_reason = _has_active_apply_evidence(soup, page_low, url)
    deadline_passed = _is_deadline_passed(deadline_str)

    if deadline_passed is True:
        if has_active:
            # Official page still actively accepts submissions despite date string -> confirm OPEN with note
            return VacancyVerificationResult(
                vacancy_status=STATUS_OPEN,
                is_accepting_applications=True,
                http_status=http_status,
                confidence=0.78,
                evidence=f"Deadline ({deadline_str}) passed, but official page still shows active apply form ({active_reason})",
                application_deadline=deadline_str,
                verified_at=now,
            )
        return VacancyVerificationResult(
            vacancy_status=STATUS_EXPIRED,
            is_accepting_applications=False,
            http_status=http_status,
            confidence=0.88,
            evidence=f"Application deadline ({deadline_str}) has passed and no active submission form was found",
            application_deadline=deadline_str,
            verified_at=now,
        )

    if has_active:
        return VacancyVerificationResult(
            vacancy_status=STATUS_OPEN,
            is_accepting_applications=True,
            http_status=http_status,
            confidence=0.85,
            evidence=active_reason,
            application_deadline=deadline_str,
            verified_at=now,
        )

    # 5. HTTP 200 without apply button/form AND without closure notice -> NOT proven OPEN!
    return VacancyVerificationResult(
        vacancy_status=STATUS_UNDER_VERIFICATION if prior_attempts < 2 else STATUS_UNKNOWN,
        is_accepting_applications=False,
        http_status=http_status,
        confidence=0.35,
        evidence="HTTP 200 returned without verifiable active apply form or explicit closure notice",
        application_deadline=deadline_str,
        verified_at=now,
    )


def verify_vacancy_status(job_info: Dict[str, Any]) -> VacancyVerificationResult:
    """
    Verifies whether a job vacancy is genuinely OPEN and accepting applications.
    Accepts either a serialized job dict (from DB) or a dict built from JobListing.
    Checks official ATS APIs (Greenhouse/Lever) and posting/application HTML pages.
    """
    apply_url = (job_info.get("official_application_url") or job_info.get("apply_url") or "").strip()
    orig_url = (job_info.get("original_job_url") or job_info.get("original_url") or apply_url).strip()
    prior_attempts = int(job_info.get("verification_attempts") or 0)
    existing_deadline = (job_info.get("application_deadline") or "").strip()
    now = time.time()

    urls_to_check = []
    for u in (apply_url, orig_url):
        if u and u.startswith(("http://", "https://")) and u not in urls_to_check:
            urls_to_check.append(u)

    if not urls_to_check:
        return VacancyVerificationResult(
            vacancy_status=STATUS_UNKNOWN,
            is_accepting_applications=False,
            http_status=0,
            confidence=0.1,
            evidence="No valid HTTP(S) application URL available",
            application_deadline=existing_deadline,
            verified_at=now,
        )

    # 1. Official ATS API verification first (Greenhouse / Lever / SmartRecruiters / Ashby)
    for u in urls_to_check:
        gh_res = _check_greenhouse_api(u)
        if gh_res:
            return gh_res
        lv_res = _check_lever_api(u)
        if lv_res:
            return lv_res
        sr_res = _check_smartrecruiters_api(u)
        if sr_res:
            return sr_res
        ab_res = _check_ashby_api(u)
        if ab_res:
            return ab_res

    # 2. Fetch and inspect posting / application HTML page(s)
    last_result: Optional[VacancyVerificationResult] = None
    for u in urls_to_check:
        try:
            r = requests.get(u, headers=HEADERS, timeout=8, allow_redirects=True)
            if r.status_code in (401, 403):
                last_result = VacancyVerificationResult(
                    vacancy_status=STATUS_UNKNOWN,
                    is_accepting_applications=False,
                    http_status=r.status_code,
                    confidence=0.25,
                    evidence=f"Access restricted (HTTP {r.status_code}) on {urlparse(u).netloc}; marked UNKNOWN",
                    application_deadline=existing_deadline,
                    verified_at=now,
                )
                continue

            if r.status_code in (429, 500, 502, 503, 504):
                last_result = VacancyVerificationResult(
                    vacancy_status=STATUS_UNDER_VERIFICATION if prior_attempts < 2 else STATUS_UNKNOWN,
                    is_accepting_applications=False,
                    http_status=r.status_code,
                    confidence=0.30,
                    evidence=f"Temporary HTTP {r.status_code} on {urlparse(u).netloc}; will retry",
                    application_deadline=existing_deadline,
                    verified_at=now,
                )
                continue

            res = _analyze_html_page(
                r.text,
                http_status=r.status_code,
                url=r.url or u,
                prior_attempts=prior_attempts,
                existing_deadline=existing_deadline,
            )
            # Definitive closure / open result returns immediately
            if res.vacancy_status in (STATUS_OPEN, STATUS_CLOSED, STATUS_FILLED, STATUS_PAUSED, STATUS_ON_HOLD, STATUS_EXPIRED):
                return res
            last_result = res

        except requests.RequestException as e:
            last_result = VacancyVerificationResult(
                vacancy_status=STATUS_UNDER_VERIFICATION if prior_attempts < 2 else STATUS_UNKNOWN,
                is_accepting_applications=False,
                http_status=0,
                confidence=0.25,
                evidence=f"Temporary network error on {urlparse(u).netloc}: {e}",
                application_deadline=existing_deadline,
                verified_at=now,
            )

    return last_result or VacancyVerificationResult(
        vacancy_status=STATUS_UNKNOWN,
        is_accepting_applications=False,
        http_status=0,
        confidence=0.2,
        evidence="Unable to verify vacancy status",
        application_deadline=existing_deadline,
        verified_at=now,
    )
