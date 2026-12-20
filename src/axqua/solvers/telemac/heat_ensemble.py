"""Several parameter sets of the water temperature in one TELEMAC-2D run.

The temperature does not act on the flow, so the flow is the same for every set of heat parameters, and it is what takes the time of a run. An ensemble run transports one temperature tracer per set through one flow: on the Isar (26,553 nodes, 8 processes), eight further tracers made a run 1.7 times as long instead of nine times. Tracer 1 is set 1 and WAQTEL's own temperature; the routine is the one of :mod:`axqua.solvers.telemac.heat` with a loop over the sets, and every set has a bed of its own.

The result of the sets is written for the nodes of the loggers: the temperature every few minutes and the statistics of the window (:data:`axqua.solvers.telemac.heat.STATISTICS`), both in the listing. The result file holds the temperatures of set 1.

Used for the initial design of a calibration (:func:`initial_design`) and for the sensitivity to every parameter (:func:`one_at_a_time`).
"""

from __future__ import annotations

import csv
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from axqua.config import HEAT_PARAMETERS, Config
from axqua.solvers.telemac import heat

log = logging.getLogger("axqua")

#: The steering file of an ensemble run and its result.
CAS = "ensemble2d-heat.cas"
RESULTS = "r2d-heat-ensemble.slf"
#: Graphic and listing period [steps]: few frames, and statistics of the loggers on the way.
PERIODS = (100_000_000, 20_000)
#: More sets than this in one run have not been tried; the tracers of a set have to fit into the memory and into TELEMAC's keywords.
MOST_SETS = 64


@dataclass
class Ensemble:
    """The parameter sets of a run and the nodes it reports (numbers from 0)."""

    sets: list[dict[str, float]]
    nodes: list[int] = field(default_factory=list)
    series_step: float = 600.0

    def members(self, cfg: Config) -> list[tuple[float, float]]:
        """Wind factor and bed diffusivity of every set; the case's where a set has none."""
        own = values_of(cfg)
        return [(s.get("wind_factor", own["wind_factor"]),
                 s.get("bed_diffusivity", own["bed_diffusivity"])) for s in self.sets]

    def groundwater(self, cfg: Config) -> list[float] | None:
        """The temperature of the water that returns to the surface per set (from a porous body in fortran mode, or from fixed-rate source regions), or None where the case has no such exchange or the water follows the river."""
        own = values_of(cfg)["groundwater_temperature"]
        values = [s.get("groundwater_temperature", own) for s in self.sets]
        if any(v is None for v in values):
            return None
        exchange = _returns_water(cfg) or bool(cfg.boundaries.internal_sources)
        return [float(v) for v in values] if exchange else None


def _returns_water(cfg: Config) -> bool:
    return bool(cfg.gain_lose.active and cfg.gain_lose.implementation == "fortran")


def values_of(cfg: Config) -> dict[str, float | None]:
    """The parameters a calibration can vary, as the case has them."""
    h = cfg.heat
    return {"wind_factor": float(h.wind_factor), "bed_diffusivity": float(h.bed_diffusivity),
            "groundwater_temperature": (None if h.groundwater_temperature is None
                                        or h.groundwater_from_river
                                        else float(h.groundwater_temperature))}


def check(cfg: Config, sets: list[dict[str, float]]) -> None:
    """Whether one run can compute these sets."""
    from axqua.core.errors import ConfigError

    if not 1 <= len(sets) <= MOST_SETS:
        raise ConfigError(f"an ensemble run computes 1 to {MOST_SETS} parameter sets, not {len(sets)}",
                          subject="heat.sets_per_run", remedy="Split them over several runs.")
    unknown = sorted({name for s in sets for name in s} - set(HEAT_PARAMETERS))
    if unknown:
        raise ConfigError(f"unknown heat parameter(s) {', '.join(unknown)}",
                          subject="heat.calibrate",
                          remedy="Use " + ", ".join(HEAT_PARAMETERS) + ".")
    if cfg.gain_lose.active and not _returns_water(cfg):
        raise ConfigError(
            "an ensemble run needs the exchange with a porous body in its fortran implementation",
            subject="gain_lose.implementation",
            remedy="Set heat.sets_per_run to 1, or use the fortran implementation.")


def design(ranges: dict[str, list[float]], n: int) -> list[dict[str, float]]:
    """*n* sets spread evenly over the ranges: a Sobol sequence, scrambled with a fixed seed so that a repeated calibration has the same design."""
    from scipy.stats import qmc

    unit = qmc.Sobol(d=len(ranges), scramble=True, seed=1).random(n)
    low = np.array([float(a) for a, _ in ranges.values()])
    high = np.array([float(b) for _, b in ranges.values()])
    return [dict(zip(ranges, (float(v) for v in row))) for row in low + unit * (high - low)]


def one_at_a_time(cfg: Config) -> tuple[list[str], list[dict[str, float]]]:
    """The case as it is, and every parameter of ``heat.calibrate`` at the two ends of its range."""
    names, sets = ["reference"], [{}]
    for name, limits in cfg.heat.calibrate.items():
        for value in limits:
            names.append(f"{name}={float(value):g}")
            sets.append({name: float(value)})
    return names, sets


def build(cfg: Config, ensemble: Ensemble):
    """Write the ensemble run beside the unsteady run of the case; returns its setup."""
    from axqua.solvers.telemac import unsteady

    check(cfg, ensemble.sets)
    return unsteady.build_unsteady_case(
        cfg, control_sections=False, out_name=CAS, results_name=RESULTS,
        printout_periods=PERIODS, ensemble=ensemble)


def read(listing: str | Path, n_sets: int, n_nodes: int) -> tuple[np.ndarray, pd.DataFrame]:
    """Statistics and series of the loggers from the listing of an ensemble run.

    The statistics are an array ``[set, logger, (mean, max, min)]`` of the last printout, NaN for a logger that was never wet in the window. The series is a table of ``time`` [s], ``logger`` (from 0) and one column per set.
    """
    stats = np.full((n_sets, n_nodes, 3), np.nan)
    last, rows = -np.inf, []
    with open(listing, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if f"{heat.MARKER} LOGGER" in line:
                v = line.split(f"{heat.MARKER} LOGGER")[1].split()
                time, m, k = float(v[0]), int(v[1]) - 1, int(v[2]) - 1
                if time > last:
                    stats[:] = np.nan
                    last = time
                stats[m, k] = [float(x) for x in v[3:6]]
            elif f"{heat.MARKER} SERIES" in line:
                v = line.split(f"{heat.MARKER} SERIES")[1].split()
                rows.append([float(v[0]), int(v[1]) - 1, *(float(x) for x in v[2:2 + n_sets])])
    series = pd.DataFrame(rows, columns=["time", "logger", *range(n_sets)])
    return stats, series


def run(cfg: Config, ensemble: Ensemble, folder: Path, name: str, *, launch=None,
        labels: list[str] | None = None) -> np.ndarray:
    """Build and run an ensemble; returns the statistics ``[set, logger, (mean, max, min)]``.

    Written to *folder*: ``<name>-sets.csv``, ``<name>-statistics.csv`` and ``<name>-series.csv``. *launch(cfg, cas, duration)* starts the run (the one of the TELEMAC backend by default).
    """
    from axqua.core.errors import SolverError
    from axqua.solvers.telemac.sortie import latest_sortie

    setup = build(cfg, ensemble)
    if launch is None:
        from axqua.solvers.telemac.backend import TelemacBackend

        def launch(c, cas, duration):
            TelemacBackend()._launch(c, ctx=None, cas_file=cas, ncsize=None, solver=None,
                                     name="telemac-heat-ensemble", duration=duration)
    before = latest_sortie(cfg.model_dir, CAS)
    launch(cfg, CAS, setup.duration)
    listing = latest_sortie(cfg.model_dir, CAS)
    if listing is None or listing == before:
        raise SolverError("the ensemble run wrote no listing", subject=str(setup.cas),
                          remedy="Read the messages of the run.", component="telemac2d")
    stats, series = read(listing, len(ensemble.sets), len(ensemble.nodes))
    if not np.isfinite(stats).all():
        dry = sorted({int(k) for _, k, _ in np.argwhere(~np.isfinite(stats))})
        raise SolverError(
            f"the ensemble run has no temperatures for the loggers with the numbers {dry}",
            subject=str(listing),
            remedy="Their nodes were dry in the window, or the run ended before it began.",
            component="telemac2d")
    folder.mkdir(parents=True, exist_ok=True)
    labels = labels or [f"set {m + 1}" for m in range(len(ensemble.sets))]
    own = values_of(cfg)
    pd.DataFrame([{"set": label, **{**own, **s}} for label, s in zip(labels, ensemble.sets)]
                 ).to_csv(folder / f"{name}-sets.csv", index=False)
    pd.DataFrame([(label, int(node), *stats[m, k]) for m, label in enumerate(labels)
                  for k, node in enumerate(ensemble.nodes)],
                 columns=["set", "node", *heat.STATISTICS]
                 ).to_csv(folder / f"{name}-statistics.csv", index=False, float_format="%.5f")
    series.columns = ["time", "logger", *labels]
    series.to_csv(folder / f"{name}-series.csv", index=False, float_format="%.5f")
    return stats


def write_restart(restart: Path, sets: list[dict[str, float]], keys: dict[str, str],
                  stats: np.ndarray) -> None:
    """The finished design as HydroBayesCal restarts from it.

    *restart* is its ``initial-model-outputs.json``, *keys* names each parameter as HydroBayesCal does, *stats* is the result of :func:`run` with the loggers in the order of the calibration points. The table of the collocation points beside the results is the one aXqua counts saved runs in.
    """
    restart = Path(restart)
    quantities = list(heat.STATISTICS)
    outputs = {str(k + 1): [dict(zip(quantities, (float(v) for v in stats[m, k])))
                            for m in range(len(sets))] for k in range(stats.shape[1])}
    data = restart.parents[1] / "calibration-data" / "_".join(quantities)
    for folder in (restart.parent, data):
        folder.mkdir(parents=True, exist_ok=True)
    restart.write_text(json.dumps(outputs, indent=1))
    for path in (restart.with_name("initial-collocation-points.csv"),
                 data / f"collocation-points-{data.name}.csv"):
        with open(path, "w", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(list(keys.values()))
            writer.writerows([[s[name] for name in keys] for s in sets])


def sensitivity_table(names: list[str], stats: np.ndarray, loggers: list[str],
                      error: float) -> pd.DataFrame:
    """How far each end of a range moves the targets from the reference, over the loggers.

    For every set but the reference: the median and the largest change of mean, maximum and minimum [K], and at how many loggers the largest of the three exceeds *error*.
    """
    change = stats[1:] - stats[0]
    rows = []
    for name, delta in zip(names[1:], change):
        row: dict[str, object] = {"set": name}
        for j, quantity in enumerate(heat.STATISTICS):
            row[f"{quantity} median"] = float(np.median(delta[:, j]))
            k = int(np.abs(delta[:, j]).argmax())
            row[f"{quantity} largest"] = float(delta[k, j])
        largest = np.abs(delta).max(axis=1)
        row["loggers above the error"] = int((largest > error).sum())
        row["loggers"] = len(loggers)
        rows.append(row)
    return pd.DataFrame(rows)
