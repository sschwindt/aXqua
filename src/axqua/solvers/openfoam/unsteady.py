"""A flood wave through the OpenFOAM model: an inflow that follows a hydrograph.

The steady free-surface case answers what the flow looks like at one discharge. This module computes a window of the hydrograph in ``boundaries.inflow`` with the same solver, on the same lattice, from the same settings. It is a case of its own in the folder ``openfoam-unsteady``, because its mesh differs: the top of an OpenFOAM mesh does not move, so it has to leave room for the highest water level of the window.

TELEMAC's unsteady 2D result supplies what OpenFOAM cannot know before its run:

* **The mesh** covers every place that is wet at some time of the window, and its top lies above the highest water level that TELEMAC found at each place (:func:`envelope`).
* **The start** is the state of the 2D result at the beginning of the window. The first stage of the run holds the inflow at the discharge of that time (``openfoam.spinup_time``), so that the vertical structure of the flow develops before the wave arrives.
* **The inflow** of each line is a table of time and mass flow, from the columns of that line in the hydrograph table or, where the table has one discharge for the reach, in the proportions of the lines' own discharges.
* **The outflow** follows the stage-discharge relation of the case with the boundary condition of the BAW (``waterLevel_alpha_prgh``) wherever the outflow condition of the case is a relation. The level then belongs to the discharge that arrives at the outflow and not to the one that enters at the same time. A case with a fixed water level keeps it.

Two clocks meet here. The hydrograph, the 2D result and every file written for the user count seconds from the first row of the hydrograph. OpenFOAM counts from the beginning of its run, whose first ``spinup_time`` seconds come before the window: :meth:`Window.solver_time` and :meth:`Window.hydrograph_time` convert.
"""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from axqua.core import errors
from axqua.core.boundaries import outlet_level
from axqua.solvers.openfoam import part
from axqua.solvers.openfoam.hotstart import State2D

log = logging.getLogger("axqua")

#: What the build fixes and the run and its evaluation read again.
RECORD = "axqua-unsteady.json"
#: The depth-averaged result at every saved time, in seconds of the hydrograph.
RESULT_NAME = "depth-averaged-unsteady.slf"
#: The highest water level and the fastest depth-averaged flow at each place.
MAXIMUM_NAME = "maximum.slf"
DISCHARGE_NAME = "unsteady-discharge.csv"
FIGURE_NAME = "unsteady-discharge.png"
PRODUCTS = (RESULT_NAME, MAXIMUM_NAME, DISCHARGE_NAME, FIGURE_NAME)

#: Saved results of a window whose settings name no interval.
DEFAULT_RESULTS = 50
#: Discharges at which a rating curve is derived, from the lowest to the highest of the window with this much room on both sides: the discharge that leaves overshoots while the run settles, and the boundary condition does not extrapolate.
RATING_POINTS = 14
RATING_ROOM = (0.2, 1.5)


@dataclass
class Window:
    """The part of the hydrograph that is computed, in seconds of the hydrograph."""

    start: float
    end: float
    spinup: float
    write_interval: float
    times: list[float]                                       # of the discharges, in [start, end]
    discharge: list[float]                                   # of the reach [m3/s]
    lines: dict[str, list[float]] = field(default_factory=dict)   # per inlet patch, where the table has columns per line
    source: str = ""                                         # the 2D result
    frame_time: float = 0.0                                  # of the state the run starts from

    @property
    def length(self) -> float:
        return self.end - self.start

    @property
    def first(self) -> float:
        return float(self.discharge[0])

    @property
    def highest(self) -> float:
        return float(max(self.discharge))

    @property
    def lowest(self) -> float:
        return float(min(self.discharge))

    def solver_time(self, t):
        """Seconds of the hydrograph -> seconds of the OpenFOAM run."""
        return np.asarray(t, dtype=float) - self.start + self.spinup

    def hydrograph_time(self, t):
        """Seconds of the OpenFOAM run -> seconds of the hydrograph. The first stage comes out before the window."""
        return np.asarray(t, dtype=float) - self.spinup + self.start

    def inlet_tables(self, shares: dict[str, float]) -> dict[str, list[tuple[float, float]]]:
        """``{patch: [(solver time, discharge), ...]}``. *shares* are the discharges of the patches in the steady case, whose proportions divide a hydrograph of the whole reach."""
        clock = [0.0, *self.solver_time(self.times).tolist()]
        total = sum(shares.values())
        out = {}
        for patch, share in shares.items():
            series = self.lines.get(patch)
            if series is None:
                series = [q * share / total for q in self.discharge]
            # the first discharge holds through the first stage
            out[patch] = list(zip(clock, [series[0], *series]))
        return out

    def rating_discharges(self) -> list[float]:
        low, high = RATING_ROOM[0] * max(self.lowest, 0.02 * self.highest), RATING_ROOM[1] * self.highest
        return [float(q) for q in np.geomspace(max(low, 1e-3), high, RATING_POINTS)]

    def save(self, case_dir: str | Path) -> Path:
        path = Path(case_dir) / RECORD
        path.write_text(json.dumps(asdict(self), indent=1) + "\n")
        return path

    @classmethod
    def load(cls, case_dir: str | Path) -> "Window":
        path = Path(case_dir) / RECORD
        if not path.is_file():
            raise errors.ConfigError(
                f"no OpenFOAM model of a hydrograph at {case_dir}", subject="openfoam.hydrograph",
                remedy="Build the unsteady OpenFOAM model first.")
        return cls(**json.loads(path.read_text()))


# --------------------------------------------------------------------------- #
# what the window contains
# --------------------------------------------------------------------------- #

def _inflow_lines(cfg) -> list[SimpleNamespace]:
    """The inflow lines as :func:`axqua.hydraulics.read_line_series` wants them. Their numbers are the names of the OpenFOAM patches, which follow the order of the layer; TELEMAC's numbers follow its contour and are not known here."""
    from axqua.core.boundaries import line_names

    names = [line["name"] for line in line_names(cfg) if line["kind"] == "inflow"]
    if not names:
        from axqua.core.boundaries import liquid_line_details

        lines = [line for line in liquid_line_details(cfg) or [] if line["kind"] == "inflow"]
        names = [None] * max(len(lines), 1)
    return [SimpleNamespace(kind="inflow", index=f"inlet-{i}", name=name)
            for i, name in enumerate(names, start=1)]


def read_hydrograph(cfg):
    """The hydrograph of the case with its lines by the names of the OpenFOAM patches."""
    from axqua import hydraulics

    source = cfg.boundaries.inflow
    if source is None or not Path(source).is_file():
        raise errors.ConfigError(
            "the case has no hydrograph", subject="boundaries.inflow",
            remedy="Name a table with a time and a discharge column in boundaries.inflow.")
    try:
        inflow = hydraulics.read_line_series(Path(source), _inflow_lines(cfg))
    except ValueError as exc:
        raise errors.ConfigError(
            f"the hydrograph cannot be assigned to the inflow lines: {exc}",
            subject="boundaries.inflow",
            remedy="Give every inflow line a name in the column Name of the layer of liquid "
                   "boundaries, and name the discharge columns after the lines (Q <name>).") from exc
    if inflow is None:
        inflow = hydraulics.read_inflow(Path(source), steady=False)
    if not inflow.varies:
        raise errors.ConfigError(
            f"{Path(source).name} has a constant discharge", subject="boundaries.inflow",
            remedy="An unsteady simulation needs a discharge that changes. Use the steady "
                   "OpenFOAM simulation for a constant one.")
    return inflow


def window_of(cfg) -> Window:
    """The window of the case, with the discharges in it."""
    inflow = read_hydrograph(cfg)
    of = cfg.openfoam
    clock = np.asarray(inflow.times_s, dtype=float)
    clock = clock - clock[0]
    start = float(of.hydrograph_start or 0.0)
    end = float(clock[-1] if of.hydrograph_end is None else of.hydrograph_end)
    if start >= clock[-1] or end > clock[-1] + 1e-6:
        raise errors.ConfigError(
            f"the window from {start:g} to {end:g} s lies outside the hydrograph, which ends "
            f"at {clock[-1]:g} s", subject="openfoam.hydrograph_start",
            remedy="Choose openfoam.hydrograph_start and hydrograph_end within the hydrograph. "
                   "Both count in seconds from its first row.")
    inside = clock[(clock > start) & (clock < end)]
    times = np.concatenate([[start], inside, [end]])

    def cut(values):
        return np.interp(times, clock, np.asarray(values, dtype=float)).tolist()

    discharge = cut(inflow.discharge)
    if min(discharge) < 0 or max(discharge) <= 0:
        raise errors.ConfigError("the hydrograph has no inflow in the window, or a negative one",
                                 subject="boundaries.inflow",
                                 remedy="Choose a window in which water enters the model.")
    interval = of.hydrograph_write_interval or (end - start) / DEFAULT_RESULTS
    return Window(start=start, end=end, spinup=float(of.spinup_time),
                  write_interval=float(min(interval, end - start)), times=times.tolist(),
                  discharge=discharge,
                  lines={str(name): cut(q) for name, q in (inflow.lines or {}).items()})


# --------------------------------------------------------------------------- #
# the 2D result
# --------------------------------------------------------------------------- #

_WANTED = {"depth": ("WATER DEPTH", "HAUTEUR D'EAU"), "surface": ("FREE SURFACE", "SURFACE LIBRE"),
           "bottom": ("BOTTOM", "FOND"), "u": ("VELOCITY U", "VITESSE U"),
           "v": ("VELOCITY V", "VITESSE V")}


def result_path(cfg) -> Path:
    return Path(cfg.model_path(cfg.results_unsteady_slf))


def _states(result, indices):
    """The 2D states of the frames *indices* of an open result."""
    names = {key: next((n for n in options if n in result.var_names), None)
             for key, options in _WANTED.items()}
    missing = [_WANTED[key][0] for key in ("u", "v") if names[key] is None]
    if sum(names[key] is not None for key in ("depth", "surface", "bottom")) < 2:
        missing.append("two of WATER DEPTH, FREE SURFACE and BOTTOM")
    if missing:
        raise errors.ConfigError(
            f"{result.path.name} lacks {', '.join(missing)}", subject="telemac",
            remedy="Run the unsteady 2D simulation again with the steering file aXqua writes.")
    for index in indices:
        data = {key: values.astype(float) for key, name in names.items() if name is not None
                for values in [result.frame(index, [name])[name]]}
        if "bottom" not in data:
            data["bottom"] = data["surface"] - data["depth"]
        if "depth" not in data:
            data["depth"] = data["surface"] - data["bottom"]
        depth = np.maximum(data["depth"], 0.0)
        yield State2D(x=result.x, y=result.y, triangles=result.ikle, depth=depth,
                      surface=data["bottom"] + depth, bottom=data["bottom"], u=data["u"],
                      v=data["v"], time=float(result.times[index]), source=result.path)


def envelope(states) -> State2D:
    """The highest water and the fastest flow of *states* at each node, whenever they occur. The mesh is built for it: it says where water stands at some time, how high, and how fast the water is that the top has to leave room for."""
    highest = None
    for state in states:
        if highest is None:
            highest = copy.copy(state)
            continue
        faster = np.hypot(state.u, state.v) > np.hypot(highest.u, highest.v)
        highest.depth = np.maximum(highest.depth, state.depth)
        highest.surface = np.maximum(highest.surface, state.surface)
        highest.u = np.where(faster, state.u, highest.u)
        highest.v = np.where(faster, state.v, highest.v)
    return highest


def read_states(cfg, window: Window) -> tuple[State2D, State2D]:
    """``(state at the beginning of the window, envelope of the window)`` from the unsteady 2D result."""
    from axqua.core.selafin import SelafinFile

    path = result_path(cfg)
    remedy = "Run the unsteady 2D simulation of TELEMAC first (the sub-tab Unsteady 2D)."
    if not path.is_file():
        raise errors.ConfigError(f"the unsteady OpenFOAM model starts from {path.name}, which "
                                 "this case does not have", subject="openfoam.hydrograph",
                                 remedy=remedy)
    result = SelafinFile(path)
    times = np.asarray(result.times, dtype=float)
    spacing = float(np.median(np.diff(times))) if times.size > 1 else 0.0
    if times.size < 2 or times[-1] < window.end - max(spacing, 1.0) or times[0] > window.start + max(spacing, 1.0):
        covered = f"{times[0]:g} to {times[-1]:g} s" if times.size else "no time"
        raise errors.ConfigError(
            f"{path.name} covers {covered} of the hydrograph and not the window from "
            f"{window.start:g} to {window.end:g} s", subject="openfoam.hydrograph", remedy=remedy)
    source = Path(cfg.boundaries.inflow)
    if source.stat().st_mtime > path.stat().st_mtime:
        log.warning("%s is newer than %s: the water levels of the 2D result may belong to an "
                    "earlier hydrograph", source.name, path.name)
    first = int(np.argmin(np.abs(times - window.start)))
    inside = np.flatnonzero((times >= window.start - 0.5 * spacing) & (times <= window.end + 0.5 * spacing))
    start = next(_states(result, [first]))
    window.source, window.frame_time = path.name, start.time
    highest = envelope(_states(result, sorted({first, *inside.tolist()})))
    highest.time = window.start
    return start, highest


# --------------------------------------------------------------------------- #
# build and run
# --------------------------------------------------------------------------- #

def _levels_as_curve(cfg, window: Window) -> bool:
    """Give a case that prescribes its level, and names those of other discharges, a stage-discharge relation of them. TELEMAC's run of the hydrograph follows the same levels, and this one starts from its result. Returns whether there are any."""
    from axqua.hydraulics import outflow_levels

    levels = outflow_levels(cfg)
    if len(levels) < 2:
        return False
    q, h = list(levels), list(levels.values())
    # beyond the named discharges the level stays that of the last one, and the boundary condition does not extrapolate
    wanted = sorted({*q, *(v for v in window.rating_discharges() if not q[0] <= v <= q[-1])})
    curve = cfg.preprocessing_path("outflow-levels.csv")
    curve.parent.mkdir(parents=True, exist_ok=True)
    curve.write_text("Q,WSE\n" + "".join(f"{v:.6g},{np.interp(v, q, h):.4f}\n" for v in wanted), encoding="utf-8")
    cfg.boundaries.stage_discharge = curve
    return True


def unsteady_config(cfg, window: Window, notes: list[str] | None = None):
    """The settings of the unsteady case: a copy of the case's own with the folder, the duration and the outflow that this simulation needs."""
    notes = notes if notes is not None else []
    out = copy.deepcopy(cfg)
    out.openfoam_dir = cfg.openfoam_unsteady_case_dir
    of = out.openfoam
    if of.mode != "vof" or of.solver == "potentialFreeSurfaceFoam":
        notes.append(f"openfoam.mode: {of.mode} with {of.solver} does not apply here: the water "
                     "surface of a hydrograph moves, so this model computes with mode: vof")
        of.mode = "vof"
        of.solver = "interFoam" if of.solver == "potentialFreeSurfaceFoam" else of.solver
    if of.outlet_stage is not None:
        raise errors.ConfigError(
            "a hydrograph cannot leave a model whose outflow levels are fixed by "
            "openfoam.outlet_stage", subject="openfoam.outlet_stage",
            remedy="Remove openfoam.outlet_stage, or switch openfoam.hydrograph off in "
                   "this sub-model.")
    of.spinup_time = window.spinup
    of.end_time = window.spinup + window.length
    of.write_interval = window.write_interval
    of.purge_write = 0
    kind = outlet_level(out.outflow_condition)
    if kind == "rating":
        of.outflow_boundary = "rating-curve"
    elif kind == "fixed" and _levels_as_curve(out, window):
        of.outflow_boundary = "rating-curve"
        notes.append("the outflow follows the levels that the case names for its discharges (ecohydraulics.outflow_levels), as in the 2D run")
    elif kind == "fixed" and of.outflow_boundary != "rating-curve":
        notes.append("the outflow holds one water level (outflow_condition: elevation) while the "
                     "discharge changes; use stage_discharge unless a weir, a lake or the sea "
                     "holds that level")
    return out


def build_case(cfg, *, states: tuple[State2D, State2D] | None = None):
    """Build the case ``openfoam-unsteady`` for the window of the hydrograph."""
    from axqua.solvers.openfoam import case as of_case

    window = window_of(cfg)
    start, highest = states or read_states(cfg, window)
    notes = [f"hydrograph from {window.start:g} to {window.end:g} s: {window.first:.3g} m3/s at "
             f"the beginning, {window.highest:.3g} m3/s at most, {window.discharge[-1]:.3g} m3/s "
             f"at the end; {window.spinup:g} s at the first discharge come before it"]
    if abs(window.frame_time - window.start) > 1.0:
        notes.append(f"the run starts from the 2D state at {window.frame_time:g} s, the printout "
                     f"nearest to the beginning of the window at {window.start:g} s")
    own = unsteady_config(cfg, window, notes)
    if part.find(own, highest) is not None:
        raise errors.ConfigError(
            "a hydrograph in a part of the reach is not yet available", subject="openfoam.roi",
            remedy="Remove the outline of the OpenFOAM model, so that it computes the whole reach, "
                   "or compute the part at the peak discharge as a steady run.")
    for name in PRODUCTS:
        (own.openfoam_case_dir / name).unlink(missing_ok=True)
    art = of_case.build_case(own, state=start, discharge=window.first, highest=highest,
                             window=window, notes=notes)
    window.save(art.case_dir)
    return art


def run_config(cfg) -> tuple[object, Window]:
    """``(settings, window)`` of the built case. The window is the one it was built for, whatever the settings say now."""
    window = Window.load(cfg.openfoam_unsteady_case_dir)
    own = unsteady_config(cfg, window)
    try:
        now = window_of(cfg)
    except errors.AxquaError:
        now = None
    if now is None or now.times != window.times or now.discharge != window.discharge or now.lines != window.lines:
        log.warning("the hydrograph or its window has changed since the model was built; the run "
                    "computes the window from %g to %g s it was built for. Build the unsteady "
                    "OpenFOAM model again for the new one", window.start, window.end)
    return own, window


# --------------------------------------------------------------------------- #
# after the run
# --------------------------------------------------------------------------- #

@dataclass
class Evaluation:
    """What a finished run says about the wave."""

    files: list[Path] = field(default_factory=list)
    summary: dict[str, float] = field(default_factory=dict)

    def lines(self) -> list[str]:
        s = self.summary
        out = [f"peak inflow {s['peak_inflow']:.3g} m3/s at {s['peak_inflow_time']:.0f} s, peak "
               f"outflow {s['peak_outflow']:.3g} m3/s at {s['peak_outflow_time']:.0f} s of the hydrograph"]
        if "balance_error" in s:
            out.append(f"water balance: {s['volume_in']:.4g} m3 entered, {s['volume_out']:.4g} m3 left, "
                       f"{s['volume_stored']:+.4g} m3 stored in the reach; {s['balance_error']:+.2%} of "
                       "the inflow is not accounted for")
        return out


def write_frames(frames, path: Path) -> Path:
    """Write the plan views *frames*, pairs of the time [s] and the view, as one SELAFIN."""
    from axqua.core.selafin import append_frame
    from axqua.solvers.openfoam import planview

    for number, (time, view) in enumerate(frames):
        if number == 0:
            planview.write_slf(view, path, time=time)
        else:
            append_frame(path, time, planview.node_variables(view)[2])
    return path


def evaluate(cfg) -> Evaluation:
    """Write the result over time, the highest water and the discharges of a finished run."""
    import pandas as pd

    from axqua.solvers.openfoam import planview, report
    from axqua.solvers.openfoam.layout import time_folders

    own, window = run_config(cfg)
    case_dir = Path(own.openfoam_case_dir)
    out = Evaluation()
    saved = [(value, folder) for value, folder in time_folders(case_dir)
             if value >= window.spinup - 1e-6]
    if not saved:
        raise errors.SolverError(
            f"{case_dir} has no result of the hydrograph", subject=str(case_dir),
            remedy="Run the unsteady OpenFOAM simulation. A run on several processes has to be "
                   "reconstructed (the option Reconstruct afterwards).")
    volumes: list[tuple[float, float]] = []
    top: list = []

    def views():
        for value, folder in saved:
            view = planview.read(own, case_dir, time=folder.name)
            time = float(window.hydrograph_time(value))
            volumes.append((time, view.summary(float(cfg.wet_depth))["volume"]))
            if not top:
                top.append(copy.copy(view))
            else:
                faster = view.speed > top[0].speed
                top[0].velocity = np.where(faster[:, None], view.velocity, top[0].velocity)
                top[0].depth = np.maximum(top[0].depth, view.depth)
            yield time, view

    out.files.append(write_frames(views(), case_dir / RESULT_NAME))
    out.files.append(planview.write_slf(top[0], case_dir / MAXIMUM_NAME, time=window.end))

    history = report.read_history(own, case_dir, target=window.highest)
    if history.time.size and history.inflow is not None and history.outflow is not None:
        clock = window.hydrograph_time(history.time)
        data = {"time_s": clock,
                "Q_prescribed_m3s": np.interp(clock, window.times, window.discharge),
                "Q_in_m3s": np.abs(history.inflow), "Q_out_m3s": np.abs(history.outflow)}
        if history.top is not None:
            data["Q_top_m3s"] = history.top
        for name, values in history.per_patch.items():
            data[f"Q_{name}_m3s"] = np.abs(values)
        frame = pd.DataFrame(data)
        frame.to_csv(case_dir / DISCHARGE_NAME, index=False)
        out.files.append(case_dir / DISCHARGE_NAME)
        out.summary = summarize(frame, volumes, window)
        out.files.append(_figure(frame, window, case_dir / FIGURE_NAME))
    for line in out.lines() if out.summary else ():
        log.info("%s", line)
    return out


def summarize(frame, volumes, window: Window) -> dict[str, float]:
    """The two peaks and the water balance over the window, from the discharges and the stored volumes."""
    inside = frame[(frame["time_s"] >= window.start) & (frame["time_s"] <= window.end)]
    t = inside["time_s"].to_numpy()
    q_in, q_out = inside["Q_in_m3s"].to_numpy(), inside["Q_out_m3s"].to_numpy()
    if t.size < 2:
        return {}
    out = {"peak_inflow": float(q_in.max()), "peak_inflow_time": float(t[q_in.argmax()]),
           "peak_outflow": float(q_out.max()), "peak_outflow_time": float(t[q_out.argmax()])}
    clock = np.asarray([v[0] for v in volumes])
    if clock.size > 1:
        # between the first and the last saved state, where the stored volume is known
        stored = np.asarray([v[1] for v in volumes])
        grid = np.union1d(t[(t > clock[0]) & (t < clock[-1])], [clock[0], clock[-1]])

        def volume(q):
            values = np.interp(grid, t, q)
            return float(np.sum(0.5 * (values[1:] + values[:-1]) * np.diff(grid)))

        entered, left = volume(q_in), volume(q_out)
        if "Q_top_m3s" in inside:
            left += volume(inside["Q_top_m3s"].to_numpy())
        change = float(stored[-1] - stored[0])
        out |= {"volume_in": entered, "volume_out": left, "volume_stored": change,
                "balance_error": (entered - left - change) / max(entered, 1e-9)}
    return out


def _figure(frame, window: Window, path: Path) -> Path:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    scale, unit = (3600.0, "h") if window.length > 3 * 3600 else (60.0, "min") if window.length > 600 else (1.0, "s")
    fig, ax = plt.subplots(figsize=(8, 4.2))
    t = frame["time_s"] / scale
    ax.plot(t, frame["Q_prescribed_m3s"], color="0.55", lw=3, label="prescribed inflow")
    ax.plot(t, frame["Q_in_m3s"], color="#1f4e79", lw=1.3, label="inflow of the model")
    ax.plot(t, frame["Q_out_m3s"], color="#c55a11", lw=1.3, label="outflow of the model")
    ax.axvline(window.start / scale, color="0.3", lw=0.8, ls=":")
    ax.set_xlabel(f"time since the first row of the hydrograph [{unit}]")
    ax.set_ylabel("discharge [m³/s]")
    ax.set_ylim(bottom=0)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)
    return path
