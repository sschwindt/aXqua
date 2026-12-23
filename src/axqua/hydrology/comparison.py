"""The runoff of a hydrology run beside what was measured at its outflow lines.

Every hydrology run of a case with ``hydrology.runoff_records`` is compared with them (:func:`axqua.hydrology.report.analyze` calls :func:`compare`): the run before a calibration, the run with the calibrated values, and the run of another storm, which is the validation (:mod:`axqua.hydrology.storms`). Per outflow line, the table names the runoff volume and the largest discharge of both with their relative difference, how much later the peak of the model comes, the efficiency of Nash and Sutcliffe (1970) at the times of the readings, and the share of the readings that the model meets within their error; with measured sediment also the sediment yield of both.

The discharge of the model is TELEMAC's own through the boundary (the listing, one value per minute of simulated time), so it does not depend on the printouts of the result. Volumes are integrated over the time that the measurement and the run have in common.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path

import numpy as np
import pandas as pd

log = logging.getLogger("axqua.hydrology.comparison")

#: The files, without their endings.
STEM = "runoff-comparison"


def efficiency(measured, simulated) -> float | None:
    """The efficiency of Nash and Sutcliffe (1970): 1 for a perfect model, 0 for one no better than the mean of the measurements; None where all measurements are the same."""
    measured, simulated = np.asarray(measured, dtype=float), np.asarray(simulated, dtype=float)
    spread = float(np.sum((measured - measured.mean()) ** 2))
    return None if spread <= 0.0 else 1.0 - float(np.sum((measured - simulated) ** 2)) / spread


def _two(value: float) -> str:
    """Two decimals, more where they would round to a perfect 1."""
    return f"{value:.3f}" if 0.99 < value < 1.0 else f"{value:.2f}"


def _relative(simulated: float, measured: float) -> float | None:
    return None if not measured else (simulated - measured) / measured


def _volume(t: np.ndarray, q: np.ndarray) -> float:
    return float(np.sum(0.5 * (q[1:] + q[:-1]) * np.diff(t)))


def hydrograph_row(times, measured, t, q, error: float) -> dict:
    """The numbers of one hydrograph: readings *measured* [m3/s] at *times*, the model *q* at *t*, the *error* of a reading as a share."""
    from axqua.hydrology.calibration import reading_error

    inside = (times >= t[0]) & (times <= t[-1])
    times, measured = times[inside], measured[inside]
    if times.size < 2 or not measured.max() > 0.0:
        return {}
    at = np.interp(times, t, q)
    grid = np.unique(np.concatenate([times, t[(t > times[0]) & (t < times[-1])]]))
    model = np.interp(grid, t, q)
    errors = reading_error(measured, error, float(measured.max()))
    volumes = _volume(times, measured), _volume(grid, model)
    peaks = float(measured.max()), float(model.max())
    return {"measured_volume_m3": volumes[0], "simulated_volume_m3": volumes[1], "volume_difference": _relative(volumes[1], volumes[0]),
            "measured_peak_m3_s": peaks[0], "simulated_peak_m3_s": peaks[1], "peak_difference": _relative(peaks[1], peaks[0]),
            "peak_delay_s": float(grid[np.argmax(model)] - times[np.argmax(measured)]),
            "efficiency": efficiency(measured, at), "within_error": float(np.mean(np.abs(at - measured) <= errors)),
            "readings": int(times.size)}


def _sediment_at(cfg, station) -> float | None:
    """The suspended sediment that left through the line of *station* over the run [kg], from the last printout of the result."""
    from axqua.core.selafin import SelafinFile

    result = SelafinFile(Path(cfg.model_path(cfg.results_hydrology_slf)))
    name = next((n for n in result.var_names if n.strip().startswith("SEDIMENT YIELD")), None)
    return None if name is None else float(result.frame(len(result.times) - 1, [name])[name][station.node])


def compare(cfg, listing: Path, out: Path) -> list[dict]:
    """Compare the run of *listing* with the measured runoff of the case and write ``runoff-comparison`` (.csv, .json, .png) into *out*; returns a row per record, empty for a case without records."""
    from axqua.hydrology import calibration, convergence
    from axqua.solvers.telemac.hydrology import rain_series

    records = list(cfg.hydrology.runoff_records)
    if not records:
        return []
    problems = [text for record in records for text in record.problems()]
    if problems:
        raise ValueError("; ".join(problems))
    lines = convergence.outflow_lines(cfg)
    labels = [line["label"] for line in lines]
    there = calibration.stations(cfg)
    t, series = convergence.line_series(listing, cfg.model_path(cfg.boundary_cli), cfg.model_path(cfg.geometry_slf), lines)
    origin = rain_series(cfg).origin
    rows, curves = [], []
    for record in records:
        station = calibration._station_of(record, there, labels)
        q = series[labels.index(station.line)]
        row: dict = {"line": station.line}
        hydrograph = None
        if record.values is not None:
            hydrograph = calibration.read_hydrograph(record, origin)
            row.update(hydrograph_row(*hydrograph, t, q, float(record.error)))
            curves.append((station.line, *hydrograph, float(record.error), q, row))
        else:
            simulated = _volume(t, q)
            row.update(measured_volume_m3=float(record.volume), simulated_volume_m3=simulated, volume_difference=_relative(simulated, float(record.volume)))
        if record.sediment_yield is not None or record.concentrations is not None:
            mass, _ = calibration.sediment_yield(record, hydrograph, origin)
            simulated = _sediment_at(cfg, station)
            if simulated is not None:
                row.update(measured_sediment_kg=mass, simulated_sediment_kg=simulated, sediment_difference=_relative(simulated, mass))
        rows.append(row)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out / f"{STEM}.csv", index=False)
    with_values = str(cfg.hydrology.calibrated_with or "")
    (out / f"{STEM}.json").write_text(json.dumps({"case": cfg.name, "calibrated_with": with_values, "lines": rows}, indent=2) + "\n")
    if curves:
        plot(out / f"{STEM}.png", t, curves, _title(cfg.name, with_values))
    for row in rows:
        log.info("  %s", describe(row))
    return rows


def _title(name: str, calibrated_with: str) -> str:
    return f"{name}: measured and simulated runoff" + (f" (calibrated with {calibrated_with})" if calibrated_with else "")


def describe(row: dict) -> str:
    """One line per outflow line for the log and the job."""
    def percent(key: str) -> str:
        value = row.get(key)
        return "" if value is None or not math.isfinite(value) else f" ({100 * value:+.0f} %)"

    parts = []
    if "measured_volume_m3" in row:
        parts.append(f"volume {row['simulated_volume_m3']:.4g} for {row['measured_volume_m3']:.4g} m3 measured{percent('volume_difference')}")
    if "measured_peak_m3_s" in row:
        parts.append(f"peak {row['simulated_peak_m3_s']:.3g} for {row['measured_peak_m3_s']:.3g} m3/s{percent('peak_difference')}, {row['peak_delay_s'] / 60:+.0f} min")
        if row.get("efficiency") is not None:
            parts.append(f"efficiency {_two(row['efficiency'])}")
    if "measured_sediment_kg" in row:
        parts.append(f"sediment {row['simulated_sediment_kg']:.3g} for {row['measured_sediment_kg']:.3g} kg{percent('sediment_difference')}")
    return f"runoff at {row['line']}: " + ("; ".join(parts) or "no reading during the simulation")


def plot(path: Path, t: np.ndarray, curves: list, title: str) -> Path:
    """The hydrographs of every gauged line: the readings with their error and the model."""
    from axqua.calibration_report import COLORS, GRID, INK, INK2, SURFACE, _style
    from axqua.hydrology.calibration import reading_error

    plt = _style()
    fig, axes = plt.subplots(len(curves), 1, figsize=(9.0, 3.4 * len(curves) + 1.0), facecolor=SURFACE, squeeze=False)
    for ax, (line, times, measured, error, q, row) in zip(axes[:, 0], curves):
        small = max(measured.max(), q.max()) < 1.0
        scale = 1000.0 if small else 1.0
        hours = t[-1] >= 7200.0
        unit = 3600.0 if hours else 60.0
        ax.set_facecolor(SURFACE)
        ax.errorbar(times / unit, scale * measured, yerr=scale * reading_error(measured, error, float(measured.max())), fmt="o", ms=3.5,
                    color=INK, ecolor=INK2, elinewidth=0.8, label="measured, with its error", zorder=2)
        ax.plot(t / unit, scale * q, color=COLORS[0], lw=2, label="simulated", zorder=3)
        ax.set_xlim(0.0, max(t[-1], times[times <= t[-1]].max() if (times <= t[-1]).any() else t[-1]) / unit)
        ax.set_ylim(bottom=min(0.0, scale * float(q.min())))
        ax.set_xlabel(f"time from the start of the rain series ({'h' if hours else 'min'})")
        ax.set_ylabel("discharge (L/s)" if small else "discharge (m³/s)")
        note = "" if row.get("efficiency") is None else f"   volume {100 * row['volume_difference']:+.0f} %, peak {100 * row['peak_difference']:+.0f} %, efficiency {_two(row['efficiency'])}"
        ax.set_title(str(line), loc="left", fontsize=13, fontweight="bold")
        ax.set_title(note, loc="right", fontsize=10, color=INK2)
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
    height = float(fig.get_size_inches()[1])
    fig.suptitle(title, x=0.01, y=1.0 - 0.12 / height, ha="left", va="top", fontsize=12)
    handles, names = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, names, loc="upper left", ncol=2, frameon=False, bbox_to_anchor=(0.0, 1.0 - 0.32 / height))
    fig.tight_layout(rect=(0, 0, 1, 1.0 - 0.65 / height))
    fig.savefig(path, dpi=150, facecolor=SURFACE)
    plt.close(fig)
    return path
