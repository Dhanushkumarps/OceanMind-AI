"""Scientific analytics: depth-aware seasonal baselines, anomaly detection (robust z-score + Isolation Forest cross-check),
neighbour investigation, spatio-temporal event clustering (DBSCAN), and benchmarking of candidate detectors."""
import json
from datetime import datetime, timezone
import numpy as np, pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.cluster import DBSCAN
from sklearn.neighbors import LocalOutlierFactor
from sklearn.svm import OneClassSVM
from .ingestion import sample as S

DEPTH_BINS = [(0, 50), (50, 100), (100, 200), (200, 500), (500, 1000)]
BIN_LABELS = [f"{a}-{b} m" for a, b in DEPTH_BINS]
COLS = {"temperature": ("temperature", "temp_status", "°C", 0.2), "salinity": ("salinity", "sal_status", "PSU", 0.02)}
MONTHS = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
NEIGHBOUR_KM, NEIGHBOUR_DAYS, AGREE_Z = 600, 20, 2.5
CLUSTER_EPS, CLUSTER_MIN, KM_PER_DAY = 450.0, 3, 15.0

def profile_bins(conn, parameter="temperature", bbox=None):
    """One value per (profile, depth bin) = mean of valid levels. Avoids treating strongly correlated levels as independent samples."""
    col, st, _, _ = COLS[parameter]
    q = f"""SELECT m.profile_id, p.time, p.lat, p.lon, m.depth, m.{col} AS v FROM measurements m
            JOIN profiles p ON p.id=m.profile_id
            WHERE p.qc_status='valid' AND m.{st}='valid' AND m.depth IS NOT NULL AND m.depth<1000"""
    df = pd.read_sql_query(q, conn)
    cols = ["profile_id", "time", "lat", "lon", "bin", "value", "n", "month"]
    if df.empty: return pd.DataFrame(columns=cols)
    if bbox: df = df[df.lat.between(bbox[0], bbox[1]) & df.lon.between(bbox[2], bbox[3])]
    if df.empty: return pd.DataFrame(columns=cols)
    edges = [b[0] for b in DEPTH_BINS] + [DEPTH_BINS[-1][1]]
    df["bin"] = pd.cut(df.depth, edges, right=False, labels=BIN_LABELS).astype(str)
    g = df.groupby(["profile_id", "bin"]).agg(time=("time", "first"), lat=("lat", "first"), lon=("lon", "first"),
                                              value=("v", "mean"), n=("v", "count")).reset_index()
    g = g[g.n >= 2].copy()
    g["time"] = pd.to_datetime(g["time"], utc=True, format="ISO8601"); g["month"] = g.time.dt.month
    return g

def _baseline_table(base, parameter, min_n):
    floor, out = COLS[parameter][3], []
    for (b, m), s in base.groupby(["bin", "month"])["value"]:
        if len(s) < min_n: continue
        med = float(np.median(s)); mad = float(np.median(np.abs(s - med)))
        out.append({"bin": b, "month": int(m), "mean": float(s.mean()), "median": med, "std": float(s.std(ddof=1)),
                    "mad": mad, "sigma": max(1.4826 * mad, floor), "n": int(len(s))})
    return pd.DataFrame(out, columns=["bin", "month", "mean", "median", "std", "mad", "sigma", "n"])

def severity(z):
    a = abs(z); return "severe" if a >= 7 else "high" if a >= 5 else "moderate"

def haversine(lat1, lon1, lat2, lon2):
    p1, p2 = np.radians(lat1), np.radians(lat2)
    a = np.sin((p2 - p1) / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(np.radians(np.asarray(lon2) - lon1) / 2) ** 2
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))

def _direction(parameter, dev):
    return ("warm" if dev > 0 else "cool") if parameter == "temperature" else ("high-salinity" if dev > 0 else "low-salinity")

def _prepare(conn, parameter, eval_days, min_n):
    df = profile_bins(conn, parameter)
    if df.empty: return {"status": "no_data", "message": "No valid observations in the database. Ingest data first."}
    tmax = df.time.max(); cutoff = tmax - pd.Timedelta(days=eval_days)
    base, ev = df[df.time < cutoff], df[df.time >= cutoff]
    bl = _baseline_table(base, parameter, min_n)
    if bl.empty or ev.empty:
        return {"status": "insufficient_data", "message": f"Not enough baseline or evaluation-window data (need >= {min_n} profiles per depth bin and calendar month before the last {eval_days} days)."}
    def with_z(d):
        m = d.merge(bl, on=["bin", "month"], how="inner", suffixes=("", "_bl")); m["z"] = (m.value - m["median"]) / m.sigma; return m
    return {"status": "ok", "df": df, "tmax": tmax, "cutoff": cutoff, "base": base, "ev": ev, "bl": bl, "zb": with_z(base), "ze": with_z(ev)}

def _pivot(z):
    return z.pivot_table(index="profile_id", columns="bin", values="z").reindex(columns=BIN_LABELS).dropna()

def run_detection(conn, parameter="temperature", eval_days=60, threshold=3.5, min_n=10):
    P = _prepare(conn, parameter, eval_days, min_n)
    if P["status"] != "ok": return P
    unit, base, bl, zb, ze = COLS[parameter][2], P["base"], P["bl"], P["zb"], P["ze"]
    period = f"{base.time.min().date()} to {base.time.max().date()}"
    conn.execute("DELETE FROM baselines WHERE parameter=?", (parameter,))
    conn.executemany("INSERT INTO baselines(parameter,depth_bin,month,mean,median,std,mad,sigma,sample_count,baseline_period) VALUES(?,?,?,?,?,?,?,?,?,?)",
                     [(parameter, r["bin"], int(r["month"]), r["mean"], r["median"], r["std"], r["mad"], r["sigma"], int(r["n"]), period) for _, r in bl.iterrows()])
    iso_flags = {}
    try:
        tr, te = _pivot(zb), _pivot(ze)
        if len(tr) >= 50 and len(te):
            iso_flags = dict(zip(te.index, IsolationForest(n_estimators=200, contamination=0.01, random_state=0).fit(tr).predict(te) == -1))
    except Exception: pass
    ze = ze.reset_index(drop=True); now = datetime.now(timezone.utc).isoformat(timespec="seconds"); found = 0
    lat, lon, tt = ze.lat.values, ze.lon.values, ze.time
    for idx in ze.index[ze.z.abs() >= threshold]:
        r = ze.loc[idx]
        dist = haversine(r.lat, r.lon, lat, lon); dt = ((tt - r.time).dt.total_seconds().abs() / 86400).values
        mask = (ze.bin.values == r.bin) & (ze.profile_id.values != r.profile_id) & (dist <= NEIGHBOUR_KM) & (dt <= NEIGHBOUR_DAYS)
        nb = ze[mask].copy(); nb["dist"] = dist[mask]; nb["dt"] = dt[mask]
        agree = int(((np.sign(nb.z) == np.sign(r.z)) & (nb.z.abs() >= AGREE_Z)).sum())
        pattern = ("spatially consistent" if agree >= 2 else "isolated (no corroborating neighbours)") if len(nb) else "no nearby profiles to compare"
        dev = float(r.value - r["median"]); rel = dev / abs(r["median"]) * 100 if abs(r["median"]) > 1e-9 else None
        neighbors = [{"profile_id": int(x.profile_id), "lat": float(x.lat), "lon": float(x.lon), "z": float(x.z), "value": float(x.value),
                      "dist_km": float(x.dist), "dt_days": float(x.dt)} for x in nb.sort_values("dist").head(15).itertuples()]
        expl = (f"Potential {_direction(parameter, dev)} {parameter} anomaly: the mean {parameter} at {r.bin} was {r.value:.2f} {unit}, versus a "
                f"{MONTHS[int(r.month)]} baseline median of {r['median']:.2f} {unit} (n={int(r.n_bl)} baseline profiles, robust sigma {r.sigma:.2f}). "
                f"Deviation {dev:+.2f} {unit} (robust z = {r.z:.1f}). {len(nb)} neighbouring profile(s) within {NEIGHBOUR_KM} km / {NEIGHBOUR_DAYS} days; "
                f"{agree} show a same-direction deviation (|z|>={AGREE_Z}), so the pattern is {pattern}.")
        conn.execute("""INSERT INTO anomalies(profile_id,parameter,depth_bin,observed,baseline,deviation,rel_dev,robust_z,severity,method,iforest_flag,
            sample_n,sigma,qc_status,detected_at,n_neighbors,n_agree,spatial_pattern,explanation,neighbors_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(profile_id,parameter,depth_bin) DO UPDATE SET observed=excluded.observed,baseline=excluded.baseline,
            deviation=excluded.deviation,rel_dev=excluded.rel_dev,robust_z=excluded.robust_z,severity=excluded.severity,
            iforest_flag=excluded.iforest_flag,sample_n=excluded.sample_n,sigma=excluded.sigma,n_neighbors=excluded.n_neighbors,
            n_agree=excluded.n_agree,spatial_pattern=excluded.spatial_pattern,explanation=excluded.explanation,
            neighbors_json=excluded.neighbors_json""",
            (int(r.profile_id), parameter, r.bin, float(r.value), float(r["median"]), dev, rel, float(r.z), severity(r.z), "robust_z_score",
             int(bool(iso_flags.get(r.profile_id, False))), int(r.n_bl), float(r.sigma), "valid", now, len(nb), agree, pattern, expl, json.dumps(neighbors)))
        found += 1
    conn.commit()
    n_events = cluster_events(conn, parameter)
    return {"status": "ok", "parameter": parameter, "baseline_period": period, "baseline_profiles": int(len(base)),
            "evaluated_profile_depth_bins": int(len(ze)), "window": f"{P['cutoff'].date()} to {P['tmax'].date()}", "threshold": threshold,
            "anomalies_flagged": found, "events_found": n_events, "isolation_forest_flagged_profiles": int(sum(iso_flags.values()))}

def cluster_events(conn, parameter):
    """Group anomalies that are close in space AND time into candidate 'events' (DBSCAN on km / scaled-days)."""
    df = pd.read_sql_query("""SELECT a.id, a.depth_bin, a.deviation, a.robust_z, p.id pid, p.lat, p.lon, p.time, p.float_id FROM anomalies a
                              JOIN profiles p ON p.id=a.profile_id WHERE a.parameter=?""", conn, params=(parameter,))
    conn.execute("UPDATE anomalies SET event_id=NULL WHERE parameter=?", (parameter,)); conn.execute("DELETE FROM events WHERE parameter=?", (parameter,))
    if len(df) < CLUSTER_MIN: conn.commit(); return 0
    df["time"] = pd.to_datetime(df.time, utc=True)
    X = np.column_stack([df.lat * 111.0, df.lon * 111.0 * np.cos(np.radians(df.lat)), (df.time - df.time.min()).dt.total_seconds() / 86400 * KM_PER_DAY])
    df["label"] = DBSCAN(eps=CLUSTER_EPS, min_samples=CLUSTER_MIN).fit_predict(X)
    unit, n = COLS[parameter][2], 0
    for lab, g in df[df.label >= 0].groupby("label"):
        clat, clon = float(g.lat.mean()), float(g.lon.mean()); rad = float(haversine(clat, clon, g.lat.values, g.lon.values).max())
        mdev, mz = float(g.deviation.mean()), float(g.robust_z.abs().max()); nf, npf = int(g.float_id.nunique()), int(g.pid.nunique())
        bins = sorted(g.depth_bin.unique(), key=lambda b: int(b.split("-")[0])); corro = "multi-float corroborated" if nf >= 2 else "single float only"
        summ = (f"Candidate {_direction(parameter, mdev)} {parameter} event: {len(g)} flagged depth-range values in {npf} profiles from {nf} float(s), "
                f"{g.time.min().date()} to {g.time.max().date()}, centred near ({clat:.1f}, {clon:.1f}) with extent up to {rad:.0f} km. Depth ranges: {', '.join(bins)}. "
                f"Mean deviation {mdev:+.2f} {unit}; strongest robust z {mz:.1f}. Evidence level: {corro}. This is a statistical grouping, not a confirmed oceanographic event.")
        cur = conn.execute("""INSERT INTO events(parameter,centroid_lat,centroid_lon,radius_km,start_time,end_time,depth_bins,n_anomalies,n_profiles,n_floats,max_abs_z,mean_deviation,severity,corroboration,summary,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (parameter, clat, clon, rad, g.time.min().isoformat(), g.time.max().isoformat(), ",".join(bins), len(g), npf, nf, mz, mdev,
            severity(mz), corro, summ, datetime.now(timezone.utc).isoformat(timespec="seconds")))
        conn.executemany("UPDATE anomalies SET event_id=? WHERE id=?", [(cur.lastrowid, int(i)) for i in g.id]); n += 1
    conn.commit(); return n

def evaluate_methods(conn, parameter="temperature", eval_days=60, threshold=3.5, min_n=10):
    """Benchmark candidate detectors at profile level. Precision/recall are only computed when ground truth exists (SYNTHETIC data)."""
    P = _prepare(conn, parameter, eval_days, min_n)
    if P["status"] != "ok": return P
    base, ev, zb, ze = P["base"], P["ev"], P["zb"], P["ze"]
    tr, te = _pivot(zb), _pivot(ze)
    if len(tr) < 50 or te.empty: return {"status": "insufficient_data", "message": "Too few complete profiles for model comparison."}
    prof = ev.drop_duplicates("profile_id").set_index("profile_id")[["lat", "lon", "time"]].loc[te.index]
    sources = {r[0] for r in conn.execute("SELECT DISTINCT source FROM profiles")}; truth = None
    if sources == {"SYNTHETIC_SAMPLE"}:
        truth = np.array([S.in_event(parameter, r.lat, r.lon, r.time.to_pydatetime()) for r in prof.itertuples()])
    flags = {}
    stats = base.groupby("bin")["value"].agg(["mean", "std"]).reindex(BIN_LABELS)
    ev_raw = ev.pivot_table(index="profile_id", columns="bin", values="value").reindex(columns=BIN_LABELS).loc[te.index]
    flags["naive_zscore (no season/depth-aware median)"] = ((ev_raw - stats["mean"]) / stats["std"]).abs().ge(threshold).any(axis=1).values
    flags["seasonal_robust_z (primary)"] = te.abs().ge(threshold).any(axis=1).values
    Xtr, Xte = tr.clip(-25, 25).values, te.clip(-25, 25).values
    flags["isolation_forest"] = IsolationForest(n_estimators=200, contamination=0.01, random_state=0).fit(Xtr).predict(Xte) == -1
    flags["local_outlier_factor"] = LocalOutlierFactor(n_neighbors=20, novelty=True, contamination=0.01).fit(Xtr).predict(Xte) == -1
    flags["one_class_svm"] = OneClassSVM(nu=0.01, gamma="scale").fit(Xtr).predict(Xte) == -1
    out = []
    for name, f in flags.items():
        f = np.asarray(f, bool); row = {"method": name, "flagged_profiles": int(f.sum())}
        if truth is not None:
            tp, fp, fn = int((f & truth).sum()), int((f & ~truth).sum()), int((~f & truth).sum())
            pr = tp / (tp + fp) if tp + fp else 0.0; rc = tp / (tp + fn) if tp + fn else 0.0
            row.update(tp=tp, fp=fp, fn=fn, precision=pr, recall=rc, f1=(2 * pr * rc / (pr + rc) if pr + rc else 0.0))
        out.append(row)
    return {"status": "ok", "parameter": parameter, "evaluated_profiles": int(len(te)), "ground_truth_available": truth is not None,
            "true_event_profiles": int(truth.sum()) if truth is not None else None, "results": out,
            "note": ("Ground truth = injected event in the SYNTHETIC dataset. Scores show pipeline behaviour on a known case, not real-world accuracy."
                     if truth is not None else "No ground truth for real data: only flag counts are shown. Precision/recall need expert-labelled events.")}

def timeseries(conn, parameter="temperature", depth_bin="0-50 m", bbox=None):
    df = profile_bins(conn, parameter, bbox); df = df[df.bin == depth_bin]
    if df.empty: return {"points": [], "monthly": [], "baseline": [], "unit": COLS[parameter][2]}
    m = df.groupby(df.time.dt.strftime("%Y-%m"))["value"].agg(["mean", "count"]).reset_index()
    pts = df.sort_values("time"); pts = pts.iloc[:: max(1, len(pts) // 1500)]
    bl = [dict(r) for r in conn.execute("SELECT month, median, sigma FROM baselines WHERE parameter=? AND depth_bin=? ORDER BY month", (parameter, depth_bin))]
    return {"unit": COLS[parameter][2], "points": [{"t": t.isoformat(), "v": float(v)} for t, v in zip(pts.time, pts.value)],
            "monthly": [{"month": a, "mean": float(b), "n": int(c)} for a, b, c in m.itertuples(index=False)], "baseline": bl}

def anomaly_detail(conn, aid):
    a = conn.execute("SELECT * FROM anomalies WHERE id=?", (aid,)).fetchone()
    if not a: return None
    a = dict(a); a["neighbors"] = json.loads(a.pop("neighbors_json") or "[]")
    p = dict(conn.execute("SELECT p.*, f.wmo_id FROM profiles p JOIN floats f ON f.id=p.float_id WHERE p.id=?", (a["profile_id"],)).fetchone())
    ms = [dict(r) for r in conn.execute("SELECT pressure,depth,temperature,salinity,temp_status,sal_status,qc_reason FROM measurements WHERE profile_id=? ORDER BY pressure", (p["id"],))]
    bl = [dict(r) for r in conn.execute("SELECT depth_bin,median,sigma,sample_count FROM baselines WHERE parameter=? AND month=?", (a["parameter"], int(p["time"][5:7])))]
    for b in bl:
        lo, hi = [float(x) for x in b["depth_bin"].replace(" m", "").split("-")]; b["mid"] = (lo + hi) / 2
    qc = dict(conn.execute("SELECT SUM(temp_status='valid') valid, SUM(temp_status='suspect') suspect, SUM(temp_status='invalid') invalid, SUM(temp_status='missing') missing FROM measurements WHERE profile_id=?", (p["id"],)).fetchone())
    ev = conn.execute("SELECT id, summary, corroboration, n_floats, n_profiles FROM events WHERE id=?", (a["event_id"],)).fetchone() if a.get("event_id") else None
    a.update(profile=p, measurements=ms, baseline_profile=sorted(bl, key=lambda x: x["mid"]), qc_summary=qc, unit=COLS[a["parameter"]][2], event=dict(ev) if ev else None,
             limitations=["Baseline is region-wide for the loaded data; it does not model horizontal gradients or mesoscale eddies.",
                          "A statistical anomaly is not proof of a physical event; it may reflect eddies, internal waves, float drift or instrument issues.",
                          f"Neighbour check uses only profiles inside the evaluation window ({NEIGHBOUR_KM} km, {NEIGHBOUR_DAYS} days).",
                          "robust_z measures distance from the baseline median in robust standard deviations. It is not a probability."])
    return a
