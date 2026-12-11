"""Argovis adapter (real ARGO data).  !! NOT TESTED against the live API in the build environment (no network) !!
Based on the public Argovis API v2 docs: GET {root}/argo?startDate=&endDate=&polygon=[[lon,lat],...]&data=temperature,salinity
with header x-argokey. If the response shape differs, fix `_parse` only; the rest of the app is source-agnostic.
Free key: https://argovis-keygen.colorado.edu
"""
import json, os
import httpx

def _col(doc, names, name):
    if name not in names: return None
    return doc["data"][names.index(name)]

def _parse(doc):
    names = doc["data_info"][0]
    pres, temp, sal = _col(doc, names, "pressure"), _col(doc, names, "temperature"), _col(doc, names, "salinity")
    if pres is None or temp is None:
        return None
    pq, tq, sq = (_col(doc, names, "pressure_argoqc"), _col(doc, names, "temperature_argoqc"), _col(doc, names, "salinity_argoqc"))
    levels = [{"pressure": p, "temperature": temp[i], "salinity": sal[i] if sal else None,
               "pressure_qc": pq[i] if pq else None, "temperature_qc": tq[i] if tq else None,
               "salinity_qc": sq[i] if sq else None} for i, p in enumerate(pres)]
    lon, lat = doc["geolocation"]["coordinates"]
    meta = doc.get("metadata", doc["_id"])
    meta = meta[0] if isinstance(meta, list) else meta
    try: cycle = int(str(doc["_id"]).split("_")[-1])
    except ValueError: cycle = None
    return {"external_id": str(doc["_id"]), "wmo": str(meta).split("_")[0], "cycle": cycle,
            "time": doc["timestamp"], "lat": lat, "lon": lon, "levels": levels}

def fetch(lat_min, lat_max, lon_min, lon_max, start, end, api_key=None, timeout=60):
    key = api_key or os.getenv("ARGOVIS_API_KEY", "")
    if not key:
        raise RuntimeError("ARGOVIS_API_KEY is not set. Get a free key at https://argovis-keygen.colorado.edu")
    root = os.getenv("ARGOVIS_API_ROOT", "https://argovis-api.colorado.edu")
    polygon = [[lon_min, lat_min], [lon_min, lat_max], [lon_max, lat_max], [lon_max, lat_min], [lon_min, lat_min]]
    params = {"startDate": f"{start}T00:00:00Z", "endDate": f"{end}T00:00:00Z",
              "polygon": json.dumps(polygon), "data": "temperature,salinity,pressure"}
    last = None
    for _ in range(3):
        try:
            r = httpx.get(f"{root}/argo", params=params, headers={"x-argokey": key}, timeout=timeout)
            if r.status_code == 429: raise RuntimeError("Argovis rate limit reached (429). Try a smaller region/date range.")
            r.raise_for_status()
            return [p for p in (_parse(d) for d in r.json()) if p]
        except (httpx.HTTPError, RuntimeError) as e:
            last = e
    raise RuntimeError(f"Argovis request failed after 3 attempts: {last}")
