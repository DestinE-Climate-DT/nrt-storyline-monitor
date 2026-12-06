"""Detection of events in ERA5 against the per-cell reference, and the lists drawn from them.

Each kind flags cells, joins them in space and time and summarizes each event; definitions: docs/definitions.md.
"""
import numpy as np
import pandas as pd
from scipy import ndimage

from storyline_monitor.grid import cell_area
from storyline_monitor.regions import RegionMap, threshold

KINDS = ("heat", "cold", "rain", "dry", "drought", "cyclone")
CODE = {"heat": "H", "cold": "F", "rain": "R", "dry": "S", "drought": "D", "cyclone": "C"}
COLUMNS = ["kind", "label", "start", "end", "peak", "days", "area_max_km2", "magnitude", "lat", "lon", "regions",
           "rules", "peak_value", "mean_value"]


def label3d(mask):
    """Connected components in (time, lat, lon), joined across the dateline."""
    lab, n = ndimage.label(mask, structure=ndimage.generate_binary_structure(3, 1))
    a, b = lab[..., 0], lab[..., -1]                               # join labels that meet at lon 0/360
    pairs = {(int(x), int(y)) for x, y in zip(a[(a > 0) & (b > 0)], b[(a > 0) & (b > 0)]) if x != y}
    parent = np.arange(n + 1)

    def find(i):
        while parent[i] != i:
            i = parent[i]
        return i
    for x, y in pairs:
        parent[find(x)] = find(y)
    roots = np.array([find(i) for i in range(n + 1)], dtype=lab.dtype)
    return roots[lab]


def land_mask(lat, lon, min_lat):
    import regionmask

    land = ~np.isnan(regionmask.defined_regions.natural_earth_v5_0_0.land_110.mask(lon, lat).values)
    return land & (lat > min_lat)[:, None]


def summarise(kind, lab, weight, area, ds, extra, regions):
    rows = []
    for k, sl in enumerate(ndimage.find_objects(lab), start=1):
        if sl is None:
            continue
        sel = lab[sl] == k
        if not sel.any():
            continue
        w = np.where(sel, weight[sl] * area[sl[1:]], 0.0)
        daily = w.sum(axis=(1, 2))
        t = ds.time.values[sl[0]]
        cells = np.argwhere(sel.any(0)) + [sl[1].start, sl[2].start]
        lat = ds.lat.values[cells[:, 0]]
        lon = ds.lon.values[cells[:, 1]]
        wc = sel.sum(0)[sel.any(0)]
        clon = np.degrees(np.angle((wc * np.exp(1j * np.radians(lon))).sum())) % 360
        rows.append(dict(kind=kind, label=k, start=pd.Timestamp(t[0]).date(), end=pd.Timestamp(t[-1]).date(),
                         peak=pd.Timestamp(t[np.argmax(daily)]).date(), days=int(sel.any((1, 2)).sum()),
                         area_max_km2=float((sel * area[sl[1:]]).sum((1, 2)).max()),
                         magnitude=float(w.sum()), lat=float(np.average(lat, weights=wc)), lon=float(clon),
                         regions=regions.names(cells), rules=regions.rules(kind, cells), **extra(sel, sl)))
    return rows


def detect(ds, th, defs, kinds=KINDS):
    """All events in the window ds (time, lat, lon) -> (catalog, labels per kind).

    th is the reference on ds's days; ds needs only the variables of the given kinds. Dry spells and droughts that
    may have begun before the window are left out.
    """
    lat, lon = ds.lat.values, ds.lon.values
    area = cell_area(lat, lon)
    land = land_mask(lat, lon, defs["land"]["min_lat"])
    regions = RegionMap(lat, lon, th, defs)
    labels = {}
    detectors = {"heat": _heat, "cold": _cold, "rain": _rain, "dry": _dry, "drought": _drought, "cyclone": _cyclone}
    rows = [r for k in KINDS if k in kinds for r in detectors[k](ds, th, land, area, labels, regions)]
    cat = pd.DataFrame(rows, columns=COLUMNS)
    cyc = cat.kind == "cyclone"
    cat.loc[cyc, "magnitude"] = 1000.0 - cat.loc[cyc, "peak_value"]          # cyclones ranked by central pressure
    mind = cat.kind.map({k: (0 if k in ("drought", "dry") else float(np.nanmin(regions.field(k, "min_days"))))
                         for k in KINDS})
    cat = cat[cat.days >= mind].reset_index(drop=True)
    return cat, labels


def _spells(flag, min_days):
    """Cells flagged on at least min_days (a number or a (lat, lon) field) consecutive days."""
    st = np.zeros((3, 3, 3), bool)
    st[:, 1, 1] = True                                              # runs in time at each cell
    run = ndimage.label(flag, structure=st)[0]
    return flag & (np.bincount(run.ravel())[run] >= min_days)


def _uncensored(flag, censored):
    """flag without the events that touch a censored cell-day, whose true start may lie before the window."""
    lab = label3d(flag)
    bad = np.unique(lab[censored & flag])
    return flag & ~np.isin(lab, bad[bad > 0])


def _watched(regions, kind, lat, times):
    """(time, lat, lon) True where and when a kind is watched: its `min_abs_lat` and its `months`."""
    m = regions.field(kind, "months", default=4095)
    bit = 1 << (pd.DatetimeIndex(times).month.values - 1)
    season = (np.asarray(m, "int64")[None] & bit[:, None, None] if np.ndim(m) else int(m) & bit[:, None, None]) > 0
    return season & (np.abs(lat)[:, None] >= regions.field(kind, "min_abs_lat"))


def _both(regions, kind, ds, th, var, q, above):
    """Where `both` is set, the other daily temperature must pass its own percentile too (True elsewhere)."""
    both = regions.field(kind, "both", default=0)
    if not np.any(both):
        return True
    x, t = ds[var].values, threshold(th, var, q)
    ok = x > t if above else x < t
    return ok | ~np.asarray(both, bool)


def _heat(ds, th, land, area, labels, regions):
    f = lambda k: regions.field("heat", k)
    tx = ds.tasmax.values
    hot = ((tx > threshold(th, "tasmax", f("trigger_pct"))) & land & _watched(regions, "heat", ds.lat.values, ds.time.values)
           & _both(regions, "heat", ds, th, "tasmin", f("trigger_pct"), True))
    floor = f("min_tmax_c")                                         # optional absolute floor, degC
    if floor is not None:
        with np.errstate(invalid="ignore"):
            hot &= ~(tx < np.asarray(floor) + 273.15)
    hw = _spells(hot, f("min_days"))
    lab = label3d(hw)
    exc = tx - threshold(th, "tasmax", regions.defs["heat"]["magnitude_pct"])
    anom = (ds.tasmax - th.tasmax_mean).values
    labels["heat"] = lab
    return summarise("heat", lab, np.where(hw, exc, 0), area, ds,
                      lambda s, sl: dict(peak_value=float(np.where(s, anom[sl], -np.inf).max()),
                                         mean_value=float(anom[sl][s].mean())), regions)


def _cold(ds, th, land, area, labels, regions):
    f = lambda k: regions.field("cold", k)
    tn = ds.tasmin.values
    cold = ((tn < threshold(th, "tasmin", f("trigger_pct"))) & land & _watched(regions, "cold", ds.lat.values, ds.time.values)
            & _both(regions, "cold", ds, th, "tasmax", f("trigger_pct"), False))
    ceiling = f("max_tmin_c")                                       # optional absolute ceiling, degC
    if ceiling is not None:
        with np.errstate(invalid="ignore"):
            cold &= ~(tn > np.asarray(ceiling) + 273.15)
    cs = _spells(cold, f("min_days"))
    lab = label3d(cs)
    deficit = threshold(th, "tasmin", regions.defs["cold"]["magnitude_pct"]) - tn
    anom = (ds.tasmin - th.tasmin_mean).values
    labels["cold"] = lab
    return summarise("cold", lab, np.where(cs, deficit, 0), area, ds,
                      lambda s, sl: dict(peak_value=float(np.where(s, anom[sl], np.inf).min()),
                                         mean_value=float(anom[sl][s].mean())), regions)


def _rain(ds, th, land, area, labels, regions):
    f = lambda k: regions.field("rain", k)
    wet = (ds.pr.values > threshold(th, "pr_wet", f("wet_pct"))) & (ds.pr.values >= f("min_mm")) & land
    lab = label3d(wet)
    labels["rain"] = lab
    pr = ds.pr.values
    return summarise("rain", lab, np.where(wet, pr * 1e-6, 0), area, ds,          # km3: mm x km2 x 1e-6
                      lambda s, sl: dict(peak_value=float(np.where(s, pr[sl], -np.inf).max()),
                                         mean_value=float(pr[sl][s].mean())), regions)


def dry_run(pr, wet_day_mm):
    """Length of the current run of dry days at each day (time first), counted from the first day."""
    run = np.zeros(pr.shape, "int16")
    prev = np.zeros(pr.shape[1:], "int16")
    for k in range(pr.shape[0]):
        prev = np.where(pr[k] < wet_day_mm, prev + 1, 0).astype("int16")
        run[k] = prev
    return run


def _dry(ds, th, land, area, labels, regions):
    f = lambda k: regions.field("dry", k)
    run = dry_run(ds.pr.values, regions.defs["dry"]["wet_day_mm"])
    excess = run - threshold(th, "dryspell", f("trigger_pct"))
    spell = (excess > 0) & (run >= f("min_days")) & land & _watched(regions, "dry", ds.lat.values, ds.time.values)
    spell = _uncensored(spell, run == np.arange(1, run.shape[0] + 1)[:, None, None])     # dry since the first day
    lab = label3d(spell)
    labels["dry"] = lab
    return summarise("dry", lab, np.where(spell, excess, 0), area, ds,
                      lambda s, sl: dict(peak_value=float(np.where(s, run[sl], 0).max()),
                                         mean_value=float(excess[sl][s].mean())), regions)


def _drought(ds, th, land, area, labels, regions):
    f = lambda k: regions.field("drought", k)
    n = regions.defs["drought"]["window_days"]
    below = ds.mrsorz.values < threshold(th, "mrsorz", f("pct"))
    day = np.arange(below.shape[0])[:, None, None]
    dry = (trailing_mean(below, n) >= f("fraction")) & land & (day >= n - 1)          # full windows only
    dry = _uncensored(dry, day == n - 1)
    lab = label3d(dry)
    labels["drought"] = lab
    mean = th.mrsorz_mean.values
    rel = ds.mrsorz.values - mean
    rel /= mean
    return summarise("drought", lab, np.where(dry, -rel, 0), area, ds,
                      lambda s, sl: dict(peak_value=float(np.where(s, rel[sl], np.inf).min()),
                                         mean_value=float(rel[sl][s].mean())), regions)


def _cyclone(ds, th, land, area, labels, regions):
    lat = ds.lat.values
    C = regions.defs["cyclone"]
    band = ((np.abs(lat) >= C["abs_lat"][0]) & (np.abs(lat) <= C["abs_lat"][1]))[:, None] & np.ones_like(land)
    pmin = regions.field("cyclone", "pslmin_hpa")                 # per basin when overridden
    low = (ds.pslmin.values < pmin) & band
    lab = label3d(low)
    labels["cyclone"] = lab
    ps = ds.pslmin.values
    return summarise("cyclone", lab, np.where(low, pmin - ps, 0), area, ds,
                      lambda s, sl: dict(peak_value=float(np.where(s, ps[sl], np.inf).min()),
                                         mean_value=float(np.where(s, ds.sfcWindmax.values[sl], -np.inf).max())), regions)


def trailing_mean(b, n):
    """Mean of b over the n days ending at each day (fewer at the start), along axis 0; b boolean."""
    c = np.cumsum(b, axis=0, dtype="int32")
    for k in range(c.shape[0] - 1, n - 1, -1):                      # in place: no second copy of the window
        c[k] -= c[k - n]
    days = np.minimum(np.arange(1, c.shape[0] + 1), n).astype("float32")[:, None, None]
    return np.divide(c, days, dtype="float32")


def event_id(r) -> str:
    """Stable name: kind code (CODE), start day and center, e.g. H20260704N48.5E012.3."""
    ns, ew = ("N" if r.lat >= 0 else "S"), ("E" if r.lon <= 180 else "W")
    lon = r.lon if r.lon <= 180 else 360 - r.lon
    return f"{CODE[r.kind]}{pd.Timestamp(r.start):%Y%m%d}{ns}{abs(r.lat):04.1f}{ew}{lon:05.1f}"


def strongest(cat, n: dict):
    """Top n of each kind within each peak month."""
    c = cat.sort_values("magnitude", ascending=False, kind="stable")
    return c[c.groupby([c.kind, pd.to_datetime(c.peak).dt.strftime("%Y-%m")]).cumcount() < c.kind.map(n).fillna(0)]


def regional(cat, n_per_region: int):
    """Strongest of each kind in each region (its dominant AR6 region) and peak month."""
    c = cat.assign(region=cat.regions.fillna("").str.split(";").str[0].replace("", "ocean"),
                   month=pd.to_datetime(cat.peak).dt.strftime("%Y-%m"))
    return (c.sort_values("magnitude", ascending=False, kind="stable")
            .groupby(["month", "kind", "region"], sort=True).head(n_per_region))
