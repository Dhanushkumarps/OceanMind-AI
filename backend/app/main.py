import csv, io, logging, os, threading, time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from . import db, analytics as A, forecast as F, copilot as C, report as R
from .ingestion import sample, store, argovis

try:  # optional .env support without extra dependency
    for line in (db.ROOT / ".env").read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1); os.environ.setdefault(k.strip(), v.strip())
except FileNotFoundError:
    pass

VERSION = "1.0.0"
log = logging.getLogger("oceanmind"); logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

@asynccontextmanager
async def lifespan(_):
    c = db.connect(); db.init_db(c)
    if os.getenv("OCEANMIND_AUTOSEED") == "1" and not c.execute("SELECT 1 FROM profiles LIMIT 1").fetchone():
        try:   # first launch via run.py: preload the synthetic demo so the dashboard is never empty
            store.store_profiles(c, sample.generate(), "SYNTHETIC_SAMPLE")
            for par in ("temperature", "salinity"): A.run_detection(c, par)
            c.execute("INSERT INTO regions(name,lat_min,lat_max,lon_min,lon_max,parameters,frequency_hours,created_at) VALUES('Arabian Sea',5,27,50,78,'temperature,salinity',24,?)",
                      (datetime.now(timezone.utc).isoformat(timespec="seconds"),)); c.commit(); run_region(c, 1)
            log.info("Demo data preloaded (synthetic).")
        except Exception:
            log.exception("Auto-seed failed; use the Load demo data button instead.")
    if int(os.getenv("MONITOR_INTERVAL_MINUTES", "0")) > 0:
        threading.Thread(target=_scheduler, args=(int(os.getenv("MONITOR_INTERVAL_MINUTES")),), daemon=True).start()
    yield

app = FastAPI(title="OceanMind AI", version=VERSION, description="Ocean monitoring, anomaly detection, forecasting and grounded AI Copilot API.", lifespan=lifespan)
if os.getenv("CORS_ORIGINS"):
    app.add_middleware(CORSMiddleware, allow_origins=os.environ["CORS_ORIGINS"].split(","), allow_methods=["*"], allow_headers=["*"])

_hits = defaultdict(deque); RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_MIN", "600"))

@app.middleware("http")
async def guard(request: Request, call_next):
    """Per-client rate limit (in-memory) + access log with timing. Replace with Redis-backed limiting for multi-process deployments."""
    if request.url.path.startswith("/api"):
        ip, now = (request.client.host if request.client else "?"), time.time(); q = _hits[ip]
        while q and now - q[0] > 60: q.popleft()
        if len(q) >= RATE_LIMIT: return JSONResponse({"detail": "Rate limit exceeded. Try again in a minute."}, status_code=429)
        q.append(now)
    t0 = time.time(); resp = await call_next(request)
    if request.url.path.startswith("/api"): log.info("%s %s -> %s (%.0f ms)", request.method, request.url.path, resp.status_code, (time.time() - t0) * 1000)
    return resp

@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("Unhandled error on %s", request.url.path)
    return JSONResponse({"detail": "Internal server error. See server log for details."}, status_code=500)
FRONT = db.ROOT / "frontend"

def conn_():
    c = db.connect(); db.init_db(c); return c

# ---------- schemas ----------
class RunReq(BaseModel):
    parameter: str = Field("temperature", pattern="^(temperature|salinity|all)$")
    eval_days: int = Field(60, ge=7, le=365)
    threshold: float = Field(3.5, ge=2.0, le=10.0)

class ArgoReq(BaseModel):
    lat_min: float = Field(8, ge=-90, le=90); lat_max: float = Field(24, ge=-90, le=90)
    lon_min: float = Field(55, ge=-180, le=180); lon_max: float = Field(75, ge=-180, le=180)
    start: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$"); end: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")

class ForecastReq(BaseModel):
    parameter: str = Field("temperature", pattern="^(temperature|salinity)$")
    depth_bin: str = "0-50 m"; horizon: int = Field(3, ge=1, le=6)
    lat_min: Optional[float] = None; lat_max: Optional[float] = None; lon_min: Optional[float] = None; lon_max: Optional[float] = None

class RegionReq(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    lat_min: float = Field(..., ge=-90, le=90); lat_max: float = Field(..., ge=-90, le=90)
    lon_min: float = Field(..., ge=-180, le=180); lon_max: float = Field(..., ge=-180, le=180)
    parameters: list[str] = ["temperature"]; frequency_hours: int = Field(24, ge=1, le=720)

class RegionPatch(BaseModel):
    enabled: Optional[bool] = None; frequency_hours: Optional[int] = Field(None, ge=1, le=720); parameters: Optional[list[str]] = None

class ChatReq(BaseModel):
    message: str = Field(..., min_length=1, max_length=500)
    context_anomaly_id: Optional[int] = None

# ---------- data ----------
@app.get("/api/health")
def health():
    c = conn_()
    return {"status": "ok", "version": VERSION, "time": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "schema_version": c.execute("SELECT MAX(version) FROM schema_version").fetchone()[0], "profiles": c.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]}

@app.get("/api/overview")
def overview():
    c = conn_(); q = lambda s: c.execute(s).fetchone()[0]
    last = c.execute("SELECT started_at, source FROM ingestion_log ORDER BY id DESC LIMIT 1").fetchone()
    return {"profiles": q("SELECT COUNT(*) FROM profiles"), "profiles_valid": q("SELECT COUNT(*) FROM profiles WHERE qc_status='valid'"),
            "valid_observations": q("SELECT COUNT(*) FROM measurements m JOIN profiles p ON p.id=m.profile_id WHERE p.qc_status='valid' AND m.temp_status='valid'"),
            "floats": q("SELECT COUNT(*) FROM floats"), "anomalies": q("SELECT COUNT(*) FROM anomalies"), "events": q("SELECT COUNT(*) FROM events"),
            "regions": q("SELECT COUNT(*) FROM regions WHERE enabled=1"), "alerts_new": q("SELECT COUNT(*) FROM alerts WHERE status='new'"),
            "last_ingest": dict(last) if last else None,
            "data_start": q("SELECT MIN(time) FROM profiles WHERE qc_status='valid'"), "data_end": q("SELECT MAX(time) FROM profiles WHERE qc_status='valid'"),
            "sources": [r[0] for r in c.execute("SELECT DISTINCT source FROM profiles")],
            "by_severity": db.rows(c.execute("SELECT severity, depth_bin, COUNT(*) n FROM anomalies GROUP BY severity, depth_bin"))}

@app.get("/api/map")
def map_points():
    c = conn_()
    pts = db.rows(c.execute("""SELECT p.id, f.wmo_id, p.lat, p.lon, p.time, p.source FROM profiles p JOIN floats f ON f.id=p.float_id
        WHERE p.qc_status!='invalid' AND p.id IN (SELECT MAX(id) FROM profiles WHERE qc_status!='invalid' GROUP BY float_id)"""))
    an = db.rows(c.execute("""SELECT a.id, a.parameter, a.depth_bin, a.severity, a.robust_z, a.deviation, p.lat, p.lon, p.time FROM anomalies a
        JOIN profiles p ON p.id=a.profile_id ORDER BY ABS(a.robust_z) DESC"""))
    return {"floats": pts, "anomalies": an}

@app.get("/api/profiles")
def profiles(lat_min: float = -90, lat_max: float = 90, lon_min: float = -180, lon_max: float = 180,
             date_from: Optional[str] = None, date_to: Optional[str] = None, qc: Optional[str] = None,
             limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)):
    c = conn_()
    w, a = ["p.lat BETWEEN ? AND ?", "p.lon BETWEEN ? AND ?"], [lat_min, lat_max, lon_min, lon_max]
    if date_from: w.append("p.time >= ?"); a.append(date_from)
    if date_to: w.append("p.time <= ?"); a.append(date_to + "T23:59:59Z")
    if qc: w.append("p.qc_status = ?"); a.append(qc)
    where = " AND ".join(w)
    total = c.execute(f"SELECT COUNT(*) FROM profiles p WHERE {where}", a).fetchone()[0]
    items = db.rows(c.execute(f"SELECT p.id, f.wmo_id, p.cycle, p.time, p.lat, p.lon, p.source, p.qc_status FROM profiles p JOIN floats f ON f.id=p.float_id WHERE {where} ORDER BY p.time DESC LIMIT ? OFFSET ?", a + [limit, offset]))
    return {"total": total, "items": items}

@app.get("/api/profiles/{pid}")
def profile(pid: int):
    c = conn_(); p = c.execute("SELECT p.*, f.wmo_id FROM profiles p JOIN floats f ON f.id=p.float_id WHERE p.id=?", (pid,)).fetchone()
    if not p: raise HTTPException(404, "Profile not found")
    return {"profile": dict(p), "measurements": db.rows(c.execute("SELECT pressure,depth,temperature,salinity,temp_status,sal_status,qc_reason FROM measurements WHERE profile_id=? ORDER BY pressure", (pid,)))}

# ---------- ingestion ----------
@app.post("/api/ingest/sample")
def ingest_sample():
    c = conn_(); stats = store.store_profiles(c, sample.generate(), "SYNTHETIC_SAMPLE")
    return {"source": "SYNTHETIC_SAMPLE", "warning": "Synthetic development data, not real observations.", **stats}

@app.post("/api/ingest/argovis")
def ingest_argovis(req: ArgoReq):
    try:
        profs = argovis.fetch(req.lat_min, req.lat_max, req.lon_min, req.lon_max, req.start, req.end)
    except Exception as e:
        raise HTTPException(502, str(e))
    return {"source": "argovis", **store.store_profiles(conn_(), profs, "ARGOVIS")}

@app.post("/api/data/reset")
def reset():
    c = conn_()
    for t in ("alerts", "anomalies", "baselines", "measurements", "profiles", "floats", "ingestion_log"): c.execute(f"DELETE FROM {t}")
    c.commit(); return {"status": "cleared"}

# ---------- analytics ----------
@app.post("/api/analytics/run")
def run_analysis(req: RunReq):
    c = conn_()
    if req.parameter != "all": return A.run_detection(c, req.parameter, req.eval_days, req.threshold)
    runs = [A.run_detection(c, p, req.eval_days, req.threshold) for p in ("temperature", "salinity")]
    ok = [r for r in runs if r["status"] == "ok"]
    if not ok: return runs[0]
    return {"status": "ok", "runs": runs, "anomalies_flagged": sum(r["anomalies_flagged"] for r in ok), "events_found": sum(r["events_found"] for r in ok)}

@app.post("/api/analytics/evaluate")
def evaluate(req: RunReq):
    return A.evaluate_methods(conn_(), "temperature" if req.parameter == "all" else req.parameter, req.eval_days, req.threshold)

@app.get("/api/events")
def events(parameter: Optional[str] = None):
    c = conn_(); w, a = ("WHERE parameter=?", [parameter]) if parameter else ("", [])
    return db.rows(c.execute(f"SELECT * FROM events {w} ORDER BY max_abs_z DESC", a))

@app.get("/api/events/{eid}")
def event(eid: int):
    c = conn_(); e = c.execute("SELECT * FROM events WHERE id=?", (eid,)).fetchone()
    if not e: raise HTTPException(404, "Event not found")
    an = db.rows(c.execute("""SELECT a.id,a.depth_bin,a.deviation,a.robust_z,a.severity,p.lat,p.lon,p.time,f.wmo_id FROM anomalies a JOIN profiles p ON p.id=a.profile_id
        JOIN floats f ON f.id=p.float_id WHERE a.event_id=? ORDER BY p.time""", (eid,)))
    return {**dict(e), "anomalies": an}

@app.get("/api/coverage")
def coverage():
    return db.rows(conn_().execute("""SELECT substr(time,1,7) month, SUM(qc_status='valid') valid, SUM(qc_status!='valid') flagged FROM profiles
        WHERE time IS NOT NULL AND length(time)>=7 GROUP BY month ORDER BY month"""))

@app.get("/api/timeseries")
def timeseries(parameter: str = Query("temperature", pattern="^(temperature|salinity)$"), depth_bin: str = "0-50 m",
               lat_min: Optional[float] = None, lat_max: Optional[float] = None, lon_min: Optional[float] = None, lon_max: Optional[float] = None):
    bbox = (lat_min, lat_max, lon_min, lon_max) if None not in (lat_min, lat_max, lon_min, lon_max) else None
    return A.timeseries(conn_(), parameter, depth_bin, bbox)

@app.get("/api/report", response_class=HTMLResponse)
def report():
    return HTMLResponse(R.build(conn_()))

@app.get("/api/export/anomalies.csv")
def export_csv():
    rows = conn_().execute("""SELECT a.id,a.parameter,a.depth_bin,p.time,p.lat,p.lon,f.wmo_id float,a.observed,a.baseline,a.deviation,a.robust_z,a.severity,a.iforest_flag,
        a.spatial_pattern,a.event_id,p.source FROM anomalies a JOIN profiles p ON p.id=a.profile_id JOIN floats f ON f.id=p.float_id ORDER BY ABS(a.robust_z) DESC""").fetchall()
    buf = io.StringIO(); w = csv.writer(buf)
    w.writerow(["id", "parameter", "depth_bin", "time", "lat", "lon", "float", "observed", "baseline", "deviation", "robust_z", "severity", "iforest_flag", "spatial_pattern", "event_id", "source"])
    w.writerows([tuple(r) for r in rows])
    return Response(buf.getvalue(), media_type="text/csv", headers={"Content-Disposition": "attachment; filename=oceanmind_anomalies.csv"})

@app.get("/api/baselines")
def baselines(parameter: str = "temperature"):
    return db.rows(conn_().execute("SELECT * FROM baselines WHERE parameter=? ORDER BY depth_bin, month", (parameter,)))

@app.get("/api/anomalies")
def anomalies(severity: Optional[str] = None, parameter: Optional[str] = None, min_z: float = 0, limit: int = Query(100, ge=1, le=500), offset: int = 0):
    w, a = ["ABS(a.robust_z) >= ?"], [min_z]
    if severity: w.append("a.severity=?"); a.append(severity)
    if parameter: w.append("a.parameter=?"); a.append(parameter)
    c = conn_(); where = " AND ".join(w)
    total = c.execute(f"SELECT COUNT(*) FROM anomalies a WHERE {where}", a).fetchone()[0]
    items = db.rows(c.execute(f"""SELECT a.id,a.parameter,a.depth_bin,a.observed,a.baseline,a.deviation,a.robust_z,a.severity,a.iforest_flag,a.spatial_pattern,
        a.n_neighbors,a.n_agree,a.qc_status,a.event_id,p.time,p.lat,p.lon,f.wmo_id FROM anomalies a JOIN profiles p ON p.id=a.profile_id JOIN floats f ON f.id=p.float_id
        WHERE {where} ORDER BY ABS(a.robust_z) DESC LIMIT ? OFFSET ?""", a + [limit, offset]))
    return {"total": total, "items": items}

@app.get("/api/anomalies/{aid}")
def anomaly(aid: int):
    d = A.anomaly_detail(conn_(), aid)
    if not d: raise HTTPException(404, "Anomaly not found")
    return d

@app.post("/api/forecast")
def forecast(req: ForecastReq):
    bbox = (req.lat_min, req.lat_max, req.lon_min, req.lon_max) if None not in (req.lat_min, req.lat_max, req.lon_min, req.lon_max) else None
    return F.forecast(conn_(), req.parameter, req.depth_bin, req.horizon, bbox)

# ---------- monitoring ----------
def _row_region(r):
    d = dict(r); d["parameters"] = d["parameters"].split(","); d["enabled"] = bool(d["enabled"]); return d

@app.post("/api/monitoring-regions", status_code=201)
def create_region(req: RegionReq):
    if req.lat_min >= req.lat_max or req.lon_min >= req.lon_max: raise HTTPException(422, "Minimum bounds must be smaller than maximum bounds")
    if any(p not in ("temperature", "salinity") for p in req.parameters) or not req.parameters: raise HTTPException(422, "parameters must be temperature and/or salinity")
    c = conn_(); cur = c.execute("INSERT INTO regions(name,lat_min,lat_max,lon_min,lon_max,parameters,frequency_hours,created_at) VALUES(?,?,?,?,?,?,?,?)",
        (req.name, req.lat_min, req.lat_max, req.lon_min, req.lon_max, ",".join(req.parameters), req.frequency_hours, datetime.now(timezone.utc).isoformat(timespec="seconds")))
    c.commit(); return _row_region(c.execute("SELECT * FROM regions WHERE id=?", (cur.lastrowid,)).fetchone())

@app.get("/api/monitoring-regions")
def list_regions():
    return [_row_region(r) for r in conn_().execute("SELECT * FROM regions ORDER BY id")]

@app.patch("/api/monitoring-regions/{rid}")
def patch_region(rid: int, req: RegionPatch):
    c = conn_()
    if not c.execute("SELECT 1 FROM regions WHERE id=?", (rid,)).fetchone(): raise HTTPException(404, "Region not found")
    if req.enabled is not None: c.execute("UPDATE regions SET enabled=? WHERE id=?", (int(req.enabled), rid))
    if req.frequency_hours is not None: c.execute("UPDATE regions SET frequency_hours=? WHERE id=?", (req.frequency_hours, rid))
    if req.parameters: c.execute("UPDATE regions SET parameters=? WHERE id=?", (",".join(req.parameters), rid))
    c.commit(); return _row_region(c.execute("SELECT * FROM regions WHERE id=?", (rid,)).fetchone())

def run_region(c, rid):
    r = c.execute("SELECT * FROM regions WHERE id=?", (rid,)).fetchone()
    if not r: raise HTTPException(404, "Region not found")
    new, summaries = 0, []
    for par in r["parameters"].split(","):
        summaries.append(A.run_detection(c, par))
        for a in c.execute("""SELECT a.id, a.severity FROM anomalies a JOIN profiles p ON p.id=a.profile_id WHERE a.parameter=? AND p.lat BETWEEN ? AND ? AND p.lon BETWEEN ? AND ?""",
                           (par, r["lat_min"], r["lat_max"], r["lon_min"], r["lon_max"])).fetchall():
            cur = c.execute("INSERT OR IGNORE INTO alerts(region_id,anomaly_id,severity,created_at) VALUES(?,?,?,?)", (rid, a["id"], a["severity"], datetime.now(timezone.utc).isoformat(timespec="seconds")))
            new += cur.rowcount
    c.execute("UPDATE regions SET last_run_at=? WHERE id=?", (datetime.now(timezone.utc).isoformat(timespec="seconds"), rid)); c.commit()
    return {"region_id": rid, "new_alerts": new, "analysis": summaries}

@app.post("/api/monitoring-regions/{rid}/run")
def run_region_ep(rid: int):
    return run_region(conn_(), rid)

@app.delete("/api/monitoring-regions/{rid}", status_code=204)
def delete_region(rid: int):
    c = conn_(); c.execute("DELETE FROM regions WHERE id=?", (rid,)); c.commit()

@app.get("/api/alerts")
def alerts(limit: int = Query(100, ge=1, le=500)):
    return db.rows(conn_().execute("""SELECT al.id, al.created_at, al.severity, al.status, r.name region, a.id anomaly_id, a.parameter, a.depth_bin, a.deviation, a.robust_z, p.time
        FROM alerts al JOIN regions r ON r.id=al.region_id JOIN anomalies a ON a.id=al.anomaly_id JOIN profiles p ON p.id=a.profile_id
        ORDER BY ABS(a.robust_z) DESC LIMIT ?""", (limit,)))

@app.patch("/api/alerts/{aid}/acknowledge")
def ack_alert(aid: int):
    c = conn_(); c.execute("UPDATE alerts SET status='acknowledged' WHERE id=?", (aid,)); c.commit(); return {"id": aid, "status": "acknowledged"}

def _scheduler(minutes):
    while True:
        time.sleep(60)
        try:
            c = db.connect()
            for r in c.execute("SELECT * FROM regions WHERE enabled=1").fetchall():
                last = r["last_run_at"]
                if not last or datetime.now(timezone.utc) - datetime.fromisoformat(last) >= timedelta(hours=r["frequency_hours"]):
                    run_region(c, r["id"])
        except Exception as e:
            print("scheduler error:", e)

# ---------- copilot & system ----------
@app.post("/api/copilot/chat")
def chat(req: ChatReq):
    return C.answer(conn_(), req.message, req.context_anomaly_id)

@app.get("/api/copilot/suggestions")
def suggestions():
    return C.SUGGESTIONS

@app.get("/api/data-sources")
def data_sources():
    return [{"name": "ARGO via Argovis", "status": "adapter implemented, untested in build environment", "provides": "Profiles of pressure, temperature, salinity with Argo QC flags",
             "access": "REST API, free API key (ARGOVIS_API_KEY)", "url": "https://argovis-api.colorado.edu/docs/", "notes": "Check Argovis/Argo data attribution and usage terms before publishing results."},
            {"name": "SYNTHETIC_SAMPLE", "status": "built-in", "provides": "Generated Arabian Sea profiles with an injected warm event and QC defects",
             "access": "Local generator", "url": None, "notes": "NOT real observations. For development and demonstration of the pipeline only."}]

@app.get("/api/model-info")
def model_info():
    return {"qc": {"temperature_valid_range_C": [-2.5, 40], "temperature_typical_range_C": [-2, 36], "salinity_valid_range_PSU": [2, 42], "salinity_typical_range_PSU": [30, 41],
                   "argo_flags": "1,2 good; 3 suspect; 4 invalid; 9 missing; others suspect", "depth": "Derived from pressure with the Saunders (1981) formula"},
            "baseline": {"unit": "profile-level mean per depth bin", "depth_bins": A.BIN_LABELS, "grouping": "depth bin x calendar month", "statistics": "mean, median, std, MAD, robust sigma=1.4826*MAD (with floor)", "min_profiles": 10,
                         "period": "all data before the evaluation window"},
            "anomaly": {"detectors_compared": ["naive z-score", "seasonal robust z", "Isolation Forest", "Local Outlier Factor", "One-Class SVM"], "primary": "robust z-score vs seasonal depth-bin baseline", "default_threshold": 3.5, "severity": "moderate 3.5-5, high 5-7, severe >=7",
                        "cross_check": "Isolation Forest on per-profile z-vectors (reported, does not change flags)", "spatial_check": "neighbours within 600 km and 20 days"},
            "events": "DBSCAN on km-scaled space and time (eps 450 km, min 3 anomalies)", "forecast": {"models": ["persistence", "monthly_climatology", "linear_trend_plus_seasonal", "random_forest_seasonal"], "validation": "chronological walk-forward; 6 months validation + 6 months test", "metrics": ["MAE", "RMSE"]},
            "copilot": {"provider": os.getenv("LLM_PROVIDER", "rules"), "tools": "read-only, fixed set; no LLM-generated SQL"},
            "known_limitations": ["Region-wide baseline ignores horizontal gradients and eddies", "Anomalies are statistical flags, not confirmed events", "Forecast is a simple monthly regional model",
                                  "Argovis adapter untested against the live API in the build environment", "No authentication; single-user SQLite", "Detector benchmark uses synthetic ground truth only"]}

@app.get("/api/ingestion-log")
def ingestion_log():
    return db.rows(conn_().execute("SELECT * FROM ingestion_log ORDER BY id DESC LIMIT 20"))

@app.get("/api/qc-summary")
def qc_summary():
    c = conn_()
    return {"profiles": db.rows(c.execute("SELECT qc_status, COUNT(*) n FROM profiles GROUP BY qc_status")),
            "temperature_levels": db.rows(c.execute("SELECT temp_status status, COUNT(*) n FROM measurements GROUP BY temp_status")),
            "salinity_levels": db.rows(c.execute("SELECT sal_status status, COUNT(*) n FROM measurements GROUP BY sal_status")),
            "flagged_profiles": db.rows(c.execute("SELECT id, external_id, qc_status, qc_reason FROM profiles WHERE qc_status!='valid' LIMIT 25"))}

if FRONT.exists():
    app.mount("/static", StaticFiles(directory=FRONT), name="static")
    @app.get("/")
    def index(): return FileResponse(FRONT / "index.html")
