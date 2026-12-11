# OceanMind AI: complete project guide

This guide explains what every part of the project does, which technology it uses, how it works internally, and why that choice was made.
Numbers quoted for the demo come from the synthetic dataset and are *illustrative of the pipeline*, not ocean science.

---

## 1. What the project is

**Simple version.** Ocean floats (ARGO) drift around the sea and measure temperature and salinity at many depths. OceanMind AI reads those measurements,
cleans them, learns what is "normal" for each depth and time of year, and flags readings that are unusually far from normal. It groups related flags into candidate events,
shows evidence on a map and in charts, forecasts regional trends, lets you ask questions in plain English, and records alerts for regions you choose to watch.

**Technical version.** A FastAPI service backed by SQLite exposes a REST API. A pandas/NumPy/scikit-learn analytics layer computes seasonal, depth-binned robust baselines,
flags anomalies by robust z-score, cross-checks with Isolation Forest, investigates spatial/temporal neighbours, clusters anomalies with DBSCAN, and benchmarks five detectors.
A walk-forward forecasting module compares four models. A tool-based Copilot answers only from database/analytics results. A vanilla-JavaScript single-page app (Leaflet + Plotly) is served by the same process.

---

## 2. Technology stack and the reasons behind it

| Piece | Used | Why this and not something else |
|---|---|---|
| Language (backend) | **Python 3** | The scientific/ML ecosystem (pandas, NumPy, scikit-learn) is Python-first. |
| Web framework | **FastAPI** + Uvicorn | Automatic request validation (Pydantic) and automatic OpenAPI docs at `/docs`; async-capable; much less boilerplate than Django for an API. |
| Validation | **Pydantic** | Every request body (`RunReq`, `ForecastReq`, `RegionReq`, ...) is type-checked and range-checked before our code runs. Bad input returns HTTP 422. |
| Database | **SQLite** (file `data/oceanmind.db`) | Zero setup, one file, fully transactional. The SQL is standard so migrating to PostgreSQL/PostGIS later is mostly a driver swap. |
| Data processing | **pandas, NumPy** | Group-by statistics per (depth bin, month) and vectorised distance maths are exactly what these do well. |
| ML | **scikit-learn** | Isolation Forest, Local Outlier Factor, One-Class SVM, DBSCAN, Random Forest: all in one stable library. No deep learning because ~7k baseline profiles do not justify it (the brief explicitly warned against this). |
| HTTP client | **httpx** | For Argovis and the optional LLM call; timeouts and retries are explicit. |
| Frontend | **Vanilla JS (ES2020), HTML, CSS** | No build step: `python run.py` is the entire setup. React/Vite is a possible future migration (section 15). |
| Map | **Leaflet 1.9.4** (bundled) | Light, mature, no API key. Tiles come from OpenStreetMap (dark-styled with a CSS filter) or Esri Ocean via the layer switch; both are key-free and need internet. |
| Charts | **Plotly.js 2.35.2** (bundled) | Interactive profile plots with depth axes reversed, error bars, filled uncertainty bands, bar charts. |
| Fonts | **Sora + IBM Plex Sans** (bundled woff2) | Works offline; no third-party font requests. |
| Tests | **pytest** (+ FastAPI TestClient), **jsdom** smoke test | Backend logic is tested directly; UI logic is exercised headlessly. |
| Packaging | **Docker / docker-compose** (provided, untested here) | One-command deployment later. |

---

## 3. Architecture and data flow

```
 Data source ──► Adapter ──► normalised profile ──► store_profiles() ──► SQLite
 (Argovis or      (argovis.py   {external_id, wmo, time,    │  QC attached to every          profiles
  synthetic       / sample.py)   lat, lon, levels[...]}     │  profile and level             measurements
  generator)                                                 ▼
                                                    analytics.run_detection()
        profile_bins → baseline (median/MAD per depth bin × month) → robust z → anomalies
              │                         │                              │
              │                         └─► Isolation Forest cross-check
              │                                                        └─► neighbours (600 km / 20 d)
              └──────────────────────────────────────────► cluster_events() → events (DBSCAN)
                                                                │
   FastAPI routes (main.py) ◄── forecast.py ◄── copilot.py ◄───┴── report.py
        │
        ▼
   Browser SPA (frontend/): Dashboard · Explorer · Anomalies · Events · Forecast · Copilot · Monitoring · Data & Models
```

Key design rule: **each layer only talks to the one below it through plain data** (dicts/DataFrames/SQL rows). A new data source only has to produce the normalised profile dict;
a new detector only has to return flags; the UI only knows the REST API.

---

## 4. Repository map

```
oceanmind-ai/
├── run.py                      starts Uvicorn and opens the browser
├── requirements.txt  .env.example  Dockerfile  docker-compose.yml  LICENSE  README.md
├── backend/app/
│   ├── main.py                 FastAPI app, all routes, middleware, scheduler
│   ├── db.py                   schema + versioned migrations
│   ├── qc.py                   quality-control rules
│   ├── analytics.py            baselines, detection, neighbours, events, benchmark, time series
│   ├── forecast.py             four forecasting models + walk-forward validation
│   ├── copilot.py              tool router, grounded answers, optional LLM provider
│   ├── report.py               printable HTML report
│   └── ingestion/{store.py, sample.py, argovis.py}
├── backend/tests/test_core.py  25 tests
├── frontend/{index.html, style.css, fonts.css, app.js, vendor/}
├── scripts/frontend_smoke_test.js
└── data/                       SQLite file is created here
```

---

## 5. Database (`db.py`)

**Tables** (all created by migrations):

| Table | Purpose | Notable columns |
|---|---|---|
| `floats` | one row per instrument | `wmo_id` (unique) |
| `profiles` | one vertical cast | `external_id` (unique, duplicate guard), `time`, `lat`, `lon`, `cycle`, `source`, `qc_status`, `qc_reason` |
| `measurements` | one pressure level | `pressure`, `depth`, `temperature`, `salinity`, the three Argo `*_qc` flags, our `temp_status`/`sal_status` |
| `baselines` | statistics per parameter × depth bin × month | `mean, median, std, mad, sigma, sample_count, baseline_period` |
| `anomalies` | each flagged depth-bin value | observed, baseline, deviation, `robust_z`, severity, `iforest_flag`, neighbour counts, explanation, `event_id` |
| `events` | clusters of anomalies | centroid, radius, period, depth bins, counts, severity, corroboration, summary |
| `regions` / `alerts` | monitoring | alerts have `UNIQUE(region_id, anomaly_id)` so duplicates are impossible at the database level |
| `ingestion_log` | every ingestion | received / stored / duplicates |
| `schema_version` | migration bookkeeping | |

**Indexes** on time, (lat, lon), float, profile id and depth support the geographic/date/depth filters the brief asked for.

**Migrations.** `MIGRATIONS = [(1, SCHEMA), (2, V2)]`. `init_db()` reads `schema_version`, applies only missing versions, and tolerates "duplicate column" errors so it is safe on databases created by v0.1.
To change the schema later, append `(3, "ALTER TABLE ...")`; never edit old entries. The tests call `init_db` twice to prove idempotence.

**Foreign keys** are switched on (`PRAGMA foreign_keys=ON`) with `ON DELETE CASCADE`, so deleting a region removes its alerts.

---

## 6. Ingestion

### 6.1 Normalised format (`ingestion/store.py`)
Every source must return profiles like:
`{external_id, wmo, cycle, time (ISO-8601), lat, lon, levels:[{pressure, temperature, salinity, pressure_qc, temperature_qc, salinity_qc}]}`.

`store_profiles()` then, for each profile:
1. **Duplicate check #1**: same `external_id` already stored → skip.
2. **Duplicate check #2**: same float + time + lat + lon (catches re-published copies with a different id) → skip.
3. Runs header QC (coordinates, timestamp, non-empty) and level QC (section 7).
4. Inserts float (if new), profile, and all measurement rows. **Original values are stored untouched**; QC only adds status columns.
5. Writes one row to `ingestion_log`.

Because of (1) and (2), ingesting twice stores nothing new (tested: `again["stored"] == 0`).

### 6.2 Synthetic generator (`ingestion/sample.py`)
Used only for development/demonstration and always labelled `SYNTHETIC_SAMPLE`.
- 14 floats, 22 pressure levels (5 to 1000 dbar), a profile every ~10 days from 2022-01-01 to 2024-12-31 (1,534 profiles).
- Temperature: a thermocline built from `tanh`, an annual cycle (peak around day 125), a latitude gradient, per-profile offset and noise. Salinity: a subsurface maximum plus noise.
- **Injected temperature event**: +3.5 °C Gaussian bump centred near 90 m, inside box lat 15–22, lon 60–68, from 2024-11-10.
- **Injected salinity event**: −0.9 PSU surface freshening in box lat 8.5–14, lon 70–75, from 2024-11-15.
- **Deliberate defects**: 12 temperatures of 99.9 flagged 4, 6 salinity spikes flagged 3, one impossible 61 °C with a "good" flag, one profile with missing salinity, one with latitude 95, and one duplicate profile.
- `in_event(parameter, lat, lon, time)` provides **ground truth** for the benchmark (section 8.7).

### 6.3 Argovis adapter (`ingestion/argovis.py`)
`fetch()` calls `GET {root}/argo` with `startDate`, `endDate`, `polygon=[[lon,lat],...]`, `data=temperature,salinity,pressure` and header `x-argokey`. It retries up to 3 times, turns HTTP 429 into a clear message,
and `_parse()` maps Argovis' parallel arrays (`data_info[0]` names → `data[i]`) into the normalised format, including `*_argoqc` flags when present.
**Status: written from public documentation; not run against the live service.** If the format differs, only `_parse()` changes.

---

## 7. Quality control (`qc.py`)

Philosophy from the brief: *preserve originals, never fabricate replacements, distinguish valid / suspect / invalid / missing, and don't assume every unusual value is an error.*

- **Argo flags** → status: 1,2 → valid; 3 → suspect; 4 → invalid; 9 → missing; anything else → suspect.
- **Physical limits (hard)**: temperature −2.5…40 °C, salinity 2…42 PSU, pressure 0…6500 dbar → outside = *invalid*.
- **Typical limits (soft)**: temperature −2…36 °C, salinity 30…41 PSU → outside = *suspect* (could be real, a human should look).
- A level's status is the **worst** of limit-status and flag-status (`worst()` uses the rank valid < missing < suspect < invalid).
- **Depth** is derived from pressure with the Saunders (1981) formula (`pressure_to_depth`) because Argo reports pressure, not depth; 1000 dbar at 15°N ≈ 990 m (tested).
- **Profile status**: invalid coordinates/time/no levels → invalid; more than 20 % of levels not valid → suspect; else valid.
- Only **valid** profiles and levels feed baselines and detection. Suspect/invalid data remain visible in Explorer and in the QC summary.

---

## 8. Scientific analytics (`analytics.py`)

### 8.1 Why depth bins and one value per profile
Levels inside one profile are strongly correlated; treating 22 levels as 22 independent samples would make the baseline look far more certain than it is.
`profile_bins()` therefore averages valid levels inside five depth ranges (0–50, 50–100, 100–200, 200–500, 500–1000 m) and keeps **one value per (profile, depth range)**; ranges with fewer than 2 valid levels are dropped.

### 8.2 Baseline ("what is normal here and now?")
Data before the evaluation window (default: everything except the last 60 days) is grouped by **depth range × calendar month**. For each group with at least 10 profiles we store mean, median, std, MAD (median absolute deviation) and
`sigma = max(1.4826 × MAD, floor)`. The factor 1.4826 makes MAD comparable to a standard deviation for normal data; the floor (0.2 °C, 0.02 PSU) prevents division by tiny numbers.
**Why median/MAD and not mean/std?** Outliers (including past real events) distort mean/std but barely move median/MAD. **Why by month and depth?** A 28 °C surface reading is normal in May and not in January;
comparing across depths or seasons "blindly" is exactly what the brief forbade. Sample size and baseline period are stored with every group and shown in the UI.

### 8.3 Detection (robust z-score)
```
z = (observed_depth_bin_mean − baseline_median) / sigma
flag if |z| ≥ 3.5        severity: moderate 3.5–5, high 5–7, severe ≥ 7
```
Each anomaly stores observed, baseline, deviation, relative deviation, z, severity, method, sample size, QC status, a plain-language explanation and neighbour evidence.
Wording is always **"potential anomaly"**. `robust_z` is a distance, **not a probability or confidence**; the UI says so.
Re-running updates rows through `INSERT ... ON CONFLICT DO UPDATE` on `(profile_id, parameter, depth_bin)`, so IDs (and alerts that reference them) stay stable.

### 8.4 Isolation Forest cross-check
Every baseline profile becomes a 5-number vector (its z-score in each depth range). `IsolationForest(n_estimators=200, contamination=0.01)` is trained on those and scores evaluation-window profiles.
It looks at the *whole profile shape* rather than one depth range. Its result is stored as `iforest_flag` and shown as "Isolation Forest agrees". It does **not** change which anomalies are flagged (explainable statistics stay primary).

### 8.5 Neighbour investigation (evidence)
For each flagged value we look at other profiles in the evaluation window, same depth range, within **600 km** and **20 days** (great-circle distance via `haversine`). We count neighbours whose z has the same sign and |z| ≥ 2.5:
≥ 2 agreeing → "spatially consistent"; otherwise "isolated (no corroborating neighbours)". Up to 15 nearest neighbours are stored and drawn on the detail-page map. This is how the system distinguishes a
one-float glitch from a regional signal. Limitation: neighbours come only from the evaluation window.

### 8.6 Event clustering (DBSCAN)
`cluster_events()` converts each anomaly to a point `(north-km, east-km, days × 15)` and runs `DBSCAN(eps=450, min_samples=3)`. The 15 km/day factor means "one day of separation ≈ 15 km of separation".
Each cluster becomes an **event** with centroid, maximum radius, period, depth ranges, number of profiles/floats, mean deviation, strongest z and an evidence label
("multi-float corroborated" if ≥ 2 floats, otherwise "single float only"). Demo result: one temperature event (7 floats) and one salinity event (5 floats), each landing in its injected box. Summaries always end with "not a confirmed oceanographic event".

### 8.7 Detector benchmark (`evaluate_methods`)
The brief asked to *compare methods, not just add models*. At profile level the app compares:
1. naive z-score (per depth range, **no** seasonal awareness, mean/std),
2. seasonal robust z (the primary method),
3. Isolation Forest, 4. Local Outlier Factor, 5. One-Class SVM (these three use the seasonal z-vectors as features).
Ground truth exists only for the synthetic data (`in_event`), so precision/recall/F1 are shown only then; with real data the table shows flag counts and says why. Typical demo result for temperature:
naive z-score recall ≈ 0.14 (it misses most of the event because seasonal swings inflate its std), seasonal robust z precision/recall = 1.0, Isolation Forest recall ≈ 0.49 (contamination 1 % is conservative), LOF 1.0, One-Class SVM F1 ≈ 0.99.
**Interpretation:** this proves the pipeline behaves sensibly on a known case and that seasonality-awareness matters. It does **not** measure real-world accuracy.

### 8.8 Time series
`timeseries()` returns per-profile points, monthly means and the stored baseline (median, sigma by calendar month) so the Explorer can draw "observed vs normal ±2σ".

---

## 9. Forecasting (`forecast.py`)

- **Target**: regional monthly mean of one parameter in one depth range (optionally inside a bounding box).
- **Data gate**: needs at least **30 months**, each with at least **5 profiles**; otherwise the API returns `available: false` with the reason (and the UI shows "Forecast unavailable"), rather than inventing a forecast.
- **Models** (all with `fit/predict`): persistence (last value), monthly climatology (average of the same calendar month), linear trend + annual sine/cosine (least squares), random forest on the same features
  (cannot extrapolate trends, documented).
- **Validation is chronological, never random**: for each of the last 12 months, models are refit using only data at least *horizon* months earlier and asked to predict that month (walk-forward).
  The first 6 of those months are the **validation** window (model selection), the last 6 the **test** window (honest reporting). MAE and RMSE are reported for both.
- **Selected** model = lowest validation RMSE. **Skill** = 1 − RMSE_model / RMSE_persistence on the test window.
- **Uncertainty**: ±1.645 × test RMSE (≈ 90 % if errors are roughly normal and stationary). Labelled as an approximation, not a calibrated probabilistic forecast.
- Final forecast: the chosen model is refit on all data and projects the next *horizon* months.

---

## 10. AI Copilot (`copilot.py`)

**Goal:** never invent measurements. **Method:** a fixed set of read-only Python tools, selected by keyword intent; the answer text is assembled from tool results.

| Intent (keywords) | Tool(s) called | Output |
|---|---|---|
| "anomaly 12", or "explain this" with a focused anomaly | `get_anomaly_evidence` → `anomaly_detail` | explanation, location, QC, Isolation Forest result, caution |
| "report" | `create_region_report` | link to `/api/report` |
| "event/cluster/hotspot/where are" | `get_events` | strongest events with evidence label |
| "forecast/predict" | `generate_forecast` | model, next months, interval, skill |
| "compare X and Y" | `compare_regions` | per-region profile counts and means, or a plain "no valid profiles" |
| "quality/qc" | `get_qc_summary` | counts by status |
| "largest/deepest..." | `get_anomalies` (limit 1) | top deviation and depth range |
| "anomal/unusual/happening/alert" | `get_anomalies` (optional days/parameter filter) | ranked list with IDs |
| "profile/temperature/salinity" | `get_region_summary` | mean by depth range |

Safety properties: no SQL is generated from user text (all SQL is fixed with `?` parameters); the tools are read-only; every answer lists **evidence links** (anomaly/event IDs that exist) and the tools used;
"last 30 days" is relative to the **latest observation in the data**, not today's date (demo data ends 2024-12-31). Context follow-ups ("explain this") use `context_anomaly_id` sent by the UI.

**Replaceable LLM.** `_provider()` defaults to returning the grounded text unchanged (`LLM_PROVIDER=rules`). With `LLM_PROVIDER=anthropic` and a key it asks the model only to rephrase the facts under a system prompt forbidding new numbers, IDs or causes;
on any failure it falls back to the grounded text. Swapping providers means editing this one function.

---

## 11. Monitoring and alerts (`main.py`)

- A **region** is a bounding box with parameters (temperature/salinity), a frequency in hours and an enabled flag.
- `run_region()` runs detection for each parameter, finds anomalies whose profile lies in the box, and `INSERT OR IGNORE`s alerts. Because of `UNIQUE(region_id, anomaly_id)`, running twice yields **0 new alerts** (tested).
- **Scheduler**: if `MONITOR_INTERVAL_MINUTES > 0`, a daemon thread wakes every 60 s and runs regions whose `last_run_at` is older than their frequency. Default off; the **Run now** button always works.
- Alerts can be acknowledged (`PATCH /api/alerts/{id}/acknowledge`) and clicked through to their anomaly.

---

## 12. API layer (`main.py`)

Route groups (all under `/api`): `health`, `overview`, `map`, `profiles`, `profiles/{id}`, `coverage`, `timeseries`, `ingest/sample`, `ingest/argovis`, `data/reset`, `analytics/run`, `analytics/evaluate`, `baselines`,
`anomalies`, `anomalies/{id}`, `events`, `events/{id}`, `forecast`, `monitoring-regions` (+ `/{id}`, `/{id}/run`), `alerts`, `copilot/chat`, `copilot/suggestions`, `data-sources`, `model-info`, `ingestion-log`, `qc-summary`, `report`, `export/anomalies.csv`.
Interactive documentation: `/docs`.

**Cross-cutting behaviour**
- *Validation*: Pydantic models with ranges/patterns (e.g. threshold 2–10, dates `YYYY-MM-DD`, bounding-box checks → 422).
- *Pagination*: `limit`/`offset` with caps on list endpoints.
- *Rate limiting*: in-memory sliding window per client IP (default 600 requests/minute, `RATE_LIMIT_PER_MIN`); excess → HTTP 429 (tested). Single-process only; use Redis if you scale out.
- *Logging*: one access-log line per API call with status and milliseconds.
- *Errors*: HTTPExceptions return `{"detail": ...}`; unexpected exceptions are logged with a stack trace but return a generic 500 (no internals leaked).
- *Secrets*: only via environment/`.env` (never in frontend code); `.env` is git-ignored. Optional CORS via `CORS_ORIGINS`.
- *Lifespan*: on start, migrations run and the optional scheduler starts.

---

## 13. Reports and export (`report.py`, CSV route)
`/api/report` builds a self-contained printable HTML page from database content only (counts, events, top 15 anomalies, QC, method, limitations) and repeats the SYNTHETIC warning when relevant.
Use the browser's Print → Save as PDF. `/api/export/anomalies.csv` downloads every anomaly with its coordinates, float, z-score, severity and event id.

---

## 14. Frontend (`frontend/`)

**Files.** `index.html` (shell, sidebar, mobile top bar), `style.css` (design tokens + components), `fonts.css`, `app.js` (all behaviour), `vendor/` (Leaflet, Plotly, fonts).

**Design decisions.** Deep-navy background with cyan for observations and coral/amber/red reserved for anomalies/severity, so colour carries meaning. Sora for headings, IBM Plex Sans for text. The map is the dashboard's primary element.
Layout uses CSS grid with a single breakpoint at 1000 px (sidebar becomes a slide-in drawer, grids stack, maps shrink). `prefers-reduced-motion` disables animations. Focus outlines are visible; table rows are keyboard-focusable (Enter opens).

**`app.js` structure**
- *Helpers*: `api()` (fetch wrapper that surfaces server error messages), `esc()` (HTML-escapes all dynamic text, preventing XSS), `busy()` (disables a button and shows a spinner during a request), `toast()`, `mkMap()` (re-creates a Leaflet map safely), `PL()`/`plot()` (shared Plotly dark theme).
- *Router*: `go(page)` shows/hides sections; hash URLs such as `#anomalies`, `#anomaly/12`, `#event/3` are **deep links** (shareable/bookmarkable); a `hashchange` listener plus a `lastHash` guard avoid loops. First load shows skeleton placeholders.
- *Pages*: Dashboard (KPIs, float+anomaly map, strongest anomalies, severity chart, coverage chart, empty state with "Load demo data"), Explorer (region/date/depth/quality filters, map, profile checkboxes, temperature & salinity profile plots, time series vs baseline),
  Anomalies (sortable table, detail page with profile-vs-baseline chart, neighbour map, QC, limitations, event link, "Ask Copilot about this"), Events (map of cluster circles, detail with depth-time scatter),
  Forecasting (parameter/region/depth/horizon, forecast band, metrics table, or "unavailable" panel), Copilot (suggestion chips, focus chip, evidence links), Monitoring (create/enable/run/delete regions, rectangles on map, "Use map view", alert history),
  Data & Models (sources, Argovis fetch form, QC summary, methods, limitations, ingestion log, detector benchmark).
- *Truthfulness in the UI*: a persistent banner when synthetic data is loaded; "potential" wording; severity chips say "(statistical)".

---

## 15. Testing and verification status

**Backend (25 tests, all passing):** QC rules and flags, invalid coordinates/time, depth formula, duplicate and idempotent ingestion, original-value preservation, Argovis parser shape,
injected-event recovery with a false-positive bound, baseline sample sizes, anomaly evidence completeness, 404 handling, forecast validation and refusal, alert de-duplication, region validation, Copilot grounding (every cited ID exists),
admitting missing data, unknown-anomaly handling, salinity event clustering location, detector benchmark ordering, report/CSV/time-series/coverage endpoints, context follow-ups, salinity forecast, migrations, rate limiting.

**Frontend (18 headless checks, all passing):** every page renders without the error panel; charts receive data; sorting works; detail pages load; Copilot returns evidence; forecast and benchmark render.

**Not verified (be honest in your presentation):**
1. The UI was never viewed in a real browser by the author, so spacing/colour/alignment may need polish (logic is tested, pixels are not).
2. The Argovis adapter has not been run against the real API.
3. Docker files were not built.
4. Detector precision/recall exist only on synthetic ground truth.

---

## 16. Limitations and how to extend

| Limitation | Next step |
|---|---|
| Region-wide baseline ignores horizontal gradients and eddies | Use gridded climatology (e.g. Roemmich-Gilson) or per-grid-cell baselines |
| Single-user SQLite, no login | PostgreSQL + PostGIS, JWT auth, Alembic migrations |
| Simple monthly forecasts | Add covariates, longer histories, LSTM/Temporal Fusion Transformer only if validation justifies |
| Keyword-routed Copilot | Real LLM tool-calling with the same read-only tools |
| Vanilla JS | Migrate to React + Vite + TypeScript consuming the same REST API (the API was designed for this) |
| Only Argo | Add adapters for satellite SST, reanalysis, BGC floats via the same normalised format |
| In-process scheduler and rate limiter | Celery/Redis |

---

## 17. Likely viva / demo questions

- **Why median/MAD instead of mean/std?** Robust to outliers and past events; see 8.2.
- **How do you avoid false alarms from seasons?** Baselines are per calendar month and depth range.
- **Why is it "potential anomaly"?** A statistic is not a physical cause; neighbours, QC and expert review are needed.
- **How do you know the detector works?** Unit tests on injected events plus the benchmark; real-data accuracy is not claimed.
- **How does the Copilot avoid hallucinating?** It cannot answer without a tool result; numbers come from SQL/analytics; IDs are real; LLM (optional) may only rephrase.
- **What if data is insufficient?** Detection reports "insufficient data"; forecasts return unavailable; Copilot says so.
- **Why not deep learning?** ~7k baseline profiles and a need for explainability; simple methods win and are comparable on the benchmark.
