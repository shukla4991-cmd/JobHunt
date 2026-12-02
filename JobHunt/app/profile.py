from __future__ import annotations

import os

from app.models import Profile

DEFAULT_PROFILE = Profile(
    freshness_hours=168,
    min_match_score=25.0,
    locations=["Bengaluru", "Bangalore", "Remote", "India"],
    search_queries=[
        "SDET",
        "QA Automation Engineer",
        "Automation Test Engineer",
        "QA Lead",
    ],
    skills=[
        "Java",
        "Selenium",
        "Playwright",
        "API testing",
        "functional testing",
        "AI testing",
        "TestNG",
        "REST Assured",
        "Cucumber",
    ],
    bio=(
        "SDET with 8 years of end-to-end testing experience in Java, Selenium, Playwright, "
        "and API testing. Proven history of building frameworks from scratch and CI/CD integration. "
        "Recently certified in Generative AI (2025), leveraging AI for test case generation."
    ),
)
def load_profile() -> Profile:
    profile = DEFAULT_PROFILE.model_copy(deep=True)
    min_score = os.getenv("MIN_MATCH_SCORE", "").strip()
    if min_score:
        try:
            profile.min_match_score = float(min_score)
        except ValueError:
            pass
    return profile