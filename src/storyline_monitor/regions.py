"""Spatial layers of the definitions: region masks, the Koppen-Geiger and monsoon maps, and per-cell values of a
kind where `regions:` overrides them (layers and precedence: docs/definitions.md).
"""
import json
from pathlib import Path

import numpy as np

LAYERS = ("koppen", "monsoon", "giorgi", "srex", "ar6", "prudence", "basin", "country")
KOPPEN = ("Af Am Aw BWh BWk BSh BSk Csa Csb Csc Cwa Cwb Cwc Cfa Cfb Cfc Dsa Dsb Dsc Dsd Dwa Dwb Dwc Dwd "
          "Dfa Dfb Dfc Dfd ET EF").split()
# IBTrACS-style basin outlines (lon, lat); the EP/NA border follows Central America.
_CA = [(-80, 9), (-85, 11), (-90, 15), (-95, 17), (-100, 18), (-100, 60)]
BASINS = {
    "NA": [(-80, 0), (20, 0), (20, 30), (40, 30), (40, 60), *_CA[::-1]],
    "EP": [(-180, 0), (-80, 0), *_CA, (-180, 60)],
    "WP": [(100, 0), (180, 0), (180, 60), (100, 60)],
    "NI": [(40, 0), (100, 0), (100, 30), (40, 30)],
    "SA": [(-70, -60), (20, -60), (20, 0), (-70, 0)],
    "SI": [(20, -60), (135, -60), (135, 0), (20, 0)],
    "SP": [[(135, -60), (180, -60), (180, 0), (135, 0)], [(-180, -60), (-70, -60), (-70, 0), (-180, 0)]],
}


def pname(var, q) -> str:
    """Name of a percentile field in the reference, e.g. tasmax_p99 or tasmax_p97.5."""
    return f"{var}_p{float(q):g}"


def values(defs, kind, key) -> set:
    """Every value a key takes in a kind, its own and every region's (for the reference to compute)."""
    out = {defs[kind][key]} if defs[kind].get(key) is not None else set()
    return out | {o[kind][key] for o in (defs.get("regions") or {}).values() if key in o.get(kind, {})}


def koppen(tmon, pmon):
    """Koppen-Geiger class index into KOPPEN per cell (Beck et al. 2018, Table 1); tmon degC and pmon mm per
    month, both (12, lat, lon). E before B, B before A, C, D."""
    mat, map_ = tmon.mean(0), pmon.sum(0)
    tcold, thot = tmon.min(0), tmon.max(0)
    amjjas = np.isin(np.arange(12), range(3, 9))[:, None, None]
    nh = tmon[amjjas[:, 0, 0]].mean(0) >= tmon[~amjjas[:, 0, 0]].mean(0)       # the warmer half is summer
    summer = np.where(nh, amjjas, ~amjjas)
    ps, pw = np.where(summer, pmon, 0).sum(0), np.where(summer, 0, pmon).sum(0)
    psdry, pswet = np.where(summer, pmon, np.inf).min(0), np.where(summer, pmon, -np.inf).max(0)
    pwdry, pwwet = np.where(summer, np.inf, pmon).min(0), np.where(summer, -np.inf, pmon).max(0)
    pth = np.where(pw >= 0.7 * map_, 2 * mat, np.where(ps >= 0.7 * map_, 2 * mat + 28, 2 * mat + 14))
    pdry, t10 = pmon.min(0), (tmon >= 10).sum(0)
    second = np.where((psdry < 40) & (psdry < pwwet / 3), "s", np.where(pwdry < pswet / 10, "w", "f"))
    third = np.where(thot >= 22, "a", np.where(t10 >= 4, "b", np.where(tcold < -38, "d", "c")))
    cls = np.where(thot <= 10, np.where(thot > 0, "ET", "EF"),
          np.where(map_ < 10 * pth, np.char.add(np.where(map_ < 5 * pth, "BW", "BS"), np.where(mat >= 18, "h", "k")),
          np.where(tcold >= 18, np.where(pdry >= 60, "Af", np.where(pdry >= 100 - map_ / 25, "Am", "Aw")),
                   np.char.add(np.char.add(np.where(tcold > 0, "C", "D"), second),
                               np.where((tcold > 0) & (third == "d"), "c", third)))))
    out = np.full(tmon.shape[1:], -1, "int8")
    for i, k in enumerate(KOPPEN):
        out[cls == k] = i
    out[~np.isfinite(mat)] = -1
    return out


def monsoon(pmon, lat, range_mm_day, summer_frac):
    """Global monsoon domain (Wang and Ding 2008): local summer (MJJAS north, NDJFM south) minus winter
    precipitation rate above range_mm_day and the summer's share of the annual total above summer_frac."""
    days = np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])[:, None, None]
    mjjas, ndjfm = [4, 5, 6, 7, 8], [10, 11, 0, 1, 2]
    rate = lambda m: pmon[m].sum(0) / days[m].sum()
    north = (lat >= 0)[:, None]
    s, w = np.where(north, rate(mjjas), rate(ndjfm)), np.where(north, rate(ndjfm), rate(mjjas))
    share = np.where(north, pmon[mjjas].sum(0), pmon[ndjfm].sum(0)) / pmon.sum(0)
    return (s - w > range_mm_day) & (share > summer_frac)


def _monthly(th):
    """(12, lat, lon) monthly mean temperature (degC) and precipitation (mm) from the reference's daily means."""
    month = _doy_month()
    t = (th["tasmax_mean"].values + th["tasmin_mean"].values) / 2 - 273.15
    p = th["pr_mean"].values
    tm = np.stack([t[month == m].mean(0) for m in range(1, 13)])
    pm = np.stack([p[month == m].sum(0) for m in range(1, 13)])
    return tm, pm


def _doy_month():
    import pandas as pd

    return pd.date_range("2001-01-01", periods=365).month.values


def layer_maps(th, defs) -> dict:
    """The derived layers (koppen, monsoon) of a reference with a doy axis, to store beside it."""
    tm, pm = _monthly(th)
    lat = th.lat.values
    m = defs.get("layers", {}).get("monsoon", {})
    return {"koppen": koppen(tm, pm),
            "monsoon": monsoon(pm, lat, m.get("range_mm_day", 2.0), m.get("summer_frac", 0.55)).astype("int8")}


class RegionMap:
    """Masks of every layer on a (lat, lon) grid; th (the reference) carries the koppen and monsoon maps."""

    def __init__(self, lat, lon, th=None, defs=None):
        import regionmask

        self.lat, self.lon, self.th, self.defs = lat, lon, th, defs or {}
        self.ar6 = regionmask.defined_regions.ar6.land
        self.ar6_mask = self.ar6.mask(lon, lat).values
        self._sets = {}

    def _set(self, scheme):
        """(regions, mask) of a polygon layer, built once."""
        if scheme not in self._sets:
            import regionmask

            d = regionmask.defined_regions
            if scheme in ("giorgi", "srex", "prudence"):
                r = getattr(d, scheme)
            elif scheme == "ar6":
                r = d.ar6.all
            elif scheme == "country":
                r = d.natural_earth_v5_0_0.countries_110
            elif scheme == "basin":
                r = _polygons({k: v if isinstance(v[0], list) else [v] for k, v in BASINS.items()}, "basin")
            elif scheme in (self.defs.get("shapes") or {}):
                r = _geojson(scheme, **self.defs["shapes"][scheme])
            else:
                raise ValueError(f"region layer {scheme!r}: use one of {LAYERS} or a set under shapes:")
            if r.overlap:                                           # e.g. PRUDENCE: one mask per region
                m = r.mask_3D(self.lon, self.lat)
                self._sets[scheme] = (r, {int(n): m.sel(region=n).values for n in m.region.values})
            else:
                m = r.mask(self.lon, self.lat).values
                self._sets[scheme] = (r, {n: m == n for n in r.numbers})
        return self._sets[scheme]

    def _derived(self, name):
        if self.th is None or name not in self.th:
            raise ValueError(f"layer {name} needs the reference built with its layer maps")
        return self.th[name].values

    def cells(self, key: str) -> np.ndarray:
        """Boolean (lat, lon) of a region key, <layer>:<name>."""
        scheme, _, name = key.partition(":")
        if scheme == "koppen":
            idx = [i for i, k in enumerate(KOPPEN) if k.startswith(name)]
            if not idx:
                raise ValueError(f"{key}: no Koppen class starts with {name!r}")
            return np.isin(self._derived("koppen"), idx)
        if scheme == "monsoon":
            return self._derived("monsoon") == 1
        regions, masks = self._set(scheme)
        return masks.get(regions.map_keys(name), np.zeros(self.ar6_mask.shape, bool))

    def field(self, kind, key, default=None):
        """A kind's value per cell with the regional overrides applied; a plain number when none applies, None
        when the kind has no such value anywhere. A list of months becomes a bit mask (January = bit 0)."""
        num = lambda v: sum(1 << (m - 1) for m in v) if isinstance(v, list) else v
        base = num(self.defs[kind].get(key, default))
        over = [(k, num(o[kind][key])) for k, o in (self.defs.get("regions") or {}).items() if key in o.get(kind, {})]
        if not over:
            return base
        out = np.full(self.ar6_mask.shape, np.nan if base is None else base, dtype="float64")
        for k, v in sorted(over, key=lambda kv: rank(kv[0], self.defs)):
            out[self.cells(k)] = v
        return out

    def rules(self, kind, cells) -> str:
        """The region keys whose definitions of a kind apply to any of the given (row, column) cells."""
        keys = [k for k, o in (self.defs.get("regions") or {}).items() if o.get(kind)]
        return ";".join(k for k in sorted(keys, key=lambda k: rank(k, self.defs))
                        if self._cached(k)[cells[:, 0], cells[:, 1]].any())

    def _cached(self, key):
        if key not in self._sets:
            self._sets[key] = self.cells(key)
        return self._sets[key]

    def names(self, cells) -> str:
        """The (up to three) AR6 land regions covering most of the given (row, column) cells."""
        codes = self.ar6_mask[cells[:, 0], cells[:, 1]]
        codes = codes[~np.isnan(codes)].astype(int)
        if codes.size == 0:
            return ""
        u, c = np.unique(codes, return_counts=True)
        return ";".join(self.ar6[int(k)].abbrev for k in u[np.argsort(-c)][:3])


def rank(key, defs):
    """Precedence of a region key: its layer's place, then (koppen) the length of the class."""
    scheme, _, name = key.partition(":")
    order = list(LAYERS) + list(defs.get("shapes") or {})
    if scheme not in order:
        raise ValueError(f"region key {key!r}: layer must be one of {order}")
    return order.index(scheme), len(name)


def _polygons(outlines: dict, name):
    import regionmask
    from shapely.geometry import MultiPolygon, Polygon

    polys = [MultiPolygon([Polygon(p) for p in parts]) for parts in outlines.values()]
    return regionmask.Regions(polys, names=list(outlines), abbrevs=list(outlines), name=name, overlap=False)


def _geojson(name, path, field):
    """A polygon layer from a GeoJSON file, its regions named by one property."""
    import regionmask
    from shapely.geometry import shape

    feats = json.loads(Path(path).read_text())["features"]
    names = [str(f["properties"][field]) for f in feats]
    return regionmask.Regions([shape(f["geometry"]) for f in feats], names=names, abbrevs=names, name=name,
                              overlap=False)


def threshold(th, var, q):
    """The reference percentile var_p<q> per cell; q a number or a (lat, lon) field of them."""
    if np.isscalar(q) or np.ndim(q) == 0:
        return th[pname(var, q)].values
    out = None
    for u in np.unique(q[np.isfinite(q)]):
        t = th[pname(var, u)].values
        out = t if out is None else np.where(q == u, t, out)
    return out
