"""Per-zone comparison of the agrohydrology example: uniform soil (base) against three soil zones (zoned)."""

from pathlib import Path

import geopandas as gpd
import matplotlib
import numpy as np

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.tri import Triangulation

from axqua.core.selafin import read_slf

import sys
ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "run"
ZONES = gpd.read_file(Path(__file__).parent / "soil-zones.gpkg")
NAMES = dict(zip(ZONES["Zone ID"], ZONES["name"]))
COLORS = {1: "#257de0", 2: "#f47230", 3: "#00b894"}
TEXT, TEXT2 = "#191919", "#666666"
BLUE = LinearSegmentedColormap.from_list("seq", ["#cce3fd", "#84b9f3", "#338ced", "#2370cd",
                                                 "#1757ac", "#0e3d7e"])
ORANGE = LinearSegmentedColormap.from_list("seq2", ["#fde6d8", "#f9a77c", "#f47230",
                                                    "#c9561c", "#8f3a10"])
DIVERGING = LinearSegmentedColormap.from_list("div", ["#a3262a", "#ec4647", "#f3a3a3",
                                                      "#efefef", "#9dc8f7", "#338ced",
                                                      "#0f4a96"])


def node_areas(x, y, ikle):
    a, b, c = ikle[:, 0], ikle[:, 1], ikle[:, 2]
    area = 0.5 * np.abs((x[b] - x[a]) * (y[c] - y[a]) - (x[c] - x[a]) * (y[b] - y[a]))
    out = np.zeros(x.size)
    for k in (a, b, c):
        np.add.at(out, k, area / 3.0)
    return out


def pick(data, *words):
    for name in data["var_names"]:
        if all(w in name for w in words):
            return np.asarray(data["values"][name], dtype=float), name
    raise KeyError(f"{words} not in {data['var_names']}")


def load(run):
    sim = ROOT / run / "axqua-case/simulation"
    geo = read_slf(sim / "geometry.slf", frame=0)
    x, y, ikle = geo["x"], geo["y"], geo["ikle"]
    r2 = read_slf(sim / "r2d-hydrology.slf")
    ga = read_slf(sim / "rgaia.slf")
    infiltrated, n1 = pick(r2, "INFILTRATED")
    evolution, n2 = pick(ga, "EVOL")
    points = gpd.GeoDataFrame(geometry=gpd.points_from_xy(x, y), crs=ZONES.crs)
    joined = gpd.sjoin_nearest(points, ZONES[["Zone ID", "geometry"]], how="left")
    zone = joined[~joined.index.duplicated()].sort_index()["Zone ID"].to_numpy()
    out = dict(x=x, y=y, ikle=ikle, area=node_areas(x, y, ikle), zone=zone,
               infiltrated=infiltrated, evolution=evolution, time=r2["time"],
               names=(n1, n2))
    start = sim / "gaia-start.slf"
    if start.exists():
        s = read_slf(start, frame=0)["values"]
        mud, sand = s["LAY1 MASS MUD1"], s["LAY1 MAS SAND1"]
        with np.errstate(invalid="ignore", divide="ignore"):
            out["fines"] = np.where(mud + sand > 0, mud / (mud + sand), np.nan)
        out["thickness"] = s["LAYER1  THICKNES"]
    return out


def per_zone(r):
    rows = {}
    for z in sorted(NAMES):
        m = r["zone"] == z
        a = r["area"][m]
        e = r["evolution"][m]
        rows[z] = dict(
            area=a.sum(),
            infiltrated_mm=1000 * (r["infiltrated"][m] * a).sum() / a.sum(),
            net_m3=(e * a).sum(),
            eroded_m3=(np.minimum(e, 0) * a).sum(),
            deposited_m3=(np.maximum(e, 0) * a).sum(),
            net_mm=1000 * (e * a).sum() / a.sum(),
            deepest_mm=1000 * e.min())
    return rows


def scale_bar(ax, x0, y0):
    ax.plot([x0, x0 + 100], [y0, y0], color=TEXT, lw=2, solid_capstyle="butt")
    ax.text(x0 + 50, y0 + 8, "100 m", ha="center", va="bottom", color=TEXT, fontsize=8)


def main():
    base, zoned = load("base"), load("zoned")
    print("variables:", base["names"], "final time", base["time"], zoned["time"])
    tb, tz = per_zone(base), per_zone(zoned)
    print(f"{'zone':<14}{'area m2':>9}{'infiltr. mm':>14}{'net bed mm':>14}"
          f"{'eroded m3':>14}{'deposited m3':>16}{'deepest mm':>14}")
    for z in sorted(NAMES):
        b, s = tb[z], tz[z]
        print(f"{NAMES[z]:<14}{b['area']:>9.0f}"
              f"{b['infiltrated_mm']:>7.2f}/{s['infiltrated_mm']:<6.2f}"
              f"{b['net_mm']:>7.3f}/{s['net_mm']:<6.3f}"
              f"{b['eroded_m3']:>7.2f}/{s['eroded_m3']:<6.2f}"
              f"{b['deposited_m3']:>8.2f}/{s['deposited_m3']:<7.2f}"
              f"{b['deepest_mm']:>7.1f}/{s['deepest_mm']:<6.1f}")
    for label, t in (("uniform", tb), ("zones", tz)):
        tot = {k: sum(v[k] for v in t.values()) for k in ("eroded_m3", "deposited_m3",
                                                          "net_m3")}
        a = sum(v["area"] for v in t.values())
        inf = sum(v["infiltrated_mm"] * v["area"] for v in t.values()) / a
        print(f"{label}: infiltrated {inf:.2f} mm, eroded {tot['eroded_m3']:.2f} m3, "
              f"deposited {tot['deposited_m3']:.2f} m3, net {tot['net_m3']:.2f} m3")

    x0, y0 = zoned["x"].min(), zoned["y"].min()
    fig, axes = plt.subplots(2, 3, figsize=(15, 10.5), constrained_layout=True)
    for ax in axes.flat:
        ax.set_aspect("equal")
        ax.axis("off")

    def tri(r):
        return Triangulation(r["x"] - x0, r["y"] - y0, r["ikle"])

    ax = axes[0, 0]
    zone_colors = np.array([COLORS[z] for z in zoned["zone"][zoned["ikle"][:, 0]]])
    t = tri(zoned)
    from matplotlib.collections import PolyCollection
    verts = np.stack([t.x[t.triangles], t.y[t.triangles]], axis=-1)
    ax.add_collection(PolyCollection(verts, facecolors=zone_colors, edgecolors="none"))
    ax.autoscale_view()
    for z, row in ZONES.iterrows():
        p = row.geometry.representative_point()
        soil = {1: "sandy loam, Ks 5 mm/h", 2: "silt loam, Ks 0.61 mm/h",
                3: "silty clay loam, Ks 0.3 mm/h"}[row["Zone ID"]]
        ax.text(p.x - x0, p.y - y0, f"{row['Zone ID']} {row['name']}\n{soil}",
                ha="center", va="center", fontsize=8.5, color=TEXT,
                bbox=dict(boxstyle="round,pad=0.3", fc="white", ec="none", alpha=0.85))
    ax.set_title("Soil zones", color=TEXT, fontsize=11, loc="left")
    scale_bar(ax, 10, 5)

    ax = axes[1, 0]
    im = ax.tripcolor(tri(zoned), 100 * zoned["fines"], cmap=ORANGE, vmin=0, vmax=100,
                      shading="gouraud")
    ax.set_title("Silt and clay in the erodible soil at the start [%]\n(soil zones; "
                 "the uniform soil has 80 % everywhere)", color=TEXT, fontsize=11,
                 loc="left")
    fig.colorbar(im, ax=ax, shrink=0.7)

    vmax = np.nanpercentile(1000 * np.r_[base["infiltrated"], zoned["infiltrated"]], 99.5)
    for col, (r, title) in enumerate(((base, "uniform soil (example)"),
                                      (zoned, "soil zones")), start=1):
        ax = axes[0, col]
        im = ax.tripcolor(tri(r), 1000 * r["infiltrated"], cmap=BLUE, vmin=0, vmax=vmax,
                          shading="gouraud")
        ax.set_title(f"Infiltrated depth after 8 h [mm], {title}", color=TEXT,
                     fontsize=11, loc="left")
        fig.colorbar(im, ax=ax, shrink=0.7)
    both = np.abs(1000 * np.r_[base["evolution"], zoned["evolution"]])
    lim = np.nanpercentile(both[both > 1e-3], 95)            # the nodes that changed
    for col, (r, title) in enumerate(((base, "uniform soil (example)"),
                                      (zoned, "soil zones")), start=1):
        ax = axes[1, col]
        im = ax.tripcolor(tri(r), 1000 * r["evolution"], cmap=DIVERGING, vmin=-lim,
                          vmax=lim, shading="gouraud")
        ax.set_title(f"Bed change after 8 h [mm], {title}\nred erosion, blue deposition",
                     color=TEXT, fontsize=11, loc="left")
        fig.colorbar(im, ax=ax, shrink=0.7, extend="both")
    for ax in axes.flat[1:]:
        for _, row in ZONES.iterrows():
            gpd.GeoSeries([row.geometry]).translate(-x0, -y0).boundary.plot(
                ax=ax, color=TEXT, linewidth=0.6, linestyle="--")
    out = ROOT / "soil-zones-test.png"
    fig.savefig(out, dpi=110)
    print("figure:", out)


if __name__ == "__main__":
    main()
