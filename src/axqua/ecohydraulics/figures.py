"""The figures of the ecohydraulic evaluations."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from axqua.calibration_report import COLORS, GRID, INK, INK2, MUTED, SURFACE, _style
from axqua.survey.field import FlowField

WATER = "#d6e6f7"
#: The two ways of swimming, in the diagram and on the blue map alike.
MODE_COLORS = (COLORS[1], COLORS[3])


def _axes(ax, xlabel: str, ylabel: str, title: str) -> None:
    ax.set_facecolor(SURFACE)
    ax.set_xlabel(xlabel, color=INK2)
    ax.set_ylabel(ylabel, color=INK2)
    ax.set_title(title, loc="left", color=INK, fontsize=10)
    ax.grid(color=GRID, lw=0.7)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _save(fig, path: Path) -> Path:
    import matplotlib.pyplot as plt

    fig.patch.set_facecolor(SURFACE)
    fig.savefig(path, dpi=160, facecolor=SURFACE, bbox_inches="tight")
    plt.close(fig)
    return path


def _spread(values: list[float], gap: float) -> list[float]:
    """Heights for labels at the ends of lines, at least *gap* apart, in the order of *values*."""
    order = np.argsort(values)
    out = np.array(values, dtype=float)
    for before, after in zip(order[:-1], order[1:]):
        out[after] = max(out[after], out[before] + gap)
    return list(out)


def habitat_figure(curves, path: Path, *, regimes=((), ())) -> Path:
    """The suitable area over the discharge, one panel per species. The bars above show the natural and the present flow regime where the case names them."""
    plt = _style()
    species = list(dict.fromkeys(c.stage.species for c in curves))
    columns = min(len(species), 3)
    fig, axes = plt.subplots(math.ceil(len(species) / columns), columns, figsize=(5.4 * columns, 3.6 * math.ceil(len(species) / columns)), squeeze=False, layout="constrained")
    for ax in axes.ravel()[len(species):]:
        ax.set_visible(False)
    for ax, name in zip(axes.ravel(), species):
        own = [c for c in curves if c.stage.species == name]
        top = max(float(c.suitable.max()) for c in own) or 1.0
        _axes(ax, "discharge [m³/s]", "suitable area [m²]", name[:1].upper() + name[1:])
        for color, c in zip(COLORS, own):
            ax.plot(c.discharge, c.suitable, color=color, lw=2, marker="o", ms=5, mec=SURFACE, mew=1, zorder=3)
        low, high = float(own[0].discharge[0]), float(own[0].discharge[-1])
        for c, y in zip(own, _spread([float(c.suitable[-1]) for c in own], 0.07 * top)):
            ax.annotate(c.stage.name, (high, y), xytext=(8, 0), textcoords="offset points", va="center", color=INK2, fontsize=9, annotation_clip=False)
        ax.set_ylim(0, 1.05 * top)
        ax.set_xlim(low - 0.03 * (high - low), high + 0.03 * (high - low))
        shown = [(label, regime) for label, regime in zip(("natural regime", "present regime"), regimes) if regime]
        for i, (label, regime) in enumerate(shown):
            y = 1.10 * top + 0.10 * top * i
            ax.plot(sorted(regime), [y, y], color=(MUTED, INK2)[i], lw=5, solid_capstyle="butt")
            ax.annotate(label, (max(regime), y), xytext=(5, 0), textcoords="offset points", va="center", color=INK2, fontsize=8, annotation_clip=False)
        if shown:
            ax.set_ylim(0, (1.10 + 0.10 * len(shown)) * top)
    return _save(fig, path)


def _map(ax, flow: FlowField, around: np.ndarray) -> None:
    """The frame of a map around the nodes *around*."""
    x, y = flow.x[around], flow.y[around]
    margin = 0.03 * max(np.ptp(x), np.ptp(y), 1.0)
    ax.set_xlim(x.min() - margin, x.max() + margin)
    ax.set_ylim(y.min() - margin, y.max() + margin)
    ax.set_aspect("equal")
    ax.set_xticks([])
    ax.set_yticks([])
    for side in ax.spines.values():
        side.set_visible(False)
    width = np.ptp(ax.get_xlim())
    bar = 10 ** math.floor(math.log10(width / 3))
    bar = next(m * bar for m in (5, 2, 1) if m * bar <= width / 3)
    x0, y0 = ax.get_xlim()[0] + 0.02 * width, ax.get_ylim()[0] + 0.02 * np.ptp(ax.get_ylim())
    ax.plot([x0, x0 + bar], [y0, y0], color=INK, lw=3, solid_capstyle="butt")
    ax.annotate(f"{bar:g} m", (x0 + bar / 2, y0), xytext=(0, 4), textcoords="offset points", ha="center", color=INK2, fontsize=8)


def _shade(ax, flow: FlowField, nodes: np.ndarray, color: str, **kwargs) -> None:
    """Fill the triangles whose corners are all in *nodes*."""
    from matplotlib.tri import Triangulation

    keep = nodes[flow.triangles].all(axis=1)
    if keep.any():
        from matplotlib.colors import ListedColormap

        ax.tripcolor(Triangulation(flow.x, flow.y, flow.triangles[keep]), np.zeros(int(keep.sum())), cmap=ListedColormap([color]), **kwargs)


def _values(ax, flow: FlowField, nodes: np.ndarray, values: np.ndarray, cmap, limit: float, label: str):
    from matplotlib.tri import Triangulation

    keep = nodes[flow.triangles].any(axis=1) & np.isfinite(values[flow.triangles]).any(axis=1)
    if not keep.any():
        return
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        mean = np.nanmean(np.where(np.isfinite(values), values, np.nan)[flow.triangles[keep]], axis=1)
    image = ax.tripcolor(Triangulation(flow.x, flow.y, flow.triangles[keep]), mean, cmap=cmap, vmin=0, vmax=limit)
    bar = ax.figure.colorbar(image, ax=ax, shrink=0.7, extend="max")
    bar.set_label(label, color=INK2)
    bar.outline.set_visible(False)


def _blues():
    from matplotlib.colors import LinearSegmentedColormap

    return LinearSegmentedColormap.from_list("axqua_blue", ["#e4eefa", "#2a78d6", "#0d2f5c"])


def _oranges():
    """For a quantity shown beside light blue water."""
    from matplotlib.colors import LinearSegmentedColormap

    return LinearSegmentedColormap.from_list("axqua_orange", ["#fbe0d2", "#eb6834", "#6e2409"])


def stranding_figure(flow: FlowField, flows: dict[float, FlowField], found, fall, path: Path) -> Path:
    """Left: the places that are cut off, on the water at the lowest discharge. Right: how fast the water falls on the bars."""
    plt = _style()
    panels = [p for p in (found, fall) if p is not None]
    fig, axes = plt.subplots(1, len(panels), figsize=(7.0 * len(panels), 5.0), squeeze=False, layout="constrained")
    axes = list(axes[0])
    if found is not None:
        ax, lowest, highest = axes.pop(0), flows[min(flows)], flows[max(flows)]
        _shade(ax, highest, highest.wet, "#eceae4")
        _shade(ax, lowest, lowest.wet, WATER)
        # a place that is a pool at one discharge and behind fast water at another one is shown as a pool
        pools, behind = [p for p in found.pools if not p.fast], [p for p in found.pools if p.fast]
        for places, color in ((behind, COLORS[6]), (pools, COLORS[1])):
            nodes = np.zeros(len(flow.x), dtype=bool)
            for place in places:
                nodes[place.nodes] = True
                ax.plot(place.x, place.y, "o", ms=5 + min(math.sqrt(place.area), 14), mfc="none", mec=color, mew=1.6)
            if nodes.any():
                _shade(ax, flow, nodes, color)
        _map(ax, highest, highest.wet)
        spots = lambda places: len({(round(p.x), round(p.y)) for p in places})  # noqa: E731
        ax.set_title(f"Cut off between {max(flows):g} and {min(flows):g} m³/s: {spots(pools)} pools (orange)" + (f", {spots(behind)} places behind fast water (violet)" if behind else "") + f"\nblue: water at {min(flows):g} m³/s, gray: only at {max(flows):g} m³/s", loc="left", fontsize=10, color=INK)
    if fall is not None:
        ax = axes.pop(0)
        zone = np.isfinite(fall.rates)
        remaining = flow.wet & ~zone
        _shade(ax, flow, remaining, WATER)
        limit = max(float(np.nanquantile(fall.rates, 0.95)), 1e-6) if zone.any() else 1.0
        _values(ax, flow, zone, fall.rates, _oranges(), limit, "falling rate [cm/min]")
        _map(ax, flow, flow.wet | zone)
        ax.set_title(f"{fall.dry_share:.0f} % of the wetted area falls dry, at {fall.rate:.2f} cm/min\nmean way to the water {fall.way:.1f} m, longest {fall.longest_way:.1f} m", loc="left", fontsize=10, color=INK)
    return _save(fig, path)


def passage_figure(flows: dict[float, FlowField], found: dict, path: Path) -> Path:
    """The strength the hardest stretch takes over the discharge, and the route of one discharge on the velocity of the water."""
    plt = _style()
    discharges = [q for q in flows]
    modes = list(dict.fromkeys(mode for _, mode in found))
    several = len(discharges) > 1
    fig, axes = plt.subplots(1, 2 if several else 1, figsize=(12.5 if several else 7.5, 4.6), width_ratios=[1, 1.5] if several else [1], squeeze=False, layout="constrained")
    axes = list(axes[0])
    if several:
        ax = axes.pop(0)
        _axes(ax, "discharge [m³/s]", "strength the hardest stretch takes [%]", "Do the fish get through?")
        effort = {mode: np.array([100 * found[(q, mode)].effort for q in discharges]) for mode in modes}
        finite = np.concatenate([e[np.isfinite(e)] for e in effort.values()])
        top = 1.15 * max(150.0, float(finite.max()) if finite.size else 0.0)
        ax.axhspan(0, 100, color="#e9f6f0", zorder=0)
        ax.axhline(100, color=INK2, lw=1)
        ax.annotate("passable below 100 %", (discharges[0], 100), xytext=(0, -12), textcoords="offset points", color=INK2, fontsize=8)
        labels = []
        for color, mode in zip(MODE_COLORS, modes):
            y = np.where(np.isfinite(effort[mode]), effort[mode], np.nan)
            ax.plot(discharges, y, color=color, lw=2, marker="o", ms=6, mec=SURFACE, mew=1, zorder=3)
            none = [q for q, e in zip(discharges, effort[mode]) if not np.isfinite(e)]
            ax.plot(none, [0.97 * top] * len(none), ls="", marker="x", ms=7, mew=2, color=color, zorder=3, clip_on=False)
            labels.append((mode, color, y[-1] if np.isfinite(y[-1]) else 0.97 * top))
        for (mode, color, _), y in zip(labels, _spread([y for *_, y in labels], 0.06 * top)):
            ax.annotate(mode, (discharges[-1], y), xytext=(9, 0), textcoords="offset points", va="center", color=INK2, fontsize=9, annotation_clip=False)
        blocked = [q for i, q in enumerate(discharges) if any(not np.isfinite(e[i]) for e in effort.values())]
        if blocked:
            ax.annotate("no way", (blocked[-1], 0.97 * top), xytext=(8, 0), textcoords="offset points", va="center", color=INK2, fontsize=8)
        ax.set_ylim(0, top)
    ax = axes.pop(0)
    shown = next((q for q in discharges for mode in modes[:1] if len(found[(q, mode)].nodes)), next((q for q in discharges if any(len(found[(q, m)].nodes) for m in modes)), discharges[0]))
    flow = flows[shown]
    _values(ax, flow, flow.wet, np.where(flow.wet, flow.speed, np.nan), _blues(), max(float(np.quantile(flow.speed[flow.wet], 0.98)), 0.1), "velocity [m/s]")
    for color, mode in zip(MODE_COLORS, modes):
        route = found[(shown, mode)]
        if not len(route.nodes):
            continue
        ax.plot(flow.x[route.nodes], flow.y[route.nodes], color=color, lw=2.2, label=f"{mode}: {100 * route.effort:.0f} % of its strength")
        if route.hardest is not None:
            ax.plot(route.hardest.x, route.hardest.y, "o", ms=9, mfc="none", mec=INK, mew=1.8)
    if ax.get_legend_handles_labels()[0]:
        ax.legend(loc="best", frameon=False, fontsize=8, labelcolor=INK2)
    _map(ax, flow, flow.wet)
    ax.set_title(("Route" if not several else f"Route at {shown:g} m³/s") + ", circle: fastest place of the hardest stretch", loc="left", fontsize=10, color=INK)
    return _save(fig, path)


def comparison_figure(stages: list[dict], discharges: list[float], path: Path) -> Path:
    """The suitable area before and after the measures over the discharge, one panel per lifestage."""
    plt = _style()
    columns = 2 if len(stages) == 4 else min(len(stages), 3)
    fig, axes = plt.subplots(math.ceil(len(stages) / columns), columns, figsize=(4.6 * columns, 3.2 * math.ceil(len(stages) / columns)), squeeze=False, layout="constrained")
    for ax in axes.ravel()[len(stages):]:
        ax.set_visible(False)
    for ax, stage in zip(axes.ravel(), stages):
        top = max(*stage["before"], *stage["after"], 1.0)
        _axes(ax, "discharge [m³/s]", "suitable area [m²]", stage["stage"][:1].upper() + stage["stage"][1:])
        ends = _spread([stage["before"][-1], stage["after"][-1]], 0.08 * top)
        for name, color, y in zip(("before", "after"), (MUTED, COLORS[0]), ends):
            ax.plot(discharges, stage[name], color=color, lw=2, marker="o", ms=6, mec=SURFACE, mew=1, zorder=3)
            ax.annotate(name, (discharges[-1], y), xytext=(8, 0), textcoords="offset points", va="center", color=INK2, fontsize=9, annotation_clip=False)
        ax.set_ylim(0, 1.1 * top)
    return _save(fig, path)


__all__ = ["comparison_figure", "habitat_figure", "passage_figure", "stranding_figure"]
