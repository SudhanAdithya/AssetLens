# AssetLens evaluation, extended suite

Corpus `corpus/extended`: 9 documents, 123 assets. Extractor `heuristic`. Generated 2026-12-13 20:50 UTC.

## Headline metrics

| Metric | Value | Target |
| --- | --- | --- |
| Asset recall | 82.9% | 98% |
| Field accuracy | 99.8% |  |
| Field accuracy, digital | 99.8% | 95% |
| Field accuracy, scanned | n/a | 85% |
| Citation validity | 100.0% | 99% |
| Error detection recall | 100.0% | 90% |
| False flag rate | 0.0% | under 10% |
| Straight through rate | 97.1% |  |
| Register error rate | 0.0% |  |
| Geocode accuracy (250 m) | 100.0% | 90% |
| Median geocode error | 0.0 km | |
| Seconds per document | 0.067 | |
| Tokens per document | 0 | |
| Cost per document | $0.0000 | |

## Injected errors

| Error | Expected | Caught |
| --- | --- | --- |
| city_fuzzy_match | 1 | 1 |
| count_mismatch | 1 | 1 |
| ownership_out_of_range | 1 | 1 |
| resolved_from_other_page | 1 | 1 |
| resolved_from_prior_report | 1 | 1 |
| total_mismatch | 1 | 1 |
| vague_location | 1 | 1 |
| value_jump | 1 | 1 |

## By document

| Document | Layout | Scanned | Assets found | Field accuracy | Errors caught | In review | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| bluewater_2026q1 | split_table (pdf) | no | 22/22 | 100.0% | 0/0 | 0 | 0.12 |
| bluewater_2026q2 | split_table (pdf) | no | 22/22 | 100.0% | 2/2 | 1 | 0.05 |
| cedar_ridge_2026q2 | narrative (pdf) | no | 12/12 | 100.0% | 2/2 | 1 | 0.07 |
| harborline_2026q2 | table_a (pdf) | no | 12/12 | 100.0% | 1/1 | 0 | 0.04 |
| lakefront_2026q2 | table_a (pdf) | yes | 0/11 | n/a | 0/0 | 0 | 0.26 |
| northgate_2026q2 | table_b (pdf) | no | 12/12 | 100.0% | 1/1 | 0 | 0.02 |
| prairie_2026q2 | narrative (pdf) | yes | 0/10 | n/a | 0/0 | 0 | 0.01 |
| summit_2026q2 | html_schedule (html) | no | 12/12 | 98.6% | 1/1 | 1 | 0.0 |
| sunbelt_2026q2 | table_b (pdf) | no | 10/10 | 100.0% | 1/1 | 0 | 0.02 |

## Baseline and ablations

The single call baseline is one extraction pass with no location search, no quote check, no repair and no validation; geocoding still runs, so city misspellings are still corrected.

| Run | Recall | Field acc. | Error recall | False flags | Straight through | Register errors |
| --- | --- | --- | --- | --- | --- | --- |
| agent (full) | 82.9% | 99.8% | 100.0% | 0.0% | 97.1% | 0.0% |
| single call baseline | 82.9% | 99.8% | 12.5% | 0.0% | 100.0% | 0.2% |
| no location search | 82.9% | 99.8% | 75.0% | 0.0% | 95.1% | 0.0% |
| no citation check | 82.9% | 99.8% | 100.0% | 0.0% | 97.1% | 0.0% |

## Citation guard under simulated hallucination

A simulated LLM (provider `mock`) returns the true values but corrupts about 15% of records: one number changed and backed by an invented quote. This isolates what the citation check and the repair loop do; it is a simulation, not a model benchmark.

| Run | Recall | Field acc. | Error recall | False flags | Straight through | Register errors |
| --- | --- | --- | --- | --- | --- | --- |
| agent (full) | 82.9% | 99.8% | 100.0% | 0.0% | 97.1% | 0.0% |
| no repair loop | 82.9% | 96.1% | 100.0% | 0.0% | 75.5% | 0.0% |
| no citation check | 82.9% | 96.1% | 100.0% | 0.0% | 96.1% | 3.6% |
| single call baseline | 82.9% | 96.1% | 12.5% | 0.0% | 100.0% | 3.9% |

## Notes

* Synthetic street addresses are invented, so geocode accuracy measures placement in the right city (the offline geocoder uses city centroids). Street level accuracy needs real addresses and `ASSETLENS_ONLINE_GEOCODE=1`.
* The offline extractor was written with these layouts in view, so its scores are an upper bound for layouts it knows. Run with `--llm <provider>` to score a model, and add new layouts to test transfer.
* Register error rate counts wrong fields in records the agent accepted without review: the errors a user of the register would actually see.
