const base = import.meta.env.VITE_API_BASE || "";

async function request(path, options = {}) {
  const res = await fetch(`${base}${path}`, options);
  if (!res.ok) {
    let detail = await res.text();
    try { detail = JSON.parse(detail).detail || detail; } catch { /* plain text */ }
    throw new Error(typeof detail === "string" ? detail : `${res.status}`);
  }
  return res.json();
}

const json = (method, body) => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body || {}),
});
const enc = encodeURIComponent;

export const api = {
  config: () => request("/api/config"),
  summary: () => request("/api/summary"),
  assets: () => request("/api/assets"),
  asset: (id) => request(`/api/assets/${enc(id)}`),
  approve: (id, note, reviewer) => request(`/api/assets/${enc(id)}/approve`, json("POST", { note, reviewer })),
  reject: (id, note, reviewer) => request(`/api/assets/${enc(id)}/reject`, json("POST", { note, reviewer })),
  edit: (id, changes, note, reviewer) => request(`/api/assets/${enc(id)}`, json("PATCH", { changes, note, reviewer })),
  reviewLog: () => request("/api/review-log"),
  documents: () => request("/api/documents"),
  upload: (file, llm) => {
    const fd = new FormData();
    fd.append("file", file);
    if (llm) fd.append("llm", llm);
    return request("/api/documents", { method: "POST", body: fd });
  },
  reprocess: (docId) => request(`/api/documents/${enc(docId)}/reprocess`, { method: "POST" }),
  removeDocument: (docId) => request(`/api/documents/${enc(docId)}`, { method: "DELETE" }),
  pageText: (docId, page, quote) => request(`/api/documents/${enc(docId)}/pages/${page}/text?quote=${enc(quote || "")}`),
  pageImageUrl: (docId, page, quote, crop = false) => `${base}/api/documents/${enc(docId)}/pages/${page}.png?quote=${enc(quote || "")}&crop=${crop}`,
  fileUrl: (docId) => `${base}/api/documents/${enc(docId)}/file`,
  registerCsvUrl: () => `${base}/api/register.csv`,
  exposureMdUrl: () => `${base}/api/exposure.md`,
  counties: (hazard) => request(`/api/hazards/counties?hazard=${hazard}`),
  states: () => request("/api/basemap/states"),
  scenarios: () => request("/api/scenarios"),
  scenario: (id) => request(`/api/scenarios/${enc(id)}`),
  runScenario: (id, alert = true) => request(`/api/scenarios/${enc(id)}/run?alert=${alert}`, { method: "POST" }),
  uploadEvent: (file, hazard) => {
    const fd = new FormData();
    fd.append("file", file);
    if (hazard) fd.append("hazard", hazard);
    return request("/api/events/upload", { method: "POST", body: fd });
  },
  live: (feed) => request(`/api/events/live/${feed}`, { method: "POST" }),
  alerts: () => request("/api/alerts"),
  evaluation: (suite = "core") => request(`/api/eval?suite=${suite}`),
};

export function money(v) {
  if (v == null || Number.isNaN(v)) return "not reported";
  const a = Math.abs(v);
  if (a >= 1e9) return `$${(v / 1e9).toFixed(2)}bn`;
  if (a >= 1e6) return `$${(v / 1e6).toFixed(1)}m`;
  if (a >= 1e3) return `$${(v / 1e3).toFixed(0)}k`;
  return `$${v.toFixed(0)}`;
}

export const pct = (v, digits = 1) => (v == null ? "n/a" : `${(v * 100).toFixed(digits)}%`);
export const num = (v) => (v == null ? "" : Number(v).toLocaleString("en-US", { maximumFractionDigits: 0 }));

export const HAZARDS = ["hurricane", "flood", "wildfire"];
export const BAND_COLOR = { high: "#B3261E", medium: "#C98A12", low: "#5B7F6A", unknown: "#8A949B" };

export const FLAG_TEXT = {
  vague_location: "Location only given as a metro area or state",
  citation_unverified: "A cited value was not found on its page",
  geocode_failed: "Location could not be placed on the map",
  ownership_out_of_range: "Ownership share is outside 0 to 100 percent",
  missing_value: "No value reported",
  size_out_of_range: "Size is outside a plausible range",
  value_jump: "Value moved more than 25% since the prior quarter",
  address_changed: "Address differs from the prior quarter",
  type_changed: "Property type differs from the prior quarter",
  duplicate_asset: "The same asset appears twice in this document",
  city_fuzzy_match: "City spelling corrected",
  state_inferred: "State inferred from the city",
  resolved_from_other_page: "Address found elsewhere in the document",
  resolved_from_prior_report: "Address taken from the fund's prior report",
  value_is_gross_cost: "Value is gross cost, not fair value",
  repaired_citation: "A quote was re-checked and corrected by the agent",
  unsupported_field_removed: "A value with no supporting text was removed",
  new_since_prior: "New since the prior quarter",
  geocode_city_centroid_fallback: "Street geocoding failed; placed at the city centre",
  approved_by_reviewer: "Approved by a reviewer",
  rejected_by_reviewer: "Rejected by a reviewer",
  edited_by_reviewer: "Edited by a reviewer",
  total_mismatch: "Property values do not add up to the stated total",
  count_mismatch: "Property count differs from the stated count",
  no_assets_found: "No assets were found",
  assets_dropped_since_prior: "Assets in the prior report are missing",
  llm_fallback: "LLM unavailable, offline extractor used",
};

export const flagText = (f) => FLAG_TEXT[f] || f.replaceAll("_", " ");

export const FIELD_LABEL = {
  asset_name: "Name", asset_type: "Type", address: "Address", city: "City / location", state: "State", zip: "Zip",
  size_sqft: "Size (sq ft)", value_usd: "Value", ownership_pct: "Ownership",
};
