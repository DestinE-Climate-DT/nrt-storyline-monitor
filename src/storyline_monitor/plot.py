"""One figure per event: the peak day around its footprint, with its track, and its daily area and peak value."""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from storyline_monitor.cards import KEY, crop_index, track
from storyline_monitor.detect import dry_run

LABEL = {"heat": ("Heat wave", "Tmax anomaly (K)", "RdBu_r"), "cold": ("Cold wave", "Tmin anomaly (K)", "RdBu_r"),
         "rain": ("Heavy precipitation", "precipitation (mm/day)", "YlGnBu"),
         "dry": ("Dry spell", "dry days in a row", "YlOrBr"),
         "drought": ("Drought", "root-zone soil moisture anomaly (m3/m3)", "BrBG"),
         "cyclone": ("Tropical cyclone", "daily minimum sea-level pressure (hPa)", "viridis")}
CREDIT = "ERA5, Copernicus Climate Change Service. Contains modified Copernicus Climate Change Service information {}."


def field(kind, ds, th, wet_mm):
    """The quantity mapped and tracked for a kind, (time, lat, lon)."""
    if kind == "dry":
        return dry_run(ds.pr.values, wet_mm).astype("float32")
    v = KEY[kind]
    return ds[v].values - (th[f"{v}_mean"].values if kind in ("heat", "cold", "drought") else 0)


def event(kind, F, ds, th, wet_mm, peak, title, out, margin_deg=8):
    """Write the figure of one event; F is its footprint, (time, lat, lon) bool on ds's days."""
    import cartopy.crs as ccrs

    lat, lon = ds.lat.values, ds.lon.values
    x = field(kind, ds, th, wet_mm)
    tr = pd.DataFrame(track("event", kind, F, ds, th, wet_mm))
    k = int(np.flatnonzero(ds.time.values == np.datetime64(pd.Timestamp(peak)))[0])
    la, ci, ulon = crop_index(F.any(0), lat, lon, margin_deg)
    sub = x[k][np.ix_(la, ci)]
    lim = np.nanmax(np.abs(sub)) if LABEL[kind][2] in ("RdBu_r", "BrBG") else None
    proj = ccrs.PlateCarree(central_longitude=float(ulon.mean()))
    fig = plt.figure(figsize=(11, 4.6), layout="constrained")
    gs = fig.add_gridspec(1, 2, width_ratios=[1.5, 1])
    ax = fig.add_subplot(gs[0], projection=proj)
    pc = ax.pcolormesh(ulon, lat[la], sub, transform=ccrs.PlateCarree(), cmap=LABEL[kind][2],
                       vmin=-lim if lim else None, vmax=lim)
    ax.contour(ulon, lat[la], F.any(0)[np.ix_(la, ci)].astype(float), levels=[0.5], colors="k", linewidths=0.8,
               transform=ccrs.PlateCarree())
    tlon = np.unwrap(np.radians(tr.lon.values), discont=np.pi)
    ax.plot(np.degrees(tlon), tr.lat, "k.-", ms=3, lw=0.8, transform=ccrs.PlateCarree())
    ax.coastlines(lw=0.5)
    ax.set_title(f"peak day {str(ds.time.values[k])[:10]}; outline: all event days", fontsize=9)
    fig.colorbar(pc, ax=ax, orientation="horizontal", shrink=0.8, label=LABEL[kind][1])
    a1 = fig.add_subplot(gs[1])
    t = pd.to_datetime(tr.time)
    a1.bar(t, tr.area_km2 / 1e6, color="0.75", label="area (million km2)")
    a1.set_ylabel("area (million km2)")
    a2 = a1.twinx()
    a2.plot(t, tr.peak_value, "C3.-", label="peak value")
    a2.set_ylabel(f"peak: {LABEL[kind][1]}")
    a1.tick_params(axis="x", labelrotation=45)
    fig.suptitle(f"{title}: {LABEL[kind][0].lower()}, {t.min():%Y-%m-%d} to {t.max():%Y-%m-%d}", fontsize=11)
    fig.supxlabel(CREDIT.format(pd.Timestamp.now().year), x=0.01, ha="left", fontsize=6.5, color="0.4")
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out
