"""Calibration of a catchment with HydroBayesCal (step 9 of workflow IV, optional).

What a storm leaves to compare a rainfall-runoff model with is the runoff at its outflow lines. The case names what was measured there in ``hydrology.runoff_records``: a hydrograph, or the volume of the whole event where the runoff was collected in a tank. The generated runoff routine (:mod:`axqua.solvers.telemac.greenampt`) writes the discharge and the volume through every liquid line into the result at the nodes of that line, so HydroBayesCal reads them at a point like a depth: the *station*, a node of the line.

**Targets.** Hydrographs are compared on ``OUTFLOW`` at about :data:`READINGS` times spread evenly over the event, which are printout times of the runs. More readings of the same hydrograph would not add as much information as their number says, because neighboring readings err together, while HydroBayesCal counts each as independent. As soon as one record is a volume, all are compared on ``OUTFLOW VOLUME`` at the end of the run, because every point of a calibration needs every quantity.

**Parameters.** Per soil zone the logarithm of a factor on Ks, because Ks is log-normally distributed in a soil; the initial water content where the soil table gives a range for it, because it trades off against Ks and the survey measures it; and Manning's n per class of the land cover through the roughness table. A volume says nothing about the roughness, so the roughness stays as it is then.

**The sediment** of a case with GAIA is calibrated in a second step (``sediment=True``), once the calibrated runoff is in the case, because the runoff moves the sediment. The target is ``SEDIMENT YIELD``, the suspended sediment that left through a line over the event, measured as a mass or as concentrations of samples along a hydrograph; the parameter is the critical shear stress of the mud unless the case names other keywords of GAIA. This calibration has its own folder (:data:`SEDIMENT_FOLDER`).

**Enough data.** A rainfall-runoff record determines few parameters: Jakeman and Hornberger (1993) found four for years of daily flows. One event has a volume, a peak and its time, so aXqua calibrates at most :data:`PER_HYDROGRAPH` parameters per hydrograph and one per volume or sediment yield, and refuses more.

The runs are the hydrology run of the case in a steering file of their own (:data:`CAS`), with its sediment transport where the case has one: the calibrated model is the model that is used afterwards (the user, 2026-12-23).
"""

from __future__ import annotations

import copy
import logging
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

from axqua.config import CalibrationParameter

log = logging.getLogger("axqua.hydrology.calibration")

DISCHARGE, VOLUME, SEDIMENT = "OUTFLOW", "OUTFLOW VOLUME", "SEDIMENT YIELD"
#: Steering file of the runs, base name of their results, and the measured points as HydroBayesCal reads them.
CAS = "calibration2d-hydrology.cas"
RESULTS = "r2d-hydrology-calibration"
#: The folder of the calibration of the sediment, below that of the runoff.
SEDIMENT_FOLDER = "sediment"
#: The critical shear stress of the mud as HydroBayesCal names it: a keyword of GAIA and the layer.
MUD_SHEAR = "gaiaLAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD 1"
#: The range of the critical shear stress around the value of the case: a factor of 4 to either side, as for Ks. aXqua's choice.
SHEAR_SPREAD = 4.0
POINTS = "measurements-calibration.csv"
#: The column of the points file with the time of a reading [s].
TIME = "time"
#: Readings of a hydrograph a calibration takes, about, spread evenly over the event.
READINGS = 24
#: The event lasts while the measured discharge is above this share of its peak.
EVENT_SHARE = 0.05
#: The error of a reading is at least this share of the measured peak: the relative error of a gauge says nothing at a discharge near zero.
LEAST_ERROR = 0.02
#: Parameters that one hydrograph (its volume, its peak and the time of the peak) or one volume can determine at most.
PER_HYDROGRAPH, PER_VOLUME = 3, 1
#: The range of Ks around the value of the soil table where the table gives none: a factor of 4 to either side. aXqua's choice; infiltration tests make it narrower.
KS_SPREAD = 4.0
#: A soil zone is calibrated without a word in the table when it covers at least this share of the catchment.
LEAST_SHARE = 0.10
#: The share of the runoff volume that may lie outside the time of the sediment samples before a yield computed from them is refused.
UNSAMPLED = 0.5
#: Printouts of the runs: the depth, and the results of the liquid lines (letters O, R and Z).
PRINTOUTS = "H,O,R,Z"


@dataclass(frozen=True)
class Station:
    """The node of an outflow line at which the model is read, with the coordinates its result stores."""

    line: str
    boundary: int
    node: int
    x: float
    y: float


@dataclass
class Targets:
    """What a calibration compares the model with."""

    quantity: str
    table: pd.DataFrame
    interval: float | None = None              # printout interval of the runs [s], None for the end only
    notes: list[str] = field(default_factory=list)
    hydrographs: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)


def _error(message: str, subject: str, remedy: str):
    from axqua.core.errors import ConfigError

    return ConfigError(message, subject=subject, remedy=remedy)


# --------------------------------------------------------------------------- #
# the measured runoff
# --------------------------------------------------------------------------- #


def read_hydrograph(record, origin: pd.Timestamp | None = None) -> tuple[np.ndarray, np.ndarray]:
    """The times [s from the start of the rain series] and discharges [m3/s] of *record*. Dates need *origin*, the date of the model's time zero. Rows without a value (empty, -999) are left out."""
    return _read_series(record.values, origin, float(record.clock_offset),
                        ("discharge", "flow", "runoff", "abfluss", "m3/s", "l/s"), "q", lambda column: _flow_factor(column, record.units))


#: A unit of a discharge in the name of a column: a volume or a depth per time.
_FLOW_UNIT = re.compile(r"(m3|m³|m\^3|ft3|ft³|(?<![a-zà-ÿ])(?:ml|mm|l))(?:\s*/\s*(s|sec|min|hr|h|day|d)(?!\w)|[\s.]*s\^?(?:-1|⁻¹))")


def _flow_factor(column, units: str) -> float:
    """The factor from *units* of the record to m3/s. A column that names another unit is refused: a factor of 1000 between l/s and m3/s is seen only in the calibrated values."""
    found = _FLOW_UNIT.search(str(column).lower())
    if found is not None:
        time = found[2] or "s"
        named = f"{found[1].replace('³', '3').replace('^', '')}/{'s' if time == 'sec' else time}"
        if named != units:
            raise ValueError(f"the column {column!r} is in {named} and the record in {units}: " + (f"set the units of the record to {named}" if named in ("m3/s", "l/s") else "convert it to m3/s or l/s"))
    return 1e-3 if units == "l/s" else 1.0


def _read_series(path, origin: pd.Timestamp | None, clock_offset: float, words: tuple[str, ...], letter: str, factor) -> tuple[np.ndarray, np.ndarray]:
    """A table of time and one value: the column whose name has one of *words*, else one that begins with *letter*, else the first with numbers. *factor* gives the factor of the values from the name of their column."""
    from axqua.hydrology import rainfall

    path = Path(path)
    frame = rainfall._read_table(path)
    tcol = rainfall._column(frame, "time", "date", "datum", "zeit", "stamp") or next(
        (c for c in frame.columns if str(c).lower().strip() in ("t", "t_s", "seconds", "s")), None)
    if tcol is None:
        raise ValueError(f"{path.name}: no time column (time, date, datum, zeit or t)")
    vcol = rainfall._column(frame, *words, exclude=(tcol,)) or next(
        (c for c in frame.columns if c != tcol and str(c).lower().strip().startswith(letter)), None) or next(
        (c for c in frame.columns if c != tcol and pd.to_numeric(frame[c], errors="coerce").notna().any()), None)
    if vcol is None:
        raise ValueError(f"{path.name}: no column with numbers beside the time")
    frame, parsed, _ = rainfall._data_rows(frame, tcol, [vcol], path.name)
    seconds, first = rainfall._seconds(frame[tcol], parsed)
    if first is not None:
        if origin is None:
            raise ValueError(f"{path.name} has dates and the rain series has none: give the times in seconds from the start of the rain series, or a rain series with dates")
        seconds = seconds + (first - origin).total_seconds() + 3600.0 * clock_offset
    values = rainfall._no_measurement(frame[vcol]).to_numpy(dtype=float) * factor(vcol)
    there = np.isfinite(values)
    times, values = np.asarray(seconds, dtype=float)[there], values[there]
    if times.size < 3:
        raise ValueError(f"{path.name}: at least three readings are needed")
    if np.any(np.diff(times) <= 0):
        raise ValueError(f"{path.name}: the times do not increase")
    if not values.max() > 0:
        raise ValueError(f"{path.name}: no reading is above zero")
    return times, values


def event_window(times: np.ndarray, values: np.ndarray) -> tuple[float, float]:
    """From the last reading before the runoff to the first one after it: the readings above :data:`EVENT_SHARE` of the peak and their neighbors."""
    above = np.flatnonzero(values > EVENT_SHARE * values.max())
    return float(times[max(above[0] - 1, 0)]), float(times[min(above[-1] + 1, len(times) - 1)])


def sediment_yield(record, hydrograph: tuple[np.ndarray, np.ndarray] | None, origin: pd.Timestamp | None = None) -> tuple[float, float]:
    """The suspended sediment of the event [kg] and the share of the runoff volume that lies outside the time of the samples: the mass the record gives, or the integral of discharge times concentration (g/l is kg/m3; a column that names mg/l or g/m3 is converted). The first and the last concentration hold before and after the samples."""
    if record.concentrations is None:
        return float(record.sediment_yield), 0.0
    from axqua.hydraulics import concentration_factor

    t, q = hydrograph
    at, c = _read_series(record.concentrations, origin, float(record.clock_offset), ("concentration", "sediment", "ssc", "g/l", "kg/m3", "schweb"), "c",
                         lambda column: concentration_factor(column) or 1.0)
    times = np.unique(np.concatenate([t, at[(at > t[0]) & (at < t[-1])]]))
    flow = np.interp(times, t, q)
    load = flow * np.interp(times, at, c)
    steps = np.diff(times)
    volume = 0.5 * (flow[1:] + flow[:-1]) * steps
    middle = 0.5 * (times[1:] + times[:-1])
    outside = float(volume[(middle < at[0]) | (middle > at[-1])].sum() / volume.sum())
    return float(np.sum(0.5 * (load[1:] + load[:-1]) * steps)), outside


def reading_error(values, share: float, peak: float) -> np.ndarray:
    """The error of readings [m3/s]: *share* of each value and :data:`LEAST_ERROR` of the peak, in quadrature."""
    return np.hypot(share * np.asarray(values, dtype=float), LEAST_ERROR * peak)


# --------------------------------------------------------------------------- #
# the stations and the targets
# --------------------------------------------------------------------------- #


def stations(cfg) -> dict[str, Station]:
    """A node per outflow line of the layer: the one nearest the middle of the line that no other node shares its stored coordinates with. A result stores them in single precision (0.5 m at a UTM northing), and HydroBayesCal reads the node whose coordinates are exactly those of the point. Lines that the model has split into two boundaries are left out, because neither holds the runoff of the line."""
    from axqua.hydrology import convergence

    lines = convergence.outflow_lines(cfg)
    geometry, cli = cfg.model_path(cfg.geometry_slf), cfg.model_path(cfg.boundary_cli)
    for path in (geometry, cli):
        if not Path(path).is_file():
            raise _error(f"the case is not built ({Path(path).name} is missing)", str(path), "Build the case and run its hydrology simulation first.")
    x, y, ikle = convergence._geometry(geometry)
    stored = np.column_stack([x, y]).astype(np.float32).astype(float)
    _, place, count = np.unique(stored, axis=0, return_inverse=True, return_counts=True)
    alone = count[np.ravel(place)] == 1
    found: dict[int, list[dict]] = {}
    for boundary, k in convergence.boundaries_of_lines(cli, x, y, ikle, lines):
        found.setdefault(k, []).append(boundary)
    out = {}
    for k, boundaries in found.items():
        nodes = boundaries[0]["nodes"]
        middle = len(nodes) // 2
        node = next((n for n in sorted(nodes, key=lambda n: abs(nodes.index(n) - middle)) if alone[n]), None)
        if len(boundaries) > 1 or node is None:
            continue
        label = lines[k]["label"]
        out[label] = Station(label, int(boundaries[0]["index"]), int(node), float(stored[node, 0]), float(stored[node, 1]))
    return out


def _station_of(record, there: dict[str, Station], lines: list[str]) -> Station:
    name = str(record.line).strip().lower()
    for label, station in there.items():
        if label.lower() == name:
            return station
    if name in (label.lower() for label in lines):
        raise _error(f"the outflow line {record.line!r} is more than one boundary of the model, or lies on none", "hydrology.runoff_records",
                     "Draw the stretch that the station gauges as one outflow line and build the case again.")
    raise _error(f"no outflow line is called {record.line!r}", "hydrology.runoff_records",
                 f"The outflow lines of the case: {', '.join(repr(label) for label in lines) or 'none'}.")


def targets(cfg, *, duration: float, origin: pd.Timestamp | None = None, step: float = 60.0, sediment: bool = False) -> Targets:
    """The points of a calibration of *cfg* whose runs last *duration* seconds. *step* is the smallest printout interval [s], a multiple of the time step of the steering file; *origin* the date of the model's time zero; *sediment* takes the measured sediment yields instead of the runoff."""
    from axqua.hydrology import convergence

    records = list(cfg.hydrology.runoff_records)
    if sediment:
        records = [r for r in records if r.sediment_yield is not None or r.concentrations is not None]
        if not records:
            raise _error("the case names no measured sediment", "hydrology.runoff_records",
                         "Give the sediment yield of the event at an outflow line (sediment_yield), or the concentrations of samples along its hydrograph (concentrations).")
    if not records:
        raise _error("the case names no measured runoff", "hydrology.runoff_records",
                     "Give the hydrograph or the runoff volume measured at an outflow line during the storm of the case.")
    problems = [text for record in records for text in record.problems()]
    if problems:
        raise _error("; ".join(problems), "hydrology.runoff_records", "Correct the entries of the measured runoff.")
    names = [str(record.line).strip().lower() for record in records]
    if len(set(names)) < len(names):
        raise _error("two records of the runoff name the same outflow line", "hydrology.runoff_records", "Keep one record per outflow line.")
    lines = [line["label"] for line in convergence.outflow_lines(cfg)]
    there = stations(cfg)
    places = [_station_of(record, there, lines) for record in records]
    curves, notes = {}, []
    for record, place in zip(records, places):
        if record.values is not None:
            try:
                curves[place.line] = read_hydrograph(record, origin)
            except (OSError, ValueError) as exc:
                raise _error(f"the runoff at {place.line!r} cannot be read: {exc}", str(record.values), "Correct the table.") from exc
    if sediment:
        return Targets(SEDIMENT, _yields(records, places, curves, origin, notes), None, notes, curves)
    if len(curves) < len(records):
        table = _volumes(records, places, curves, duration, notes)
        return Targets(VOLUME, table, None, notes, curves)
    table, interval = _readings(records, places, curves, duration, step, notes)
    return Targets(DISCHARGE, table, interval, notes, curves)


def _volumes(records, places, curves, duration: float, notes: list[str]) -> pd.DataFrame:
    """One point per record: the volume of the event at the end of the run."""
    rows = []
    for record, place in zip(records, places):
        volume = record.volume
        if volume is None:
            t, q = curves[place.line]
            inside = (t >= 0.0) & (t <= duration)
            volume = float(np.sum(0.5 * (q[inside][1:] + q[inside][:-1]) * np.diff(t[inside]))) if inside.sum() > 1 else 0.0
            if max(q[0], q[-1]) > EVENT_SHARE * q.max() or not volume > 0.0:
                raise _error(f"the hydrograph at {place.line!r} does not cover the whole event, so it gives no runoff volume", "hydrology.runoff_records",
                             "Give the volume of this line as well, or leave out the records without a hydrograph.")
        rows.append({"x": place.x, "y": place.y, "z": 0.0, f"{VOLUME}_DATA": float(volume), f"{VOLUME}_ERROR": float(record.error) * float(volume), "line": place.line})
    notes.append("compared on the runoff volume of the event, because a record has no hydrograph")
    table = pd.DataFrame(rows)
    table.insert(0, "id", np.arange(1, len(table) + 1))
    return table


def _yields(records, places, curves, origin, notes: list[str]) -> pd.DataFrame:
    """One point per record: the suspended sediment of the event at the end of the run."""
    rows = []
    for record, place in zip(records, places):
        try:
            mass, outside = sediment_yield(record, curves.get(place.line), origin)
        except (OSError, ValueError) as exc:
            raise _error(f"the sediment at {place.line!r} cannot be read: {exc}", str(record.concentrations), "Correct the table.") from exc
        if outside > UNSAMPLED:
            raise _error(f"{outside:.0%} of the runoff at {place.line!r} left before the first or after the last sediment sample, so the samples give no sediment yield", "hydrology.runoff_records",
                         "Give samples over the whole event, or the sediment yield itself.")
        if outside > 0.1:
            notes.append(f"{place.line}: {outside:.0%} of the runoff left before the first or after the last sediment sample; the concentration of that sample is used there")
        rows.append({"x": place.x, "y": place.y, "z": 0.0, f"{SEDIMENT}_DATA": mass, f"{SEDIMENT}_ERROR": float(record.sediment_error) * mass, "line": place.line})
    table = pd.DataFrame(rows)
    table.insert(0, "id", np.arange(1, len(table) + 1))
    return table


def _readings(records, places, curves, duration: float, step: float, notes: list[str]) -> tuple[pd.DataFrame, float]:
    """The hydrographs at the printout times of the runs, and the printout interval [s]."""
    windows = {line: event_window(*curve) for line, curve in curves.items()}
    first = max(min(a for a, _ in windows.values()), 0.0)
    last = min(max(b for _, b in windows.values()), duration)
    if not last > first:
        raise _error("the measured runoff lies outside the time of the simulation", "hydrology.runoff_records",
                     f"The run lasts from 0 to {duration:g} s after the start of the rain series: check the dates and clock_offset, or raise hydrology.drain_time.")
    interval = step * max(1, math.ceil((last - first) / READINGS / step - 1e-9))
    rows = []
    for record, place in zip(records, places):
        t, q = curves[place.line]
        a, b = windows[place.line]
        if b > duration:
            notes.append(f"{place.line}: the simulation ends {b - duration:.0f} s before the measured runoff; the readings after its end are not used")
        k = np.arange(math.floor(max(a, 0.0) / interval), math.ceil(min(b, duration) / interval) + 1)
        at = k[k > 0] * interval
        at = at[(at >= t[0]) & (at <= min(t[-1], duration))]
        # a value between two readings only where they are no further apart than a gap in the record would be
        after = np.clip(np.searchsorted(t, at), 1, len(t) - 1)
        at = at[(t[after] - t[after - 1]) <= max(2.0 * interval, 2.0 * float(np.median(np.diff(t))))]
        if at.size < 3:
            raise _error(f"the hydrograph at {place.line!r} has fewer than three readings during the simulation", "hydrology.runoff_records",
                         "Give a record of the whole event, or its runoff volume.")
        values = np.interp(at, t, q)
        errors = reading_error(values, float(record.error), float(q.max()))
        rows += [{"x": place.x, "y": place.y, "z": 0.0, f"{DISCHARGE}_DATA": v, f"{DISCHARGE}_ERROR": e, TIME: s, "line": place.line}
                 for s, v, e in zip(at, values, errors)]
    table = pd.DataFrame(rows)
    table.insert(0, "id", np.arange(1, len(table) + 1))
    return table, float(interval)


# --------------------------------------------------------------------------- #
# the parameters
# --------------------------------------------------------------------------- #


def zone_shares(cfg) -> dict[int, float]:
    """The share of the catchment that each soil zone covers in the built model (``SOIL ZONE`` of the geometry), empty without one."""
    from axqua.core import selafin

    path = Path(cfg.model_path(cfg.geometry_slf))
    if not path.is_file():
        return {}
    data = selafin.read_slf(path, frame=0)
    zone = next((v for name, v in data["values"].items() if name.strip().upper().startswith("SOIL ZONE")), None)
    if zone is None:
        return {}
    x, y, tri = np.asarray(data["x"], float), np.asarray(data["y"], float), np.asarray(data["ikle"], int)
    area = 0.5 * np.abs((x[tri[:, 1]] - x[tri[:, 0]]) * (y[tri[:, 2]] - y[tri[:, 0]]) - (x[tri[:, 2]] - x[tri[:, 0]]) * (y[tri[:, 1]] - y[tri[:, 0]]))
    weight = np.bincount(tri.ravel(), np.repeat(area / 3.0, 3), minlength=len(x))
    ids = np.rint(np.asarray(zone, float)).astype(int)
    return {int(i): float(weight[ids == i].sum() / weight.sum()) for i in np.unique(ids)}


def table_declares(cfg) -> bool:
    """Whether the soil table says anything about a calibration."""
    from axqua.hydrology import soil

    return cfg.hydrology.infiltration != "none" and any(zone.calibration for zone in soil.case_zones(cfg).values())


def soil_parameters(cfg) -> list[CalibrationParameter]:
    """The calibration parameters of the soil zones (:data:`axqua.hydrology.soil.CALIBRATION_COLUMNS` of the soil table).

    A zone takes part when the table gives it a range or ``calibration: yes``, or, where the table says nothing about calibration at all, when it covers at least :data:`LEAST_SHARE` of the catchment. ``calibration: no`` and a zone without infiltration never do.
    """
    from axqua.hydrology import soil
    from axqua.solvers.telemac.greenampt import INITIAL_WATER, KS_FACTOR

    if cfg.hydrology.infiltration == "none":
        return []
    zones = soil.case_zones(cfg)
    silent = not table_declares(cfg)
    shares = zone_shares(cfg) if silent else {}
    out = []
    for ident, zone in sorted(zones.items()):
        said = zone.calibration
        if zone.sealed or not zone.ks_mm_h > 0.0 or said.get("calibrate") is False:
            continue
        ks = (said.get("ks_min"), said.get("ks_max"))
        theta = (said.get("theta_i_min"), said.get("theta_i_max"))
        if silent and shares.get(ident, 1.0) < LEAST_SHARE:
            continue
        for low, high, what in ((*ks, "ks"), (*theta, "theta_i")):
            if (low is None) != (high is None) or (low is not None and not 0.0 < low < high):
                raise _error(f"soil zone {ident}: {what}_min and {what}_max are no range ({low} to {high})", "hydrology.soil_table",
                             f"Give both, with {what}_min above 0 and below {what}_max.")
        if None not in ks:
            low, high = (math.log10(v / zone.ks_mm_h) for v in ks)
        elif silent or said.get("calibrate"):
            low, high = -math.log10(KS_SPREAD), math.log10(KS_SPREAD)
        else:
            low = high = None
        if low is not None:
            out.append(CalibrationParameter(f"f.{KS_FACTOR}{ident}", round(low, 5), round(high, 5),
                                            f"soil zone {ident}: log10 of the factor on Ks = {zone.ks_mm_h:g} mm/h ({zone.ks_mm_h * 10 ** low:.3g} to {zone.ks_mm_h * 10 ** high:.3g} mm/h)"))
        if None not in theta:
            if not theta[1] < zone.theta_s:
                raise _error(f"soil zone {ident}: theta_i_max {theta[1]:g} is not below theta_s {zone.theta_s:g}", "hydrology.soil_table", "Correct the range of the initial water content.")
            out.append(CalibrationParameter(f"f.{INITIAL_WATER}{ident}", float(theta[0]), float(theta[1]), f"soil zone {ident}: initial water content (-)"))
    return out


def parameters(cfg, quantity: str) -> list[CalibrationParameter]:
    """The parameters a calibration on *quantity* varies: those of the case (:func:`axqua.calibration.telemac_parameters`), without the roughness where only volumes were measured. The keywords of GAIA belong to the calibration of the sediment and everything else to that of the runoff."""
    from axqua.calibration import telemac_parameters

    found = telemac_parameters(cfg)
    gaia = [p for p in found if str(p.name).lower().startswith("gaia")]
    if quantity == SEDIMENT:
        return gaia or sediment_parameters(cfg)
    found = [p for p in found if p not in gaia]
    if quantity == VOLUME:
        rough = [p.name for p in found if str(p.name).startswith("zone")]
        if rough:
            log.info("the roughness (%s) stays as it is: a runoff volume says nothing about it", ", ".join(rough))
            found = [p for p in found if p.name not in rough]
    return found


def sediment_parameters(cfg) -> list[CalibrationParameter]:
    """The critical shear stress of the mud, where the case names no parameter of GAIA itself."""
    m = cfg.morphodynamics
    value = m.mud_erosion_shear
    value = value[0] if isinstance(value, (list, tuple)) else value
    if value is None or not any(m.class_type(c) == "CO" for c in m.classes):
        return []
    return [CalibrationParameter(MUD_SHEAR, float(value) / SHEAR_SPREAD, float(value) * SHEAR_SPREAD, "critical shear stress of the mud [N/m2]")]


#: The bed variables of the start file that outrank a keyword of GAIA, by the end of their names.
_PER_NODE = {"LAYERS CRITICAL EROSION SHEAR STRESS OF THE MUD": ("TOCEMU", "mud_erosion_shear"),
             "LAYERS PARTHENIADES CONSTANT": ("PARTHE", "partheniades"),
             "LAYERS MUD CONCENTRATION": ("CONC", "mud_concentration"),
             "LAYERS INITIAL THICKNESS": ("THICKNES", "layer_thickness"),
             "CLASSES INITIAL FRACTION": ("RAT1", "sand, silt, clay")}


def check_sediment(cfg) -> None:
    """Refuse a calibration of the sediment where the case has none in suspension."""
    if not cfg.morphodynamics.suspended_classes:
        raise _error("the case has no suspended sediment to calibrate", "morphodynamics.enabled",
                     "Set up sediment transport with the Sediment transport wizard and build the case again.")


def check_keywords(cfg, found: list) -> None:
    """Refuse a parameter of GAIA that the soil zones give per node: GAIA reads those from the start file of the bed (:mod:`axqua.solvers.telemac.gaia_bed`) and not from the keyword a calibration rewrites, so every run would be the same."""
    from axqua.core.selafin import SelafinFile
    from axqua.solvers.telemac.gaia_bed import START_FILE

    path = Path(cfg.model_path(START_FILE))
    if not path.is_file():
        return
    names = [str(name).strip() for name in SelafinFile(path).var_names]
    for p in found:
        for keyword, (end, column) in _PER_NODE.items():
            if keyword in str(p.name).upper() and any(name.endswith(end) for name in names):
                raise _error(f"the soil zones give {keyword.lower()} per zone, which outranks the keyword that a calibration varies", "hydrology.soil_table",
                             f"Remove the column {column} from the soil table for the calibration, so that the catchment has the value of the case settings.")


def check_sufficiency(found: list, goal: Targets) -> None:
    """Refuse a calibration of more parameters than the measured runoff can determine."""
    n = goal.table["line"].nunique()
    limit = n * (PER_HYDROGRAPH if goal.quantity == DISCHARGE else PER_VOLUME)
    if not found:
        if goal.quantity == SEDIMENT:
            raise _error("the case names no sediment parameter to calibrate", "calibration.parameters",
                         "Give the soil a critical shear stress (morphodynamics.mud_erosion_shear) and build the case again, or name a keyword of GAIA with its range in calibration.parameters.")
        raise _error("the case names no parameter to calibrate", "hydrology.soil_table",
                     "Give a soil zone a range (ks_min, ks_max) in the soil table, or a class of the land cover a range in the roughness table.")
    if len(found) > limit:
        what = f"{n} {({DISCHARGE: 'hydrograph', VOLUME: 'runoff volume', SEDIMENT: 'sediment yield'})[goal.quantity]}{'s' if n > 1 else ''}"
        raise _error(f"{what} cannot determine {len(found)} parameters ({', '.join(str(p.name) for p in found)}); at most {limit}", "calibration.parameters",
                     "Keep the parameters of the largest soil zone and land cover, and set the column calibration of the soil table and of the roughness table to no for the others.")


# --------------------------------------------------------------------------- #
# the runs
# --------------------------------------------------------------------------- #


def case_of(cfg, quantity: str):
    """The case as its calibration sees it: the steering file of the runs and their targets."""
    c = copy.copy(cfg)
    c.calibration = copy.copy(cfg.calibration)
    c.calibration.calibration_quantities = [quantity]
    c.calibration.extraction_quantities = [quantity]
    c.calibration.control_file = CAS
    c.calibration.results_base = RESULTS
    c.calibration.solver_name = "Telemac2d"
    c.calibration.hotstart = False
    c.calibration.outflow_offset = c.calibration.outflow_slope = None
    if quantity == SEDIMENT:
        c.calibration_dir = Path(cfg.calibration_dir) / SEDIMENT_FOLDER
    return c


def write_runs(cfg, interval: float | None) -> Path:
    """The steering file of the runs: the hydrology run of the case with the printouts of the targets. *interval* None prints the first and the last frame only."""
    from axqua.solvers.telemac import steering

    source = Path(cfg.model_path(cfg.hydrology_cas_file))
    text = source.read_text()
    step = float(steering.read_cas_values(source, "TIME STEP")["TIME STEP"])
    period = 100_000_000 if interval is None else max(1, int(round(interval / step)))
    for key, value in (("RESULTS FILE", f"{RESULTS}.slf"), ("VARIABLES FOR GRAPHIC PRINTOUTS", f"'{PRINTOUTS}'"),
                       ("GRAPHIC PRINTOUT PERIOD", str(period))):
        text = steering.set_keyword(text, key, value)
    path = source.with_name(CAS)
    path.write_text(text)
    return path


def check_build(cfg) -> None:
    """The case has to be built with the routine that knows the calibration values."""
    from axqua.solvers.telemac.greenampt import KS_FACTOR

    cas = Path(cfg.model_path(cfg.hydrology_cas_file))
    routine = Path(cfg.model_path(cfg.user_fortran_dir)) / ROUTINE
    remedy = "Build the case and run its hydrology simulation, then start the calibration."
    if not cas.is_file():
        raise _error(f"the case is not built ({cas.name} is missing)", str(cas), remedy)
    text = routine.read_text(errors="replace") if routine.is_file() else ""
    if cfg.hydrology.infiltration != "none" and KS_FACTOR not in text:
        raise _error("the case was built by an older aXqua, whose runoff routine has no calibration values", str(routine), remedy)


#: The generated routine, in the user Fortran folder of the model.
ROUTINE = "runoff_greenampt.f"


def prepare(cfg, *, sediment: bool = False) -> tuple[object, Targets, list[CalibrationParameter], Path]:
    """Everything a calibration of the case needs before its first run: the case it runs, its targets and parameters, and the points file. Raises a :class:`~axqua.core.errors.ConfigError` where the case or its data do not allow one."""
    from axqua.solvers.telemac import steering
    from axqua.solvers.telemac.hydrology import rain_series

    check_build(cfg)
    if sediment:
        check_sediment(cfg)
    source = cfg.model_path(cfg.hydrology_cas_file)
    values = steering.read_cas_values(source, "TIME STEP", "DURATION")
    dt, duration = float(values["TIME STEP"]), float(values["DURATION"])
    step = dt * max(1, round(60.0 / dt))
    goal = targets(cfg, duration=duration, origin=rain_series(cfg).origin, step=step, sediment=sediment)
    found = parameters(cfg, goal.quantity)
    check_sufficiency(found, goal)
    if sediment:
        check_keywords(cfg, found)
    c = case_of(cfg, goal.quantity)
    folder = Path(c.calibration_dir)
    folder.mkdir(parents=True, exist_ok=True)
    write_runs(c, goal.interval)
    csv = folder / POINTS
    goal.table.to_csv(csv, index=False)
    return c, goal, found, csv


def run(cfg, *, sediment: bool = False, prepare_only: bool = False, resume: bool = False, extend: bool = False, env: str | None = None) -> int:
    """Calibrate the runoff of the case, or with *sediment* its suspended sediment; returns the exit code of the driver."""
    from axqua import bayescal
    from axqua.calibration import emit_hbc_config

    bayescal.restore_as_built(cfg)
    c, goal, found, csv = prepare(cfg, sediment=sediment)
    folder = Path(c.calibration_dir)
    for note in goal.notes:
        log.warning("%s", note)
    what = {DISCHARGE: "times of the hydrographs", VOLUME: "runoff volume(s)", SEDIMENT: "sediment yield(s)"}[goal.quantity]
    print(f"calibration target: {goal.quantity}, {len(goal.table)} {what} at {', '.join(goal.table['line'].unique())} -> {csv}")
    for p in found:
        print(f"  {p.name}: {p.min:g} to {p.max:g}" + (f" ({p.comment})" if p.comment else ""))

    def emit(complete: bool, only_bal: bool, budget=None) -> Path:
        # the error of a reading is complete in the points file (reading_error)
        return emit_hbc_config(c, csv, complete_bal_mode=complete, only_bal_mode=only_bal, parameters=found, budget=budget,
                               measurement_share=0.0, point_time_column=TIME if goal.interval else None)

    from axqua.hydrology import storms

    if not (resume or extend) and not sediment:
        storms.record_base(cfg, folder)
    driver = bayescal.stage_driver(folder, "bal_telemac.py")
    runs = bayescal.record_run_budget(c, folder, found)
    code = bayescal._launch_in_passes(
        c, mode=bayescal.structural_error_mode(c), resume=resume, prepare_only=prepare_only, emit=emit, driver=driver,
        restarts={"calibration": folder / bayescal.RESTART_OUTPUTS}, csvs={"calibration": csv}, folder=folder, env=env,
        note=f"HydroBayesCal calibration of the {'sediment' if sediment else 'runoff'}", extend=extend, runs=runs[:2])
    if code == 0 and not prepare_only:
        bayescal.report(c, folder)
        try:
            _, said = storms.calibrated_settings(cfg, Path(cfg.calibration_dir) / "report")
            for text in said:
                log.info("calibrated: %s", text)
        except Exception as exc:                  # noqa: BLE001 - the calibration is done
            log.warning("the tables with the calibrated values could not be written: %s", exc)
    return code


# --------------------------------------------------------------------------- #
# the report
# --------------------------------------------------------------------------- #


def runs_at_points(folder: Path) -> tuple[pd.DataFrame, str, np.ndarray] | None:
    """The points file of the calibration in *folder*, its quantity, and the simulated values with one row per saved run, or None before the first run."""
    import json

    from axqua import bayescal

    folder = Path(folder)
    points = pd.read_csv(folder / POINTS)
    quantity = next(q for q in (DISCHARGE, VOLUME, SEDIMENT) if f"{q}_DATA" in points)
    data = folder / bayescal.RESTART_OUTPUTS.parts[0] / "calibration-data"
    found = max(((path, path.stat().st_mtime) for sub in data.glob("*") if sub.is_dir()
                 and (path := bayescal.saved_outputs(sub)) is not None), key=lambda pm: pm[1], default=None)
    if found is None:
        return None
    outputs = bayescal.per_point_outputs(json.loads(found[0].read_text()), points)
    return points, quantity, bayescal._run_values(points, outputs, quantity)


def best_run(points: pd.DataFrame, quantity: str, values: np.ndarray) -> int | None:
    """The row of *values* that fits the measurements best, weighted by their errors. A run without a value at every point has failed and is never the best one; None where every run has."""
    misfit = np.sum(((values - points[f"{quantity}_DATA"].to_numpy()) / points[f"{quantity}_ERROR"].to_numpy()) ** 2, axis=1)
    misfit = np.where(np.isfinite(misfit), misfit, np.inf)
    return int(np.argmin(misfit)) if np.isfinite(misfit).any() else None


def plot_runoff(folder: Path, path: Path) -> Path | None:
    """The measured runoff of every station with its error, the range of all runs of the calibration and the run that fits best."""
    from axqua.calibration_report import COLORS, FIXED, GRID, INK, INK2, SURFACE, _style

    found = runs_at_points(folder)
    if found is None:
        return None
    points, quantity, values = found
    best = best_run(points, quantity, values)
    if best is None:
        return None
    complete = values[np.isfinite(values).all(axis=1)]
    plt = _style()
    groups = list(points.groupby("line", sort=False)) if quantity == DISCHARGE else [("", points)]
    fig, axes = plt.subplots(len(groups), 1, figsize=(9.0, 3.4 * len(groups) + 0.8), facecolor=SURFACE, squeeze=False)
    for ax, (line, rows) in zip(axes[:, 0], groups):
        at = rows.index.to_numpy()
        measured, error = rows[f"{quantity}_DATA"].to_numpy(), rows[f"{quantity}_ERROR"].to_numpy()
        small = quantity == DISCHARGE and measured.max() < 1.0
        scale = 1000.0 if small else 1.0
        low, high = scale * complete[:, at].min(axis=0), scale * complete[:, at].max(axis=0)
        ax.set_facecolor(SURFACE)
        if quantity == DISCHARGE:
            hours = float(rows[TIME].max()) >= 7200.0
            where = rows[TIME].to_numpy() / (3600.0 if hours else 60.0)
            ax.fill_between(where, low, high, color=FIXED, lw=0, label=f"range of the {len(complete)} runs")
            ax.plot(where, scale * values[best, at], color=COLORS[0], lw=2, label=f"best run (run {best + 1})")
            ax.set_xlabel(f"time from the start of the rain series ({'h' if hours else 'min'})")
            ax.margins(x=0.02)
            ax.set_ylabel("discharge (L/s)" if small else "discharge (m³/s)")
            ax.set_title(str(line), loc="left", fontsize=13, fontweight="bold")
        else:
            where = np.arange(len(rows), dtype=float)
            ax.vlines(where, low, high, color=FIXED, lw=14, label=f"range of the {len(complete)} runs")
            ax.plot(where, values[best, at], "_", color=COLORS[0], ms=22, mew=3, label=f"best run (run {best + 1})")
            ax.set_xticks(where, [str(name) for name in rows["line"]])
            ax.set_xlim(-0.6, len(rows) - 0.4)
            ax.set_ylabel("runoff volume (m³)" if quantity == VOLUME else "sediment yield (kg)")
        ax.errorbar(where, scale * measured, yerr=scale * error, fmt="o", ms=4.5, color=INK, ecolor=INK2, elinewidth=1, label="measured, with its error")
        ax.set_ylim(bottom=min(0.0, float(low.min())) - 0.02 * float(max(high.max(), scale * measured.max())))
        ax.grid(axis="y", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="upper center", ncol=3, frameon=False)
    fig.tight_layout(rect=(0, 0, 1, 1.0 - 0.45 / fig.get_size_inches()[1]))
    fig.savefig(path, dpi=150, facecolor=SURFACE)
    plt.close(fig)
    return Path(path)
