"""The water temperatures of an unsteady run at the loggers of the case, and how they compare (:mod:`axqua.heat.comparison`)."""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from axqua.config import Config
from axqua.heat import comparison, observations

log = logging.getLogger("axqua")

#: The folder of the comparison below ``postprocessing``.
FOLDER = "water-temperature"


def series_at(cfg: Config, nodes, ids, start: float) -> pd.DataFrame:
    """The simulated temperature at *nodes* in every frame of the unsteady result, as a table of ``id``, ``seconds`` (UTC) and ``temperature``; *start* is the UTC second of the start of the run."""
    from axqua.core import selafin

    result = selafin.SelafinFile(cfg.model_path(cfg.results_unsteady_slf))
    nodes = np.asarray(nodes, int)
    rows = []
    for k, time in enumerate(result.times):
        # one variable of one frame: read_slf would read the whole file for every frame
        values = result.frame(k, ["TEMPERATURE"])["TEMPERATURE"]
        rows += [(name, start + float(time), float(values[node]))
                 for name, node in zip(ids, nodes)]
    return pd.DataFrame(rows, columns=["id", "seconds", "temperature"])


def compare(cfg: Config) -> dict | None:
    """Compare the unsteady result with the loggers of the case, or None where it names none.

    Written to ``postprocessing/water-temperature/``: ``scores.csv``, ``scores-reference.csv``, ``series.csv`` and ``comparison.png``. Compared is the window of ``heat.statistics_from`` (the whole run without it).
    """
    from axqua.solvers.telemac import heat, heat_calibration, unsteady

    h = cfg.heat
    if not h.enabled or h.observations is None or h.observation_points is None:
        return None
    inflow = unsteady.load_hydrograph(cfg, unsteady._load_liquids(cfg))
    times = np.asarray(inflow.times_s, float)
    start = inflow.origin.timestamp() - 3600.0 * float(h.inflow_utc_offset)
    duration = float(times[-1] - times[0])
    window = heat.statistics_window(cfg, duration) or 0.0
    _, loggers = heat_calibration.targets(cfg, start + window, start + duration)
    simulated = series_at(cfg, loggers["node"], loggers["id"], start)
    measured = observations.read_series(h.observations,
                                        utc_offset=float(h.observations_utc_offset))
    limits = (start + window, start + duration)
    table = comparison.scores(simulated, measured, *limits)
    base = comparison.scores(
        comparison.reference(start + times - times[0], inflow.temperatures, inflow.lines,
                             loggers["id"]), measured, *limits)
    folder = Path(cfg.postprocessing_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    table.to_csv(folder / "scores.csv", index=False, float_format="%.3f")
    base.to_csv(folder / "scores-reference.csv", index=False, float_format="%.3f")
    simulated.to_csv(folder / "series.csv", index=False, float_format="%.4f")
    figure = None
    if not table.empty:
        figure = comparison.plot(folder / "comparison.png", simulated, measured, table, *limits)
    text = comparison.summary(table, base)
    log.info("%s -> %s", text, folder)
    return {"scores": table, "reference": base, "folder": folder, "figure": figure,
            "summary": text}
