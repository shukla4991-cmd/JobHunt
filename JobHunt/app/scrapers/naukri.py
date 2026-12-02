from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime, timedelta
from urllib.parse import quote_plus

from app.models import Job, Profile

logger = logging.getLogger(__name__)

NAUKRI_BASE = "https://www.naukri.com"


def _slug(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return s or "jobs"


def _search_urls(profile: Profile) -> list[str]:
    queries = (profile.search_queries or ["automation testing selenium"])[:3]
    exp = profile.experience_years
    urls: list[str] = []
    for q in queries:
        slug = _slug(q)
        urls.append(
            f"{NAUKRI_BASE}/{slug}-jobs-in-bangalore"
            f"?k={quote_plus(q)}&l=bangalore&experience={exp}&jobAge=1"
        )
        urls.append(
            f"{NAUKRI_BASE}/{slug}-jobs"
            f"?k={quote_plus(q)}&wfhType=2&experience={exp}&jobAge=1"
        )
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _parse_posted(job: dict) -> datetime | None:
    for key in ("createdDate", "postedDate", "jobPostDate", "createdDateTime"):
        raw = job.get(key)
        if not raw:
            continue
        if isinstance(raw, (int, float)):
            ts = raw / 1000 if raw > 1e12 else raw
            try:
                return datetime.utcfromtimestamp(ts)
            except (OverflowError, OSError, ValueError):
                continue
        text = str(raw)
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d",
            "%d-%m-%Y",
        ):
            try:
                return datetime.strptime(text[:19], fmt)
            except ValueError:
                continue

    footer = " ".join(
        str(x.get("label") or x) if isinstance(x, dict) else str(x)
        for x in (job.get("footerPlaceholderLabel") or job.get("footerPlaceholders") or [])
    ).lower()
    if not footer:
        placeholders = job.get("placeholders") or []
        footer = " ".join(
            str(p.get("label") or "") for p in placeholders if isinstance(p, dict)
        ).lower()

    now = datetime.utcnow()
    if "hour" in footer or "minute" in footer or "few hours" in footer or "just now" in footer:
        return now - timedelta(hours=1)
    m = re.search(r"(\d+)\s*day", footer)
    if m:
        return now - timedelta(days=int(m.group(1)))
    if "today" in footer:
        return now - timedelta(hours=6)
    if "1 day" in footer or "one day" in footer:
        return now - timedelta(hours=20)
    return None


def _make_id(title: str, company: str, jd_url: str) -> str:
    key = f"naukri|{title}|{company}|{jd_url}".lower().strip()
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def _normalize_job(detail: dict, cutoff: datetime) -> Job | None:
    title = (detail.get("title") or detail.get("jobTitle") or "").strip()
    if not title:
        return None

    company = (
        detail.get("companyName")
        or detail.get("company")
        or ""
    )
    if isinstance(company, dict):
        company = company.get("name") or ""

    placeholders = detail.get("placeholders") or []
    location_bits = []
    for p in placeholders:
        if not isinstance(p, dict):
            continue
        typ = (p.get("type") or "").lower()
        label = p.get("label") or ""
        if typ in {"location", "places", "place"} or "bangalore" in label.lower() or "remote" in label.lower():
            location_bits.append(label)
    location = ", ".join(location_bits)
    if not location:
        loc = detail.get("jobLocation") or detail.get("location") or detail.get("place")
        if isinstance(loc, list):
            location = ", ".join(str(x) for x in loc)
        elif loc:
            location = str(loc)

    jd_url = detail.get("jdURL") or detail.get("jobUrl") or detail.get("staticUrl") or ""
    if jd_url and not jd_url.startswith("http"):
        jd_url = f"{NAUKRI_BASE}/{jd_url.lstrip('/')}"

    job_id = detail.get("jobId") or detail.get("id") or ""
    if not jd_url and job_id:
        jd_url = f"{NAUKRI_BASE}/job-listings-{job_id}"

    description = detail.get("jobDescription") or detail.get("description") or ""
    if isinstance(description, dict):
        description = description.get("text") or str(description)
    description = re.sub(r"<[^>]+>", " ", str(description))
    description = re.sub(r"\s+", " ", description).strip()

    posted_at = _parse_posted(detail)
    if posted_at and posted_at < cutoff:
        return None

    is_remote = any(
        w in (location + " " + title).lower()
        for w in ("remote", "work from home", "wfh", "hybrid")
    )

    loc_l = location.lower()
    if location and not (
        is_remote
        or "bangalore" in loc_l
        or "bengaluru" in loc_l
        or "india" in loc_l
    ):
        blob = f"{title} {description[:400]}".lower()
        if "remote" not in blob and "wfh" not in blob:
            return None

    return Job(
        id=_make_id(title, str(company), jd_url or str(job_id)),
        title=title,
        company=str(company),
        location=location or ("Remote" if is_remote else "Bangalore"),
        source="naukri",
        posted_at=posted_at,
        url=jd_url,
        apply_url=jd_url,
        description=description,
        is_remote=is_remote,
        raw=detail,
    )


async def fetch_naukri_jobs(profile: Profile) -> list[Job]:
    if os.getenv("SKIP_NAUKRI", "").strip().lower() in {"1", "true", "yes"}:
        logger.info("SKIP_NAUKRI set; skipping Naukri fetch")
        return []

    try:
        from playwright.async_api import async_playwright
    except ImportError:
        logger.error(
            "playwright not installed; run: pip install playwright && playwright install chromium"
        )
        return []

    cutoff = datetime.utcnow() - timedelta(hours=profile.freshness_hours)
    urls = _search_urls(profile)
    headless = os.getenv("SCRAPER_HEADLESS", "true").lower() not in {"0", "false", "no"}

    captured: list[dict] = []
    seen_job_keys: set[str] = set()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            locale="en-IN",
            viewport={"width": 1365, "height": 900},
        )
        page = await context.new_page()

        async def on_response(response):
            try:
                if "jobapi/v3/search" not in response.url:
                    return
                if response.status != 200:
                    return
                data = await response.json()
                details = data.get("jobDetails") or data.get("jobs") or []
                for d in details:
                    if not isinstance(d, dict):
                        continue
                    key = str(d.get("jobId") or d.get("id") or d.get("jdURL") or id(d))
                    if key in seen_job_keys:
                        continue
                    seen_job_keys.add(key)
                    captured.append(d)
            except Exception as exc:
                logger.debug("Failed parsing Naukri response: %s", exc)

        page.on("response", on_response)

        for url in urls:
            try:
                logger.info("Naukri navigating: %s", url)
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(3500)
                await page.mouse.wheel(0, 2000)
                await page.wait_for_timeout(1500)
            except Exception as exc:
                logger.warning("Naukri page failed %s: %s", url, exc)

        await browser.close()

    jobs: list[Job] = []
    seen_ids: set[str] = set()
    for detail in captured:
        job = _normalize_job(detail, cutoff)
        if not job or job.id in seen_ids:
            continue
        seen_ids.add(job.id)
        jobs.append(job)

    logger.info("Naukri returned %d jobs after filters", len(jobs))
    return jobs
