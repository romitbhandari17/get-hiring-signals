"""
Company search by cloud buying intent, on top of TheirStack
POST /v1/companies/search.

Credit costs (charged by TheirStack):
  - count:  1 credit per signal
  - search: 3 credits per company returned

To avoid paying for a company twice, every result is saved to data/leads.json
and saved companies are excluded from later searches. The same data is kept in
data/leads.csv for Excel.
"""
import csv
import io
import json
import os
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Literal, Optional
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator

API_BASE = "https://api.theirstack.com"
LEADS_FILE = Path(__file__).parent / "data" / "leads.json"
CSV_FILE = LEADS_FILE.with_suffix(".csv")
CREDITS_PER_COMPANY = 3

COUNTRIES = {
    "GB": "United Kingdom",
    "DE": "Germany",
    "FR": "France",
    "NL": "Netherlands",
    "BE": "Belgium",
    "IE": "Ireland",
    "LU": "Luxembourg",
    "CH": "Switzerland",
    "AT": "Austria",
    "DK": "Denmark",
    "SE": "Sweden",
    "NO": "Norway",
    "FI": "Finland",
    "ES": "Spain",
    "PT": "Portugal",
    "IT": "Italy",
    "PL": "Poland",
}
DEFAULT_COUNTRIES = ["GB", "DE", "FR", "NL", "BE"]

# Likely competitors or middlemen rather than buyers (LinkedIn industry codes):
# IT Services and IT Consulting, Staffing and Recruiting, Business Consulting.
COMPETITOR_INDUSTRY_IDS = [96, 104, 11]

# A company matches a signal when its job posts mention at least one `intent`
# keyword and, if `requires` is set, at least one of those keywords too.
#
# `requires` is sent as job_filters. TheirStack treats company_keyword_slug_or /
# _and as an OR with tech_filters, so those cannot express "both".
SIGNALS = {
    "cloud_modernisation": {
        "label": "Cloud modernisation",
        "intent": [
            "application-modernization",
            "cloud-native-modernization",
            "data-infrastructure-modernization",
            "mainframe-modernization",
        ],
        "requires": [],
    },
    "aws_migration": {
        "label": "Cloud migration to AWS",
        "intent": [
            "cloud-migration",
            "aws-migration-hub",
            "aws-cloud-data-migration",
            "aws-database-migration-service",
            "aws-server-migration-service",
        ],
        "requires": ["amazon-web-services"],
    },
    "ai_on_cloud": {
        "label": "AI on cloud",
        "intent": ["amazon-bedrock", "amazon-sagemaker"],
        "requires": [],
    },
    "hosting_to_cloud": {
        "label": "Hostinger / WordPress to cloud",
        "intent": ["cloud-migration", "cloud-hosting"],
        "requires": ["wordpress", "hostinger"],
    },
}
SignalKey = Literal["cloud_modernisation", "aws_migration", "ai_on_cloud", "hosting_to_cloud"]

ALL_SIGNAL_SLUGS = sorted({s for sig in SIGNALS.values() for s in sig["intent"] + sig["requires"]})

_lock = threading.Lock()


def same_origin(request: Request):
    """Stop other websites open in your browser from spending your credits."""
    origin = request.headers.get("origin")
    if origin and urlparse(origin).netloc != request.headers.get("host"):
        raise HTTPException(status_code=403, detail="Cross-origin requests are not allowed.")


router = APIRouter(prefix="/api/companies", dependencies=[Depends(same_origin)])


class CompanyRequest(BaseModel):
    countries: List[str] = Field(default_factory=lambda: list(DEFAULT_COUNTRIES), min_length=1)
    min_employees: int = Field(20, ge=1)
    max_employees: int = Field(200, ge=1)
    signals: List[SignalKey] = Field(default_factory=lambda: ["aws_migration", "ai_on_cloud"], min_length=1)
    # How recently the signal must have appeared in a job post.
    recency_days: int = Field(90, ge=7, le=730)
    # Job posts that must mention the signal. 2+ is stronger evidence.
    min_jobs: int = Field(1, ge=1, le=20)
    exclude_competitors: bool = True
    exclude_saved: bool = True
    smallest_first: bool = True
    limit_per_signal: int = Field(5, ge=1, le=25)
    # Narrow a signal to some of its keywords. Signals left out use all of theirs.
    keywords: Optional[Dict[SignalKey, List[str]]] = None

    @model_validator(mode="after")
    def check(self):
        self.countries = [c.upper() for c in self.countries]
        unknown = [c for c in self.countries if c not in COUNTRIES]
        if unknown:
            raise ValueError(f"Unsupported country codes: {', '.join(unknown)}")
        if self.min_employees > self.max_employees:
            raise ValueError("min_employees cannot be greater than max_employees")
        self.signals = list(dict.fromkeys(self.signals))
        for key, chosen in (self.keywords or {}).items():
            signal = SIGNALS[key]
            unknown = set(chosen) - set(signal["intent"] + signal["requires"])
            if unknown:
                raise ValueError(f"Not keywords of {signal['label']}: {', '.join(sorted(unknown))}")
            for part in ("intent", "requires"):
                if signal[part] and not set(chosen) & set(signal[part]):
                    names = ", ".join(signal[part])
                    raise ValueError(f"{signal['label']}: tick at least one of {names}")
        return self


def _since(recency_days: int) -> str:
    return (date.today() - timedelta(days=recency_days)).isoformat()


def build_body(req: CompanyRequest, key: str, exclude_ids: List[str]) -> dict:
    """TheirStack request body for one signal (without paging fields)."""
    signal = SIGNALS[key]
    chosen = (req.keywords or {}).get(key)
    intent, requires = (
        [k for k in signal[part] if chosen is None or k in chosen] for part in ("intent", "requires")
    )
    body = {
        "company_country_code_or": req.countries,
        "min_employee_count": req.min_employees,
        "max_employee_count": req.max_employees,
        "company_type": "direct_employer",
        "tech_filters": {
            "keyword_slug_or": intent,
            "last_date_found_gte": _since(req.recency_days),
            "min_jobs": req.min_jobs,
        },
    }
    if requires:
        body["job_filters"] = {
            "job_technology_slug_or": requires,
            "posted_at_max_age_days": req.recency_days,
        }
    if req.exclude_competitors:
        body["industry_id_not"] = COMPETITOR_INDUSTRY_IDS
    if exclude_ids:
        body["company_id_not"] = exclude_ids
    return body


def _call(method: str, path: str, **kwargs):
    api_key = os.getenv("THEIRSTACK_API_KEY", "")
    if not api_key:
        raise HTTPException(status_code=500, detail="THEIRSTACK_API_KEY is not configured on the server.")
    try:
        response = requests.request(
            method,
            API_BASE + path,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=90,
            **kwargs,
        )
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"Error reaching TheirStack API: {exc}")
    if response.status_code >= 400:
        raise HTTPException(status_code=response.status_code, detail=response.text[:1000])
    return response.json()


def _load_leads() -> dict:
    if not LEADS_FILE.exists():
        return {}
    return json.loads(LEADS_FILE.read_text())


def _save_leads(leads: dict):
    LEADS_FILE.parent.mkdir(exist_ok=True)
    tmp = LEADS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(leads, indent=2))
    tmp.replace(LEADS_FILE)
    # utf-8-sig so Excel reads accented names correctly.
    CSV_FILE.write_text(_to_csv(leads.values()), encoding="utf-8-sig", newline="")


def _found_keywords(company: dict) -> dict:
    """Keyword evidence in a result, by slug."""
    found = {}
    for item in (company.get("keywords_found") or []) + (company.get("technologies_found") or []):
        tech = item.get("technology") or item.get("keyword") or {}
        slug = tech.get("slug")
        if slug:
            found[slug] = {
                "name": tech.get("name") or slug,
                "confidence": item.get("confidence"),
                "jobs": item.get("jobs"),
                "last_date_found": item.get("last_date_found"),
            }
    return found


def _match_signals(company: dict, matched_key: str, since: str, min_jobs: int) -> dict:
    """
    All signals a company shows, not only the one that was searched for. The
    extra ones come from expand_technology_slugs, so they cost nothing more.
    """
    found = _found_keywords(company)

    def fresh(slugs, jobs_needed=1):
        return [
            found[x] for x in slugs
            if x in found
            and (found[x]["last_date_found"] or since) >= since
            and (found[x]["jobs"] or jobs_needed) >= jobs_needed
        ]

    signals = {}
    for key, signal in SIGNALS.items():
        evidence = fresh(signal["intent"], min_jobs)
        required = fresh(signal["requires"])
        if key == matched_key:
            signals[key] = evidence + required
        elif evidence and (required or not signal["requires"]):
            signals[key] = evidence + required
    return signals


def _score(signals: dict) -> int:
    """0-100: more signals, higher confidence and more job posts rank higher."""
    evidence = [e for items in signals.values() for e in items]
    confidence = max(({"high": 30, "medium": 20, "low": 10}.get(e["confidence"], 0) for e in evidence), default=0)
    jobs = max((e["jobs"] or 0 for e in evidence), default=0)
    return min(100, 20 * len(signals) + confidence + min(20, 2 * jobs))


def _to_lead(company: dict, matched_key: str, since: str, min_jobs: int) -> dict:
    signals = _match_signals(company, matched_key, since, min_jobs)
    fields = (
        "id", "name", "domain", "linkedin_url", "country", "country_code", "city",
        "industry", "employee_count", "annual_revenue_usd_readable", "funding_stage",
    )
    lead = {f: company.get(f) for f in fields}
    lead["signals"] = signals
    lead["score"] = _score(signals)
    lead["jobs"] = [
        {
            "title": j.get("job_title"),
            "url": j.get("url") or j.get("final_url"),
            "date_posted": j.get("date_posted"),
        }
        for j in (company.get("jobs_found") or [])[:5]
    ]
    lead["found_on"] = date.today().isoformat()
    return lead


def _ranked(leads) -> list:
    return sorted(leads, key=lambda x: (-x["score"], x.get("employee_count") or 0))

def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    # Stop spreadsheet apps treating third-party text as a formula.
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def _to_csv(leads) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["score", "name", "domain", "country", "city", "industry", "employees",
                     "signals", "evidence", "job_posts", "linkedin_url", "found_on"])
    for lead in _ranked(leads):
        evidence = sorted({e["name"] for items in lead["signals"].values() for e in items})
        row = [
            lead["score"], lead["name"], lead["domain"], lead["country"], lead["city"],
            lead["industry"], lead["employee_count"],
            "; ".join(SIGNALS[k]["label"] for k in lead["signals"] if k in SIGNALS),
            "; ".join(evidence),
            " ".join(j["url"] for j in lead["jobs"] if j.get("url")),
            lead["linkedin_url"], lead["found_on"],
        ]
        writer.writerow([_csv_safe(v) for v in row])
    return out.getvalue()


@router.get("/options")
def options():
    return {
        "countries": COUNTRIES,
        "signals": {k: v["label"] for k, v in SIGNALS.items()},
        "keywords": {k: {"intent": v["intent"], "requires": v["requires"]} for k, v in SIGNALS.items()},
        "defaults": CompanyRequest().model_dump(),
        "credits_per_company": CREDITS_PER_COMPANY,
    }


@router.get("/credits")
def credits():
    """Free."""
    return _call("GET", "/v1/billing/credit-balance")


@router.post("/preview")
def preview(req: CompanyRequest):
    """The exact TheirStack request bodies. Calls nothing, costs nothing."""
    ids = list(_load_leads()) if req.exclude_saved else []
    return {
        key: {**build_body(req, key, ids), "limit": req.limit_per_signal, "expand_technology_slugs": ALL_SIGNAL_SLUGS}
        for key in req.signals
    }


@router.post("/count")
def count(req: CompanyRequest):
    """How many companies match each signal. 1 credit per signal."""
    ids = list(_load_leads()) if req.exclude_saved else []
    counts = {}
    for key in req.signals:
        data = _call("POST", "/v1/companies/search/count", json=build_body(req, key, ids))
        counts[key] = data["count"]
    return {"counts": counts}


@router.post("/search")
def search(req: CompanyRequest):
    """Fetch up to limit_per_signal companies per signal. 3 credits each."""
    since = _since(req.recency_days)
    with _lock:
        saved = _load_leads()
        results, errors = {}, []
        for key in req.signals:
            # Exclude saved companies and those already returned in this run.
            exclude = set(results) | (set(saved) if req.exclude_saved else set())
            body = build_body(req, key, sorted(exclude))
            body["limit"] = req.limit_per_signal
            body["page"] = 0
            body["expand_technology_slugs"] = ALL_SIGNAL_SLUGS
            if req.smallest_first:
                body["order_by"] = [{"field": "employee_count", "desc": False}]
            try:
                data = _call("POST", "/v1/companies/search", json=body)
            except HTTPException as exc:
                # Keep what was already paid for.
                errors.append(f"{SIGNALS[key]['label']}: {exc.detail}")
                if exc.status_code in (401, 402, 429, 500):
                    break
                continue
            if (data.get("metadata") or {}).get("truncated_companies"):
                errors.append(f"{SIGNALS[key]['label']}: some companies were withheld because credits ran short.")
            for company in data.get("data") or []:
                if company.get("has_blurred_data"):
                    continue
                lead = _to_lead(company, key, since, req.min_jobs)
                results[lead["id"]] = lead
                saved[lead["id"]] = lead
            _save_leads(saved)
    return {
        "companies": _ranked(results.values()),
        "credits_used_estimate": len(results) * CREDITS_PER_COMPANY,
        "errors": errors,
    }


@router.get("/leads")
def leads():
    """Everything fetched so far. Free."""
    return {"companies": _ranked(_load_leads().values())}


def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    # Stop spreadsheet apps treating third-party text as a formula.
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


@router.get("/leads.csv")
def leads_csv():
    return Response(
        "\ufeff" + _to_csv(_load_leads().values()),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=leads.csv"},
    )
