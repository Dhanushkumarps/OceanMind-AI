// Headless UI smoke test (jsdom, Leaflet/Plotly stubbed). Needs `npm i jsdom` and a running server with demo data + one region. See README.
const { JSDOM } = require("jsdom"); const fs = require("fs");
const BASE = process.env.BASE || "http://127.0.0.1:8123", ROOT = __dirname + "/../frontend/";
(async () => {
  let html = fs.readFileSync(ROOT + "index.html", "utf8").replace(/<script[^>]*><\/script>/g, "");
  const dom = new JSDOM(html, { url: BASE + "/", runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window, plots = {}, errors = []; w.fetch = (u, o) => fetch(new URL(u, BASE), o);
  const chain = () => new Proxy(function () {}, { get: (t, k) => k === "getBounds" ? () => chain() : k === "pad" ? () => chain() : chain(), apply: () => chain() });
  w.L = chain();
  w.Plotly = { newPlot: (id, data, layout) => { plots[id] = data; if (!w.document.getElementById(id)) errors.push("plot target missing: " + id); } };
  w.confirm = () => true; w.addEventListener("error", e => errors.push("window error: " + e.message));
  w.eval(fs.readFileSync(ROOT + "app.js", "utf8") + "\n;window.__t={go,openAnomaly,openEvent,showEvent,pages,current:()=>current};");
  const sleep = ms => new Promise(r => setTimeout(r, ms)); await sleep(1500);
  const T = w.__t, text = id => w.document.getElementById(id).textContent.replace(/\s+/g, " ").trim();
  const check = (name, cond) => { console.log((cond ? "PASS " : "FAIL ") + name); if (!cond) errors.push(name); };
  check("dashboard KPIs rendered", /potential anomalies/.test(text("p-dashboard")) && /candidate events/.test(text("p-dashboard")));
  check("dashboard plots (severity+coverage)", plots.sevchart && plots.covchart);
  for (const p of ["explorer", "anomalies", "events", "forecast", "copilot", "monitoring", "transparency"]) {
    T.go(p); await sleep(1800); const t = text("p-" + p);
    check(p + " renders without error panel", t.length > 80 && !/Something went wrong/.test(t)); if (/Something went wrong/.test(t)) console.log("   ->", t.slice(0, 200));
  }
  T.go("explorer"); await sleep(1500); check("explorer plots", plots.xt1 && plots.xt2 && plots.xts && plots.xts.length === 5);
  T.go("anomalies"); await sleep(1200); const row = w.document.querySelector("#atab tr.click"); check("anomaly rows present", !!row);
  w.document.querySelector("#atab th.sort[data-k=deviation]").click(); await sleep(100); check("sorting re-renders", !!w.document.querySelector("#atab tr.click"));
  T.openAnomaly(+row.getAttribute("onclick").match(/\d+/)[0]); await sleep(1500); check("anomaly detail + chart", /Why it was flagged/.test(text("p-anomalies")) && plots.dchart);
  const evid = (await (await fetch(BASE + "/api/events")).json())[0].id; T.openEvent(evid); await sleep(1500); check("event detail + chart", new RegExp("Event #" + evid).test(text("p-events")) && plots.evch);
  T.go("forecast"); w.document.getElementById("fgo").click(); await sleep(2500); check("forecast chart + RF row", plots.fch && /random_forest_seasonal/.test(text("fout")));
  T.go("copilot"); await sleep(800); w.document.getElementById("ci").value = "where are the candidate events?"; w.document.getElementById("cs").click(); await sleep(1500); check("copilot answers with event evidence", /candidate event/.test(text("msgs")) && /event #\d/.test(text("msgs")));
  T.go("monitoring"); await sleep(1500); check("monitoring lists region", /Arabian Sea/.test(text("mlist")));
  T.go("transparency"); await sleep(1500); w.document.getElementById("bgo").click(); await sleep(4000); check("benchmark table+chart", /seasonal_robust_z/.test(text("bout")) && plots.bchart);
  console.log(errors.length ? "\nERRORS:\n" + errors.join("\n") : "\nALL FRONTEND CHECKS PASSED"); process.exit(errors.length ? 1 : 0);
})();
