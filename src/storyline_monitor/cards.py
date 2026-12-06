"""Each event in ERA5, in the present-day storylines, and as it would be in the counterfactual and +2 K climates.

The other climates take the observed event plus the day-matched storyline difference from the present day
(ERA5 + X_c - X_hist; for precipitation ERA5 x X_c / X_hist over the footprint), evaluated against the same
reference. Spread: every member pair. Also the event's daily track and its daily maps, cropped around it.
"""
import itertools

import numpy as np
import xarray as xr
from scipy import ndimage

from storyline_monitor.config import CLIMATES as CLIM
from storyline_monitor.detect import dry_run
from storyline_monitor.grid import cell_area
from storyline_monitor.regions import pname

KEY = {"heat": "tasmax", "cold": "tasmin", "drought": "mrsorz", "rain": "pr", "dry": "pr", "cyclone": "pslmin"}
CARD_VARS = ["tasmax", "tasmin", "tas", "pr", "mrsorz", "pslmin", "sfcWindmax", "zg500"]


def fmean(x, mask, w):
    """Area-weighted mean over the True cells of mask; x may carry a leading member axis."""
    ww = np.where(mask, w, 0.0)
    return np.nansum(x * ww, axis=(-3, -2, -1)) / ww.sum()


def _anomaly_metrics(add, kind, defs, o, X, th, RT, w, pairs):
    """Heat, cold and drought: anomalies, storyline deltas, and how the event's own measure changes."""
    v = KEY[kind]
    ref = th[f"{v}_mean"].values
    add("era5", "obs", "anomaly", fmean(o - ref, RT, w))
    for c in CLIM:
        for m in range(X[c].shape[0]):
            add(c, m + 1, "anomaly", fmean(X[c][m] - ref, RT, w))
    for c in ("cont", "p2k"):
        add(c, "ens", "delta", fmean(X[c].mean(0) - X["hist"].mean(0), RT, w))
        for m1, m2 in pairs:
            add(c, f"{m1 + 1}-{m2 + 1}", "delta", fmean(X[c][m1] - X["hist"][m2], RT, w))
    area = np.where(RT, w, 0).sum()
    if kind == "drought":
        lim = th[pname("mrsorz", defs["drought"]["pct"])].values
        frac = lambda x: np.nansum(np.where(RT, w * (x < lim), 0)) / area
        add("era5", "obs", "exceed_frac", frac(o))
        for c in ("cont", "p2k"):
            add(c, "ens", "exceed_frac", frac(o + X[c].mean(0) - X["hist"].mean(0)))
        return
    q = defs[kind]["magnitude_pct"]
    lim = th[pname(v, q)].values
    sign = 1 if kind == "heat" else -1                              # heat: above the limit; cold: below it
    mag = lambda x: np.nansum(np.where(RT, w * np.clip(sign * (x - lim), 0, None), 0))
    frac = lambda x: np.nansum(np.where(RT, w * (sign * (x - lim) > 0), 0)) / area
    m0 = mag(o)
    add("era5", "obs", "magnitude_ratio", 1.0)
    add("era5", "obs", "exceed_frac", frac(o))
    add("hist", "raw", "exceed_frac", frac(X["hist"].mean(0)))
    for c in ("cont", "p2k"):
        d = X[c].mean(0) - X["hist"].mean(0)
        add(c, "ens", "magnitude_ratio", mag(o + d) / m0)
        add(c, "ens", "exceed_frac", frac(o + d))
        for m1, m2 in pairs:
            add(c, f"{m1 + 1}-{m2 + 1}", "magnitude_ratio", mag(o + X[c][m1] - X["hist"][m2]) / m0)


def metrics(cat, footprint, obs, th, runs, defs):
    """cat rows with columns event, kind; footprint(i, row) -> bool (time, lat, lon) on obs's days.
    Returns (metrics rows, series rows, event-period maps)."""
    lat = obs.lat.values
    w = np.cos(np.radians(lat))[None, :, None] * np.ones((1, 1, obs.lon.size))
    nmem = runs["hist"].sizes["member"]
    pairs = list(itertools.product(range(nmem), range(nmem)))
    rows, series, maps = [], [], {}
    for i, r in cat.iterrows():
        F = footprint(i, r)
        R = F.any(0)
        days = F.any((1, 2))
        T = np.zeros_like(F)
        T[days] = True
        RT = T & R[None]

        def add(clim, member, metric, value):
            rows.append(dict(event=r.event, kind=r.kind, climate=clim, member=member, metric=metric, value=float(value)))

        if r.kind in ("heat", "cold", "drought"):
            v = KEY[r.kind]
            _anomaly_metrics(add, r.kind, defs, obs[v].values, {c: runs[c][v].values for c in CLIM}, th, RT, w, pairs)
        elif r.kind == "dry":
            dry = lambda x: (x < defs["dry"]["wet_day_mm"]).astype("float32")
            o = dry(obs.pr.values)
            X = {c: dry(runs[c].pr.values) for c in CLIM}
            add("era5", "obs", "dry_frac", fmean(o, RT, w))
            for c in CLIM:
                for m in range(nmem):
                    add(c, m + 1, "dry_frac", fmean(X[c][m], RT, w))
            for c in ("cont", "p2k"):
                add(c, "ens", "delta", fmean(X[c].mean(0) - X["hist"].mean(0), RT, w))
                for m1, m2 in pairs:
                    add(c, f"{m1 + 1}-{m2 + 1}", "delta", fmean(X[c][m1] - X["hist"][m2], RT, w))
        elif r.kind == "rain":
            o = obs.pr.values
            X = {c: runs[c].pr.values for c in CLIM}
            tas = {c: runs[c].tas.values for c in CLIM}
            add("era5", "obs", "mean_pr", fmean(o, F, w))                # mm/day over the event's cell-days
            for c in CLIM:
                for m in range(nmem):
                    add(c, m + 1, "mean_pr", fmean(X[c][m], F, w))
            for c in ("cont", "p2k"):
                add(c, "ens", "ratio", fmean(X[c].mean(0), F, w) / fmean(X["hist"].mean(0), F, w))
                add(c, "ens", "dtas", fmean(tas[c].mean(0) - tas["hist"].mean(0), F, w))
                for m1, m2 in pairs:
                    add(c, f"{m1 + 1}-{m2 + 1}", "ratio", fmean(X[c][m1], F, w) / fmean(X["hist"][m2], F, w))
                    add(c, f"{m1 + 1}-{m2 + 1}", "dtas", fmean(tas[c][m1] - tas["hist"][m2], F, w))
        else:                                                                # cyclone: search a widened area
            dd = ndimage.binary_dilation(days, iterations=1)
            near = ndimage.binary_dilation(R, iterations=5)
            sel = dd[:, None, None] & near[None]
            wn = np.where(near, w[0], 0.0)
            for name, src in [("era5", {"obs": obs})] + [(c, {m + 1: runs[c].isel(member=m) for m in range(nmem)})
                                                         for c in CLIM]:
                for m, ds in src.items():
                    add(name, m, "pslmin", np.nanmin(np.where(sel, ds.pslmin.values, np.nan)))
                    add(name, m, "windmax", np.nanmax(np.where(sel, ds.sfcWindmax.values, np.nan)))
                    daily = np.nansum(ds.pr.values[dd] * wn, axis=(-2, -1)) / wn.sum()      # area mean, mm/day
                    add(name, m, "rain_total", daily.sum())                                   # mm over the days

        # daily series over the event region, event period +- 10 days
        v = KEY[r.kind]
        idx = np.flatnonzero(days)
        win = slice(max(0, idx[0] - 10), min(obs.time.size, idx[-1] + 11))
        Rm = np.broadcast_to(R, w.shape[1:])
        reg = lambda x: (np.nanmin(np.where(Rm, x, np.nan), axis=(-2, -1)) if v == "pslmin"
                         else np.nansum(x * np.where(Rm, w[0], 0), axis=(-2, -1)) / np.where(Rm, w[0], 0).sum())
        t = obs.time.values[win]
        series += [dict(event=r.event, time=tt, climate="era5", member="obs", value=float(x))
                   for tt, x in zip(t, reg(obs[v].values[win]))]
        for c in CLIM:
            val = reg(runs[c][v].values[:, win])
            series += [dict(event=r.event, time=tt, climate=c, member=m + 1, value=float(val[m, k]))
                       for m in range(nmem) for k, tt in enumerate(t)]

        # event-period mean maps
        mv = "pr" if r.kind == "cyclone" else v
        ref = th[f"{mv}_mean"].values if f"{mv}_mean" in th else 0
        tm = lambda x: np.nanmean(np.where(T, x, np.nan), axis=-3)
        maps[f"{r.event}_era5_anom"] = tm(obs[mv].values - ref)
        maps[f"{r.event}_hist_anom"] = tm(runs["hist"][mv].values.mean(0) - ref)
        for c in ("cont", "p2k"):
            dm = runs[c][mv].values - runs["hist"][mv].values.mean(0)[None]
            maps[f"{r.event}_d_{c}"] = tm(runs[c][mv].values.mean(0) - runs["hist"][mv].values.mean(0))
            maps[f"{r.event}_agree_{c}"] = (np.sign(tm(dm)) == np.sign(maps[f"{r.event}_d_{c}"])[None]).sum(0)
        for c, ds in [("era5", obs)] + [(c, runs[c].mean("member")) for c in CLIM]:
            maps[f"{r.event}_z500_{c}"] = tm(ds.zg500.values)
        maps[f"{r.event}_region"] = R.astype("int8")
    return rows, series, maps


def track(event, kind, F, obs, th, wet_mm):
    """One row per event day: footprint area, area-weighted center, and the peak value and where it is.
    wet_mm: the wet-day amount of dry spells."""
    lat, lon = obs.lat.values, obs.lon.values
    area = cell_area(lat, lon)
    v = KEY[kind]
    if kind == "dry":
        x = dry_run(obs.pr.values, wet_mm).astype("float32")
    else:
        x = obs[v].values - (th[f"{v}_mean"].values if kind in ("heat", "cold", "drought") else 0)
    pick = np.nanargmin if kind in ("cold", "drought", "cyclone") else np.nanargmax
    rows = []
    for k in np.flatnonzero(F.any((1, 2))):
        m = F[k]
        a = np.where(m, area, 0.0)
        j = pick(np.where(m, x[k], np.nan))
        jy, jx = divmod(int(j), lon.size)
        clon = np.degrees(np.angle((a.sum(0) * np.exp(1j * np.radians(lon))).sum())) % 360
        rows.append(dict(event=event, time=str(obs.time.values[k])[:10], area_km2=float(a.sum()),
                         lat=float((a.sum(1) * lat).sum() / a.sum()), lon=float(clon),
                         peak_lat=float(lat[jy]), peak_lon=float(lon[jx]), peak_value=float(x[k, jy, jx])))
    return rows


def crop_index(R, lat, lon, margin_deg=15):
    """Rows, columns and unwrapped longitudes of a box around the cells of R, plus a margin."""
    res = float(abs(lat[1] - lat[0]))
    margin, nlon = round(margin_deg / res), lon.size
    rows, cols = np.flatnonzero(R.any(1)), np.flatnonzero(R.any(0))
    c0 = int(round(np.angle(np.exp(1j * np.radians(cols * res)).sum(), deg=True) % 360 / res)) % nlon
    off = (cols - c0 + nlon // 2) % nlon - nlon // 2
    lo = np.arange(off.min() - margin, off.max() + margin + 1)
    la = np.arange(max(rows.min() - margin, 0), min(rows.max() + margin, lat.size - 1) + 1)
    return la, (c0 + lo) % nlon, lon[c0] + lo * res


def crop(maps, lat, lon, events, margin_deg=15):
    """Each event's maps over its footprint plus a margin, on its own axes; longitudes unwrapped around it."""
    data, coords = {}, {}
    for ev in events:
        la, ci, ulon = crop_index(maps[f"{ev}_region"] > 0, lat, lon, margin_deg)
        for k in [k for k in maps if k.startswith(ev + "_")]:
            data[k] = ((f"lat_{ev}", f"lon_{ev}"), np.asarray(maps[k], "float32")[np.ix_(la, ci)])
        coords[f"lat_{ev}"], coords[f"lon_{ev}"] = lat[la], ulon
    return xr.Dataset(data, coords=coords)


def daily(event, kind, F, obs, runs, th, wet_mm, margin_deg=15):
    """The event's days, cropped around it: ERA5 and the climates' ensemble means of its key variable (as an
    anomaly where the kind has one), and the footprint, for maps and animations."""
    v = KEY[kind]
    days = F.any((1, 2))
    la, ci, ulon = crop_index(F.any(0), obs.lat.values, obs.lon.values, margin_deg)
    ref = th[f"{v}_mean"].values if kind in ("heat", "cold", "drought") else 0
    cut = lambda x: np.asarray(x, "float32")[days][:, la][:, :, ci]
    if kind == "dry":                                                    # the run of dry days, in days
        field = lambda x: dry_run(x, wet_mm)
        v, ref = "dry_run", 0
        data = {"era5": cut(field(obs.pr.values))}
        for c in CLIM:
            data[c] = cut(np.mean([field(x) for x in runs[c].pr.values], axis=0))
    else:
        data = {"era5": cut(obs[v].values - ref)}
        for c in CLIM:
            data[c] = cut(runs[c][v].values.mean(0) - ref)
    data["footprint"] = cut(F).astype("int8")
    return xr.Dataset({k: (("time", "lat", "lon"), x) for k, x in data.items()},
                      coords={"time": obs.time.values[days], "lat": obs.lat.values[la], "lon": ulon},
                      attrs={"event": event, "kind": kind, "variable": v,
                             "anomaly": int(kind in ("heat", "cold", "drought"))})


def maps_encoding(maps):
    return {k: ({"zlib": True, "complevel": 9, "dtype": "int8", "_FillValue": -1}
                if k.endswith(("_agree_cont", "_agree_p2k", "_region"))
                else {"zlib": True, "complevel": 9, "least_significant_digit": 0 if "_z500_" in k else 2})
            for k in maps}
