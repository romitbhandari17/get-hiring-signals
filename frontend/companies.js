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

function renderCompanies(companies) {
  resultsEl.innerHTML = "";
  companies.forEach((c) => {
    const card = el("div", null, "job-card");
    card.appendChild(el("span", `Score ${c.score}`, "score"));
    card.appendChild(el("h3", c.name || c.domain || "Unknown company"));
    card.appendChild(el("div", [c.industry, c.employee_count && `${c.employee_count} employees`,
      [c.city, c.country].filter(Boolean).join(", ")].filter(Boolean).join(" · "), "meta"));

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

    [link("Website →", c.domain), link("LinkedIn →", c.linkedin_url)]
      .filter(Boolean)
      .forEach((a) => card.append(a, " "));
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

(async () => {
  try {
    options = await api("options");
    checkboxes("countries", options.countries, options.defaults.countries);
    checkboxes("signals", options.signals, options.defaults.signals);
    keywordBoxes();
    fill(options.defaults);
    loadBalance();
  } catch (err) {
    setStatus(`Could not load the form: ${err.message}`, true);
  }
})();
