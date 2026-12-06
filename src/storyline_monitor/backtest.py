"""Back-test: whether detection on ERA5 finds a list of known events.

The events file is a CSV with columns name, kind, start, end, lon0, lon1, lat0, lat1 (a box in degrees; lon0 > lon1
crosses the dateline). Each event is detected again over its kind's lookback before it and `pad_days` after it.
"""
from pathlib import Path

import numpy as np
import pandas as pd

from storyline_monitor import plot
from storyline_monitor.detect import KINDS, detect, event_id
from storyline_monitor.io import Work, era5_window, thresholds_for
from storyline_monitor.pipeline import KIND_VARS
from storyline_monitor.reference import load as load_reference

COLUMNS = ["name", "kind", "start", "end", "status", "events", "id", "det_start", "det_end", "peak", "days",
           "magnitude", "rules"]


def in_box(lat, lon, box):
    """(lat, lon) bool of the cells inside lon0 lon1 lat0 lat1."""
    lon0, lon1, lat0, lat1 = box
    east = ((np.asarray(lon) - lon0) % 360) <= ((lon1 - lon0) % 360)
    return ((np.asarray(lat) >= lat0) & (np.asarray(lat) <= lat1))[:, None] & east[None, :]


def match(cat, lab, time, lat, lon, ev):
    """Detected events of ev's kind with cells in its box on any of its days, strongest first."""
    days = (time >= np.datetime64(pd.Timestamp(ev.start))) & (time <= np.datetime64(pd.Timestamp(ev.end)))
    hit = np.unique(lab[days][:, in_box(lat, lon, (ev.lon0, ev.lon1, ev.lat0, ev.lat1))])
    return cat[cat.label.isin(hit[hit > 0])].sort_values("magnitude", ascending=False)


def run(work: Work, defs: dict, events: pd.DataFrame, pad_days: int = 5, figures=None, log=print) -> pd.DataFrame:
    """One row per known event: found, missed or no-era5, how many detected events touch it, the strongest.
    figures: a directory for a figure of each event found."""
    th_all = load_reference(work, defs)
    rows = []
    for ev in events.itertuples():
        if ev.kind not in KINDS:
            raise ValueError(f"{ev.name}: unknown kind {ev.kind}")
        row = dict(name=ev.name, kind=ev.kind, start=ev.start, end=ev.end, status="missed", events=0)
        try:
            ds = era5_window(work, pd.Timestamp(ev.start) - pd.Timedelta(days=defs["lookback_days"][ev.kind]),
                             pd.Timestamp(ev.end) + pd.Timedelta(days=pad_days), KIND_VARS[ev.kind])
        except FileNotFoundError as e:
            log(f"{ev.name}: {e}")
            rows.append(row | dict(status="no-era5"))
            continue
        th = thresholds_for(th_all, ds.time)
        cat, labels = detect(ds, th, defs, kinds=(ev.kind,))
        m = match(cat, labels[ev.kind], ds.time.values, ds.lat.values, ds.lon.values, ev)
        if len(m):
            b = m.iloc[0]
            row |= dict(status="found", events=len(m), id=event_id(b), det_start=b.start, det_end=b.end, peak=b.peak,
                        days=b.days, magnitude=b.magnitude, rules=b.rules)
            if figures:
                plot.event(ev.kind, labels[ev.kind] == b.label, ds, th, defs["dry"]["wet_day_mm"], b.peak, ev.name,
                           Path(figures) / f"{ev.name}.png")
        log(f"{ev.name}: {row['status']}")
        rows.append(row)
    return pd.DataFrame(rows, columns=COLUMNS)
