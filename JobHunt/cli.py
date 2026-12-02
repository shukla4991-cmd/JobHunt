#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import logging
import sys
from datetime import datetime

from dotenv import load_dotenv

from app.db import init_db, list_jobs
from app.pipeline import fetch_all
from app.profile import load_profile

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


def _age(posted_at: datetime | None) -> str:
    if not posted_at:
        return "—"
    hours = max(0.0, (datetime.utcnow() - posted_at.replace(tzinfo=None)).total_seconds() / 3600)
    if hours < 24:
        return f"{hours:.0f}h"
    return f"{hours / 24:.1f}d"


def cmd_fetch(args: argparse.Namespace) -> int:
    load_dotenv()
    profile = load_profile()
    if args.min_score is not None:
        profile.min_match_score = args.min_score

    print("Fetching LinkedIn + Naukri, ranking with DeepSeek…")
    jobs = asyncio.run(fetch_all(profile))

    if args.source and args.source != "all":
        jobs = [j for j in jobs if j.source == args.source]

    if not jobs:
        print("No matching jobs found.")
        print("Tip: set DEEPSEEK_API_KEY in .env; ensure Playwright Chromium is installed.")
        return 0

    print(f"\n{len(jobs)} jobs (min score {profile.min_match_score})\n")
    print(f"{'SCORE':>5}  {'AGE':>4}  {'SOURCE':<9}  TITLE @ COMPANY")
    print("-" * 90)
    for job in jobs:
        skills = ", ".join(job.skills_matched[:5])
        print(
            f"{job.match_score:5.0f}  {_age(job.posted_at):>4}  {job.source:<9}  "
            f"{job.title} @ {job.company or '?'}"
        )
        print(f"       loc={job.location or '—'}  skills=[{skills}]")
        if job.match_reason:
            print(f"       reason: {job.match_reason}")
        print(f"       apply: {job.apply_url or job.url}")
        print()
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    load_dotenv()
    init_db()
    profile = load_profile()
    threshold = args.min_score if args.min_score is not None else profile.min_match_score
    jobs = list_jobs(source=args.source, min_score=threshold)
    print(f"{len(jobs)} jobs (min score {threshold})")
    for job in jobs:
        print(
            f"[{job.match_score:.0f}%] [{job.status}] {job.title} @ {job.company} "
            f"({job.source}) → {job.apply_url or job.url}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Job Hunt Agent CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    fetch_p = sub.add_parser("fetch", help="Fetch, rank, and print jobs")
    fetch_p.add_argument("--min-score", type=float, default=None)
    fetch_p.add_argument("--source", choices=["all", "linkedin", "naukri"], default="all")
    fetch_p.set_defaults(func=cmd_fetch)

    list_p = sub.add_parser("list", help="List jobs from SQLite")
    list_p.add_argument("--min-score", type=float, default=None)
    list_p.add_argument("--source", choices=["all", "linkedin", "naukri"], default="all")
    list_p.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
