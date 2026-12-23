const $ = (id) => document.getElementById(id);
const form = $("searchForm");
const resultsEl = $("results");
let options = null;

function setStatus(message, isError = false) {
  $("status").textContent = message;
  $("status").classList.toggle("error", isError);
}

// All API data is rendered through textContent, never innerHTML.
function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined && text !== null) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function link(label, url) {
  if (!url) return null;
  const href = /^https?:\/\//i.test(url) ? url : `https://${url}`;
  const a = el("a", label);
  a.href = href;
  a.target = "_blank";
  a.rel = "noopener";
  return a;
}

async function api(path, body) {
  const res = await fetch(`/api/companies/${path}`, body && {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw new Error(detail || "Something went wrong.");
  }
  return data;
}

function checkboxes(container, entries, selected) {
  Object.entries(entries).forEach(([value, label]) => {
    const box = el("input");
    box.type = "checkbox";
    box.value = value;
    box.checked = selected.includes(value);
    const wrapper = el("label");
    wrapper.append(box, ` ${label}`);
    $(container).appendChild(wrapper);
  });
}

const checked = (container) => [...$(container).querySelectorAll("input:checked")].map((i) => i.value);

function keywordBoxes() {
  Object.entries(options.keywords).forEach(([key, { intent, requires }]) => {
    const group = el("fieldset");
    group.id = `kw-${key}`;
    group.appendChild(el("legend", options.signals[key]));
    $("keywords").appendChild(group);
    const labels = (slugs, prefix) =>
      Object.fromEntries(slugs.map((s) => [s, prefix + s.replaceAll("-", " ")]));
    checkboxes(group.id, { ...labels(intent, ""), ...labels(requires, "must also mention: ") }, [...intent, ...requires]);
  });
}

function readRequest() {
  return {
    countries: checked("countries"),
    signals: checked("signals"),
    keywords: Object.fromEntries(checked("signals").map((key) => [key, checked(`kw-${key}`)])),
    min_employees: Number($("minEmployees").value),
    max_employees: Number($("maxEmployees").value),
    recency_days: Number($("recency").value),
    min_jobs: Number($("minJobs").value),
    limit_per_signal: Number($("limit").value),
    exclude_competitors: $("excludeCompetitors").checked,
    non_it_only: $("nonItOnly").checked,
    industries: checked("industries"),
    exclude_saved: $("excludeSaved").checked,
    smallest_first: $("smallestFirst").checked,
  };
}

function fill(values) {
  $("minEmployees").value = values.min_employees;
  $("maxEmployees").value = values.max_employees;
  $("recency").value = values.recency_days;
  $("minJobs").value = values.min_jobs;
  $("limit").value = values.limit_per_signal;
  $("excludeCompetitors").checked = values.exclude_competitors;
  $("nonItOnly").checked = values.non_it_only;
  $("excludeSaved").checked = values.exclude_saved;
  $("smallestFirst").checked = values.smallest_first;
  updateCost();
}

function updateCost() {
  if (!options) return;
  const signals = checked("signals").length;
  const max = signals * (Number($("limit").value) || 0) * options.credits_per_company;
  $("searchBtn").textContent = `Get companies (up to ${max} credits)`;
  $("countBtn").textContent = `Count matches (${signals} credits)`;
}

async function loadBalance() {
  try {
    const data = await api("credits");
    $("balance").textContent = `Credits left: ${data.credits_left}.`;
  } catch {
    $("balance").textContent = "";
  }
}

let shown = [];
let region = "europe";

const regionOf = (c) => (c.country_code === "IN" ? "india" : "europe");

function showRegion(name) {
  region = name;
  document.querySelectorAll("#regionTabs button").forEach((b) =>
    b.classList.toggle("active", b.dataset.region === region));
  $("csvLink").href = `/api/companies/leads.csv?region=${region}`;
  $("csvLink").textContent = `Download ${region === "india" ? "India" : "Europe"} leads (CSV)`;
  renderCompanies();
}

async function setVisited(c, visited, badge, toggle) {
  const res = await fetch(`/api/companies/leads/${encodeURIComponent(c.id)}/visit`, { method: visited ? "POST" : "DELETE" });
  if (!res.ok) return;
  c.linkedin_visited = (await res.json()).linkedin_visited;
  showVisited(c, badge, toggle);
}

function showVisited(c, badge, toggle) {
  badge.textContent = c.linkedin_visited ? `✓ LinkedIn visited ${c.linkedin_visited.slice(0, 10)}` : "";
  badge.hidden = !c.linkedin_visited;
  toggle.textContent = c.linkedin_visited ? "Mark not visited" : "Mark visited";
  badge.closest(".job-card").classList.toggle("visited", Boolean(c.linkedin_visited));
}

// Ties are broken by score.
const text = (a, b) => (a || "").localeCompare(b || "");
const SORTS = {
  score: () => 0,
  newest: (a, b) => text(b.found_on, a.found_on),
  oldest: (a, b) => text(a.found_on, b.found_on),
  smallest: (a, b) => (a.employee_count || Infinity) - (b.employee_count || Infinity),
  largest: (a, b) => (b.employee_count || 0) - (a.employee_count || 0),
  name: (a, b) => text(a.name, b.name),
  country: (a, b) => text(a.country, b.country),
};

function renderCompanies(companies) {
  if (companies) {
    shown = companies;
    // Open the tab that has the results if the current one is empty.
    const has = (r) => shown.some((c) => regionOf(c) === r);
    if (!has(region) && has(region === "europe" ? "india" : "europe")) {
      region = region === "europe" ? "india" : "europe";
      showRegion(region);
      return;
    }
  }
  resultsEl.innerHTML = "";
  ["europe", "india"].forEach((r) => {
    $(`count-${r}`).textContent = `(${shown.filter((c) => regionOf(c) === r).length})`;
  });
  const hide = $("hideVisited").checked;
  const order = SORTS[$("sortBy").value];
  const visible = shown.filter((c) => regionOf(c) === region && !(hide && c.linkedin_visited));
  visible.sort((a, b) => order(a, b) || b.score - a.score).forEach((c) => {
    const card = el("div", null, "job-card");
    card.appendChild(el("span", `Score ${c.score}`, "score"));
    card.appendChild(el("h3", c.name || c.domain || "Unknown company"));
    card.appendChild(el("div", [c.industry, c.employee_count && `${c.employee_count} employees`,
      [c.city, c.country].filter(Boolean).join(", "), c.found_on && `fetched ${c.found_on}`].filter(Boolean).join(" · "), "meta"));

    Object.entries(c.signals).forEach(([key, evidence]) => {
      const tags = el("div", null, "tags");
      tags.appendChild(el("strong", `${options.signals[key] || key}:`));
      evidence.forEach((e) => {
        const detail = [e.confidence && `${e.confidence} confidence`, e.jobs && `${e.jobs} job posts`,
          e.last_date_found && `last seen ${e.last_date_found}`].filter(Boolean).join(", ");
        const tag = el("span", e.name, "tag");
        tag.title = detail;
        tags.appendChild(tag);
      });
      card.appendChild(tags);
    });

    if (c.jobs.length) {
      const list = el("ul");
      c.jobs.forEach((j) => {
        const item = el("li");
        item.append(link(j.title || "Job post", j.url) || (j.title || "Job post"), j.date_posted ? ` (${j.date_posted})` : "");
        list.appendChild(item);
      });
      card.appendChild(list);
    }

    const badge = el("span", null, "visited-badge");
    const toggle = el("button", null, "link-button");
    toggle.type = "button";
    toggle.addEventListener("click", () => setVisited(c, !c.linkedin_visited, badge, toggle));

    // Opening the LinkedIn page (click, middle-click or ctrl/cmd-click) marks it visited.
    const linkedin = link("LinkedIn →", c.linkedin_url);
    if (linkedin) {
      const mark = () => { if (!c.linkedin_visited) setVisited(c, true, badge, toggle); };
      linkedin.addEventListener("click", mark);
      linkedin.addEventListener("auxclick", mark);
    }

    [link("Website →", c.domain), linkedin]
      .filter(Boolean)
      .forEach((a) => card.append(a, " "));
    card.append(toggle, " ", badge);
    showVisited(c, badge, toggle);
    resultsEl.appendChild(card);
  });
}

async function run(action) {
  const buttons = form.querySelectorAll(".actions button");
  buttons.forEach((b) => (b.disabled = true));
  setStatus("Working...");
  try {
    await action();
  } catch (err) {
    setStatus(`Error: ${err.message}`, true);
  } finally {
    buttons.forEach((b) => (b.disabled = false));
  }
}

$("previewBtn").addEventListener("click", () => run(async () => {
  const data = await api("preview", readRequest());
  resultsEl.innerHTML = "";
  resultsEl.appendChild(el("pre", JSON.stringify(data, null, 2)));
  setStatus("These are the request bodies sent to TheirStack, one per signal. Nothing was sent.");
}));

$("countBtn").addEventListener("click", () => run(async () => {
  const { counts } = await api("count", readRequest());
  resultsEl.innerHTML = "";
  Object.entries(counts).forEach(([key, total]) => {
    const card = el("div", null, "job-card");
    card.append(el("h3", options.signals[key]), el("div", `${total ?? "?"} matching companies`, "company"));
    resultsEl.appendChild(card);
  });
  setStatus("A company can appear under more than one signal.");
  loadBalance();
}));

form.addEventListener("submit", (e) => {
  e.preventDefault();
  run(async () => {
    const data = await api("search", readRequest());
    renderCompanies(data.companies);
    const summary = data.companies.length
      ? `${data.companies.length} companies saved (about ${data.credits_used_estimate} credits).`
      : "No companies returned. Try a longer time window or more countries.";
    setStatus([summary, ...data.errors].join(" "), data.errors.length > 0);
    loadBalance();
  });
});

$("showSaved").addEventListener("click", (e) => {
  e.preventDefault();
  run(async () => {
    const { companies } = await api("leads");
    renderCompanies(companies);
    setStatus(`${companies.length} saved companies.`);
  });
});

document.querySelectorAll("[data-preset]").forEach((button) => {
  button.addEventListener("click", () => {
    const full = { min_employees: 50, max_employees: 5000, recency_days: 180 };
    fill({ ...options.defaults, ...(button.dataset.preset === "full" ? full : {}) });
  });
});

form.addEventListener("input", updateCost);
document.querySelectorAll("#regionTabs button").forEach((b) =>
  b.addEventListener("click", () => showRegion(b.dataset.region)));
$("hideVisited").addEventListener("change", () => renderCompanies());
$("sortBy").addEventListener("change", () => renderCompanies());

(async () => {
  try {
    options = await api("options");
    checkboxes("countries", options.countries, options.defaults.countries);
    checkboxes("signals", options.signals, options.defaults.signals);
    checkboxes("industries", options.industries, options.defaults.industries);
    keywordBoxes();
    fill(options.defaults);
    loadBalance();
  } catch (err) {
    setStatus(`Could not load the form: ${err.message}`, true);
    return;
  }
  // Show saved leads straight away so the visited flags are visible.
  try {
    const { companies } = await api("leads");
    if (companies.length) {
      renderCompanies(companies);
      setStatus(`${companies.length} saved companies.`);
    }
  } catch (err) {
    setStatus(`Could not load saved leads: ${err.message}`, true);
  }
})();
