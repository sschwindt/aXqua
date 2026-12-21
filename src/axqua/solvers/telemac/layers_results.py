"""What a TELEMAC-3D run with layers of different temperature found: the temperatures over the depth at the deepest place, the temperature of the water at the outlets, and the heat through the surface. Where the inflow brings fine sediment (GAIA), also where the turbid water runs, what leaves through the outlets and what settles in the lake."""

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

#: Water counts as turbid where it holds this share of the highest concentration of the inflow.
TURBID = 0.5

#: Turbid water at the bed has plunged below clearer water where it fills less than this share of the depth.
PLUNGED = 0.8

#: The folder of the tables and the figure of the turbid water below ``postprocessing``.
TURBID_FOLDER = "turbid-water"

#: The terms of the heat budget, in the order of the listing.
BUDGET_TERMS = ("solar", "longwave", "latent", "sensible")

_ITERATION = re.compile(r"ITERATION\s+\d+\s+TIME.*\(\s*([-+0-9.Ee]+)\s*S\s*\)")
_FLUX = re.compile(r"\s*FLUX BOUNDARY\s+(\d+)\s*:\s*([-+0-9.EeDd]+)")
#: A number of the listing; Fortran leaves out the E of an exponent of three digits (``-0.2085324-208``).
_EXPONENT = re.compile(r"(?<=\d)([-+]\d{3})$")
_TRACER = re.compile(r"BOUNDARY FLUXES FOR TRACER\s+(\d+)")
_BED_MASS = re.compile(r"^\s*TOTAL MASS\s*=\s*([-+0-9.EeDd]+)\s*\(\s*KG")
_BED_START = re.compile(r"^\s*TOTAL MASS OF CLASS\s+(\d+)\s*=\s*([-+0-9.EeDd]+)")
_CLASS = re.compile(r"SEDIMENT CLASS NUMBER\s*=\s*(\d+)")


def read_budget(listing: str | Path) -> pd.DataFrame:
    """The energy through the surface since the start [J], per term, from the listing of a run."""
    rows = []
    with open(listing, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if layers.MARKER in line:
                rows.append([float(v) for v in line.split(layers.MARKER)[1].split()])
    return pd.DataFrame(rows, columns=["time_s", *BUDGET_TERMS])


def _number(text: str) -> float:
    """A number as the listing prints it."""
    return float(_EXPONENT.sub(r"E\1", text.strip().upper().replace("D", "E")))


def _boundary_fluxes(listing: str | Path, tracer: int) -> list[tuple[int | float, ...]]:
    """``(time, boundary, discharge, flux of the tracer)`` at every liquid boundary with a flow, from the balances of the listing; the tracers are numbered as TELEMAC numbers them."""
    rows, water, reading, time = [], {}, None, None
    with open(listing, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if found := _ITERATION.search(line):
                time, water, reading = float(found.group(1)), {}, None
            elif "BOUNDARY FLUXES FOR WATER" in line:
                reading = "water"
            elif found := _TRACER.search(line):
                reading = "tracer" if int(found.group(1)) == tracer else None
            elif reading is not None and time is not None and (found := _FLUX.match(line)):
                number, flux = int(found.group(1)), _number(found.group(2))
                if reading == "water":
                    water[number] = flux
                elif abs(water.get(number, 0.0)) > 1e-6:
                    rows.append((time, number, water[number], flux))
            elif line.strip() and not line.startswith(" ") and not _FLUX.match(line):
                reading = None if reading == "tracer" else reading
    return rows


def boundary_temperatures(listing: str | Path) -> pd.DataFrame:
    """The discharge [m3/s, positive into the model] and the temperature [deg C] of the water at every liquid boundary: ``time_s``, ``boundary``, ``discharge``, ``temperature``. The temperature is the flux of heat over the flux of water, so it is that of the water that really passes, from whatever depth. It is TELEMAC's tracer 1; GAIA's suspended sediment follows it."""
    rows = [(t, b, q, flux / q) for t, b, q, flux in _boundary_fluxes(listing, 1)]
    return pd.DataFrame(rows, columns=["time_s", "boundary", "discharge", "temperature"])


def boundary_sediment(listing: str | Path, *, tracer: int) -> pd.DataFrame:
    """The suspended sediment that passes every liquid boundary: ``time_s``, ``boundary``, ``discharge`` [m3/s, positive into the model], ``concentration`` [kg/m3] (the flux of sediment over that of water, so that of the water that really passes) and ``sediment`` [kg/s, positive into the model]. *tracer* is the number TELEMAC gives the class, after the temperature."""
    rows = [(t, b, q, flux / q, flux) for t, b, q, flux in _boundary_fluxes(listing, tracer)]
    return pd.DataFrame(rows, columns=["time_s", "boundary", "discharge", "concentration", "sediment"])


def read_bed_mass(listing: str | Path) -> pd.DataFrame:
    """The mass of GAIA's classes in the bed [kg], summed over the classes, at the start (GAIA's initial mass, time 0) and after every balance of the listing: ``time_s``, ``in_bed``. A class is counted once per time, also where the final balance repeats it."""
    rows, time, masses, number = [], None, {}, None
    with open(listing, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if found := _BED_START.match(line):         # printed once, at time 0
                masses[int(found.group(1))] = _number(found.group(2))
            elif found := _ITERATION.search(line):
                new = float(found.group(1))
                if new != time:
                    if masses:                      # before the first iteration: GAIA's initial mass
                        rows.append((0.0 if time is None else time, sum(masses.values())))
                    masses = {}
                time = new
            elif found := _CLASS.search(line):
                number = int(found.group(1))
            elif (found := _BED_MASS.match(line)) and time is not None:
                masses[number] = _number(found.group(1))
    if masses:
        rows.append((time, sum(masses.values())))
    table = pd.DataFrame(rows, columns=["time_s", "in_bed"])
    return table.drop_duplicates("time_s", keep="last").reset_index(drop=True)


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


def turbid_water(cfg, highest: float) -> pd.DataFrame:
    """Per result of the run: ``suspended`` [kg], the sediment in the water; ``bed_area`` [m2], where the water at the bed is turbid (:data:`TURBID` of the *highest* concentration of the inflow [kg/m3]); ``underflow_area`` [m2], where that turbid water runs below clearer water (it fills less than :data:`PLUNGED` of the depth); and ``plunge_depth`` [m], the shallowest water in which it does so, the depth at which the inflow dives below the water of the lake."""
    result = selafin.SelafinFile(cfg.model_path(cfg.results3d_unsteady_slf))
    plan = selafin.read_slf(cfg.model_path(cfg.geometry_slf))
    x, y = np.asarray(plan["x"], float), np.asarray(plan["y"], float)
    areas = _node_areas(x, y, np.asarray(plan["ikle"]))
    level = next(n for n in result.var_names if n.startswith("ELEVATION Z"))
    sediment = [n for n in result.var_names if "SEDIMENT" in n.upper()]
    columns = np.arange(x.size)
    rows = []
    for k, time in enumerate(result.times):
        values = result.frame(k, [level, *sediment])
        z = np.asarray(values[level], float).reshape(result.nplan, -1)
        c = sum(np.asarray(values[n], float).reshape(result.nplan, -1) for n in sediment)
        depth = z[-1] - z[0]
        mass = float((np.diff(z, axis=0) * 0.5 * (c[1:] + c[:-1]) * areas).sum())
        turbid = (c[0] >= TURBID * highest) & (depth > 0.1)
        # the top of the turbid water: the first plane above the bed whose concentration is less than half of that at the bed
        clearer = c < 0.5 * c[0]
        top = np.where(clearer.any(axis=0), clearer.argmax(axis=0), result.nplan - 1)
        share = (z[top, columns] - z[0]) / np.maximum(depth, 1e-6)
        plunged = turbid & (share < PLUNGED)
        rows.append({"time_s": float(time), "suspended": mass, "bed_area": float(areas[turbid].sum()),
                     "underflow_area": float(areas[plunged].sum()),
                     "plunge_depth": float(depth[plunged].min()) if plunged.any() else np.nan})
    return pd.DataFrame(rows)


def _sediment(cfg, listing: Path, names: dict) -> dict | None:
    """The turbid water of the run: the tables of :data:`TURBID_FOLDER`, its figure and a sentence, None where the run had no suspended sediment."""
    m = cfg.morphodynamics
    if not (m.enabled and m.suspended_classes) or listing is None:
        return None
    # GAIA's classes are TELEMAC's tracers after the temperature; with several, their sum
    fluxes = [boundary_sediment(listing, tracer=2 + k) for k in range(m.suspended_classes)]
    outlets = fluxes[0].copy()
    for other in fluxes[1:]:
        outlets["sediment"] += other["sediment"].to_numpy()
        outlets["concentration"] += other["concentration"].to_numpy()
    if outlets.empty:
        return None
    outlets["boundary"] = outlets["boundary"].map(lambda k: names.get(k, str(k)))
    entering = outlets[outlets["discharge"] > 0.0]
    highest = float(entering["concentration"].max()) if not entering.empty else 0.0
    if highest <= 0.0:
        return None
    folder = Path(cfg.postprocessing_dir) / TURBID_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    outlets.to_csv(folder / "outlets.csv", index=False, float_format="%.6g")
    water = turbid_water(cfg, highest)
    bed = read_bed_mass(listing)
    if not bed.empty:
        water = pd.merge_asof(water.sort_values("time_s"), bed.sort_values("time_s"), on="time_s",
                              direction="nearest")
    water.to_csv(folder / "turbid-water.csv", index=False, float_format="%.6g")
    passed = _passed(outlets, float(water["time_s"].iloc[-1]))
    entered = sum(v for v in passed.values() if v > 0.0)
    left = {name: -v for name, v in passed.items() if v < 0.0}
    settled = float(water["in_bed"].iloc[-1] - water["in_bed"].iloc[0]) if "in_bed" in water else np.nan
    stored = float(water["suspended"].iloc[-1] - water["suspended"].iloc[0])
    figure = plot_turbid(folder / "turbid-water.png", outlets, water)
    summary = (f"turbid water: {entered / 1000.0:.1f} t of sediment entered, "
               + ", ".join(f"{v / 1000.0:.1f} t left through {k}" for k, v in left.items())
               + (f", {settled / 1000.0:.1f} t settled in the lake ({100.0 * settled / entered:.0f} %)"
                  if entered > 0.0 and np.isfinite(settled) else "")
               + f", {water['suspended'].iloc[-1] / 1000.0:.1f} t still in the water at the end")
    if entered > 0.0 and np.isfinite(settled):
        gap = entered - sum(left.values()) - settled - stored
        summary += f" (the balance closes within {100.0 * abs(gap) / entered:.1f} %)"
    arrivals = []
    for name, part in outlets[outlets["discharge"] < 0.0].groupby("boundary", sort=False):
        reached = part[part["concentration"] >= 0.1 * highest]
        if not reached.empty:
            arrivals.append(f"{name} after {reached['time_s'].iloc[0] / 60.0:.0f} min")
    if arrivals:
        summary += "; it reached " + ", ".join(arrivals)
    deepest = water["plunge_depth"].dropna()
    if not deepest.empty:
        summary += f"; it dove below the water of the lake where {deepest.iloc[-1]:.2f} m deep"
    return {"folder": folder, "table": water, "outlets": outlets, "figure": figure, "summary": summary}


def _passed(outlets: pd.DataFrame, end: float) -> dict[str, float]:
    """The sediment [kg] that passed every line from the start to *end*, positive into the model. The listing has the fluxes only at its printouts; before the first one each line keeps its first flux."""
    integrate = getattr(np, "trapezoid", None) or np.trapz      # numpy 1 has only the old name
    passed = {}
    for name, part in outlets.groupby("boundary", sort=False):
        part = part[part["time_s"] <= end + 1e-6]
        if part.empty:
            continue
        times = np.concatenate([[0.0], part["time_s"].to_numpy()])
        fluxes = np.concatenate([[part["sediment"].iloc[0]], part["sediment"].to_numpy()])
        passed[name] = float(integrate(fluxes, times))
    return passed


def plot_turbid(path: str | Path, outlets: pd.DataFrame, water: pd.DataFrame) -> Path:
    """The concentration of the water at every liquid boundary over time, and below it the sediment in the water and in the bed of the lake."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, (top, below) = plt.subplots(2, 1, figsize=(7.2, 5.6), sharex=True, layout="constrained")
    for k, (name, part) in enumerate(outlets.groupby("boundary", sort=False)):
        kind = "entering at" if (part["discharge"] > 0.0).all() else "at"
        top.plot(part["time_s"] / 3600.0, part["concentration"], color="0.25", lw=1.6,
                 ls=("-", "--", ":", "-.")[k % 4], label=f"water {kind} {name}")
    top.set_ylabel("suspended sediment [kg/m³]")
    top.legend(frameon=False, fontsize=8)
    hours = water["time_s"] / 3600.0
    below.plot(hours, water["suspended"] / 1000.0, color="#1f5f8b", lw=2.0, label="in the water")
    if "in_bed" in water:
        below.plot(hours, water["in_bed"] / 1000.0, color="#a1234f", lw=2.0, label="in the bed")
    below.set_xlabel("hours after the start")
    below.set_ylabel("sediment [t]")
    below.legend(frameon=False, fontsize=8)
    for ax in (top, below):
        ax.spines[["top", "right"]].set_visible(False)
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return Path(path)


#: A sensor is compared where the nearest node of the plan is closer than this many median edge lengths.
NEAR_NODE = 2.0
#: The number of times the figure of the chains shows.
PROFILE_TIMES = 4


def _sensor(name: str, height: float) -> str:
    return name if not np.isfinite(height) else f"{name} {height:g} m"


def _at_height(z: np.ndarray, t: np.ndarray, height: float) -> tuple[float, bool]:
    """``(temperature, above the water)`` of the column *z*, *t* (planes from the bed up) at *height* above the bed; the mean over the depth where the height is NaN."""
    if not np.isfinite(height):
        return float((getattr(np, "trapezoid", None) or np.trapz)(t, z) / max(z[-1] - z[0], 1e-9)), False
    target = z[0] + height
    return float(np.interp(target, z, t)), bool(target > z[-1])


def compare_chains(cfg, *, start: float | None = None) -> dict | None:
    """Compare the run with the thermistor chains and profiles of the case, or None where it names none.

    The readings are those of ``heat.observations``, each sensor with its height above the bed (:func:`axqua.heat.observations.read_profiles`), at the positions of ``heat.observation_points``. A sensor without a height is compared with the mean over the depth. The simulated temperature is that of the nearest node of the plan, interpolated between the planes. Written to ``postprocessing/temperature-layers/``: ``scores.csv`` (one row per sensor), ``series.csv`` and ``chains.png``. *start* is the UTC second of the start of the run, by default the first time of the inflow table.
    """
    from axqua.heat import comparison, observations
    from axqua.solvers.telemac import unsteady

    h = cfg.heat
    if h.observations is None or h.observation_points is None:
        return None
    measured = observations.read_profiles(h.observations, utc_offset=float(h.observations_utc_offset))
    points = observations.read_points(h.observation_points, cfg.crs_epsg)
    if start is None:
        seen = layers.with_temperature(cfg)                  # the clock of the table, as the run read it
        inflow = unsteady.load_hydrograph(seen, unsteady._load_liquids(seen))
        start = inflow.origin.timestamp() - 3600.0 * float(h.inflow_utc_offset)
    plan = selafin.read_slf(cfg.model_path(cfg.geometry_slf))
    x, y, ikle = np.asarray(plan["x"], float), np.asarray(plan["y"], float), np.asarray(plan["ikle"])
    edges = np.hypot(x[ikle] - x[np.roll(ikle, 1, axis=1)], y[ikle] - y[np.roll(ikle, 1, axis=1)])
    reach = NEAR_NODE * float(np.median(edges))
    notes, nodes = [], {}
    for name, px, py in points[["id", "x", "y"]].itertuples(index=False):
        distance = np.hypot(x - px, y - py)
        node = int(np.argmin(distance))
        if distance[node] <= reach:
            nodes[name] = node
    sensors = measured[["id", "height"]].drop_duplicates()
    known = sensors[sensors["id"].isin(list(nodes))]
    left = sorted(set(sensors["id"]) - set(nodes))
    if left:
        notes.append(f"not compared, without a position in the water of the model: {', '.join(left)}")
    if known.empty:
        log.warning("no thermistor chain or logger of %s lies in the model: %s", Path(h.observations).name, "; ".join(notes))
        return None
    result = selafin.SelafinFile(cfg.model_path(cfg.results3d_unsteady_slf))
    names = {key: next(n for n in result.var_names if n.startswith(key)) for key in ("ELEVATION Z", "TEMPERATURE")}
    rows, above = [], set()
    for k, time in enumerate(result.times):
        values = result.frame(k, list(names.values()))
        z, temperature = (np.asarray(values[names[key]], float).reshape(result.nplan, -1) for key in ("ELEVATION Z", "TEMPERATURE"))
        for name, height in known.itertuples(index=False):
            node = nodes[name]
            if z[-1, node] - z[0, node] < 0.1:
                continue                                      # a dry column
            value, out = _at_height(z[:, node], temperature[:, node], height)
            if out:
                above.add(_sensor(name, height))
            rows.append((_sensor(name, height), name, height, start + float(time), value))
    simulated = pd.DataFrame(rows, columns=["id", "chain", "height", "seconds", "temperature"])
    if above:
        notes.append(f"above the water surface of the model at some time, compared at the surface: {', '.join(sorted(above))}")
    labelled = measured.assign(chain=measured["id"], id=[_sensor(n, z) for n, z in zip(measured["id"], measured["height"])])
    limits = (start + float(result.times[0]), start + float(result.times[-1]))
    table = comparison.scores(simulated[["id", "seconds", "temperature"]], labelled[["id", "seconds", "temperature"]], *limits)
    if table.empty:
        log.warning("no reading of %s falls within the run (%s to %s UTC)", Path(h.observations).name,
                    *(pd.Timestamp(v, unit="s").strftime("%Y-%m-%d %H:%M") for v in limits))
        return None
    where = simulated.drop_duplicates("id").set_index("id")
    table.insert(1, "chain", table["id"].map(where["chain"]))
    table.insert(2, "height", table["id"].map(where["height"]))
    folder = Path(cfg.postprocessing_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    table.to_csv(folder / "scores.csv", index=False, float_format="%.3f")
    simulated.to_csv(folder / "series.csv", index=False, float_format="%.4f")
    figure = plot_chains(folder / "chains.png", simulated, labelled, table, *limits)
    text = comparison.summary(table).replace("loggers", "sensors", 1)
    for note in notes:
        log.warning("thermistor chains: %s", note)
    return {"scores": table, "folder": folder, "figure": figure, "summary": text, "notes": notes}


def plot_chains(path: str | Path, simulated: pd.DataFrame, measured: pd.DataFrame, table: pd.DataFrame, start: float, end: float) -> Path:
    """One panel per chain: the temperature over the height above the bed at up to :data:`PROFILE_TIMES` times, measured as points and simulated as lines."""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap

    chains = list(dict.fromkeys(table["chain"]))
    profiles = simulated[simulated["height"].notna() & simulated["chain"].isin(chains)]
    frames = np.unique(profiles["seconds"])
    picked = frames[np.unique(np.round(np.linspace(0, frames.size - 1, min(PROFILE_TIMES, frames.size))).astype(int))] if frames.size else frames
    half = 0.5 * float(np.median(np.diff(frames))) if frames.size > 1 else 1800.0
    ramp = LinearSegmentedColormap.from_list("time", ["#9ecae1", "#08306b"])
    columns = min(3, max(1, len(chains)))
    rows = -(-len(chains) // columns)
    fig, axes = plt.subplots(rows, columns, figsize=(3.4 * columns, 3.6 * rows), sharex=True, squeeze=False)
    for ax, chain in zip(axes.flat, chains):
        for n, when in enumerate(picked):
            color = ramp(n / max(len(picked) - 1, 1))
            label = f"{(when - start) / 3600.0:.0f} h"
            sim = profiles[(profiles["chain"] == chain) & (profiles["seconds"] == when)].sort_values("height")
            ax.plot(sim["temperature"], sim["height"], color=color, lw=2, label=label)
            obs = measured[(measured["chain"] == chain) & measured["height"].notna() & ((measured["seconds"] - when).abs() <= half)]
            obs = obs.groupby("height", as_index=False)["temperature"].mean()
            ax.plot(obs["temperature"], obs["height"], "o", color=color, ms=5, mec="white", mew=0.8)
        rmse = table.loc[table["chain"] == chain, "rmse"].mean()
        ax.set_title(f"{chain}   RMSE {rmse:.2f} K", fontsize=8)
        ax.tick_params(labelsize=7)
        ax.grid(alpha=0.3)
    for ax in list(axes.flat)[len(chains):]:
        ax.set_visible(False)
    handles, labels = axes[0][0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=len(labels) or 1, title="time after the start of the run (lines: model, points: measured)",
               title_fontsize=7, fontsize=7, frameon=False)
    fig.supxlabel("water temperature [°C]", fontsize=8, y=0.13)
    fig.supylabel("height above the bed [m]", fontsize=8)
    fig.tight_layout(rect=(0, 0.13, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return Path(path)


def evaluate(cfg, cas_name: str) -> dict:
    """Write ``layers.csv``, ``profiles.csv``, ``outlets.csv``, ``heat-budget.csv`` and ``layers.png`` of the run of *cas_name* to ``postprocessing/temperature-layers/``, and the comparison with the thermistor chains of the case (:func:`compare_chains`)."""
    from axqua.solvers.telemac import unsteady

    table, profiles, place = over_depth(cfg)
    folder = Path(cfg.postprocessing_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    table.to_csv(folder / "layers.csv", index=False, float_format="%.4f")
    profiles.to_csv(folder / "profiles.csv", index=False, float_format="%.4f")
    outlets = pd.DataFrame(columns=["time_s", "boundary", "discharge", "temperature"])
    listing = sortie.latest_sortie(cfg.model_dir, cas_name)
    names = {b.index: b.name or f"{b.kind} {b.index}" for b in unsteady._load_liquids(cfg)}
    if listing is not None:
        outlets = boundary_temperatures(listing)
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
    found = {"folder": folder, "table": table, "outlets": outlets, "figure": figure, "summary": summary}
    chains = compare_chains(cfg)
    if chains is not None:
        log.info("%s -> %s", chains["summary"], chains["folder"])
        found["chains"] = chains
    turbid = _sediment(cfg, listing, names)
    if turbid is not None:
        log.info("%s -> %s", turbid["summary"], turbid["folder"])
        found["turbid"] = turbid
    return found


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
