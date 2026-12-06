"""ERA5 daily fields on the detection grid, from a DKRZ-style pool (final ERA5 where present, else ERA5T), or from
the CDS into a cache with the pool's layout.

The same quantities as the storyline extract: tasmax, tasmin, tas, twmax, pr, prmax1h, sfcWindmax, psl, pslmin,
zg500, mrsorz per day; for the reference years tasmax, tasmin, pr, zg500 and mrsorz. Each output is written to a
temporary name and renamed, so an existing file is always complete. A day is never rewritten, so the events found
in it stay put; its `era5_stream` attribute says whether it came from final ERA5, from ERA5T or from the CDS.
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pandas as pd

from storyline_monitor.grid import Grid

# Stull (2011) wet-bulb temperature (deg C) from var167 and var168 (K)
TW = ("_tc=var167-273.15;_td=var168-273.15;_rh=100*exp(17.625*_td/(243.04+_td)-17.625*_tc/(243.04+_tc));"
      "tw=_tc*atan(0.151977*sqrt(_rh+8.313659))+atan(_tc+_rh)-atan(_rh-1.676331)"
      "+0.00391838*_rh^1.5*atan(0.023101*_rh)-4.686035;")
SM = "mrsorz=(0.07*var39+0.21*var40+0.72*var41);"


class Pool:
    stream = "ERA5"

    def __init__(self, root="/pool/data/ERA5", cdo="cdo"):
        self.root, self.cdo = Path(root), cdo

    def pick(self, lt, kind, freq, param, tag) -> str:
        """Final ERA5 if present, else ERA5T (and the stream becomes ERA5T)."""
        f = self.root / "E5" / lt / kind / freq / param / f"E5{lt}{tag}_{param}.grb"
        if not (f.exists() and f.stat().st_size > 0):
            f = self.root / "ET" / lt / kind / freq / param / f"ET{lt}{tag}_{param}.grb"
            self.stream = "ERA5T"
        return str(f)

    def hourly(self, kind, param, day) -> str:
        hh = "12" if kind == "fc" else "00"
        return self.pick("sf", kind, "1H", param, f"{hh}_1H_{day}")

    def daily(self, lt, param, month, day=None) -> str:
        return self.pick(lt, "an", "1D", param, f"00_1D_{month}")


class CdsPool(Pool):
    """ERA5 from the CDS (reanalysis-era5-complete, native N320), one day at a time, cached in the pool's layout.

    The files match the pool's: hourly analyses and hourly precipitation valid 00-23 UTC, and daily means of the
    24 analyses as 1D files, here one file per day.
    """
    AN_1H = ("165", "166", "167", "168", "151")
    stream = "CDS"
    AN_1D = ("039", "040", "041")

    def __init__(self, root, cdo="cdo", client=None):
        super().__init__(root, cdo)
        self._client = client

    def pick(self, lt, kind, freq, param, tag) -> str:
        return str(self.root / "E5" / lt / kind / freq / param / f"E5{lt}{tag}_{param}.grb")

    def hourly(self, kind, param, day) -> str:
        self.fetch(day)
        return super().hourly(kind, param, day)

    def daily(self, lt, param, month, day=None) -> str:
        if day is None:
            raise RuntimeError("the CDS route serves single days: build the reference where an ERA5 pool is, and copy it")
        self.fetch(day)
        return self.pick(lt, "an", "1D", param, f"00_1D_{day}")

    def targets(self, day) -> dict:
        t = {self.pick("sf", "an", "1H", p, f"00_1H_{day}"): ("an", p, False) for p in self.AN_1H}
        t |= {self.pick("sf", "an", "1D", p, f"00_1D_{day}"): ("an", p, True) for p in self.AN_1D}
        t[self.pick("sf", "fc", "1H", "228", f"12_1H_{day}")] = ("fc", "228", False)
        t[self.pick("pl", "an", "1D", "129", f"00_1D_{day}")] = ("pl", "129", True)
        return t

    def drop(self, day) -> None:
        for f in self.targets(day):
            Path(f).unlink(missing_ok=True)

    def client(self):
        if self._client is None:
            import cdsapi
            self._client = cdsapi.Client(quiet=True, progress=False)
        return self._client

    def fetch(self, day) -> None:
        """The day's three requests, one after the other (CDS suspends accounts that submit in parallel)."""
        tg = self.targets(day)
        if all(Path(f).exists() for f in tg):
            return
        d = pd.Timestamp(day)
        hours = "/".join(f"{h:02d}:00:00" for h in range(24))
        base = {"class": "ea", "stream": "oper", "format": "grib"}
        requests = {
            "an": dict(base, type="an", levtype="sfc", date=day, time=hours,
                       param="/".join(str(int(p)) for p in self.AN_1H + self.AN_1D)),
            # Hourly precipitation valid 00-23 UTC: the 18 UTC run of the day before, the day's 06 and 18 UTC runs.
            "fc": dict(base, type="fc", levtype="sfc", date=f"{d - pd.Timedelta(days=1):%Y-%m-%d}/{day}",
                       time="06:00:00/18:00:00", step="/".join(str(s) for s in range(1, 13)), param="228"),
            "pl": dict(base, type="an", levtype="pl", levelist="500", date=day, time=hours, param="129", grid="N320"),
        }
        self.root.mkdir(parents=True, exist_ok=True)
        t = Path(tempfile.mkdtemp(prefix=f".cds-{day}-", dir=self.root))
        try:
            for name, req in requests.items():
                raw = t / f"{name}.grb"
                self.client().retrieve("reanalysis-era5-complete", req, str(raw))
                if name == "fc":
                    _run([self.cdo, "-s", f"-seldate,{day}", str(raw), str(t / "fc_day.grb")])
                    raw = t / "fc_day.grb"
                for f, (src, p, mean) in tg.items():
                    if src != name or Path(f).exists():
                        continue
                    part = t / f"{p}.grb"
                    subprocess.run(["grib_copy", "-w", f"paramId={int(p)}", str(raw), str(part)], check=True)
                    n = _count(part)
                    if n != 24:
                        raise RuntimeError(f"CDS returned {n} fields of param {p} for {day}, not 24")
                    if mean:
                        _run([self.cdo, "-s", "-daymean", str(part), str(t / f"{p}_1D.grb")])
                        part = t / f"{p}_1D.grb"
                    Path(f).parent.mkdir(parents=True, exist_ok=True)
                    os.replace(part, f)
        finally:
            shutil.rmtree(t, ignore_errors=True)


def _count(path) -> int:
    if not (path.exists() and path.stat().st_size):
        return 0
    return int(subprocess.run(["grib_count", str(path)], check=True, capture_output=True, text=True).stdout)


def _run(args):
    r = subprocess.run(args, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"cdo failed: {' '.join(args[:6])} ...\n{r.stderr[-800:]}")


def _cdo(pool, grid, out, *ops):
    _run([pool.cdo, "-s", "-f", "nc4", "-z", "zip_4", f"-remapcon,{grid.cdo}", "-setgridtype,regular", *ops, str(out)])


def _merge(pool, parts, out, *pre):
    tmp = Path(str(out) + ".part")
    _run([pool.cdo, "-s", "-f", "nc4", "-z", "zip_4", *pre, "-merge", "[", *parts, "]", str(tmp)])
    tmp.rename(out)


def day(pool: Pool, grid: Grid, day_: str, out: Path) -> Path:
    """One day, every quantity, to out."""
    if out.exists():
        return out
    d = pd.Timestamp(day_)
    iso, month = f"{d:%Y-%m-%d}", f"{d:%Y-%m}"
    pool.stream = type(pool).stream
    out.parent.mkdir(parents=True, exist_ok=True)
    t = Path(tempfile.mkdtemp(dir=out.parent))
    try:
        h = lambda k, p: pool.hourly(k, p, iso)
        _cdo(pool, grid, t / "tasmax.nc", "-daymax", h("an", "167"))
        _cdo(pool, grid, t / "tasmin.nc", "-daymin", h("an", "167"))
        _cdo(pool, grid, t / "tas.nc", "-daymean", h("an", "167"))
        _cdo(pool, grid, t / "twmax.nc", "-daymax", f"-expr,{TW}", "-merge", "[", h("an", "167"), h("an", "168"), "]")
        _cdo(pool, grid, t / "sfcWindmax.nc", "-daymax", "-expr,ws=sqrt(var165^2+var166^2);",
             "-merge", "[", h("an", "165"), h("an", "166"), "]")
        _cdo(pool, grid, t / "psl.nc", "-daymean", h("an", "151"))
        _cdo(pool, grid, t / "pslmin.nc", "-daymin", h("an", "151"))
        _cdo(pool, grid, t / "pr.nc", "-daysum", h("fc", "228"))
        _cdo(pool, grid, t / "prmax1h.nc", "-daymax", h("fc", "228"))
        _cdo(pool, grid, t / "zg500.nc", "-sellevel,50000", f"-seldate,{iso}", pool.daily("pl", "129", month, iso))
        soil = [x for p in ("039", "040", "041") for x in (f"-seldate,{iso}", pool.daily("sf", p, month, iso))]
        _cdo(pool, grid, t / "mrsorz.nc", f"-expr,{SM}", "-merge", "[", *soil, "]")
        _merge(pool, ["-setname,tasmax", str(t / "tasmax.nc"), "-setname,tasmin", str(t / "tasmin.nc"),
                      "-setname,tas", str(t / "tas.nc"), "-setname,twmax", str(t / "twmax.nc"),
                      "-setname,sfcWindmax", str(t / "sfcWindmax.nc"), "-setname,psl", "-divc,100", str(t / "psl.nc"),
                      "-setname,pslmin", "-divc,100", str(t / "pslmin.nc"), "-setname,pr", "-mulc,1000", str(t / "pr.nc"),
                      "-setname,prmax1h", "-mulc,1000", str(t / "prmax1h.nc"),
                      "-setname,zg500", "-divc,9.80665", str(t / "zg500.nc"), str(t / "mrsorz.nc")], out,
               f"-setattribute,era5_stream={pool.stream}")
    finally:
        shutil.rmtree(t, ignore_errors=True)
    return out


def clim_year(pool: Pool, grid: Grid, year: int, out: Path) -> Path:
    """The reference quantities of one year (daily), to out."""
    if out.exists():
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    t = Path(tempfile.mkdtemp(dir=out.parent))
    try:
        for mo in range(1, 13):
            m = f"{year}-{mo:02d}"
            days = [f"{x:%Y-%m-%d}" for x in pd.date_range(f"{m}-01", periods=pd.Timestamp(f"{m}-01").days_in_month)]
            tx = ["-mergetime", "[", *[pool.hourly("an", "167", d) for d in days], "]"]
            _cdo(pool, grid, t / f"tx_{mo:02d}.nc", "-daymax", *tx)
            _cdo(pool, grid, t / f"tn_{mo:02d}.nc", "-daymin", *tx)
            _cdo(pool, grid, t / f"pr_{mo:02d}.nc", "-daysum", "-mergetime", "[",
                 *[pool.hourly("fc", "228", d) for d in days], "]")
            _cdo(pool, grid, t / f"z_{mo:02d}.nc", "-sellevel,50000", pool.daily("pl", "129", m))
            _cdo(pool, grid, t / f"sm_{mo:02d}.nc", f"-expr,{SM}", "-merge", "[",
                 *[pool.daily("sf", p, m) for p in ("039", "040", "041")], "]")
        g = lambda pre: [str(p) for p in sorted(t.glob(f"{pre}_*.nc"))]
        _merge(pool, ["-setname,tasmax", "-mergetime", "[", *g("tx"), "]", "-setname,tasmin", "-mergetime", "[", *g("tn"), "]",
                      "-setname,pr", "-mulc,1000", "-mergetime", "[", *g("pr"), "]",
                      "-setname,zg500", "-divc,9.80665", "-mergetime", "[", *g("z"), "]",
                      "-mergetime", "[", *g("sm"), "]"], out)
    finally:
        shutil.rmtree(t, ignore_errors=True)
    return out
