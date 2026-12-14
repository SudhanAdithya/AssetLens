# Data sources

Everything AssetLens needs to run offline is bundled in `assetlens/data`. `scripts/build_data.py` rebuilds each file from its public source.

| File | Contents | Source | Terms |
| --- | --- | --- | --- |
| `nri_counties_v120.csv` | Per county (3,144 counties, 50 states and DC): FEMA Risk Index rating and expected annual building loss rate (EALB / EXPB, stored as `round(10 * (log10(rate) + 8))`) for hurricane, inland flooding, coastal flooding and wildfire | FEMA National Risk Index v1.20 (December 2025), `NRI_Table_Counties.zip`, fema.gov | US government work, public domain |
| `nri_meta.json` | Rating codes, provenance, building loss rate per rating class across all NRI counties | as above | public domain |
| `us_counties.geojson` | County boundaries simplified to about 1 km | US Census Bureau 2010 cartographic boundaries via github.com/plotly/datasets | public domain (Census) |
| `states.json` | State centroids and bounding boxes | derived from the county boundaries | public domain |
| `hurdat2_1950_2015.csv` | Six hourly best tracks (position, wind, 34 and 64 kt wind radii from 2004) for 532 Atlantic storms that reached tropical storm or hurricane strength near the US, 1950-2015 | NOAA National Hurricane Center HURDAT2, cleaned CSV via github.com/residentmario/hurdat2 | US government work, public domain |
| `gazetteer.csv` | 3,407 US places with coordinates and population | GeoNames (places over 15,000 people) via the geonamescache package, plus a curated city list | GeoNames: CC BY 4.0 |
| `illustrative_model.json` | v0 coastline points, state wildfire bands, placeholder damage ratios, illustrative scenarios | made up for demonstration | MIT (this project) |
| `events/*.geojson` | An NHC style forecast cone and a fire perimeter | made up for demonstration, labelled illustrative | MIT (this project) |

## Online services (optional)

| Service | Used for | Setting |
| --- | --- | --- |
| US Census Geocoder | street level coordinates | `ASSETLENS_ONLINE_GEOCODE=1` |
| Nominatim (OpenStreetMap) | geocoding fallback; set `ASSETLENS_NOMINATIM_UA` to identify yourself per its usage policy | `ASSETLENS_ONLINE_GEOCODE=1` |
| FEMA National Flood Hazard Layer | flood zone at street level points | `ASSETLENS_ONLINE_HAZARDS=1` |
| NOAA NHC `CurrentStorms.json` and cone KMZ | live forecast cones | `assetlens event --nhc`, dashboard |
| NIFC WFIGS current interagency perimeters | live wildfire perimeters | `assetlens event --fires`, dashboard |
| SEC EDGAR | REIT 10-K filings | `scripts/fetch_public_docs.py` |
| CARTO / OpenStreetMap tiles | dashboard basemap | always (browser) |

## Notes and caveats

* NRI v1.20 renamed riverine flooding to inland flooding (`IFLD`) and uses Connecticut's 2022 planning regions; `geo.py` maps the 2010 Connecticut counties to the planning region holding most of each county.
* The NRI is a community level index. County loss rates are a screening measure, not a property level assessment, and they blur flood risk in particular.
* HURDAT2 is the post season best track record, so replays show what happened, not what was forecast. Damage ratios applied to replays are illustrative.
* Refresh the NRI table with the official CSV: `python scripts/build_data.py --nri-csv NRI_Table_Counties.csv`.
