"""
MeetBot Personal Job Hunter — Multi-Source Dual-Track Job Scraper
=================================================================
Scrapes legitimate public job & internship boards for:
- Locations: Ahmedabad, Gandhinagar, Remote (India/Worldwide), Hybrid (India)
- Track 1 (full_stack): Full Stack / Software Development (working professional)
- Track 2 (ai_ml): AI / ML Entry-Level, Internships, Paid Internships, Freshers & Trainees
"""

import re
import hashlib
import logging
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("JobScraper")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Location matching constants
PRIMARY_CITIES = ("ahmedabad", "gandhinagar")
REMOTE_TOKENS = (
    "work from home", "wfh", "remote", "anywhere", "worldwide",
    "global", "pan india", "india", "apac", "asia"
)
HYBRID_TOKENS = ("hybrid",)
DISALLOWED_REMOTE_REGIONS = (
    "us only", "usa only", "united states only", "uk only", "eu only",
    "europe only", "canada only", "north america", "latam", "emea",
    "germany", "austria", "switzerland", "berlin", "munich", "hamburg",
    "netherlands", "france", "spain", "poland", "uk", "united kingdom",
    "australia only", "philippines only"
)
NON_TARGET_INDIAN_CITIES = (
    "noida", "gurgaon", "gurugram", "delhi", "new delhi", "pune", "mumbai",
    "navi mumbai", "thane", "bengaluru", "bangalore", "hyderabad", "chennai",
    "kolkata", "jaipur", "indore", "surat", "vadodara", "rajkot", "chandigarh",
    "kochi", "coimbatore", "lucknow", "bhopal", "nagpur"
)

# Role classification keywords
TRACK2_AIML_KEYWORDS = (
    "ai/ml", "ai & ml", "artificial intelligence", "machine learning",
    "ml engineer", "ai engineer", "ai developer", "ml developer",
    "data science", "data scientist", "generative ai", "genai", "gen ai",
    "llm", "rag", "nlp", "natural language processing", "computer vision",
    "deep learning", "python ai", "ai trainee", "ml trainee", "ai intern",
    "ml intern", "ai/ml intern", "data science intern", "prompt engineer"
)

TRACK1_DEV_KEYWORDS = (
    "full stack", "fullstack", "full-stack", "react", "next.js", "nextjs",
    "python", "django", ".net", "asp.net", "c#", "laravel", "php",
    "backend", "back-end", "back end", "software engineer", "software developer",
    "web developer", "web application", "node.js", "nodejs", "frontend",
    "front-end", "mern", "api developer", "application developer"
)

NON_TECH_EXCLUSIONS = (
    "human resources", "hr ", "hr)", "recruiter", "talent acquisition",
    "business development", "sales", "telecaller", "digital marketing",
    "seo ", "social media", "content writer", "copywriter", "graphic design",
    "video editor", "ui/ux", "financial analyst", "accountant", "chartered accountant",
    "customer support", "bpo", "wordpress only", "shopify"
)

SCAM_EXCLUSIONS = (
    "registration fee", "security deposit", "pay to apply", "training fee",
    "charges applicable", "earn 50000 weekly"
)

SENIOR_TITLE_EXCLUSIONS = (
    "principal", "staff engineer", "director", "vp ", "vice president",
    "head of", "architect", "engineering manager", "tech lead", "lead engineer",
    "team lead", "senior ", "sr. ", "sr "
)


@dataclass
class JobListing:
    title: str
    company: str
    location: str
    work_mode: str = "On-site"
    salary: str = "Not disclosed"
    experience_req: str = ""
    description: str = ""
    apply_url: str = ""
    source: str = ""
    track: str = ""  # "full_stack" or "ai_ml"
    is_internship: bool = False
    is_fresher: bool = False
    provides_training: bool = False
    raw_tags: List[str] = field(default_factory=list)
    job_uid: str = ""

    def compute_uid(self) -> str:
        norm = f"{self.source.lower()}|{self.company.lower().strip()}|{self.title.lower().strip()}|{self.apply_url.split('?')[0].lower().strip()}"
        self.job_uid = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:20]
        return self.job_uid


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _dedupe_salary_text(raw: str) -> str:
    """Cleans duplicated salary strings like '₹ 3,00,000 - 3,20,000 ₹ 3,00,000 - 3,20,000 /year'."""
    s = _clean_text(raw)
    if not s:
        return "Not disclosed"
    # Detect exact half-duplication before '/year' or '/month'
    m = re.match(r"^(₹[\s\d,.-]+)\s+\1(.*)$", s)
    if m:
        s = _clean_text(f"{m.group(1)} {m.group(2)}")
    return s


def matches_location_preference(location: str, title: str = "", description: str = "") -> Tuple[bool, str]:
    """
    Checks Section B location rules:
    - Ahmedabad, Gujarat
    - Gandhinagar, Gujarat
    - Remote opportunities across India (incl. Worldwide/APAC eligible in India)
    - Hybrid opportunities across India / Ahmedabad / Gandhinagar
    Returns (is_eligible, normalized_work_mode).
    """
    loc_low = _clean_text(location).lower()
    combined = f"{loc_low} {_clean_text(title).lower()} {_clean_text(description[:600]).lower()}"

    # Direct match for Ahmedabad or Gandhinagar
    has_primary_city = any(city in loc_low for city in PRIMARY_CITIES)
    has_hybrid = any(tok in combined for tok in HYBRID_TOKENS)
    has_remote = any(tok in loc_low for tok in ("work from home", "wfh", "remote", "anywhere", "worldwide", "pan india"))

    # Reject explicitly non-India remote restrictions
    if any(bad in loc_low for bad in DISALLOWED_REMOTE_REGIONS):
        if "india" not in loc_low and "worldwide" not in loc_low and not has_primary_city:
            return False, ""

    if has_primary_city:
        mode = "Hybrid" if has_hybrid else ("Remote / Ahmedabad-Gandhinagar" if has_remote else "On-site")
        return True, mode

    if has_hybrid:
        # Hybrid must be in India or Ahmedabad/Gandhinagar (not a foreign country only)
        if "india" in combined or has_primary_city or not any(bad in combined for bad in DISALLOWED_REMOTE_REGIONS):
            return True, "Hybrid"

    if has_remote:
        return True, "Remote"

    # If location says "India" or "Work From Home"
    if loc_low in ("india", "pan india") and ("remote" in combined or "hybrid" in combined or "work from home" in combined):
        return True, "Hybrid" if has_hybrid else "Remote"

    # Reject non-target onsite cities (Noida, Pune, Bengaluru, etc.) unless also Remote/Hybrid/Primary
    if any(c in loc_low for c in NON_TARGET_INDIAN_CITIES):
        return False, ""

    return False, ""


def _extract_required_years(text: str) -> Optional[int]:
    """Extracts minimum years of experience requested if clearly stated."""
    matches = re.findall(r"(\d+)\s*(?:\+|to|-|–)?\s*(?:\d+)?\s*(?:year|yr)s?", text.lower())
    nums = [int(m) for m in matches if m.isdigit() and int(m) <= 20]
    return min(nums) if nums else None


def classify_and_filter_job(job: JobListing) -> Optional[JobListing]:
    """
    Applies Section C & G rules:
    - Filters out non-tech/irrelevant roles & scams.
    - Enforces Location Preference (Ahmedabad, Gandhinagar, Remote, Hybrid).
    - Separates Track 1 (Full Stack / Software Dev) from Track 2 (AI / ML Entry-level & Internships).
    """
    title_low = _clean_text(job.title).lower()
    desc_low = _clean_text(job.description).lower()
    tags_low = " ".join(t.lower() for t in job.raw_tags)
    combined = f"{title_low} {tags_low} {desc_low[:1200]}"

    if not job.title or not job.company or not job.apply_url:
        return None

    # Exclude non-tech roles and scams
    if any(ex in title_low for ex in NON_TECH_EXCLUSIONS):
        return None
    if any(scam in combined for scam in SCAM_EXCLUSIONS):
        return None

    # Enforce location preference
    loc_ok, work_mode = matches_location_preference(job.location, job.title, job.description)
    if not loc_ok:
        return None
    job.work_mode = work_mode

    # Check Track 2 (AI/ML) vs Track 1 (Full Stack / Software Dev)
    is_aiml = any(kw in title_low or kw in tags_low for kw in TRACK2_AIML_KEYWORDS)
    if not is_aiml and any(kw in desc_low[:500] for kw in ("machine learning", "generative ai", "llm", "rag ", "computer vision", "artificial intelligence")):
        # Only classify as AI/ML if title is also technical/AI-adjacent
        if any(w in title_low for w in ("ai", "ml", "data", "python", "intern", "trainee", "research", "nlp")):
            is_aiml = True

    is_dev = any(kw in title_low or kw in tags_low for kw in TRACK1_DEV_KEYWORDS)

    if not is_aiml and not is_dev:
        return None

    # Flags for internship / fresher / training
    internship_signal = job.is_internship or any(w in title_low for w in ("intern", "internship", "trainee", "apprentice"))
    fresher_signal = job.is_fresher or any(w in combined for w in ("fresher", "entry level", "entry-level", "junior", "trainee", "0-1", "0 - 1", "0 year"))
    training_signal = any(w in combined for w in ("training provided", "will be trained", "mentorship", "on-the-job training", "training program", "certificate", "learn "))
    job.is_internship = internship_signal
    job.is_fresher = fresher_signal
    job.provides_training = training_signal

    min_years = _extract_required_years(f"{job.experience_req} {title_low} {desc_low[:800]}")

    if is_aiml:
        # Track 2: Entry-level / fresher / internship / trainee AI/ML
        # Do NOT reject for lacking AI/ML experience, only reject senior 3+ yr AI roles
        if any(sen in title_low for sen in SENIOR_TITLE_EXCLUSIONS):
            return None
        if min_years is not None and min_years >= 3:
            return None
        job.track = "ai_ml"
        if not job.experience_req:
            job.experience_req = "Internship / Fresher / Entry-Level" if (internship_signal or fresher_signal) else "Entry-Level / Beginner Friendly"
    else:
        # Track 1: Full Stack / Software Development (Working professional, NOT fresher-only)
        # Exclude senior 5+ yr / lead roles
        if any(sen in title_low for sen in SENIOR_TITLE_EXCLUSIONS):
            return None
        if min_years is not None and min_years >= 5:
            return None
        # Track 1 prioritizes professional employment over student internships
        if internship_signal:
            return None
        job.track = "full_stack"
        if not job.experience_req:
            job.experience_req = "0–3 years (Professional Full Stack)"

    job.compute_uid()
    return job


# =======================================================
# SOURCE 1: INTERNSHALA (AHMEDABAD, GANDHINAGAR, REMOTE)
# =======================================================

INTERNSHALA_FEEDS = [
    # Track 1: Full Stack / Software Development (Professional Jobs)
    ("https://internshala.com/jobs/full-stack-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/web-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/software-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/python-django-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/php-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/react-js-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/software-development-jobs-in-gandhinagar/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/web-development-jobs-in-gandhinagar/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-full-stack-development-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-python-django-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-react-js-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-backend-development-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-dot-net-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-php-laravel-jobs/", "Internshala Jobs", False),
    # Track 2: AI / ML Internships & Fresher Roles
    ("https://internshala.com/internships/artificial-intelligence-internship/", "Internshala Internships", True),
    ("https://internshala.com/internships/machine-learning-internship/", "Internshala Internships", True),
    ("https://internshala.com/internships/data-science-internship/", "Internshala Internships", True),
    ("https://internshala.com/internships/work-from-home-artificial-intelligence-internships/", "Internshala Internships", True),
    ("https://internshala.com/jobs/machine-learning-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/artificial-intelligence-jobs/", "Internshala Jobs", False),
]


def _enrich_internshala_description(url: str) -> Tuple[str, List[str]]:
    """Fetches a concise snippet of skills & description from an Internshala detail page."""
    try:
        r = requests.get(url, headers=HEADERS, timeout=6)
        if r.status_code != 200:
            return "", []
        soup = BeautifulSoup(r.text, "html.parser")
        desc_el = soup.select_one(".internship_details, .text-container")
        desc = _clean_text(desc_el.get_text(" ", strip=True))[:1800] if desc_el else ""
        skills = [s.get_text(strip=True) for s in soup.select(".round_tabs_container .round_tabs") if s.get_text(strip=True)]
        return desc, skills
    except Exception:
        return "", []


def fetch_internshala_listings(enrich_details: bool = True, max_per_feed: int = 12) -> List[JobListing]:
    """Scrapes eligible Track 1 and Track 2 listings from Internshala public pages."""
    results: List[JobListing] = []
    seen_urls = set()

    for feed_url, source_label, is_intern_feed in INTERNSHALA_FEEDS:
        try:
            r = requests.get(feed_url, headers=HEADERS, timeout=8)
            if r.status_code != 200:
                continue
            soup = BeautifulSoup(r.text, "html.parser")
            cards = soup.select(".individual_internship")
            added_from_feed = 0

            for card in cards:
                if added_from_feed >= max_per_feed:
                    break
                title_el = card.select_one(".job-internship-name, h3")
                comp_el = card.select_one(".company-name")
                loc_el = card.select_one(".locations")
                rows = [_clean_text(x.get_text(" ", strip=True)) for x in card.select(".row-1-item")]
                link_el = card.select_one("a.job-title-href")
                rel_href = link_el.get("href") if link_el else card.get("data-href")

                if not title_el or not comp_el or not rel_href:
                    continue

                apply_url = urljoin("https://internshala.com", rel_href).split("?")[0]
                if apply_url in seen_urls:
                    continue

                title = _clean_text(title_el.get_text(" ", strip=True))
                company = _clean_text(comp_el.get_text(" ", strip=True))
                location = _clean_text(loc_el.get_text(" ", strip=True)) if loc_el else (rows[0] if rows else "")
                salary = _dedupe_salary_text(rows[1]) if len(rows) >= 2 else "Not disclosed"
                exp_or_dur = rows[2] if len(rows) >= 3 else ""

                job = JobListing(
                    title=title,
                    company=company,
                    location=location,
                    salary=salary,
                    experience_req=exp_or_dur,
                    apply_url=apply_url,
                    source=source_label,
                    is_internship=is_intern_feed or ("/internship/" in apply_url),
                )

                # Quick pre-filter on card before optional detail fetch
                pre_ok, _ = matches_location_preference(location, title)
                if not pre_ok:
                    continue

                if enrich_details:
                    desc, tags = _enrich_internshala_description(apply_url)
                    job.description = desc
                    job.raw_tags = tags

                filtered = classify_and_filter_job(job)
                if filtered:
                    seen_urls.add(apply_url)
                    results.append(filtered)
                    added_from_feed += 1
        except Exception as e:
            logger.warning(f"Error scraping Internshala feed {feed_url}: {e}")

    return results


# =======================================================
# SOURCE 2: REMOTIVE PUBLIC API (REMOTE / INDIA ELIGIBLE)
# =======================================================

def fetch_remotive_jobs(limit_per_cat: int = 25) -> List[JobListing]:
    """Fetches remote software dev and AI/ML/Data jobs from Remotive public API."""
    endpoints = [
        f"https://remotive.com/api/remote-jobs?category=software-dev&limit={limit_per_cat}",
        f"https://remotive.com/api/remote-jobs?category=data&limit={limit_per_cat}",
    ]
    results: List[JobListing] = []
    for url in endpoints:
        try:
            r = requests.get(url, headers=HEADERS, timeout=8)
            if r.status_code != 200:
                continue
            payload = r.json()
            for item in payload.get("jobs", []):
                desc_html = item.get("description", "")
                desc_text = _clean_text(BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True))[:1800]
                loc = item.get("candidate_required_location") or "Remote"
                salary = _clean_text(item.get("salary")) or "Not disclosed"
                job = JobListing(
                    title=_clean_text(item.get("title", "")),
                    company=_clean_text(item.get("company_name", "")),
                    location=f"Remote ({loc})",
                    salary=salary,
                    description=desc_text,
                    apply_url=item.get("url", ""),
                    source="Remotive",
                    raw_tags=item.get("tags") or [],
                )
                filtered = classify_and_filter_job(job)
                if filtered:
                    results.append(filtered)
        except Exception as e:
            logger.warning(f"Error querying Remotive API {url}: {e}")
    return results


# =======================================================
# SOURCE 3: REMOTEOK PUBLIC API (REMOTE / WORLDWIDE)
# =======================================================

def fetch_remoteok_jobs(limit: int = 40) -> List[JobListing]:
    """Fetches remote tech/AI jobs from RemoteOK public JSON API."""
    results: List[JobListing] = []
    try:
        r = requests.get("https://remoteok.com/api", headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return results
        items = r.json()
        # First element is legal notice dict
        for item in items[1:limit + 1]:
            if not isinstance(item, dict):
                continue
            loc = _clean_text(item.get("location", "")) or "Worldwide"
            s_min = item.get("salary_min")
            s_max = item.get("salary_max")
            salary = f"${s_min:,} - ${s_max:,}/yr" if (s_min and s_max) else "Not disclosed"
            desc_html = item.get("description", "")
            desc_text = _clean_text(BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True))[:1800]
            job = JobListing(
                title=_clean_text(item.get("position", "")),
                company=_clean_text(item.get("company", "")),
                location=f"Remote ({loc})",
                salary=salary,
                description=desc_text,
                apply_url=item.get("url") or item.get("apply_url") or "",
                source="RemoteOK",
                raw_tags=item.get("tags") or [],
            )
            filtered = classify_and_filter_job(job)
            if filtered:
                results.append(filtered)
    except Exception as e:
        logger.warning(f"Error querying RemoteOK API: {e}")
    return results


# =======================================================
# SOURCE 4: ARBEITNOW PUBLIC API (REMOTE ONLY)
# =======================================================

def fetch_arbeitnow_jobs(limit: int = 40) -> List[JobListing]:
    """Fetches remote jobs from Arbeitnow public API that do not exclude India."""
    results: List[JobListing] = []
    try:
        r = requests.get("https://www.arbeitnow.com/api/job-board-api", headers=HEADERS, timeout=8)
        if r.status_code != 200:
            return results
        for item in r.json().get("data", [])[:limit]:
            if not item.get("remote"):
                continue
            loc = _clean_text(item.get("location", ""))
            desc_html = item.get("description", "")
            desc_text = _clean_text(BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True))[:1800]
            # Only include Arbeitnow remote items explicitly open globally or in India
            combined_loc = f"{loc} {desc_text[:400]}".lower()
            if "india" not in combined_loc and "worldwide" not in combined_loc and "anywhere" not in combined_loc:
                continue
            job = JobListing(
                title=_clean_text(item.get("title", "")),
                company=_clean_text(item.get("company_name", "")),
                location=f"Remote ({loc or 'Worldwide'})",
                salary="Not disclosed",
                description=desc_text,
                apply_url=item.get("url", ""),
                source="Arbeitnow",
                raw_tags=item.get("tags") or [],
            )
            filtered = classify_and_filter_job(job)
            if filtered:
                results.append(filtered)
    except Exception as e:
        logger.warning(f"Error querying Arbeitnow API: {e}")
    return results


def fetch_all_jobs(enrich_internshala: bool = True) -> List[JobListing]:
    """Aggregates and deduplicates Track 1 & Track 2 jobs across all sources."""
    all_jobs: List[JobListing] = []
    seen_uids = set()

    for batch in (
        fetch_internshala_listings(enrich_details=enrich_internshala),
        fetch_remotive_jobs(),
        fetch_remoteok_jobs(),
        fetch_arbeitnow_jobs(),
    ):
        for job in batch:
            if not job.job_uid:
                job.compute_uid()
            if job.job_uid not in seen_uids:
                seen_uids.add(job.job_uid)
                all_jobs.append(job)

    logger.info(
        f"Job scan collected {len(all_jobs)} eligible opportunities "
        f"(Full Stack: {sum(1 for j in all_jobs if j.track == 'full_stack')}, "
        f"AI/ML: {sum(1 for j in all_jobs if j.track == 'ai_ml')})."
    )
    return all_jobs
