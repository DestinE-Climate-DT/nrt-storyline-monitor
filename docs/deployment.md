# Deployment

Two clones: one on the analysis site, next to ERA5, and one on the FDB host, which only runs the
extractor inside a container. `NRT_SIF` names it: any image with `fdb-read`, ecCodes, numpy, scipy and
xarray, such as the AQUA container (`<containers>/aqua/aqua_<version>.sif`). The GSV containers the workflow
runs its FDB jobs in have no scipy. `./nrt_monitor_check.sh --extract-only` checks that it has all of them.

| Role | Site | Path | Setup |
|---|---|---|---|
| analysis | `levante` | a project directory under `/work` | `./nrt_monitor_setup.sh --site levante` (ERA5 from the pool) |
| analysis | `lumi` | a project directory under `/scratch` | `./nrt_monitor_setup.sh --site lumi` (ERA5 from the CDS) |
| extract | `mn5` | a project directory under `/gpfs/projects` | `./nrt_monitor_setup.sh --site mn5 --extract-only` |

The analysis clone reaches the FDB host with `ssh` in batch mode, so its account needs a key the FDB
host accepts without a prompt. `NRT_FDB_CLONE` is the extract clone's path, `NRT_FDB_WORK` a
directory there for the extracts before they are pulled back.

## ERA5 where there is no pool: the CDS route

On a site without a DKRZ-style ERA5 pool (LUMI), set `NRT_ERA5_SOURCE=cds` (the `lumi` site's
default). Each day takes three requests to `reanalysis-era5-complete` on the native N320 grid,
sent one after the other, since CDS suspends accounts that submit in parallel:

| Request | Fields | Becomes |
|---|---|---|
| surface analyses, 00-23 UTC | 2 m temperature and dew point, 10 m wind, mean sea-level pressure, soil water layers 1-3 | hourly files, and daily means for the soil layers |
| surface forecasts, the 18 UTC run of the day before and the day's 06 and 18 UTC runs, steps 1-12 | total precipitation | hourly accumulations valid 00-23 UTC |
| pressure-level analyses, 500 hPa, 00-23 UTC | geopotential | daily mean |

Each answer is split by parameter, its field count checked, and renamed into the pool's layout
under `NRT_ERA5_DIR` (default `era5-cache/` in the clone), so the daily step is the same code on
both routes. About 300 MB a day; `NRT_ERA5_KEEP=0` drops a day's downloads once its daily file is
written.

You need a CDS Personal Access Token in `~/.cdsapirc`:

```
url: https://cds.climate.copernicus.eu/api
key: <token>
```

and the licence accepted on the `reanalysis-era5-complete` dataset page, which is separate from
the general CDS terms. Without it every request fails with `403 required licences not accepted`.

The reference needs 30 years of hourly ERA5, too much to download: build it on a pool site and
copy `work/reference/thresholds_<profile>.nc` across.

## The reference, once per profile

The thresholds come from 30 years of ERA5 on the profile's grid. Build them once, on the analysis
site, in the background:

```bash
eval "$(pixi shell-hook)"; export PYTHONPATH=$PWD/src
nohup nice -n 10 python -m storyline_monitor era5-clim --work work --profile 0.25deg </dev/null >era5-clim.log 2>&1 &
# then
nohup nice -n 10 python -m storyline_monitor reference --work work --profile 0.25deg </dev/null >reference.log 2>&1 &
```

Both resume where they stopped: `era5-clim` skips finished years, `reference` finished latitude bands. The daily
runs only read the reference; it is built again only when a setting it depends on changes (the years, the
windows, a percentile, the wet-day amount, the grid), and the monitor refuses one built from other settings.

The `0.1deg` profile is for zooms and regional runs: its global reference needs about 1.4 TB of daily ERA5.

At `0.25deg` each daily run detects every kind again over its lookback, one kind at a time; drought (400 days)
and dry spells (240 days) are the largest, at about 4 to 5 GB each on synthetic data. Give the analysis node
8 GB.

## The daily tick

The monitor runs after each new storyline day has been simulated and checked, from the same daily
trigger as the forcing:

```bash
nrt_monitor.sh --expid <expid> --climate hist --through <YYYYMMDD>
```

A tick that finds nothing to do exits 10, and a tick that finds a run in progress exits 10 as well,
so the trigger may call it as often as it likes.
