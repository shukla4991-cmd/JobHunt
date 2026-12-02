from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class Job(BaseModel):
    id: str
    title: str
    company: str = ""
    location: str = ""
    source: str  # linkedin | naukri
    url: str = ""
    apply_url: str = ""
    description: str = ""
    posted_at: Optional[datetime] = None
    is_remote: bool = False
    match_score: float = 0.0
    match_reason: str = ""
    status: str = "new"  # new | saved | applied | skipped
    skills_matched: List[str] = Field(default_factory=list)
    raw: Dict[str, Any] = Field(default_factory=dict, exclude=True)

    def age_hours(self, now: Optional[datetime] = None) -> Optional[float]:
        if not self.posted_at:
            return None
        ref = now or datetime.utcnow()
        posted = self.posted_at
        if posted.tzinfo is not None:
            posted = posted.replace(tzinfo=None)
        return max(0.0, (ref - posted).total_seconds() / 3600.0)


class Profile(BaseModel):
    name: str = "Sudeep Mukherjee"
    experience_years: int = 8
    experience_min: int = 5
    experience_max: int = 12
    skills: List[str] = Field(default_factory=list)
    titles: List[str] = Field(default_factory=list)
    locations: List[str] = Field(default_factory=list)
    freshness_hours: int = 24
    min_match_score: float = 35.0
    search_queries: List[str] = Field(default_factory=list)
