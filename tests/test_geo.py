"""Geocoding: gazetteer, fuzzy cities, state inference, metro and state precision, counties, online geocoders."""
from assetlens import geo
from assetlens.schema import AssetRecord
from tests.conftest import FakeResponse


def rec(**kw):
    base = dict(doc_id="d", asset_name="a")
    base.update(kw)
    return AssetRecord(**base)


def test_city_centroid_fuzzy_and_inferred_state():
    r = geo.geocode(rec(city="Pittsburg", state="PA", location_precision="city"), online=False)
    assert r.city == "Pittsburgh" and "city_fuzzy_match" in r.flags and r.county_fips == "42003"
    r = geo.geocode(rec(city="Boise", location_precision="city"), online=False)
    assert r.state == "ID" and "state_inferred" in r.flags
    r = geo.geocode(rec(city="Springfield", location_precision="city"), online=False)
    assert "geocode_failed" in r.flags  # ambiguous without a state


def test_metro_and_state_precision_carry_uncertainty():
    m = geo.geocode(rec(city="Dallas-Fort Worth", location_precision="metro"), online=False)
    assert m.state == "TX" and m.geocode_method == "metro_centroid" and m.location_radius_km >= 60
    s = geo.geocode(rec(state="Texas", location_precision="state"), online=False)
    assert s.geocode_method == "state_centroid" and s.location_radius_km > 300


def test_county_lookup_and_connecticut_crosswalk():
    assert geo.county_for(29.7604, -95.3698)[0] == "48201"  # Harris County, TX
    fips, name, crosswalked = geo.county_for(41.7658, -72.6734)  # Hartford, CT
    assert fips == "09110" and crosswalked  # NRI v1.20 uses CT planning regions


def test_online_geocoder_accepts_only_matching_city_and_state(fake_session):
    census = {"result": {"addressMatches": [{"coordinates": {"x": -95.30, "y": 29.75},
                                              "matchedAddress": "3840 COMMERCE ST, HOUSTON, TX, 77003",
                                              "addressComponents": {"city": "HOUSTON", "state": "TX", "zip": "77003"}}]}}
    s = fake_session({"geocoding.geo.census.gov": FakeResponse(census)})
    r = geo.geocode(rec(address="3840 Commerce Street", city="Houston", state="TX", location_precision="street"),
                    online=True, session=s)
    assert r.geocode_method == "census_street" and r.zip == "77003" and r.location_radius_km == 0.1


def test_online_geocoder_falls_back_and_rejects_wrong_city(fake_session):
    wrong = {"result": {"addressMatches": [{"coordinates": {"x": -96.8, "y": 32.7}, "matchedAddress": "x",
                                             "addressComponents": {"city": "DALLAS", "state": "TX"}}]}}
    nominatim = [{"lat": "29.70", "lon": "-95.40", "importance": 0.4, "display_name": "x",
                  "address": {"city": "Houston", "ISO3166-2-lvl4": "US-TX", "postcode": "77005"}}]
    s = fake_session({"census.gov": FakeResponse(wrong), "nominatim": FakeResponse(nominatim)})
    r = geo.geocode(rec(address="10 Main Street", city="Houston", state="TX", location_precision="street"),
                    online=True, session=s)
    assert r.geocode_method == "nominatim_street" and abs(r.lat - 29.70) < 1e-9
    # both disagree: fall back to the city centroid and say so
    s2 = fake_session({"census.gov": FakeResponse(wrong), "nominatim": FakeResponse([])})
    r2 = geo.geocode(rec(address="11 Main Street", city="Houston", state="TX", location_precision="street"),
                     online=True, session=s2)
    assert r2.geocode_method == "gazetteer_city_centroid" and "geocode_city_centroid_fallback" in r2.flags


def test_online_results_are_cached(fake_session):
    census = {"result": {"addressMatches": [{"coordinates": {"x": -80.2, "y": 25.77}, "matchedAddress": "x",
                                              "addressComponents": {"city": "MIAMI", "state": "FL"}}]}}
    s = fake_session({"census.gov": FakeResponse(census)})
    for _ in range(3):
        geo.geocode(rec(address="1 Ocean Drive", city="Miami", state="FL", location_precision="street"),
                    online=True, session=s)
    assert len(s.calls) == 1
