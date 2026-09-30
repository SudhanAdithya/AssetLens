# AssetLens

[![ci](https://github.com/SudhanAdithya/AssetLens/actions/workflows/ci.yml/badge.svg)](https://github.com/SudhanAdithya/AssetLens/actions/workflows/ci.yml)

AssetLens turns private real estate fund reports into a clean, cited register of real assets, then scores that register for physical risk exposure.

Physical risk tools usually expect a ready list of asset addresses. For private funds that list is buried in quarterly reports and investor letters, in a different layout for every manager. AssetLens builds it automatically: every extracted value keeps the page and exact text it came from, records that fail checks go to a review queue, and the finished register feeds exposure reports, stress losses and event scenarios.

## Quickstart

Requires Python 3.12 and Node 20.

```bash
git clone https://github.com/SudhanAdithya/AssetLens.git
cd AssetLens
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m assetlens.cli generate      # synthetic fund reports + ground truth in corpus/
python -m assetlens.cli ingest        # run the pipeline, store results in var/assetlens.db
python -m assetlens.cli eval          # score against ground truth, writes reports/eval.md

cd web && npm install && npm run build && cd ..
python -m assetlens.cli serve         # open http://127.0.0.1:8000
```

For frontend development, run `npm run dev` inside `web/` while the API is running; Vite proxies `/api` to port 8000. On a fresh start the API builds and ingests the corpus itself if the database is empty.

## Configuration

All settings are environment variables; `.env.example` lists them with defaults. The app does not read `.env` on its own, so load it into your shell first:

```bash
cp .env.example .env
set -a && source .env && set +a
```

| Variable | Default | Purpose |
| --- | --- | --- |
| `ASSETLENS_LLM` | `heuristic` | Extractor: `heuristic`, `gemini`, `groq`, `openrouter`, `ollama` |
| `ASSETLENS_LLM_MODEL` | provider default | Override the LLM model name |
| `ASSETLENS_ONLINE_GEOCODE` | `0` | Set to `1` to use the free US Census geocoder |
| `ASSETLENS_DB` | `var/assetlens.db` | SQLite file for the register |
| `SEC_USER_AGENT` | none | Required by SEC EDGAR for the public filing downloader |

## Tests

```bash
pytest -q
```

CI runs the test suite, the evaluation and the web build on every push and pull request.

## How it works

```
fund report (PDF, HTML, text)
  -> parse        text per page plus detected tables
  -> extract      one record per asset, every field with a page citation
  -> resolve      vague locations searched for elsewhere in the document
  -> verify       each cited quote must exist on its cited page
  -> geocode      offline city centroids, optional Census street geocoding
  -> validate     totals, counts, ownership range, precision; route to review
  -> register     SQLite store with a full trace of what the agent did
  -> risk         hazard bands, exposure, stress loss, event scenarios
```

The agent trace for each document is visible in the app, so a reviewer can see why a record was accepted, corrected or held back.

## Current results

On the bundled synthetic corpus (3 funds, 36 assets, 3 layouts, 3 injected errors) using the offline extractor:

| Metric | Value |
| --- | --- |
| Asset recall | 100% |
| Field accuracy | 100% |
| Citation validity | 100% |
| Error detection recall | 100% |
| False flag rate | 0% |
| Straight through rate | 97% |

These numbers are expected to be high because the offline extractor was written for these layouts. The evaluation becomes informative when you switch on an LLM extractor or add new layouts and real documents, which is the next step.

Injected errors the pipeline catches:

* a stated total real estate value that does not match the schedule
* a city misspelled in a holdings table, corrected with a flag
* two assets described only as "metro area": the agent finds one address in an appendix and routes the other to review

## Extractors

The default extractor is offline and needs no key. Any free OpenAI compatible endpoint can be used instead:

| Provider | Setting | Key |
| --- | --- | --- |
| Google AI Studio free tier | `ASSETLENS_LLM=gemini` | `GEMINI_API_KEY` |
| Groq free tier | `ASSETLENS_LLM=groq` | `GROQ_API_KEY` |
| OpenRouter free models | `ASSETLENS_LLM=openrouter` | `OPENROUTER_API_KEY` |
| Ollama on your machine | `ASSETLENS_LLM=ollama` | none |

```bash
export ASSETLENS_LLM=gemini GEMINI_API_KEY=...
python -m assetlens.cli eval
```

Model names change often; set `ASSETLENS_LLM_MODEL` if a default stops working. If the LLM call fails or returns nothing, the pipeline falls back to the offline extractor and flags the document.

## Public documents

Non traded REITs file a Schedule III with every property, its location, ownership and cost, which is close to a private fund's schedule of investments. The parser handles this format; `tests/fixtures` holds an excerpt from KBS Real Estate Investment Trust III's 10K.

```bash
SEC_USER_AGENT="Your Name your@email.com" python scripts/fetch_public_docs.py
python -m assetlens.cli ingest corpus/public
```

Schedule III values are gross cost, not fair value, and are flagged as such.

## Risk model

The hazard model in `assetlens/data/hazard_model.json` is illustrative. Hurricane and flood bands come from distance to the coast, wildfire bands from the state, and damage ratios are round placeholder numbers. Stress loss is fund share value times the damage ratio for the asset's band. Event scenarios replay an illustrative hurricane track or wildfire perimeter against the register. The structure is meant to be kept while the inputs are replaced with FEMA National Risk Index scores and published vulnerability curves.

## Project layout

```
assetlens/
  synth/generate.py   synthetic fund reports and ground truth
  parse.py            PDF, HTML and text parsing
  extract/            offline and LLM extractors
  resolve.py          agent step for vague locations
  citations.py        quote verification
  geo.py              geocoding
  validate.py         checks and review routing
  risk.py             hazard bands, exposure, scenarios
  pipeline.py         orchestration and trace
  evaluate.py         metrics against ground truth
  api.py, cli.py      HTTP API and command line
web/                  React app (Vite, Leaflet)
scripts/              public filing downloader
tests/                pytest suite
```

## Deploying

`Dockerfile` builds the web app and serves it with the API from one container on `$PORT`, which suits Render, Railway or Fly. The SQLite database is rebuilt from the corpus on startup, so no volume is needed for the demo.

## Roadmap

* Vision model extraction from page images, and OCR for scanned reports
* LangGraph orchestration with retries and a human review node
* Postgres with PostGIS, FEMA hazard layers and live NOAA forecast feeds
* Larger synthetic corpus with scans and noisier layouts, plus labelled real filings
* Infrastructure assets, then collateral behind private real estate loans

## License

MIT
