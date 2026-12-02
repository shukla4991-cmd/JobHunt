from __future__ import annotations

import asyncio
import logging

from app.db import init_db, upsert_jobs
from app.models import Job, Profile
from app.profile import load_profile
from app.ranker import rank_jobs
from app.scrapers import fetch_linkedin_jobs, fetch_naukri_jobs

logger = logging.getLogger(__name__)


async def fetch_all(profile: Profile | None = None) -> list[Job]:
    profile = profile or load_profile()
    init_db()

    linkedin_task = asyncio.create_task(fetch_linkedin_jobs(profile))
    naukri_task = asyncio.create_task(fetch_naukri_jobs(profile))
    results = await asyncio.gather(linkedin_task, naukri_task, return_exceptions=True)

    combined: list[Job] = []
    for result in results:
        if isinstance(result, Exception):
            logger.exception("Source fetch failed: %s", result)
            continue
        combined.extend(result)

    logger.info("Scraped %d raw jobs; ranking…", len(combined))
    ranked = await rank_jobs(combined, profile)
    upsert_jobs(ranked, preserve_status=True)
    logger.info("Stored %d ranked jobs", len(ranked))
    return ranked
