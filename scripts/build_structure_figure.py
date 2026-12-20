#!/usr/bin/env python3
"""Draw the figure of the flow at a structure that the page of workflow II shows.

``docs/img/structure-flow.png`` compares the depth-averaged velocity of TELEMAC-2D with
that of the OpenFOAM model of a part of the reach, and cuts the OpenFOAM result along the
flow through the structure. It needs a built case with a finished OpenFOAM run::

    python scripts/build_structure_figure.py --case <case file> [--out <png>]

The picture names no place and no coordinates: distances count from the structure.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parent.parent
OUT = REPO / "docs" / "img" / "structure-flow.png"

#: Light to dark blue for the velocity, so that the map also reads in gray print.
BLUES = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced", "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"]
INK, MUTED, STRUCTURE, DRY = "#1f2328", "#59636e", "#59636e", "#f1efea"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--case", type=Path, required=True, help="case file with a finished OpenFOAM run")
    parser.add_argument("--out", type=Path, default=OUT)
    parser.add_argument("--around", type=float, default=16.0, help="distance shown up- and downstream [m]")
    parser.add_argument("--across", type=float, default=9.0, help="distance shown to both sides [m]")
    args = parser.parse_args(argv)

    import matplotlib

    matplotlib.use("Agg")
    import geopandas as gpd
    import matplotlib.pyplot as plt
    from matplotlib.collections import PolyCollection
    from matplotlib.colors import LinearSegmentedColormap

    from axqua.config import load_config
    from axqua.solvers.openfoam import planview
    from axqua.solvers.openfoam.hotstart import load_hotstart

    cfg = load_config(args.case)
    case = Path(cfg.openfoam_case_dir)
    columns = planview.Columns.load(case)
    time = planview.latest_time(case)
    velocity = planview.read_cells(case / time / "U", columns.n_cells)
    alpha = planview.read_cells(case / time / "alpha.water", columns.n_cells)
    view = planview.read(cfg, case)
    state = load_hotstart(cfg)
    near = state.tree.query(columns.xy)[1]
    structure = gpd.read_file(cfg.geodata.structures).to_crs(cfg.crs_epsg).geometry.union_all()
    center = np.array(structure.centroid.coords[0])

    # the axes of the lattice, the first one turned into the direction of the flow
    rows, cols = np.nonzero(columns.col_id >= 0)
    number = columns.col_id[rows, cols]
    xy = np.empty((columns.n_columns, 2))
    xy[number] = np.c_[cols, rows]
    fit = np.linalg.lstsq(np.c_[xy, np.ones(len(xy))], columns.xy, rcond=None)[0]
    along, across = (fit[0] / np.linalg.norm(fit[0]), fit[1] / np.linalg.norm(fit[1]))
    speed_2d = np.hypot(state.u[near], state.v[near])
    flow = np.array([np.mean(state.u[near] * state.depth[near]), np.mean(state.v[near] * state.depth[near])])
    if abs(flow @ across) > abs(flow @ along):
        along, across = across, along
    along = along * np.sign(flow @ along)
    across = np.array([-along[1], along[0]])
    s, n = (columns.xy - center) @ along, (columns.xy - center) @ across
    half = columns.dx / 2.0

    def boxes(chosen):
        return [[(s[c] - half, n[c] - half), (s[c] + half, n[c] - half), (s[c] + half, n[c] + half), (s[c] - half, n[c] + half)] for c in np.flatnonzero(chosen)]

    speed_3d = view.speed
    wet_2d, wet_3d = state.depth[near] > cfg.wet_depth, view.depth > cfg.wet_depth
    shown = (np.abs(s) <= args.around + 1) & (np.abs(n) <= args.across + 1)
    top = np.ceil(10 * np.percentile(np.r_[speed_2d[shown & wet_2d], speed_3d[shown & wet_3d]], 99.5)) / 10
    cmap = LinearSegmentedColormap.from_list("velocity", BLUES)
    scale = dict(cmap=cmap, clim=(0.0, top), edgecolors="face", linewidths=0.2)

    plt.rcParams.update({"font.family": "sans-serif", "font.size": 9, "text.color": INK, "axes.labelcolor": MUTED, "xtick.color": MUTED, "ytick.color": MUTED, "axes.edgecolor": "#d1d9e0"})
    fig = plt.figure(figsize=(9.6, 4.9), dpi=160, facecolor="white")
    grid = fig.add_gridspec(2, 2, height_ratios=[1, 0.72], hspace=0.38, wspace=0.09, left=0.065, right=0.895, top=0.94, bottom=0.105)
    local = [np.c_[(np.asarray(part.exterior.coords)[:, :2] - center) @ along, (np.asarray(part.exterior.coords)[:, :2] - center) @ across] for part in getattr(structure, "geoms", [structure])]
    for k, (title, values, wet) in enumerate((("TELEMAC-2D, averaged over the depth", speed_2d, wet_2d), ("OpenFOAM, averaged over the depth", speed_3d, wet_3d))):
        ax = fig.add_subplot(grid[0, k])
        ax.set_facecolor(DRY)
        ax.add_collection(PolyCollection(boxes(shown & wet), array=values[shown & wet], **scale))
        for ring in local:
            ax.fill(ring[:, 0], ring[:, 1], color=STRUCTURE, zorder=3)
        ax.set(xlim=(-args.around, args.around), ylim=(-args.across, args.across), aspect="equal", ylabel="" if k else "across [m]")
        ax.tick_params(labelleft=not k)
        ax.set_title(title, loc="left", fontsize=10, color=INK)
        ax.annotate("flow", xy=(-args.around + 5.2, args.across - 1.6), xytext=(-args.around + 0.8, args.across - 1.6), va="center", arrowprops={"arrowstyle": "->", "color": INK}, color=INK, zorder=4)
        if k == 1:
            row = n[np.argmin(np.hypot(s + 4.0, n))]
            ax.axhline(row, color=INK, linewidth=0.8, linestyle=(0, (4, 3)), zorder=2)

    # the row of columns through the structure, as it lies in the mesh
    ax = fig.add_subplot(grid[1, :])
    ax.set_facecolor("white")
    chosen = np.flatnonzero((np.abs(n - row) < 0.25 * columns.dx) & (np.abs(s) <= args.around + 1))
    datum = float(np.min(columns.bed[chosen]))
    quads, values, bed, surface = [], [], [], []
    for column in chosen[np.argsort(s[chosen])]:
        cells = np.flatnonzero(columns.cell_column == column)
        levels = columns.bed[column] + np.r_[0.0, np.cumsum(columns.thickness[cells])] - datum
        for cell, low, high in zip(cells, levels[:-1], levels[1:]):
            if alpha[cell] >= 0.5:
                quads.append([(s[column] - half, low), (s[column] + half, low), (s[column] + half, high), (s[column] - half, high)])
                values.append(np.linalg.norm(velocity[cell]))
        bed.append((s[column], columns.bed[column] - datum))
        surface.append((s[column], columns.bed[column] - datum + view.depth[column] if view.depth[column] > cfg.wet_depth else np.nan))
    maps = ax.add_collection(PolyCollection(quads, array=np.array(values), **scale))
    bed, surface = np.array(bed), np.array(surface)
    high = np.nanmax(surface[:, 1]) + 0.12
    low = bed[:, 1].min() - 0.1
    gap = np.flatnonzero(np.diff(bed[:, 0]) > 1.5 * columns.dx)
    ax.fill_between(bed[:, 0], low, bed[:, 1], step="mid", color="#e4ddd0", linewidth=0)
    for at in gap:
        ax.fill_between([bed[at, 0] + half, bed[at + 1, 0] - half], low, high, color=STRUCTURE, linewidth=0, zorder=3)
        surface = np.insert(surface, at + 1, (bed[at, 0] + half, np.nan), axis=0)
    ax.plot(surface[:, 0], surface[:, 1], color=INK, linewidth=1.2)
    ax.set(xlim=(-args.around, args.around), ylim=(low, high), xlabel="distance from the pier along the flow [m]", ylabel="height [m]")
    stretch = (ax.get_window_extent().height / (high - low)) / (ax.get_window_extent().width / (2 * args.around))
    ax.set_title(f"OpenFOAM, section along the dashed line (heights {stretch:.0f} times enlarged)", loc="left", fontsize=10, color=INK)
    for ax in fig.axes:
        ax.tick_params(length=0)
        ax.spines[["top", "right"]].set_visible(False)
    bar = fig.colorbar(maps, cax=fig.add_axes((0.915, 0.22, 0.014, 0.6)), extend="max")
    bar.set_label("velocity [m/s]", color=MUTED)
    bar.outline.set_visible(False)
    bar.ax.tick_params(length=0)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.out, dpi=160)
    print(f"{args.out} (t = {time} s, velocities up to {top:.1f} m/s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
