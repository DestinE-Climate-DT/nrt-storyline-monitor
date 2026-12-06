"""Regular latitude-longitude grids in CDO's rNxM layout, and the means that put data onto them."""
import numpy as np

R_EARTH = 6371.0


class Grid:
    """Cell centers at lat -90 + res/2, ..., and lon 0, res, ...: CDO's r<360/res>x<180/res>."""

    def __init__(self, res: float):
        self.res = float(res)
        self.nlat, self.nlon = round(180 / self.res), round(360 / self.res)
        self.lat = -90 + self.res * (np.arange(self.nlat) + 0.5)
        self.lon = self.res * np.arange(self.nlon)

    @property
    def cdo(self) -> str:
        return f"r{self.nlon}x{self.nlat}"

    def index(self, lat, lon) -> np.ndarray:
        """Flat cell index (row * nlon + column) of each point."""
        return (np.floor((lat + 90) / self.res).clip(0, self.nlat - 1).astype(int) * self.nlon
                + np.floor(((lon + self.res / 2) % 360) / self.res).astype(int) % self.nlon)


def cell_area(lat, lon) -> np.ndarray:
    """Cell area in km2, (lat, lon), of a regular grid."""
    res = float(abs(lat[1] - lat[0]))
    return (np.radians(res) * R_EARTH) ** 2 * np.cos(np.radians(lat))[:, None] * np.ones((1, len(lon)))


def _snap(x, res, fn):
    return fn(round(x / res, 6)) * res


class BoxGrid:
    """Regular cells of size res over a box; edges snap outwards to multiples of res. lon0 < lon1, unwrapped
    (a box across the dateline runs past 360 or below 0); cell longitudes keep that unwrapped form."""

    def __init__(self, res: float, lon0: float, lon1: float, lat0: float, lat1: float):
        self.res = float(res)
        self.lon0, self.lat0 = _snap(lon0, res, np.floor), max(_snap(lat0, res, np.floor), -90.0)
        self.nlon = round((_snap(lon1, res, np.ceil) - self.lon0) / res)
        self.nlat = round((min(_snap(lat1, res, np.ceil), 90.0) - self.lat0) / res)
        self.lat = self.lat0 + self.res * (np.arange(self.nlat) + 0.5)
        self.lon = self.lon0 + self.res * (np.arange(self.nlon) + 0.5)

    @property
    def box(self) -> list:
        return [float(self.lon0), float(self.lon0 + self.nlon * self.res), float(self.lat0),
                float(self.lat0 + self.nlat * self.res)]

    def index(self, lat, lon) -> np.ndarray:
        """Flat cell index of each point, -1 outside the box."""
        r = np.floor(np.round((lat - self.lat0) / self.res, 6)).astype(int)
        c = np.floor(np.round(((lon - self.lon0) % 360) / self.res, 6)).astype(int)
        return np.where((r >= 0) & (r < self.nlat) & (c < self.nlon), r * self.nlon + c, -1)


def _xyz(lat, lon):
    la, lo = np.radians(lat), np.radians(lon)
    return np.c_[np.cos(la) * np.cos(lo), np.cos(la) * np.sin(lo), np.sin(la)]


class Boxer:
    """Mean of the source points whose center falls in each grid cell; empty cells take the nearest point.
    The grid is a Grid or a BoxGrid; points outside a box are left out."""

    def __init__(self, grid, lat: np.ndarray, lon: np.ndarray):
        from scipy.spatial import cKDTree

        g = grid
        self.n, self.shape = g.nlat * g.nlon, (g.nlat, g.nlon)
        idx = g.index(lat, lon)
        self.sel = np.flatnonzero(idx >= 0) if (idx < 0).any() else slice(None)
        self.idx = idx[self.sel]
        self.count = np.bincount(self.idx, minlength=self.n)
        self.empty = np.flatnonzero(self.count == 0)
        glat, glon = np.meshgrid(g.lat, g.lon, indexing="ij")
        self.near = cKDTree(_xyz(lat[self.sel], lon[self.sel])).query(
            _xyz(glat.ravel()[self.empty], glon.ravel()[self.empty]))[1]

    def __call__(self, x: np.ndarray) -> np.ndarray:
        """x (time, point) -> (time, lat, lon) float32."""
        x = x[:, self.sel]
        ok = np.isfinite(x)
        with np.errstate(invalid="ignore", divide="ignore"):
            if ok.all():
                g = np.stack([np.bincount(self.idx, v, minlength=self.n) / np.maximum(self.count, 1) for v in x])
            else:
                g = np.stack([np.bincount(self.idx[k], v[k], minlength=self.n) / np.bincount(self.idx[k], minlength=self.n)
                              for v, k in zip(x, ok)])
        g[:, self.empty] = x[:, self.near]
        return g.reshape(-1, *self.shape).astype("float32")


def _overlap(src_edges: np.ndarray, dst_edges: np.ndarray) -> np.ndarray:
    lo = np.maximum(dst_edges[:-1, None], src_edges[None, :-1])
    hi = np.minimum(dst_edges[1:, None], src_edges[None, 1:])
    return np.clip(hi - lo, 0, None)


def _edges(centers: np.ndarray) -> np.ndarray:
    d = np.diff(centers)
    return np.r_[centers[0] - d[0] / 2, centers[:-1] + d / 2, centers[-1] + d[-1] / 2]


class OverlapMean:
    """Area-overlap mean from a fine regular grid (ascending lat, any lon origin) onto a Grid, periodic in lon."""

    def __init__(self, grid: Grid, lat: np.ndarray, lon: np.ndarray):
        self.order = np.argsort(lat)
        dl = _edges(grid.lat)
        self.wy = _overlap(_edges(lat[self.order]), np.clip(dl, -90, 90))
        sx, dx = _edges(lon % 360), _edges(grid.lon)
        self.wx = sum(_overlap(sx, dx + s) for s in (-360.0, 0.0, 360.0))

    def __call__(self, x: np.ndarray) -> np.ndarray:
        """x (lat, lon) -> (lat, lon) float32; NaN source cells are left out of each mean."""
        x = x[self.order]
        m = np.isfinite(x)
        with np.errstate(invalid="ignore", divide="ignore"):
            out = (self.wy @ np.where(m, x, 0.0) @ self.wx.T) / (self.wy @ m @ self.wx.T)
        return out.astype("float32")
