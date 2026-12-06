"""The work directory: where each stage writes, and the readers that assemble windows of days."""
from pathlib import Path

import numpy as np
import pandas as pd
import xarray as xr

from storyline_monitor.config import CLIMATES


class Work:
    def __init__(self, root):
        self.root = Path(root)

    def extract(self, climate, member, day):
        return self.root / "extract" / climate / f"r{member}" / day[:4] / f"{day}.nc"

    def extract_dir(self, climate, member):
        return self.root / "extract" / climate / f"r{member}"

    def era5(self, day):
        return self.root / "era5" / day[:4] / f"{day}.nc"

    def era5_clim(self, year):
        return self.root / "era5" / "clim" / f"{year}.nc"

    def zoom_extract(self, event, climate, member, day):
        return self.root / "zoom" / event / climate / f"r{member}" / day[:4] / f"{day}.nc"

    def thresholds(self, profile):
        return self.root / "reference" / f"thresholds_{profile}.nc"

    def out(self, profile, *parts):
        p = self.root / "products" / profile
        return p.joinpath(*parts) if parts else p


def tidy(ds):
    """Drop bounds and singleton level axes, label days at 00 UTC."""
    ds = ds.drop_vars([v for v in ds.variables if v.endswith("_bnds")], errors="ignore")
    ds = ds.squeeze([d for d in ("plev", "depth") if d in ds.dims], drop=True)
    return ds.assign_coords(time=ds.time.dt.floor("D"))


def daystr(t) -> str:
    return pd.Timestamp(t).strftime("%Y%m%d")


def day_range(start, end) -> list:
    return [daystr(t) for t in pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="D")]


OPTIONAL = ("cdd",)                                                 # only where the energy application runs


def _read(path, variables):
    with xr.open_dataset(path) as ds:
        ds = tidy(ds)
        if not variables:
            return ds.load()
        return ds[[v for v in variables if v in ds or v not in OPTIONAL]].load()


def era5_window(work: Work, start, end, variables=None) -> xr.Dataset:
    days = day_range(start, end)
    missing = [d for d in days if not work.era5(d).exists()]
    if missing:
        raise FileNotFoundError(f"ERA5 missing for {len(missing)} day(s), first {missing[0]}")
    return xr.concat([_read(work.era5(d), variables) for d in days], "time")


def storyline_window(work: Work, climate, start, end, members=(1, 2, 3, 4, 5), variables=None) -> xr.Dataset:
    """(member, time, lat, lon); a day missing for a member is NaN."""
    days = day_range(start, end)
    time = pd.DatetimeIndex([pd.Timestamp(d) for d in days])
    first = next((work.extract(climate, m, d) for m in members for d in days if work.extract(climate, m, d).exists()), None)
    if first is None:
        raise FileNotFoundError(f"no {climate} extract for {days[0]}..{days[-1]}")
    tmpl = _read(first, variables)
    arr = {v: np.full((len(members), len(days)) + tmpl[v].shape[-2:], np.nan, "float32") for v in tmpl.data_vars}
    for i, m in enumerate(members):
        for k, d in enumerate(days):
            p = work.extract(climate, m, d)
            if p.exists():
                ds = _read(p, variables)
                for v in arr:
                    if v in ds:
                        arr[v][i, k] = ds[v].values[0]
    return xr.Dataset({v: (("member", "time", "lat", "lon"), a, tmpl[v].attrs) for v, a in arr.items()},
                      coords={"member": np.asarray(members), "time": time, "lat": tmpl.lat.values, "lon": tmpl.lon.values})


def storylines(work: Work, start, end, variables=None, members=(1, 2, 3, 4, 5)) -> dict:
    return {c: storyline_window(work, c, start, end, members, variables) for c in CLIMATES}


def noleap_doy(times) -> np.ndarray:
    """Day of a 365-day year, 1..365; Feb 29 reads as Feb 28."""
    t = pd.DatetimeIndex(times)
    doy = np.asarray(t.day_of_year).copy()
    doy[t.is_leap_year & ((t.month > 2) | ((t.month == 2) & (t.day == 29)))] -= 1
    return doy


def thresholds_for(th: xr.Dataset, times) -> xr.Dataset:
    """The reference (indexed by day of year) on the given days."""
    out = th.isel(doy=noleap_doy(times) - 1).rename(doy="time")
    return out.assign_coords(time=pd.DatetimeIndex(times))


def complete_days(work: Work, climate, members=(1, 2, 3, 4, 5)) -> set:
    """Days held by every member of one climate."""
    sets = [{p.stem for p in work.extract_dir(climate, m).glob("*/*.nc")} for m in members]
    return set.intersection(*sets) if sets else set()


def complete_through(work: Work, climate, start, members=(1, 2, 3, 4, 5)) -> str:
    """Last day of the unbroken run of complete days from start, or "" when start itself is missing; a gap
    stops it, so the next extraction starts at the gap."""
    days = complete_days(work, climate, members)
    d, last = pd.Timestamp(start), ""
    while daystr(d) in days:
        last, d = daystr(d), d + pd.Timedelta(days=1)
    return last
