"""Normalised profile format -> database. Handles duplicate protection and QC. Source-agnostic.

Normalised profile: {external_id, wmo, cycle, time(ISO), lat, lon,
  levels:[{pressure, temperature, salinity, pressure_qc, temperature_qc, salinity_qc}]}
"""
from datetime import datetime, timezone
from .. import qc

def store_profiles(conn, profiles, source):
    stats = {"received": 0, "stored": 0, "duplicates": 0, "invalid_profiles": 0}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for p in profiles:
        stats["received"] += 1
        if conn.execute("SELECT 1 FROM profiles WHERE external_id=?", (p["external_id"],)).fetchone():
            stats["duplicates"] += 1; continue
        if conn.execute("""SELECT 1 FROM profiles p JOIN floats f ON f.id=p.float_id
                           WHERE f.wmo_id=? AND p.time=? AND p.lat IS ? AND p.lon IS ?""",
                        (p["wmo"], p["time"], p.get("lat"), p.get("lon"))).fetchone():
            stats["duplicates"] += 1; continue
        hs, hr = qc.qc_profile_header(p)
        results = [qc.qc_level(lv, p.get("lat")) for lv in p.get("levels", [])]
        status, reason = qc.profile_status_from_levels(hs, hr, results)
        if status == "invalid": stats["invalid_profiles"] += 1
        conn.execute("INSERT OR IGNORE INTO floats(wmo_id, source) VALUES(?,?)", (p["wmo"], source))
        fid = conn.execute("SELECT id FROM floats WHERE wmo_id=?", (p["wmo"],)).fetchone()[0]
        cur = conn.execute(
            "INSERT INTO profiles(float_id,external_id,time,lat,lon,cycle,source,ingested_at,qc_status,qc_reason) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (fid, p["external_id"], p["time"], p.get("lat"), p.get("lon"), p.get("cycle"), source, now, status, reason))
        pid = cur.lastrowid
        conn.executemany(
            """INSERT INTO measurements(profile_id,pressure,depth,temperature,salinity,pressure_qc,temperature_qc,
               salinity_qc,temp_status,sal_status,qc_reason) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            [(pid, lv.get("pressure"), r["depth"], lv.get("temperature"), lv.get("salinity"), lv.get("pressure_qc"),
              lv.get("temperature_qc"), lv.get("salinity_qc"), r["temp_status"], r["sal_status"], r["reason"])
             for lv, r in zip(p["levels"], results)])
        stats["stored"] += 1
    conn.execute("INSERT INTO ingestion_log(source,started_at,status,received,stored,duplicates,message) VALUES(?,?,?,?,?,?,?)",
                 (source, now, "ok", stats["received"], stats["stored"], stats["duplicates"],
                  f"{stats['invalid_profiles']} profiles failed header QC (kept, flagged invalid)"))
    conn.commit()
    return stats
