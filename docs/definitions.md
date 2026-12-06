# Definitions

A profile in `definitions/` fixes everything that decides what counts as an event. Products carry the
profile name and its `version`; two profiles never share a product directory.

| Profile | Grid | Model data | Use |
|---|---|---|---|
| `1deg` | 1 degree | `resolution=standard` (HEALPix nside 128, about 50 km) | quick look, tests |
| `0.5deg` | 0.5 degree | `standard` | the Storyline Viewer's grid |
| `0.25deg` | 0.25 degree (ERA5's own) | `high` (nside 512, about 12 km) | operations |
| `0.1deg` | 0.1 degree | `high` | kilometer scale; ERA5 is regridded, so the observed side has no detail finer than 0.25 degree; global daily detection needs a compute node |

Each grid profile `extends: base` (`definitions/base.yml`), which holds every event definition; a profile
sets only its grid and model resolution, and may add its own `regions:`.

## Three spatial layers of thresholds

1. **Per grid cell, per calendar day.** Every threshold is a percentile of the cell's own ERA5 reference
   (1991-2020, Feb 29 read as Feb 28) over a window of days around each calendar day. A heat wave in
   Delhi is measured against Delhi's climate and one in Oslo against Oslo's, so no region needs its own
   number for the percentile approach to be local (Zhang et al. 2011; Perkins-Kirkpatrick and Lewis 2020).
2. **Regional definitions** (`regions:` and `published:`). On the regions of a layer they replace a kind's
   values: its percentile, its duration, its season (`months`), whether Tmin and Tmax must both pass
   (`both`), or an absolute limit (heat `min_tmax_c`, cold `max_tmin_c`, cyclone `pslmin_hpa`). Layers,
   coarse to fine; where two overlap, the later one wins:

   | Key | Regions | Source |
   |---|---|---|
   | `koppen:<class>` | Koppen-Geiger class of the reference climate, computed from it (`koppen:B` takes every arid class, `koppen:Cfb` one) | Beck et al. 2018; Peel et al. 2007 |
   | `monsoon:domain` | global monsoon domain of the reference climate: summer minus winter rate above 2 mm/day and summer above 55 % of the annual total | Wang and Ding 2008 |
   | `giorgi:`, `srex:` | earlier IPCC reference regions | Giorgi and Francisco 2000; Seneviratne et al. 2012 |
   | `ar6:<abbrev>` | IPCC AR6 reference regions, land and ocean | Iturbide et al. 2020 |
   | `prudence:<abbrev>` | European PRUDENCE regions | Christensen and Christensen 2007 |
   | `basin:<NA EP WP NI SI SP SA>` | tropical cyclone basins after IBTrACS | Knapp et al. 2010 |
   | `country:<name>` | Natural Earth countries | |
   | `<set>:<value>` | a polygon set of one's own, `shapes:` in the profile (GeoJSON) | |

   `definitions/published.yml` holds the regional definitions taken from the literature, each with its
   source; `docs/regional-references.md` lists them with what each study defines. A profile's own
   `regions:` entry wins over a published one for the same region and kind. Every event records the
   region keys whose definitions touched it (`rules`, in precedence order).
3. **Regional summaries.** `python -m storyline_monitor regions` condenses every reference field per region
   and month (area-weighted median and 10-90 % range across the region's land cells) for the layers in
   `layers.summary`, to `reference/thresholds_<profile>_regions.csv`: the per-cell thresholds read as
   regional numbers, to set beside a published regional definition.

## Values and their basis

| Kind | Definition (base) | Basis | Our choice |
|---|---|---|---|
| heat | land cells with Tmax above its calendar-day 90th percentile (15-day window) on at least 3 days, at every latitude; magnitude = exceedance over the 90th | CTX90pct, applied to every land region by Perkins-Kirkpatrick and Lewis 2020; also Russo et al. 2015 | year-round (theirs the extended summer) and reference 1991-2020 (theirs 1961-1990) |
| cold | Tmin below its 10th percentile on at least 3 days; magnitude = deficit under the 10th | mirror of heat; the 10th as in Ceccherini et al. 2016 and Lavaysse et al. 2018 | Tmin alone (Lavaysse: Tmin and Tmax) |
| rain | daily precipitation above the 99th percentile of wet days (at least 1 mm) and at least 10 mm; one day is enough, and wet days that touch in space and time form one event | wet-day percentiles and the 1 mm wet day (R99p, Rx1day): Zhang et al. 2011; Fischer and Knutti 2015 | `min_mm: 10` |
| dry | the current run of days under 1 mm longer than its 95th percentile and at least 10 days; a spell already running on the first day of the lookback is left out, its start being unknown | dry day under 1 mm (ETCCDI CDD): Zhang et al. 2011, Petrova et al. 2024; the threshold's sensitivity: Rivoire et al. 2019, Barring et al. 2006 | the 95th percentile and 10 days |
| drought | root-zone soil moisture under its 10th percentile on half of the last 90 days; only from the first full 90 days of the lookback, and a drought already on then is left out | soil moisture percentiles: Sheffield et al. 2004; Andreadis et al. 2005; Samaniego et al. 2018 | the 90-day window and half its days |
| cyclone | daily minimum sea-level pressure under 995 hPa between 5 and 35 degrees on at least 3 days | pressure-minimum detection: Ullrich and Zarzycki 2017; Hodges et al. 2017; Bourdin et al. 2022; Roberts et al. 2020 | 995 hPa, the latitude band and 3 days; per basin through `basin:` |

The last column marks values chosen here rather than taken from a study; they are the first to revisit.
Kim et al. (2020) and Seneviratne and Hauser (2020) evaluate CMIP6 extremes of these kinds over the AR6
regions.

## Other values

- `reference`: ERA5 years; the half-widths of the day-of-year windows for percentiles and means;
  `band_cells`, the cells per latitude band of the build (memory scales with it). The reference is built once
  per profile and records the settings it was built from; a profile whose settings differ refuses it.
- `lookback_days`: how far behind the newest day each kind is detected again. An event that touches the
  start of its lookback is dropped as truncated; one that reaches the newest day is `open` and enters
  the catalog once it has ended. For heat and cold both edges widen by `min_days - 2` days (the largest
  `min_days` of the kind, regional ones included): a run of hot or cold days still shorter than `min_days`
  can become a spell and join an event it touches. Days missed since the last analysis are taken in weekly
  steps, so no event slips past its lookback.
- `lists`: how many events of each kind each monthly list keeps, ranked by magnitude; `regional` keeps
  the strongest of each kind in each AR6 land region; `featured` events get a zoom at `zoom.grid`.

## Limits

- Heat counts at every latitude. Where the daily maximum varies little, as in much of the tropics, a warm
  anomaly such as an El Nino year can keep cells above their 90th percentile for weeks, and the events are long
  and large. A region can set its own `min_abs_lat`, `months` or `min_days`.
- Every list ranks by magnitude, the exceedance over the same 90th (10th) percentile everywhere, so a region's
  own season or duration changes which events it has, not how they rank. `published: []` gives one definition
  everywhere.
- Mean temperature for the Koppen-Geiger classes is (Tmax + Tmin) / 2 of the reference, not the daily mean.

## Back-test

`python -m storyline_monitor backtest --events FILE` detects again, in ERA5, each event of a CSV of known events
(`name, kind, start, end, lon0, lon1, lat0, lat1`) and writes `products/<profile>/backtest.csv`: `found`, `missed`,
or `no-era5` when the days are not in `work/era5/` yet (`era5 --first --last` fetches them). It exits 7 when an
event is missed. The events file is the user's own and stays outside the repository.
