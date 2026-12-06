# Extract contract, version 1

One file per run and day: `extract/<climate>/r<member>/<YYYY>/<YYYYMMDD>.nc`, written by
`storyline_monitor.extract` and read by every later stage. `nrt_monitor.sh` checks every new file with
`python -m storyline_monitor validate` and stops with exit 5 on any breach.

Grid: the profile's regular grid (`definitions/<profile>.yml`, `grid`), CDO `rNxM` layout, cell centers,
latitude ascending from the south, longitude from 0 east. Dimensions `time` (1), `lat`, `lon`.

| Variable | Units | Daily reduction of the hourly fields | Valid range |
|---|---|---|---|
| `tasmax` | K | maximum of 2 m temperature | 150 to 350 |
| `tasmin` | K | minimum of 2 m temperature | 150 to 350 |
| `tas` | K | mean of 2 m temperature | 150 to 350 |
| `twmax` | degC | maximum of the wet-bulb temperature (Stull 2011) from 2 m temperature and dew point | -90 to 45 |
| `pr` | mm day-1 | total precipitation | 0 to 2000 |
| `prmax1h` | mm h-1 | largest hourly precipitation | 0 to 500 |
| `sfcWindmax` | m s-1 | maximum 10 m wind speed | 0 to 120 |
| `psl` | hPa | mean sea-level pressure | 850 to 1100 |
| `pslmin` | hPa | minimum sea-level pressure | 850 to 1100 |
| `zg500` | m | mean 500 hPa geopotential height, of the four 6-hourly fields (ERA5: of 24 hourly) | 4000 to 6500 |
| `mrsorz` | m3 m-3 | root-zone soil moisture, the layers weighted 0.07, 0.21, 0.72 | 0 to 1 |

`mrsorz` is NaN over ocean; every other variable must have at least one finite value. Optional: `cdd`
(cooling degree days of the run's energy indicators), when `cdd_dir` is set in `experiments.yml`.

Attributes: `contract_version` (`"1"`, required), `monitor_version`, and the experiment, member and FDB keys.

A day whose hourly fields are incomplete is not written; the extractor lists it and the next run
tries again. A change to a variable, a unit or a reduction is a new contract version.
