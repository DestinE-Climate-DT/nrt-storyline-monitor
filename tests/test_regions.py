"""Spatial layers: Koppen-Geiger, monsoon, region masks, overrides, published definitions, summaries."""
import json

import numpy as np
import pandas as pd
import pytest
import xarray as xr

from storyline_monitor import config, detect, reference
from storyline_monitor.regions import KOPPEN, RegionMap, koppen, monsoon, pname

LAT, LON = np.arange(-89.5, 90, 1.0), np.arange(0, 360, 1.0)

# Monthly normals (degC, mm) of seven stations and their Koppen-Geiger class.
STATIONS = {
    "Af": ([27] * 12, [234, 113, 182, 173, 173, 162, 159, 176, 170, 193, 256, 288]),
    "BWh": ([14, 15, 17, 21, 25, 27, 28, 28, 26, 24, 19, 15], [5, 4, 4, 1, 0, 0, 0, 0, 0, 1, 3, 6]),
    "Cfb": ([0.6, 1.4, 4.8, 9.6, 14.6, 17.6, 19.6, 19.2, 15, 10, 5, 1.6], [43, 33, 40, 37, 54, 69, 56, 58, 45, 37, 44, 55]),
    "Csa": ([8, 9, 11, 14, 18, 22, 25, 25, 21, 17, 12, 9], [67, 73, 58, 62, 36, 19, 14, 30, 68, 113, 111, 82]),
    "Dfd": ([-38.6, -33.8, -20.1, -4.8, 7.5, 16.4, 19.5, 15.2, 6.1, -7.8, -27, -37.6],
            [9, 8, 6, 10, 20, 35, 41, 40, 24, 17, 16, 10]),
    "Aw": ([24, 25, 27, 29, 30, 29, 28, 28, 28, 29, 28, 26], [0, 1, 0, 1, 12, 523, 799, 529, 312, 55, 16, 4]),
    "EF": ([-32, -44, -57, -65, -65, -66, -68, -69, -66, -57, -43, -32], [1] * 12),
}


def _monthly():
    t = np.array([v[0] for v in STATIONS.values()], float).T[:, None, :]
    p = np.array([v[1] for v in STATIONS.values()], float).T[:, None, :]
    return t, p


def test_koppen_classes_of_known_climates():
    t, p = _monthly()
    assert [KOPPEN[i] for i in koppen(t, p)[0]] == list(STATIONS)


def test_monsoon_domain_only_where_summer_rain_dominates():
    t, p = _monthly()
    assert monsoon(p, np.array([15.0]), 2.0, 0.55)[0].tolist() == [False] * 5 + [True, False]


@pytest.fixture(scope="module")
def rm():
    return RegionMap(LAT, LON, None, {})


def _at(mask, lat, lon):
    return bool(mask[np.searchsorted(LAT, lat), int(lon % 360)])


def test_layer_masks(rm):
    assert _at(rm.cells("basin:NI"), 15.5, 88) and _at(rm.cells("basin:EP"), 15.5, -105)
    assert _at(rm.cells("basin:NA"), 25.5, -90) and _at(rm.cells("basin:SP"), -17.5, -150)
    assert _at(rm.cells("ar6:SAS"), 22.5, 78) and _at(rm.cells("country:India"), 22.5, 78)
    assert rm.cells("prudence:AL").sum() > 0                          # an overlapping set, masked per region
    with pytest.raises(ValueError):
        rm.cells("nowhere:X")


def test_later_layer_wins():
    defs = {"cyclone": {"pslmin_hpa": 995}, "heat": {"min_days": 3},
            "regions": {"country:Bangladesh": {"cyclone": {"pslmin_hpa": 998}}, "basin:NI": {"cyclone": {"pslmin_hpa": 1000}}}}
    rm = RegionMap(LAT, LON, None, defs)
    f = rm.field("cyclone", "pslmin_hpa")
    assert _at(f == 998, 23.5, 90) and _at(f == 1000, 15.5, 88) and _at(f == 995, 15.5, 130)
    assert rm.field("heat", "min_days") == 3                                           # no override: a number


def test_own_polygon_layer(tmp_path):
    gj = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "Box"}, "geometry": {
        "type": "Polygon", "coordinates": [[[70, 10], [90, 10], [90, 30], [70, 30], [70, 10]]]}}]}
    (tmp_path / "z.geojson").write_text(json.dumps(gj))
    defs = {"shapes": {"zones": {"path": str(tmp_path / "z.geojson"), "field": "name"}}, "heat": {"min_days": 3},
            "regions": {"zones:Box": {"heat": {"min_days": 5}}, "ar6:SAS": {"heat": {"min_days": 4}}}}
    f = RegionMap(LAT, LON, None, defs).field("heat", "min_days")
    assert f[np.searchsorted(LAT, 20.5), 80] == 5 and f[np.searchsorted(LAT, 8.5), 78] == 4


def test_published_layer_sits_under_the_profile(tmp_path):
    (tmp_path / "base.yml").write_text("heat: {min_days: 3}\npublished: [pub]\n")
    (tmp_path / "pub.yml").write_text('- regions: ["ar6:SAS"]\n  heat: {min_days: 4, trigger_pct: 90}\n  source: "A 2020"\n')
    (tmp_path / "p.yml").write_text('extends: base\nregions: {"ar6:SAS": {heat: {min_days: 5}}}\n')
    d = config.definitions(str(tmp_path / "p.yml"))
    assert d["regions"]["ar6:SAS"]["heat"] == {"min_days": 5, "trigger_pct": 90}
    assert d["sources"]["ar6:SAS"] == ["A 2020", "profile p"]


def _detect(times, tx, tn, kinds=("heat", "cold")):
    shp = tx.shape
    ds = xr.Dataset({"tasmax": (("time", "lat", "lon"), tx), "tasmin": (("time", "lat", "lon"), tn)},
                    coords={"time": times, "lat": LAT, "lon": LON})
    th = {f"{v}_mean": (("time", "lat", "lon"), np.full(shp, 300.0, "f4")) for v in ("tasmax", "tasmin")}
    for q in (1, 10, 90, 95, 99):
        for v in ("tasmax", "tasmin"):
            th[pname(v, q)] = (("time", "lat", "lon"), np.full(shp, 300.0 + (q - 50) / 10, "f4"))
    return detect.detect(ds, xr.Dataset(th, coords=ds.coords), config.definitions("1deg"), kinds=kinds)[0]


INDIA = (slice(1, 6), slice(110, 118), slice(76, 82))
ARGENTINA = (slice(1, 6), slice(55, 60), slice(295, 300))


def test_published_season_applies():
    for start, n in (("2026-05-01", 1), ("2026-08-01", 0)):             # India: April-June
        tx = np.full((8, 180, 360), 300.0, "f4")
        tx[INDIA] = 304.5                                                # above the 90th percentile
        cat = _detect(pd.date_range(start, periods=8), tx, tx.copy())
        heat = cat[cat.kind == "heat"]
        assert len(heat) == n and (n == 0 or heat.iloc[0].rules == "country:India")


def test_published_both_temperatures():
    t = pd.date_range("2026-07-01", periods=8)
    for both, n in ((False, 0), (True, 1)):                              # Argentina: Tmin and Tmax both cold
        tx, tn = np.full((8, 180, 360), 300.0, "f4"), np.full((8, 180, 360), 300.0, "f4")
        tn[ARGENTINA] = 295.5
        if both:
            tx[ARGENTINA] = 295.5
        cat = _detect(t, tx, tn)
        cold = cat[cat.kind == "cold"]
        assert len(cold) == n and (n == 0 or cold.iloc[0].rules.endswith("country:Argentina"))


def test_regional_summary():
    d = np.arange(1, 366)
    x = np.broadcast_to((290 + 10 * np.cos(np.radians(LAT)))[None, :, None], (365, 180, 360)).astype("f4")
    th = xr.Dataset({"tasmax_p99": (("doy", "lat", "lon"), x), "pr_wet_p99": (("lat", "lon"), x[0])},
                    coords={"doy": d, "lat": LAT, "lon": LON})
    out = reference.regional_summary(th, {"land": {"min_lat": -60}}, ["ar6"])
    sas = out[(out.region == "SAS") & (out.field == "tasmax_p99")]
    assert len(sas) == 12 and (sas.p10 <= sas["median"]).all() and (sas["median"] <= sas.p90).all()
    assert (out[out.field == "pr_wet_p99"].month == 0).all()


def test_reference_build_with_layer_maps(tmp_path):
    from storyline_monitor.io import Work

    work, lat, lon = Work(tmp_path), np.array([-30.0, 10.0, 50.0]), np.array([0.0, 90.0, 180.0, 270.0])
    for y in (2001, 2002):
        t = pd.date_range(f"{y}-01-01", f"{y}-12-31")
        rng = np.random.default_rng(y)
        f = lambda m, s: (("time", "lat", "lon"), (m + s * rng.standard_normal((t.size, 3, 4))).astype("f4"))
        p = work.era5_clim(y)
        p.parent.mkdir(parents=True, exist_ok=True)
        xr.Dataset({"tasmax": f(300, 3), "tasmin": f(290, 3), "pr": (("time", "lat", "lon"), rng.gamma(0.5, 6, (t.size, 3, 4))),
                    "zg500": f(5600, 50), "mrsorz": f(0.3, 0.05)}, coords={"time": t, "lat": lat, "lon": lon}).to_netcdf(p)
    defs = config.definitions("1deg") | {"reference": {"years": [2001, 2002], "half_window_pct": 7,
                                                       "half_window_mean": 15, "band_cells": 8}}
    th = xr.open_dataset(reference.build(work, defs, log=lambda m: None))
    assert th.sizes == {"doy": 365, "lat": 3, "lon": 4}
    for v in ("tasmax_p90", "tasmin_p90", "tasmin_p10", "tasmax_p10", "dryspell_p95", "pr_wet_p99"):
        assert v in th                                              # both temperatures at every percentile in use
    assert set(np.unique(th.koppen.values)) <= set(range(len(KOPPEN))) and th.monsoon.dtype == "int8"
