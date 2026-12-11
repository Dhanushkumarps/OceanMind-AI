"""Run: pytest backend/tests -q   (uses a temporary database, never touches data/oceanmind.db)"""
import os, sys, math, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
os.environ["DB_PATH"] = os.path.join(tempfile.mkdtemp(), "test.db")
import pytest
from fastapi.testclient import TestClient
from backend.app import qc, db
from backend.app.ingestion import sample, store
from backend.app.ingestion.argovis import _parse
from backend.app.main import app

@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        assert c.post("/api/ingest/sample").status_code == 200
        yield c

# ---- QC ----
def test_qc_impossible_temperature_is_invalid():
    assert qc.qc_value(61.0, 1, qc.TEMP_HARD, qc.TEMP_SOFT, "t")[0] == "invalid"

def test_qc_missing_and_argo_flags():
    assert qc.qc_value(None, 1, qc.TEMP_HARD, qc.TEMP_SOFT, "t")[0] == "missing"
    assert qc.qc_value(20.0, 4, qc.TEMP_HARD, qc.TEMP_SOFT, "t")[0] == "invalid"
    assert qc.qc_value(20.0, 3, qc.TEMP_HARD, qc.TEMP_SOFT, "t")[0] == "suspect"
    assert qc.qc_value(20.0, 1, qc.TEMP_HARD, qc.TEMP_SOFT, "t")[0] == "valid"

def test_invalid_coordinates_and_time():
    assert qc.qc_profile_header({"lat": 95, "lon": 60, "time": "2024-01-01T00:00:00Z", "levels": [1]})[0] == "invalid"
    assert qc.qc_profile_header({"lat": 10, "lon": 60, "time": "garbage", "levels": [1]})[0] == "invalid"

def test_depth_from_pressure_reasonable():
    assert 990 < qc.pressure_to_depth(1000, 15) < 1000

# ---- ingestion ----
def test_duplicates_and_originals_preserved(client):
    c = db.connect()
    assert c.execute("SELECT COUNT(*) FROM profiles WHERE external_id LIKE '%_dup'").fetchone()[0] == 0   # duplicate skipped
    assert c.execute("SELECT COUNT(*) FROM measurements WHERE temperature=99.9").fetchone()[0] >= 1       # original kept
    assert c.execute("SELECT COUNT(*) FROM measurements WHERE temperature=99.9 AND temp_status!='invalid'").fetchone()[0] == 0
    again = store.store_profiles(c, sample.generate(), "SYNTHETIC_SAMPLE")
    assert again["stored"] == 0                                                                         # idempotent

def test_argovis_parser_shape():
    doc = {"_id": "4901234_007", "timestamp": "2024-03-01T00:00:00.000Z", "geolocation": {"type": "Point", "coordinates": [65.0, 15.0]},
           "metadata": ["4901234_m0"], "data_info": [["pressure", "temperature", "salinity"], [], []], "data": [[5, 10], [28.1, 27.9], [35.8, 35.9]]}
    p = _parse(doc)
    assert p["wmo"] == "4901234" and p["cycle"] == 7 and len(p["levels"]) == 2 and p["lat"] == 15.0

# ---- analytics ----
def test_detector_finds_injected_event_with_few_false_positives(client):
    r = client.post("/api/analytics/run", json={}).json()
    assert r["status"] == "ok" and r["anomalies_flagged"] > 0
    c = db.connect()
    total = c.execute("SELECT COUNT(*) FROM anomalies").fetchone()[0]
    inside = c.execute("""SELECT COUNT(*) FROM anomalies a JOIN profiles p ON p.id=a.profile_id
        WHERE p.lat BETWEEN 15 AND 22 AND p.lon BETWEEN 60 AND 68 AND p.time>='2024-11-10'""").fetchone()[0]
    assert inside / total > 0.9            # injected event recovered
    assert (total - inside) <= 0.05 * total + 2

def test_baseline_sample_sizes_recorded(client):
    b = client.get("/api/baselines").json()
    assert b and all(x["sample_count"] >= 10 for x in b)

def test_anomaly_detail_has_evidence(client):
    a = client.get("/api/anomalies?limit=1").json()["items"][0]
    d = client.get(f"/api/anomalies/{a['id']}").json()
    assert d["neighbors"] and d["baseline_profile"] and d["measurements"] and d["limitations"]

def test_unknown_anomaly_404(client):
    assert client.get("/api/anomalies/999999").status_code == 404

# ---- forecast ----
def test_forecast_chronological_and_baseline_compared(client):
    r = client.post("/api/forecast", json={"horizon": 3}).json()
    assert r["available"] and len(r["forecast"]) == 3
    assert {m["model"] for m in r["metrics"]} >= {"persistence", "monthly_climatology"}

def test_forecast_unavailable_with_tiny_region(client):
    r = client.post("/api/forecast", json={"lat_min": 0, "lat_max": 1, "lon_min": 0, "lon_max": 1}).json()
    assert r["available"] is False and r["reason"]

# ---- monitoring ----
def test_alert_deduplication(client):
    rid = client.post("/api/monitoring-regions", json={"name": "t", "lat_min": 10, "lat_max": 25, "lon_min": 55, "lon_max": 75}).json()["id"]
    first = client.post(f"/api/monitoring-regions/{rid}/run").json()["new_alerts"]
    second = client.post(f"/api/monitoring-regions/{rid}/run").json()["new_alerts"]
    assert first > 0 and second == 0

def test_region_validation(client):
    assert client.post("/api/monitoring-regions", json={"name": "bad", "lat_min": 20, "lat_max": 10, "lon_min": 0, "lon_max": 1}).status_code == 422

# ---- copilot grounding ----
def test_copilot_only_reports_real_ids(client):
    r = client.post("/api/copilot/chat", json={"message": "What anomalies were detected in the last 30 days?"}).json()
    ids = {s["id"] for s in r["sources"] if s["type"] == "anomaly"}
    c = db.connect()
    assert ids and all(c.execute("SELECT 1 FROM anomalies WHERE id=?", (i,)).fetchone() for i in ids)
    assert "get_anomalies" in r["tools"]

def test_copilot_admits_missing_data(client):
    r = client.post("/api/copilot/chat", json={"message": "compare the arabian sea and bay of bengal"}).json()
    assert "no valid profiles" in r["answer"]

def test_copilot_unknown_anomaly(client):
    assert "couldn't find" in client.post("/api/copilot/chat", json={"message": "explain anomaly 99999"}).json()["answer"]

def test_argovis_without_key_returns_clear_error(client):
    os.environ.pop("ARGOVIS_API_KEY", None)
    r = client.post("/api/ingest/argovis", json={"start": "2024-01-01", "end": "2024-02-01"})
    assert r.status_code == 502 and "ARGOVIS_API_KEY" in r.json()["detail"]

# ---- v1.0 additions ----
def test_salinity_event_detected_and_clustered(client):
    r = client.post("/api/analytics/run", json={"parameter": "all"}).json()
    assert r["status"] == "ok" and r["events_found"] >= 2
    ev = client.get("/api/events").json()
    assert {e["parameter"] for e in ev} >= {"temperature", "salinity"}
    sal = next(e for e in ev if e["parameter"] == "salinity")
    assert 8 <= sal["centroid_lat"] <= 14.5 and 69 <= sal["centroid_lon"] <= 75.5      # near the injected freshening box
    assert sal["n_floats"] >= 2 and sal["corroboration"] == "multi-float corroborated"
    d = client.get(f"/api/events/{sal['id']}").json()
    assert d["anomalies"] and "not a confirmed" in d["summary"]

def test_method_benchmark_ranks_seasonal_detector_well(client):
    r = client.post("/api/analytics/evaluate", json={"parameter": "temperature"}).json()
    assert r["ground_truth_available"] and len(r["results"]) == 5
    by = {x["method"].split(" ")[0]: x for x in r["results"]}
    assert by["seasonal_robust_z"]["recall"] > 0.9 and by["seasonal_robust_z"]["precision"] > 0.9
    assert by["naive_zscore"]["recall"] < by["seasonal_robust_z"]["recall"]              # season-awareness matters

def test_report_csv_timeseries_coverage(client):
    html = client.get("/api/report"); assert html.status_code == 200 and "SYNTHETIC DATA" in html.text and "Candidate events" in html.text
    csv_ = client.get("/api/export/anomalies.csv"); assert csv_.headers["content-type"].startswith("text/csv") and csv_.text.count("\n") > 10
    ts = client.get("/api/timeseries?depth_bin=0-50%20m").json(); assert ts["monthly"] and ts["baseline"]
    cov = client.get("/api/coverage").json(); assert cov and cov[0]["valid"] > 0

def test_copilot_follow_up_uses_context(client):
    a = client.get("/api/anomalies?limit=1").json()["items"][0]["id"]
    r = client.post("/api/copilot/chat", json={"message": "explain this in simple language", "context_anomaly_id": a}).json()
    assert r["focus_anomaly_id"] == a and f"#{a}" in r["answer"]
    r2 = client.post("/api/copilot/chat", json={"message": "where are the candidate events?"}).json()
    assert "get_events" in r2["tools"] and any(s["type"] == "event" for s in r2["sources"])
    assert client.post("/api/copilot/chat", json={"message": "generate a report"}).json()["links"][0]["url"] == "/api/report"

def test_salinity_forecast_param(client):
    r = client.post("/api/forecast", json={"parameter": "salinity", "depth_bin": "0-50 m"}).json()
    assert r["available"] and r["parameter"] == "salinity" and any(m["model"] == "random_forest_seasonal" for m in r["metrics"])

def test_migrations_idempotent_and_versioned(client):
    c = db.connect(); db.init_db(c); db.init_db(c)
    assert c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0] == 2
    assert client.get("/api/health").json()["schema_version"] == 2

def test_rate_limit_returns_429(client):
    from backend.app import main
    old = main.RATE_LIMIT; main.RATE_LIMIT = 3; main._hits.clear()
    try:
        codes = [client.get("/api/health").status_code for _ in range(6)]
        assert 429 in codes
    finally:
        main.RATE_LIMIT = old; main._hits.clear()
