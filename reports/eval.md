# AssetLens evaluation

Corpus `corpus`: 3 documents, 36 assets. Extractor `heuristic`. Generated 2026-12-13 20:50 UTC.

## Headline metrics

| Metric | Value | Target |
| --- | --- | --- |
| Asset recall | 100.0% | 98% |
| Field accuracy | 100.0% |  |
| Field accuracy, digital | 100.0% | 95% |
| Field accuracy, scanned | n/a | 85% |
| Citation validity | 100.0% | 99% |
| Error detection recall | 100.0% | 90% |
| False flag rate | 0.0% | under 10% |
| Straight through rate | 97.2% |  |
| Register error rate | 0.0% |  |
| Geocode accuracy (250 m) | 100.0% | 90% |
| Median geocode error | 0.0 km | |
| Seconds per document | 0.081 | |
| Tokens per document | 0 | |
| Cost per document | $0.0000 | |

## Injected errors

| Error | Expected | Caught |
| --- | --- | --- |
| city_fuzzy_match | 1 | 1 |
| resolved_from_other_page | 1 | 1 |
| total_mismatch | 1 | 1 |
| vague_location | 1 | 1 |

## By document

| Document | Layout | Scanned | Assets found | Field accuracy | Errors caught | In review | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| cedar_ridge_2026q2 | narrative (pdf) | no | 12/12 | 100.0% | 2/2 | 1 | 0.13 |
| harborline_2026q2 | table_a (pdf) | no | 12/12 | 100.0% | 1/1 | 0 | 0.06 |
| northgate_2026q2 | table_b (pdf) | no | 12/12 | 100.0% | 1/1 | 0 | 0.05 |

## Baseline and ablations

The single call baseline is one extraction pass with no location search, no quote check, no repair and no validation; geocoding still runs, so city misspellings are still corrected.

| Run | Recall | Field acc. | Error recall | False flags | Straight through | Register errors |
| --- | --- | --- | --- | --- | --- | --- |
| agent (full) | 100.0% | 100.0% | 100.0% | 0.0% | 97.2% | 0.0% |
| single call baseline | 100.0% | 100.0% | 25.0% | 0.0% | 100.0% | 0.0% |
| no location search | 100.0% | 100.0% | 75.0% | 0.0% | 94.4% | 0.0% |
| no citation check | 100.0% | 100.0% | 100.0% | 0.0% | 97.2% | 0.0% |

## Citation guard under simulated hallucination

A simulated LLM (provider `mock`) returns the true values but corrupts about 15% of records: one number changed and backed by an invented quote. This isolates what the citation check and the repair loop do; it is a simulation, not a model benchmark.

| Run | Recall | Field acc. | Error recall | False flags | Straight through | Register errors |
| --- | --- | --- | --- | --- | --- | --- |
| agent (full) | 100.0% | 100.0% | 100.0% | 0.0% | 97.2% | 0.0% |
| no repair loop | 100.0% | 95.4% | 100.0% | 0.0% | 69.4% | 0.0% |
| no citation check | 100.0% | 95.4% | 100.0% | 0.0% | 97.2% | 4.8% |
| single call baseline | 100.0% | 95.4% | 25.0% | 0.0% | 100.0% | 4.6% |

## Notes

* Synthetic street addresses are invented, so geocode accuracy measures placement in the right city (the offline geocoder uses city centroids). Street level accuracy needs real addresses and `ASSETLENS_ONLINE_GEOCODE=1`.
* The offline extractor was written with these layouts in view, so its scores are an upper bound for layouts it knows. Run with `--llm <provider>` to score a model, and add new layouts to test transfer.
* Register error rate counts wrong fields in records the agent accepted without review: the errors a user of the register would actually see.
