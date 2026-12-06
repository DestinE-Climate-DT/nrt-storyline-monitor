"""The observed reference: ERA5 percentiles and means per grid cell and calendar day over the reference years,
built in latitude bands that resume, with the Koppen-Geiger and monsoon maps beside it.
"""
import hashlib
import json
from pathlib import Path

import numpy as np
import xarray as xr

from storyline_monitor.detect import dry_run
from storyline_monitor.io import Work, tidy
from storyline_monitor.regions import KOPPEN, RegionMap, layer_maps, pname, values


def spec(defs) -> str:
    """The settings a reference is built from, as JSON: a reference serves a profile only when they match."""
    pct = {f"{k}.{key}": sorted(values(defs, k, key)) for k, key in (
        ("heat", "trigger_pct"), ("heat", "magnitude_pct"), ("cold", "trigger_pct"), ("cold", "magnitude_pct"),
        ("dry", "trigger_pct"), ("drought", "pct"), ("rain", "wet_pct"))}
    s = {k: v for k, v in defs["reference"].items() if k != "band_cells"} | pct | {
        "grid": defs["grid"], "dry.wet_day_mm": defs["dry"]["wet_day_mm"], "rain.wet_day_mm": defs["rain"]["wet_day_mm"],
        "monsoon": defs.get("layers", {}).get("monsoon", {})}
    return json.dumps(s, sort_keys=True)


def load(work: Work, defs: dict) -> xr.Dataset:
    """The profile's reference, refused when it was built from other settings."""
    p = work.thresholds(defs["name"])
    th = xr.open_dataset(p)
    if th.attrs.get("spec") != spec(defs):
        raise ValueError(f"{p} was built from other settings than profile {defs['name']}; build it again")
    return th


def _pct(a, q):
    """Percentile over axis 0; NaN-free columns take the fast path, which gives the same values."""
    bad = np.isnan(a).any(0)
    if not bad.any():
        return np.percentile(a, q, axis=0)
    out = np.percentile(np.where(bad, 0, a), q, axis=0)
    out[bad] = np.nanpercentile(a[:, bad], q, axis=0)
    return out


def windowed(x, half, fn):
    """fn over (years x days-in-window) for each day, the window wrapping at the year's end; x is (year, day, lat,
    lon)."""
    n = x.shape[1]
    idx = lambda d: np.arange(d - half, d + half + 1) % n
    return np.stack([fn(x[:, idx(d)].reshape(-1, *x.shape[2:])) for d in range(n)]).astype("float32")


def _stack(ds, v, years, rows, x=None):
    """(year, 365, lat-band, lon) of one variable (or of x, on ds's days), Feb 29 dropped."""
    yr = ds.time.dt.year.values
    keep = ~((ds.time.dt.month.values == 2) & (ds.time.dt.day.values == 29))
    x = ds[v].isel(lat=rows).values if x is None else x
    return np.stack([x[(yr == y) & keep][:365] for y in years])


def band(ds, defs, rows, years):
    r = defs["reference"]
    hp, hm = r["half_window_pct"], r["half_window_mean"]
    mean = lambda a: np.nanmean(a, axis=0)
    out = {}
    qs = sorted(set().union(*(values(defs, k, key) for k in ("heat", "cold") for key in ("trigger_pct", "magnitude_pct"))))
    for v in ("tasmax", "tasmin"):                       # both temperatures at every percentile: `both` needs them
        x = _stack(ds, v, years, rows)
        for q in qs:
            out[pname(v, q)] = windowed(x, hp, lambda a, q=q: _pct(a, q))
        out[f"{v}_mean"] = windowed(x, hm, mean)
        del x
    for v in ("pr", "zg500"):
        out[f"{v}_mean"] = windowed(_stack(ds, v, years, rows), hm, mean)
    sm = _stack(ds, "mrsorz", years, rows)
    out["mrsorz_mean"] = windowed(sm, hm, mean)
    for q in sorted(values(defs, "drought", "pct")):
        out[pname("mrsorz", q)] = windowed(sm, hm, lambda a, q=q: _pct(a, q))
    del sm
    dy = defs["dry"]
    run = dry_run(ds.pr.isel(lat=rows).values, dy["wet_day_mm"])            # runs carry across year ends
    runs = _stack(ds, "pr", years, rows, run).astype("float32")
    for q in sorted(values(defs, "dry", "trigger_pct")):
        out[pname("dryspell", q)] = windowed(runs, hp, lambda a, q=q: _pct(a, q))
    del run, runs
    ht = defs["rain"]
    pr = _stack(ds, "pr", years, rows)
    pr = pr.reshape(-1, *pr.shape[2:])
    pr = np.where(pr >= ht["wet_day_mm"], pr, np.nan)
    wet = {pname("pr_wet", q): np.stack([np.nanpercentile(pr[:, j], q, axis=0) for j in range(pr.shape[1])]).astype("float32")
           for q in sorted(values(defs, "rain", "wet_pct"))}
    return out, wet


def build(work: Work, defs: dict, band_rows: int | None = None, log=print) -> Path:
    r = defs["reference"]
    years = list(range(r["years"][0], r["years"][1] + 1))
    files = [work.era5_clim(y) for y in years]
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise FileNotFoundError(f"reference years missing: {missing[:3]}")
    ds = tidy(xr.open_mfdataset(files, combine="nested", concat_dim="time", data_vars="all"))
    out_path = work.thresholds(defs["name"])
    sp = spec(defs)
    parts = out_path.parent / f"{out_path.stem}.bands-{hashlib.sha1(sp.encode()).hexdigest()[:8]}"   # never mixes settings
    parts.mkdir(parents=True, exist_ok=True)
    nlat = ds.sizes["lat"]
    band_rows = band_rows or max(1, r.get("band_cells", 43200) // ds.sizes["lon"])
    for b0 in range(0, nlat, band_rows):
        p = parts / f"{b0:05d}.nc"
        if p.exists():
            continue
        rows = slice(b0, min(nlat, b0 + band_rows))
        out, wet = band(ds, defs, rows, years)
        xr.Dataset({k: (("doy", "lat", "lon"), v) for k, v in out.items()}
                   | {k: (("lat", "lon"), v) for k, v in wet.items()},
                   coords={"doy": np.arange(1, 366), "lat": ds.lat.values[rows], "lon": ds.lon.values}
                   ).to_netcdf(p.with_suffix(".part"))
        p.with_suffix(".part").rename(p)
        log(f"reference band {b0}-{rows.stop} of {nlat}")
    full = xr.concat([xr.open_dataset(p) for p in sorted(parts.glob("*.nc"))], "lat")
    for k, v in layer_maps(full, defs).items():
        full[k] = (("lat", "lon"), v)
    full["koppen"].attrs["classes"] = " ".join(KOPPEN)
    full.attrs = {"reference": f"ERA5 {years[0]}-{years[-1]}, year-round", "definitions": defs["name"],
                  "version": defs["version"], "spec": sp}
    full.to_netcdf(out_path.with_suffix(".part"), encoding={k: {"zlib": True, "complevel": 3} for k in full.data_vars})
    out_path.with_suffix(".part").rename(out_path)
    return out_path


def regional_summary(th: xr.Dataset, defs: dict, layers=None):
    """Per region of each layer and per month: area-weighted median and 10-90 % range across the region's land
    cells of every reference field, for comparing the per-cell thresholds with regional definitions."""
    import pandas as pd

    from storyline_monitor.detect import land_mask
    from storyline_monitor.regions import _doy_month

    lat, lon = th.lat.values, th.lon.values
    land = land_mask(lat, lon, defs["land"]["min_lat"])
    w = np.cos(np.radians(lat))[:, None] * np.ones((1, lon.size))
    rm = RegionMap(lat, lon, th, defs)
    month = _doy_month()
    daily = [v for v in th.data_vars if "doy" in th[v].dims]
    static = [v for v in th.data_vars if th[v].dims == ("lat", "lon") and v not in ("koppen", "monsoon")]
    monthly = {v: np.stack([th[v].values[month == m].mean(0) for m in range(1, 13)]) for v in daily}
    rows = []
    for layer in layers or defs.get("layers", {}).get("summary", ["ar6", "koppen", "monsoon"]):
        for name, cells in _regions_of(rm, layer):
            sel = cells & land
            if sel.sum() < 3:
                continue
            ws = w[sel]
            for v in daily:
                for m in range(1, 13):
                    rows.append((layer, name, m, v, int(sel.sum()), *_wq(monthly[v][m - 1][sel], ws)))
            for v in static:
                rows.append((layer, name, 0, v, int(sel.sum()), *_wq(th[v].values[sel], ws)))
    return pd.DataFrame(rows, columns=["layer", "region", "month", "field", "cells", "p10", "median", "p90"])


def _regions_of(rm, layer):
    if layer == "koppen":
        return [(k, rm.cells(f"koppen:{k}")) for k in KOPPEN]
    if layer == "monsoon":
        return [("domain", rm.cells("monsoon:domain"))]
    regions, masks = rm._set(layer)
    return [(r.abbrev, masks[r.number]) for r in regions if r.number in masks]


def _wq(x, w, qs=(0.1, 0.5, 0.9)):
    """Weighted quantiles, NaN dropped."""
    ok = np.isfinite(x)
    x, w = x[ok], w[ok]
    if x.size == 0:
        return (np.nan,) * len(qs)
    o = np.argsort(x)
    c = np.cumsum(w[o]) / w.sum()
    return tuple(round(float(x[o][min(np.searchsorted(c, q), x.size - 1)]), 3) for q in qs)
