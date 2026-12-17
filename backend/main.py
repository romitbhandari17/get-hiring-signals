"""
FastAPI backend that proxies job-search requests to the TheirStack API
(https://api.theirstack.com/v1/jobs/search).

Set THEIRSTACK_API_KEY as an environment variable (see .env.example).
"""
import os
from typing import List, Optional

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from companies import router as companies_router

load_dotenv()

THEIRSTACK_API_URL = "https://api.theirstack.com/v1/jobs/search"
THEIRSTACK_API_KEY = os.getenv("THEIRSTACK_API_KEY", "")

app = FastAPI(title="Hiring Signals API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class JobSearchRequest(BaseModel):
    job_title: Optional[str] = None
    experience: Optional[str] = None  # e.g. "3-5 years", used as a keyword hint
    location: Optional[str] = None
    keywords: Optional[str] = None
    posted_at_max_age_days: int = 30
    limit: int = 25
    page: int = 0


def _csv_to_list(value: Optional[str]) -> Optional[List[str]]:
    if not value:
        return None
    return [v.strip() for v in value.split(",") if v.strip()]


@app.post("/api/jobs/search")
def search_jobs(payload: JobSearchRequest):
    if not THEIRSTACK_API_KEY:
        raise HTTPException(
            status_code=500,
            detail="THEIRSTACK_API_KEY is not configured on the server.",
        )

    body = {
        "limit": payload.limit,
        "page": payload.page,
        "posted_at_max_age_days": payload.posted_at_max_age_days,
    }

    job_titles = _csv_to_list(payload.job_title)
    if job_titles:
        body["job_title_or"] = job_titles

    if payload.location:
        body["job_location_pattern_or"] = _csv_to_list(payload.location)

    # TheirStack has no dedicated "years of experience" filter, so we fold the
    # experience level + any extra keywords into a free-text description search.
    description_terms = _csv_to_list(payload.keywords) or []
    if payload.experience:
        description_terms.append(payload.experience)
    if description_terms:
        body["job_description_contains_or"] = description_terms

    try:
        response = requests.post(
            THEIRSTACK_API_URL,
            json=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {THEIRSTACK_API_KEY}",
            },
            timeout=30,
        )
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Error reaching TheirStack API: {exc}")

    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.text)

    return response.json()


@app.get("/api/health")
def health():
    return {"status": "ok", "api_key_configured": bool(THEIRSTACK_API_KEY)}


app.include_router(companies_router)


# Serve the frontend as static files at the root.
app.mount("/", StaticFiles(directory="../frontend", html=True), name="frontend")
