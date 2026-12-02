from __future__ import annotations

import logging
import webbrowser
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Form, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.db import (
    get_job,
    get_last_refresh,
    init_db,
    list_jobs,
    source_counts,
    update_status,
)
from app.pipeline import fetch_all
from app.profile import load_profile

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

app = FastAPI(title="Job Hunt Agent")
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))


def _format_age(posted_at: datetime | None) -> str:
    if not posted_at:
        return "—"
    hours = max(
        0.0,
        (datetime.utcnow() - posted_at.replace(tzinfo=None)).total_seconds() / 3600,
    )
    if hours < 1:
        return f"{int(hours * 60)}m ago"
    if hours < 24:
        return f"{hours:.0f}h ago"
    return f"{hours / 24:.1f}d ago"


templates.env.filters["age"] = _format_age


@app.on_event("startup")
def _startup() -> None:
    init_db()


@app.get("/", response_class=HTMLResponse)
async def index(
    request: Request,
    source: str | None = Query(default=None),
    location: str | None = Query(default=None),
    status: str | None = Query(default=None),
    min_score: float | None = Query(default=None),
):
    profile = load_profile()
    threshold = min_score if min_score is not None else profile.min_match_score
    jobs = list_jobs(
        source=source or "all",
        status=status or "all",
        min_score=threshold,
        location=location or "all",
    )
    total, li_count, nk_count = source_counts()
    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "jobs": jobs,
            "fetched_at": get_last_refresh(),
            "profile": profile,
            "source": source or "all",
            "location": location or "all",
            "status": status or "all",
            "min_score": threshold,
            "total_stored": total,
            "li_count": li_count,
            "nk_count": nk_count,
        },
    )


@app.post("/refresh")
async def refresh():
    try:
        await fetch_all()
        return RedirectResponse(url="/", status_code=303)
    except Exception as exc:
        logger.exception("Refresh failed")
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=500)


@app.get("/api/jobs")
async def api_jobs(
    source: str | None = None,
    status: str | None = None,
    min_score: float | None = None,
):
    profile = load_profile()
    threshold = min_score if min_score is not None else profile.min_match_score
    jobs = list_jobs(source=source, status=status, min_score=threshold)
    return {
        "fetched_at": get_last_refresh(),
        "count": len(jobs),
        "jobs": [j.model_dump(mode="json") for j in jobs],
    }


@app.post("/apply/{job_id}")
async def apply(job_id: str):
    job = get_job(job_id)
    if not job:
        return JSONResponse({"ok": False, "error": "Job not found"}, status_code=404)
    url = job.apply_url or job.url
    if not url:
        return JSONResponse({"ok": False, "error": "No apply URL"}, status_code=404)
    update_status(job_id, "applied")
    webbrowser.open(url)
    return RedirectResponse(url="/", status_code=303)


@app.post("/status/{job_id}")
async def set_status(job_id: str, status: str = Form(...)):
    try:
        job = update_status(job_id, status)
    except ValueError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
    if not job:
        return JSONResponse({"ok": False, "error": "Job not found"}, status_code=404)
    return RedirectResponse(url="/", status_code=303)
