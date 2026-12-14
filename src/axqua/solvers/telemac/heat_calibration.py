"""Calibration of the water temperature with HydroBayesCal.

The flow is calibrated first, against depths and velocities, as in every case. This calibration then keeps it and varies what governs the temperature (``heat.calibrate``): the factor on the wind function, the thermal diffusivity of the bed, the temperature of the water that a porous body returns. Every run is the unsteady heat run of the case, in a steering file of its own (:data:`CAS`), and the targets are the mean, the highest and the lowest temperature of every logger over the window of ``heat.statistics_from`` (:mod:`axqua.heat.observations`), which the generated routine writes as fields of the last frame.

The initial design is not simulated set by set: one run computes ``heat.sets_per_run`` of its sets (:mod:`axqua.solvers.telemac.heat_ensemble`), and HydroBayesCal continues from their results with the active learning, one run per set.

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
from axqua.solvers.telemac import heat, heat_ensemble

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
        points[f"{name}_ERROR"] = target_error(h)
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
    c.calibration.prior_samples = int(cfg.heat.prior_samples)
    # the outflow level is a parameter of the flow
    c.calibration.outflow_offset = c.calibration.outflow_slope = None
    return c


def _targets_of_run(c: Config, setup) -> tuple[pd.DataFrame, pd.DataFrame, float, float]:
    """The targets of the case's unsteady run, the start of the run (UTC, s) and the window of the targets in the run [s]."""
    from axqua.solvers.telemac import unsteady

    inflow = unsteady.load_hydrograph(c, unsteady._load_liquids(c))
    start = inflow.origin.timestamp() - 3600.0 * float(c.heat.inflow_utc_offset)
    window = heat.statistics_window(c, setup.duration)
    points, loggers = targets(c, start + window, start + setup.duration)
    return points, loggers, start, window


def _single_run(c: Config):
    """Write the run of one parameter set, as the active learning starts it."""
    from axqua.solvers.telemac import unsteady

    return unsteady.build_unsteady_case(c, control_sections=False, out_name=CAS,
                                        results_name=f"{RESULTS}.slf", printout_periods=PERIODS)


def sensitivity(cfg: Config, *, launch=None) -> pd.DataFrame:
    """How far the ends of the ranges in ``heat.calibrate`` move the targets: one run with the case as it is and every parameter at both ends.

    A parameter whose whole range moves no logger by more than the error of the measurements cannot be calibrated with them. Written to ``sensitivity.csv`` in the folder of the calibration.
    """
    from axqua import bayescal

    check(cfg)
    c = case_of(cfg)
    folder = Path(c.calibration_dir)
    folder.mkdir(parents=True, exist_ok=True)
    bayescal.restore_as_built(c)
    setup = _single_run(c)
    _, loggers, start, window = _targets_of_run(c, setup)
    names, sets = heat_ensemble.one_at_a_time(c)
    stats = heat_ensemble.run(
        c, heat_ensemble.Ensemble(sets, [int(n) for n in loggers["node"]]), folder,
        "sensitivity", launch=launch, labels=names)
    loggers.to_csv(folder / LOGGERS, index=False)
    table = heat_ensemble.sensitivity_table(names, stats, loggers["id"].tolist(),
                                            float(c.heat.observation_error))
    table.to_csv(folder / "sensitivity.csv", index=False, float_format="%.4f")
    print(table.to_string(index=False, float_format=lambda v: f"{v:.3f}"))
    set_scores(c, folder, "sensitivity", loggers, start,
               (start + window, start + setup.duration))
    _single_run(c)                      # the routine and the boundary file of one set again
    return table


def calibrated(cfg: Config) -> dict[str, float]:
    """The calibrated heat parameters of the case: the peak of the posterior of each (:func:`axqua.validation.calibrated_parameters`)."""
    from axqua import validation

    c = case_of(cfg)
    found = validation.calibrated_parameters(c, roots=[Path(c.calibration_dir)])
    keys = {name: key for key, name in NAMES.items()}
    return {keys[name]: value for name, value in found.as_dict().items() if name in keys}


def use_calibrated(cfg: Config) -> dict[str, float]:
    """Put the calibrated values into *cfg*, for the run of one process; the case file stays as it is."""
    values = calibrated(cfg)
    for key, value in values.items():
        setattr(cfg.heat, key, value)
    log.info("calibrated water temperature: %s",
             ", ".join(f"{key} {value:.4g}" for key, value in values.items()))
    return values


def target_error(h) -> float:
    """The error of every temperature target [deg C]: the one of the loggers and the one of the model, as a root sum of squares."""
    return float(np.hypot(float(h.observation_error), float(h.model_error)))


def model_error_estimate(stats: np.ndarray, measured: np.ndarray, observation_error: float
                         ) -> tuple[int, float, float]:
    """The set of a design that fits the targets best, its rmse and the model error it implies.

    *stats* is ``[set, logger, (mean, max, min)]`` as :func:`heat_ensemble.run` returns it, *measured* ``[logger, (mean, max, min)]``. The model error is the one at which the rmse of the best set equals the combined error (a chi-square of 1 per target), 0 where the loggers' error alone covers it.
    """
    residual = np.asarray(stats, float) - np.asarray(measured, float)[None, :, :]
    rmse = np.sqrt(np.nanmean(residual.reshape(residual.shape[0], -1) ** 2, axis=1))
    best = int(np.nanargmin(rmse))
    return best, float(rmse[best]), float(np.sqrt(max(0.0, rmse[best] ** 2
                                                      - float(observation_error) ** 2)))


def set_scores(c: Config, folder: Path, name: str, loggers: pd.DataFrame, start: float,
               window: tuple[float, float]) -> pd.DataFrame:
    """How every set of an ensemble compares with the readings of the loggers, from its series: ``<name>-scores.csv`` with the means over the loggers of bias, MAE and RMSE, best set first."""
    from axqua.heat import comparison

    sets = pd.read_csv(folder / f"{name}-sets.csv")
    series = pd.read_csv(folder / f"{name}-series.csv")
    measured = observations.read_series(c.heat.observations,
                                        utc_offset=float(c.heat.observations_utc_offset))
    ids = loggers["id"].tolist()
    rows = []
    for label in sets["set"]:
        simulated = pd.DataFrame({"id": [ids[int(k)] for k in series["logger"]],
                                  "seconds": start + series["time"],
                                  "temperature": series[label]})
        table = comparison.scores(simulated, measured, *window)
        if not table.empty:
            rows.append({"set": label, **{key: table[key].mean() for key in ("bias", "mae", "rmse")}})
    out = sets.merge(pd.DataFrame(rows, columns=["set", "bias", "mae", "rmse"]), on="set")
    out = out.sort_values("rmse").reset_index(drop=True)
    out.to_csv(folder / f"{name}-scores.csv", index=False, float_format="%.5g")
    return out


def _initial_design(c: Config, folder: Path, loggers: pd.DataFrame, n: int, restart: Path,
                    start: float, window: tuple[float, float], launch=None) -> None:
    """Simulate the initial design, ``heat.sets_per_run`` sets per run, and store it for HydroBayesCal."""
    sets = heat_ensemble.design({k: list(v) for k, v in c.heat.calibrate.items()}, n)
    per_run = int(c.heat.sets_per_run)
    parts = [sets[i:i + per_run] for i in range(0, n, per_run)]
    print(f"initial design: {n} parameter sets in {len(parts)} run(s)")
    stats = [heat_ensemble.run(
        c, heat_ensemble.Ensemble(part, [int(v) for v in loggers["node"]]), folder,
        f"initial-design-{k}", launch=launch,
        labels=[f"set {(k - 1) * per_run + m + 1}" for m in range(len(part))])
        for k, part in enumerate(parts, 1)]
    for k in range(1, len(parts) + 1):
        set_scores(c, folder, f"initial-design-{k}", loggers, start, window)
    heat_ensemble.write_restart(restart, sets, {k: NAMES[k] for k in c.heat.calibrate},
                                np.concatenate(stats))
    report_model_error(c, np.concatenate(stats), loggers)


def report_model_error(c: Config, stats: np.ndarray, loggers: pd.DataFrame) -> float | None:
    """Log how well the best set of the design fits the targets, and the model error that this implies; returns it, or None without the measured statistics. A report only: it never stops the calibration."""
    columns = list(heat.STATISTICS.values())
    if not set(columns) <= set(loggers.columns):
        log.debug("no model error reported: the loggers table has no %s", columns)
        return None
    measured = loggers[columns].to_numpy(float)
    best, rmse, estimate = model_error_estimate(stats, measured, float(c.heat.observation_error))
    text = (f"the best set of the initial design (set {best + 1}) misses the temperature targets by "
            f"{rmse:.2f} K (rmse); with heat.observation_error {float(c.heat.observation_error):g} K "
            f"that is a model error of {estimate:.2f} K (heat.model_error is "
            f"{float(c.heat.model_error):g} K, the error of every target {target_error(c.heat):.2f} K)")
    print(text)
    (log.warning if rmse > 1.5 * target_error(c.heat) else log.info)(text)
    return estimate


def run(cfg: Config, *, prepare_only: bool = False, resume: bool = False,
        extend: bool = False, design_only: bool = False, env: str | None = None,
        launch=None) -> int:
    """Calibrate the water temperature of the case; returns the exit code of the driver.

    With *design_only*, HydroBayesCal trains its surrogate model on the initial design and samples the posterior of it, without the active learning: a first estimate, which a later run with *resume* refines.
    """
    from axqua import bayescal
    from axqua.calibration import emit_hbc_config

    check(cfg)
    c = case_of(cfg)
    folder = Path(c.calibration_dir)
    folder.mkdir(parents=True, exist_ok=True)
    bayescal.restore_as_built(c)
    setup = _single_run(c)
    points, loggers, start, window = _targets_of_run(c, setup)
    csv = folder / POINTS
    points.to_csv(csv, index=False)
    loggers.to_csv(folder / LOGGERS, index=False)
    print(f"temperature targets: {len(points)} loggers, mean, maximum and minimum over "
          f"{(setup.duration - window) / 3600.0:g} h -> {csv}")
    varied = parameters(c)
    print("calibration parameters: "
          + ", ".join(f"{p.comment} {p.min:g} to {p.max:g}" for p in varied))

    def emit(complete: bool, only_bal: bool, budget=None) -> Path:
        # heat.observation_error is the whole error of a temperature: a share of a value
        # in deg C would make a logger at 15 deg C five times as uncertain as one at 3
        return emit_hbc_config(c, csv, complete_bal_mode=complete, only_bal_mode=only_bal,
                               parameters=varied, budget=budget, measurement_share=0.0)

    driver = bayescal.stage_driver(folder, "bal_telemac.py")
    runs = bayescal.record_run_budget(c, folder, varied)
    restart = folder / bayescal.RESTART_OUTPUTS
    if int(c.heat.sets_per_run) > 1 and not (prepare_only or resume or extend):
        _initial_design(c, folder, loggers, int(runs[0]), restart, start,
                        (start + window, start + setup.duration), launch=launch)
        _single_run(c)                  # the routine and the boundary file of one set again
        resume = True
    if design_only and not prepare_only:
        from axqua.core.errors import ConfigError

        if not restart.is_file():
            raise ConfigError("no saved initial design", subject=str(restart),
                              remedy="Set heat.sets_per_run above 1, or run the calibration.")
        saved = bayescal.runs_saved(c, restart)
        with bayescal.case_as_built(c):
            code = bayescal.launch(c, driver, emit(False, True, (saved, saved, False)), env=env,
                                   note="HydroBayesCal, surrogate model of the initial design")
        if code == 0:
            bayescal.report(c, folder)
        return code
    code = bayescal._launch_in_passes(
        c, mode=bayescal.structural_error_mode(c), resume=resume, prepare_only=prepare_only,
        emit=emit, driver=driver, restarts={"calibration": restart},
        csvs={"calibration": csv}, folder=folder, env=env,
        note="HydroBayesCal calibration of the water temperature", extend=extend, runs=runs[:2])
    if code == 0 and not prepare_only:
        bayescal.report(c, folder)
    return code
