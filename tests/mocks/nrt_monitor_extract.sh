#!/usr/bin/env bash
# Mock extractor: one contract file per day in --out, or a breach (MOCK_BAD_UNITS) or a failed read (MOCK_EXTRACT_RC).
[ -z "${MOCK_EXTRACT_RC:-}" ] || exit "${MOCK_EXTRACT_RC}"
[ -z "${MOCK_ARGV:-}" ] || printf '%s\n' "$@" >>"${MOCK_ARGV}"
while [ $# -gt 0 ]; do
    case $1 in
    --first) first=$2 ;;
    --last) last=$2 ;;
    --out) out=$2 ;;
    --grid) grid=$2 ;;
    esac
    shift 2 || break
done
PATH=${MOCK_ENV}/bin:${PATH} python - "${first}" "${last}" "${out}" "${grid}" <<'PY'
import os, sys
import numpy as np, pandas as pd, xarray as xr
from storyline_monitor import contract, grid
first, last, out, res = sys.argv[1:]
g = grid.Grid(float(res))
vals = {"tasmax": 300, "tasmin": 290, "tas": 295, "twmax": 20, "pr": 1, "prmax1h": 0.5, "sfcWindmax": 10,
        "psl": 1010, "pslmin": 1005, "zg500": 5600, "mrsorz": 0.3}
for t in pd.date_range(first, last):
    ds = xr.Dataset({v: (("time", "lat", "lon"), np.full((1, g.nlat, g.nlon), x, "float32"),
                         {"units": contract.VARIABLES[v]}) for v, x in vals.items()},
                    coords={"time": [t], "lat": g.lat, "lon": g.lon}, attrs={"contract_version": "1"})
    if os.environ.get("MOCK_BAD_UNITS"):
        ds["pr"].attrs["units"] = "m"
    p = os.path.join(out, t.strftime("%Y"), t.strftime("%Y%m%d") + ".nc")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    ds.to_netcdf(p)
PY
