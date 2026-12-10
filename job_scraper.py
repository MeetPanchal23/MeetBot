"""
MeetBot Personal Job Hunter — Multi-Source Dual-Track Job Scraper
=================================================================
Scrapes verified, compliant public job & internship APIs, RSS feeds, and HTML listings:
Connected & Verified Sources:
  1. Internshala (Ahmedabad, Gandhinagar, Work from Home — Jobs & Internships)
  2. Greenhouse Official Boards API (GitLab, Razorpay, Groww, Elastic, Canonical)
  3. Lever Official Postings API (Meesho, CRED, Paytm, Zeta)
  4. Remotive Public API
  5. RemoteOK Public API
  6. Arbeitnow Public API
  7. WeWorkRemotely RSS Feeds
  8. Himalayas Public API
  9. Jobicy Public API
 10. Freshersworld (Ahmedabad, Gandhinagar, Remote IT & AI/ML)

Locations: Ahmedabad, Gandhinagar, Remote (India), Hybrid (India)
Category A (full_stack): Professional Full Stack / Software Development
Category B (ai_ml): Entry-level, Fresher, Paid/Unpaid Internships & Trainees
"""

import re
import time
import hashlib
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Dict, Any
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

import config

logger = logging.getLogger("JobScraper")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

# Location matching constants
PRIMARY_CITIES = ("ahmedabad", "gandhinagar", "sanand", "gift city")
HYBRID_TOKENS = ("hybrid",)
DISALLOWED_REMOTE_REGIONS = (
    "us only", "usa only", "united states", "u.s.", "canada", "uk only", "eu only",
    "europe only", "europe", "north america", "south america", "latin america", "latam",
    "emea", "americas", "amer", "apac only", "germany", "austria", "switzerland",
    "berlin", "munich", "hamburg", "netherlands", "france", "spain", "poland",
    "united kingdom", "london", "australia", "philippines", "singapore", "ukraine",
    "japan", "tokyo", "korea", "romania", "brazil", "mexico", "argentina", "colombia",
    "estonia", "portugal", "ireland", "italy", "sweden", "norway", "denmark",
    "jordan", "israel", "dubai", "uae", "saudi", "malaysia", "indonesia", "vietnam",
    "thailand", "taiwan", "hong kong", "china", "new zealand", "south africa",
    "nigeria", "kenya", "turkey", "greece", "hungary", "czech", "belgium", "finland",
    "new york", "san francisco", "palo alto", "seattle", "washington, d.c.", "boston",
    "atlanta", "austin", "chicago", "los angeles", "toronto", "vancouver", "sydney"
)
FOREIGN_DESC_RESTRICTIONS = (
    "us only", "u.s. only", "united states only", "must reside in the u.s",
    "must be located in the us", "must be located in the united states",
    "authorized to work in the u.s", "authorized to work in the united states",
    "work authorization in the us", "eu residents only", "uk residents only",
    "canada only", "must reside in europe", "must be based in the us",
    "remote within the us", "remote in the us"
)
US_STATE_CITY_REGEX = re.compile(r",\s*(?:ny|ca|tx|wa|ma|il|ga|nc|va|co|fl|nj|pa|oh|az|mn|or|dc)\b", re.IGNORECASE)
NON_TARGET_INDIAN_CITIES = (
    "noida", "gurgaon", "gurugram", "delhi", "new delhi", "pune", "mumbai",
    "navi mumbai", "thane", "bengaluru", "bangalore", "hyderabad", "chennai",
    "kolkata", "jaipur", "indore", "surat", "vadodara", "rajkot", "chandigarh",
    "kochi", "coimbatore", "lucknow", "bhopal", "nagpur", "nagercoil"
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
    "customer support", "customer service", "customer success", "technical support",
    "l3 support", "office assistant", "virtual assistant", "executive assistant",
    "administrative assistant", "bpo", "wordpress only", "shopify", "picker", "packer",
    "audio transcription", "data entry", "face deduplication"
)

SCAM_EXCLUSIONS = (
    "registration fee", "security deposit", "pay to apply", "training fee",
    "charges applicable", "earn 50000 weekly"
)

SENIOR_TITLE_EXCLUSIONS = (
    "principal", "staff engineer", "director", "vice president",
    "head of", "architect", "engineering manager", "tech lead", "lead engineer",
    "team lead", "senior "
)
SENIOR_WORD_REGEX = re.compile(r"\b(vp|sr|iii|iv|staff)\b", re.IGNORECASE)


def _is_senior_title(title_low: str) -> bool:
    return any(sen in title_low for sen in SENIOR_TITLE_EXCLUSIONS) or bool(SENIOR_WORD_REGEX.search(title_low))

# ATS boards verified live (including global MNC & major tech employers)
GREENHOUSE_BOARDS = [
    ("GitLab", "gitlab"),
    ("Razorpay", "razorpaysoftwareprivatelimited"),
    ("Groww", "groww"),
    ("Elastic", "elastic"),
    ("Canonical", "canonical"),
    ("MongoDB", "mongodb"),
    ("Cloudflare", "cloudflare"),
    ("Databricks", "databricks"),
    ("Stripe", "stripe"),
    ("Twilio", "twilio"),
    ("Airbnb", "airbnb"),
    ("Datadog", "datadog"),
    ("Coinbase", "coinbase"),
    ("Figma", "figma"),
    ("Zscaler", "zscaler"),
    ("Rubrik", "rubrik"),
    ("Druva", "druva"),
]

LEVER_BOARDS = [
    ("Meesho", "meesho"),
    ("CRED", "cred"),
    ("Paytm", "paytm"),
    ("Zeta", "zeta"),
    ("Spotify", "spotify"),
    ("Palantir", "palantir"),
]

SMARTRECRUITERS_BOARDS = [
    ("Bosch Group", "BoschGroup"),
    ("Sutherland", "Sutherland"),
]

ASHBY_BOARDS = [
    ("Supabase", "supabase"),
    ("LangChain", "langchain"),
    ("OpenAI", "openai"),
    ("Replit", "replit"),
    ("ElevenLabs", "elevenlabs"),
    ("Perplexity", "perplexity"),
]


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
    original_url: str = ""
    source: str = ""
    platform_job_id: str = ""
    posted_date: str = ""
    poster_url: str = ""
    track: str = ""  # "full_stack" or "ai_ml"
    is_internship: bool = False
    is_fresher: bool = False
    provides_training: bool = False
    raw_tags: List[str] = field(default_factory=list)
    job_uid: str = ""

    def compute_uid(self) -> str:
        url_base = (self.original_url or self.apply_url).split("?")[0].rstrip("/").lower().strip()
        norm = f"{self.source.lower()}|{self.company.lower().strip()}|{self.title.lower().strip()}|{url_base}"
        self.job_uid = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:20]
        return self.job_uid


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _valid_image_url(url: str) -> str:
    u = (url or "").strip()
    if u.startswith(("https://", "http://")) and any(ext in u.lower() for ext in (".png", ".jpg", ".jpeg", ".webp", "logo", "avatar", "images")):
        return u
    return ""


def _dedupe_salary_text(raw: str) -> str:
    s = _clean_text(raw)
    if not s:
        return "Not disclosed"
    m = re.match(r"^(₹[\s\d,.-]+)\s+\1(.*)$", s)
    if m:
        s = _clean_text(f"{m.group(1)} {m.group(2)}")
    return s


def _request_with_retry(url: str, timeout: int = 8) -> Optional[requests.Response]:
    """Performs GET request with configured retry attempts for transient network errors."""
    attempts = max(1, config.JOB_RETRY_ATTEMPTS + 1)
    for attempt in range(attempts):
        try:
            r = requests.get(url, headers=HEADERS, timeout=timeout)
            if r.status_code == 200:
                return r
            if r.status_code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                time.sleep(1.0 * (attempt + 1))
                continue
            return r
        except requests.RequestException as e:
            if attempt < attempts - 1:
                time.sleep(1.0 * (attempt + 1))
                continue
            logger.debug(f"Request failed for {url}: {e}")
    return None


def verify_application_url(url: str, cache: Optional[Dict[str, bool]] = None) -> bool:
    """
    Verifies that a job application URL is genuinely reachable (HTTP status < 400).
    Uses a per-scan cache to avoid redundant network checks.
    """
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return False
    if cache is not None and u in cache:
        return cache[u]

    ok = False
    try:
        r = requests.head(u, headers=HEADERS, timeout=5, allow_redirects=True)
        if r.status_code < 400 or r.status_code == 429:
            ok = True
        elif r.status_code in (403, 405, 406):
            # Fallback to lightweight GET if host disallows HEAD
            rg = requests.get(u, headers=HEADERS, timeout=6, stream=True, allow_redirects=True)
            ok = rg.status_code < 400 or rg.status_code == 429
            rg.close()
    except requests.RequestException:
        ok = False

    if cache is not None:
        cache[u] = ok
    return ok


def matches_location_preference(location: str, title: str = "", description: str = "") -> Tuple[bool, str]:
    """
    Enforces Location Preferences:
    - Ahmedabad, Gandhinagar (including Sanand / GIFT City), Gujarat
    - Remote — India (including Worldwide/Anywhere roles genuinely open to India)
    - Hybrid — India (Ahmedabad / Gandhinagar / explicit India hybrid only)
    """
    loc_low = _clean_text(location).lower()
    desc_low = _clean_text(description[:900]).lower()
    combined = f"{loc_low} {_clean_text(title).lower()} {desc_low[:600]}"

    has_primary_city = any(city in loc_low for city in PRIMARY_CITIES)
    has_india = "india" in loc_low or "india" in _clean_text(title).lower()
    has_hybrid = any(tok in combined for tok in HYBRID_TOKENS)
    has_remote = any(tok in loc_low for tok in ("work from home", "wfh", "remote", "anywhere", "worldwide", "pan india", "home based"))

    # Reject explicit non-India countries/regions/US-states even if tagged remote or hybrid
    is_disallowed_loc = (
        any(bad in loc_low for bad in DISALLOWED_REMOTE_REGIONS)
        or bool(re.search(r"\b(us|usa|uk|eu|uae)\b", loc_low))
        or bool(US_STATE_CITY_REGEX.search(loc_low))
    )
    if is_disallowed_loc and not has_india and "worldwide" not in loc_low and "anywhere" not in loc_low and not has_primary_city:
        return False, ""

    # Reject remote/worldwide posts whose description restricts eligibility to US/EU/UK/Canada only
    if not has_primary_city and not has_india and any(r in desc_low for r in FOREIGN_DESC_RESTRICTIONS):
        return False, ""

    if has_primary_city:
        mode = "Hybrid" if has_hybrid else ("Remote / Ahmedabad-Gandhinagar" if has_remote else "On-site")
        return True, mode

    if has_hybrid:
        if any(c in loc_low for c in NON_TARGET_INDIAN_CITIES) and not has_primary_city:
            return False, ""
        # Require explicit India/Gujarat signal for Hybrid (reject bare "Hybrid" or foreign hybrid cities)
        if has_india or "india" in desc_low[:400]:
            return True, "Hybrid"
        return False, ""

    if has_remote:
        # Reject remote roles explicitly locked to another Indian city (e.g. "Remote - Bangalore only")
        if any(c in loc_low for c in NON_TARGET_INDIAN_CITIES) and "india" not in loc_low:
            return False, ""
        return True, "Remote"

    if any(c in loc_low for c in NON_TARGET_INDIAN_CITIES):
        return False, ""

    return False, ""


def _extract_required_years(text: str) -> Optional[int]:
    matches = re.findall(r"(\d+)\s*(?:\+|to|-|–)?\s*(?:\d+)?\s*(?:year|yr)s?", (text or "").lower())
    nums = [int(m) for m in matches if m.isdigit() and int(m) <= 20]
    return min(nums) if nums else None


def classify_and_filter_job(job: JobListing) -> Optional[JobListing]:
    """
    Separates Category A (Full Stack / Software Dev) from Category B (AI / ML Entry-Level).
    """
    title_low = _clean_text(job.title).lower()
    desc_low = _clean_text(job.description).lower()
    tags_low = " ".join(t.lower() for t in job.raw_tags)
    combined = f"{title_low} {tags_low} {desc_low[:1200]}"

    if not job.title or not job.company or not job.apply_url:
        return None
    if any(ex in title_low for ex in NON_TECH_EXCLUSIONS):
        return None
    if any(scam in combined for scam in SCAM_EXCLUSIONS):
        return None

    loc_ok, work_mode = matches_location_preference(job.location, job.title, job.description)
    if not loc_ok:
        return None
    job.work_mode = work_mode

    is_aiml = any(kw in title_low or kw in tags_low for kw in TRACK2_AIML_KEYWORDS)
    if not is_aiml and any(kw in desc_low[:500] for kw in ("machine learning", "generative ai", "llm", "rag ", "computer vision", "artificial intelligence")):
        if any(w in title_low for w in ("ai", "ml", "data", "python", "intern", "trainee", "research", "nlp")):
            is_aiml = True

    is_dev = any(kw in title_low or kw in tags_low for kw in TRACK1_DEV_KEYWORDS)

    if not is_aiml and not is_dev:
        return None

    internship_signal = job.is_internship or any(w in title_low for w in ("intern", "internship", "trainee", "apprentice"))
    fresher_signal = job.is_fresher or any(w in combined for w in ("fresher", "entry level", "entry-level", "junior", "trainee", "0-1", "0 - 1", "0 year"))
    training_signal = any(w in combined for w in ("training provided", "will be trained", "mentorship", "on-the-job training", "training program", "certificate"))
    job.is_internship = internship_signal
    job.is_fresher = fresher_signal
    job.provides_training = training_signal

    min_years = _extract_required_years(f"{job.experience_req} {title_low} {desc_low[:800]}")

    if is_aiml:
        # Category B: AI/ML Entry-level, Fresher, Internships, Trainees
        if _is_senior_title(title_low):
            return None
        if min_years is not None and min_years >= 3:
            return None
        job.track = "ai_ml"
        if not job.experience_req:
            job.experience_req = "Internship / Fresher / Entry-Level" if (internship_signal or fresher_signal) else "Entry-Level / Beginner Friendly"
    else:
        # Category A: Full Stack / Software Development (Professional, NOT fresher-only)
        if _is_senior_title(title_low):
            return None
        if min_years is not None and min_years >= 5:
            return None
        if internship_signal:
            return None
        job.track = "full_stack"
        if not job.experience_req:
            job.experience_req = "1–2 Years (Professional Full Stack)"

    if not job.original_url:
        job.original_url = job.apply_url
    job.compute_uid()
    return job


# =======================================================
# SOURCE 1: INTERNSHALA (AHMEDABAD, GANDHINAGAR, REMOTE)
# =======================================================

INTERNSHALA_FEEDS = [
    ("https://internshala.com/jobs/full-stack-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/web-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/software-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/python-django-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/php-development-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/react-js-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/software-development-jobs-in-gandhinagar/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/web-development-jobs-in-gandhinagar/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/full-stack-development-jobs-in-gandhinagar/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/python-django-jobs-in-gandhinagar/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/react-js-jobs-in-gandhinagar/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/dot-net-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/laravel-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/artificial-intelligence-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/machine-learning-jobs-in-ahmedabad/", "Internshala Jobs", False),
    ("https://internshala.com/internships/artificial-intelligence-internship-in-ahmedabad/", "Internshala Internships", True),
    ("https://internshala.com/internships/machine-learning-internship-in-ahmedabad/", "Internshala Internships", True),
    ("https://internshala.com/jobs/work-from-home-full-stack-development-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-python-django-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-react-js-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-backend-development-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-dot-net-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/work-from-home-php-laravel-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/internships/artificial-intelligence-internship/", "Internshala Internships", True),
    ("https://internshala.com/internships/machine-learning-internship/", "Internshala Internships", True),
    ("https://internshala.com/internships/data-science-internship/", "Internshala Internships", True),
    ("https://internshala.com/internships/work-from-home-artificial-intelligence-internships/", "Internshala Internships", True),
    ("https://internshala.com/jobs/machine-learning-jobs/", "Internshala Jobs", False),
    ("https://internshala.com/jobs/artificial-intelligence-jobs/", "Internshala Jobs", False),
]


def _enrich_internshala_detail(url: str) -> Tuple[str, List[str], str]:
    """Fetches description, skill tags, and company logo from an Internshala detail page."""
    r = _request_with_retry(url, timeout=6)
    if not r or r.status_code != 200:
        return "", [], ""
    soup = BeautifulSoup(r.text, "html.parser")
    desc_el = soup.select_one(".internship_details, .text-container")
    desc = _clean_text(desc_el.get_text(" ", strip=True))[:1800] if desc_el else ""
    skills = [s.get_text(strip=True) for s in soup.select(".round_tabs_container .round_tabs") if s.get_text(strip=True)]
    logo_el = soup.select_one(".internship_logo img, img[alt*='logo' i]")
    logo_url = urljoin("https://internshala.com", logo_el.get("src")) if logo_el and logo_el.get("src") else ""
    return desc, skills, _valid_image_url(logo_url)


def fetch_internshala_listings(enrich_details: bool = True, max_per_feed: int = 8) -> List[JobListing]:
    candidates: List[JobListing] = []
    seen_urls = set()

    def _scrape_feed(feed_tuple):
        feed_url, source_label, is_intern_feed = feed_tuple
        r = _request_with_retry(feed_url, timeout=8)
        if not r or r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        cards = soup.select(".individual_internship")
        local_items = []
        for card in cards:
            if len(local_items) >= max_per_feed:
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
            title = _clean_text(title_el.get_text(" ", strip=True))
            company = _clean_text(comp_el.get_text(" ", strip=True))
            location = _clean_text(loc_el.get_text(" ", strip=True)) if loc_el else (rows[0] if rows else "")
            salary = _dedupe_salary_text(rows[1]) if len(rows) >= 2 else "Not disclosed"
            exp_or_dur = rows[2] if len(rows) >= 3 else ""
            posted_el = card.select_one(".status-success, .status-info, .status-inactive")
            posted_date = _clean_text(posted_el.get_text(strip=True)) if posted_el else ""

            pre_ok, _ = matches_location_preference(location, title)
            if not pre_ok:
                continue

            logo_el = card.select_one(".internship_logo img")
            poster_url = urljoin("https://internshala.com", logo_el.get("src")) if logo_el and logo_el.get("src") else ""
            job = JobListing(
                title=title,
                company=company,
                location=location,
                salary=salary,
                experience_req=exp_or_dur,
                apply_url=apply_url,
                original_url=apply_url,
                source=source_label,
                platform_job_id=card.get("internshipid") or apply_url.rsplit("/", 1)[-1],
                posted_date=posted_date,
                poster_url=_valid_image_url(poster_url),
                is_internship=is_intern_feed or ("/internship/" in apply_url),
            )
            if classify_and_filter_job(job):
                local_items.append(job)
        return local_items

    with ThreadPoolExecutor(max_workers=6) as pool:
        for batch in pool.map(_scrape_feed, INTERNSHALA_FEEDS):
            for job in batch:
                if job.apply_url not in seen_urls:
                    seen_urls.add(job.apply_url)
                    candidates.append(job)

    if enrich_details and candidates:
        def _enrich(j: JobListing) -> JobListing:
            desc, tags, detail_logo = _enrich_internshala_detail(j.apply_url)
            j.description = desc
            j.raw_tags = tags
            if not j.poster_url and detail_logo:
                j.poster_url = detail_logo
            return j

        to_enrich = candidates[:25]
        with ThreadPoolExecutor(max_workers=6) as pool:
            enriched = list(pool.map(_enrich, to_enrich))
        candidates = [j for j in (enriched + candidates[25:]) if classify_and_filter_job(j)]

    return candidates


# =======================================================
# SOURCE 2: GREENHOUSE OFFICIAL PUBLIC BOARDS API
# =======================================================

def _fetch_single_greenhouse_board(board_tuple: Tuple[str, str]) -> List[JobListing]:
    company_name, board_token = board_tuple
    board_results: List[JobListing] = []
    url = f"https://boards-api.greenhouse.io/v1/boards/{board_token}/jobs?content=true"
    r = _request_with_retry(url, timeout=8)
    if not r or r.status_code != 200:
        return board_results
    for item in r.json().get("jobs", []):
        loc_name = _clean_text((item.get("location") or {}).get("name", ""))
        content_html = item.get("content", "")
        desc_text = _clean_text(BeautifulSoup(content_html, "html.parser").get_text(" ", strip=True))[:1800]
        abs_url = item.get("absolute_url", "")
        job = JobListing(
            title=_clean_text(item.get("title", "")),
            company=company_name,
            location=loc_name,
            description=desc_text,
            apply_url=abs_url,
            original_url=abs_url,
            source=f"Greenhouse ({company_name})",
            platform_job_id=str(item.get("id", "")),
            posted_date=(item.get("updated_at") or "")[:10],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            board_results.append(filtered)
    return board_results


def fetch_greenhouse_jobs() -> List[JobListing]:
    results: List[JobListing] = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        for batch in pool.map(_fetch_single_greenhouse_board, GREENHOUSE_BOARDS):
            results.extend(batch)
    return results


# =======================================================
# SOURCE 3: LEVER OFFICIAL PUBLIC POSTINGS API
# =======================================================

def _fetch_single_lever_board(board_tuple: Tuple[str, str]) -> List[JobListing]:
    company_name, slug = board_tuple
    board_results: List[JobListing] = []
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    r = _request_with_retry(url, timeout=8)
    if not r or r.status_code != 200:
        return board_results
    payload = r.json()
    if not isinstance(payload, list):
        return board_results
    for item in payload:
        cats = item.get("categories") or {}
        loc_name = _clean_text(cats.get("location") or "")
        workplace = _clean_text(item.get("workplaceType") or "")
        if workplace.lower() in ("remote", "hybrid") and workplace.lower() not in loc_name.lower():
            loc_name = f"{loc_name} ({workplace})".strip() if loc_name else workplace
        desc_text = _clean_text(item.get("descriptionPlain") or item.get("additionalPlain") or "")[:1800]
        hosted = item.get("hostedUrl") or ""
        apply_u = item.get("applyUrl") or hosted
        created_ms = item.get("createdAt")
        posted = time.strftime("%Y-%m-%d", time.gmtime(created_ms / 1000)) if created_ms else ""
        job = JobListing(
            title=_clean_text(item.get("text", "")),
            company=company_name,
            location=loc_name,
            description=desc_text,
            apply_url=apply_u,
            original_url=hosted or apply_u,
            source=f"Lever ({company_name})",
            platform_job_id=str(item.get("id", "")),
            posted_date=posted,
            raw_tags=[t for t in (cats.get("team"), cats.get("department")) if t],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            board_results.append(filtered)
    return board_results


def fetch_lever_jobs() -> List[JobListing]:
    results: List[JobListing] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for batch in pool.map(_fetch_single_lever_board, LEVER_BOARDS):
            results.extend(batch)
    return results


# =======================================================
# SOURCE 4: REMOTIVE PUBLIC API
# =======================================================

def fetch_remotive_jobs(limit_per_cat: int = 25) -> List[JobListing]:
    endpoints = [
        f"https://remotive.com/api/remote-jobs?category=software-dev&limit={limit_per_cat}",
        f"https://remotive.com/api/remote-jobs?category=data&limit={limit_per_cat}",
    ]
    results: List[JobListing] = []
    for url in endpoints:
        r = _request_with_retry(url, timeout=8)
        if not r or r.status_code != 200:
            continue
        for item in r.json().get("jobs", []):
            desc_text = _clean_text(BeautifulSoup(item.get("description", ""), "html.parser").get_text(" ", strip=True))[:1800]
            loc = item.get("candidate_required_location") or "Remote"
            salary = _clean_text(item.get("salary")) or "Not disclosed"
            job = JobListing(
                title=_clean_text(item.get("title", "")),
                company=_clean_text(item.get("company_name", "")),
                location=f"Remote ({loc})",
                salary=salary,
                description=desc_text,
                apply_url=item.get("url", ""),
                original_url=item.get("url", ""),
                source="Remotive",
                platform_job_id=str(item.get("id", "")),
                posted_date=(item.get("publication_date") or "")[:10],
                poster_url=_valid_image_url(item.get("company_logo", "")),
                raw_tags=item.get("tags") or [],
            )
            filtered = classify_and_filter_job(job)
            if filtered:
                results.append(filtered)
    return results


# =======================================================
# SOURCE 5: REMOTEOK PUBLIC API
# =======================================================

def fetch_remoteok_jobs(limit: int = 40) -> List[JobListing]:
    results: List[JobListing] = []
    r = _request_with_retry("https://remoteok.com/api", timeout=8)
    if not r or r.status_code != 200:
        return results
    items = r.json()
    for item in items[1:limit + 1]:
        if not isinstance(item, dict):
            continue
        loc = _clean_text(item.get("location", ""))
        if not loc:
            continue
        s_min, s_max = item.get("salary_min"), item.get("salary_max")
        salary = f"${s_min:,} - ${s_max:,}/yr" if (s_min and s_max) else "Not disclosed"
        desc_text = _clean_text(BeautifulSoup(item.get("description", ""), "html.parser").get_text(" ", strip=True))[:1800]
        orig = item.get("url") or ""
        apply_u = item.get("apply_url") or orig
        job = JobListing(
            title=_clean_text(item.get("position", "")),
            company=_clean_text(item.get("company", "")),
            location=f"Remote ({loc})",
            salary=salary,
            description=desc_text,
            apply_url=apply_u,
            original_url=orig or apply_u,
            source="RemoteOK",
            platform_job_id=str(item.get("id", "")),
            posted_date=(item.get("date") or "")[:10],
            poster_url=_valid_image_url(item.get("company_logo", "")),
            raw_tags=item.get("tags") or [],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            results.append(filtered)
    return results


# =======================================================
# SOURCE 6: ARBEITNOW PUBLIC API
# =======================================================

def fetch_arbeitnow_jobs(limit: int = 40) -> List[JobListing]:
    results: List[JobListing] = []
    r = _request_with_retry("https://www.arbeitnow.com/api/job-board-api", timeout=8)
    if not r or r.status_code != 200:
        return results
    for item in r.json().get("data", [])[:limit]:
        if not item.get("remote"):
            continue
        loc = _clean_text(item.get("location", ""))
        desc_text = _clean_text(BeautifulSoup(item.get("description", ""), "html.parser").get_text(" ", strip=True))[:1800]
        combined_loc = f"{loc} {desc_text[:400]}".lower()
        if "india" not in combined_loc and "worldwide" not in combined_loc and "anywhere" not in combined_loc:
            continue
        created_ts = item.get("created_at")
        posted = time.strftime("%Y-%m-%d", time.gmtime(created_ts)) if isinstance(created_ts, (int, float)) else ""
        job = JobListing(
            title=_clean_text(item.get("title", "")),
            company=_clean_text(item.get("company_name", "")),
            location=f"Remote ({loc or 'Worldwide'})",
            description=desc_text,
            apply_url=item.get("url", ""),
            original_url=item.get("url", ""),
            source="Arbeitnow",
            platform_job_id=str(item.get("slug", "")),
            posted_date=posted,
            raw_tags=item.get("tags") or [],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            results.append(filtered)
    return results


# =======================================================
# SOURCE 7: WEWORKREMOTELY RSS
# =======================================================

def fetch_weworkremotely_jobs() -> List[JobListing]:
    feeds = [
        "https://weworkremotely.com/categories/remote-programming-jobs.rss",
        "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
    ]
    results: List[JobListing] = []
    for url in feeds:
        r = _request_with_retry(url, timeout=8)
        if not r or r.status_code != 200:
            continue
        try:
            soup = BeautifulSoup(r.text, "xml")
        except Exception:
            soup = BeautifulSoup(r.text, "html.parser")
        for it in soup.find_all("item")[:25]:
            raw_title = _clean_text(it.title.text if it.title else "")
            if ":" in raw_title:
                company, title = [p.strip() for p in raw_title.split(":", 1)]
            else:
                company, title = "Remote Company", raw_title
            region = _clean_text(it.find("region").text if it.find("region") else "Anywhere")
            link = _clean_text(it.link.text if it.link else "")
            pub = _clean_text(it.pubDate.text if it.pubDate else "")[:16]
            desc_html = it.description.text if it.description else ""
            desc_text = _clean_text(BeautifulSoup(desc_html, "html.parser").get_text(" ", strip=True))[:1800]
            job = JobListing(
                title=title,
                company=company,
                location=f"Remote ({region})",
                description=desc_text,
                apply_url=link,
                original_url=link,
                source="WeWorkRemotely",
                platform_job_id=link.rsplit("/", 1)[-1],
                posted_date=pub,
            )
            filtered = classify_and_filter_job(job)
            if filtered:
                results.append(filtered)
    return results


# =======================================================
# SOURCE 8: HIMALAYAS PUBLIC API
# =======================================================

def fetch_himalayas_jobs(limit: int = 30) -> List[JobListing]:
    results: List[JobListing] = []
    r = _request_with_retry(f"https://himalayas.app/jobs/api?limit={limit}", timeout=8)
    if not r or r.status_code != 200:
        return results
    for item in r.json().get("jobs", []):
        locs = item.get("locationRestrictions") or []
        loc_str = ", ".join(locs) if locs else "Worldwide"
        s_min, s_max = item.get("minSalary"), item.get("maxSalary")
        cur = item.get("currency") or "USD"
        salary = f"{cur} {s_min:,} - {s_max:,}" if (s_min and s_max) else "Not disclosed"
        desc_text = _clean_text(BeautifulSoup(item.get("description") or item.get("excerpt") or "", "html.parser").get_text(" ", strip=True))[:1800]
        orig = item.get("guid") or ""
        apply_u = item.get("applicationLink") or orig
        pub_ts = item.get("pubDate")
        posted = time.strftime("%Y-%m-%d", time.gmtime(pub_ts)) if isinstance(pub_ts, (int, float)) else ""
        job = JobListing(
            title=_clean_text(item.get("title", "")),
            company=_clean_text(item.get("companyName", "")),
            location=f"Remote ({loc_str})",
            salary=salary,
            description=desc_text,
            apply_url=apply_u,
            original_url=orig or apply_u,
            source="Himalayas",
            platform_job_id=str(item.get("guid", "")).rsplit("/", 1)[-1],
            posted_date=posted,
            poster_url=_valid_image_url(item.get("companyLogo", "")),
            raw_tags=item.get("categories") or [],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            results.append(filtered)
    return results


# =======================================================
# SOURCE 9: JOBICY PUBLIC API
# =======================================================

def fetch_jobicy_jobs(count: int = 30) -> List[JobListing]:
    results: List[JobListing] = []
    r = _request_with_retry(f"https://jobicy.com/api/v2/remote-jobs?count={count}", timeout=8)
    if not r or r.status_code != 200:
        return results
    for item in r.json().get("jobs", []):
        geo = _clean_text(item.get("jobGeo", "")) or "Anywhere"
        s_min, s_max = item.get("salaryMin"), item.get("salaryMax")
        cur = item.get("salaryCurrency") or "USD"
        salary = f"{cur} {s_min} - {s_max}" if (s_min and s_max) else "Not disclosed"
        desc_text = _clean_text(BeautifulSoup(item.get("jobDescription") or item.get("jobExcerpt") or "", "html.parser").get_text(" ", strip=True))[:1800]
        job = JobListing(
            title=_clean_text(item.get("jobTitle", "")),
            company=_clean_text(item.get("companyName", "")),
            location=f"Remote ({geo})",
            salary=salary,
            description=desc_text,
            apply_url=item.get("url", ""),
            original_url=item.get("url", ""),
            source="Jobicy",
            platform_job_id=str(item.get("id", "")),
            posted_date=(item.get("pubDate") or "")[:10],
            poster_url=_valid_image_url(item.get("companyLogo", "")),
            raw_tags=item.get("jobIndustry") or [],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            results.append(filtered)
    return results


# =======================================================
# SOURCE 10: FRESHERSWORLD (AHMEDABAD, GANDHINAGAR, REMOTE)
# =======================================================

FRESHERSWORLD_FEEDS = [
    "https://www.freshersworld.com/jobs/jobsearch/ai-ml-jobs-in-ahmedabad",
    "https://www.freshersworld.com/jobs/jobsearch/python-developer-jobs-in-ahmedabad",
    "https://www.freshersworld.com/jobs/jobsearch/full-stack-developer-jobs-in-ahmedabad",
    "https://www.freshersworld.com/jobs/jobsearch/react-developer-jobs-in-ahmedabad",
    "https://www.freshersworld.com/jobs/jobsearch/dot-net-developer-jobs-in-ahmedabad",
    "https://www.freshersworld.com/jobs/jobsearch/php-developer-jobs-in-ahmedabad",
    "https://www.freshersworld.com/jobs/jobsearch/software-developer-jobs-in-ahmedabad",
    "https://www.freshersworld.com/jobs/jobsearch/software-developer-jobs-in-gandhinagar",
    "https://www.freshersworld.com/jobs/jobsearch/python-developer-jobs-in-gandhinagar",
]


def fetch_freshersworld_jobs() -> List[JobListing]:
    results: List[JobListing] = []
    seen = set()
    for url in FRESHERSWORLD_FEEDS:
        r = _request_with_retry(url, timeout=8)
        if not r or r.status_code != 200:
            continue
        soup = BeautifulSoup(r.text, "html.parser")
        for card in soup.select(".job-container"):
            classes = card.get("class") or []
            if "archive_job" in classes:
                continue
            title_el = card.select_one(".wrap-title, .seo_title, h3, .latest-jobs-title")
            comp_el = card.select_one(".company-name, .latest-jobs-company-name")
            loc_el = card.select_one(".job-location, .location-name")
            disp_url = card.get("job_display_url") or ""
            job_id = str(card.get("job_id") or "")
            if not title_el or not comp_el or not disp_url or disp_url in seen:
                continue
            title = _clean_text(title_el.get_text(" ", strip=True)).removesuffix("Less").strip()
            company = _clean_text(comp_el.get_text(" ", strip=True))
            location = _clean_text(loc_el.get_text(" ", strip=True)) if loc_el else "Ahmedabad"
            desc = _clean_text(card.get_text(" ", strip=True))[:1000]
            job = JobListing(
                title=title,
                company=company,
                location=location,
                description=desc,
                apply_url=disp_url,
                original_url=disp_url,
                source="Freshersworld",
                platform_job_id=job_id,
                is_fresher=True,
            )
            filtered = classify_and_filter_job(job)
            if filtered:
                seen.add(disp_url)
                results.append(filtered)
    return results


# =======================================================
# SOURCE 11: SMARTRECRUITERS PUBLIC INDIA MNC API
# =======================================================

def _fetch_single_smartrecruiters_board(board_tuple: Tuple[str, str]) -> List[JobListing]:
    company_name, slug = board_tuple
    board_results: List[JobListing] = []
    url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?country=in&limit=30"
    r = _request_with_retry(url, timeout=8)
    if not r or r.status_code != 200:
        return board_results
    for item in r.json().get("content", []):
        loc_obj = item.get("location") or {}
        full_loc = _clean_text(loc_obj.get("fullLocation") or loc_obj.get("city") or "")
        if loc_obj.get("remote"):
            full_loc = f"{full_loc} (Remote)".strip() if full_loc else "Remote (India)"
        elif loc_obj.get("hybrid"):
            full_loc = f"{full_loc} (Hybrid)".strip() if full_loc else "Hybrid (India)"
        pid = str(item.get("id") or "")
        posting_url = f"https://jobs.smartrecruiters.com/{slug}/{pid}" if pid else ""
        job = JobListing(
            title=_clean_text(item.get("name", "")),
            company=company_name,
            location=full_loc,
            description=_clean_text((item.get("department") or {}).get("label", "")),
            apply_url=posting_url,
            original_url=posting_url,
            source=f"SmartRecruiters ({company_name})",
            platform_job_id=pid,
            posted_date=(item.get("releasedDate") or "")[:10],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            board_results.append(filtered)
    return board_results


def fetch_smartrecruiters_jobs() -> List[JobListing]:
    results: List[JobListing] = []
    with ThreadPoolExecutor(max_workers=3) as pool:
        for batch in pool.map(_fetch_single_smartrecruiters_board, SMARTRECRUITERS_BOARDS):
            results.extend(batch)
    return results


# =======================================================
# SOURCE 12: ASHBY PUBLIC JOB BOARDS API
# =======================================================

def _fetch_single_ashby_board(board_tuple: Tuple[str, str]) -> List[JobListing]:
    company_name, slug = board_tuple
    board_results: List[JobListing] = []
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    r = _request_with_retry(url, timeout=8)
    if not r or r.status_code != 200:
        return board_results
    for item in r.json().get("jobs", []):
        if item.get("isListed") is False:
            continue
        loc = _clean_text(item.get("location") or "")
        if item.get("isRemote") and "remote" not in loc.lower():
            loc = f"Remote ({loc})" if loc else ""
        desc = _clean_text(item.get("descriptionPlain") or "")[:1800]
        job_url = item.get("jobUrl") or item.get("applyUrl") or ""
        apply_u = item.get("applyUrl") or job_url
        job = JobListing(
            title=_clean_text(item.get("title", "")),
            company=company_name,
            location=loc,
            description=desc,
            apply_url=apply_u,
            original_url=job_url,
            source=f"Ashby ({company_name})",
            platform_job_id=str(item.get("id", "")),
            posted_date=(item.get("publishedAt") or "")[:10],
            raw_tags=[t for t in (item.get("department"), item.get("team")) if t],
        )
        filtered = classify_and_filter_job(job)
        if filtered:
            board_results.append(filtered)
    return board_results


def fetch_ashby_jobs() -> List[JobListing]:
    results: List[JobListing] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for batch in pool.map(_fetch_single_ashby_board, ASHBY_BOARDS):
            results.extend(batch)
    return results


# =======================================================
# UNIFIED AGGREGATOR WITH SOURCE DIAGNOSTICS & LINK CHECK
# =======================================================

def fetch_all_jobs_with_report(
    enrich_internshala: bool = True,
    verify_links: Optional[bool] = None,
) -> Tuple[List[JobListing], Dict[str, Dict[str, Any]]]:
    """
    Aggregates Track 1 & Track 2 jobs across all connected public sources.
    Recovers cleanly if any single source fails, and optionally verifies application URLs.
    Returns (deduplicated_jobs, source_report).
    """
    if verify_links is None:
        verify_links = config.JOB_VERIFY_LINKS

    source_runners = [
        ("Internshala", lambda: fetch_internshala_listings(enrich_details=enrich_internshala)),
        ("Greenhouse", fetch_greenhouse_jobs),
        ("Lever", fetch_lever_jobs),
        ("SmartRecruiters", fetch_smartrecruiters_jobs),
        ("Ashby", fetch_ashby_jobs),
        ("Remotive", fetch_remotive_jobs),
        ("RemoteOK", fetch_remoteok_jobs),
        ("Arbeitnow", fetch_arbeitnow_jobs),
        ("WeWorkRemotely", fetch_weworkremotely_jobs),
        ("Himalayas", fetch_himalayas_jobs),
        ("Jobicy", fetch_jobicy_jobs),
        ("Freshersworld", fetch_freshersworld_jobs),
    ]

    all_jobs: List[JobListing] = []
    seen_uids = set()
    source_report: Dict[str, Dict[str, Any]] = {}
    raw_batches: List[Tuple[str, List[JobListing]]] = []

    pool = ThreadPoolExecutor(max_workers=6)
    future_map = {pool.submit(runner): src_name for src_name, runner in source_runners}
    timed_out = False
    try:
        for fut in as_completed(future_map, timeout=60):
            src_name = future_map[fut]
            try:
                batch = fut.result()
                raw_batches.append((src_name, batch))
                source_report[src_name] = {"status": "ok", "count": 0}
            except Exception as e:
                logger.warning(f"Source '{src_name}' failed safely: {e}")
                source_report[src_name] = {"status": "error", "count": 0, "error": str(e)}
    except TimeoutError:
        timed_out = True
        for fut, src_name in future_map.items():
            if src_name not in source_report:
                fut.cancel()
                logger.warning(f"Source '{src_name}' timed out after 60s.")
                source_report[src_name] = {"status": "timeout", "count": 0, "error": "timeout"}
    finally:
        pool.shutdown(wait=not timed_out, cancel_futures=timed_out)

    deduped_candidates: List[Tuple[str, JobListing]] = []
    for src_name, batch in raw_batches:
        for job in batch:
            if not job.job_uid:
                job.compute_uid()
            if job.job_uid not in seen_uids:
                seen_uids.add(job.job_uid)
                deduped_candidates.append((src_name, job))

    if verify_links and deduped_candidates:
        unique_urls = list({j.apply_url for _, j in deduped_candidates if j.apply_url})
        url_results: Dict[str, bool] = {}
        with ThreadPoolExecutor(max_workers=8) as pool:
            fmap = {pool.submit(verify_application_url, u, None): u for u in unique_urls}
            for fut in as_completed(fmap):
                u = fmap[fut]
                try:
                    url_results[u] = fut.result()
                except Exception:
                    url_results[u] = False
        for src_name, job in deduped_candidates:
            if url_results.get(job.apply_url, False):
                all_jobs.append(job)
                source_report[src_name]["count"] += 1
    else:
        for src_name, job in deduped_candidates:
            all_jobs.append(job)
            source_report[src_name]["count"] += 1

    logger.info(
        f"Job scan collected {len(all_jobs)} verified eligible jobs "
        f"(Full Stack: {sum(1 for j in all_jobs if j.track == 'full_stack')}, "
        f"AI/ML: {sum(1 for j in all_jobs if j.track == 'ai_ml')})."
    )
    return all_jobs, source_report


def fetch_all_jobs(enrich_internshala: bool = True) -> List[JobListing]:
    """Convenience wrapper returning only the job list."""
    jobs, _ = fetch_all_jobs_with_report(enrich_internshala=enrich_internshala)
    return jobs
