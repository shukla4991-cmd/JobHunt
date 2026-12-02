from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

from app.models import Job

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "jobs.db"

VALID_STATUSES = {"new", "saved", "applied", "skipped"}


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with _connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                company TEXT DEFAULT '',
                location TEXT DEFAULT '',
                source TEXT NOT NULL,
                url TEXT DEFAULT '',
                apply_url TEXT DEFAULT '',
                description TEXT DEFAULT '',
                posted_at TEXT,
                is_remote INTEGER DEFAULT 0,
                match_score REAL DEFAULT 0,
                match_reason TEXT DEFAULT '',
                status TEXT DEFAULT 'new',
                skills_matched TEXT DEFAULT '[]',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )


def _job_from_row(row: sqlite3.Row) -> Job:
    posted = row["posted_at"]
    posted_at = None
    if posted:
        try:
            posted_at = datetime.fromisoformat(posted)
        except ValueError:
            posted_at = None
    skills = []
    try:
        skills = json.loads(row["skills_matched"] or "[]")
    except json.JSONDecodeError:
        skills = []
    return Job(
        id=row["id"],
        title=row["title"],
        company=row["company"] or "",
        location=row["location"] or "",
        source=row["source"],
        url=row["url"] or "",
        apply_url=row["apply_url"] or "",
        description=row["description"] or "",
        posted_at=posted_at,
        is_remote=bool(row["is_remote"]),
        match_score=float(row["match_score"] or 0),
        match_reason=row["match_reason"] or "",
        status=row["status"] or "new",
        skills_matched=skills,
    )


def upsert_jobs(jobs: List[Job], preserve_status: bool = True) -> None:
    init_db()
    now = datetime.utcnow().isoformat()
    with _connect() as conn:
        existing_status: dict[str, str] = {}
        if preserve_status:
            rows = conn.execute("SELECT id, status FROM jobs").fetchall()
            existing_status = {r["id"]: r["status"] for r in rows}

        for job in jobs:
            status = existing_status.get(job.id, job.status or "new")
            if status not in VALID_STATUSES:
                status = "new"
            conn.execute(
                """
                INSERT INTO jobs (
                    id, title, company, location, source, url, apply_url,
                    description, posted_at, is_remote, match_score, match_reason,
                    status, skills_matched, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    title=excluded.title,
                    company=excluded.company,
                    location=excluded.location,
                    source=excluded.source,
                    url=excluded.url,
                    apply_url=excluded.apply_url,
                    description=excluded.description,
                    posted_at=excluded.posted_at,
                    is_remote=excluded.is_remote,
                    match_score=excluded.match_score,
                    match_reason=excluded.match_reason,
                    skills_matched=excluded.skills_matched,
                    status=CASE
                        WHEN jobs.status IN ('applied','skipped','saved') THEN jobs.status
                        ELSE excluded.status
                    END,
                    updated_at=excluded.updated_at
                """,
                (
                    job.id,
                    job.title,
                    job.company,
                    job.location,
                    job.source,
                    job.url,
                    job.apply_url or job.url,
                    job.description,
                    job.posted_at.isoformat() if job.posted_at else None,
                    1 if job.is_remote else 0,
                    job.match_score,
                    job.match_reason,
                    status,
                    json.dumps(job.skills_matched),
                    now,
                ),
            )
        conn.execute(
            """
            INSERT INTO meta (key, value) VALUES ('last_refresh', ?)
            ON CONFLICT(key) DO UPDATE SET value=excluded.value
            """,
            (now,),
        )


def list_jobs(
    source: Optional[str] = None,
    status: Optional[str] = None,
    min_score: Optional[float] = None,
    location: Optional[str] = None,
) -> List[Job]:
    init_db()
    clauses: list[str] = []
    params: list[object] = []

    if source and source != "all":
        clauses.append("source = ?")
        params.append(source)
    if status and status != "all":
        clauses.append("status = ?")
        params.append(status)
    if min_score is not None:
        clauses.append("match_score >= ?")
        params.append(min_score)
    if location == "bangalore":
        clauses.append("(lower(location) LIKE '%bangalore%' OR lower(location) LIKE '%bengaluru%')")
    elif location == "remote":
        clauses.append("(is_remote = 1 OR lower(location) LIKE '%remote%' OR lower(location) LIKE '%wfh%')")

    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = f"SELECT * FROM jobs{where} ORDER BY match_score DESC, posted_at DESC"
    with _connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_job_from_row(r) for r in rows]


def get_job(job_id: str) -> Optional[Job]:
    init_db()
    with _connect() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    return _job_from_row(row) if row else None


def update_status(job_id: str, status: str) -> Optional[Job]:
    if status not in VALID_STATUSES:
        raise ValueError(f"Invalid status: {status}")
    init_db()
    now = datetime.utcnow().isoformat()
    with _connect() as conn:
        conn.execute(
            "UPDATE jobs SET status = ?, updated_at = ? WHERE id = ?",
            (status, now, job_id),
        )
    return get_job(job_id)


def get_last_refresh() -> Optional[str]:
    init_db()
    with _connect() as conn:
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'last_refresh'"
        ).fetchone()
    return row["value"] if row else None


def source_counts() -> Tuple[int, int, int]:
    init_db()
    with _connect() as conn:
        total = conn.execute("SELECT COUNT(*) AS c FROM jobs").fetchone()["c"]
        li = conn.execute(
            "SELECT COUNT(*) AS c FROM jobs WHERE source = 'linkedin'"
        ).fetchone()["c"]
        nk = conn.execute(
            "SELECT COUNT(*) AS c FROM jobs WHERE source = 'naukri'"
        ).fetchone()["c"]
    return int(total), int(li), int(nk)
