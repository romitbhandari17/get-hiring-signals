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
