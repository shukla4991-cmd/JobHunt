from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime

import httpx

from app.models import Job, Profile

logger = logging.getLogger(__name__)

DEEPSEEK_URL = "https://api.deepseek.com/chat/completions"
BATCH_SIZE = 8


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def _dedupe_key(job: Job) -> str:
    title = re.sub(r"[^a-z0-9]+", "", _norm(job.title))
    company = re.sub(r"[^a-z0-9]+", "", _norm(job.company))
    return f"{title}|{company}"


def _heuristic_score(job: Job, profile: Profile) -> Job:
    """Fallback scorer when DeepSeek is unavailable."""
    blob = _norm(f"{job.title}\n{job.company}\n{job.location}\n{job.description}")
    hits = []
    for skill in profile.skills:
        s = skill.lower().strip()
        if s and (s in blob or re.search(rf"\b{re.escape(s)}\b", blob)):
            hits.append(skill)

    skill_score = 0.0
    if profile.skills:
        skill_score = min(50.0, (len(hits) / len(profile.skills)) * 50.0 + min(10.0, len(hits) * 2))

    title_boost = 0.0
    t = _norm(job.title)
    for wanted in profile.titles:
        w = _norm(wanted)
        if w and w in t:
            title_boost = max(title_boost, 25.0)
    for kw in ("automation", "sdet", "qa", "test engineer", "playwright", "selenium"):
        if kw in t:
            title_boost = max(title_boost, 10.0)

    loc_boost = 0.0
    loc_blob = f"{_norm(job.location)} {t}"
    if job.is_remote or "remote" in loc_blob or "wfh" in loc_blob:
        loc_boost = 15.0
    for place in profile.locations:
        if place.lower() in loc_blob:
            loc_boost = max(loc_boost, 15.0)

    total = skill_score + title_boost + loc_boost
    job.skills_matched = hits
    job.match_score = round(max(0.0, min(100.0, total)), 1)
    job.match_reason = (
        f"Heuristic: skills={', '.join(hits[:5]) or 'none'}; "
        f"title/location signals applied"
    )
    return job


def _profile_prompt(profile: Profile) -> str:
    return (
        f"Candidate: {profile.name}\n"
        f"Experience: {profile.experience_years} years "
        f"(prefer {profile.experience_min}-{profile.experience_max})\n"
        f"Skills: {', '.join(profile.skills)}\n"
        f"Target titles: {', '.join(profile.titles)}\n"
        f"Locations: {', '.join(profile.locations)}\n"
    )


def _extract_json(text: str) -> list[dict]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"\[.*\]", text, re.DOTALL)
        if not m:
            return []
        try:
            data = json.loads(m.group(0))
        except json.JSONDecodeError:
            return []
    if isinstance(data, dict) and "results" in data:
        data = data["results"]
    return data if isinstance(data, list) else []


async def _score_batch_deepseek(
    jobs: list[Job],
    profile: Profile,
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
) -> None:
    payload_jobs = []
    for idx, job in enumerate(jobs):
        payload_jobs.append(
            {
                "index": idx,
                "title": job.title,
                "company": job.company,
                "location": job.location,
                "source": job.source,
                "is_remote": job.is_remote,
                "description": (job.description or "")[:1200],
            }
        )

    system = (
        "You are a job-match scorer for an automation QA engineer. "
        "Score each job 0-100 for fit. Return ONLY valid JSON object shaped as "
        '{"results":[{"index":0,"score":85,"reason":"...","skills_matched":["Java"]}]}. '
        "Each result must include index, score (0-100), reason (short), "
        "and skills_matched (subset of the candidate skill list)."
    )
    user = (
        f"{_profile_prompt(profile)}\n"
        f"Jobs to score:\n{json.dumps(payload_jobs, ensure_ascii=False)}\n"
        "Prefer automation/SDET/QA roles with Java, Selenium, Playwright, API testing. "
        "Penalize pure manual QA, unrelated stacks, or wrong seniority."
    )


    resp = await client.post(
        DEEPSEEK_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        json={
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
        },
        timeout=90.0,
    )
    resp.raise_for_status()
    body = resp.json()
    content = body["choices"][0]["message"]["content"]
    results = _extract_json(content)

    # Also accept {"results":[...]} from json_object mode
    if not results:
        try:
            parsed = json.loads(content)
            if isinstance(parsed, dict):
                for key in ("results", "jobs", "scores"):
                    if isinstance(parsed.get(key), list):
                        results = parsed[key]
                        break
                if not results and all(k in parsed for k in ("index", "score")):
                    results = [parsed]
        except json.JSONDecodeError:
            pass

    by_index: dict[int, dict] = {}
    for item in results:
        if not isinstance(item, dict):
            continue
        try:
            by_index[int(item["index"])] = item
        except (KeyError, TypeError, ValueError):
            continue

    for idx, job in enumerate(jobs):
        item = by_index.get(idx)
        if not item:
            _heuristic_score(job, profile)
            continue
        try:
            score = float(item.get("score", 0))
        except (TypeError, ValueError):
            score = 0.0
        job.match_score = round(max(0.0, min(100.0, score)), 1)
        job.match_reason = str(item.get("reason") or "")[:400]
        skills = item.get("skills_matched") or []
        if isinstance(skills, list):
            job.skills_matched = [str(s) for s in skills][:12]
        else:
            job.skills_matched = []


def dedupe_jobs(jobs: list[Job]) -> list[Job]:
    best: dict[str, Job] = {}
    for job in jobs:
        key = _dedupe_key(job)
        existing = best.get(key)
        if not existing:
            best[key] = job
            continue
        if job.match_score > existing.match_score:
            best[key] = job
            continue
        if job.match_score == existing.match_score:
            job_ts = job.posted_at or datetime.min
            ex_ts = existing.posted_at or datetime.min
            if job_ts > ex_ts:
                best[key] = job
    return list(best.values())


async def rank_jobs(jobs: list[Job], profile: Profile) -> list[Job]:
    if not jobs:
        return []

    api_key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    model = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip() or "deepseek-chat"
    use_deepseek = bool(api_key) and not api_key.startswith("your_")

    if use_deepseek:
        logger.info("Ranking %d jobs with DeepSeek (%s)", len(jobs), model)
        try:
            async with httpx.AsyncClient() as client:
                for start in range(0, len(jobs), BATCH_SIZE):
                    batch = jobs[start : start + BATCH_SIZE]
                    try:
                        await _score_batch_deepseek(batch, profile, client, api_key, model)
                    except Exception as exc:
                        logger.warning("DeepSeek batch failed, using heuristic: %s", exc)
                        for job in batch:
                            if not job.match_reason:
                                _heuristic_score(job, profile)
        except Exception as exc:
            logger.warning("DeepSeek unavailable, using heuristic: %s", exc)
            for job in jobs:
                _heuristic_score(job, profile)
    else:
        logger.warning("DEEPSEEK_API_KEY missing; using heuristic ranking")
        for job in jobs:
            _heuristic_score(job, profile)

    ranked = dedupe_jobs(jobs)
    ranked = [j for j in ranked if j.match_score >= profile.min_match_score]
    ranked.sort(
        key=lambda j: (j.match_score, j.posted_at or datetime.min),
        reverse=True,
    )
    return ranked
