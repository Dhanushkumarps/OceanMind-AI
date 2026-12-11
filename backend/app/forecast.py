"""Regional monthly-mean forecasting with chronological walk-forward validation. Returns 'unavailable' when data cannot support it."""
import numpy as np, pandas as pd
from sklearn.ensemble import RandomForestRegressor
from .analytics import profile_bins, COLS

MIN_MONTHS, MIN_PER_MONTH = 30, 5

def _feat(t):
    t = np.asarray(t, float)
    return np.column_stack([np.ones_like(t), t - t.mean(), np.sin(2 * np.pi * t / 12), np.cos(2 * np.pi * t / 12)])

class Persistence:
    name = "persistence"
    def fit(self, t, y): self.last = y[-1]; return self
    def predict(self, T): return np.full(len(T), self.last)

class Climatology:
    name = "monthly_climatology"
    def fit(self, t, y):
        self.m = {}
        for mo in range(12):
            v = y[(np.asarray(t) % 12) == mo]
            self.m[mo] = v.mean() if len(v) else y.mean()
        return self
    def predict(self, T): return np.array([self.m[int(x) % 12] for x in T])

class LinearSeasonal:
    name = "linear_trend_plus_seasonal"
    def fit(self, t, y):
        self.mu = float(np.mean(t)); X = _feat(t)
        self.w = np.linalg.lstsq(X, y, rcond=None)[0]; return self
    def predict(self, T):
        T = np.asarray(T, float); X = np.column_stack([np.ones_like(T), T - self.mu, np.sin(2 * np.pi * T / 12), np.cos(2 * np.pi * T / 12)])
        return X @ self.w

class RandomForest:
    """Tree ensemble on trend + annual harmonics. Cannot extrapolate beyond the training range (documented limitation)."""
    name = "random_forest_seasonal"
    def _x(self, T):
        T = np.asarray(T, float); return np.column_stack([T - self.mu, np.sin(2 * np.pi * T / 12), np.cos(2 * np.pi * T / 12)])
    def fit(self, t, y):
        self.mu = float(np.mean(t)); self.m = RandomForestRegressor(n_estimators=150, min_samples_leaf=2, random_state=0).fit(self._x(t), y); return self
    def predict(self, T): return self.m.predict(self._x(T))

MODELS = [Persistence, Climatology, LinearSeasonal, RandomForest]

def _walk(M, t, y, h, idx):
    errs = []
    for i in idx:
        mask = t <= t[i] - h
        if mask.sum() < 12: continue
        errs.append(M().fit(t[mask], y[mask]).predict([t[i]])[0] - y[i])
    e = np.array(errs)
    return (float(np.mean(np.abs(e))), float(np.sqrt(np.mean(e ** 2))), len(e)) if len(e) else (None, None, 0)

def _label(t): return f"{int(t) // 12}-{int(t) % 12 + 1:02d}"

def forecast(conn, parameter="temperature", depth_bin="0-50 m", horizon=3, bbox=None):
    df = profile_bins(conn, parameter, bbox)
    df = df[df.bin == depth_bin]
    if df.empty: return {"available": False, "reason": "No valid observations for this region/depth."}
    df = df.assign(t=df.time.dt.year * 12 + df.time.dt.month - 1)
    g = df.groupby("t")["value"].agg(["mean", "count"]).reset_index()
    g = g[g["count"] >= MIN_PER_MONTH]
    if len(g) < MIN_MONTHS:
        return {"available": False, "reason": f"Only {len(g)} usable months (need >= {MIN_MONTHS}, each with >= {MIN_PER_MONTH} profiles). A trustworthy forecast is not possible."}
    t, y = g.t.values.astype(float), g["mean"].values
    n = len(t); val_idx, test_idx = list(range(n - 12, n - 6)), list(range(n - 6, n))
    table = []
    for M in MODELS:
        vm, vr, _ = _walk(M, t, y, horizon, val_idx); tm, tr, tn = _walk(M, t, y, horizon, test_idx)
        table.append({"model": M.name, "val_mae": vm, "val_rmse": vr, "test_mae": tm, "test_rmse": tr, "test_n": tn})
    ok = [r for r in table if r["val_rmse"] is not None and r["test_rmse"] is not None]
    if not ok: return {"available": False, "reason": "Insufficient history for walk-forward validation."}
    best = min(ok, key=lambda r: r["val_rmse"])      # selected on validation window only
    persist = next(r for r in table if r["model"] == "persistence")
    skill = None if not persist["test_rmse"] else 1 - best["test_rmse"] / persist["test_rmse"]
    Mbest = next(M for M in MODELS if M.name == best["model"])().fit(t, y)
    future = [t[-1] + k for k in range(1, horizon + 1)]; pred = Mbest.predict(future); half = 1.645 * best["test_rmse"]
    unit = COLS[parameter][2]
    return {"available": True, "parameter": parameter, "depth_bin": depth_bin, "unit": unit, "horizon_months": horizon,
            "input_period": f"{_label(t[0])} to {_label(t[-1])}", "n_months": n, "selected_model": best["model"],
            "history": [{"month": _label(a), "value": float(b), "n": int(c)} for a, b, c in zip(t, y, g["count"])],
            "forecast": [{"month": _label(a), "value": float(b), "lower": float(b - half), "upper": float(b + half)} for a, b in zip(future, pred)],
            "metrics": table, "skill_vs_persistence": skill,
            "uncertainty_note": "Interval = +/-1.645 x test-window RMSE (approx. 90%, assumes roughly normal, stationary errors). Not a calibrated probabilistic forecast.",
            "limitations": ["Monthly regional mean of irregular, sparse float samples; sampling changes can look like signal.",
                            "Validation uses the last 12 months only (6 validation + 6 test, walk-forward, no random split).",
                            "Random forest cannot extrapolate a trend outside the training range.",
                            "Short-term statistical projection; not a climate prediction."]}
