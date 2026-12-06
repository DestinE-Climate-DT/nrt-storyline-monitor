"""The stages after extraction: detection, lists, cards, the zoom of featured events and the monthly bulletin.

operational() runs for each new day. An event is final once it can no longer grow (settle_days), and stays in the
catalog for good; its card waits until ERA5 and every storyline run hold the days around it.
"""
import json

import numpy as np
import pandas as pd
import xarray as xr

from storyline_monitor import bulletin as bl
from storyline_monitor import cards
from storyline_monitor.reference import load as load_reference
from storyline_monitor.regions import values
from storyline_monitor.config import CLIMATES
from storyline_monitor.detect import KINDS, detect, event_id, regional, strongest
from storyline_monitor.grid import BoxGrid
from storyline_monitor.io import Work, day_range, daystr, era5_window, storylines, thresholds_for

KIND_VARS = {"heat": ["tasmax", "tasmin"], "cold": ["tasmin", "tasmax"], "rain": ["pr"], "dry": ["pr"], "drought": ["mrsorz"],
             "cyclone": ["pslmin", "sfcWindmax"]}
ZOOM_VARS = {"heat": ["tasmax"], "cold": ["tasmin"], "rain": ["pr", "prmax1h"], "dry": ["pr"], "drought": ["mrsorz"],
             "cyclone": ["pslmin", "sfcWindmax", "pr"]}


def _months(start, end):
    return [m.strftime("%Y-%m") for m in pd.period_range(pd.Timestamp(start), pd.Timestamp(end), freq="M")]


def _write_csv(df, path):
    path.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(path, index=False)


def _footprint_save(path, lab, label, time):
    """An event's cells as (day offset, row, column); its days are contiguous, so only their range is kept."""
    it, iy, ix = np.nonzero(lab == label)
    np.savez_compressed(path, time=np.asarray(time)[it.min():it.max() + 1], it=(it - it.min()).astype("int32"),
                        iy=iy.astype("int32"), ix=ix.astype("int32"))


def footprint_on(path, time, shape):
    """A saved footprint as bool (time, lat, lon) on the given days."""
    f = np.load(path)
    days = f["time"]
    F = np.zeros((len(time),) + tuple(shape), bool)
    pos = pd.DatetimeIndex(time).get_indexer(pd.DatetimeIndex(days))
    ok = pos[f["it"]] >= 0
    F[pos[f["it"]][ok], f["iy"][ok], f["ix"][ok]] = True
    return F


def settle_days(defs, kind) -> int:
    """Days an event must keep from either end of its window to be final: a run of hot (cold) cells shorter than
    `min_days` may still become a spell and join it."""
    if kind not in ("heat", "cold"):
        return 0
    return max(max(values(defs, kind, "min_days")) - 2, 0)


def _ids(cat):
    """Event ids; where events share kind, start day and center, the weaker ones get a, b, ..."""
    base = pd.Series([event_id(r) for _, r in cat.iterrows()], index=cat.index, dtype=object)
    k = cat.assign(_id=base).sort_values("magnitude", ascending=False, kind="stable").groupby("_id").cumcount()
    return base + k.reindex(cat.index).map(lambda n: "" if n == 0 else chr(96 + n))


def detect_through(work: Work, defs: dict, through: str, record_start: str, log=print) -> pd.DataFrame:
    """Detect every kind over its lookback ending at `through`; add newly closed events to the catalog."""
    out = work.out(defs["name"])
    catf, openf, fpd = out / "catalog.csv", out / "open.csv", out / "footprints"
    fpd.mkdir(parents=True, exist_ok=True)
    catalog = pd.read_csv(catf) if catf.exists() else pd.DataFrame()
    known = set(catalog.id) if len(catalog) else set()
    th_all = load_reference(work, defs)
    new, still_open = [], []
    for kind in KINDS:
        start = max(pd.Timestamp(record_start), pd.Timestamp(through) - pd.Timedelta(days=defs["lookback_days"][kind] - 1))
        ds = era5_window(work, start, through, KIND_VARS[kind])
        th = thresholds_for(th_all, ds.time)
        cat, labels = detect(ds, th, defs, kinds=(kind,))
        margin = pd.Timedelta(days=settle_days(defs, kind))
        truncated = (pd.to_datetime(cat.start) <= start + margin) & (start > pd.Timestamp(record_start))
        is_open = pd.to_datetime(cat.end) >= pd.Timestamp(through) - margin
        cat = cat[~truncated].assign(status=np.where(is_open[~truncated], "open", "closed"),
                                     definitions=f"{defs['name']} v{defs['version']}", detected=daystr(through))
        cat = cat.assign(id=_ids(cat))
        for _, r in cat[cat.status == "closed"].iterrows():
            if r.id not in known:
                _footprint_save(fpd / f"{r.id}.npz", labels[kind], r.label, ds.time.values)
                new.append(r)
                known.add(r.id)
        still_open.append(cat[cat.status == "open"])
        log(f"{kind}: {len(cat)} events in {daystr(start)}..{through}, {int((cat.status == 'open').sum())} open")
        del ds, th, labels                                          # one kind's window in memory at a time
    if new:
        catalog = pd.concat([catalog, pd.DataFrame(new)], ignore_index=True)
        _write_csv(catalog.drop(columns=["label"], errors="ignore"), catf)
    _write_csv(pd.concat(still_open, ignore_index=True).drop(columns=["label"], errors="ignore"), openf)
    return pd.DataFrame(new)


def write_lists(work: Work, defs: dict, months) -> None:
    out = work.out(defs["name"])
    cat = pd.concat([pd.read_csv(p) for p in (out / "catalog.csv", out / "open.csv") if p.exists() and p.stat().st_size > 1],
                    ignore_index=True)
    if cat.empty:
        return
    cat["month"] = pd.to_datetime(cat.peak).dt.strftime("%Y-%m")
    L = defs["lists"]
    for m in months:
        c = cat[cat.month == m]
        d = out / "lists" / m
        _write_csv(strongest(c, L["strongest"]["n"]), d / "strongest.csv")
        if L.get("regional"):
            _write_csv(regional(c, L["regional"]["n_per_region"]), d / "regional.csv")
        if L.get("featured"):
            _write_csv(strongest(c, L["featured"]["n"]), d / "featured.csv")


def card(work: Work, defs: dict, r, members, through: str, record_start: str, log=print) -> bool:
    """Card data of one closed event, from 10 days before it (drought: its start) to 10 days after it, once ERA5
    and every storyline run hold those days; False while they do not."""
    d = work.out(defs["name"], "cards", r.id)
    if (d / "metrics.csv").exists():
        return True
    s = pd.Timestamp(r.start) - pd.Timedelta(days=0 if r.kind == "drought" else 10)
    s, e = max(s, pd.Timestamp(record_start)), pd.Timestamp(r.end) + pd.Timedelta(days=10)
    if e > pd.Timestamp(through):
        log(f"{r.id}: card waits for {daystr(e)}")
        return False
    obs = era5_window(work, s, e, cards.CARD_VARS)
    runs = storylines(work, s, e, cards.CARD_VARS, members)
    if any(np.isnan(runs[c].tasmax.values).all(axis=(2, 3)).any() for c in CLIMATES):
        log(f"{r.id}: storylines incomplete for {daystr(s)}..{daystr(e)}, card waits")
        return False
    th = thresholds_for(load_reference(work, defs), obs.time)
    F = footprint_on(work.out(defs["name"], "footprints", f"{r.id}.npz"), obs.time.values, (obs.lat.size, obs.lon.size))
    one = pd.DataFrame([r]).assign(event=r.id).reset_index(drop=True)
    rows, series, maps = cards.metrics(one, lambda i, x: F, obs, th, runs, defs)
    wet_mm = defs["dry"]["wet_day_mm"]
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(series).to_csv(d / "series.csv", index=False)
    pd.DataFrame(cards.track(r.id, r.kind, F, obs, th, wet_mm)).to_csv(d / "track.csv", index=False)
    cards.daily(r.id, r.kind, F, obs, runs, th, wet_mm).to_netcdf(d / "daily.nc", encoding={
        "era5": {"zlib": True}, "hist": {"zlib": True}, "cont": {"zlib": True}, "p2k": {"zlib": True},
        "footprint": {"zlib": True}})
    cards.crop(maps, obs.lat.values, obs.lon.values, [r.id]).to_netcdf(d / "maps.nc", encoding=cards.maps_encoding(maps))
    (d / "event.json").write_text(json.dumps({k: (str(v) if not isinstance(v, (int, float)) else v)
                                              for k, v in r.items()}, indent=1))
    pd.DataFrame(rows).to_csv(d / "metrics.csv", index=False)                   # last: marks the card complete
    log(f"{r.id}: card written")
    return True


def month_bulletin(work: Work, defs: dict, month: str, members, log=print) -> bool:
    """The month's bulletin; True when written now, False when it already exists."""
    out = work.out(defs["name"], "bulletin", f"bulletin_{month}.nc")
    if out.exists():
        return False
    days = day_range(f"{month}-01", pd.Timestamp(f"{month}-01") + pd.offsets.MonthEnd(0))
    obs = era5_window(work, days[0], days[-1], ["tasmax", "tasmin", "pr"])
    runs = storylines(work, days[0], days[-1], ["tasmax", "tasmin", "pr", "cdd"], members)
    th = thresholds_for(load_reference(work, defs), obs.time)
    w = np.cos(np.radians(obs.lat.values))[:, None] * np.ones(obs.lon.size)
    C = {c: (runs[c].cdd if "cdd" in runs[c] else runs[c].tasmax * np.nan) for c in CLIMATES}
    b, reg = bl.bulletin(month, obs, th, runs, C, w)
    out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(reg).to_csv(out.with_name(f"regions_{month}.csv"), index=False)
    b.to_netcdf(out, encoding=bl.encoding(b))
    log(f"bulletin {month} written")
    return True


def operational(work: Work, defs: dict, through: str, record_start: str, members=(1, 2, 3, 4, 5), log=print,
                since: str | None = None, step_days: int = 7) -> dict:
    """Everything new days up to `through` make possible, in steps of `step_days` from `since` (the first day not
    yet analyzed), so no event slips past its kind's lookback. Returns counts for the driver's log."""
    steps = pd.date_range(pd.Timestamp(since or through), pd.Timestamp(through), freq=f"{step_days}D")
    total = {}
    for t in [*steps[steps < pd.Timestamp(through)], pd.Timestamp(through)]:
        for k, v in _operational_day(work, defs, daystr(t), record_start, members, log).items():
            total[k] = total.get(k, 0) + v if k in ("new_events", "bulletins") else v     # cards: as of the last step
    return total


def _operational_day(work: Work, defs: dict, through: str, record_start: str, members, log) -> dict:
    new = detect_through(work, defs, through, record_start, log)
    months = _months(max(pd.Timestamp(record_start), pd.Timestamp(through) - pd.Timedelta(days=62)), through)
    write_lists(work, defs, months)
    done, waiting = 0, 0
    out = work.out(defs["name"])
    for m in months:
        f = out / "lists" / m / "strongest.csv"
        if not f.exists():
            continue
        for _, r in pd.read_csv(f).iterrows():
            if r.get("status") == "closed":
                ok = card(work, defs, r, members, through, record_start, log)
                done, waiting = done + ok, waiting + (not ok)
    bulletins = 0
    for m in months:                                                # whole months inside the record only
        first = pd.Timestamp(f"{m}-01")
        if first >= pd.Timestamp(record_start) and pd.Timestamp(through) >= first + pd.offsets.MonthEnd(0):
            bulletins += month_bulletin(work, defs, m, members, log)
    return {"new_events": len(new), "cards": done, "cards_waiting": waiting, "bulletins": bulletins}


# ---- zoom: featured events on a finer grid, from the storylines' own cells -------------------------------------

def zoom_window(defs, r):
    """Days and box of an event's zoom: its days padded, capped around the peak; its footprint plus a margin."""
    z = defs["zoom"]
    s = pd.Timestamp(r.start) - pd.Timedelta(days=z["pad_days"])
    e = pd.Timestamp(r.end) + pd.Timedelta(days=z["pad_days"])
    if (e - s).days + 1 > z["max_days"]:
        s = max(s, pd.Timestamp(r.peak) - pd.Timedelta(days=z["max_days"] // 2))
        e = s + pd.Timedelta(days=z["max_days"] - 1)
    return daystr(s), daystr(e)


def zoom_plan(work: Work, defs: dict, through: str | None = None) -> list:
    """Featured events whose card is done and whose zoom is not: id, first, last and box (lon0 lon1 lat0 lat1).
    Looks at the months up to two before `through`, or at every month without it."""
    from storyline_monitor.grid import Grid

    g, z, out = Grid(defs["grid"]), defs["zoom"], work.out(defs["name"])
    lists = out / "lists"
    months = (_months(pd.Timestamp(through) - pd.Timedelta(days=62), through) if through
              else sorted(p.name for p in lists.glob("*") if p.is_dir()))
    todo = []
    for m in months:
        f = lists / m / "featured.csv"
        if not f.exists():
            continue
        for _, r in pd.read_csv(f).iterrows():
            card_dir = out / "cards" / r.id
            if r.get("status") != "closed" or not (card_dir / "metrics.csv").exists() or (card_dir / "zoom.nc").exists():
                continue
            fp = np.load(out / "footprints" / f"{r.id}.npz")
            la, _, ulon = cards.crop_index(np.isin(np.arange(g.nlat * g.nlon), fp["iy"] * g.nlon + fp["ix"])
                                           .reshape(g.nlat, g.nlon), g.lat, g.lon, z["margin_deg"])
            first, last = zoom_window(defs, r)
            box = BoxGrid(z["grid"], ulon[0] - g.res / 2, ulon[-1] + g.res / 2,
                          g.lat[la[0]] - g.res / 2, g.lat[la[-1]] + g.res / 2).box
            todo.append(dict(id=r.id, kind=r.kind, first=first, last=last, box=box))
    return todo


def zoom_build(work: Work, defs: dict, req: dict, members, log=print) -> bool:
    """cards/<id>/zoom.nc from the zoom extracts; False while any run or day is missing."""
    days = day_range(req["first"], req["last"])
    paths = {(c, m, d): work.zoom_extract(req["id"], c, m, d) for c in CLIMATES for m in members for d in days}
    missing = [k for k, p in paths.items() if not p.exists()]
    if missing:
        log(f"{req['id']}: zoom waits for {len(missing)} extract file(s), first {missing[0]}")
        return False
    variables = ZOOM_VARS[req["kind"]]
    data = {}
    for c in CLIMATES:
        x = xr.concat([xr.concat([xr.open_dataset(paths[c, m, d])[variables] for d in days], "time") for m in members],
                      "member")
        for v in variables:
            data[f"{v}_{c}"] = x[v].mean("member").astype("float32")
            data[f"{v}_{c}_members"] = x[v].mean("time").astype("float32")
    ds = xr.Dataset(data).assign_coords(member=list(members))
    ds.attrs = {"event": req["id"], "kind": req["kind"], "grid": f"{defs['zoom']['grid']} degree box",
                "box": req["box"], "first": req["first"], "last": req["last"], "definitions": defs["name"]}
    out = work.out(defs["name"], "cards", req["id"], "zoom.nc")
    ds.to_netcdf(out.with_suffix(".part"), encoding={k: {"zlib": True, "complevel": 4} for k in ds.data_vars})
    out.with_suffix(".part").rename(out)
    log(f"{req['id']}: zoom written")
    return True
