# Architecture

AssetLens turns private fund documents into a cited, located asset register, then scores that register for physical risk. The register is the core contribution; the risk layer shows it is usable.

```
 Fund reports (PDF, scanned PDF, HTML)        REIT 10-K filings (HTML, text)
                 \                               /
                  v                             v
 +---------------------------- agent graph ----------------------------+
 | parse -> classify -> extract -> resolve -> verify <-> repair         |
 |                                              |                      |
 |                                     geocode -> validate -> finish    |
 +----------------------------------------------------------------------+
            | fails checks                      | passes
            v                                   v
     review queue  --- approve / correct --->  asset register (SQLite or Postgres + PostGIS)
                                                |
            hazard layers (FEMA NRI,  ------->  scoring: bands, expected annual loss, stress loss
            NOAA HURDAT2, NFHL)                 |
                                   +------------+-------------+
                                   v            v             v
                              map dashboard  exposure     event alerts
                                             reports      (storm tracks, cones, fire perimeters)
```

## The agent graph

`assetlens/agent.py` declares the nodes and edges once:

| Node | What it does | Writes to the trace |
| --- | --- | --- |
| parse | Text layer and ruled tables with pdfplumber; pages with no text layer are rendered with pypdfium2, table rules erased, OCR'd with Tesseract, and tables rebuilt from word positions. Schedules split over a page break get their header copied to the continuation. HTML tables are parsed directly. | pages, scanned pages, tables, stitching, OCR confidence |
| classify | Keyword pass labelling each page (summary, property schedule, narrative, address appendix, Schedule III, commentary). The LLM extractor only sees relevant pages. | page labels |
| extract | Offline extractor or LLM. Every field carries `{page, quote}`. | extractor, assets, tokens |
| resolve | For metro, state or unknown locations: search the document for the asset name followed by an address, then the fund's prior reports in the register. | where the address came from |
| verify | Each quote must be on its cited page. Numbers must match exactly; long text may match fuzzily (OCR noise). | failed fields per asset |
| repair | LLM extractors only, conditional edge: failed fields go back to the model with the cited pages to re-quote. Unsupported values are removed. Then verify runs again. | fields re-quoted or removed |
| geocode | See below. | placements, corrections, uncertainty |
| validate | Record checks, document checks, quarter on quarter checks; routes each record. | review reasons |

Conditional edges: `extract -> resolve | verify` (resolve can be switched off for ablations) and `verify -> repair | geocode` (repair only when an LLM produced failing quotes and the round budget allows). The graph runs on a 30 line executor or compiles to a LangGraph `StateGraph`; `tests/test_pipeline.py` checks both give identical records.

`AgentConfig` switches steps off for ablations; `AgentConfig.baseline()` is one extraction call with no search, verification, repair or validation.

## Schema

`assetlens/schema.py`. An `AssetRecord` holds the extracted fields (name, type, address, city, state, zip, size, value, ownership), report date and fund, `citations: {field: {page, quote, verified, score}}`, placement (`lat`, `lon`, `geocode_method`, `geocode_score`, `location_radius_km`, `county_fips`, `location_precision`), `flags`, `confidence` and `status` (accepted, review, rejected). Fund share value is value times ownership.

## Validation and routing

Review flags (the record waits for a person): unverified citation, vague location, geocode failed, ownership outside 0-100, missing value, size out of range, duplicate asset, value jump over 25% since the prior quarter, address or type changed since the prior quarter.

Soft flags (accepted, lower confidence): city spelling corrected, state inferred, address found elsewhere in the document or in a prior report, gross cost rather than fair value, re-quoted by the repair loop, new since the prior quarter.

Document flags: values do not sum to the stated total (0.5% tolerance), property count differs from the stated count, assets missing since the prior report.

## Geolocation

1. Online, street addresses only (`ASSETLENS_ONLINE_GEOCODE=1`): US Census geocoder, then Nominatim. A hit counts only if its city and state match the record; results are cached.
2. Offline gazetteer: 3,400 US places (GeoNames, over 15,000 people) plus a curated list; misspelled cities are corrected by fuzzy match within the state; a missing state is inferred when one city dominates.
3. Metro assets get the principal city's centroid and a 45 to 70 km radius; state assets the state centroid and half its diagonal. Their hazard band is reported as the range over the uncertainty circle.
4. County by point in polygon against bundled Census boundaries, with a crosswalk for Connecticut's 2022 planning regions.

## Risk

`risk.py` scores accepted assets from each fund's latest report (earlier quarters stay in the store as history for quarter on quarter checks, and are not counted twice). Bands come from the county's national percentile of FEMA's expected annual building loss rate; expected annual loss is fund share times that rate; stress loss uses illustrative damage ratios per band. Exposure rolls up by hazard band, fund, region, state and asset type.

`events.py` runs footprints against the register: tracks (distance to the stretches of track at each wind strength, using observed wind radii from HURDAT2 where recorded) and polygons (inside, or within a buffer). With PostGIS, candidates are pre-filtered in the database with `ST_DWithin` on a GiST index before exact zoning.

## Storage

`store.py` has one interface and two backends. SQLite is the default and needs no setup. Postgres with PostGIS (`ASSETLENS_DATABASE_URL`) stores a `geography(Point)` column with a GiST index. Records are JSON documents plus query columns; every reviewer action is logged with the record before and after; alerts are kept.

## Evaluation

`evaluate.py` processes a corpus in report date order (so the agent sees prior quarters) and scores asset recall, field accuracy (digital and scanned), citation validity, error detection recall by error type, false flag rate (correct records of clean assets sent to review), straight through rate, register error rate (wrong fields in accepted records), geocode accuracy, and seconds, tokens and cost per document. It runs the baseline and ablations, and the citation guard experiment with a simulated hallucinating LLM.

Two suites: the core corpus (3 funds, 36 assets, 3 layouts, 3 injected errors) and the extended corpus (8 funds, 9 documents, 123 assets, 5 layouts, scanned and HTML documents, two quarters, 8 injected error types). Both are generated deterministically with ground truth by `assetlens/synth`.
