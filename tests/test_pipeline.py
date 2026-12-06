"""Daily detection over a work directory, censored spells, cards, bulletins, the zoom and the reference check."""
import numpy as np
import pandas as pd
import pytest
import xarray as xr

from storyline_monitor import cards, config, detect, grid, pipeline, reference
from storyline_monitor.io import Work, daystr

LAT, LON = np.arange(-87.5, 90, 5.0), np.arange(2.5, 360, 5.0)
VARS = {"tasmax": 300.0, "tasmin": 290.0, "tas": 295.0, "pr": 5.0, "mrsorz": 0.3, "pslmin": 1010.0, "sfcWindmax": 5.0,
        "zg500": 5600.0}
IY, IX = int(np.argmin(abs(LAT - 47.5))), int(np.argmin(abs(LON - 12.5)))       # central Europe
quiet = lambda m: None


def _defs(**kinds):
    d = config.definitions("1deg") | {"regions": {}}
    return d | {k: d[k] | v for k, v in kinds.items()}


def _reference(work, defs, lat=LAT, lon=LON):
    shp = (365, lat.size, lon.size)
    f = {"tasmax_p90": 303.0, "tasmax_p10": 290.0, "tasmax_mean": 299.0, "tasmin_p90": 295.0, "tasmin_p10": 283.0,
         "tasmin_mean": 289.0, "dryspell_p95": 15.0, "mrsorz_p10": 0.1, "mrsorz_mean": 0.3, "pr_mean": 2.0}
    th = xr.Dataset({k: (("doy", "lat", "lon"), np.full(shp, v, "f4")) for k, v in f.items()}
                    | {"pr_wet_p99": (("lat", "lon"), np.full(shp[1:], 40.0, "f4"))},
                    coords={"doy": np.arange(1, 366), "lat": lat, "lon": lon},
                    attrs={"spec": reference.spec(defs)})
    work.thresholds(defs["name"]).parent.mkdir(parents=True, exist_ok=True)
    th.to_netcdf(work.thresholds(defs["name"]))
    return th


def _day(t, hot, cells=()):
    """One day of every variable; central Europe (or each (row, column) of cells) above its 90th percentile
    on the (first, last) spans of hot (of each cell)."""
    x = {v: np.full((1, LAT.size, LON.size), c, "f4") for v, c in VARS.items()}
    inside = lambda span: pd.Timestamp(span[0]) <= t <= pd.Timestamp(span[1])
    if any(inside(h) for h in hot):
        x["tasmax"][0, IY, IX] = 308.0
    for (y, xx), span in cells:
        if inside(span):
            x["tasmax"][0, y, xx] = 308.0
    return xr.Dataset({v: (("time", "lat", "lon"), a, {}) for v, a in x.items()},
                      coords={"time": [t], "lat": LAT, "lon": LON}, attrs={"contract_version": "1"})


def _era5(work, days, hot=(), cells=()):
    for t in days:
        p = work.era5(daystr(t))
        p.parent.mkdir(parents=True, exist_ok=True)
        _day(t, hot, cells).to_netcdf(p)


def _storylines(work, days, hot=(), members=(1, 2)):
    """The same days in every run; +2 K is 1 K warmer."""
    for c in config.CLIMATES:
        for m in members:
            for t in days:
                ds = _day(t, hot)
                if c == "p2k":
                    ds["tasmax"] += 1.0
                p = work.extract(c, m, daystr(t))
                p.parent.mkdir(parents=True, exist_ok=True)
                ds.to_netcdf(p)


def test_detect_through_closed_open_and_truncated(tmp_path):
    work, defs = Work(tmp_path), _defs()
    _reference(work, defs)
    # 60-day heat lookback ending 2026-07-20 starts 2026-05-22: the first spell touches it and is left out.
    _era5(work, pd.date_range("2026-05-01", "2026-07-20"),
          hot=[("2026-05-20", "2026-05-25"), ("2026-07-01", "2026-07-05"), ("2026-07-18", "2026-07-20")])
    new = pipeline.detect_through(work, defs, "20260720", "20260501", quiet)
    assert new.id.str.startswith("H20260701").tolist() == [True]
    out = work.out(defs["name"])
    assert pd.read_csv(out / "open.csv").start.tolist() == ["2026-07-18"]
    assert (out / "footprints" / f"{new.id.iloc[0]}.npz").exists()
    again = pipeline.detect_through(work, defs, "20260720", "20260501", quiet)
    assert again.empty and len(pd.read_csv(out / "catalog.csv")) == 1


def _synthetic(days, var, value):
    g = grid.Grid(5.0)
    t = pd.date_range("2026-01-01", periods=days)
    ds = xr.Dataset({v: (("time", "lat", "lon"), np.full((days, g.nlat, g.nlon), c, "f4")) for v, c in VARS.items()},
                    coords={"time": t, "lat": g.lat, "lon": g.lon})
    ds[var].values[:] = value
    return ds, _reference_on(t, g), g


def _reference_on(t, g):
    shp = (len(t), g.nlat, g.nlon)
    f = {"tasmax_p90": 303.0, "tasmax_mean": 299.0, "tasmin_p10": 283.0, "tasmin_mean": 289.0, "tasmin_p90": 295.0,
         "tasmax_p10": 290.0, "dryspell_p95": 15.0, "mrsorz_p10": 0.1, "mrsorz_mean": 0.3}
    return xr.Dataset({k: (("time", "lat", "lon"), np.full(shp, v, "f4")) for k, v in f.items()}
                      | {"pr_wet_p99": (("lat", "lon"), np.full(shp[1:], 40.0, "f4"))},
                      coords={"time": t, "lat": g.lat, "lon": g.lon})


def _count(ds, th, kind, defs=None):
    return detect.detect(ds, th, defs or _defs(), kinds=(kind,))[0]


def test_drought_needs_a_full_window_and_a_start_inside_it():
    defs = _defs(drought={"window_days": 10})
    ds, th, _ = _synthetic(40, "mrsorz", 0.05)                     # dry from before the window: start unknown
    assert _count(ds, th, "drought", defs).empty
    ds.mrsorz.values[:20] = 0.3                                     # wet for 20 days, then dry
    cat = _count(ds, th, "drought", defs)
    assert len(cat) > 0 and set(cat.start.astype(str)) == {"2026-01-25"}       # half of the 10 days below: day 20 + 5 - 1


def test_dry_spell_running_since_the_first_day_is_left_out():
    ds, th, _ = _synthetic(40, "pr", 0.0)
    assert _count(ds, th, "dry").empty
    ds.pr.values[:5] = 5.0                                          # wet for 5 days, then dry
    cat = _count(ds, th, "dry")
    assert len(cat) > 0 and set(cat.start.astype(str)) == {"2026-01-21"}       # run of 16 days > its 95th percentile (15)


def test_heat_in_the_tropics_and_one_day_of_rain():
    ds, th, g = _synthetic(10, "tasmax", 300.0)
    congo = (np.abs(g.lat - 2.5) < 3)[:, None] & (np.abs(g.lon - 22.5) < 3)[None, :]
    ds.tasmax.values[2:6][:, congo] = 308.0
    ds.pr.values[7][congo] = 80.0
    cat, _ = detect.detect(ds, th, _defs(), kinds=("heat", "rain"))
    assert cat.groupby("kind").days.apply(list).to_dict() == {"heat": [4], "rain": [1]}


def test_zoom_plan_without_through_sees_every_month(tmp_path):
    work, defs = Work(tmp_path), _defs()
    g, out = grid.Grid(defs["grid"]), work.out(defs["name"])
    for m, eid in (("2026-03", "H20260310N50E010"), ("2026-07", "H20260710N50E010")):
        (out / "lists" / m).mkdir(parents=True)
        pd.DataFrame([dict(id=eid, kind="heat", status="closed", start=f"{m}-10", end=f"{m}-14", peak=f"{m}-12")]
                     ).to_csv(out / "lists" / m / "featured.csv", index=False)
        (out / "cards" / eid).mkdir(parents=True)
        (out / "cards" / eid / "metrics.csv").write_text("x\n")
        lab = np.zeros((1, g.nlat, g.nlon), int)
        lab[0, 140, 10] = 1
        (out / "footprints").mkdir(exist_ok=True)
        pipeline._footprint_save(out / "footprints" / f"{eid}.npz", lab, 1, pd.to_datetime([f"{m}-12"]).values)
    assert [r["id"] for r in pipeline.zoom_plan(work, defs)] == ["H20260310N50E010", "H20260710N50E010"]
    assert [r["id"] for r in pipeline.zoom_plan(work, defs, "20260720")] == ["H20260710N50E010"]


def test_reference_built_from_other_settings_is_refused(tmp_path):
    work, defs = Work(tmp_path), _defs()
    _reference(work, defs)
    assert reference.load(work, defs).attrs["spec"] == reference.spec(defs)
    other = defs | {"heat": defs["heat"] | {"trigger_pct": 95}}
    with pytest.raises(ValueError, match="other settings"):
        reference.load(work, other)


def test_dry_card_follows_the_wet_day_amount():
    ds, th, _ = _synthetic(10, "pr", 1.5)                           # wet at 1 mm, dry at 2 mm
    F = np.zeros(ds.pr.shape, bool)
    F[-1, 20, 3] = True
    peak = lambda wet: cards.track("e", "dry", F, ds, th, wet)[0]["peak_value"]
    assert (peak(1.0), peak(2.0)) == (0.0, 10.0)


def test_an_event_is_final_only_once_no_shorter_run_can_join_it(tmp_path):
    work, defs = Work(tmp_path), _defs()
    _reference(work, defs)
    # A hot Jul 10-14; its neighbour B Jul 14-16 is a spell only from Jul 16 and joins A on Jul 14.
    _era5(work, pd.date_range("2026-06-01", "2026-07-20"),
          cells=[((IY, IX), ("2026-07-10", "2026-07-14")), ((IY, IX + 1), ("2026-07-14", "2026-07-16"))])
    for t in ("20260715", "20260716", "20260717", "20260718", "20260719"):
        pipeline.detect_through(work, defs, t, "20260601", quiet)
    cat = pd.read_csv(work.out(defs["name"]) / "catalog.csv")
    assert len(cat) == 1 and (cat.start.iloc[0], cat.end.iloc[0]) == ("2026-07-10", "2026-07-16")


def test_a_spell_cut_by_the_window_start_leaves_no_fragment(tmp_path):
    work, defs = Work(tmp_path), _defs()
    _reference(work, defs)
    # The window ending Jul 20 starts May 22: A (May 19-23) is cut to 2 days, B (May 23-27) touches it on May 23.
    _era5(work, pd.date_range("2026-05-01", "2026-07-20"),
          cells=[((IY, IX), ("2026-05-19", "2026-05-23")), ((IY, IX + 1), ("2026-05-23", "2026-05-27"))])
    assert pipeline.detect_through(work, defs, "20260720", "20260501", quiet).empty


def test_events_sharing_kind_start_and_center_get_distinct_ids():
    row = dict(kind="rain", start="2026-07-01", lat=10.0, lon=20.0)
    cat = pd.DataFrame([row | dict(magnitude=1.0), row | dict(magnitude=5.0), row | dict(lat=11.0, magnitude=2.0)])
    assert pipeline._ids(cat).tolist() == ["R20260701N10.0E020.0a", "R20260701N10.0E020.0", "R20260701N11.0E020.0"]


def test_operational_steps_through_the_gap_and_writes_lists_cards_and_a_bulletin(tmp_path):
    work, defs = Work(tmp_path), _defs()
    _reference(work, defs)
    days = pd.date_range("2026-06-01", "2026-07-20")
    _era5(work, days, hot=[("2026-06-03", "2026-06-07"), ("2026-07-01", "2026-07-05")])
    _storylines(work, days, hot=[("2026-06-03", "2026-06-07"), ("2026-07-01", "2026-07-05")])
    res = pipeline.operational(work, defs, "20260720", "20260601", (1, 2), quiet, since="20260601")
    out = work.out(defs["name"])
    cat = pd.read_csv(out / "catalog.csv")
    assert cat.start.tolist() == ["2026-06-03", "2026-07-01"]          # the June event left the 60-day window
    assert res["bulletins"] == 1 and (out / "bulletin" / "bulletin_2026-06.nc").exists()        # no cdd in runs
    for eid in cat.id:
        m = pd.read_csv(out / "cards" / eid / "metrics.csv")
        ratio = m[(m.climate == "p2k") & (m.member == "ens") & (m.metric == "magnitude_ratio")].value.iloc[0]
        assert ratio > 1                                                # warmer run, stronger event
    assert pd.read_csv(out / "lists" / "2026-07" / "strongest.csv").id.tolist() == [cat.id.iloc[1]]


def test_card_waits_for_the_days_after_the_event(tmp_path):
    work, defs = Work(tmp_path), _defs()
    _reference(work, defs)
    days = pd.date_range("2026-06-25", "2026-07-08")
    _era5(work, days, hot=[("2026-07-01", "2026-07-05")])
    _storylines(work, days, hot=[("2026-07-01", "2026-07-05")])
    r = pd.Series(dict(id="H20260701N47.5E012.5", kind="heat", start="2026-07-01", end="2026-07-05",
                       peak="2026-07-03", status="closed"))
    assert not pipeline.card(work, defs, r, (1, 2), "20260708", "20260625", quiet)    # needs ERA5 to Jul 15


def test_zoom_build_waits_for_every_extract_then_writes(tmp_path):
    work, defs = Work(tmp_path), _defs()
    req = dict(id="H20260701N47.5E012.5", kind="heat", first="20260701", last="20260702", box=[10, 15, 45, 50])
    assert not pipeline.zoom_build(work, defs, req, (1, 2), quiet)
    for c in config.CLIMATES:
        for m in (1, 2):
            for d in ("20260701", "20260702"):
                p = work.zoom_extract(req["id"], c, m, d)
                p.parent.mkdir(parents=True, exist_ok=True)
                xr.Dataset({"tasmax": (("time", "lat", "lon"), np.full((1, 2, 2), 300.0 + m, "f4"))},
                           coords={"time": [pd.Timestamp(d)], "lat": [46, 47], "lon": [11, 12]}).to_netcdf(p)
    work.out(defs["name"], "cards", req["id"]).mkdir(parents=True)
    assert pipeline.zoom_build(work, defs, req, (1, 2), quiet)
    z = xr.open_dataset(work.out(defs["name"], "cards", req["id"], "zoom.nc"))
    assert float(z.tasmax_hist.mean()) == 301.5 and z.tasmax_p2k_members.sizes["member"] == 2
