"""Validation: the calibrated model against measurements of another flow situation.

A calibration finds the parameters with which the model reproduces one set of
measurements. Whether those parameters describe the reach, or only that one day, shows
when the model is run for **another situation** - another discharge, measured in
another survey - and compared with what was measured then. That is what this module
does, and it is the only kind of validation aXqua offers: the measurements of one
survey are taken within hours in one flow field, so holding some of them back
(leave-one-out, k-fold, a random share) tests how well the model interpolates within
that flow field and says nothing about another discharge.

The validation run is **the calibrated model with other boundary values**. Its steering
file is derived from the built steady case and differs in exactly these lines: the
prescribed discharges and water levels of the situation, the names of its own result
and friction files, and the calibrated values. Mesh, bed and numerical settings are
untouched, so a difference between model and measurement cannot come from a model
that was built differently. It starts the way the calibration runs started: from the
dry or pre-wetted start of the built case, or, with ``calibration.hotstart``, from the
steady result for 1.2 residence times at the discharge of the situation
(:func:`axqua.bayescal.situation_start`), or from ``calibration.control_file`` where
the calibration at the discharge of the case ran that file (:func:`calibration_start`).

The calibrated values are the **per-parameter posterior maxima** of the newest
calibration (:func:`calibrated_parameters`): the peak of each parameter's own posterior,
the tallest bar of the histogram of its posterior samples (:func:`marginal_peak`, the
histogram the calibration report draws). They are written
into copies of the files HydroBayesCal changed during the calibration, by the same
rules: ``zone<N>`` is the coefficient of friction zone N in the friction table,
``f.<NAME>`` a constant in the user Fortran file, and any other name a keyword of the
steering file.

The model is read at the measurement points on the **geometry file** of the model
(see :mod:`axqua.postproc.selafin_vtk` for why not on the result), with the mesh's
own triangles. A point outside the mesh has no model value; it is counted and left out
of the statistics.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

log = logging.getLogger("axqua")

__all__ = ["CalibratedSet", "ValidationReport", "ValidationSetup", "boundaries_of",
           "build", "calibrated_from", "calibrated_parameters", "compare", "evaluate",
           "held_zones", "inside_model", "iteration_entry", "last_iteration", "marginal_peak",
           "peak_bins", "situation_named", "slug", "statistics",
           "with_parameters"]

RESULTS = "auto-saved-results-HydroBayesCal"
FOLDER = "validation"

#: Units of the quantities a hydraulic validation compares, for the figure.
UNITS = {"SCALAR VELOCITY": "m/s", "WATER DEPTH": "m", "FREE SURFACE": "m", "U_MAG": "m/s",
         "VELOCITY U": "m/s", "VELOCITY V": "m/s"}


def slug(name: str) -> str:
    """A name that can be part of a file name."""
    return re.sub(r"[^A-Za-z0-9]+", "-", str(name)).strip("-").lower() or "validation"


def situation_named(cfg, name: str | None = None):
    """The validation situation called *name*; the only one when no name is given."""
    from axqua.core.errors import ConfigError

    situations = list(cfg.calibration.validation)
    if not situations:
        raise ConfigError(
            "the case names no validation data", subject="calibration.validation",
            remedy="Enter a point layer with measurements of another flow situation "
                   "and the discharge of that situation.")
    if name:
        for situation in situations:
            if situation.name == name or slug(situation.name) == slug(name):
                return situation
        raise ConfigError(
            f"the case has no validation situation {name!r}",
            subject="calibration.validation",
            remedy="It has: " + ", ".join(s.name for s in situations))
    if len(situations) > 1:
        raise ConfigError(
            "the case has several validation situations; name one",
            subject="calibration.validation",
            remedy="They are: " + ", ".join(s.name for s in situations))
    return situations[0]


# ------------------------------------------------------------------ calibrated values


@dataclass
class CalibratedSet:
    """The parameter values a calibration ended with."""

    names: list[str]
    values: list[float]
    source: Path
    estimate: str = "per-parameter posterior maximum"
    #: Roughness zones held at their nominal ks because the case no longer calibrates
    #: them (:func:`held_zones`), with that ks.
    held: dict[str, float] = field(default_factory=dict)

    def as_dict(self) -> dict[str, float]:
        return {name: float(value) for name, value in zip(self.names, self.values)}


#: Average number of posterior samples per histogram bar when the peak is read, and the
#: fewest bars, as HydroBayesCal's ``marginal_bin_count`` sets them (since 1.13.0).
SAMPLES_PER_BIN = 25
MIN_BINS = 8


def last_iteration(data: dict) -> int | None:
    """Index of the last iteration a HydroBayesCal result holds, or None.

    HydroBayesCal sets aside one entry per iteration when the calibration starts and fills
    them in as it goes. The entries of the iterations still to come stay ``None`` (0 in its
    arrays), so the last entry is empty while the calibration runs, and stays empty for a
    calibration that stopped before its last iteration.
    """
    for key in ("posterior", "marginal_optima", "joint_optimum"):
        values = data.get(key)
        if values is None:
            continue
        filled = [i for i, value in enumerate(values)
                  if value is not None and np.size(value)]
        if filled:
            return filled[-1]
    return None


def iteration_entry(data: dict, key: str, index: int | None):
    """The entry of *key* for iteration *index* of a HydroBayesCal result, or None."""
    values = data.get(key)
    if values is None or index is None or index >= len(values):
        return None
    return values[index]


def peak_bins(column) -> int:
    """Number of bars of the histogram from which the peak of one posterior is read.

    HydroBayesCal's rule: the Freedman-Diaconis width over the range the samples occupy,
    at least the Sturges number, and at most as many bars as hold 25 samples each on
    average, but never fewer than 8. With fewer samples per bar, a bar that is one or two
    samples taller than its neighbors is noise. A row that occurs several times (a
    resampled posterior) counts as one sample with a weight (Kish's effective size).
    """
    column = np.asarray(column, dtype=float)
    repeats = np.unique(column, return_counts=True)[1].astype(float)
    n = max(int(round(repeats.sum() ** 2 / np.sum(repeats ** 2))), 1) if repeats.size else 1
    count = int(np.ceil(np.log2(max(n, 2)) + 1))
    span = float(np.ptp(column)) if column.size else 0.0
    iqr = float(np.subtract(*np.percentile(column, [75, 25]))) if column.size else 0.0
    if iqr > 0 and span > 0:
        count = max(count, int(np.ceil(span / (2.0 * iqr / n ** (1.0 / 3.0)))))
    return int(np.clip(count, MIN_BINS, max(MIN_BINS, n // SAMPLES_PER_BIN)))


def marginal_peak(column):
    """Peak of the posterior of one parameter, and the histogram it is read from.

    The peak is the tallest bar of the histogram of the posterior samples over the range
    they occupy (:func:`peak_bins` bars), refined to the mean of the samples in that bar.
    Tied bars that touch are one flat top and are read together; of tied bars that do
    not touch, the one nearest the posterior median counts. The calibration report draws
    this histogram, so the calibrated value always lies in its tallest bar.

    HydroBayesCal reports the median of this peak over 200 bootstrap resamples instead.
    Where the posterior samples form two groups, the resampled peaks jump between them,
    and their median can fall between the groups, outside the tallest bar of any
    histogram: zone 5 of the inn-KB15 trial after 48 runs gave 12.3 cm, with the tallest
    bar at 6.7 to 9.6 cm.

    Returns ``(peak, counts, edges)``. For fewer than five samples, or samples that are
    all equal, the peak is NaN and counts and edges are None.
    """
    column = np.asarray(column, dtype=float).ravel()
    column = column[np.isfinite(column)]
    if column.size < 5 or np.ptp(column) <= 0:
        return float("nan"), None, None
    counts, edges = np.histogram(column, bins=peak_bins(column),
                                 range=(float(column.min()), float(column.max())))
    top = np.flatnonzero(counts == counts.max())
    groups = np.split(top, np.flatnonzero(np.diff(top) > 1) + 1)
    median = float(np.median(column))
    group = min(groups, key=lambda g: abs(0.5 * (edges[g[0]] + edges[g[-1] + 1]) - median))
    low, high = edges[group[0]], edges[group[-1] + 1]
    inside = column[(column >= low) & (column <= high)]
    peak = float(inside.mean()) if inside.size else float(0.5 * (low + high))
    return peak, counts, edges


def calibrated_parameters(cfg, roots=None) -> CalibratedSet:
    """The per-parameter posterior maxima of the newest calibration of this case.

    The peak of each parameter's own posterior: the tallest bar of the histogram of its
    posterior samples in the last iteration the calibration finished
    (:func:`marginal_peak`, the histogram the calibration report draws). That is the
    user's decision of 2026-11-11, since a roughness zone is read and reported per zone.
    HydroBayesCal saves one dictionary per combination of calibration targets; the
    newest is read (see :func:`calibrated_from`).
    *roots* replaces the folders searched (the OpenFOAM calibration writes into ``calibration-validation/openfoam``).
    """
    import pickle

    from axqua.core.errors import ConfigError

    # the single-flow calibration writes into the calibration folder, a calibration at
    # several discharges into its multiflow folder; the newer result counts
    from axqua.bayescal import MULTIFLOW

    if roots is None:
        roots = (Path(cfg.calibration_dir), Path(cfg.calibration_dir) / MULTIFLOW)
    found = sorted((path for root in roots
                    for path in (root / RESULTS / "calibration-data").glob(
                        "*/BAL_dictionary.pkl")), key=lambda p: p.stat().st_mtime)
    if not found:
        raise ConfigError(
            f"no finished calibration in {Path(cfg.calibration_dir)}",
            subject="calibration",
            remedy="Run the calibration first; the validation uses its result.")
    source = found[-1]
    with open(source, "rb") as handle:
        data = pickle.load(handle)          # nosec B301 - written by the calibration
    found = calibrated_from(data, source)
    held = held_zones(cfg, found.names)
    if held:
        found.values = [held.get(name, value) for name, value in zip(found.names, found.values)]
        found.held = held
        for name, ks in held.items():
            log.info("%s is held at its nominal ks of %.4g m: the roughness table no "
                     "longer calibrates it", name, ks)
    return found


def held_zones(cfg, names) -> dict[str, float]:
    """Roughness zones among *names* that the case no longer calibrates, with their nominal ks.

    A zone that the roughness table flags ``calibration = False`` after the calibration
    has run (the user's decision for a zone that the measurements do not identify, zone 1
    of the inn-KB15 trial on 2026-11-20) keeps its nominal ks: the ``ks`` column of the
    table, else the middle of its range. The value has to be written explicitly, because
    HydroBayesCal rewrites the friction table of the built case for every run, so that
    table holds the value of the last run, not the nominal one.
    """
    if cfg.geodata.roughness_table is None:
        return {}
    from axqua.core.geodata import read_roughness_zones

    zones = read_roughness_zones(cfg.geodata.roughness_table)
    held = {}
    for name in names:
        match = re.fullmatch(r"zone(\d+)", str(name).strip(), flags=re.IGNORECASE)
        zone = zones.get(int(match.group(1))) if match else None
        if zone is None:
            continue
        degenerate = (zone.ks_min is not None and zone.ks_max is not None
                      and zone.ks_max <= zone.ks_min)
        if zone.calibrate is False or degenerate:
            held[str(name)] = float(zone.ks)
    return held


def calibrated_from(data: dict, source: Path) -> CalibratedSet:
    """The calibrated set of the HydroBayesCal result *data*, read from *source*.

    The per-parameter peaks of the posterior of the last finished iteration
    (:func:`marginal_peak`). Where a peak cannot be read (fewer than five samples), the
    peaks HydroBayesCal stored count, then its joint posterior maximum, then the mean of
    the posterior sample; :attr:`CalibratedSet.estimate` says which.
    """
    from axqua.core.errors import ConfigError

    names = [str(name) for name in data.get("calibration_parameters") or []]
    index = last_iteration(data)
    posterior = iteration_entry(data, "posterior", index)
    sample = (np.atleast_2d(np.asarray(posterior, dtype=float))
              if posterior is not None and np.size(posterior) else None)
    values, estimate = None, None
    if sample is not None and names and sample.shape[1] == len(names):
        peaks = np.array([marginal_peak(sample[:, k])[0] for k in range(len(names))])
        if np.isfinite(peaks).all():
            values, estimate = peaks, "per-parameter posterior maximum"
    if values is None:
        for key, label in (("marginal_optima", "per-parameter posterior maximum"),
                           ("joint_optimum", "joint posterior maximum")):
            stored = iteration_entry(data, key, index)
            if stored is not None:
                candidate = np.asarray(stored, dtype=float).ravel()
                if candidate.size == len(names) and np.isfinite(candidate).all():
                    values, estimate = candidate, label
                    break
    # HydroBayesCal writes NaN as the joint maximum when too few prior samples survive
    # the likelihood to estimate a density (one, on the example of 2026-10-15, whose
    # model was 37 % too slow at every point). A NaN would be written into the
    # friction table of the validation run and wreck it, so the mean of the
    # posterior sample stands in, and the estimate says how many samples it rests on.
    if values is None or values.size != len(names) or not np.isfinite(values).all():
        if sample is None:
            raise ConfigError(f"{source} holds no posterior", subject="calibration",
                              remedy="Run the calibration again.")
        values = sample.mean(axis=0).ravel()
        estimate = ("posterior mean" if len(sample) > 1 else
                    "the only posterior sample (no joint maximum could be estimated)")
    if not np.isfinite(values).all():
        raise ConfigError(f"{source} holds no finite calibrated values",
                          subject="calibration", remedy="Run the calibration again.")
    if values.size != len(names) or not names:
        raise ConfigError(f"{source} does not name its parameters",
                          subject="calibration")
    return CalibratedSet(names=names, values=[float(v) for v in values], source=source,
                         estimate=estimate)


# --------------------------------------------------------------------- the situation


def boundaries_of(cfg) -> list[dict[str, Any]]:
    """The liquid boundaries of the built case, as a person needs them to state the
    discharges of another situation: number, inflow or outflow, calibrated discharge."""
    from axqua.solvers.telemac import boundary

    meta = cfg.model_path(cfg.liquid_boundaries_json)
    if not meta.is_file():
        return []
    return [{"index": lb.index, "kind": lb.kind, "discharge": lb.discharge,
             "n_nodes": lb.n_nodes}
            for lb in sorted(boundary.load_liquid_boundaries(meta), key=lambda b: b.index)]


def _liquids_for(cfg, situation, role: str = "validation") -> tuple[list, float]:
    """The liquid boundaries with the discharges of *situation* (of the *role* validation or calibration), and their total."""
    from axqua.core.errors import ConfigError
    from axqua.solvers.telemac import boundary

    meta = cfg.model_path(cfg.liquid_boundaries_json)
    if not meta.is_file():
        raise ConfigError(f"{meta.name} is missing in {cfg.model_dir}",
                          subject="preprocessing",
                          remedy="Build the case first (tab Preprocessing).")
    liquids = boundary.load_liquid_boundaries(meta)
    inflows = [lb for lb in liquids if lb.kind == "inflow"]
    subject = "calibration.validation" if role == "validation" else "calibration.situations"
    if situation.inflows:
        known = {lb.index for lb in inflows}
        wrong = sorted(set(situation.inflows) - known)
        missing = sorted(known - set(situation.inflows))
        if wrong or missing:
            raise ConfigError(
                f"the discharges of the {role} situation do not match the inflows "
                "of the model, which are the liquid boundaries "
                + ", ".join(str(i) for i in sorted(known))
                + (f"; not an inflow: {wrong}" if wrong else "")
                + (f"; without a discharge: {missing}" if missing else ""),
                subject=f"{subject}.inflows")
        for lb in inflows:
            lb.discharge = float(situation.inflows[lb.index])
        return liquids, float(sum(situation.inflows.values()))
    if situation.prescribed_flowrate is None:
        raise ConfigError(
            f"the {role} situation {situation.name!r} names no discharge",
            subject=f"{subject}.prescribed_flowrate",
            remedy=f"Enter the discharge at which the {role} data were measured.")
    total = float(situation.prescribed_flowrate)
    if inflows and all(lb.discharge is not None for lb in inflows):
        before = sum(float(lb.discharge) for lb in inflows)
        for lb in inflows:                      # the same split, at another total
            lb.discharge = float(lb.discharge) * total / before if before else None
    return liquids, total


# --------------------------------------------------------------------- applying values


def _friction_rows(text: str, zones: dict[str, float]) -> tuple[str, list[str]]:
    """The friction table with the coefficients of *zones* replaced."""
    wanted = {str(name)[4:].strip(): value for name, value in zones.items()}
    done: list[str] = []
    lines = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 3 and not line.lstrip().startswith("*") and parts[0] in wanted:
            parts[2] = f"{wanted[parts[0]]:.6g}"
            done.append(parts[0])
            line = "\t".join(parts)
        lines.append(line)
    return "\n".join(lines) + "\n", done


def _keyword(text: str, key: str) -> str | None:
    found = re.search(rf"^{re.escape(key)}\s*:\s*(.*)$", text, flags=re.M)
    return found.group(1).strip().strip("'\"") if found else None


def calibration_start(cfg, situation, name: str, results: str) -> str:
    """The steering text the validation run starts from: the one the calibration runs started from.

    A calibration at several discharges (``calibration.situations``) starts each run as
    :func:`axqua.bayescal.situation_start` does. The calibration at the discharge of the
    case runs ``calibration.control_file`` when the case names one, and then ignores
    ``calibration.hotstart``; the validation does the same (review of 2026-11-16: it
    used the hotstart while the calibration had run the control file).
    """
    from axqua import bayescal

    control = cfg.calibration.control_file
    if control and not bayescal.calibration_situations(cfg):
        path = cfg.model_path(control)
        if not path.is_file():
            from axqua.core.errors import ConfigError

            raise ConfigError(f"calibration.control_file {control} is missing in "
                              f"{cfg.model_dir}", subject="calibration.control_file",
                              remedy="Name the steering file the calibration ran.")
        text = path.read_text(encoding="utf-8")
        if situation.duration:
            text = bayescal._patch_cas(text, "DURATION", f"{float(situation.duration)}")
        return text
    return bayescal.situation_start(cfg, situation, name, results)


def run_duration(setup) -> float | None:
    """The simulated time [s] of a validation run, from its steering file."""
    value = _keyword(setup.cas.read_text(encoding="utf-8"), "DURATION")
    try:
        return float(value) if value else None
    except ValueError:
        return None


@dataclass
class ValidationSetup:
    """The files of one validation run."""

    name: str
    cas: Path
    results: Path
    parameters: dict[str, float]
    flowrate: float
    flowrates: str
    elevations: str
    friction: Path | None = None
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "cas": str(self.cas), "results": str(self.results),
                "parameters": dict(self.parameters), "flowrate": self.flowrate,
                "prescribed_flowrates": self.flowrates,
                "prescribed_elevations": self.elevations,
                "friction": str(self.friction) if self.friction else "",
                "notes": list(self.notes)}


def with_boundaries_of(cfg, situation, text: str, folder: Path,
                       role: str = "validation") -> tuple[str, float, list[str], str, str]:
    """*text* of a steering file with the boundary values of *situation*.

    ``PRESCRIBED FLOWRATES`` per inflow (a total keeps the split of the case, ``inflows``
    gives each boundary its own) and ``PRESCRIBED ELEVATIONS`` at the outflow: the
    situation's level where the case prescribes one, else the level of the case's
    rating for the discharge of the situation, synthesized into *folder* by the case's
    own ``rating_method`` when the case has no measured curve. Shared by the
    validation and by a calibration at several discharges. Returns the text, the
    total discharge, notes for the report and the two keyword values.
    """
    from axqua.core.boundaries import outlet_level
    from axqua.core.errors import ConfigError
    from axqua.hydraulics import resolve_outflow_wse
    from axqua.solvers.telemac import steering

    tag = slug(situation.name)
    notes: list[str] = []
    liquids, total = _liquids_for(cfg, situation, role)
    there = copy.deepcopy(cfg)
    there.boundaries.prescribed_flowrate = total
    taken = steering.outlet_shares(there, liquids, total)
    if taken and all(lb.index in taken for lb in liquids if lb.kind == "outflow"):
        # nothing holds the level, so the outlets have to release what flows in
        for lb in liquids:
            if lb.discharge is not None and lb.index in taken:
                lb.discharge *= total / sum(taken.values())
        notes.append(f"The outlets release the inflow of the {role} situation, in the proportions of the case.")
    elif taken:
        notes.append(f"The outlets with a given discharge keep that of the case in the {role} situation ({', '.join(f'{q:g} m3/s' for q in taken.values())}).")
    condition = cfg.outflow_condition
    level = outlet_level(condition)
    if situation.prescribed_elevation is not None:
        there.boundaries.prescribed_elevation = float(situation.prescribed_elevation)
        if level != "fixed":
            notes.append(f"The outflow water level of the {role} situation is not "
                         f"used: the case computes it ({condition}).")
    elif level == "fixed":
        raise ConfigError(
            f"the case prescribes the water level at the outflow, and the {role} "
            f"situation {situation.name!r} names none",
            subject=f"calibration.{'validation' if role == 'validation' else 'situations'}"
                    ".prescribed_elevation",
            remedy=f"Enter the outflow water level at which the {role} data were "
                   "measured. The level of the case belongs to its discharge.")
    given = cfg.boundaries.stage_discharge
    if level == "rating" and (given is None or not Path(given).exists()):
        # The case has no measured rating curve: its outflow level was derived from
        # the channel geometry for the case's discharge. The level of this
        # situation is derived the same way, for its own discharge.
        from axqua.workflow import synthesize_rating_if_missing

        own = Path(folder) / f"rating-{tag}.csv"
        own.parent.mkdir(parents=True, exist_ok=True)
        own.unlink(missing_ok=True)
        there.boundaries.stage_discharge = own
        synthesize_rating_if_missing(there, total)
    stage = None if level is None else float(resolve_outflow_wse(there, total))
    flow, elev, _profiles = steering._prescribed_arrays(there, liquids, total, stage)
    from axqua import bayescal

    text = bayescal._patch_cas(text, "PRESCRIBED FLOWRATES", flow)
    text = bayescal._patch_cas(text, "PRESCRIBED ELEVATIONS", elev)
    return text, float(total), notes, flow, elev


def with_parameters(cfg, text: str, parameters: dict[str, float], suffix: str) -> tuple[str, Path | None, list[str]]:
    """*text* of a steering file with the calibrated *parameters*, which are written into copies of the files that HydroBayesCal changed; *suffix* names the copies. Returns the text, the friction table and notes for the report."""
    from axqua import bayescal
    from axqua.core.errors import ConfigError
    from axqua.solvers.telemac import outflow_offset as offset

    model, notes = Path(cfg.model_dir), []
    zones = {name: value for name, value in parameters.items()
             if name.lower().startswith("zone")}
    constants = {name[2:].strip(): value for name, value in parameters.items()
                 if name.lower().startswith("f.")}
    unsupported = [name for name in parameters if name.lower().startswith("gaia")]
    if unsupported:
        raise ConfigError(
            "a run with the calibrated values cannot yet set those of the sediment "
            "transport: " + ", ".join(unsupported), subject="calibration.parameters")
    keywords = {name: value for name, value in parameters.items()
                if name not in zones and not name.lower().startswith("f.")}

    friction_path = None
    if zones:
        table = _keyword(text, "FRICTION DATA FILE")
        if not table or not (model / table).is_file():
            raise ConfigError("the steering file names no friction table, but the "
                              "calibration ended with values for friction zones",
                              subject="friction")
        new_table, done = _friction_rows((model / table).read_text(encoding="utf-8"),
                                         zones)
        missing = sorted(set(name[4:].strip() for name in zones) - set(done))
        if missing:
            raise ConfigError("the friction table has no zone " + ", ".join(missing),
                              subject="friction")
        friction_path = model / f"{Path(table).stem}-{suffix}.tbl"
        friction_path.write_text(new_table, encoding="utf-8")
        text = bayescal._patch_cas(text, "FRICTION DATA FILE", friction_path.name)
    level = [name for name in offset.VARIABLES if name in constants]
    if level:
        # the calibrated outflow level: the routine that sets it, in the folder the
        # calibration compiled it from (a case without user Fortran gets the folder),
        # and a run long enough for the level to rise and the reach to settle. The
        # routine of the slope solves the rating at the discharge of the situation.
        which = "slope" if level[0] == offset.SLOPE_VARIABLE else "offset"
        offset.check_folder(cfg, which=which)
        text = offset.with_fortran_folder(cfg, text, which)
        folder = _keyword(text, "FORTRAN FILE")
        routine = model / folder / offset.FILE
        if not routine.is_file() or not re.search(
                rf"^\s*{level[0]}\s*=", routine.read_text(encoding="utf-8"), flags=re.M):
            offset.write_for(cfg, model / folder, which)
        text, short = offset.with_duration(text)
        if short is not None:
            notes.append(f"DURATION {short:g} s ended before the outflow level had risen "
                         f"over {offset.RAMP:g} s and the reach had settled; the run "
                         f"lasts {offset.MIN_DURATION:g} s")
    if constants:
        folder = _keyword(text, "FORTRAN FILE")
        if not folder or not (model / folder).is_dir():
            raise ConfigError("the steering file names no Fortran folder, but the "
                              "calibration ended with values for constants in it",
                              subject="calibration.parameters")
        copied = model / f"{folder}-{suffix}"
        shutil.rmtree(copied, ignore_errors=True)
        shutil.copytree(model / folder, copied)
        for name, value in constants.items():
            hit = False
            for source in sorted(copied.glob("*.[fF]*")):
                code = source.read_text(encoding="utf-8", errors="replace")
                new, count = re.subn(rf"^(\s*){re.escape(name)}\s*=.*$",
                                     rf"\g<1>{name} = {value:.8g}", code, flags=re.M)
                if count:
                    source.write_text(new, encoding="utf-8")
                    hit = True
            if not hit:
                raise ConfigError(f"no line '{name} = ...' in {folder}",
                                  subject="calibration.parameters")
        text = bayescal._patch_cas(text, "FORTRAN FILE", f"'{copied.name}'")
    for name, value in keywords.items():
        text = bayescal._set_cas(text, name, f"{value:.8g}")
    return text, friction_path, notes


def build(cfg, situation, parameters: dict[str, float], *, stem: str = "validation",
          role: str = "validation") -> ValidationSetup:
    """Write the steering file of the validation run into the model folder.

    *stem* names its files (``<stem>-<situation>.cas`` and the results), *role* is ``validation`` or ``calibration`` for the messages about the situation. The OpenFOAM calibration takes its water surfaces from such runs of its calibration situations (``stem="openfoam-seed"``, :mod:`axqua.openfoam_situations`).
    """
    from axqua import bayescal
    from axqua.core.errors import ConfigError

    bayescal.restore_as_built(cfg)              # a killed calibration restores nothing
    base = cfg.model_path(cfg.cas_file)
    if not base.is_file():
        raise ConfigError(f"{base.name} is missing in {cfg.model_dir}",
                          subject="preprocessing",
                          remedy="Build the case first (tab Preprocessing).")
    tag = slug(situation.name)
    model = Path(cfg.model_dir)
    results = f"{Path(cfg.results_slf).stem}-{stem}-{tag}.slf"
    text = calibration_start(cfg, situation, f"{stem}-{tag}.cas", results)
    notes: list[str] = []

    # ---- the boundary values of the situation --------------------------------------
    text, total, notes, flow, elev = with_boundaries_of(
        cfg, situation, text, Path(cfg.calibration_dir) / FOLDER, role=role)
    text = bayescal._patch_cas(text, "TITLE", f"'{cfg.name} {stem} {tag}'")
    text = bayescal._patch_cas(text, "RESULTS FILE", results)
    # GAIA has a steering file and a result of its own, which would overwrite that of the case
    sediment = _keyword(text, "GAIA STEERING FILE")
    if sediment and (model / sediment).is_file():
        own = model / f"{Path(sediment).stem}-{stem}-{tag}.cas"
        own.write_text(bayescal._patch_cas((model / sediment).read_text(encoding="utf-8"), "RESULTS FILE", f"{cfg.morphodynamics.gaia_results_base}-{stem}-{tag}.slf"), encoding="utf-8")
        text = bayescal._patch_cas(text, "GAIA STEERING FILE", own.name)

    # ---- the calibrated values -----------------------------------------------------
    text, friction_path, more = with_parameters(cfg, text, parameters, f"{stem}-{tag}")
    notes += more

    cas = model / f"{stem}-{tag}.cas"
    cas.write_text(text, encoding="utf-8")
    log.info("%s %s: %s at %.4g m3/s (PRESCRIBED FLOWRATES %s; ELEVATIONS %s), "
             "calibrated values %s", stem, situation.name, cas.name, total, flow, elev,
             ", ".join(f"{k}={v:.4g}" for k, v in parameters.items()) or "none")
    return ValidationSetup(name=situation.name, cas=cas, results=model / results,
                           parameters=dict(parameters), flowrate=total, flowrates=flow,
                           elevations=elev, friction=friction_path, notes=notes)


# ------------------------------------------------------------------- measured values


def measurements(cfg, situation):
    """The measurements of *situation* as calibration points are written:
    ``id, x, y, z, <QUANTITY>_DATA, <QUANTITY>_ERROR``. Returns ``(path, table)``.

    Compiled by the same code as the calibration data, so that a velocity means the
    same in both, into files of their own in the calibration folder.
    """
    from axqua import bayescal
    from axqua.core.errors import ConfigError

    if not situation.sources:
        raise ConfigError(
            f"the validation situation {situation.name!r} names no measurements",
            subject="calibration.validation.sources",
            remedy="Enter the point layer with the validation data.")
    tag = slug(situation.name)
    there = copy.deepcopy(cfg)
    folder = Path(cfg.calibration_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    there.ground_truth.sources = list(situation.sources)
    there.ground_truth.targets = None
    there.ground_truth.measurements = folder / f"ground-truth-{tag}.xlsx"
    there.calibration_csv = f"{FOLDER}/measurements-{tag}.csv"
    # the errors of the validation stay those of the instrument: the positional term
    # is measured on the steady result of the calibration discharge
    return bayescal.build_velocity_csv(there, positional=False)


def inside_model(cfg, x, y) -> np.ndarray:
    """Whether each point lies on the mesh of the built model."""
    from matplotlib.tri import Triangulation

    from axqua.core.selafin import SelafinFile

    geometry = SelafinFile(cfg.model_path(cfg.geometry_slf))
    finder = Triangulation(geometry.x, geometry.y, geometry.ikle).get_trifinder()
    return np.asarray(finder(np.asarray(x, float), np.asarray(y, float))) >= 0


# ------------------------------------------------------------------------ comparison


@dataclass
class ValidationReport:
    """Model against measurement, point by point and in summary."""

    name: str
    table: Any                                   # pandas DataFrame, one row per point
    summary: dict[str, dict[str, float]]         # per quantity
    n_points: int = 0
    n_outside: int = 0
    time: float = 0.0
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "n_points": self.n_points,
                "n_outside": self.n_outside, "time": self.time,
                "summary": self.summary, "notes": list(self.notes)}


def statistics(measured, modelled, error=None) -> dict[str, float]:
    """The numbers a validation is judged by.

    ``bias`` is the mean of model minus measurement, so a negative bias is a model
    that is too slow or too shallow. ``within_error`` is the share of points at which
    the two differ by no more than the error of the measurement, and
    ``within_two_errors`` by no more than twice that; for a model without systematic
    deviation and a correctly stated error they are about 0.68 and 0.95.
    """
    measured = np.asarray(measured, dtype=float)
    modelled = np.asarray(modelled, dtype=float)
    keep = np.isfinite(measured) & np.isfinite(modelled)
    m, s = measured[keep], modelled[keep]
    if m.size == 0:
        return {"n": 0}
    diff = s - m
    mean = float(m.mean())
    out = {
        "n": int(m.size),
        "mean_measured": mean,
        "mean_modelled": float(s.mean()),
        "bias": float(diff.mean()),
        "relative_bias": float(diff.mean() / mean) if mean else float("nan"),
        "mae": float(np.abs(diff).mean()),
        "rmse": float(np.sqrt((diff ** 2).mean())),
        "correlation": float(np.corrcoef(m, s)[0, 1])
        if m.size > 2 and m.std() > 0 and s.std() > 0 else float("nan"),
    }
    if error is not None:
        sigma = np.asarray(error, dtype=float)[keep]
        usable = sigma > 0
        if usable.any():
            ratio = np.abs(diff[usable]) / sigma[usable]
            out["within_error"] = float((ratio <= 1.0).mean())
            out["within_two_errors"] = float((ratio <= 2.0).mean())
    return out


def compare(points, geometry: str | Path, result: str | Path, *, name: str = "validation",
            measurement_error: float = 0.10, wet_depth: float = 0.01
            ) -> ValidationReport:
    """Read the model at *points* and compare it with what was measured there.

    *points* is a table in the form of the calibration points. The error of a
    measurement is its own (``<QUANTITY>_ERROR``) combined with *measurement_error*
    times the measured value, which is how the calibration weighs a measurement; a
    quantity measured from a datum (a water level, a temperature) gets no share from
    HydroBayesCal 1.16.0 on, and none here (:func:`axqua.hbc.relative_share`).
    """
    import pandas as pd
    from matplotlib.tri import LinearTriInterpolator

    from axqua.core.selafin import SelafinFile
    from axqua.hbc import relative_share
    from axqua.model_column import safe_triangulation

    model = SelafinFile(geometry)
    values = SelafinFile(result)
    if values.npoin2 != model.npoin2:
        raise ValueError(f"{Path(result).name} has {values.npoin2} nodes and "
                         f"{Path(geometry).name} has {model.npoin2}; they are not the "
                         "same mesh")
    frame = values.frame(-1)
    tri = safe_triangulation(model.x, model.y, model.ikle, source=Path(geometry).name)
    x, y = points["x"].to_numpy(float), points["y"].to_numpy(float)
    inside = np.asarray(tri.get_trifinder()(x, y)) >= 0
    table = pd.DataFrame({"id": points["id"] if "id" in points else range(1, len(x) + 1),
                          "x": x, "y": y, "inside_model": inside})
    summary: dict[str, dict[str, float]] = {}
    notes: list[str] = []
    quantities = [column[:-5] for column in points.columns if column.endswith("_DATA")]
    depth = frame.get("WATER DEPTH")
    for quantity in quantities:
        if quantity not in frame:
            notes.append(f"The result has no {quantity}; it was not compared.")
            continue
        field_values = np.asarray(frame[quantity], dtype=float)[:model.npoin2]
        modelled = np.asarray(LinearTriInterpolator(tri, field_values)(x, y)
                              .filled(np.nan), dtype=float)
        measured = points[f"{quantity}_DATA"].to_numpy(float)
        own = points[f"{quantity}_ERROR"].to_numpy(float) \
            if f"{quantity}_ERROR" in points else np.zeros_like(measured)
        share = relative_share(quantity, measurement_error)
        error = np.sqrt(own ** 2 + (share * np.abs(measured)) ** 2)
        key = quantity.lower().replace(" ", "_")
        table[f"{key}_measured"] = measured
        table[f"{key}_error"] = error
        table[f"{key}_modelled"] = modelled
        table[f"{key}_difference"] = modelled - measured
        summary[quantity] = statistics(measured[inside], modelled[inside], error[inside])
    if depth is not None:
        wet = np.asarray(LinearTriInterpolator(
            tri, np.asarray(depth, dtype=float)[:model.npoin2])(x, y).filled(np.nan))
        table["dry_in_model"] = inside & (wet <= wet_depth)
        dry = int(table["dry_in_model"].sum())
        if dry:
            notes.append(f"{dry} of the {int(inside.sum())} points on the mesh are dry "
                         "in the model, although water was measured there.")
    outside = int((~inside).sum())
    if outside:
        notes.append(f"{outside} of {len(x)} points lie outside the model and are not "
                     "part of the statistics.")
    return ValidationReport(name=name, table=table, summary=summary, n_points=len(x),
                            n_outside=outside, time=float(values.times[-1]), notes=notes)


def evaluate(cfg, situation, setup: ValidationSetup | None = None, *,
             notes: tuple[str, ...] = ()) -> ValidationReport:
    """Compare the validation result of *situation* with its measurements and write
    the report: a table per point, a summary, and a figure of model against
    measurement. Everything goes into ``calibration-validation/validation/``. *notes*
    say what the run itself has to be read with, such as a run that had not settled;
    they are written with the numbers, because the plugin shows what the file says."""
    tag = slug(situation.name)
    result = setup.results if setup is not None else \
        Path(cfg.model_dir) / f"{Path(cfg.results_slf).stem}-validation-{tag}.slf"
    _path, points = measurements(cfg, situation)
    from axqua.bayescal import HBC_MEASUREMENT_SHARE

    # the share the calibration's configuration gave HydroBayesCal (emit_hbc_config),
    # not calibration.measurement_error, which stands in for a missing measured error
    report = compare(points, cfg.model_path(cfg.geometry_slf), result,
                     name=situation.name, measurement_error=HBC_MEASUREMENT_SHARE,
                     wet_depth=float(cfg.wet_depth))
    report.notes.extend(notes)
    folder = Path(cfg.calibration_dir) / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    report.table.to_csv(folder / f"validation-{tag}.csv", index=False)
    document = report.as_dict()
    if setup is not None:
        document["run"] = setup.as_dict()
    (folder / f"validation-{tag}.json").write_text(
        json.dumps(document, indent=2, default=str), encoding="utf-8")
    try:
        _figure(report, folder / f"validation-{tag}.png")
    except Exception as exc:                    # noqa: BLE001 - the numbers are written
        log.warning("the validation figure could not be drawn: %s", exc)
    for quantity, numbers in report.summary.items():
        if numbers.get("n"):
            log.info("validation %s, %s: n = %d, bias %+.3f (%+.0f %%), RMSE %.3f, "
                     "within the measurement error %.0f %%", situation.name, quantity,
                     numbers["n"], numbers["bias"], 100 * numbers["relative_bias"],
                     numbers["rmse"], 100 * numbers.get("within_error", float("nan")))
    return report


def _figure(report: ValidationReport, path: Path) -> None:
    """Model against measurement, one panel per quantity, with the line of equality."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    quantities = [q for q, numbers in report.summary.items() if numbers.get("n")]
    if not quantities:
        return
    fig, axes = plt.subplots(1, len(quantities), figsize=(5.2 * len(quantities), 4.8),
                             squeeze=False)
    inside = report.table["inside_model"].to_numpy(bool)
    for axis, quantity in zip(axes[0], quantities):
        key = quantity.lower().replace(" ", "_")
        measured = report.table[f"{key}_measured"].to_numpy(float)[inside]
        modelled = report.table[f"{key}_modelled"].to_numpy(float)[inside]
        error = report.table[f"{key}_error"].to_numpy(float)[inside]
        top = float(np.nanmax(np.concatenate([measured + error, modelled]))) * 1.05
        axis.errorbar(measured, modelled, xerr=error, fmt="o", ms=4, lw=0.8,
                      color="#1f4e79", ecolor="#9db7d1", capsize=2)
        axis.plot([0, top], [0, top], color="0.3", lw=1)
        numbers = report.summary[quantity]
        axis.set_xlim(0, top)
        axis.set_ylim(0, top)
        axis.set_aspect("equal")
        unit = UNITS.get(quantity, "")
        unit = f" ({unit})" if unit else ""
        axis.set_xlabel(f"measured {quantity.lower()}{unit}")
        axis.set_ylabel(f"modeled {quantity.lower()}{unit}")
        axis.set_title(f"n = {numbers['n']}, bias {numbers['bias']:+.2f} "
                       f"({100 * numbers['relative_bias']:+.0f} %), "
                       f"RMSE {numbers['rmse']:.2f}", fontsize=9)
        axis.grid(True, lw=0.3)
    fig.suptitle(f"Validation: {report.name}", fontsize=10)
    fig.tight_layout()
    fig.savefig(path, dpi=160)
    plt.close(fig)
