"""AI Copilot: tool-based and grounded. The router picks an approved read-only tool; every number in an answer comes from a tool result.
The LLM provider is optional and replaceable: it may only rephrase the grounded facts (see providers below)."""
import os, re
import httpx
from . import analytics as A, forecast as F

REGIONS = {"arabian sea": (5, 27, 50, 78), "bay of bengal": (5, 23, 80, 100), "equator": (-5, 5, -180, 180),
           "indian ocean": (-40, 30, 30, 120)}
SUGGESTIONS = ["Is anything unusual happening in the Arabian Sea?", "What anomalies were detected in the last 30 days?",
               "At what depth was the largest temperature deviation observed?", "Explain anomaly 1 in simple language",
               "Where are the candidate events?", "Which salinity anomalies were detected?", "Show the forecast for sea-surface temperature", "Generate a report",
               "How good is the data quality?"]

def _latest(conn):
    r = conn.execute("SELECT MAX(time) t FROM profiles WHERE qc_status='valid'").fetchone()
    return r["t"]

def _find_regions(q):
    return [(k, v) for k, v in REGIONS.items() if k in q]

# ---- tools (read-only) ----
def tool_get_anomalies(conn, days=None, limit=8, parameter=None):
    latest = _latest(conn)
    sql = "SELECT a.*, p.time, p.lat, p.lon FROM anomalies a JOIN profiles p ON p.id=a.profile_id"
    args, cond = [], []
    if days and latest:
        cond.append("p.time >= date(?, ?)"); args += [latest[:10], f"-{int(days)} days"]
    if parameter:
        cond.append("a.parameter = ?"); args.append(parameter)
    if cond: sql += " WHERE " + " AND ".join(cond)
    rows = [dict(r) for r in conn.execute(sql + " ORDER BY ABS(a.robust_z) DESC LIMIT ?", args + [limit])]
    total = conn.execute("SELECT COUNT(*) c FROM anomalies").fetchone()["c"]
    return rows, latest, total

def tool_anomaly_evidence(conn, aid):
    return A.anomaly_detail(conn, aid)

def tool_region_summary(conn, name, bbox):
    out = {}
    for par in ("temperature", "salinity"):
        d = A.profile_bins(conn, par, bbox)
        out[par] = {b: (float(g.value.mean()), int(g.profile_id.nunique())) for b, g in d.groupby("bin")}
    n = conn.execute("SELECT COUNT(*) c, MIN(time) a, MAX(time) b FROM profiles WHERE qc_status='valid' AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?", bbox[:2] + bbox[2:]).fetchone()
    return dict(n), out

def _fmt_anom(a):
    return (f"#{a['id']}: {a['parameter']} {a['depth_bin']}, {a['time'][:10]} at ({a['lat']:.2f}, {a['lon']:.2f}) - observed {a['observed']:.2f}, "
            f"baseline {a['baseline']:.2f}, deviation {a['deviation']:+.2f}, robust z {a['robust_z']:.1f} ({a['severity']}; {a['spatial_pattern']})")

def answer(conn, q, ctx=None):
    ql = q.lower().strip(); tools, sources, facts, links, focus = [], [], "", [], None
    m = re.search(r"(?:anomaly|alert|#)\s*#?(\d+)", ql)
    if not m and ctx and re.search(r"\b(this|it|that|here)\b", ql) and any(w in ql for w in ("explain", "evidence", "why", "detail", "simple", "serious", "mean")):
        m = re.match(r"(\d+)", str(ctx))
    if m and any(w in ql for w in ("explain", "evidence", "anomaly", "why", "simple", "detail")) :
        tools.append("get_anomaly_evidence"); d = tool_anomaly_evidence(conn, int(m.group(1)))
        if not d: return {"answer": f"I couldn't find an anomaly with ID {m.group(1)} in the database.", "sources": [], "tools": tools}
        sources.append({"type": "anomaly", "id": d["id"]}); sources.append({"type": "profile", "id": d["profile_id"]}); focus = d["id"]
        if d.get("event"): sources.append({"type": "event", "id": d["event_id"]})
        p = d["profile"]; q_ = d["qc_summary"]
        facts = (f"**Anomaly #{d['id']} (potential, statistical)**\n{d['explanation']}\n\n"
                 f"Where/when: float {p['wmo_id']}, cycle {p['cycle']}, {p['time'][:10]}, ({p['lat']:.2f}, {p['lon']:.2f}). Data source: {p['source']}.\n"
                 f"Data quality of this profile: {q_['valid']} valid, {q_['suspect']} suspect, {q_['invalid']} invalid temperature levels. "
                 f"Isolation Forest cross-check: {'also flagged' if d['iforest_flag'] else 'did not flag this profile'}.\n\n"
                 f"**Caution:** {d['limitations'][1]} I can't tell the cause from this data alone.")
    elif "report" in ql:
        tools.append("create_region_report")
        facts = "I generated a printable report from the current database state (events, strongest anomalies, QC summary, methods, limitations). Open it with the link below, then use your browser's Print and choose Save as PDF."
        links = [{"label": "Open report", "url": "/api/report"}]
    elif any(w in ql for w in ("event", "cluster", "hotspot", "where is", "where are")):
        tools.append("get_events")
        rows = [dict(r) for r in conn.execute("SELECT * FROM events ORDER BY max_abs_z DESC LIMIT 6")]
        if not rows: facts = "No candidate events have been grouped yet. Run detection first (Anomalies page)."
        else:
            sources += [{"type": "event", "id": e["id"]} for e in rows]
            facts = f"{len(rows)} candidate event(s), strongest first:\n" + "\n".join(
                f"- Event #{e['id']} ({e['parameter']}): near ({e['centroid_lat']:.1f}, {e['centroid_lon']:.1f}), up to {e['radius_km']:.0f} km across, {e['start_time'][:10]} to {e['end_time'][:10]}, "
                f"{e['n_profiles']} profiles from {e['n_floats']} float(s), mean deviation {e['mean_deviation']:+.2f}, max |z| {e['max_abs_z']:.1f} ({e['severity']}; {e['corroboration']})" for e in rows) + \
                "\n\nThese are statistical groupings of anomalies, not confirmed events."
    elif any(w in ql for w in ("forecast", "predict", "future", "next month")):
        tools.append("generate_forecast"); bbox = (_find_regions(ql) or [(0, None)])[0][1]; fpar = "salinity" if "salinity" in ql else "temperature"
        f = F.forecast(conn, fpar, "0-50 m", 3, bbox)
        if not f["available"]:
            facts = f"A forecast is **not available**: {f['reason']}"
        else:
            nxt = ", ".join(f"{x['month']}: {x['value']:.2f} {f['unit']} ({x['lower']:.2f}-{x['upper']:.2f})" for x in f["forecast"])
            facts = (f"Forecast of regional mean temperature at {f['depth_bin']} using **{f['selected_model']}** (trained on {f['input_period']}, {f['n_months']} months).\n"
                     f"Next months: {nxt}.\nMAE/RMSE in the table are on a chronological hold-out; skill vs persistence = "
                     f"{'n/a' if f['skill_vs_persistence'] is None else format(f['skill_vs_persistence'], '.0%')}. {f['uncertainty_note']}")
    elif "compare" in ql and len(_find_regions(ql)) >= 2:
        tools.append("compare_regions"); (n1, b1), (n2, b2) = _find_regions(ql)[:2]; lines = []
        for nm, bb in ((n1, b1), (n2, b2)):
            meta, s = tool_region_summary(conn, nm, bb)
            if not meta["c"]: lines.append(f"- **{nm.title()}**: no valid profiles in the database (cannot compare)."); continue
            t0 = s["temperature"].get("0-50 m"); s0 = s["salinity"].get("0-50 m")
            lines.append(f"- **{nm.title()}**: {meta['c']} valid profiles ({meta['a'][:10]} to {meta['b'][:10]}); mean 0-50 m temperature "
                         f"{t0[0]:.2f} °C" + (f", salinity {s0[0]:.2f} PSU" if s0 else "") + ".")
        facts = "Region comparison from the database:\n" + "\n".join(lines)
    elif any(w in ql for w in ("quality", "qc", "reliable", "trust")):
        tools.append("get_qc_summary"); r = conn.execute("SELECT SUM(qc_status='valid') v, SUM(qc_status='suspect') s, SUM(qc_status='invalid') i FROM profiles").fetchone()
        mm = conn.execute("SELECT SUM(temp_status='valid') v, SUM(temp_status='suspect') s, SUM(temp_status='invalid') i, SUM(temp_status='missing') m FROM measurements").fetchone()
        facts = (f"Profiles: {r['v'] or 0} valid, {r['s'] or 0} suspect, {r['i'] or 0} invalid. Temperature levels: {mm['v'] or 0} valid, {mm['s'] or 0} suspect, "
                 f"{mm['i'] or 0} invalid, {mm['m'] or 0} missing. Original values are preserved; flagged data are excluded from baselines and detection.")
    elif any(w in ql for w in ("largest", "biggest", "deepest", "maximum", "strongest")) or "what depth" in ql or "at what depth" in ql:
        tools.append("get_anomalies"); rows, latest, total = tool_get_anomalies(conn, limit=1)
        if not rows: facts = "No anomalies are recorded yet. Run the analysis first."
        else:
            a = rows[0]; sources.append({"type": "anomaly", "id": a["id"]})
            facts = f"The largest deviation (by robust z) is in depth range **{a['depth_bin']}**:\n{_fmt_anom(a)}.\nDepth ranges are bin averages, not a single-depth maximum."
    elif any(w in ql for w in ("anomal", "unusual", "happening", "alert", "detected", "strange")):
        tools.append("get_anomalies"); dm = re.search(r"(\d+)\s*days?", ql); days = int(dm.group(1)) if dm else None
        apar = "salinity" if "salinity" in ql else "temperature" if "temperature" in ql else None
        rows, latest, total = tool_get_anomalies(conn, days, parameter=apar)
        if not conn.execute("SELECT 1 FROM profiles LIMIT 1").fetchone(): facts = "The database is empty. Load data first (Dashboard -> Load demo data)."
        elif not rows: facts = f"No potential anomalies recorded{f' in the last {days} days of data' if days else ''} (data ends {latest[:10] if latest else 'n/a'}). {total} anomalies exist overall."
        else:
            sources += [{"type": "anomaly", "id": r["id"]} for r in rows]
            facts = (f"Found **{len(rows)}** potential anomalies shown (of {total} total){f' within {days} days of the latest observation ({latest[:10]})' if days else ''}. Strongest first:\n" +
                     "\n".join("- " + _fmt_anom(r) for r in rows[:6]) + "\n\nThese are statistical flags, not confirmed physical events. Ask me to explain one by ID.")
    elif "profile" in ql or "temperature" in ql or "salinity" in ql:
        tools.append("get_region_summary"); reg = (_find_regions(ql) or [("all data", (-90, 90, -180, 180))])[0]
        meta, s = tool_region_summary(conn, reg[0], reg[1])
        if not meta["c"]: facts = f"No valid profiles found for {reg[0]}."
        else:
            lines = [f"- {b}: {v[0]:.2f} °C (from {v[1]} profiles)" for b, v in sorted(s["temperature"].items())]
            facts = f"{reg[0].title()}: {meta['c']} valid profiles, {meta['a'][:10]} to {meta['b'][:10]}. Mean temperature by depth range:\n" + "\n".join(lines)
    else:
        facts = "I can answer from the database about: anomalies (\"what anomalies in the last 30 days?\"), a specific anomaly (\"explain anomaly 1\"), the largest deviation, region summaries and comparisons, data quality, and forecasts. Try one of the suggestions."
    return {"answer": _provider(q, facts), "sources": sources, "tools": tools, "links": links, "focus_anomaly_id": focus}

# ---- replaceable provider ----
def _provider(question, facts):
    if os.getenv("LLM_PROVIDER", "rules").lower() == "anthropic" and os.getenv("ANTHROPIC_API_KEY"):
        try:
            r = httpx.post("https://api.anthropic.com/v1/messages", timeout=45,
                headers={"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01", "content-type": "application/json"},
                json={"model": os.getenv("LLM_MODEL", "claude-sonnet-4-5"), "max_tokens": 700,
                      "system": "You explain ocean-monitoring results. Use ONLY the facts provided. Never add numbers, IDs, causes or sources that are not in the facts. Keep caveats about uncertainty. Use plain language.",
                      "messages": [{"role": "user", "content": f"Question: {question}\n\nFACTS:\n{facts}"}]})
            r.raise_for_status()
            return r.json()["content"][0]["text"]
        except Exception as e:
            return facts + f"\n\n(LLM provider unavailable: {type(e).__name__}; showing grounded facts directly.)"
    return facts
