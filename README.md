# Hiring Signals

Search for companies currently hiring for a given job role, powered by the
[TheirStack](https://theirstack.com) Jobs Search API.

## Structure
- `backend/` — Python (FastAPI) API that proxies search requests to TheirStack
  and serves the frontend.
- `frontend/` — Plain HTML/CSS/JS UI (no framework, no login/auth).

## Setup

```bash
cd backend
python3 -m venv venv
./venv/bin/pip install -r requirements.txt
cp .env.example .env   # then fill in THEIRSTACK_API_KEY
```

## Run

```bash
cd backend
THEIRSTACK_API_KEY=your_key ./venv/bin/uvicorn main:app --reload --port 8000
```

Open http://127.0.0.1:8000 in a browser.

## API

`POST /api/jobs/search`

```json
{
  "job_title": "Software Engineer",
  "experience": "3-5 years",
  "location": "Remote",
  "keywords": "python, analytics",
  "posted_at_max_age_days": 30,
  "limit": 25,
  "page": 0
}
```

Proxies to `https://api.theirstack.com/v1/jobs/search` using the server-side
`THEIRSTACK_API_KEY`. The key is never exposed to the browser.

Note: TheirStack has no native "years of experience" filter, so the
`experience` value is folded into the job description keyword search
(`job_description_contains_or`) as a best-effort match.

## Cloud buying intent (company search)

Open http://127.0.0.1:8000/companies.html. Backend: `backend/companies.py`.

`POST /api/companies/search` (also `/count` and `/preview`, same body):

```json
{
  "countries": ["GB", "DE", "FR", "NL", "BE"],
  "min_employees": 20,
  "max_employees": 200,
  "signals": ["aws_migration", "ai_on_cloud"],
  "recency_days": 90,
  "min_jobs": 1,
  "exclude_competitors": true,
  "exclude_saved": true,
  "smallest_first": true,
  "limit_per_signal": 5,
  "keywords": {"ai_on_cloud": ["amazon-bedrock"]}
}
```

- `GET /api/companies/credits` and `GET /api/companies/leads` (`/leads.csv`) are free.
- `/count` costs 1 credit per signal, `/search` costs 3 credits per company.
- Results are saved to `backend/data/leads.json` and `leads.csv` (neither is
  committed). With
  `exclude_saved`, you are not charged for the same company twice.
- Signals come from keywords in job posts, so treat them as hints to verify.
