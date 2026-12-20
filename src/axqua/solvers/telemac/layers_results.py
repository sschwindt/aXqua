"""What a TELEMAC-3D run with layers of different temperature found: the temperatures over the depth at the deepest place, the temperature of the water at the outlets, and the heat through the surface."""

from __future__ import annotations

import logging
import re
from pathlib import Path

import numpy as np
import pandas as pd

from axqua.core import selafin
from axqua.solvers.telemac import layers, sortie

log = logging.getLogger("axqua.layers")

#: The folder of the tables and the figure below ``postprocessing``.
FOLDER = "temperature-layers"

#: The water is called layered where the surface is warmer or colder than the bed by this much [K].
LAYERED = 1.0

#: The terms of the heat budget, in the order of the listing.
BUDGET_TERMS = ("solar", "longwave", "latent", "sensible")

_ITERATION = re.compile(r"ITERATION\s+\d+\s+TIME.*\(\s*([-+0-9.Ee]+)\s*S\s*\)")
_FLUX = re.compile(r"\s*FLUX BOUNDARY\s+(\d+)\s*:\s*([-+0-9.EeDd]+)")


def read_budget(listing: str | Path) -> pd.DataFrame:
    """The energy through the surface since the start [J], per term, from the listing of a run."""
    rows = []
    with open(listing, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if layers.MARKER in line:
                rows.append([float(v) for v in line.split(layers.MARKER)[1].split()])
    return pd.DataFrame(rows, columns=["time_s", *BUDGET_TERMS])


def boundary_temperatures(listing: str | Path) -> pd.DataFrame:
    """The discharge [m3/s, positive into the model] and the temperature [deg C] of the water at every liquid boundary: ``time_s``, ``boundary``, ``discharge``, ``temperature``. The temperature is the flux of heat over the flux of water, so it is that of the water that really passes, from whatever depth."""
    rows, water, tracer, time = [], {}, None, None
    with open(listing, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if found := _ITERATION.search(line):
                time, water, tracer = float(found.group(1)), {}, None
            elif "BOUNDARY FLUXES FOR WATER" in line:
                tracer = False
            elif "BOUNDARY FLUXES FOR TRACER" in line:
                tracer = True
            elif tracer is not None and time is not None and (found := _FLUX.match(line)):
                number, flux = int(found.group(1)), float(found.group(2).upper().replace("D", "E"))
                if not tracer:
                    water[number] = flux
                elif abs(water.get(number, 0.0)) > 1e-6:
                    rows.append((time, number, water[number], flux / water[number]))
    return pd.DataFrame(rows, columns=["time_s", "boundary", "discharge", "temperature"])


def _node_areas(x, y, triangles) -> np.ndarray:
    a, b, c = triangles.T
    area = 0.5 * np.abs((x[b] - x[a]) * (y[c] - y[a]) - (x[c] - x[a]) * (y[b] - y[a]))
    return np.bincount(triangles.ravel(), weights=np.repeat(area / 3.0, 3), minlength=x.size)


def over_depth(cfg) -> tuple[pd.DataFrame, pd.DataFrame, tuple[float, float]]:
    """``(per result, profiles, place)``: the temperatures of every result at the deepest place of the first one, and their means over the surface and over the whole water. The steepest change over the depth is the boundary between the layers (``boundary_elevation``), where the surface and the bed differ by at least :data:`LAYERED`."""
    result = selafin.SelafinFile(cfg.model_path(cfg.results3d_unsteady_slf))
    plan = selafin.read_slf(cfg.model_path(cfg.geometry_slf))
    x, y = np.asarray(plan["x"], float), np.asarray(plan["y"], float)
    areas = _node_areas(x, y, np.asarray(plan["ikle"]))
    names = {key: next(n for n in result.var_names if n.startswith(key))
             for key in ("ELEVATION Z", "TEMPERATURE")}
    rows, profiles, place = [], [], None
    for k, time in enumerate(result.times):
        values = result.frame(k, list(names.values()))
        z, t = (np.asarray(values[names[key]], float).reshape(result.nplan, -1)
                for key in ("ELEVATION Z", "TEMPERATURE"))
        depth = z[-1] - z[0]
        if place is None:
            place = int(np.argmax(depth))
        wet = depth > 0.1
        volume = (np.diff(z, axis=0) * areas)[:, wet]
        mean = float((volume * 0.5 * (t[1:] + t[:-1])[:, wet]).sum() / max(volume.sum(), 1e-9))
        column, heights = t[:, place], z[:, place]
        gradient = np.abs(np.diff(column)) / np.maximum(np.diff(heights), 1e-6)
        step = int(np.argmax(gradient))
        layered = abs(column[-1] - column[0]) >= LAYERED
        rows.append({"time_s": float(time), "surface": column[-1], "bed": column[0],
                     "boundary_elevation": 0.5 * (heights[step] + heights[step + 1]) if layered else np.nan,
                     "surface_mean": float(np.average(t[-1, wet], weights=areas[wet])),
                     "mean": mean})
        profiles.append(pd.DataFrame({"time_s": float(time), "elevation": heights, "temperature": column}))
    return pd.DataFrame(rows), pd.concat(profiles, ignore_index=True), (float(x[place]), float(y[place]))


def evaluate(cfg, cas_name: str) -> dict:
    """Write ``layers.csv``, ``profiles.csv``, ``outlets.csv``, ``heat-budget.csv`` and ``layers.png`` of the run of *cas_name* to ``postprocessing/temperature-layers/``."""
    from axqua.solvers.telemac import unsteady

    table, profiles, place = over_depth(cfg)
    folder = Path(cfg.postprocessing_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    table.to_csv(folder / "layers.csv", index=False, float_format="%.4f")
    profiles.to_csv(folder / "profiles.csv", index=False, float_format="%.4f")
    outlets = pd.DataFrame(columns=["time_s", "boundary", "discharge", "temperature"])
    listing = sortie.latest_sortie(cfg.model_dir, cas_name)
    if listing is not None:
        outlets = boundary_temperatures(listing)
        names = {b.index: b.name or f"{b.kind} {b.index}" for b in unsteady._load_liquids(cfg)}
        outlets["boundary"] = outlets["boundary"].map(lambda k: names.get(k, str(k)))
        outlets.to_csv(folder / "outlets.csv", index=False, float_format="%.4f")
        budget = read_budget(listing)
        if not budget.empty:
            budget.to_csv(folder / "heat-budget.csv", index=False, float_format="%.6e")
    figure = plot(folder / "layers.png", table, profiles, outlets[outlets["discharge"] < 0.0])
    first, last = table.iloc[0], table.iloc[-1]
    summary = (f"deepest place ({place[0]:.0f}, {place[1]:.0f}): surface {first['surface']:.1f} -> "
               f"{last['surface']:.1f} deg C, bed {first['bed']:.1f} -> {last['bed']:.1f} deg C")
    if np.isfinite(last["boundary_elevation"]):
        summary += f", boundary between the layers at {last['boundary_elevation']:.1f} m"
    log.info("%s -> %s", summary, folder)
    return {"folder": folder, "table": table, "outlets": outlets, "figure": figure, "summary": summary}


def plot(path: str | Path, table: pd.DataFrame, profiles: pd.DataFrame, outlets: pd.DataFrame) -> Path:
    """The temperature over height and time at the deepest place, and below it that of the surface, the bed and the water at the outlets."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    n = len(table)
    hours = table["time_s"].to_numpy() / 3600.0
    z = profiles["elevation"].to_numpy().reshape(n, -1)
    t = profiles["temperature"].to_numpy().reshape(n, -1)
    fig, (top, below) = plt.subplots(2, 1, figsize=(7.2, 5.6), sharex=True, layout="constrained",
                                     gridspec_kw={"height_ratios": [3, 2]})
    if n > 1:
        shade = top.contourf(np.repeat(hours[:, None], z.shape[1], axis=1), z, t, levels=14, cmap="Blues_r")
        fig.colorbar(shade, ax=top, label="water temperature [°C]")
    top.set_ylabel("elevation [m a.s.l.]")
    for name, color in (("surface", "#a1234f"), ("bed", "#1f5f8b")):
        below.plot(hours, table[name], color=color, lw=2.0, label=name)
    for k, (name, part) in enumerate(outlets.groupby("boundary", sort=False)):
        below.plot(part["time_s"] / 3600.0, part["temperature"], color="0.25", lw=1.6,
                   ls=("--", ":", "-.", (0, (1, 3)))[k % 4], label=f"water at {name}")
    below.set_xlabel("hours after the start")
    below.set_ylabel("water temperature [°C]")
    below.legend(frameon=False, fontsize=8)
    for ax in (top, below):
        ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return Path(path)
