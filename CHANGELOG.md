# Changelog

## Unreleased

- Daily driver `nrt_monitor.sh`: extract new storyline days on the FDB host, add ERA5, detect heat waves,
  extreme rain, droughts and tropical cyclones, and write event lists, cards and monthly bulletins.
- Grid profiles `1deg`, `0.5deg`, `0.25deg` and `0.1deg` over shared definitions (`base.yml`, version 2): heat and
  cold at the calendar-day 90th (10th) percentile on at least 3 days, per grid cell, at every latitude; extreme
  rain from a single day; dry spells and droughts that began before the lookback left out.
- The reference records the settings it was built from, and a profile with other settings refuses it; so does
  `nrt_monitor_check.sh`.
- An event enters the catalog only once no shorter run can still join it; ids of events that coincide get a
  suffix; days missed since the last analysis are analyzed in weekly steps (`run --since`).
- The extract container is set by `NRT_SIF` (was `NRT_AQUA_SIF`): any image with `fdb-read` and ecCodes;
  `nrt_monitor_check.sh --extract-only` checks for both and for scipy.
- Cards wait for the ten days after their event; bulletins read runs without `cdd` and cover whole months of
  the record only.
- ERA5 days record `era5_stream` (ERA5, ERA5T or CDS) and are never rewritten.
- Regional definitions in layers (Koppen-Geiger, monsoon, IPCC regions, PRUDENCE, cyclone basins, countries, own
  GeoJSON), with definitions from the literature in `published.yml`, and `regions`, a per-region summary of the
  thresholds.
- `backtest`: whether detection on ERA5 finds a list of known events.
- Extract contract v1 and `validate`.
- ERA5 from a DKRZ-style pool or from the CDS (`NRT_ERA5_SOURCE=cds`, the `lumi` default): three
  requests a day to `reanalysis-era5-complete`, one at a time, cached in the pool's layout.
