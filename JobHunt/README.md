# Job Hunt Agent

Local agent that finds **last ~24 hours** automation / QA jobs from **LinkedIn** and **Naukri** (Playwright), ranks them with **DeepSeek** against your profile, and lets you **Apply** (opens the listing) while tracking saved / applied / skipped.

## Profile

Built-in defaults in `app/profile.py`:

- 8 years experience
- Java, Selenium, Playwright, API testing, functional testing, AI testing
- Locations: Bangalore / Bengaluru + Remote
- Titles: Automation Test Engineer, SDET, QA Automation, and related

## Setup

```bash
cd JobHunt
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env
```

1. Create a [DeepSeek](https://platform.deepseek.com/) API key
2. Put it in `.env`:

```
DEEPSEEK_API_KEY=your_key_here
```

Without a key, the agent still scrapes jobs and ranks them with a local heuristic.

## Run the web UI

```bash
source .venv/bin/activate
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 → **Refresh jobs** → review match % → **Apply** opens the job page and marks it applied. Use **Save** / **Skip** to track interest.

## How it works

1. Playwright opens public LinkedIn Jobs (`f_TPR=r86400` for 24h) and Naukri search pages (`jobAge=1`) for Bangalore + Remote
2. Naukri responses are captured from their public `jobapi/v3/search` JSON when the page loads
3. DeepSeek scores each job 0–100 with a short reason
4. Results are stored in `data/jobs.db` (SQLite)

## Optional env vars

| Variable | Meaning |
|---|---|
| `DEEPSEEK_MODEL` | Default `deepseek-chat` |
| `MIN_MATCH_SCORE` | Drop jobs below this score (default 35) |
| `SCRAPER_HEADLESS` | `false` to watch the browser |
| `SKIP_LINKEDIN` / `SKIP_NAUKRI` | `1` to skip a source |

## Notes

- Apply opens the employer / LinkedIn / Naukri page; it does **not** auto-submit applications.
- Public LinkedIn guest results can be thinner than a logged-in feed; scrapers may break if the sites change markup or block bots.
- Respect LinkedIn and Naukri terms of use; use this for personal job hunting only.
