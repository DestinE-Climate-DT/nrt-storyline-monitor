"""Daily storyline fields of one run, day by day, globally or over a box, on a regular grid.

Reads an FDB with fdb-read (the run's own FDB, or the databridge's, chosen by FDB_HOME or FDB5_CONFIG_FILE in the
environment), inside a container that has fdb-read and ecCodes; or reads through Polytope (--source polytope),
anywhere with a DESP token. Imports nothing beyond numpy, scipy, xarray and eccodes (plus polytope-client).

  python -m storyline_monitor.extract --experiment E --member M --first YYYYMMDD --last YYYYMMDD --out DIR
      [--grid 0.25] [--resolution high] [--expver 0001] [--keys k=v,...] [--cdd-dir DIR] [--box x0 x1 y0 y1]
      [--source fdb|polytope] [--address HOST]

Writes DIR/<YYYY>/<YYYYMMDD>.nc per complete day and skips days already written. A day with missing fields is not
written (the data are not there yet); the summary line names it. Exit 0 unless a read fails.
"""
import argparse
import datetime as dt
import json
import subprocess
import sys
import tempfile
import warnings
from pathlib import Path

import numpy as np
import xarray as xr

from storyline_monitor import CONTRACT_VERSION, __version__
from storyline_monitor.grid import Boxer, BoxGrid, Grid, OverlapMean

SOIL_DZ = np.array([0.07, 0.21, 0.72])                                   # layer 1-3 thickness (m), 0-1 m
H = "time=0000/to/2300/by/0100"
REQUESTS = {
    "t": (f"levtype=sfc,{H},param=167", 24), "pr": (f"levtype=sfc,{H},param=235055", 24),
    "td": (f"levtype=sfc,{H},param=168", 24), "ws": (f"levtype=sfc,{H},param=207", 24),
    "msl": (f"levtype=sfc,{H},param=151", 24),
    "z": ("levtype=pl,levelist=500,time=0000/0600/1200/1800,param=129", 4),
    "sm": ("levtype=sol,levelist=1/2/3,time=1200,param=260199", 3),
}
BOX_REQUESTS = ("t", "pr", "td", "ws", "msl", "sm")
DEFAULT_KEYS = "class=d1,dataset=climate-dt,activity=story-nudging,generation=2,model=ifs-fesom,stream=clte,type=fc"


def wetbulb(t, td):
    """Wet-bulb temperature (deg C) from 2 m temperature and dewpoint (K), Stull (2011)."""
    tc, tdc = t - 273.15, td - 273.15
    rh = 100 * np.exp(17.625 * tdc / (243.04 + tdc) - 17.625 * tc / (243.04 + tc))
    return (tc * np.arctan(0.151977 * np.sqrt(rh + 8.313659)) + np.arctan(tc + rh) - np.arctan(rh - 1.676331)
            + 0.00391838 * rh ** 1.5 * np.arctan(0.023101 * rh) - 4.686035)


class NoData(Exception):
    """The archive answered, and holds no such fields (yet)."""


def fdb_read(keys, day, req, grb):
    """One request for one day, from the FDB the environment points at, to the GRIB file grb."""
    rq = grb.with_suffix(".req")
    rq.write_text(f"retrieve,{keys},{req},date={day}\n")
    subprocess.run(["fdb-read", str(rq), str(grb)], check=True, capture_output=True)


def polytope_read(address):
    """The same request through Polytope (credentials: ~/.polytopeapirc)."""
    from polytope.api import Client

    client = Client(address=address, quiet=True)

    def read(keys, day, req, grb):
        r = dict(kv.split("=", 1) for kv in f"{keys},{req}".split(",")) | {"date": day}
        try:
            client.retrieve("destination-earth", r, str(grb))
        except Exception as e:                                          # noqa: BLE001  its errors carry the reason
            if "0 message" in str(e) or "No data" in str(e):
                raise NoData(str(e)) from None
            raise
    return read


def decode(grb):
    """GRIB file -> values (field, point), levels, (lat, lon)."""
    import eccodes

    if not grb.exists() or grb.stat().st_size == 0:
        return np.empty((0, 0), "float32"), np.array([]), None
    vals, lev, ll = [], [], None
    with open(grb, "rb") as f:
        while (h := eccodes.codes_grib_new_from_file(f)) is not None:
            v = eccodes.codes_get_values(h).astype("float32")
            if eccodes.codes_get(h, "bitmapPresent"):
                v[v == eccodes.codes_get(h, "missingValue")] = np.nan
            vals.append(v)
            lev.append(eccodes.codes_get(h, "level"))
            if ll is None:
                ll = eccodes.codes_get_array(h, "latitudes"), eccodes.codes_get_array(h, "longitudes")
            eccodes.codes_release(h)
    grb.unlink()
    return (np.array(vals), np.array(lev), ll) if vals else (np.empty((0, 0), "float32"), np.array([]), None)


def read_day(read, keys, day, reqs, tmp):
    """Every request of one day; a request the archive does not hold comes back empty."""
    out = {}
    for k, (rq, _) in reqs.items():
        grb = Path(tmp) / f"{k}.grb"
        try:
            read(keys, day, rq, grb)
        except NoData:
            grb.unlink(missing_ok=True)
        out[k] = decode(grb)
    return out


def reduce_day(f):
    """Raw fields of one day -> {name: (values (point,), units)}, the contract's variables."""
    out = {}
    if "t" in f:
        t = f["t"][0]
        out |= {"tasmax": (t.max(0), "K"), "tasmin": (t.min(0), "K"), "tas": (t.mean(0), "K")}
    if "td" in f:
        out["twmax"] = (wetbulb(f["t"][0], f["td"][0]).max(0).astype("float32"), "degC")
    if "pr" in f:
        pr = f["pr"][0]
        out |= {"pr": (pr.sum(0) * 3600.0, "mm day-1"), "prmax1h": (pr.max(0) * 3600.0, "mm h-1")}
    if "ws" in f:
        out["sfcWindmax"] = (f["ws"][0].max(0), "m s-1")
    if "msl" in f:
        msl = f["msl"][0]
        out |= {"psl": (msl.mean(0) / 100.0, "hPa"), "pslmin": (msl.min(0) / 100.0, "hPa")}
    if "z" in f:
        out["zg500"] = (f["z"][0].mean(0) / 9.80665, "m")
    if "sm" in f:
        sv, sl = f["sm"][0], f["sm"][1]
        out["mrsorz"] = ((sum(SOIL_DZ[k] * sv[sl == k + 1][0] for k in range(3)) / SOIL_DZ.sum()).astype("float32"),
                         "m3 m-3")
    return out


def cdd_day(cdd_dir, member, day, grid):
    """Cooling degree days of the energy application for one day on the grid, or None if absent."""
    d = dt.datetime.strptime(day, "%Y%m%d")
    files = sorted(Path(cdd_dir, f"member{member:02d}", f"{d:%Y}").glob(f"*/{d:%Y_%m_%d}_T00_00_cdd.nc"))
    if not files:
        return None
    with xr.open_dataset(files[0]) as ds:
        x = ds.cdd.values[0]
        return OverlapMean(grid, ds[ds.cdd.dims[-2]].values, ds[ds.cdd.dims[-1]].values)(x)


def days_between(first, last):
    d, e = dt.datetime.strptime(first, "%Y%m%d"), dt.datetime.strptime(last, "%Y%m%d")
    while d <= e:
        yield f"{d:%Y%m%d}"
        d += dt.timedelta(days=1)


def main(argv=None) -> int:
    warnings.filterwarnings("ignore", "invalid value")
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--experiment", required=True)
    p.add_argument("--member", type=int, required=True)
    p.add_argument("--first", required=True)
    p.add_argument("--last", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--grid", type=float, default=0.25)
    p.add_argument("--resolution", default="high", help="FDB resolution key: standard (nside 128) or high (nside 512)")
    p.add_argument("--expver", default="0001")
    p.add_argument("--keys", default=DEFAULT_KEYS)
    p.add_argument("--expid", default="")
    p.add_argument("--cdd-dir", type=Path)
    p.add_argument("--box", nargs=4, type=float, help="lon0 lon1 lat0 lat1, lon unwrapped (lon0 < lon1)")
    p.add_argument("--source", choices=("fdb", "polytope"), default="fdb")
    p.add_argument("--address", help="Polytope service")
    a = p.parse_args(argv)
    keys = f"{a.keys},experiment={a.experiment},realization={a.member},expver={a.expver},resolution={a.resolution}"
    grid = BoxGrid(a.grid, *a.box) if a.box else Grid(a.grid)
    read = polytope_read(a.address) if a.source == "polytope" else fdb_read
    a.out.mkdir(parents=True, exist_ok=True)
    reqs = {k: REQUESTS[k] for k in (BOX_REQUESTS if a.box else REQUESTS)}
    boxer, done, short = None, [], {}
    attrs = dict(experiment=a.experiment, member=a.member, expver=a.expver, expid=a.expid, source_resolution=a.resolution,
                 source=a.source, contract_version=CONTRACT_VERSION, monitor_version=__version__)
    for day in days_between(a.first, a.last):
        out = a.out / day[:4] / f"{day}.nc"
        if out.exists():
            continue
        with tempfile.TemporaryDirectory(dir=a.out) as tmp:
            try:
                f = read_day(read, keys, day, reqs, tmp)
            except Exception as e:                                      # noqa: BLE001  any failed read stops the run
                err = e.stderr.decode()[-300:] if isinstance(e, subprocess.CalledProcessError) else str(e)[-300:]
                print(json.dumps({"event": "read_failed", "day": day, "source": a.source, "error": err}), flush=True)
                return 4
        miss = [k for k, (_, n) in reqs.items() if len(f[k][0]) != n]
        if miss:
            short[day] = miss
            continue
        lat, lon = next(v[2] for v in f.values())
        if boxer is None:
            boxer = Boxer(grid, lat, lon)
        time = np.array([np.datetime64(f"{day[:4]}-{day[4:6]}-{day[6:]}", "ns")])
        data = {k: (("time", "lat", "lon"), boxer(v[None]), {"units": u}) for k, (v, u) in reduce_day(f).items()}
        if a.cdd_dir and not a.box:
            c = cdd_day(a.cdd_dir, a.member, day, grid)
            if c is not None:
                data["cdd"] = (("time", "lat", "lon"), c[None], {"units": "degC day"})
        info = {"grid": f"{grid.res} degree box", "box": grid.box} if a.box else {"grid": f"{grid.res} degree, {grid.cdo}"}
        ds = xr.Dataset(data, coords={"time": time, "lat": grid.lat, "lon": grid.lon}, attrs=attrs | info)
        out.parent.mkdir(parents=True, exist_ok=True)
        tmpf = out.with_suffix(".nc.part")
        ds.to_netcdf(tmpf, encoding={k: {"zlib": True, "complevel": 4} for k in ds.data_vars})
        tmpf.rename(out)
        done.append(day)
    print(json.dumps({"event": "extracted", "experiment": a.experiment, "member": a.member, "source": a.source,
                      "days": done, "incomplete": short}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
