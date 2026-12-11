"""SYNTHETIC development dataset (Arabian Sea). NOT real observations. Source is labelled 'SYNTHETIC_SAMPLE'.

Contains: a seasonal baseline, an injected sub-surface warm event in the final weeks (to exercise the detector),
and deliberate data-quality problems (bad flags, impossible values, invalid coordinates, a duplicate, missing salinity).
"""
import math
import numpy as np
from datetime import datetime, timedelta, timezone

PRESSURES = [5, 10, 20, 30, 40, 50, 60, 75, 100, 125, 150, 175, 200, 250, 300, 400, 500, 600, 700, 800, 900, 1000]
EVENT_BOX = (15.0, 22.0, 60.0, 68.0)   # lat_min, lat_max, lon_min, lon_max
EVENT_START = datetime(2024, 11, 10, tzinfo=timezone.utc)
SAL_BOX = (8.5, 14.0, 70.0, 75.0)      # injected surface freshening (salinity event)
SAL_START = datetime(2024, 11, 15, tzinfo=timezone.utc)
TRUTH = {"temperature": (EVENT_BOX, EVENT_START), "salinity": (SAL_BOX, SAL_START)}

def in_event(parameter, lat, lon, t):
    """Ground truth for the SYNTHETIC dataset only: was this profile inside the injected event?"""
    (a, b, c, d), start = TRUTH[parameter]
    return bool(a <= lat <= b and c <= lon <= d and t >= start)

def _temp(z, doy, lat):
    tsurf = 27.8 + 1.8 * math.cos(2 * math.pi * (doy - 125) / 365) - 0.12 * (lat - 16)
    mld = 45 + 20 * math.cos(2 * math.pi * (doy - 200) / 365)
    f = lambda zz: 0.5 * (1 - math.tanh((zz - mld) / 60))
    tdeep = lambda zz: 5 + 6 * math.exp(-zz / 450)
    return tdeep(z) + (tsurf - tdeep(0)) * f(z) / f(0)

def _sal(z):
    return 35.6 + 0.9 * math.exp(-((z - 120) / 90) ** 2) - 0.2 * math.exp(-z / 800)

in_event_fn = in_event

def generate(seed=42, start=datetime(2022, 1, 1, tzinfo=timezone.utc), end=datetime(2024, 12, 31, tzinfo=timezone.utc)):
    rng = np.random.default_rng(seed)
    profiles, n_floats = [], 14
    for i in range(n_floats):
        cluster, scluster = i < 6, 6 <= i < 10
        lat = rng.uniform(EVENT_BOX[0] + 1, EVENT_BOX[1] - 1) if cluster else rng.uniform(SAL_BOX[0] + .5, SAL_BOX[1] - .5) if scluster else rng.uniform(8, 24)
        lon = rng.uniform(EVENT_BOX[2] + 1, EVENT_BOX[3] - 1) if cluster else rng.uniform(SAL_BOX[2] + .5, SAL_BOX[3] - .5) if scluster else rng.uniform(55, 75)
        wmo = f"SYN-{i+1:04d}"
        t, cycle = start + timedelta(days=int(rng.integers(0, 10))), 0
        while t <= end:
            cycle += 1
            lat = float(np.clip(lat + rng.normal(0, 0.12 if (cluster or scluster) else 0.3), 8, 24))
            lon = float(np.clip(lon + rng.normal(0, 0.12 if (cluster or scluster) else 0.3), 55, 75))
            if cluster:
                lat = float(np.clip(lat, EVENT_BOX[0] + .3, EVENT_BOX[1] - .3)); lon = float(np.clip(lon, EVENT_BOX[2] + .3, EVENT_BOX[3] - .3))
            if scluster:
                lat = float(np.clip(lat, SAL_BOX[0] + .3, SAL_BOX[1] - .3)); lon = float(np.clip(lon, SAL_BOX[2] + .3, SAL_BOX[3] - .3))
            doy = t.timetuple().tm_yday
            in_event = in_event_fn('temperature', lat, lon, t)
            in_sal = in_event_fn('salinity', lat, lon, t)
            offset = rng.normal(0, 0.15)
            levels = []
            for p in PRESSURES:
                temp = _temp(p, doy, lat) + offset + rng.normal(0, 0.08)
                if in_event:
                    temp += 3.5 * math.exp(-((p - 90) / 60) ** 2)
                sal = _sal(p) + rng.normal(0, 0.03) - (0.9 * math.exp(-p / 70) if in_sal else 0.0)
                levels.append({"pressure": float(p), "temperature": round(temp, 3),
                               "salinity": round(sal, 3),
                               "pressure_qc": 1, "temperature_qc": 1, "salinity_qc": 1})
            profiles.append({"external_id": f"{wmo}_{cycle:03d}", "wmo": wmo, "cycle": cycle,
                             "time": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "lat": round(lat, 3), "lon": round(lon, 3), "levels": levels})
            t += timedelta(days=10 + int(rng.integers(-1, 2)))
    # deliberate data-quality problems
    for k in rng.choice(len(profiles), 12, replace=False):
        lv = profiles[k]["levels"][int(rng.integers(8, 20))]
        lv["temperature"], lv["temperature_qc"] = 99.9, 4          # flagged bad by instrument QC
    for k in rng.choice(len(profiles), 6, replace=False):
        lv = profiles[k]["levels"][int(rng.integers(0, 10))]
        lv["salinity"], lv["salinity_qc"] = lv["salinity"] + 2.5, 3  # probably-bad salinity
    profiles[50]["levels"][15]["temperature"] = 61.0                 # impossible, flag claims good
    for lv in profiles[70]["levels"]: lv["salinity"] = None          # missing salinity
    profiles[90]["lat"] = 95.0                                       # invalid coordinate
    dup = dict(profiles[120]); dup["external_id"] = profiles[120]["external_id"] + "_dup"; profiles.append(dup)  # duplicate
    return profiles
