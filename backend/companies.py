"""
Company search by cloud buying intent, on top of TheirStack
POST /v1/companies/search.

Credit costs (charged by TheirStack):
  - count:  1 credit per signal
  - search: 3 credits per company returned

To avoid paying for a company twice, every result is saved to data/leads.json
and saved companies are excluded from later searches. The same data is kept in
data/leads.csv (Europe) and data/leads_india.csv (India) for Excel.
"""
import csv
import io
import json
import os
import threading
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Literal, Optional
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator

API_BASE = "https://api.theirstack.com"
LEADS_FILE = Path(__file__).parent / "data" / "leads.json"
CSV_FILE = LEADS_FILE.with_suffix(".csv")  # everything outside India
INDIA_CSV_FILE = LEADS_FILE.with_name("leads_india.csv")
# {company id: ISO timestamp} of LinkedIn pages you opened. Kept apart from the
# leads so a later search that re-saves a lead can never wipe it.
VISITS_FILE = LEADS_FILE.with_name("visits.json")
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
    "IN": "India",
}
DEFAULT_COUNTRIES = ["GB", "DE", "FR", "NL", "BE"]

# Likely competitors or middlemen rather than buyers (LinkedIn industry codes):
# IT services and consulting, software and internet companies (they have their own
# engineers; many cloud consultancies are tagged this way), staffing and recruiting,
# and business / operations / strategy consulting. Includes every sub-industry,
# as TheirStack matches the exact industry id, not its parent.
COMPETITOR_INDUSTRY_IDS = [
    4, 5, 6, 11, 84, 85, 96, 102, 104, 109, 113, 118, 123, 1285, 1855, 1923, 1925, 2401,
    2458, 3099, 3100, 3101, 3102, 3103, 3104, 3105, 3106, 3107, 3124, 3125, 3127, 3128,
    3129, 3130, 3131, 3132, 3134, 3244, 3252
]

# Case-insensitive phrases in the company description that mark an IT or cloud
# provider whatever its industry tag says. Plain "it services" is left out on
# purpose: it also matches "credit services" and "audit services".
COMPETITOR_DESCRIPTION_PATTERNS = [
    "cloud consult", "cloud partner", "aws partner", "aws consult", "devops consult",
    "managed service provider", "information technology services",
    "information technology consult", "software development company", "software house",
    "digital agency", "web agency", "system integrator",
]

# Non-IT industries to target: companies that buy cloud work rather than sell it and
# are unlikely to run a cloud team. Each group lists the LinkedIn industry id and
# every sub-industry id. Fintech has no industry of its own: it sits in Finance
# (or in Software, which is excluded).
INDUSTRY_GROUPS = {
    "manufacturing": {
        "label": "Manufacturing",
        "ids": [
            1, 15, 17, 18, 20, 21, 23, 25, 26, 52, 53, 54, 55, 58, 60, 61, 62, 65, 83,
            112, 117, 135, 142, 145, 146, 147, 481, 495, 504, 521, 528, 529, 562, 564,
            598, 615, 616, 622, 625, 679, 690, 703, 709, 722, 727, 743, 763, 773, 779,
            784, 794, 799, 807, 840, 849, 852, 861, 871, 873, 876, 883, 887, 901, 918,
            923, 928, 935, 998, 1005, 1029, 1042, 1080, 1090, 1095, 2468, 2500, 3241,
            3247, 3251, 3253, 3255
        ],
    },
    "cpg": {
        "label": "Consumer goods (CPG)",
        "ids": [
            20, 21, 23, 26, 60, 65, 142, 481, 495, 504, 521, 528, 529, 562, 564, 598,
            615, 616, 622, 625, 1080, 1090, 1095, 2500
        ],
    },
    "retail": {
        "label": "Retail and e-commerce",
        "ids": [
            19, 22, 27, 111, 138, 143, 1292, 1309, 1319, 1324, 1339, 1359, 1370, 1407,
            1409, 1423, 1424, 1431, 1445, 3186, 3250
        ],
    },
    "wholesale": {
        "label": "Wholesale and distribution",
        "ids": [
            49, 133, 134, 1128, 1137, 1153, 1166, 1171, 1178, 1187, 1206, 1208, 1212,
            1221, 1222, 1230, 1231, 1250, 1257, 1262, 1267
        ],
    },
    "insurance": {
        "label": "Insurance",
        "ids": [
            42, 1725, 1737, 1738
        ],
    },
    "finance": {
        "label": "Finance, banking and fintech",
        "ids": [
            41, 43, 45, 46, 106, 129, 141, 1673, 1678, 1696, 1713, 1720, 1742, 1743,
            1745, 1750
        ],
    },
    "logistics": {
        "label": "Logistics and transport",
        "ids": [
            87, 92, 93, 94, 95, 116, 1481, 1495, 1497, 1504, 1505, 1512, 1517, 1520,
            1532, 1573
        ],
    },
    "healthcare": {
        "label": "Healthcare and life sciences",
        "ids": [
            12, 13, 14, 88, 125, 139, 2040, 2045, 2048, 2050, 2054, 2060, 2063, 2069,
            2074, 2077, 2081, 2091, 2112, 2115, 2122, 2125, 2128
        ],
    },
    "energy_utilities": {
        "label": "Energy, utilities, oil, gas and mining",
        "ids": [
            56, 57, 59, 332, 341, 345, 356, 382, 383, 384, 385, 386, 387, 389, 390, 397,
            398, 400, 404, 1981, 1986, 2489, 3095, 3096, 3240
        ],
    },
    "construction_real_estate": {
        "label": "Construction and real estate",
        "ids": [
            44, 48, 51, 128, 406, 408, 413, 419, 428, 431, 435, 436, 453, 460, 1757,
            1759, 1770, 1779, 1786, 1798
        ],
    },
    "hospitality_consumer": {
        "label": "Hospitality and consumer services",
        "ids": [
            31, 32, 34, 89, 90, 91, 100, 107, 131, 1909, 1911, 2190, 2194, 2197, 2212,
            2214, 2217, 2225, 2226, 2240, 2247, 2253, 2255, 2258, 2259, 2272, 2282, 2318
        ],
    },
}
IndustryKey = Literal["manufacturing", "cpg", "retail", "wholesale", "insurance", "finance", "logistics", "healthcare", "energy_utilities", "construction_real_estate", "hospitality_consumer"]
DEFAULT_INDUSTRIES = list(INDUSTRY_GROUPS)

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
    # Only companies in `industries` (non-IT sectors). Off = any industry.
    non_it_only: bool = True
    industries: List[IndustryKey] = Field(default_factory=lambda: list(DEFAULT_INDUSTRIES), min_length=1)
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
        self.industries = list(dict.fromkeys(self.industries))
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
    if req.non_it_only:
        body["industry_id_or"] = sorted({i for k in req.industries for i in INDUSTRY_GROUPS[k]["ids"]})
    if req.exclude_competitors:
        body["industry_id_not"] = COMPETITOR_INDUSTRY_IDS
        body["company_description_pattern_not"] = COMPETITOR_DESCRIPTION_PATTERNS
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


def _is_india(lead: dict) -> bool:
    return (lead.get("country_code") or "").upper() == "IN"


def _in_region(lead: dict, region: str) -> bool:
    return region == "all" or _is_india(lead) == (region == "india")


def _write_csvs(leads):
    """Europe and India leads go to separate files. utf-8-sig so Excel reads accents."""
    leads = list(leads)
    for path, region in ((CSV_FILE, "europe"), (INDIA_CSV_FILE, "india")):
        path.write_text(
            _to_csv(x for x in leads if _in_region(x, region)), encoding="utf-8-sig", newline=""
        )


def _load_visits() -> dict:
    if not VISITS_FILE.exists():
        return {}
    return json.loads(VISITS_FILE.read_text())


def _save_visits(visits: dict):
    VISITS_FILE.parent.mkdir(exist_ok=True)
    tmp = VISITS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(visits, indent=2))
    tmp.replace(VISITS_FILE)
    # Keep the CSV's linkedin_visited column in step.
    _write_csvs(_load_leads().values())


def _with_visits(companies: list) -> list:
    visits = _load_visits()
    return [{**c, "linkedin_visited": visits.get(c["id"])} for c in companies]


def _save_leads(leads: dict):
    LEADS_FILE.parent.mkdir(exist_ok=True)
    tmp = LEADS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(leads, indent=2))
    tmp.replace(LEADS_FILE)
    _write_csvs(leads.values())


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
                     "signals", "evidence", "job_posts", "linkedin_url", "linkedin_visited", "found_on"])
    visits = _load_visits()
    # Newest fetch first, then by score (the sort is stable).
    for lead in sorted(_ranked(leads), key=lambda x: x["found_on"], reverse=True):
        evidence = sorted({e["name"] for items in lead["signals"].values() for e in items})
        row = [
            lead["score"], lead["name"], lead["domain"], lead["country"], lead["city"],
            lead["industry"], lead["employee_count"],
            "; ".join(SIGNALS[k]["label"] for k in lead["signals"] if k in SIGNALS),
            "; ".join(evidence),
            " ".join(j["url"] for j in lead["jobs"] if j.get("url")),
            lead["linkedin_url"], (visits.get(lead["id"]) or "")[:10], lead["found_on"],
        ]
        writer.writerow([_csv_safe(v) for v in row])
    return out.getvalue()


@router.get("/options")
def options():
    return {
        "countries": COUNTRIES,
        "signals": {k: v["label"] for k, v in SIGNALS.items()},
        "industries": {k: v["label"] for k, v in INDUSTRY_GROUPS.items()},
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
        "companies": _with_visits(_ranked(results.values())),
        "credits_used_estimate": len(results) * CREDITS_PER_COMPANY,
        "errors": errors,
    }


@router.get("/leads")
def leads():
    """Everything fetched so far. Free."""
    return {"companies": _with_visits(_ranked(_load_leads().values()))}


@router.post("/leads/{company_id:path}/visit")
def mark_visited(company_id: str):
    """Record that you opened this company's LinkedIn page. Free."""
    with _lock:
        if company_id not in _load_leads():
            raise HTTPException(status_code=404, detail="Unknown company.")
        visits = _load_visits()
        visits.setdefault(company_id, datetime.now().isoformat(timespec="seconds"))
        _save_visits(visits)
    return {"linkedin_visited": visits[company_id]}


@router.delete("/leads/{company_id:path}/visit")
def unmark_visited(company_id: str):
    """Clear the visited flag. Free."""
    with _lock:
        visits = _load_visits()
        if visits.pop(company_id, None) is not None:
            _save_visits(visits)
    return {"linkedin_visited": None}


def _csv_safe(value) -> str:
    text = "" if value is None else str(value)
    # Stop spreadsheet apps treating third-party text as a formula.
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


@router.get("/leads.csv")
def leads_csv(region: Literal["europe", "india", "all"] = "europe"):
    name = {"europe": "leads", "india": "leads_india", "all": "leads_all"}[region]
    rows = [x for x in _load_leads().values() if _in_region(x, region)]
    return Response(
        "\ufeff" + _to_csv(rows),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={name}.csv"},
    )
