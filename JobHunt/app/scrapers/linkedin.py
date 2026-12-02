from __future__ import annotations

import hashlib
import logging
import os
import re
from datetime import datetime, timedelta
from urllib.parse import quote_plus, urljoin

from app.models import Job, Profile

logger = logging.getLogger(__name__)

LINKEDIN_BASE = "https://www.linkedin.com"


def _make_id(title: str, company: str, url: str) -> str:
    key = f"linkedin|{title}|{company}|{url}".lower().strip()
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def _search_urls(profile: Profile) -> list[str]:
    queries = (profile.search_queries or ["Automation Test Engineer"])[:4]
    # f_TPR=r604800 → past 7 days (604,800 seconds); f_WT=2 → remote
    urls: list[str] = []
    for q in queries:
        encoded = quote_plus(q)
        urls.append(
            f"{LINKEDIN_BASE}/jobs/search/?keywords={encoded}"
            f"&location={quote_plus('Bengaluru, Karnataka, India')}"
            f"&f_TPR=r604800&geoId=105214831&position=1&pageNum=0"
        )
        urls.append(
            f"{LINKEDIN_BASE}/jobs/search/?keywords={encoded}"
            f"&location={quote_plus('India')}"
            f"&f_TPR=r604800&f_WT=2&position=1&pageNum=0"
        )
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        if u not in seen:
            seen.add(u)
            out.append(u)
    return out


def _parse_relative_time(text: str) -> datetime | None:
    t = (text or "").strip().lower()
    now = datetime.utcnow()
    if not t:
        return None
    if "just now" in t or "moment" in t:
        return now - timedelta(minutes=5)
    m = re.search(r"(\d+)\s*(minute|hour|day|week|month)", t)
    if not m:
        if "today" in t:
            return now - timedelta(hours=6)
        if "yesterday" in t:
            return now - timedelta(hours=20)
        return None
    n = int(m.group(1))
    unit = m.group(2)
    if unit.startswith("minute"):
        return now - timedelta(minutes=n)
    if unit.startswith("hour"):
        return now - timedelta(hours=n)
    if unit.startswith("day"):
        return now - timedelta(days=n)
    if unit.startswith("week"):
        return now - timedelta(weeks=n)
    if unit.startswith("month"):
        return now - timedelta(days=30 * n)
    return None


def _location_ok(location: str, title: str, profile: Profile) -> bool:
    blob = f"{location} {title}".lower()
    if "remote" in blob or "work from home" in blob or "wfh" in blob:
        return True
    for loc in profile.locations:
        if loc.lower() in blob:
            return True
    # Public LinkedIn sometimes omits city; keep India-wide remote-ish results
    if not location.strip():
        return True
    return False


async def fetch_linkedin_jobs(profile: Profile) -> list[Job]:
    if os.getenv("SKIP_LINKEDIN", "").strip().lower() in {"1", "true", "yes"}:
        logger.info("SKIP_LINKEDIN set; skipping LinkedIn fetch")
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

    jobs: list[Job] = []
    seen: set[str] = set()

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

        for url in urls:
            try:
                logger.info("LinkedIn navigating: %s", url)
                await page.goto(url, wait_until="domcontentloaded", timeout=60000)
                await page.wait_for_timeout(3000)
                await page.mouse.wheel(0, 2500)
                await page.wait_for_timeout(1500)

                cards = page.locator(
                    "div.base-card, li.jobs-search-results__list-item, "
                    "div.job-search-card, ul.jobs-search__results-list > li"
                )
                count = await cards.count()
                if count == 0:
                    # Guest layout fallback
                    cards = page.locator("div.base-search-card")
                    count = await cards.count()

                logger.info("LinkedIn cards found: %d", count)
                for i in range(min(count, 40)):
                    card = cards.nth(i)
                    try:
                        title_el = card.locator(
                            "h3.base-search-card__title, h3.base-card__title, "
                            "a.base-card__full-link, .job-search-card__title"
                        ).first
                        title = (await title_el.inner_text()).strip() if await title_el.count() else ""
                        if not title:
                            continue

                        company_el = card.locator(
                            "h4.base-search-card__subtitle, h4.base-card__subtitle, "
                            ".job-search-card__subtitle, a.hidden-nested-link"
                        ).first
                        company = (
                            (await company_el.inner_text()).strip()
                            if await company_el.count()
                            else ""
                        )

                        loc_el = card.locator(
                            "span.job-search-card__location, "
                            ".base-search-card__metadata, "
                            ".job-search-card__metadata"
                        ).first
                        location = (
                            (await loc_el.inner_text()).strip()
                            if await loc_el.count()
                            else ""
                        )
                        # Location often includes time on same line — split
                        location_line = location.split("\n")[0].strip()

                        link_el = card.locator("a.base-card__full-link, a.base-card__full-link").first
                        if not await link_el.count():
                            link_el = card.locator("a").first
                        href = await link_el.get_attribute("href") if await link_el.count() else ""
                        if href and not href.startswith("http"):
                            href = urljoin(LINKEDIN_BASE, href)
                        # Strip tracking query for stable ids
                        clean_url = href.split("?")[0] if href else ""

                        time_el = card.locator("time").first
                        posted_at = None
                        if await time_el.count():
                            dt_attr = await time_el.get_attribute("datetime")
                            if dt_attr:
                                try:
                                    posted_at = datetime.fromisoformat(
                                        dt_attr.replace("Z", "+00:00")
                                    ).replace(tzinfo=None)
                                except ValueError:
                                    posted_at = None
                            if not posted_at:
                                posted_at = _parse_relative_time(await time_el.inner_text())

                        if posted_at and posted_at < cutoff:
                            continue
                        if not _location_ok(location_line, title, profile):
                            continue

                        is_remote = any(
                            w in f"{location_line} {title}".lower()
                            for w in ("remote", "work from home", "wfh")
                        )
                        job_id = _make_id(title, company, clean_url or href or title)
                        if job_id in seen:
                            continue
                        seen.add(job_id)

                        jobs.append(
                            Job(
                                id=job_id,
                                title=title,
                                company=company,
                                location=location_line or ("Remote" if is_remote else "Bangalore"),
                                source="linkedin",
                                url=href or clean_url,
                                apply_url=href or clean_url,
                                description="",
                                posted_at=posted_at or datetime.utcnow(),
                                is_remote=is_remote,
                            )
                        )
                    except Exception as exc:
                        logger.debug("LinkedIn card parse error: %s", exc)
            except Exception as exc:
                logger.warning("LinkedIn page failed %s: %s", url, exc)

        await browser.close()

    logger.info("LinkedIn returned %d jobs after filters", len(jobs))
    return jobs
