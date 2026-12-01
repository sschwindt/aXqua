"""Calibration of the water temperature with HydroBayesCal.

The flow is calibrated first, against depths and velocities, as in every case. This calibration then keeps it and varies what governs the temperature (``heat.calibrate``): the factor on the wind function, the thermal diffusivity of the bed, the temperature of the water that a porous body returns. Every run is the unsteady heat run of the case, in a steering file of its own (:data:`CAS`), and the targets are the mean, the highest and the lowest temperature of every logger over the window of ``heat.statistics_from`` (:mod:`axqua.heat.observations`), which the generated routine writes as fields of the last frame.

Everything is written to ``calibration-validation/heat/``, so that a calibration of the flow in the same case is not touched.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from axqua.config import CalibrationParameter, Config
from axqua.heat import observations
from axqua.solvers.telemac import heat

log = logging.getLogger("axqua")

#: The folder of the calibration below ``calibration-validation``.
FOLDER = "heat"
#: The steering file of the runs, and the base name of their results.
CAS = "calibration2d-heat.cas"
RESULTS = "r2d-heat"
#: The measured points as HydroBayesCal reads them.
POINTS = "temperature-calibration.csv"
#: Which logger each of them is, and how far its node lies.
LOGGERS = "temperature-loggers.csv"

#: The parameters of ``heat.calibrate`` as HydroBayesCal names them: a line of the generated routine, or a keyword of the steering file.
NAMES = {"wind_factor": "f.HMP_WF", "bed_diffusivity": "f.HMP_ALS",
         "groundwater_temperature": "VALUES OF TRACERS IN THE RAIN"}

#: How far from a logger the node may lie that stands for it [m]: positions on a bank or beside a boulder fall on dry nodes.
NODE_DISTANCE = 3.0
#: The depth of the steady result from which a node is taken for a logger [m].
NODE_DEPTH = 0.05
#: Every node this close has to be as deep [m]. A result stores its coordinates in single precision (0.5 m at a UTM northing), so HydroBayesCal may read a neighbor.
NODE_SURROUNDINGS = 0.75

#: Graphic and listing period of the runs [steps]: the first and the last frame, as TELEMAC writes the last one in any case.
PERIODS = (100_000_000, 100_000)


def is_heat_parameter(name: str) -> bool:
    """Whether *name* is a line of the heat routine (``f.HMP_WF``, ``f.HMP_ALS``)."""
    return str(name) in (NAMES["wind_factor"], NAMES["bed_diffusivity"])


def check(cfg: Config) -> None:
    """Whether the case has everything a calibration of the temperature needs."""
    from axqua.core.errors import ConfigError

    h = cfg.heat
    missing = [(key, text) for key, text, there in (
        ("heat.enabled", "Switch the water temperature on.", h.enabled),
        ("heat.calibrate", "Name the parameters and their ranges.", bool(h.calibrate)),
        ("heat.statistics_from", "Give the hour after the start from which mean, maximum and "
         "minimum are taken.", h.statistics_from is not None),
        ("heat.observations", "Give the table of the measured temperatures.",
         h.observations is not None),
        ("heat.observation_points", "Give the positions of the loggers.",
         h.observation_points is not None)) if not there]
    if missing:
        key, text = missing[0]
        raise ConfigError(f"a calibration of the water temperature needs {key}",
                          subject=key, remedy=text)
    if "groundwater_temperature" in h.calibrate and not (
            cfg.gain_lose.active and cfg.gain_lose.implementation == "fortran"):
        raise ConfigError(
            "heat.calibrate.groundwater_temperature needs the exchange with a porous body "
            "(gain_lose) in its fortran implementation", subject="heat.calibrate",
            remedy="Remove the parameter, or model the exchange with gain_lose.")


def parameters(cfg: Config) -> list[CalibrationParameter]:
    """The parameters of ``heat.calibrate`` with the names HydroBayesCal needs."""
    return [CalibrationParameter(name=NAMES[key], min=float(low), max=float(high), comment=key)
            for key, (low, high) in cfg.heat.calibrate.items()]


def nodes_of(x, y, nx, ny, depth) -> tuple[np.ndarray, np.ndarray]:
    """The node that stands for each position, and its distance; -1 where there is none.

    The nearest node that is wet with wet nodes around it (:data:`NODE_DEPTH`, :data:`NODE_SURROUNDINGS`), at most :data:`NODE_DISTANCE` away.
    """
    from scipy.spatial import cKDTree

    tree = cKDTree(np.column_stack([nx, ny]))
    wet = np.asarray(depth, float) >= NODE_DEPTH
    node = np.full(len(x), -1)
    distance = np.full(len(x), np.nan)
    for i, (a, b) in enumerate(zip(x, y)):
        near = np.asarray(tree.query_ball_point([a, b], NODE_DISTANCE), dtype=int)
        order = near[np.argsort(np.hypot(nx[near] - a, ny[near] - b))] if near.size else near
        for k in order:
            if wet[tree.query_ball_point([nx[k], ny[k]], NODE_SURROUNDINGS)].all():
                node[i], distance[i] = k, np.hypot(nx[k] - a, ny[k] - b)
                break
    return node, distance


def targets(cfg: Config, start: float, end: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The points HydroBayesCal reads and the loggers behind them, for a window in UTC [s].

    Left out, each with a warning: loggers that do not cover the window, that no wet node of the steady result lies near to, that lie outside the model, or too close to an inflow or outflow (the rules of the hydraulic calibration points).
    """
    from axqua import bayescal
    from axqua.core import selafin
    from axqua.core.errors import ConfigError

    h = cfg.heat
    series = observations.read_series(h.observations, utc_offset=float(h.observations_utc_offset))
    table = observations.statistics(series, start, end)
    table = table.merge(observations.read_points(h.observation_points, cfg.crs_epsg), on="id")
    if not table.empty:
        # positions in double precision, the depth of the steady flow
        geometry = selafin.read_slf(cfg.model_path(cfg.geometry_slf))
        nx, ny = np.asarray(geometry["x"], float), np.asarray(geometry["y"], float)
        depth = selafin.read_slf(cfg.model_path(cfg.results_slf), frame=-1)["values"]["WATER DEPTH"]
        node, distance = nodes_of(table["x"], table["y"], nx, ny, depth)
        dry = table.loc[node < 0, "id"].tolist()
        if dry:
            log.warning("no wet node of the steady result within %.0f m of the loggers %s: not "
                        "used", NODE_DISTANCE, ", ".join(dry))
        table["node"], table["distance"] = node, distance
        table = table.loc[table["node"] >= 0].reset_index(drop=True)
        table["x"], table["y"] = nx[table["node"]], ny[table["node"]]
        table["depth"] = np.asarray(depth, float)[table["node"]]
    if not table.empty:
        keep = bayescal.away_from_liquid_boundaries(cfg, table["x"], table["y"],
                                                    labels=table["id"].tolist())
        table = table.loc[keep].reset_index(drop=True)
    if table.empty:
        raise ConfigError(
            "no logger of heat.observations can be compared with the model",
            subject="heat.observations",
            remedy="Check the period of the measurements, the clock offset "
                   "(heat.observations_utc_offset) and the positions of the loggers.")
    points = pd.DataFrame({"id": np.arange(1, len(table) + 1), "x": table["x"],
                           "y": table["y"], "z": 0.0})
    for name, statistic in heat.STATISTICS.items():
        points[f"{name}_DATA"] = table[statistic].round(4)
        points[f"{name}_ERROR"] = float(h.observation_error)
    return points, table


def case_of(cfg: Config) -> Config:
    """The case as this calibration sees it: its folder, its steering file, its targets."""
    c = copy.copy(cfg)
    c.calibration = copy.copy(cfg.calibration)
    c.calibration_dir = Path(cfg.calibration_dir) / FOLDER
    c.calibration.calibration_quantities = list(heat.STATISTICS)
    c.calibration.extraction_quantities = list(heat.STATISTICS)
    c.calibration.control_file = CAS
    c.calibration.results_base = RESULTS
    c.calibration.solver_name = "Telemac2d"
    c.calibration.hotstart = False
    # the outflow level is a parameter of the flow
    c.calibration.outflow_offset = c.calibration.outflow_slope = None
    return c


def run(cfg: Config, *, prepare_only: bool = False, resume: bool = False,
        extend: bool = False, env: str | None = None) -> int:
    """Calibrate the water temperature of the case; returns the exit code of the driver."""
    from axqua import bayescal
    from axqua.calibration import emit_hbc_config
    from axqua.solvers.telemac import unsteady

    check(cfg)
    c = case_of(cfg)
    folder = Path(c.calibration_dir)
    folder.mkdir(parents=True, exist_ok=True)
    bayescal.restore_as_built(c)
    setup = unsteady.build_unsteady_case(c, control_sections=False, out_name=CAS,
                                         results_name=f"{RESULTS}.slf",
                                         printout_periods=PERIODS)
    inflow = unsteady.load_hydrograph(c, unsteady._load_liquids(c))
    start = inflow.origin.timestamp() - 3600.0 * float(c.heat.inflow_utc_offset)
    window = heat.statistics_window(c, setup.duration)
    points, loggers = targets(c, start + window, start + setup.duration)
    csv = folder / POINTS
    points.to_csv(csv, index=False)
    loggers.to_csv(folder / LOGGERS, index=False)
    print(f"temperature targets: {len(points)} loggers, mean, maximum and minimum over "
          f"{(setup.duration - window) / 3600.0:g} h -> {csv}")
    varied = parameters(c)
    print("calibration parameters: "
          + ", ".join(f"{p.comment} {p.min:g} to {p.max:g}" for p in varied))

    def emit(complete: bool, only_bal: bool, budget=None) -> Path:
        return emit_hbc_config(c, csv, complete_bal_mode=complete, only_bal_mode=only_bal,
                               parameters=varied, budget=budget)

    driver = bayescal.stage_driver(folder, "bal_telemac.py")
    runs = bayescal.record_run_budget(c, folder, varied)
    code = bayescal._launch_in_passes(
        c, mode=bayescal.structural_error_mode(c), resume=resume, prepare_only=prepare_only,
        emit=emit, driver=driver, restarts={"calibration": folder / bayescal.RESTART_OUTPUTS},
        csvs={"calibration": csv}, folder=folder, env=env,
        note="HydroBayesCal calibration of the water temperature", extend=extend, runs=runs[:2])
    if code == 0 and not prepare_only:
        bayescal.report(c, folder)
    return code
