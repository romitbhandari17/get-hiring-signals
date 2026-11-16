const API_BASE = ""; // same-origin, backend serves this page too

const form = document.getElementById("searchForm");
const statusEl = document.getElementById("status");
const resultsEl = document.getElementById("results");
const searchBtn = document.getElementById("searchBtn");

function setStatus(message, isError = false) {
  statusEl.textContent = message;
  statusEl.classList.toggle("error", isError);
}

function renderJobs(jobs) {
  resultsEl.innerHTML = "";

  if (!jobs || jobs.length === 0) {
    setStatus("No jobs found for these filters. Try broadening your search.");
    return;
  }

  setStatus(`Found ${jobs.length} job(s).`);

  jobs.forEach((job) => {
    const card = document.createElement("div");
    card.className = "job-card";

    const title = job.job_title || job.title || "Untitled role";
    const company =
      (job.company && (job.company.name || job.company)) ||
      job.company_name ||
      "Unknown company";
    const location = job.location || job.job_location || "Not specified";
    const postedAt = job.date_posted || job.posted_at || job.discovered_at || "";
    const url = job.url || job.final_url || job.job_url || "#";

    card.innerHTML = `
      <h3>${title}</h3>
      <div class="company">${company}</div>
      <div class="meta">📍 ${location} ${postedAt ? "· Posted: " + postedAt : ""}</div>
      ${url !== "#" ? `<a href="${url}" target="_blank" rel="noopener">View job posting →</a>` : ""}
    `;
    resultsEl.appendChild(card);
  });
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();

  const jobTitle = document.getElementById("jobTitle").value.trim();
  const experience = document.getElementById("experience").value.trim();
  const location = document.getElementById("location").value.trim();
  const keywords = document.getElementById("keywords").value.trim();
  const maxAge = parseInt(document.getElementById("maxAge").value, 10) || 30;

  if (!jobTitle) {
    setStatus("Please enter a job role to search for.", true);
    return;
  }

  searchBtn.disabled = true;
  resultsEl.innerHTML = "";
  setStatus("Searching...");

  try {
    const res = await fetch(`${API_BASE}/api/jobs/search`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        job_title: jobTitle,
        experience: experience || null,
        location: location || null,
        keywords: keywords || null,
        posted_at_max_age_days: maxAge,
        limit: 25,
        page: 0,
      }),
    });

    const data = await res.json();

    if (!res.ok) {
      throw new Error(data.detail || "Something went wrong.");
    }

    const jobs = data.data || data.jobs || data.results || [];
    renderJobs(jobs);
  } catch (err) {
    setStatus(`Error: ${err.message}`, true);
  } finally {
    searchBtn.disabled = false;
  }
});
