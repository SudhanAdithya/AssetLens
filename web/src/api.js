const base = import.meta.env.VITE_API_BASE || "";

async function request(path, options) {
  const res = await fetch(`${base}${path}`, options);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
}

export const api = {
  summary: () => request("/api/summary"),
  assets: () => request("/api/assets"),
  documents: () => request("/api/documents"),
  scenarios: () => request("/api/scenarios"),
  runScenario: (id) => request(`/api/scenarios/${id}/run`, { method: "POST" }),
  approve: (id) => request(`/api/assets/${encodeURIComponent(id)}/approve`, { method: "POST" }),
};

export function money(v) {
  if (v == null) return "not reported";
  const a = Math.abs(v);
  if (a >= 1e9) return `$${(v / 1e9).toFixed(2)}bn`;
  if (a >= 1e6) return `$${(v / 1e6).toFixed(1)}m`;
  if (a >= 1e3) return `$${(v / 1e3).toFixed(0)}k`;
  return `$${v.toFixed(0)}`;
}

export const FLAG_TEXT = {
  vague_location: "Location only given as a metro area",
  citation_unverified: "A cited value was not found on its page",
  geocode_failed: "Location could not be placed on the map",
  ownership_out_of_range: "Ownership share is outside 0 to 100",
  missing_value: "No value reported",
  city_fuzzy_match: "City spelling corrected",
  state_inferred: "State inferred from city",
  resolved_from_other_page: "Address found elsewhere in the document",
  value_is_gross_cost: "Value is gross cost, not fair value",
  approved_by_reviewer: "Approved by reviewer",
  total_mismatch: "Property values do not add up to the stated total",
  count_mismatch: "Property count differs from the stated count",
  llm_fallback: "LLM unavailable, offline extractor used",
};
