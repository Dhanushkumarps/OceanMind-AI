"""Printable HTML report generated purely from database content (open in browser -> Print -> Save as PDF)."""
import html
from datetime import datetime, timezone
from . import db, analytics as A

def _t(rows, cols, heads):
    if not rows: return "<p><i>None.</i></p>"
    return "<table><tr>" + "".join(f"<th>{h}</th>" for h in heads) + "</tr>" + "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(r[c]) if not isinstance(r[c], float) else f'{r[c]:.2f}')}</td>" for c in cols) + "</tr>" for r in rows) + "</table>"

def build(conn):
    q = lambda s: conn.execute(s).fetchone()[0]
    sources = [r[0] for r in conn.execute("SELECT DISTINCT source FROM profiles")]
    synth = "SYNTHETIC_SAMPLE" in sources
    events = db.rows(conn.execute("SELECT id,parameter,centroid_lat lat,centroid_lon lon,radius_km,substr(start_time,1,10) start,substr(end_time,1,10) end,n_profiles,n_floats,max_abs_z,severity,corroboration FROM events ORDER BY max_abs_z DESC"))
    an = db.rows(conn.execute("""SELECT a.id,a.parameter,a.depth_bin,substr(p.time,1,10) date,p.lat,p.lon,a.observed,a.baseline,a.deviation,a.robust_z z,a.severity,a.spatial_pattern
        FROM anomalies a JOIN profiles p ON p.id=a.profile_id ORDER BY ABS(a.robust_z) DESC LIMIT 15"""))
    qc = db.rows(conn.execute("SELECT qc_status status, COUNT(*) n FROM profiles GROUP BY qc_status"))
    flagged = db.rows(conn.execute("SELECT external_id, qc_status, qc_reason FROM profiles WHERE qc_status!='valid' LIMIT 10"))
    base = db.rows(conn.execute("SELECT parameter, MIN(baseline_period) period, MIN(sample_count) min_n, MAX(sample_count) max_n FROM baselines GROUP BY parameter"))
    warn = '<div class="w"><b>SYNTHETIC DATA.</b> This workspace contains generated sample data. Nothing here is a real ocean observation or finding.</div>' if synth else ""
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><title>OceanMind AI report</title><style>
body{{font:14px/1.5 system-ui,sans-serif;color:#10222f;max-width:900px;margin:30px auto;padding:0 20px}}h1{{margin:0}}h2{{margin-top:28px;border-bottom:2px solid #4fd1d9;padding-bottom:4px}}
table{{border-collapse:collapse;width:100%;font-size:12.5px}}th,td{{border:1px solid #c8d6df;padding:4px 7px;text-align:left}}th{{background:#e9f3f7}}.w{{background:#fff1d6;border:1px solid #e0b25a;padding:10px;margin:14px 0}}
.k{{display:flex;gap:30px}}.k div b{{font-size:22px;display:block}}@media print{{body{{margin:0}}}}</style></head><body>
<h1>OceanMind AI: monitoring report</h1><p>Generated {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')} from the application database. Sources: {html.escape(', '.join(sources) or 'none')}.</p>{warn}
<div class="k"><div><b>{q("SELECT COUNT(*) FROM profiles WHERE qc_status='valid'")}</b>valid profiles</div><div><b>{q("SELECT COUNT(*) FROM anomalies")}</b>potential anomalies</div><div><b>{len(events)}</b>candidate events</div><div><b>{q("SELECT COUNT(*) FROM floats")}</b>floats</div></div>
<p>Data span: {q("SELECT MIN(time) FROM profiles WHERE qc_status='valid'")} to {q("SELECT MAX(time) FROM profiles WHERE qc_status='valid'")}</p>
<h2>Candidate events</h2>{_t(events, ['id','parameter','lat','lon','radius_km','start','end','n_profiles','n_floats','max_abs_z','severity','corroboration'], ['ID','Parameter','Lat','Lon','Radius km','Start','End','Profiles','Floats','Max |z|','Severity','Evidence'])}
<h2>Strongest potential anomalies</h2>{_t(an, ['id','parameter','depth_bin','date','lat','lon','observed','baseline','deviation','z','severity','spatial_pattern'], ['ID','Param','Depth','Date','Lat','Lon','Observed','Baseline','Dev.','z','Severity','Spatial'])}
<h2>Data quality</h2>{_t(qc, ['status','n'], ['Profile status','Count'])}{_t(flagged, ['external_id','qc_status','qc_reason'], ['Profile','Status','Reason'])}
<h2>Method</h2><p>Baseline: median and MAD of profile-level depth-bin means, grouped by depth range ({', '.join(A.BIN_LABELS)}) and calendar month, from data before the evaluation window.
Detection: robust z-score (threshold 3.5) with an Isolation Forest cross-check and a neighbour check ({A.NEIGHBOUR_KM} km, {A.NEIGHBOUR_DAYS} days). Events: DBSCAN grouping of anomalies in space and time.</p>{_t(base, ['parameter','period','min_n','max_n'], ['Parameter','Baseline period','Min sample','Max sample'])}
<h2>Limitations</h2><ul><li>Statistical flags are not confirmed oceanographic events and are not probabilities.</li><li>The baseline is region-wide and ignores horizontal gradients and eddies.</li><li>This prototype is not an operational early-warning system.</li></ul></body></html>"""
