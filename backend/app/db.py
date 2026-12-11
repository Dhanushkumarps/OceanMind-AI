"""SQLite data layer. Plain SQL keeps the prototype dependency-light; the schema maps 1:1 to PostgreSQL/PostGIS later."""
import os, sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DB_PATH = os.getenv("DB_PATH") or str(ROOT / "data" / "oceanmind.db")
if not os.path.isabs(DB_PATH):
    DB_PATH = str(ROOT / DB_PATH)

SCHEMA = """
CREATE TABLE IF NOT EXISTS floats(
  id INTEGER PRIMARY KEY, wmo_id TEXT UNIQUE NOT NULL, source TEXT);
CREATE TABLE IF NOT EXISTS profiles(
  id INTEGER PRIMARY KEY, float_id INTEGER REFERENCES floats(id),
  external_id TEXT UNIQUE NOT NULL, time TEXT, lat REAL, lon REAL, cycle INTEGER,
  source TEXT NOT NULL, ingested_at TEXT NOT NULL,
  qc_status TEXT NOT NULL DEFAULT 'valid', qc_reason TEXT);
CREATE INDEX IF NOT EXISTS ix_prof_time ON profiles(time);
CREATE INDEX IF NOT EXISTS ix_prof_loc ON profiles(lat, lon);
CREATE INDEX IF NOT EXISTS ix_prof_float ON profiles(float_id);
CREATE TABLE IF NOT EXISTS measurements(
  id INTEGER PRIMARY KEY, profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  pressure REAL, depth REAL, temperature REAL, salinity REAL,
  pressure_qc INTEGER, temperature_qc INTEGER, salinity_qc INTEGER,
  temp_status TEXT, sal_status TEXT, qc_reason TEXT);
CREATE INDEX IF NOT EXISTS ix_meas_prof ON measurements(profile_id);
CREATE INDEX IF NOT EXISTS ix_meas_depth ON measurements(depth);
CREATE TABLE IF NOT EXISTS baselines(
  id INTEGER PRIMARY KEY, parameter TEXT, depth_bin TEXT, month INTEGER,
  mean REAL, median REAL, std REAL, mad REAL, sigma REAL, sample_count INTEGER, baseline_period TEXT);
CREATE TABLE IF NOT EXISTS anomalies(
  id INTEGER PRIMARY KEY, profile_id INTEGER NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
  parameter TEXT, depth_bin TEXT, observed REAL, baseline REAL, deviation REAL, rel_dev REAL,
  robust_z REAL, severity TEXT, method TEXT, iforest_flag INTEGER, sample_n INTEGER, sigma REAL,
  qc_status TEXT, detected_at TEXT, n_neighbors INTEGER, n_agree INTEGER, spatial_pattern TEXT,
  explanation TEXT, neighbors_json TEXT,
  UNIQUE(profile_id, parameter, depth_bin));
CREATE TABLE IF NOT EXISTS regions(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, lat_min REAL, lat_max REAL, lon_min REAL, lon_max REAL,
  parameters TEXT DEFAULT 'temperature', frequency_hours INTEGER DEFAULT 24, enabled INTEGER DEFAULT 1,
  created_at TEXT, last_run_at TEXT);
CREATE TABLE IF NOT EXISTS alerts(
  id INTEGER PRIMARY KEY, region_id INTEGER REFERENCES regions(id) ON DELETE CASCADE,
  anomaly_id INTEGER REFERENCES anomalies(id) ON DELETE CASCADE, severity TEXT,
  status TEXT DEFAULT 'new', created_at TEXT, UNIQUE(region_id, anomaly_id));
CREATE TABLE IF NOT EXISTS ingestion_log(
  id INTEGER PRIMARY KEY, source TEXT, started_at TEXT, status TEXT, received INTEGER,
  stored INTEGER, duplicates INTEGER, message TEXT);
"""

def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn

V2 = """
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, parameter TEXT, centroid_lat REAL, centroid_lon REAL, radius_km REAL,
  start_time TEXT, end_time TEXT, depth_bins TEXT, n_anomalies INTEGER, n_profiles INTEGER, n_floats INTEGER,
  max_abs_z REAL, mean_deviation REAL, severity TEXT, corroboration TEXT, summary TEXT, created_at TEXT);
ALTER TABLE anomalies ADD COLUMN event_id INTEGER;
CREATE INDEX IF NOT EXISTS ix_anom_event ON anomalies(event_id);
"""
MIGRATIONS = [(1, SCHEMA), (2, V2)]   # append new (version, sql) pairs to evolve the schema safely

def init_db(conn):
    """Apply pending migrations. Works on fresh databases and on v0.1 databases created before versioning."""
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version(version INTEGER PRIMARY KEY, applied_at TEXT DEFAULT CURRENT_TIMESTAMP)")
    done = {r[0] for r in conn.execute("SELECT version FROM schema_version")}
    for v, sql in MIGRATIONS:
        if v in done: continue
        for stmt in [x.strip() for x in sql.split(";") if x.strip()]:
            try: conn.execute(stmt)
            except sqlite3.OperationalError as e:
                if "duplicate column" not in str(e): raise
        conn.execute("INSERT INTO schema_version(version) VALUES(?)", (v,))
    conn.commit()

def rows(cur):
    return [dict(r) for r in cur.fetchall()]
