"""Contract v1: what one extract file (one run, one day) must hold before any later stage reads it."""
import numpy as np
import xarray as xr

from storyline_monitor import CONTRACT_VERSION
from storyline_monitor.config import CLIMATES
from storyline_monitor.grid import Grid
from storyline_monitor.io import Work, day_range

VARIABLES = {"tasmax": "K", "tasmin": "K", "tas": "K", "twmax": "degC", "pr": "mm day-1", "prmax1h": "mm h-1",
             "sfcWindmax": "m s-1", "psl": "hPa", "pslmin": "hPa", "zg500": "m", "mrsorz": "m3 m-3"}
RANGES = {"tasmax": (150, 350), "tasmin": (150, 350), "tas": (150, 350), "twmax": (-90, 45), "pr": (0, 2000),
          "prmax1h": (0, 500), "sfcWindmax": (0, 120), "psl": (850, 1100), "pslmin": (850, 1100),
          "zg500": (4000, 6500), "mrsorz": (0, 1)}


def check(path, grid: Grid) -> list:
    """Problems with one file; empty when it meets the contract."""
    try:
        ds = xr.open_dataset(path)
    except Exception as e:                                          # noqa: BLE001  any unreadable file is a breach
        return [f"{path}: unreadable ({e})"]
    with ds:
        bad = []
        if str(ds.attrs.get("contract_version")) != CONTRACT_VERSION:
            bad.append(f"contract_version {ds.attrs.get('contract_version')!r}, want {CONTRACT_VERSION!r}")
        if ds.sizes.get("lat") != grid.nlat or ds.sizes.get("lon") != grid.nlon or ds.sizes.get("time") != 1:
            bad.append(f"shape {dict(ds.sizes)}, want time 1, lat {grid.nlat}, lon {grid.nlon}")
        for v, u in VARIABLES.items():
            if v not in ds:
                bad.append(f"{v} missing")
                continue
            if ds[v].attrs.get("units") != u:
                bad.append(f"{v} units {ds[v].attrs.get('units')!r}, want {u!r}")
            x = ds[v].values
            if v != "mrsorz" and not np.isfinite(x).any():
                bad.append(f"{v} all NaN")
            lo, hi = RANGES[v]
            with np.errstate(invalid="ignore"):
                if np.nanmin(x, initial=lo) < lo or np.nanmax(x, initial=hi) > hi:
                    bad.append(f"{v} outside {lo}..{hi}")
        return [f"{path}: {b}" for b in bad]


def validate_window(work: Work, defs, first, last, members=(1, 2, 3, 4, 5)) -> list:
    grid = Grid(defs["grid"])
    out = []
    for c in CLIMATES:
        for m in members:
            for d in day_range(first, last):
                p = work.extract(c, m, d)
                if p.exists():
                    out += check(p, grid)
    return out
