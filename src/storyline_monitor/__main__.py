"""python -m storyline_monitor <command> ...: the stages the driver calls, one command each.

  era5        --work W --profile P --first D --last D [--pool DIR] [--source pool|cds] [--no-keep]
                                                                     ERA5 days on the profile's grid
  era5-clim   --work W --profile P [--years Y0 Y1] [--pool DIR]      the reference years
  reference   --work W --profile P                                   thresholds and layer maps (resumes by band)
  regions     --work W --profile P [--layers L ...]                  thresholds summarized per region and month
  run         --work W --profile P --through D --record-start D [--since D]
                                                                     new days: events, lists, cards, bulletin
  zoom-plan   --work W --profile P --through D                       featured events still without a zoom, as JSON
  zoom        --work W --profile P --event ID                        build one event's zoom from its box extracts
  validate    --work W --profile P --first D --last D                extract files against the contract
  status      --work W --record-start D [--members ...]               last day of each climate's unbroken record
  backtest    --work W --profile P --events CSV [--out CSV] [--figures DIR]
                                                                     known events found again in ERA5 (exit 7: a miss)
"""
import argparse
import json
import sys
from pathlib import Path

from storyline_monitor import config
from storyline_monitor.io import Work


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="storyline_monitor", description=__doc__.split("\n")[0])
    p.add_argument("command")
    p.add_argument("--work")
    p.add_argument("--profile", default="0.25deg")
    p.add_argument("--first")
    p.add_argument("--last")
    p.add_argument("--through")
    p.add_argument("--record-start")
    p.add_argument("--since", help="run: first day not yet analyzed; days up to --through are taken in weekly steps")
    p.add_argument("--event")
    p.add_argument("--layers", nargs="*")
    p.add_argument("--events")
    p.add_argument("--out")
    p.add_argument("--figures")
    p.add_argument("--pool", default="/pool/data/ERA5")
    p.add_argument("--cdo", default="cdo")
    p.add_argument("--source", choices=("pool", "cds"), default="pool")
    p.add_argument("--no-keep", action="store_true", help="cds: drop a day's downloads once its daily file is written")
    p.add_argument("--years", nargs=2, type=int)
    p.add_argument("--members", nargs="*", type=int, default=[1, 2, 3, 4, 5])
    a = p.parse_args(argv)
    work = Work(a.work) if a.work else None
    log = lambda m: print(m, flush=True)
    defs = config.definitions(a.profile)

    if a.command == "era5":
        from storyline_monitor import era5
        from storyline_monitor.grid import Grid
        from storyline_monitor.io import day_range
        pool = (era5.CdsPool if a.source == "cds" else era5.Pool)(a.pool, a.cdo)
        grid = Grid(defs["grid"])
        for d in day_range(a.first, a.last):
            era5.day(pool, grid, d, work.era5(d))
            if a.source == "cds" and a.no_keep:
                pool.drop(f"{d[:4]}-{d[4:6]}-{d[6:]}")
            log(f"era5 {d}")
    elif a.command == "era5-clim":
        from storyline_monitor import era5
        from storyline_monitor.grid import Grid
        y0, y1 = a.years or defs["reference"]["years"]
        for y in range(y0, y1 + 1):
            era5.clim_year(era5.Pool(a.pool, a.cdo), Grid(defs["grid"]), y, work.era5_clim(y))
            log(f"era5 clim {y}")
    elif a.command == "reference":
        from storyline_monitor import reference
        log(str(reference.build(work, defs, log=log)))
    elif a.command == "regions":
        from storyline_monitor import reference
        th = work.thresholds(defs["name"])
        out = th.with_name(f"{th.stem}_regions.csv")
        reference.regional_summary(reference.load(work, defs), defs, a.layers).to_csv(out, index=False)
        log(str(out))
    elif a.command == "run":
        from storyline_monitor import pipeline
        res = pipeline.operational(work, defs, a.through, a.record_start, a.members, log, since=a.since)
        print(json.dumps({"event": "monitor_run", **res}))
    elif a.command == "zoom-plan":
        from storyline_monitor import pipeline
        print(json.dumps(pipeline.zoom_plan(work, defs, a.through)))
    elif a.command == "zoom":
        from storyline_monitor import pipeline
        req = next((r for r in pipeline.zoom_plan(work, defs, a.through) if r["id"] == a.event), None)
        if req is None:
            log(f"no zoom pending for {a.event}")
            return 0
        return 0 if pipeline.zoom_build(work, defs, req, a.members, log) else 10
    elif a.command == "validate":
        from storyline_monitor import contract
        bad = contract.validate_window(work, defs, a.first, a.last, a.members)
        for b in bad:
            log(b)
        return 5 if bad else 0
    elif a.command == "status":
        from storyline_monitor.io import complete_through
        print(json.dumps({c: complete_through(work, c, a.record_start, a.members) for c in config.CLIMATES}))
    elif a.command == "backtest":
        import pandas as pd

        from storyline_monitor import backtest
        res = backtest.run(work, defs, pd.read_csv(a.events), figures=a.figures, log=log)
        out = Path(a.out) if a.out else work.out(defs["name"], "backtest.csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        res.to_csv(out, index=False)
        log(f"{res.status.value_counts().to_dict()}: {out}")
        return 7 if (res.status == "missed").any() else 0
    else:
        p.error(f"unknown command {a.command}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
