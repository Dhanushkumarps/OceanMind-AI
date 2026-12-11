"""Quality control. Original values are never modified: QC only attaches a status + reason."""
import math
from datetime import datetime

# Argo QC flags -> our status. 1,2 good; 3 probably bad; 4 bad; 9 missing; others unchecked -> suspect.
ARGO_FLAG = {1: "valid", 2: "valid", 3: "suspect", 4: "invalid", 9: "missing"}
RANK = {"valid": 0, "missing": 1, "suspect": 2, "invalid": 3}
TEMP_HARD, TEMP_SOFT = (-2.5, 40.0), (-2.0, 36.0)
SAL_HARD, SAL_SOFT = (2.0, 42.0), (30.0, 41.0)
PRES_MAX = 6500.0

def worst(*s):
    return max(s, key=lambda x: RANK[x])

def isnum(v):
    return v is not None and not (isinstance(v, float) and math.isnan(v))

def pressure_to_depth(p, lat):
    """Saunders (1981) pressure(dbar) -> depth(m). Approximation; Argo does not provide depth directly."""
    x = math.sin(math.radians(lat)) ** 2
    g = 9.780318 * (1 + (5.2788e-3 + 2.36e-5 * x) * x) + 1.092e-6 * p
    num = (((-1.82e-15 * p + 2.279e-10) * p - 2.2512e-5) * p + 9.72659) * p
    return num / g

def qc_value(value, flag, hard, soft, name):
    if not isnum(value):
        return "missing", f"{name} missing"
    if value < hard[0] or value > hard[1]:
        return "invalid", f"{name} {value} outside physical range {hard[0]}..{hard[1]}"
    status, reasons = "valid", []
    if value < soft[0] or value > soft[1]:
        status = "suspect"; reasons.append(f"{name} {value} outside typical range {soft[0]}..{soft[1]}")
    if flag is not None:
        fs = ARGO_FLAG.get(int(flag), "suspect")
        if fs != "valid":
            status = worst(status, fs); reasons.append(f"Argo QC flag {flag}")
    return status, "; ".join(reasons)

def qc_level(lv, lat):
    p = lv.get("pressure")
    if not isnum(p) or p < 0 or p > PRES_MAX:
        return {"temp_status": "invalid", "sal_status": "invalid", "depth": None, "reason": f"invalid pressure {p}"}
    ps = ARGO_FLAG.get(lv.get("pressure_qc"), "suspect") if lv.get("pressure_qc") is not None else "valid"
    ts, tr = qc_value(lv.get("temperature"), lv.get("temperature_qc"), TEMP_HARD, TEMP_SOFT, "temperature")
    ss, sr = qc_value(lv.get("salinity"), lv.get("salinity_qc"), SAL_HARD, SAL_SOFT, "salinity")
    if ps in ("invalid", "suspect"):
        ts, ss = worst(ts, ps), worst(ss, ps)
    depth = pressure_to_depth(p, lat if isnum(lat) and -90 <= lat <= 90 else 0.0)
    return {"temp_status": ts, "sal_status": ss, "depth": depth, "reason": "; ".join(x for x in (tr, sr) if x)}

def qc_profile_header(p):
    lat, lon = p.get("lat"), p.get("lon")
    if not (isnum(lat) and isnum(lon)) or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return "invalid", f"invalid coordinates ({lat}, {lon})"
    try:
        datetime.fromisoformat(str(p.get("time")).replace("Z", "+00:00"))
    except Exception:
        return "invalid", f"invalid timestamp {p.get('time')}"
    if not p.get("levels"):
        return "invalid", "profile has no measurement levels"
    return "valid", ""

def profile_status_from_levels(header_status, header_reason, level_results):
    if header_status == "invalid":
        return header_status, header_reason
    n = len(level_results)
    bad = sum(1 for r in level_results if r["temp_status"] != "valid")
    if n and bad / n > 0.2:
        return "suspect", f"{bad}/{n} levels have non-valid temperature"
    return "valid", ""
