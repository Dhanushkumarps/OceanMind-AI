# OceanMind AI v1.0

*Turning ocean data into ocean intelligence.* An ocean-monitoring platform: ingest ARGO-style profiles → quality control →
seasonal depth-aware baselines → anomaly detection → event clustering → investigation evidence → forecasting → grounded AI Copilot → alerts and reports.

> **The bundled demo data is SYNTHETIC** (source label `SYNTHETIC_SAMPLE`, banner shown in the UI). It contains two *injected* events
> (a sub-surface warm event and a surface freshening event) and deliberate data defects so you can watch the pipeline work.
> Nothing in the demo is a real ocean finding. The Argovis adapter for real data is implemented but was **not tested against the live API**.

## Run it (3 minutes)
Requires Python 3.10+. Internet is only needed for map tiles; charts, map code and fonts are bundled.

**Easiest (Windows):** double-click **run.bat**. It creates the environment, installs the packages (temp files stay in this folder) and starts the app.
**macOS/Linux:** `./run.sh`. **Manual:** `python -m venv .venv`, activate, `pip install -r requirements.txt`, `python run.py`.

The browser opens http://127.0.0.1:8000 and the synthetic demo data is **preloaded automatically on first launch** (press Ctrl+F5 if you see an old page).
To start fresh, stop the app and delete `data/oceanmind.db`. API docs: http://127.0.0.1:8000/docs. Docker (untested): `cp .env.example .env && docker compose up --build`.

## Demo tour
Dashboard (map, KPIs, coverage) → **Anomalies** (sort, open one) → **Events** (clusters) → **AI Copilot** ("Where are the candidate events?", open an anomaly → *Ask Copilot about this* → "explain this") →
**Forecasting** (temperature or salinity) → **Monitoring** (Run now; run again = 0 duplicates) → **Data & Models** (QC, methods, **Detector benchmark**) → Dashboard **Open report** (print to PDF).

## Real ARGO data
Free key: https://argovis-keygen.colorado.edu → `.env`: `ARGOVIS_API_KEY=...` → *Data & Models → Fetch real ARGO data* → *Anomalies → Run detection*.
If the response format differs from the docs, only `_parse()` in `backend/app/ingestion/argovis.py` needs a fix. Monthly baselines need roughly 2+ years of data; otherwise the app says "insufficient data".

## Tests
```bash
python -m pytest backend/tests -q                  # 25 backend tests
# optional UI smoke test (jsdom, libraries stubbed): start server with demo data + a region, then
npm i jsdom && node scripts/frontend_smoke_test.js
```

## Configuration (.env)
`DB_PATH`, `ARGOVIS_API_KEY`, `ARGOVIS_API_ROOT`, `LLM_PROVIDER` (`rules`|`anthropic`), `ANTHROPIC_API_KEY`, `LLM_MODEL`, `MONITOR_INTERVAL_MINUTES`, `RATE_LIMIT_PER_MIN`, `CORS_ORIGINS`.

## Where to read next
**docs/PROJECT_GUIDE.md**: the complete explanation of architecture, every module, the algorithms, and why each choice was made.

## Known limitations
Region-wide baseline (no horizontal gradients/eddies); flags are statistical, not confirmed events; forecasts are simple monthly regional models;
no authentication or multi-user support; SQLite; benchmark precision/recall come from synthetic ground truth only; Argovis adapter untested live;
UI visuals were not inspected in a real browser by the author (logic was tested headlessly).
