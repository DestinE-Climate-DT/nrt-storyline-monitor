"""Back-test: a known event is found (with its figure), missed or reported without ERA5, on a coarse synthetic grid."""
import numpy as np
import pandas as pd
import xarray as xr

from storyline_monitor import backtest, config, reference
from storyline_monitor.io import Work, daystr

LAT, LON = np.arange(-87.5, 90, 5.0), np.arange(2.5, 360, 5.0)


def _work(tmp_path, hot_box, defs):
    work = Work(tmp_path)
    shp = (365, LAT.size, LON.size)
    th = {f"{v}_{s}": (("doy", "lat", "lon"), np.full(shp, x, "f4")) for v in ("tasmax", "tasmin")
          for s, x in (("p90", 303.0), ("p10", 290.0), ("mean", 297.0))}
    work.thresholds("1deg").parent.mkdir(parents=True)
    xr.Dataset(th, coords={"doy": np.arange(1, 366), "lat": LAT, "lon": LON},
               attrs={"spec": reference.spec(defs)}).to_netcdf(work.thresholds("1deg"))
    for t in pd.date_range("2026-05-01", "2026-07-20"):
        tx = np.full((1, LAT.size, LON.size), 300.0, "f4")
        if pd.Timestamp("2026-07-01") <= t <= pd.Timestamp("2026-07-05"):
            tx[0][backtest.in_box(LAT, LON, hot_box)] = 308.0
        p = work.era5(daystr(t))
        p.parent.mkdir(parents=True, exist_ok=True)
        xr.Dataset({"tasmax": (("time", "lat", "lon"), tx), "tasmin": (("time", "lat", "lon"), tx - 5)},
                   coords={"time": [t], "lat": LAT, "lon": LON}).to_netcdf(p)
    return work


def test_found_missed_and_no_era5(tmp_path):
    defs = config.definitions("1deg")
    work = _work(tmp_path, (5, 25, 45, 55), defs)                        # central Europe
    events = pd.DataFrame([
        dict(name="europe", kind="heat", start="2026-07-01", end="2026-07-05", lon0=0, lon1=30, lat0=40, lat1=60),
        dict(name="elsewhere", kind="heat", start="2026-07-01", end="2026-07-05", lon0=-110, lon1=-90, lat0=30, lat1=45),
        dict(name="later", kind="heat", start="2026-08-01", end="2026-08-05", lon0=0, lon1=30, lat0=40, lat1=60)])
    res = backtest.run(work, defs, events, figures=tmp_path / "fig", log=lambda m: None)
    assert res.status.tolist() == ["found", "missed", "no-era5"]
    assert res.iloc[0].days == 5 and res.iloc[0].id.startswith("H20260701N")
    assert [f.name for f in (tmp_path / "fig").iterdir()] == ["europe.png"]


def test_box_across_the_dateline():
    m = backtest.in_box(LAT, LON, (170, -170, -10, 10))
    assert set(LON[m.any(0)]) == {172.5, 177.5, 182.5, 187.5}
