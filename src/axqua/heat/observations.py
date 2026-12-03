"""Measured water temperatures: series of loggers, and their statistics over the window of a run.

A calibration compares three numbers per logger with the run: the mean, the highest and the lowest temperature over a window (``heat.statistics_from`` to the end of the run). They describe what the temperature does over a day, and they are fields of the result like any other, which is what HydroBayesCal reads.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from axqua.heat.forcing import normalise, parse_times, read_table, time_column

log = logging.getLogger("axqua")

ID_NAMES = ("id", "name", "logger", "station", "stone", "sensor", "point")
TEMPERATURE_NAMES = ("temperature", "temp", "tempc", "t", "watertemperature", "tw")
X_NAMES = ("x", "easting", "east")
Y_NAMES = ("y", "northing", "north")

#: A logger is used when its readings cover this share of the window, with no gap longer than :data:`LONGEST_GAP`.
MIN_COVERAGE = 0.9
#: The longest gap between two readings within the window [s].
LONGEST_GAP = 3600.0


def _column(frame: pd.DataFrame, names: tuple[str, ...], what: str, path: Path) -> str:
    for name in frame.columns:
        if normalise(name) in names:
            return name
    raise ValueError(f"{path.name}: no column for {what} ({', '.join(names)})")


def read_series(path: str | Path, *, utc_offset: float = 0.0) -> pd.DataFrame:
    """The readings as a table of ``id``, ``seconds`` (UTC, since 1970) and ``temperature``, sorted.

    Rows of the same logger and time (two sensors of one logger) are averaged.
    """
    path = Path(path)
    frame = read_table(path)
    tcol = time_column(frame)
    if tcol is None:
        raise ValueError(f"{path.name}: no time column")
    times = parse_times(frame[tcol], utc_offset)
    out = pd.DataFrame({
        "id": frame[_column(frame, ID_NAMES, "the logger", path)].astype(str).str.strip(),
        "seconds": np.where(times.isna(), np.nan,
                            times.values.astype("datetime64[s]").astype("int64").astype(float)),
        "temperature": pd.to_numeric(
            frame[_column(frame, TEMPERATURE_NAMES, "the temperature", path)], errors="coerce")})
    out["seconds"] -= 3600.0 * float(utc_offset)
    out = out.dropna()
    if out.empty:
        raise ValueError(f"{path.name}: no reading with a date and a temperature")
    return out.groupby(["id", "seconds"], as_index=False)["temperature"].mean()


def read_points(path: str | Path, crs_epsg: int | None = None) -> pd.DataFrame:
    """The positions of the loggers as a table of ``id``, ``x`` and ``y``, from a point layer or a table."""
    path = Path(path)
    if path.suffix.lower() in (".csv", ".txt", ".tsv"):
        frame = read_table(path)
        x = pd.to_numeric(frame[_column(frame, X_NAMES, "the x coordinate", path)], errors="coerce")
        y = pd.to_numeric(frame[_column(frame, Y_NAMES, "the y coordinate", path)], errors="coerce")
    else:
        import geopandas as gpd

        frame = gpd.read_file(path)
        if crs_epsg is not None and frame.crs is not None and frame.crs.to_epsg() != crs_epsg:
            frame = frame.to_crs(epsg=crs_epsg)
        points = frame.geometry.representative_point()
        x, y = points.x, points.y
    out = pd.DataFrame({"id": frame[_column(frame, ID_NAMES, "the logger", path)]
                        .astype(str).str.strip(), "x": x, "y": y}).dropna()
    if out["id"].duplicated().any():
        twice = sorted(set(out.loc[out["id"].duplicated(), "id"]))
        raise ValueError(f"{path.name}: more than one position for {', '.join(twice)}")
    return out.reset_index(drop=True)


def statistics(series: pd.DataFrame, start: float, end: float) -> pd.DataFrame:
    """Mean, highest and lowest temperature per logger over ``start`` to ``end`` (UTC, s), as a table of ``id``, ``mean``, ``max``, ``min`` and ``readings``.

    The mean is the one of the linear interpolation between the readings, so an uneven interval does not weight it. A logger that does not cover the window is left out with a warning.
    """
    rows = []
    for name, group in series.groupby("id"):
        t = group["seconds"].to_numpy(float)
        v = group["temperature"].to_numpy(float)
        inside = (t >= start) & (t <= end)
        if not inside.any():
            continue
        t, v = t[inside], v[inside]
        gaps = np.diff(np.concatenate([[start], t, [end]]))
        if (t[-1] - t[0]) < MIN_COVERAGE * (end - start) or gaps.max() > LONGEST_GAP:
            log.warning("water temperature of %s: its readings do not cover the window of the "
                        "run (longest gap %.1f h); not used", name, gaps.max() / 3600.0)
            continue
        mean = float(np.trapezoid(v, t) / (t[-1] - t[0]))
        rows.append((name, mean, float(v.max()), float(v.min()), int(v.size)))
    return pd.DataFrame(rows, columns=["id", "mean", "max", "min", "readings"])
