# AssetLens

[![ci](https://github.com/SudhanAdithya/AssetLens/actions/workflows/ci.yml/badge.svg)](https://github.com/SudhanAdithya/AssetLens/actions/workflows/ci.yml)

**Agentic document AI and geospatial physical risk for private real estate funds.**

Physical risk platforms assume you already hold a clean list of asset locations. For private real estate funds that list is buried in quarterly reports, investor letters and schedules, in a different layout for every manager. AssetLens reads those documents (digital PDF, scanned PDF, HTML), extracts every property into a typed register with a page-level citation for every value, verifies each citation against the source text so hallucinated fields cannot slip in, routes doubtful records to a human review queue, geocodes the register, and scores it for hurricane, flood and wildfire exposure with public FEMA and NOAA data. It also replays historical storm tracks and live forecast cones or fire perimeters against the portfolio.

![Portfolio view](docs/screenshots/portfolio.png)

## Quickstart

**Docker** (Postgres with PostGIS plus the app):

```bash
docker compose up --build        # http://localhost:8000
```

**Local** (Python 3.11+, Node 20, Tesseract for scanned PDFs):

```bash
pip install -r requirements.txt                  # or: pip install -e ".[dev]"
cd web && npm ci && npm run build && cd ..
python -m assetlens.cli generate --profile extended   # synthetic corpus with ground truth
python -m assetlens.cli ingest corpus/extended        # run the agent, fill the register
python -m assetlens.cli eval                          # core benchmark  -> reports/eval.md
python -m assetlens.cli serve                         # http://127.0.0.1:8000
```

`make demo` does all of the above. On a fresh start with an empty register, the server generates and ingests the core corpus itself. Tesseract: `apt install tesseract-ocr` or `brew install tesseract`; without it, digital documents still work and scanned pages are flagged.

No API key or network access is needed: the default extractor is offline, and the gazetteer, county boundaries, FEMA National Risk Index ratings and NOAA hurricane tracks are bundled.

## Results

Core benchmark: 3 funds, 36 assets, 3 report layouts, 3 injected errors (`reports/eval.md`).

| Metric | Value | Target |
| --- | --- | --- |
| Asset recall | 100% | 98% |
| Field accuracy | 100% | 95% |
| Citation validity | 100% | 99% |
| Error detection recall | 100% (all 3 errors caught) | 90% |
| False flag rate | 0% | under 10% |
| Straight through rate | 97.2% (1 record routed to review) | |

Extended benchmark: 8 funds, 9 documents, 123 assets, 5 layouts (tables, narrative, a schedule broken over pages, HTML, scanned PDFs), two quarters, 8 injected error types (`reports/eval_extended.md`).

| Metric | Value |
| --- | --- |
| Asset recall | 100% |
| Field accuracy, digital / scanned | 99.8% / 100% |
| Citation validity | 100% |
| Error detection recall | 100% (8 of 8) |
| False flag rate | 0% |
| Seconds per document (scanned pages about 2 s each) | 1.0 |

What each agent step adds, on the extended suite. The first column uses the offline extractor; the second uses a simulated LLM that corrupts 15% of records with a wrong number backed by an invented quote.

| Run | Injected errors detected | Wrong values that reach the register |
| --- | --- | --- |
| Full agent | 100% | **0.0%** |
| Single extraction call (baseline) | 12.5% | 3.8% |
| No citation check | 100% | 3.5% |
| No repair loop | 100% | 0.0%, but 24% of records wait for review |
| No location search | 75% | not run |

**Read these numbers honestly.** The offline extractor was written with these layouts in view, so its scores are an upper bound for layouts it knows; the evaluation becomes informative when you plug in an LLM (`assetlens eval --llm anthropic`) or add new layouts and real filings. The guard numbers use a simulated LLM (provider `mock`) to isolate what the citation check and repair loop do; they are not a model benchmark.

## How it works

```
fund report (PDF, scanned PDF, HTML, text)
  -> parse      text layer + tables; scanned pages: render, erase table rules, Tesseract OCR,
                rebuild tables from word positions; stitch schedules split across pages
  -> classify   tag pages: summary, property schedule, narrative, address appendix, Schedule III
  -> extract    offline extractor or a vision LLM (page image + text layer) -> typed records,
                every field with {page, quote}
  -> resolve    vague locations: search other pages, then the fund's prior reports
  -> verify     every quote must exist on its cited page (exact for numbers, fuzzy for long text)
  -> repair     LLM only: failed quotes go back to the model to re-quote, then verify again
  -> geocode    Census -> Nominatim (online, optional) -> gazetteer city / metro / state centroid
                with an uncertainty radius; county by point in polygon
  -> validate   totals, counts, ownership range, duplicates, sizes, quarter on quarter value jumps
                (>25%), address and type changes -> accept or route to review
  -> register   SQLite or Postgres/PostGIS, with the agent trace and a reviewer audit log
  -> risk       FEMA NRI loss rate bands, expected annual loss, stress loss, event scenarios
```

The agent is a graph with conditional edges (`assetlens/agent.py`): resolve can be skipped, and verify loops through repair until quotes check out or the retry budget is spent. The same graph runs on a small built-in executor or on LangGraph (`ASSETLENS_ORCHESTRATOR=langgraph`); a test asserts both give identical records. Every step writes to a trace that the dashboard shows per document. More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## The dashboard

* **Portfolio**: map of the register coloured by hazard band over a FEMA county layer, exposure by band, expected annual loss, roll ups by fund, region, type and state, a filterable register, and an asset panel showing each field next to the page it was read from, highlighted.
* **Review queue**: records held back by the agent, why, the cited page, and approve, correct or reject (logged with reviewer and note).
* **Events**: replay NOAA HURDAT2 storms (Katrina, Andrew, Sandy and 40 others that hit the US), run the sample cone or fire perimeter, upload a GeoJSON/KML/KMZ footprint, or pull live NHC cones and NIFC fire perimeters. Each run produces an alert (optionally posted to a Slack compatible webhook).
* **Documents**: upload reports (choose the extractor per upload), see the agent trace, reprocess, remove.
* **Evaluation**: both benchmark suites, ablations and the citation guard results.

| Review queue | Event replay |
| --- | --- |
| ![Review](docs/screenshots/review.png) | ![Events](docs/screenshots/events.png) |

## Extractors

| Provider | `ASSETLENS_LLM` | Key | Notes |
| --- | --- | --- | --- |
| Offline (default) | `heuristic` | none | Header synonym tables, narrative patterns, SEC Schedule III |
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | Native Messages API, page images |
| OpenAI | `openai` | `OPENAI_API_KEY` | |
| Google AI Studio | `gemini` | `GEMINI_API_KEY` | free tier |
| Groq | `groq` | `GROQ_API_KEY` | free tier, vision model default |
| OpenRouter | `openrouter` | `OPENROUTER_API_KEY` | free models, text only |
| Ollama | `ollama` | none | local, `llama3.2-vision` default |
| Simulated | `mock` | none | for tests and the citation guard ablation |

Model names change often; set `ASSETLENS_LLM_MODEL`. Set `ASSETLENS_LLM_PRICE_IN` and `_OUT` (USD per million tokens) to get cost per document in the evaluation. If an LLM call fails, the agent falls back to the offline extractor and flags the document.

## Hazard data and the risk model

AssetLens does not model hazards. It links the register to public data:

* **Bands**: each asset's county is ranked by FEMA National Risk Index v1.20 (December 2025) expected annual building loss rate for hurricane, inland plus coastal flood, and wildfire. Top 20% of US counties is high, 50th to 80th percentile medium. FEMA's own Risk Index rating is shown alongside; it measures total community risk and so rates big metros high for almost everything, which is why the per dollar loss rate drives the bands.
* **Expected annual loss** = fund share value × the county's FEMA loss rate.
* **Stress loss** = fund share value × an illustrative damage ratio for the band. A "what if it hits" number, labelled illustrative everywhere.
* **Hurricane history**: NOAA HURDAT2 tracks 1950-2015 give the number of hurricanes that passed within 100 km, and any landfalling storm can be replayed with its observed wind radii.
* **Flood zones** (optional, online): FEMA National Flood Hazard Layer zone at street level points (`ASSETLENS_ONLINE_HAZARDS=1`). County averages blur flood risk, which varies street by street.
* Assets known only at metro or state level are placed at a centroid with an uncertainty radius; their hazard band is reported as a range, and in events they appear as "possibly in path".

`ASSETLENS_HAZARD_MODEL=illustrative` switches back to the v0 coastline and state rules for comparison. Sources and licences: [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).

## Command line

```
assetlens generate [--profile core|extended]     synthetic corpus and ground truth
assetlens ingest [paths...] [--llm X] [--reset]  run the agent and store the register
assetlens eval [--suite core|extended] [--llm X] score against ground truth, with ablations
assetlens review list | approve ID | reject ID | edit ID --set city=Boise --note "..."
assetlens exposure [--format md|csv|json]        portfolio exposure report
assetlens scenarios                              storms, footprints and illustrative scenarios
assetlens event hurdat:AL122005 | --file cone.kmz | --nhc | --fires [--webhook URL]
assetlens export [--out register.csv]
assetlens status | serve
```

## HTTP API

Interactive docs at `/docs` when the server runs. Main routes:

| Route | Purpose |
| --- | --- |
| `GET /api/summary`, `/api/exposure`, `/api/exposure.md`, `/api/register.csv` | register and exposure |
| `GET /api/assets`, `GET /api/assets/{id}` | records with risk, citations, review history |
| `POST /api/assets/{id}/approve`, `/reject`, `PATCH /api/assets/{id}` | review actions |
| `POST /api/documents` (multipart), `/{doc_id}/reprocess`, `DELETE /{doc_id}` | documents |
| `GET /api/documents/{doc_id}/pages/{n}.png?asset_id=&field=&crop=` | page image with the quote highlighted |
| `GET /api/documents/{doc_id}/pages/{n}/text?quote=` | page text with the quote's span (HTML, text) |
| `GET /api/scenarios`, `POST /api/scenarios/{id}/run?alert=true` | event scenarios |
| `POST /api/events/upload`, `POST /api/events/live/nhc`, `/live/fires`, `GET /api/alerts` | event mode |
| `GET /api/hazards/counties?hazard=` | FEMA county layer for the map |
| `GET /api/eval?suite=core\|extended` | evaluation results |

## Configuration

All settings are environment variables, read from `.env` if present; `.env.example` lists them.

| Variable | Default | Purpose |
| --- | --- | --- |
| `ASSETLENS_LLM` | `heuristic` | extractor (table above) |
| `ASSETLENS_USE_IMAGES` | `1` | send page images to vision models |
| `ASSETLENS_ORCHESTRATOR` | `builtin` | or `langgraph` |
| `ASSETLENS_MAX_REPAIR_ROUNDS` | `1` | re-quote attempts for failed citations |
| `ASSETLENS_ONLINE_GEOCODE` | `0` | Census then Nominatim street geocoding |
| `ASSETLENS_ONLINE_HAZARDS` | `0` | FEMA NFHL flood zone overlay |
| `ASSETLENS_HAZARD_MODEL` | `nri` | or `illustrative` |
| `ASSETLENS_DB` | `var/assetlens.db` | SQLite file |
| `ASSETLENS_DATABASE_URL` | empty | `postgresql://...` for Postgres with PostGIS |
| `ASSETLENS_ALERT_WEBHOOK` | empty | Slack compatible webhook for event alerts |

## Real filings

Non traded REITs file a Schedule III listing every property with its location, ownership and cost, close to a private fund's schedule of investments. `tests/fixtures` holds an excerpt from KBS Real Estate Investment Trust III's 10-K; download full filings with:

```bash
SEC_USER_AGENT="Your Name your@email.com" python scripts/fetch_public_docs.py
python -m assetlens.cli ingest corpus/public
```

Schedule III values are gross cost, not fair value, and are flagged as such.

## Tests

```bash
pytest -q                                                   # 51 tests, about 15 s
ASSETLENS_TEST_PG=postgresql://... pytest tests/test_store.py   # PostGIS parity tests
```

Online services (Census, Nominatim, FEMA NFHL, NOAA NHC, NIFC, LLM APIs, webhooks) are tested against recorded-shape responses. CI runs lint, the tests against a PostGIS service, both evaluation suites and the web build.

## Project layout

```
assetlens/
  agent.py            the agent graph, nodes, built-in and LangGraph executors
  parse.py, render.py PDF/HTML parsing, OCR, page classification; page images with citation highlights
  tables.py           header mapping and cross-page stitching
  extract/            offline extractor, LLM backends, simulated LLM
  resolve.py, citations.py, validate.py   location search, quote verification, checks and routing
  geo.py              geocoding, gazetteer, counties
  hazards/            FEMA NRI, NOAA HURDAT2, NFHL overlay, illustrative model
  risk.py, events.py  exposure and event mode
  store.py            SQLite and Postgres/PostGIS stores, review log, alerts
  evaluate.py         metrics, baseline, ablations, citation guard
  synth/              synthetic corpus (core and extended), scanner simulation
  api.py, cli.py      HTTP API and command line
  data/               bundled reference data (see docs/DATA_SOURCES.md)
web/                  React + Leaflet dashboard
scripts/              data build, sample footprints, SEC downloader
reports/              evaluation reports
```

## Limitations and next steps

* Synthetic street addresses are fictional, so geocode accuracy on the benchmark is city level; street level accuracy needs real addresses and online geocoding.
* County level hazard bands are a screening view, not a property assessment.
* HURDAT2 bundled tracks end in 2015; `scripts/build_data.py` rebuilds from a newer file.
* Next, per the design doc: a labelled set of 10 to 15 REIT 10-Ks for real-world scores, then infrastructure assets (Phase 2) and the collateral behind private real estate loans (Phase 3).

## License

MIT for the code. Bundled data keeps its own terms; see [docs/DATA_SOURCES.md](docs/DATA_SOURCES.md).
