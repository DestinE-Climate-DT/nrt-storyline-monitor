"""Grid, boxing, detection, contract, footprints and the definitions."""
import numpy as np
import pandas as pd
import pytest
import xarray as xr

from storyline_monitor import config, contract, detect, extract, grid, io, pipeline, reference


def bincount_box(lat, lon, x):
    """An independent 1-degree box mean, by bin counts."""
    binidx = np.floor(lat + 90).clip(0, 179).astype(int) * 360 + np.floor((lon + 0.5) % 360).astype(int)
    count = np.bincount(binidx, minlength=64800)
    return np.stack([np.bincount(binidx, v, minlength=64800) / np.maximum(count, 1) for v in x])


def test_grid_layout():
    g = grid.Grid(0.25)
    assert (g.nlat, g.nlon, g.cdo) == (720, 1440, "r1440x720")
    assert g.lat[0] == -89.875 and g.lon[1] == 0.25
    np.testing.assert_array_equal(grid.Grid(1.0).lat, np.arange(-89.5, 90))


def test_boxer_matches_bincount_at_one_degree():
    rng = np.random.default_rng(1)
    lat = rng.uniform(-90, 90, 200_000)
    lon = rng.uniform(0, 360, 200_000)
    x = rng.standard_normal((2, lat.size)).astype("float32")
    b = grid.Boxer(grid.Grid(1.0), lat, lon)
    ref = bincount_box(lat, lon, x)
    full = b.count > 0
    np.testing.assert_array_equal(b(x).reshape(2, -1)[:, full], ref.astype("float32")[:, full])
    assert np.isfinite(b(x)).all()                                  # empty boxes filled from the nearest point


def test_overlap_mean_matches_block_mean():
    rng = np.random.default_rng(2)
    x = rng.standard_normal((1800, 3600)).astype("float32")
    blocks = np.nanmean(np.roll(x, 5, axis=-1).reshape(180, 10, 360, 10), axis=(1, 3)).astype("float32")
    lat, lon = -89.95 + 0.1 * np.arange(1800), 0.05 + 0.1 * np.arange(3600)
    np.testing.assert_allclose(grid.OverlapMean(grid.Grid(1.0), lat, lon)(x), blocks, atol=1e-5)
    q = grid.OverlapMean(grid.Grid(0.25), lat, lon)(x)
    assert q.shape == (720, 1440) and np.isfinite(q).all()
    const = grid.OverlapMean(grid.Grid(0.25), lat, lon)(np.ones_like(x))
    np.testing.assert_allclose(const, 1.0, rtol=1e-12)


def test_label3d_joins_dateline():
    m = np.zeros((2, 5, 10), bool)
    m[0, 2, 0] = m[0, 2, 9] = True
    lab = detect.label3d(m)
    assert lab[0, 2, 0] == lab[0, 2, 9] > 0


def test_trailing_mean():
    b = np.zeros((6, 1, 1), bool)
    b[2:] = True
    np.testing.assert_allclose(detect.trailing_mean(b, 3)[:, 0, 0], [0, 0, 1 / 3, 2 / 3, 1, 1], rtol=1e-6)


def test_noleap_doy_and_thresholds_for():
    t = pd.to_datetime(["2024-02-28", "2024-02-29", "2024-03-01", "2025-03-01", "2024-12-31"])
    np.testing.assert_array_equal(io.noleap_doy(t), [59, 59, 60, 60, 365])
    th = xr.Dataset({"x": (("doy", "lat", "lon"), np.arange(365.0)[:, None, None] * np.ones((1, 2, 3)))},
                    coords={"doy": np.arange(1, 366)})
    out = io.thresholds_for(th, t)
    np.testing.assert_array_equal(out.x.values[:, 0, 0], [58, 58, 59, 59, 364])


def test_windowed_wraps_at_the_year_end():
    x = np.arange(10.0)[None, :, None, None] * np.ones((2, 1, 1, 1))
    mean = lambda a: a.mean(0)
    np.testing.assert_allclose(reference.windowed(x, 1, mean)[[0, 9], 0, 0], [(9 + 0 + 1) / 3, (8 + 9 + 0) / 3])


def _synthetic(days=20, res=1.0):
    g = grid.Grid(res)
    t = pd.date_range("2026-07-01", periods=days)
    shape = (days, g.nlat, g.nlon)
    base = np.full(shape, 300.0, "float32")
    ds = xr.Dataset({"tasmax": (("time", "lat", "lon"), base.copy()), "tasmin": (("time", "lat", "lon"), base - 10),
                     "pr": (("time", "lat", "lon"), np.zeros(shape, "float32")),
                     "mrsorz": (("time", "lat", "lon"), np.full(shape, 0.3, "float32")),
                     "pslmin": (("time", "lat", "lon"), np.full(shape, 1010.0, "float32")),
                     "sfcWindmax": (("time", "lat", "lon"), np.full(shape, 5.0, "float32"))},
                    coords={"time": t, "lat": g.lat, "lon": g.lon})
    th = xr.Dataset({"tasmax_p90": (("time", "lat", "lon"), np.full(shape, 303.0, "float32")),
                     "tasmax_mean": (("time", "lat", "lon"), np.full(shape, 299.0, "float32")),
                     "tasmin_p10": (("time", "lat", "lon"), np.full(shape, 283.0, "float32")),
                     "tasmin_mean": (("time", "lat", "lon"), np.full(shape, 289.0, "float32")),
                     "dryspell_p95": (("time", "lat", "lon"), np.full(shape, 60.0, "float32")),
                     "pr_wet_p99": (("lat", "lon"), np.full(shape[1:], 40.0, "float32")),
                     "mrsorz_p10": (("time", "lat", "lon"), np.full(shape, 0.1, "float32")),
                     "mrsorz_mean": (("time", "lat", "lon"), np.full(shape, 0.3, "float32"))},
                    coords={"time": t, "lat": g.lat, "lon": g.lon})
    return ds, th, g


def test_detect_finds_a_heat_wave_and_a_cyclone():
    ds, th, g = _synthetic()
    iy, ix = np.searchsorted(g.lat, 48.5), 10                      # central Europe, land
    ds.tasmax.values[5:10, iy - 2:iy + 3, ix - 2:ix + 3] = 310.0
    cy, cx = np.searchsorted(g.lat, 20.5), 140                      # open Pacific
    ds.pslmin.values[3:7, cy - 1:cy + 2, cx - 1:cx + 2] = 980.0
    defs = config.definitions("1deg") | {"regions": {}}             # the global definitions alone
    cat, labels = detect.detect(ds, th, defs)
    heat = cat[cat.kind == "heat"]
    assert len(heat) == 1 and heat.iloc[0].days == 5 and str(heat.iloc[0].start) == "2026-07-06"
    cyc = cat[cat.kind == "cyclone"]
    assert len(cyc) == 1 and cyc.iloc[0].peak_value == 980.0 and cyc.iloc[0].magnitude == 20.0
    assert detect.event_id(heat.iloc[0]).startswith("H20260706N")
    assert len(detect.strongest(cat, {"heat": 1, "cyclone": 0})) == 1
    assert set(detect.regional(cat, 1).region) <= {"WCE", "NEU", "MED", "ocean"} | set(cat.regions.str.split(";").str[0])


def test_footprint_roundtrip(tmp_path):
    lab = np.zeros((6, 4, 5), int)
    lab[2:4, 1, 2] = 7
    lab[3, 2, 3] = 7
    time = pd.date_range("2026-07-01", periods=6).values
    pipeline._footprint_save(tmp_path / "e.npz", lab, 7, time)
    F = pipeline.footprint_on(tmp_path / "e.npz", pd.date_range("2026-06-30", periods=8).values, (4, 5))
    np.testing.assert_array_equal(np.argwhere(F), np.argwhere(np.concatenate([np.zeros((1, 4, 5), bool), lab == 7,
                                                                             np.zeros((1, 4, 5), bool)])))


def test_extract_reduce_day_and_box():
    n = 50
    t = np.full((24, n), 290.0, "float32")
    t[12] = 300.0
    f = {"t": (t, np.zeros(24), None), "td": (t - 5, np.zeros(24), None),
         "pr": (np.full((24, n), 1e-4, "float32"), np.zeros(24), None),
         "msl": (np.full((24, n), 101000.0, "float32"), np.zeros(24), None),
         "sm": (np.stack([np.full(n, 0.2), np.full(n, 0.3), np.full(n, 0.4)]).astype("float32"), np.array([1, 2, 3]), None)}
    out = extract.reduce_day(f)
    assert out["tasmax"][0][0] == 300.0 and out["pslmin"][0][0] == pytest.approx(1010.0)
    assert out["pr"][0][0] == pytest.approx(24 * 1e-4 * 3600)
    assert out["mrsorz"][0][0] == pytest.approx(0.07 * 0.2 + 0.21 * 0.3 + 0.72 * 0.4, rel=1e-6)
    assert out["twmax"][1] == "degC" and out["twmax"][0][0] < 27


def test_box_grid_across_the_dateline():
    b = grid.BoxGrid(0.1, 355.03, 365.0, 40.0, 50.04)
    assert b.box == [355.0, 365.0, 40.0, 50.1] and (b.nlat, b.nlon) == (101, 100)
    np.testing.assert_array_equal(b.index(np.array([45.0, 45.0, 10.0]), np.array([359.0, 4.95, 5.0])),
                                  [50 * 100 + 40, 50 * 100 + 99, -1])
    bx = grid.Boxer(b, np.array([45.0, 45.0, 10.0]), np.array([359.0, 4.95, 5.0]))
    assert bx(np.array([[1.0, 2.0, 99.0]])).shape == (1, 101, 100)


def test_contract(tmp_path):
    g = grid.Grid(1.0)
    vals = {"tasmax": 300, "tasmin": 290, "tas": 295, "twmax": 20, "pr": 1, "prmax1h": 0.5, "sfcWindmax": 10,
            "psl": 1010, "pslmin": 1005, "zg500": 5600, "mrsorz": 0.3}
    ds = xr.Dataset({v: (("time", "lat", "lon"), np.full((1, g.nlat, g.nlon), x, "float32"),
                         {"units": contract.VARIABLES[v]}) for v, x in vals.items()},
                    coords={"time": [np.datetime64("2026-07-01")], "lat": g.lat, "lon": g.lon},
                    attrs={"contract_version": "1"})
    ds.to_netcdf(tmp_path / "ok.nc")
    assert contract.check(tmp_path / "ok.nc", g) == []
    ds["pr"].attrs["units"] = "m"
    ds.drop_vars("zg500").to_netcdf(tmp_path / "bad.nc")
    bad = contract.check(tmp_path / "bad.nc", g)
    assert any("zg500 missing" in b for b in bad) and any("pr units" in b for b in bad)
    del ds.attrs["contract_version"]
    ds.to_netcdf(tmp_path / "unversioned.nc")
    assert any("contract_version" in b for b in contract.check(tmp_path / "unversioned.nc", g))


def test_definitions_load():
    for name, res in (("1deg", 1.0), ("0.5deg", 0.5), ("0.25deg", 0.25), ("0.1deg", 0.1)):
        d = config.definitions(name)
        assert d["name"] == name and d["grid"] == res and set(d["lists"]["strongest"]["n"]) == set(detect.KINDS)
        assert all(d["sources"][k] for k in d["regions"])                # every regional value names its source
