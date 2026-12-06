"""ERA5 from the CDS: requests, splitting and the pool layout, against a fake CDS."""
import shutil
import subprocess
from pathlib import Path

import pytest

from storyline_monitor import era5

pytestmark = pytest.mark.skipif(not (shutil.which("grib_set") and shutil.which("cdo")), reason="needs ecCodes and CDO")


def _sample(lev):
    out = subprocess.run(["codes_info", "-s"], capture_output=True, text=True).stdout.strip()
    return Path(out) / f"regular_ll_{lev}_grib1.tmpl"


class FakeCds:
    """Answers a reanalysis-era5-complete request with every field it names, on a tiny grid."""

    def __init__(self):
        self.requests = []

    def retrieve(self, name, req, target):
        self.requests.append(req)
        lev = "pl" if req["levtype"] == "pl" else "sfc"
        parts, k = [], 0
        for date in req["date"].split("/"):
            for time in req["time"].split("/"):
                for step in req.get("step", "0").split("/"):
                    for p in req["param"].split("/"):
                        f = Path(target).with_suffix(f".{k}")
                        s = f"paramId={p},dataDate={date.replace('-', '')},dataTime={time[:2]}00"
                        if req["type"] == "fc":
                            s += f",stepType=accum,startStep={int(step) - 1},endStep={step}"
                        if lev == "pl":
                            s += ",level=500"
                        subprocess.run(["grib_set", "-s", s, str(_sample(lev)), str(f)], check=True)
                        parts.append(f)
                        k += 1
        with open(target, "wb") as o:
            for f in parts:
                o.write(f.read_bytes())
                f.unlink()


def test_cds_day_fills_the_pool_layout(tmp_path):
    fake = FakeCds()
    pool = era5.CdsPool(tmp_path, client=fake)
    day = "2026-07-01"
    assert pool.hourly("an", "167", day).endswith("E5/sf/an/1H/167/E5sf00_1H_2026-07-01_167.grb")
    assert len(fake.requests) == 3
    for f in pool.targets(day):
        assert Path(f).exists()
    n = lambda f: int(subprocess.run(["grib_count", f], capture_output=True, text=True).stdout)
    assert n(pool.hourly("fc", "228", day)) == 24
    assert n(pool.daily("pl", "129", "2026-07", day)) == 1
    stamps = subprocess.run(["cdo", "-s", "showtimestamp", pool.hourly("fc", "228", day)],
                            capture_output=True, text=True).stdout.split()
    assert stamps[0] == "2026-07-01T00:00:00" and stamps[-1] == "2026-07-01T23:00:00"
    assert fake.requests[1]["date"] == "2026-06-30/2026-07-01"
    pool.hourly("an", "151", day)
    assert len(fake.requests) == 3                                  # cached: no second download
    pool.drop(day)
    assert not any(Path(f).exists() for f in pool.targets(day))
    assert not list(tmp_path.glob(".cds-*"))


def test_cds_refuses_months():
    with pytest.raises(RuntimeError, match="single days"):
        era5.CdsPool("/nowhere").daily("pl", "129", "2026-07")


def test_cds_short_answer_fails_and_leaves_nothing(tmp_path):
    class Short(FakeCds):
        def retrieve(self, name, req, target):
            req = dict(req, time="00:00:00/01:00:00") if req["type"] == "an" else req
            super().retrieve(name, req, target)

    with pytest.raises(RuntimeError, match="not 24"):
        era5.CdsPool(tmp_path, client=Short()).fetch("2026-07-01")
    assert not list(tmp_path.rglob("*.grb"))


def test_pool_marks_a_day_from_era5t(tmp_path):
    pool = era5.Pool(tmp_path)
    final = tmp_path / "E5" / "sf" / "an" / "1H" / "167" / "E5sf00_1H_2026-07-01_167.grb"
    final.parent.mkdir(parents=True)
    final.write_bytes(b"x")
    pool.hourly("an", "167", "2026-07-01")
    assert pool.stream == "ERA5"
    assert "/ET/" in pool.hourly("an", "167", "2026-07-02") and pool.stream == "ERA5T"
