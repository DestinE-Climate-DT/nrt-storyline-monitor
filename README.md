# nrt-storyline-monitor

Daily event monitor for the near-real-time (NRT) IFS-FESOM storylines: which extremes happened, and
how the historical, counterfactual and +2 K storylines saw them.

Each day, `nrt_monitor.sh` reads the newest storyline days from the FDB, reduces them to daily fields on
a regular grid, adds the same days of ERA5, detects heat waves, cold spells, extreme rain, dry spells, droughts and
tropical cyclones in ERA5, and writes:

- `catalog.csv`: every closed event, with a stable id (`H20260706N48.5E10.5` and so on), and `open.csv`
  for events still going on;
- per month, `lists/<YYYY-MM>/strongest.csv`, `regional.csv` (the strongest of each kind in each AR6
  region) and `featured.csv`;
- `cards/<id>/`: for each listed event, its series, maps and metrics in all 15 runs (3 climates x 5
  members) next to ERA5;
- `bulletin/bulletin_<YYYY-MM>.nc` once a month is complete.

## Status

`0.1.0.dev0`, not released. The command line, the exit codes, the keys of `nrt_monitor.conf` and the
extract contract ([docs/contract.md](docs/contract.md)) may change before `1.0.0`.

Not there yet:

- The 0.1 degree zoom of featured events (`zoom` in `definitions/base.yml`): `zoom-plan` and `zoom` exist, the
  driver does not call them yet.
- Model data from the databridge or Polytope when the FDB is not reachable.
- Rotation of the per-run logs and `events.jsonl`.

## How it runs

```
            daily tick (after each storyline day is checked)
                              |
                       nrt_monitor.sh  ------------------- analysis site (ERA5 pool, or the CDS)
                              |  ssh, bash -s
                   nrt_monitor_extract.sh  --------------- FDB host, in a container with fdb-read
                              |  rsync back
       extract/<climate>/r<member>/YYYY/YYYYMMDD.nc   (contract v1, validated)
                              |
   era5/ -> detect over each kind's lookback -> catalog, lists, cards, bulletin
```

Extraction moves each climate forward on its own, at most `NRT_MAX_DAYS_PER_RUN` days per run. The
analysis moves only as far as all three climates have come, and covers every day since it last ran.

## Install

```bash
git clone <this repo> "$ROOT" && cd "$ROOT"
./nrt_monitor_setup.sh --site levante                  # analysis site
cp experiments.yml.example experiments.yml             # fill in the three storylines
$EDITOR nrt_monitor.conf                               # NRT_RECORD_START, NRT_EXPERIMENTS, NRT_FDB_*
./nrt_monitor_check.sh
```

On the FDB host, a second clone with `./nrt_monitor_setup.sh --site mn5 --extract-only`. The one-off
reference build and the site values are in [docs/deployment.md](docs/deployment.md).

## Use

```bash
nrt_monitor.sh [--plan] [--config FILE] [--profile P] [--climate hist|cont|p2k]...
               [--through YYYYMMDD] [--expid ID] [--no-extract]
```

| Exit | Meaning |
|---|---|
| 0 | new days extracted or analyzed; with `--plan`, there is something to do |
| 1 | bad arguments |
| 3 | config, site, experiments file, reference or a source missing or not supported |
| 4 | a stage failed |
| 5 | an extracted file breaks the contract |
| 6 | a transfer from the FDB host failed |
| 10 | nothing to do, inputs not complete yet, or a run already in progress |

Every run appends `start` and `end` lines, and one line per stage, to `work/logs/events.jsonl`, and
keeps a log per run (an idle run leaves none).

## Definitions

`definitions/base.yml` fixes the reference period, every threshold and the list sizes; each grid profile
(`1deg`, `0.5deg`, `0.25deg`, `0.1deg`) extends it. Products name the profile and its version.
[docs/definitions.md](docs/definitions.md) explains each value, and
[docs/regional-references.md](docs/regional-references.md) the sources of the regional definitions.
`python -m storyline_monitor backtest` checks, optionally, that detection finds a list of known events.

## Tests

```bash
pixi run test                    # Python: grid, detection, regions, contract, pipeline, ERA5, back-test
bats tests/                      # driver: exit codes, lock, remote extraction, contract gate, analysis call
```

## License

Apache-2.0, see [LICENSE](LICENSE).
