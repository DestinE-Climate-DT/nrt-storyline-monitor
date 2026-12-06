"""The monthly bulletin: the observed anomaly of ERA5 and the changes between the climates for daily maximum
temperature, precipitation and (over land) cooling degree days, with land and AR6 land-region means.
"""
import numpy as np
import xarray as xr

from storyline_monitor.config import CLIMATES as CLIM


def bulletin(month, obs, th, S, C, w):
    """obs, th: ERA5 and the reference on the month's days; S: climate -> storylines (tasmax, pr) of the month;
    C: climate -> cdd of the month. Returns the maps and the land and AR6 region means."""
    import regionmask

    Sm = {c: S[c][["tasmax", "pr"]].mean(("time", "member")) for c in CLIM}
    Cm = {c: C[c].sum("time").mean("member") for c in CLIM}
    out = xr.Dataset({
        "tasmax_anom": obs.tasmax.mean("time") - th.tasmax_mean.mean("time"),
        "pr_anom_pct": 100 * (obs.pr.mean("time") / th.pr_mean.mean("time") - 1),
        "tasmax_hist_cont": Sm["hist"].tasmax - Sm["cont"].tasmax, "tasmax_p2k_hist": Sm["p2k"].tasmax - Sm["hist"].tasmax,
        "pr_hist_cont_pct": 100 * (Sm["hist"].pr / Sm["cont"].pr - 1), "pr_p2k_hist_pct": 100 * (Sm["p2k"].pr / Sm["hist"].pr - 1),
        "cdd_hist": Cm["hist"], "cdd_hist_cont": Cm["hist"] - Cm["cont"], "cdd_p2k_hist": Cm["p2k"] - Cm["hist"],
    }).drop_vars([v for v in ("plev", "depth") if v in obs.coords], errors="ignore").astype("float32")
    land = np.isfinite(regionmask.defined_regions.natural_earth_v5_0_0.land_110.mask(out.lon, out.lat))
    out = out.assign({k: out[k].where(land) for k in ("cdd_hist", "cdd_hist_cont", "cdd_p2k_hist")})

    ar6 = regionmask.defined_regions.ar6.land
    rid = ar6.mask(out.lon, out.lat).values
    reg = []
    for k in ("tasmax_anom", "tasmax_hist_cont", "tasmax_p2k_hist", "cdd_hist", "cdd_hist_cont", "cdd_p2k_hist"):
        f = out[k].values
        for rr in ["land"] + list(np.unique(rid[np.isfinite(rid)]).astype(int)):
            sel = np.isfinite(rid) if rr == "land" else rid == rr
            ok = sel & np.isfinite(f)
            reg.append(dict(month=month, var=k, region="land" if rr == "land" else ar6[rr].abbrev,
                            value=float((f[ok] * w[ok]).sum() / w[ok].sum())))
    return out, reg


def encoding(ds):
    return {k: {"zlib": True, "complevel": 6} for k in ds.data_vars}
