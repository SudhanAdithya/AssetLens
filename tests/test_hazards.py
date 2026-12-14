"""Hazard scoring with FEMA NRI and NOAA HURDAT2, exposure roll ups, NFHL overlay."""
from assetlens.hazards import hurdat, nri
from assetlens.hazards.nfhl import flood_zone, zone_to_band
from assetlens.pipeline import process
from assetlens.risk import current_only, portfolio_exposure, score_asset
from assetlens.schema import AssetRecord
from tests.conftest import FakeResponse


def test_nri_bands_follow_fema_loss_rates():
    harris = nri.county_bands("48201")  # Houston
    assert harris["bands"]["hurricane"] == "high" and harris["ratings"]["hurricane"] == "Very High"
    la = nri.county_bands("06037")  # Los Angeles
    assert la["bands"]["wildfire"] == "high" and la["bands"]["hurricane"] == "low"
    cook = nri.county_bands("17031")  # Chicago
    assert cook["bands"]["hurricane"] == "low" and cook["bands"]["wildfire"] == "low"
    assert 0 < harris["annual_loss_rate"]["hurricane"] < 0.01
    assert len(nri.table()) == 3144


def test_hurricane_history_and_storm_catalog():
    assert hurdat.passes_near(25.77, -80.19) > hurdat.passes_near(41.88, -87.63) == 0  # Miami vs Chicago
    names = [e["name"] for e in hurdat.catalog()]
    assert "Katrina (2005)" in names and "Andrew (1992)" in names and "Sandy (2012)" in names
    ev = hurdat.storm_event(hurdat.find_storm("Katrina 2005"))
    assert ev["zones"][0]["tracks"] and ev["zones"][0]["radius_km"] > 0


def test_vague_locations_get_a_band_range():
    r = AssetRecord(doc_id="d", asset_name="a", city="Los Angeles", state="CA", lat=34.05, lon=-118.24,
                    location_precision="metro", location_radius_km=70, value_usd=1e8, ownership_pct=100)
    s = score_asset(r, "nri")
    assert s["band_range"] is not None and set(s["band_range"]) == {"hurricane", "flood", "wildfire"}


def test_exposure_counts_each_funds_latest_report_only(extended):
    _, q1, _ = process(extended / "bluewater_2026q1.pdf")
    _, q2, _ = process(extended / "bluewater_2026q2.pdf", history=q1)
    both = q1 + q2
    assert len(current_only(both)) == len(q2)
    exp = portfolio_exposure(both)
    assert exp["asset_count"] == sum(r.status == "accepted" for r in q2)
    assert set(exp["by_region"]) <= {"South", "Northeast", "Midwest", "West"}
    assert exp["annual_loss_usd"] > 0 and exp["stress_loss_usd"] > 0


def test_illustrative_model_still_available(corpus):
    records = process(corpus / "harborline_2026q2.pdf")[1]
    exp = portfolio_exposure(records, model_name="illustrative")
    assert exp["model"] == "illustrative" and exp["by_hazard"]["hurricane"]["high"] > 0


def test_nfhl_zone_mapping_and_query(fake_session):
    assert zone_to_band("AE", None) == "high" and zone_to_band("VE", None) == "high"
    assert zone_to_band("X", "0.2 PCT ANNUAL CHANCE FLOOD HAZARD") == "medium"
    assert zone_to_band("X", "AREA OF MINIMAL FLOOD HAZARD") == "low" and zone_to_band("D", None) is None
    s = fake_session({"NFHL": FakeResponse({"features": [{"attributes": {"FLD_ZONE": "AE", "ZONE_SUBTY": None,
                                                                         "SFHA_TF": "T"}}]})})
    z = flood_zone(29.76123, -95.36123, session=s)
    assert z["band"] == "high" and s.calls[0][2]["geometryType"] == "esriGeometryPoint"
