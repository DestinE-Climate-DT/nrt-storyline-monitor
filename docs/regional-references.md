# Regional references

The sources behind the base heat and cold definitions and `definitions/published.yml`. Each value was read
in the study's own methods. Citation counts are from Crossref, 2026-12-06. Peer-reviewed journals only.

## In use

| Regions | Kind | Values applied | Source | Cited |
|---|---|---|---|---|
| everywhere (base) | heat | Tmax above its calendar-day 90th percentile, at least 3 days | Perkins-Kirkpatrick and Lewis 2020, Nat. Commun. 11, 3357, [doi:10.1038/s41467-020-16970-7](https://doi.org/10.1038/s41467-020-16970-7) | 1876 |
| `country:Australia` | heat | 90th, 3 days, November-March | Perkins-Kirkpatrick and Lewis 2020 | 1876 |
| `country:United States of America` | heat | 90th, 3 days, May-September | Perkins-Kirkpatrick and Lewis 2020 | 1876 |
| `prudence:*` (8) | heat | 90th, 3 days | Russo et al. 2015, Environ. Res. Lett. 10, 124003, [doi:10.1088/1748-9326/10/12/124003](https://doi.org/10.1088/1748-9326/10/12/124003) | 686 |
| `prudence:*` (8) | cold | 10th, Tmin and Tmax, 3 days, October-March | Lavaysse et al. 2018, Nat. Hazards Earth Syst. Sci. 18, 91-104, [doi:10.5194/nhess-18-91-2018](https://doi.org/10.5194/nhess-18-91-2018) | 71 |
| `country:India` | heat | 90th, 3 days, April-June | Rohini et al. 2016, Sci. Rep. 6, 26153, [doi:10.1038/srep26153](https://doi.org/10.1038/srep26153) | 425 |
| `country:China` | heat | 90th, 4 days, May-September | Wang et al. 2017, J. Geophys. Res. Atmos. 122, 10679-10699, [doi:10.1002/2017JD027180](https://doi.org/10.1002/2017JD027180) | 192 |
| `ar6:SEA` | heat | 90th, 3 days | Dong et al. 2021, Earth's Future 9, e2021EF001992, [doi:10.1029/2021EF001992](https://doi.org/10.1029/2021EF001992) | 138 |
| `ar6:` Africa (8) | heat | 90th, 3 days | Ceccherini et al. 2017, Nat. Hazards Earth Syst. Sci. 17, 115-125, [doi:10.5194/nhess-17-115-2017](https://doi.org/10.5194/nhess-17-115-2017) | 120 |
| `ar6:` South America (7) | heat, cold | 90th / 10th, 3 days | Ceccherini et al. 2016, Nat. Hazards Earth Syst. Sci. 16, 821-831, [doi:10.5194/nhess-16-821-2016](https://doi.org/10.5194/nhess-16-821-2016) | 63 |
| `country:` Argentina, Bolivia, Brazil, Paraguay, Peru | cold | 10th, Tmin and Tmax, 3 days, June-August | Marengo et al. 2023, Clim. Dyn. 61, 2599-2621, [doi:10.1007/s00382-023-06701-1](https://doi.org/10.1007/s00382-023-06701-1) | 40 |

Where a source's percentile window or reference period differs from ours, its entry in
`definitions/published.yml` says so in `note`.

## Earlier definitions, replaced by newer ones

| Regions | Earlier source | Its values | Replaced by |
|---|---|---|---|
| Europe | Fischer and Schaer 2010, Nat. Geosci. 3, 398-403, doi:10.1038/ngeo866 (1060) | 90th, 6 days | Russo et al. 2015 |
| Australia | Perkins and Alexander 2013, J. Climate 26, 4500-4517, doi:10.1175/JCLI-D-12-00383.1 (1306) | 90th, 3 days | Perkins-Kirkpatrick and Lewis 2020 |
| United States | Smith et al. 2013, Climatic Change 118, 811-825, doi:10.1007/s10584-012-0659-2 (340) | 95th, 2 days, May-September | Perkins-Kirkpatrick and Lewis 2020 |
| China | Ding et al. 2010, Int. J. Climatol. 30, 1452-1462, doi:10.1002/joc.1989 (328) | 90th, 3 days | Wang et al. 2017 |
| China | Chen and Li 2017, Sci. Rep. 7, 45619, doi:10.1038/srep45619 (107) | 90th, 3 days, June-August | Wang et al. 2017 (kept in its note) |
