const $ = (s, e = document) => e.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const f = (v, d = 2) => v == null ? "–" : Number(v).toFixed(d);
const day = t => t ? String(t).slice(0, 10) : "–";
const SEV = { moderate: "#ffb454", high: "#ff7a59", severe: "#ff4d6d" };
const chip = (cls, t) => `<span class="chip ${cls}">${esc(t)}</span>`;
const maps = {};
let current = "dashboard", lastOverview = null;

async function api(path, opts) {
  const o = opts ? { method: opts.method || "POST", headers: { "Content-Type": "application/json" }, body: opts.body ? JSON.stringify(opts.body) : undefined } : undefined;
  const r = await fetch("/api" + path, o);
  if (!r.ok) { let m = r.statusText; try { const j = await r.json(); m = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch {} throw new Error(m); }
  return r.status === 204 ? null : r.json();
}
function toast(msg, ms = 4000) { const t = $("#toast"); t.textContent = msg; t.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => t.hidden = true, ms); }
async function busy(btn, fn) { const l = btn.innerHTML; btn.disabled = true; btn.innerHTML = '<span class="spin"></span> Working…'; try { await fn(); } catch (e) { toast("Error: " + e.message, 7000); } finally { btn.disabled = false; btn.innerHTML = l; } }
function mkMap(id, center = [16, 66], zoom = 5) {
  if (maps[id]) { maps[id].remove(); }
  const m = L.map(id, { zoomControl: true }).setView(center, zoom);
  // Key-free basemaps (CARTO's free dark tiles now require an API key). Layer switcher top-right.
  const dark = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { attribution: "© OpenStreetMap contributors", maxZoom: 18, className: "dark-tiles" }).addTo(m);
  const ocean = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Ocean/World_Ocean_Base/MapServer/tile/{z}/{y}/{x}", { attribution: "Tiles © Esri, GEBCO, NOAA, National Geographic, DeLorme, HERE, Geonames.org", maxNativeZoom: 10, maxZoom: 12 });
  L.control.layers({ "Dark (OpenStreetMap)": dark, "Ocean (Esri)": ocean }, null, { position: "topright", collapsed: true }).addTo(m);
  maps[id] = m; setTimeout(() => m.invalidateSize(), 50); return m;
}
const PL = (extra = {}) => ({ paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)", font: { color: "#d8e6f0", family: "IBM Plex Sans" }, margin: { l: 55, r: 15, t: 28, b: 45 },
  xaxis: { gridcolor: "#16354d", zerolinecolor: "#16354d", ...(extra.xaxis || {}) }, yaxis: { gridcolor: "#16354d", zerolinecolor: "#16354d", ...(extra.yaxis || {}) }, legend: { orientation: "h", y: -0.2 }, ...Object.fromEntries(Object.entries(extra).filter(([k]) => !["xaxis", "yaxis"].includes(k))) });
const plot = (id, data, layout) => Plotly.newPlot(id, data, layout, { displaylogo: false, responsive: true });
const header = (t, sub, right = "") => `<div class="head"><div><h1>${t}</h1><p>${sub}</p></div><div class="row">${right}</div></div>`;

/* ---------- router ---------- */
const NAMES = { dashboard: "Dashboard", explorer: "Ocean Explorer", anomalies: "Anomalies", events: "Events", forecast: "Forecasting", copilot: "AI Copilot", monitoring: "Monitoring", transparency: "Data & Models" };
const pages = { dashboard, explorer, anomalies: () => anomaliesPage(), events: () => events(), forecast, copilot, monitoring, transparency };
let lastHash = null, ctxAnomaly = null;
function go(p, skipLoad, hash) {
  current = p; document.body.classList.remove("nav-open");
  document.querySelectorAll(".page").forEach(s => s.hidden = s.id !== "p-" + p);
  document.querySelectorAll("#nav button").forEach(b => b.classList.toggle("on", b.dataset.page === p));
  document.title = "OceanMind · " + NAMES[p]; lastHash = hash || p; if (location.hash.slice(1) !== lastHash) location.hash = lastHash;
  if (skipLoad) return;
  const el = $("#p-" + p); if (!el.innerHTML.trim()) el.innerHTML = '<div class="skel"></div><div class="skel s2"></div>';
  pages[p]().catch(e => { el.innerHTML = `<div class="panel empty"><h2>Something went wrong</h2><p>${esc(e.message)}</p></div>`; });
}
function route() {
  const h = location.hash.slice(1); if (h === lastHash) return;
  const m = h.match(/^(anomaly|event)\/(\d+)$/);
  if (m) m[1] === "anomaly" ? openAnomaly(+m[2]) : openEvent(+m[2]); else go(h in pages ? h : "dashboard");
}
window.addEventListener("hashchange", route);
document.querySelectorAll("#nav button").forEach(b => b.onclick = () => go(b.dataset.page));
$("#burger").onclick = () => document.body.classList.toggle("nav-open");
async function refreshBanner() {
  const o = lastOverview = await api("/overview"); const b = $("#banner");
  const synth = o.sources.includes("SYNTHETIC_SAMPLE");
  b.hidden = !synth; b.setAttribute('role', 'note'); b.textContent = synth ? "This workspace contains SYNTHETIC sample data (generated for development). Nothing shown here is a real ocean observation or finding." : "";
  $("#srcnote").innerHTML = o.profiles ? `Data: ${esc(o.sources.join(", "))}<br>${day(o.data_start)} → ${day(o.data_end)}` : "No data loaded";
}

/* ---------- dashboard ---------- */
async function loadDemo(btn) {
  await busy(btn, async () => { const i = await api("/ingest/sample", { method: "POST" }); const a = await api("/analytics/run", { body: { parameter: "all" } });
    if (!(await api("/monitoring-regions")).length) await api("/monitoring-regions", { body: { name: "Arabian Sea", lat_min: 5, lat_max: 27, lon_min: 50, lon_max: 78, parameters: ["temperature"], frequency_hours: 24 } });
    toast(`Loaded ${i.stored} synthetic profiles; flagged ${a.anomalies_flagged} potential anomalies.`); go("dashboard"); });
}
async function dashboard() {
  await refreshBanner(); const el = $("#p-dashboard"), o = lastOverview;
  if (!o.profiles) {
    el.innerHTML = header("Dashboard", "Monitor ocean conditions and detect unusual changes.") + `<div class="panel empty"><h2>No ocean data yet</h2><p>Load the built-in synthetic Arabian Sea dataset to try the full workflow now, or fetch real ARGO profiles through Argovis (needs a free API key in <code>.env</code>).</p>
    <div class="row" style="justify-content:center"><button class="btn" id="demo">Load demo data and run analysis</button><button class="btn ghost" id="argo">Fetch real ARGO data…</button></div></div>`;
    $("#demo").onclick = e => loadDemo(e.target); $("#argo").onclick = () => go("transparency"); return;
  }
  el.innerHTML = header("Dashboard", `Ocean observations ${day(o.data_start)} to ${day(o.data_end)}`, `<a class="btn ghost" href="/api/report" target="_blank" rel="noopener">Open report</a><button class="btn ghost" id="rerun">Re-run detection</button>`) +
    `<div class="kpis"><div class="kpi"><b>${o.profiles_valid.toLocaleString()}</b><span>valid profiles (${o.profiles} received)</span></div><div class="kpi"><b>${o.valid_observations.toLocaleString()}</b><span>valid temperature observations</span></div>
     <div class="kpi hot"><b>${o.anomalies}</b><span>potential anomalies</span></div><div class="kpi hot"><b>${o.events}</b><span>candidate events</span></div><div class="kpi"><b>${o.regions}</b><span>monitored regions</span></div><div class="kpi"><b>${o.alerts_new}</b><span>new alerts</span></div>
     <div class="kpi"><b style="font-size:16px;padding-top:6px">${o.last_ingest ? day(o.last_ingest.started_at) : "–"}</b><span>last ingestion · ${esc(o.last_ingest?.source || "")}</span></div></div>
    <div class="grid g3"><div><div id="dmap" class="map"></div></div><div class="panel"><h2>Strongest potential anomalies</h2><div id="recent" class="scroll" style="max-height:410px"></div></div></div>
    <div class="grid g2" style="margin-top:16px"><div class="panel"><h2>Anomalies by depth range and severity</h2><div id="sevchart" style="height:260px"></div></div>
    <div class="panel"><h2>Observation coverage</h2><div id="covchart" style="height:260px"></div></div></div><p class="muted small">Markers are each float's latest position. Rings mark profiles with a <b>potential anomaly</b>: a depth-range mean at least 3.5 robust standard deviations from its seasonal baseline. These are statistical flags for expert review, not confirmed events.</p>`;
  $("#rerun").onclick = e => busy(e.target, async () => { const r = await api("/analytics/run", { body: { parameter: "all" } }); toast(`Flagged ${r.anomalies_flagged} anomalies.`); dashboard(); });
  const m = mkMap("dmap"), d = await api("/map"), pts = [];
  d.floats.forEach(p => { L.circleMarker([p.lat, p.lon], { radius: 4, color: "#4fd1d9", weight: 1, fillOpacity: .7 }).bindPopup(`Float ${esc(p.wmo_id)}<br>${day(p.time)}`).addTo(m); pts.push([p.lat, p.lon]); });
  const seen = new Set();
  d.anomalies.forEach(a => { const k = a.lat + "," + a.lon; if (seen.has(k)) return; seen.add(k);
    L.circleMarker([a.lat, a.lon], { radius: 8, color: SEV[a.severity], weight: 2, fillOpacity: .15 }).bindPopup(`<b>Anomaly #${a.id}</b><br>${esc(a.depth_bin)} · z=${f(a.robust_z, 1)}<br><a href="#" onclick="openAnomaly(${a.id});return false">Open evidence</a>`).addTo(m); });
  if (pts.length) m.fitBounds(pts, { padding: [30, 30] });
  const an = await api("/anomalies?limit=8");
  $("#recent").innerHTML = an.items.length ? `<table>${an.items.map(a => `<tr class="click" onclick="openAnomaly(${a.id})"><td>#${a.id}<br><span class="muted small">${day(a.time)}</span></td><td>${esc(a.depth_bin)}<br><span class="muted small">${f(a.deviation)} ${a.parameter === "temperature" ? "°C" : "PSU"}</span></td><td>${chip("sev-" + a.severity, a.severity)}</td></tr>`).join("")}</table>` : '<p class="muted">No anomalies flagged.</p>';
  const sevs = ["moderate", "high", "severe"], bins = [...new Set(o.by_severity.map(x => x.depth_bin))].sort((a, b) => parseInt(a) - parseInt(b));
  api("/coverage").then(cv => plot("covchart", [{ type: "bar", x: cv.map(x => x.month), y: cv.map(x => x.valid), name: "valid", marker: { color: "#4fd1d9" } }, { type: "bar", x: cv.map(x => x.month), y: cv.map(x => x.flagged), name: "flagged", marker: { color: "#ff4d6d" } }], PL({ barmode: "stack", yaxis: { title: "profiles / month" } })));
  plot("sevchart", sevs.map(s => ({ type: "bar", name: s, x: bins, y: bins.map(b => o.by_severity.find(x => x.severity === s && x.depth_bin === b)?.n || 0), marker: { color: SEV[s] } })), PL({ barmode: "stack", yaxis: { title: "count" } }));
}

/* ---------- explorer ---------- */
async function explorer() {
  const el = $("#p-explorer");
  el.innerHTML = header("Ocean Explorer", "Filter profiles by region and date, then compare temperature and salinity against depth.") +
    `<div class="panel"><div class="row"><label>Region<select id="xr"><option value="-90,90,-180,180">All data</option><option value="5,27,50,78" selected>Arabian Sea</option><option value="5,23,80,100">Bay of Bengal</option><option value="-5,5,-180,180">Equatorial band</option></select></label>
    <label>From<input type="date" id="xf"></label><label>To<input type="date" id="xt"></label><label>Min depth (m)<input type="number" id="xd0" value="0" style="width:90px"></label><label>Max depth (m)<input type="number" id="xd1" value="1000" style="width:90px"></label>
    <label>Quality<select id="xq"><option value="">any</option><option value="valid">valid</option><option value="suspect">suspect</option><option value="invalid">invalid</option></select></label>
    <button class="btn" id="xgo">Search</button></div></div>
    <div class="grid g2" style="margin-top:16px"><div><div id="xmap" class="map sm"></div><div class="panel scroll" style="margin-top:16px;max-height:330px" id="xlist"></div></div>
    <div class="grid"><div class="panel"><h3>Temperature vs depth</h3><div id="xt1" style="height:280px"></div></div><div class="panel"><h3>Salinity vs depth</h3><div id="xt2" style="height:280px"></div></div></div></div>
    <div class="panel" style="margin-top:16px"><div class="head" style="margin-bottom:6px"><h3>Time series vs seasonal baseline (region, per depth range)</h3><div class="row"><label>Parameter<select id="tp"><option>temperature</option><option>salinity</option></select></label><label>Depth range<select id="tb">${["0-50 m", "50-100 m", "100-200 m", "200-500 m", "500-1000 m"].map(b => `<option>${b}</option>`).join("")}</select></label></div></div><div id="xts" style="height:320px"></div><p class="muted small">Shaded band = baseline median ±2σ for that calendar month (available after detection has run).</p></div>`;
  const sel = new Set(); let items = [];
  async function search() {
    const [a, b, c, d] = $("#xr").value.split(","); let q = `lat_min=${a}&lat_max=${b}&lon_min=${c}&lon_max=${d}&limit=60`;
    if ($("#xf").value) q += "&date_from=" + $("#xf").value; if ($("#xt").value) q += "&date_to=" + $("#xt").value; if ($("#xq").value) q += "&qc=" + $("#xq").value;
    const r = await api("/profiles?" + q); items = r.items; sel.clear(); items.slice(0, 3).forEach(i => sel.add(i.id));
    const m = mkMap("xmap"), pts = items.map(i => [i.lat, i.lon]).filter(p => Math.abs(p[0]) <= 90);
    items.forEach(i => { if (Math.abs(i.lat) <= 90) L.circleMarker([i.lat, i.lon], { radius: 5, color: i.qc_status === "valid" ? "#4fd1d9" : "#ff4d6d", weight: 1, fillOpacity: .6 }).bindPopup(`${esc(i.wmo_id)} cycle ${i.cycle}<br>${day(i.time)}`).addTo(m); });
    if (pts.length) m.fitBounds(pts, { padding: [20, 20] });
    $("#xlist").innerHTML = `<p class="muted small">Showing ${items.length} of ${r.total} profiles (newest first). Tick up to 6 to plot.</p><table><tr><th></th><th>Float</th><th>Date</th><th>Lat, Lon</th><th>QC</th></tr>${items.map(i => `<tr><td><input type="checkbox" data-id="${i.id}" ${sel.has(i.id) ? "checked" : ""}></td><td>${esc(i.wmo_id)} #${i.cycle}</td><td>${day(i.time)}</td><td>${f(i.lat, 1)}, ${f(i.lon, 1)}</td><td>${chip("q-" + i.qc_status, i.qc_status)}</td></tr>`).join("")}</table>`;
    document.querySelectorAll("#xlist input").forEach(cb => cb.onchange = () => { cb.checked ? sel.add(+cb.dataset.id) : sel.delete(+cb.dataset.id); if (sel.size > 6) { sel.delete(+cb.dataset.id); cb.checked = false; toast("Maximum 6 profiles."); } draw(); });
    draw();
  }
  async function draw() {
    const ids = [...sel]; const ps = await Promise.all(ids.map(i => api("/profiles/" + i)));
    const y0 = +$("#xd0").value, y1 = +$("#xd1").value;
    const mk = k => ps.map(p => { const ms = p.measurements.filter(m => m[k] != null && m.depth != null && (k === "temperature" ? m.temp_status : m.sal_status) !== "invalid");
      return { x: ms.map(m => m[k]), y: ms.map(m => m.depth), mode: "lines+markers", name: `${p.profile.wmo_id} ${day(p.profile.time)}`, marker: { size: 4 } }; });
    const ly = t => PL({ xaxis: { title: t }, yaxis: { title: "Depth (m)", range: [y1, y0] } });
    plot("xt1", mk("temperature"), ly("Temperature (°C)")); plot("xt2", mk("salinity"), ly("Salinity (PSU)"));
  }
  async function drawTS() {
    const [a, b, c, d] = $("#xr").value.split(","), r = await api(`/timeseries?parameter=${$("#tp").value}&depth_bin=${encodeURIComponent($("#tb").value)}&lat_min=${a}&lat_max=${b}&lon_min=${c}&lon_max=${d}`);
    if (!r.monthly.length) { $("#xts").innerHTML = '<p class="muted">No valid data for this selection.</p>'; return; }
    const bl = {}; r.baseline.forEach(x => { bl[x.month] = x; });
    const xs = r.monthly.map(m => m.month), B = m => bl[+m.slice(5)];
    plot("xts", [{ x: xs, y: xs.map(m => B(m) ? B(m).median + 2 * B(m).sigma : null), mode: "lines", line: { width: 0 }, hoverinfo: "skip", showlegend: false },
      { x: xs, y: xs.map(m => B(m) ? B(m).median - 2 * B(m).sigma : null), mode: "lines", fill: "tonexty", fillcolor: "rgba(134,162,182,.22)", line: { width: 0 }, name: "baseline ±2σ", hoverinfo: "skip" },
      { x: xs, y: xs.map(m => B(m) ? B(m).median : null), mode: "lines", line: { color: "#86a2b6", dash: "dot" }, name: "baseline median" },
      { x: r.points.map(p => p.t), y: r.points.map(p => p.v), mode: "markers", name: "profiles", marker: { size: 3, color: "#4fd1d9", opacity: .4 } },
      { x: xs, y: r.monthly.map(m => m.mean), mode: "lines+markers", name: "monthly mean", line: { color: "#ff7a59" } }], PL({ yaxis: { title: `${$("#tp").value} (${r.unit})` } }));
  }
  $("#tp").onchange = $("#tb").onchange = drawTS; $("#xr").addEventListener("change", drawTS);
  $("#xgo").onclick = e => busy(e.target, async () => { await search(); await drawTS(); }); $("#xd0").onchange = $("#xd1").onchange = draw; await search(); await drawTS();
}

/* ---------- anomalies ---------- */
function openAnomaly(id) { go("anomalies", true, "anomaly/" + id); anomalyDetail(id).catch(e => toast("Error: " + e.message, 6000)); }
let aItems = [], aSort = { k: "robust_z", d: -1 };
async function anomaliesPage() {
  const el = $("#p-anomalies");
  el.innerHTML = header("Potential anomalies", "Ranked by robust z-score. Click a column to sort, a row to inspect its evidence.", `<label>Severity<select id="as"><option value="">all</option><option>moderate</option><option>high</option><option>severe</option></select></label><label>Parameter<select id="ap"><option value="">all</option><option>temperature</option><option>salinity</option></select></label><button class="btn ghost" id="arun">Run detection</button><a class="btn ghost" href="/api/export/anomalies.csv">Export CSV</a>`) + `<div class="panel scroll" style="max-height:none" id="atab"></div>`;
  const heads = [["id", "ID"], ["time", "Observed"], ["parameter", "Parameter · depth"], ["observed", "Observed"], ["baseline", "Baseline"], ["deviation", "Deviation"], ["robust_z", "z"], ["severity", "Severity"], ["spatial_pattern", "Spatial pattern"], ["event_id", "Event"]];
  const val = (a, k) => k === "robust_z" ? Math.abs(a.robust_z) : a[k] ?? -1;
  const render = (total) => {
    const it = [...aItems].sort((a, b) => (val(a, aSort.k) > val(b, aSort.k) ? 1 : -1) * aSort.d);
    $("#atab").innerHTML = it.length ? `<p class="muted small">${total} potential anomalies${total > 150 ? " (top 150 shown)" : ""}</p><table><tr>${heads.map(([k, l]) => `<th class="sort" data-k="${k}" aria-sort="${aSort.k === k ? (aSort.d > 0 ? "ascending" : "descending") : "none"}">${l}${aSort.k === k ? (aSort.d > 0 ? " ▲" : " ▼") : ""}</th>`).join("")}</tr>` +
      it.map(a => `<tr class="click" tabindex="0" onclick="openAnomaly(${a.id})" onkeydown="if(event.key==='Enter')openAnomaly(${a.id})"><td>#${a.id}</td><td>${day(a.time)}<br><span class="muted small">${f(a.lat, 1)}, ${f(a.lon, 1)}</span></td><td>${esc(a.parameter)} · ${esc(a.depth_bin)}</td><td>${f(a.observed)}</td><td>${f(a.baseline)}</td><td>${f(a.deviation)}</td><td>${f(a.robust_z, 1)}</td><td>${chip("sev-" + a.severity, a.severity)}</td><td class="small">${esc(a.spatial_pattern)}${a.iforest_flag ? "<br><span class='muted'>Isolation Forest agrees</span>" : ""}</td><td>${a.event_id ? `<a href="#event/${a.event_id}" onclick="event.stopPropagation()" style="color:var(--cyan)">#${a.event_id}</a>` : "–"}</td></tr>`).join("") + "</table>" :
      '<div class="empty"><h2>No anomalies match</h2><p>Load data on the Dashboard, or run detection.</p></div>';
    document.querySelectorAll("#atab th.sort").forEach(h => h.onclick = () => { aSort = { k: h.dataset.k, d: aSort.k === h.dataset.k ? -aSort.d : -1 }; render(total); });
  };
  const load = async () => { if (!$("#atab")) return; const r = await api(`/anomalies?limit=150&severity=${$("#as").value}&parameter=${$("#ap").value}`); aItems = r.items; render(r.total); };
  $("#as").onchange = $("#ap").onchange = load;
  $("#arun").onclick = e => busy(e.target, async () => { const r = await api("/analytics/run", { body: { parameter: "all" } }); toast(r.message || `Flagged ${r.anomalies_flagged} anomalies in ${r.events_found} candidate event(s).`); load(); });
  await load();
}
async function anomalyDetail(id) {
  const el = $("#p-anomalies"), a = await api("/anomalies/" + id), p = a.profile, u = a.unit;
  el.innerHTML = `<p><a href="#anomalies" id="back" style="color:var(--cyan)">← All anomalies</a></p>` + header(`Potential ${a.parameter} anomaly #${a.id}`, `${esc(a.depth_bin)} · float ${esc(p.wmo_id)} cycle ${p.cycle} · ${day(p.time)}`, `${chip("sev-" + a.severity, a.severity + " (statistical)")}<button class="btn ghost" onclick="askCopilot(${a.id})">Ask Copilot about this</button>`) +
    `<div class="kpis"><div class="kpi"><b>${f(a.observed)} ${u}</b><span>observed (depth-range mean)</span></div><div class="kpi"><b>${f(a.baseline)} ${u}</b><span>baseline median (n=${a.sample_n})</span></div><div class="kpi hot"><b>${a.deviation > 0 ? "+" : ""}${f(a.deviation)} ${u}</b><span>deviation${a.rel_dev != null ? ` (${f(a.rel_dev, 1)}%)` : ""}</span></div><div class="kpi"><b>${f(a.robust_z, 1)}</b><span>robust z (σ≈${f(a.sigma)})</span></div></div>
    <div class="grid g2"><div class="panel"><h3>Profile vs seasonal baseline</h3><div id="dchart" style="height:340px"></div><p class="muted small">Points show the baseline median per depth range with ±2σ bars.</p></div><div><div id="dmap2" class="map" style="height:340px"></div><p class="muted small">Cyan: this profile. Circles: neighbours within 600 km / 20 days, coloured by deviation.</p></div></div>
    <div class="grid g2" style="margin-top:16px"><div class="panel"><h3>Why it was flagged</h3><p>${esc(a.explanation)}</p><dl class="kv"><dt>Method</dt><dd>${esc(a.method)} (threshold-based)</dd><dt>Cross-check</dt><dd>${a.iforest_flag ? "Isolation Forest also flagged this profile" : "Isolation Forest did not flag this profile"}</dd><dt>Spatial evidence</dt><dd>${a.n_neighbors} neighbours, ${a.n_agree} in agreement · ${esc(a.spatial_pattern)}</dd><dt>Event grouping</dt><dd>${a.event ? `<a href="#event/${a.event_id}" style="color:var(--cyan)">Event #${a.event_id}</a>: ${a.event.n_profiles} profiles, ${a.event.n_floats} float(s), ${esc(a.event.corroboration)}` : "not part of a cluster"}</dd><dt>Profile QC</dt><dd>${a.qc_summary.valid} valid · ${a.qc_summary.suspect} suspect · ${a.qc_summary.invalid} invalid · ${a.qc_summary.missing} missing levels</dd><dt>Source</dt><dd>${esc(p.source)}</dd></dl></div>
    <div class="panel"><h3>Uncertainty and limitations</h3><ul class="lim">${a.limitations.map(l => `<li>${esc(l)}</li>`).join("")}</ul><h3 style="margin-top:14px">Supporting neighbours</h3><div class="scroll" style="max-height:170px"><table><tr><th>Profile</th><th>Dist km</th><th>Δ days</th><th>z</th></tr>${a.neighbors.slice(0, 12).map(n => `<tr><td>#${n.profile_id}</td><td>${f(n.dist_km, 0)}</td><td>${f(n.dt_days, 1)}</td><td>${f(n.z, 1)}</td></tr>`).join("") || '<tr><td colspan="4" class="muted">none</td></tr>'}</table></div></div></div>`;
  $("#back").onclick = e => { e.preventDefault(); go("anomalies"); };
  const ms = a.measurements.filter(m => m[a.parameter] != null && m.depth != null && (a.parameter === "temperature" ? m.temp_status : m.sal_status) === "valid");
  plot("dchart", [{ x: a.baseline_profile.map(b => b.median), y: a.baseline_profile.map(b => b.mid), mode: "markers", name: "baseline median ±2σ", marker: { color: "#86a2b6", size: 8 }, error_x: { type: "data", array: a.baseline_profile.map(b => 2 * b.sigma), color: "#86a2b6" } },
    { x: ms.map(m => m[a.parameter]), y: ms.map(m => m.depth), mode: "lines+markers", name: "observed profile", line: { color: "#ff7a59" } }], PL({ xaxis: { title: `${a.parameter} (${u})` }, yaxis: { title: "Depth (m)", range: [1000, 0] } }));
  const m = mkMap("dmap2", [p.lat, p.lon], 6);
  a.neighbors.forEach(n => L.circleMarker([n.lat, n.lon], { radius: 6, color: Math.abs(n.z) >= 2.5 ? "#ff7a59" : "#86a2b6", weight: 1, fillOpacity: .4 }).bindPopup(`#${n.profile_id}: z=${f(n.z, 1)}`).addTo(m));
  L.circleMarker([p.lat, p.lon], { radius: 9, color: "#4fd1d9", weight: 3, fillOpacity: .3 }).addTo(m);
}

/* ---------- events ---------- */
function openEvent(id) { go("events", true, "event/" + id); events(id).catch(e => toast("Error: " + e.message, 6000)); }
async function events(selId) {
  const el = $("#p-events"), ev = await api("/events");
  el.innerHTML = header("Candidate events", "Anomalies grouped in space and time with DBSCAN. A statistical grouping, not a confirmed oceanographic event.") + (ev.length ?
    `<div class="grid g2"><div id="evmap" class="map"></div><div class="panel scroll" style="max-height:460px"><table><tr><th>ID</th><th>Parameter</th><th>Period</th><th>Evidence</th><th>Severity</th></tr>${ev.map(e => `<tr class="click" tabindex="0" onclick="showEvent(${e.id})" onkeydown="if(event.key==='Enter')showEvent(${e.id})"><td>#${e.id}</td><td>${esc(e.parameter)}</td><td class="small">${day(e.start_time)} → ${day(e.end_time)}</td><td class="small">${e.n_profiles} profiles · ${e.n_floats} float(s)<br><span class="muted">${esc(e.corroboration)}</span></td><td>${chip("sev-" + e.severity, e.severity)}</td></tr>`).join("")}</table></div></div><div id="evdetail" style="margin-top:16px"></div>` :
    '<div class="panel empty"><h2>No candidate events</h2><p>Events appear when at least 3 anomalies cluster in space and time. Load data and run detection first.</p></div>');
  if (!ev.length) return;
  const m = mkMap("evmap", [ev[0].centroid_lat, ev[0].centroid_lon], 5), grp = [];
  ev.forEach(e => { const c = L.circle([e.centroid_lat, e.centroid_lon], { radius: Math.max(e.radius_km, 40) * 1000, color: e.parameter === "temperature" ? "#ff7a59" : "#4fd1d9", weight: 2, fillOpacity: .12 }).bindTooltip(`Event #${e.id} (${e.parameter})`).on("click", () => showEvent(e.id)).addTo(m); grp.push(c); });
  m.fitBounds(L.featureGroup(grp).getBounds().pad(0.3));
  await showEvent(selId || ev[0].id, !selId);
}
async function showEvent(id, quiet) {
  const e = await api("/events/" + id), u = e.parameter === "temperature" ? "°C" : "PSU", BINS = ["0-50 m", "50-100 m", "100-200 m", "200-500 m", "500-1000 m"];
  if (!quiet) { lastHash = "event/" + id; location.hash = lastHash; }
  $("#evdetail").innerHTML = `<div class="grid g2"><div class="panel"><h3>Event #${e.id} · ${esc(e.parameter)}</h3><p>${esc(e.summary)}</p><dl class="kv"><dt>Centre</dt><dd>${f(e.centroid_lat, 2)}, ${f(e.centroid_lon, 2)} (extent ≤ ${f(e.radius_km, 0)} km)</dd><dt>Period</dt><dd>${day(e.start_time)} to ${day(e.end_time)}</dd><dt>Mean deviation</dt><dd>${e.mean_deviation > 0 ? "+" : ""}${f(e.mean_deviation)} ${u}</dd><dt>Strongest z</dt><dd>${f(e.max_abs_z, 1)}</dd></dl></div>
    <div class="panel"><h3>Depth and time of flagged values</h3><div id="evch" style="height:260px"></div></div></div>
    <div class="panel scroll" style="margin-top:16px;max-height:320px"><table><tr><th>Anomaly</th><th>Float</th><th>Date</th><th>Depth range</th><th>Deviation</th><th>z</th></tr>${e.anomalies.map(a => `<tr class="click" onclick="openAnomaly(${a.id})"><td>#${a.id}</td><td>${esc(a.wmo_id)}</td><td>${day(a.time)}</td><td>${esc(a.depth_bin)}</td><td>${f(a.deviation)}</td><td>${f(a.robust_z, 1)}</td></tr>`).join("")}</table></div>`;
  plot("evch", [{ x: e.anomalies.map(a => a.time), y: e.anomalies.map(a => a.depth_bin), mode: "markers", marker: { size: 9, color: e.anomalies.map(a => a.deviation), colorscale: "RdBu", reversescale: true, colorbar: { title: u }, cmid: 0 } }], PL({ yaxis: { autorange: "reversed", categoryorder: "array", categoryarray: BINS, title: "Depth range" } }));
}

/* ---------- forecast ---------- */
async function forecast() {
  const el = $("#p-forecast");
  el.innerHTML = header("Forecasting", "Regional monthly means, validated on a chronological hold-out. The app refuses when data cannot support a forecast.") + `<div class="panel"><div class="row"><label>Parameter<select id="fp"><option>temperature</option><option>salinity</option></select></label><label>Region<select id="fr"><option value="">All data</option><option value="5,27,50,78" selected>Arabian Sea</option></select></label><label>Depth range<select id="fb"><option>0-50 m</option><option>50-100 m</option><option>100-200 m</option><option>200-500 m</option></select></label><label>Horizon (months)<select id="fh"><option>1</option><option>2</option><option selected>3</option><option>6</option></select></label><button class="btn" id="fgo">Run forecast</button></div></div><div id="fout" style="margin-top:16px"></div>`;
  $("#fgo").onclick = e => busy(e.target, async () => {
    const b = { parameter: $("#fp").value, depth_bin: $("#fb").value, horizon: +$("#fh").value }; if ($("#fr").value) { const [a, c, d, g] = $("#fr").value.split(",").map(Number); Object.assign(b, { lat_min: a, lat_max: c, lon_min: d, lon_max: g }); }
    const r = await api("/forecast", { body: b }), o = $("#fout");
    if (!r.available) { o.innerHTML = `<div class="panel empty"><h2>Forecast unavailable</h2><p>${esc(r.reason)}</p></div>`; return; }
    const dp = r.parameter === "temperature" ? 2 : 3;
    o.innerHTML = `<div class="grid g3"><div class="panel"><div id="fch" style="height:360px"></div></div><div class="panel"><h3>Model</h3><dl class="kv"><dt>Selected</dt><dd>${esc(r.selected_model)}</dd><dt>Chosen on</dt><dd>validation window (last 12 to 6 months)</dd><dt>Input period</dt><dd>${r.input_period} (${r.n_months} months)</dd><dt>Skill vs persistence</dt><dd>${r.skill_vs_persistence == null ? "n/a" : f(r.skill_vs_persistence * 100, 0) + "% lower test RMSE"}</dd></dl><p class="muted small" style="margin-top:12px">${esc(r.uncertainty_note)}</p><ul class="lim">${r.limitations.map(l => `<li>${esc(l)}</li>`).join("")}</ul></div></div>
      <div class="panel" style="margin-top:16px"><h3>Evaluation (${esc(r.unit)})</h3><table><tr><th>Model</th><th>Validation MAE</th><th>Validation RMSE</th><th>Test MAE</th><th>Test RMSE</th></tr>${r.metrics.map(m => `<tr><td>${esc(m.model)}${m.model === r.selected_model ? " " + chip("q-valid", "selected") : ""}</td><td>${f(m.val_mae, dp)}</td><td>${f(m.val_rmse, dp)}</td><td>${f(m.test_mae, dp)}</td><td>${f(m.test_rmse, dp)}</td></tr>`).join("")}</table></div>`;
    const fc = r.forecast;
    plot("fch", [{ x: r.history.map(h => h.month), y: r.history.map(h => h.value), name: "observed monthly mean", mode: "lines+markers", line: { color: "#4fd1d9" } },
      { x: fc.map(x => x.month).concat(fc.map(x => x.month).reverse()), y: fc.map(x => x.upper).concat(fc.map(x => x.lower).reverse()), fill: "toself", fillcolor: "rgba(255,122,89,.2)", line: { width: 0 }, name: "approx. 90% interval", hoverinfo: "skip" },
      { x: fc.map(x => x.month), y: fc.map(x => x.value), name: "forecast", mode: "lines+markers", line: { color: "#ff7a59", dash: "dash" } }], PL({ yaxis: { title: `${r.parameter} (${r.unit})` } }));
  });
}

/* ---------- copilot ---------- */
function askCopilot(id) { ctxAnomaly = id; go("copilot"); }
async function copilot() {
  const el = $("#p-copilot"), s = await api("/copilot/suggestions");
  const renderCtx = () => { const c = $("#cctx"); if (c) c.innerHTML = ctxAnomaly ? `<span class="ctx">Focus: anomaly #${ctxAnomaly}<button aria-label="Clear focus" id="cclr">✕</button></span>` : '<span class="muted small">Tip: open an anomaly and press “Ask Copilot about this”, then ask “explain this”.</span>'; if ($("#cclr")) $("#cclr").onclick = () => { ctxAnomaly = null; renderCtx(); }; };
  if (!el.dataset.init) {
    el.innerHTML = header("AI Copilot", "Answers come from database queries and analytics tools, never from model memory.", '<button class="btn ghost" id="cnew">Clear chat</button>') + `<div class="panel chat"><div class="msgs" id="msgs" aria-live="polite"><div class="m a">Ask about anomalies, candidate events, regions, forecasts, data quality, or request a report. I only report what is in the database and will say when data is insufficient.</div></div><div id="cctx" style="margin-top:8px"></div><div class="sugg" id="sg"></div><div class="row"><input id="ci" style="flex:1" aria-label="Question" placeholder="Ask about the ocean data…" maxlength="500"><button class="btn" id="cs">Send</button></div></div>`;
    el.dataset.init = 1;
    const send = async t => { t = (t || $("#ci").value).trim(); if (!t) return; $("#ci").value = ""; const box = $("#msgs"); box.insertAdjacentHTML("beforeend", `<div class="m u">${esc(t)}</div>`); const w = document.createElement("div"); w.className = "m a"; w.innerHTML = '<span class="spin"></span>'; box.append(w); box.scrollTop = 1e9;
      try { const r = await api("/copilot/chat", { body: { message: t, context_anomaly_id: ctxAnomaly } }); if (r.focus_anomaly_id) { ctxAnomaly = r.focus_anomaly_id; renderCtx(); }
        const html = esc(r.answer).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
        const src = r.sources.filter(x => x.type !== "profile").slice(0, 10).map(x => `<a onclick="${x.type === "event" ? "openEvent" : "openAnomaly"}(${x.id})">${x.type} #${x.id}</a>`).join(" ") + (r.links || []).map(l => `<a href="${esc(l.url)}" target="_blank" rel="noopener">${esc(l.label)}</a>`).join(" ");
        w.innerHTML = html + (src ? `<div class="src" style="margin-top:8px">Evidence: ${src}</div>` : "") + `<div class="muted small" style="margin-top:6px">tools used: ${r.tools.join(", ") || "none"}</div>`; } catch (e) { w.textContent = "Error: " + e.message; } box.scrollTop = 1e9; };
    $("#cs").onclick = () => send(); $("#ci").onkeydown = e => { if (e.key === "Enter") send(); };
    $("#cnew").onclick = () => { $("#msgs").innerHTML = '<div class="m a">Chat cleared. What would you like to know?</div>'; };
    $("#sg").innerHTML = s.map(x => `<button>${esc(x)}</button>`).join(""); document.querySelectorAll("#sg button").forEach(b => b.onclick = () => send(b.textContent));
  }
  renderCtx();
}

/* ---------- monitoring ---------- */
async function monitoring() {
  const el = $("#p-monitoring");
  el.innerHTML = header("Monitoring regions", "Define areas to watch. Each run checks for new potential anomalies and records alerts (no duplicates).") +
    `<div class="grid g2"><div class="panel"><h3>New region</h3><div class="row"><label>Name<input id="mn" placeholder="e.g. Arabian Sea north"></label><label>Check every (h)<input id="mf" type="number" value="24" min="1" style="width:90px"></label></div>
    <div class="row" style="margin-top:10px"><label>Lat min<input id="m1" type="number" step="0.1" value="15" style="width:90px"></label><label>Lat max<input id="m2" type="number" step="0.1" value="22" style="width:90px"></label><label>Lon min<input id="m3" type="number" step="0.1" value="60" style="width:90px"></label><label>Lon max<input id="m4" type="number" step="0.1" value="68" style="width:90px"></label></div>
    <div class="row" style="margin-top:10px"><label style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="mt" checked>temperature</label><label style="flex-direction:row;align-items:center;gap:6px"><input type="checkbox" id="ms">salinity</label></div>
    <div class="row" style="margin-top:12px"><button class="btn ghost" id="mview">Use map view</button><button class="btn" id="madd">Create region</button></div></div><div id="mmap" class="map sm"></div></div>
    <div class="panel" style="margin-top:16px"><h3>Regions</h3><div id="mlist"></div></div><div class="panel" style="margin-top:16px"><h3>Alert history</h3><div class="scroll" id="alist"></div></div>`;
  const m = mkMap("mmap");
  async function load() {
    const rs = await api("/monitoring-regions"); m.eachLayer(l => l instanceof L.Rectangle && m.removeLayer(l));
    rs.forEach(r => L.rectangle([[r.lat_min, r.lon_min], [r.lat_max, r.lon_max]], { color: r.enabled ? "#4fd1d9" : "#86a2b6", weight: 1.5, fillOpacity: .08 }).bindTooltip(r.name).addTo(m));
    $("#mlist").innerHTML = rs.length ? `<table><tr><th>Name</th><th>Bounds (lat, lon)</th><th>Parameters</th><th>Every</th><th>Last run</th><th></th></tr>${rs.map(r => `<tr><td>${esc(r.name)}</td><td class="small">${r.lat_min}–${r.lat_max}, ${r.lon_min}–${r.lon_max}</td><td>${esc(r.parameters.join(", "))}</td><td>${r.frequency_hours} h</td><td>${r.last_run_at ? day(r.last_run_at) : "never"}</td><td class="row"><button class="btn" data-run="${r.id}">Run now</button><button class="btn ghost" data-tog="${r.id}" data-en="${r.enabled}">${r.enabled ? "Disable" : "Enable"}</button><button class="btn ghost" data-del="${r.id}">Delete</button></td></tr>`).join("")}</table>` : '<p class="muted">No regions yet. Create one on the left.</p>';
    document.querySelectorAll("[data-run]").forEach(b => b.onclick = () => busy(b, async () => { const r = await api(`/monitoring-regions/${b.dataset.run}/run`, { method: "POST" }); toast(`Run complete: ${r.new_alerts} new alert(s).`); load(); }));
    document.querySelectorAll("[data-tog]").forEach(b => b.onclick = async () => { await api("/monitoring-regions/" + b.dataset.tog, { method: "PATCH", body: { enabled: b.dataset.en !== "true" } }); load(); });
    document.querySelectorAll("[data-del]").forEach(b => b.onclick = async () => { if (confirm("Delete this region and its alerts?")) { await api("/monitoring-regions/" + b.dataset.del, { method: "DELETE" }); load(); } });
    const al = await api("/alerts");
    $("#alist").innerHTML = al.length ? `<table><tr><th>Region</th><th>Observed</th><th>Parameter · depth</th><th>Deviation</th><th>Severity</th><th>Status</th></tr>${al.map(a => `<tr class="click" onclick="openAnomaly(${a.anomaly_id})"><td>${esc(a.region)}</td><td>${day(a.time)}</td><td>${esc(a.parameter)} · ${esc(a.depth_bin)}</td><td>${f(a.deviation)}</td><td>${chip("sev-" + a.severity, a.severity)}</td><td>${esc(a.status)}</td></tr>`).join("")}</table>` : '<p class="muted">No alerts yet. Run a region to generate alerts.</p>';
  }
  $("#mview").onclick = () => { const b = m.getBounds(); $("#m1").value = b.getSouth().toFixed(1); $("#m2").value = b.getNorth().toFixed(1); $("#m3").value = b.getWest().toFixed(1); $("#m4").value = b.getEast().toFixed(1); };
  $("#madd").onclick = e => busy(e.target, async () => { const ps = [$("#mt").checked && "temperature", $("#ms").checked && "salinity"].filter(Boolean);
    await api("/monitoring-regions", { body: { name: $("#mn").value || "Unnamed region", lat_min: +$("#m1").value, lat_max: +$("#m2").value, lon_min: +$("#m3").value, lon_max: +$("#m4").value, parameters: ps, frequency_hours: +$("#mf").value } }); toast("Region created."); load(); });
  await load();
}

/* ---------- transparency ---------- */
async function transparency() {
  const el = $("#p-transparency"), [ds, mi, qc, log] = await Promise.all([api("/data-sources"), api("/model-info"), api("/qc-summary"), api("/ingestion-log")]);
  const row = a => a.map(x => `${esc(x.status || x.qc_status)}: ${x.n}`).join(" · ") || "–";
  el.innerHTML = header("Data & model transparency", "What the data is, how it was checked, and what the models can and cannot say.") +
    `<div class="grid g2"><div class="panel"><h3>Data sources</h3>${ds.map(d => `<p><b>${esc(d.name)}</b> ${chip(d.status.startsWith("built") ? "q-suspect" : "q-valid", d.status)}<br><span class="muted small">${esc(d.provides)}. Access: ${esc(d.access)}. ${esc(d.notes)}</span></p>`).join("")}
    <h3 style="margin-top:14px">Fetch real ARGO data</h3><div class="row"><label>Lat min<input id="al1" type="number" value="8" style="width:80px"></label><label>Lat max<input id="al2" type="number" value="24" style="width:80px"></label><label>Lon min<input id="ao1" type="number" value="55" style="width:80px"></label><label>Lon max<input id="ao2" type="number" value="75" style="width:80px"></label>
    <label>Start<input id="as1" type="date" value="2024-01-01"></label><label>End<input id="as2" type="date" value="2024-06-30"></label><button class="btn" id="ago">Fetch</button></div><p class="muted small">Needs <code>ARGOVIS_API_KEY</code> in <code>.env</code>. Real data and the synthetic sample can be reset below.</p><button class="btn ghost" id="reset">Clear all data</button></div>
    <div class="panel"><h3>Quality control</h3><dl class="kv"><dt>Profiles</dt><dd>${row(qc.profiles)}</dd><dt>Temperature levels</dt><dd>${row(qc.temperature_levels)}</dd><dt>Salinity levels</dt><dd>${row(qc.salinity_levels)}</dd><dt>Rules</dt><dd class="small">Temp valid ${mi.qc.temperature_valid_range_C.join("–")} °C, typical ${mi.qc.temperature_typical_range_C.join("–")} °C; salinity valid ${mi.qc.salinity_valid_range_PSU.join("–")}, typical ${mi.qc.salinity_typical_range_PSU.join("–")} PSU; Argo flags: ${esc(mi.qc.argo_flags)}; ${esc(mi.qc.depth)}. Originals are never altered.</dd></dl>
    <div class="scroll" style="max-height:170px;margin-top:8px"><table><tr><th>Profile</th><th>Status</th><th>Reason</th></tr>${qc.flagged_profiles.map(p => `<tr><td class="small">${esc(p.external_id)}</td><td>${chip("q-" + p.qc_status, p.qc_status)}</td><td class="small">${esc(p.qc_reason)}</td></tr>`).join("") || '<tr><td colspan="3" class="muted">None</td></tr>'}</table></div></div></div>
    <div class="grid g2" style="margin-top:16px"><div class="panel"><h3>Methods</h3><dl class="kv"><dt>Baseline</dt><dd class="small">${esc(mi.baseline.unit)}, grouped by ${esc(mi.baseline.grouping)}; ${esc(mi.baseline.statistics)}; ≥${mi.baseline.min_profiles} profiles; period: ${esc(mi.baseline.period)}</dd><dt>Detection</dt><dd class="small">${esc(mi.anomaly.primary)}; threshold ${mi.anomaly.default_threshold}; ${esc(mi.anomaly.severity)}</dd><dt>Cross-check</dt><dd class="small">${esc(mi.anomaly.cross_check)}; ${esc(mi.anomaly.spatial_check)}</dd><dt>Forecast</dt><dd class="small">${mi.forecast.models.join(", ")}; ${esc(mi.forecast.validation)}; ${mi.forecast.metrics.join(", ")}</dd><dt>Copilot</dt><dd class="small">provider: ${esc(mi.copilot.provider)}; ${esc(mi.copilot.tools)}</dd></dl></div>
    <div class="panel"><h3>Known limitations</h3><ul class="lim">${mi.known_limitations.map(l => `<li>${esc(l)}</li>`).join("")}</ul><h3 style="margin-top:14px">Ingestion log</h3><div class="scroll" style="max-height:150px"><table><tr><th>When</th><th>Source</th><th>Stored</th><th>Dupes</th></tr>${log.map(l => `<tr><td class="small">${esc(l.started_at.slice(0, 19))}</td><td>${esc(l.source)}</td><td>${l.stored}/${l.received}</td><td>${l.duplicates}</td></tr>`).join("")}</table></div></div></div>`;
  el.insertAdjacentHTML("beforeend", `<div class="panel" style="margin-top:16px"><div class="head" style="margin-bottom:6px"><div><h3>Detector benchmark</h3><p class="muted small" style="margin:2px 0 0">Compares five candidate methods at profile level on the current evaluation window.</p></div><div class="row"><label>Parameter<select id="bp"><option>temperature</option><option>salinity</option></select></label><button class="btn" id="bgo">Run benchmark</button></div></div><div id="bout"><p class="muted">Press “Run benchmark”.</p></div></div>`);
  $("#bgo").onclick = e => busy(e.target, async () => {
    const r = await api("/analytics/evaluate", { body: { parameter: $("#bp").value } });
    if (r.status !== "ok") { $("#bout").innerHTML = `<p class="muted">${esc(r.message)}</p>`; return; }
    const gt = r.ground_truth_available;
    $("#bout").innerHTML = `<p class="small muted">${esc(r.note)} Evaluated ${r.evaluated_profiles} profiles${gt ? `, ${r.true_event_profiles} in the injected event` : ""}.</p><div class="grid g2"><div class="scroll"><table><tr><th>Method</th><th>Flagged</th>${gt ? "<th>TP</th><th>FP</th><th>FN</th><th>Precision</th><th>Recall</th><th>F1</th>" : ""}</tr>${r.results.map(x => `<tr><td class="small">${esc(x.method)}</td><td>${x.flagged_profiles}</td>${gt ? `<td>${x.tp}</td><td>${x.fp}</td><td>${x.fn}</td><td>${f(x.precision)}</td><td>${f(x.recall)}</td><td>${f(x.f1)}</td>` : ""}</tr>`).join("")}</table></div><div id="bchart" style="height:260px"></div></div>`;
    if (gt) plot("bchart", ["precision", "recall", "f1"].map(k => ({ type: "bar", name: k, x: r.results.map(x => x.method.split(" ")[0]), y: r.results.map(x => x[k]) })), PL({ barmode: "group", yaxis: { range: [0, 1.05] }, margin: { l: 40, r: 10, t: 10, b: 90 } }));
  });
  $("#ago").onclick = e => busy(e.target, async () => { const r = await api("/ingest/argovis", { body: { lat_min: +$("#al1").value, lat_max: +$("#al2").value, lon_min: +$("#ao1").value, lon_max: +$("#ao2").value, start: $("#as1").value, end: $("#as2").value } }); toast(`Argovis: stored ${r.stored} profiles (${r.duplicates} duplicates). Run detection from the Anomalies page.`, 7000); transparency(); });
  $("#reset").onclick = async () => { if (confirm("Delete all profiles, anomalies and alerts?")) { await api("/data/reset", { method: "POST" }); toast("Data cleared."); refreshBanner(); transparency(); } };
}

route();
