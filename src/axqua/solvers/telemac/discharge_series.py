"""Steady runs of the built model at several discharges, for the habitat over the discharge, the pools of a falling river and the routes of fish (:mod:`axqua.ecohydraulics`).

Each run continues from the result whose discharge is nearest (the steady run of the case, or one of the series) with the boundary values of its own discharge, by the rules of a validation run (:func:`axqua.validation.build`), and with the calibrated values where the case was calibrated. It is repeated from its own end until the reach neither fills nor drains. The runs are listed in ``discharge-series.json``; a run is used again while the mesh, the steering file and the calibrated values are the same.
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from axqua.core.errors import ConfigError, SolverError

log = logging.getLogger("axqua")

STEM = "flow"
#: The list of the runs, in the folder of the evaluation.
RECORD = "discharge-series.json"
FOLDER = "ecohydraulics"
#: A run is repeated from its own end at most this often in all.
MAX_PASSES = 4
#: With sediment transport every pass starts on the built bed and moves it again, so more passes do not bring the flow closer to a steady one.
MAX_PASSES_WITH_SEDIMENT = 2


@dataclass
class FlowRun:
    """One discharge of the series."""

    discharge: float
    result: str
    level: float | None = None
    #: The share of the inflow by which the reach still filled or drained at the end of the run (None: too short to tell).
    balance: float | None = None
    steady: bool = False
    #: Whether the case names the outflow level of this discharge.
    given: bool = False
    passes: int = 0
    started_from: float | None = None
    notes: list[str] = field(default_factory=list)


def record_path(cfg) -> Path:
    return Path(cfg.postprocessing_dir) / FOLDER / RECORD


def tag_of(discharge: float) -> str:
    """The discharge as part of a file name: ``2p5`` for 2.5 m3/s."""
    return f"{discharge:.6g}".replace(".", "p").replace("+", "")


def _parameters(cfg) -> dict[str, float]:
    """The calibrated values of the case; none where it was not calibrated."""
    from axqua.validation import calibrated_parameters

    try:
        return dict(calibrated_parameters(cfg).as_dict())
    except ConfigError:
        return {}


def signature(cfg, parameters: dict[str, float]) -> str:
    """What all runs of a series depend on: the mesh, the steering file, the friction table, the rating curve of the outflow and the calibrated values."""
    digest = hashlib.sha256()
    paths = [Path(cfg.model_path(name)) for name in (cfg.geometry_slf, cfg.cas_file, cfg.friction_tbl)]
    if cfg.boundaries.stage_discharge is not None:
        paths.append(Path(cfg.boundaries.stage_discharge))
    for path in paths:
        digest.update(path.read_bytes() if path.is_file() else b"-")
    digest.update(json.dumps(sorted(parameters.items())).encode())
    return digest.hexdigest()[:20]


def given_levels(cfg) -> dict[float, float]:
    """``discharge -> outflow level`` as the case names them; empty where its outflow does not prescribe one level."""
    from axqua.core.boundaries import outlet_level

    eco = cfg.ecohydraulics
    return dict(zip(map(float, eco.discharges), map(float, eco.outflow_levels))) if outlet_level(cfg.outflow_condition) == "fixed" else {}


def level_fits(run: dict[str, Any], levels: dict[float, float]) -> bool:
    """Whether a *run* of the record had the outflow level that the case names now, or a derived one where it names none."""
    wanted, had = levels.get(float(run["discharge"])), run.get("level")
    return not run.get("given") if wanted is None else had is not None and abs(float(had) - wanted) < 5e-4


def read_record(cfg) -> dict[str, Any]:
    """``{"signature", "parameters", "runs"}`` of the last series; empty where there is none."""
    try:
        data = json.loads(record_path(cfg).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def finished(cfg) -> list[FlowRun]:
    """The runs of the series whose results belong to the model as it is built now, by their discharge."""
    data = read_record(cfg)
    if not data or data.get("signature") != signature(cfg, _parameters(cfg)):
        return []
    levels = given_levels(cfg)
    runs = [FlowRun(**run) for run in data.get("runs", []) if level_fits(run, levels)]
    return sorted((run for run in runs if Path(cfg.model_path(run.result)).is_file()), key=lambda run: run.discharge)


def out_of_date(cfg) -> list[float]:
    """The discharges that were simulated, but with another mesh, roughness, calibration or outflow level than the case has now."""
    valid = {run.discharge for run in finished(cfg)}
    return sorted(q for run in read_record(cfg).get("runs", []) if (q := float(run["discharge"])) not in valid)


def outflow_level(cfg, discharge: float) -> tuple[float, str]:
    """The level [m] at the outflow of a case that prescribes its level, at another *discharge*: the level of the case, shifted by the difference of the rating curve aXqua derives from the outflow section. With a note for the report.

    The section is that of the terrain, whatever ``rating_method`` says: a trapezoid as wide as the outflow line, which often reaches far over the banks, makes the level change too little with the discharge.
    """
    from axqua import bayescal
    from axqua.hydraulics import resolve_outflow_wse
    from axqua.workflow import synthesize_rating_if_missing

    own = cfg.boundaries.prescribed_elevation
    at_case = bayescal.case_discharge(cfg)

    def level_at(q: float, method: str) -> float:
        there = copy.deepcopy(cfg)
        there.boundaries.outflow_condition, there.boundaries.rating_method = "stage_discharge", method
        there.boundaries.stage_discharge = Path(cfg.postprocessing_dir) / FOLDER / f"rating-{tag_of(q)}.csv"
        there.boundaries.stage_discharge.parent.mkdir(parents=True, exist_ok=True)
        there.boundaries.stage_discharge.unlink(missing_ok=True)
        there.boundaries.prescribed_flowrate = q
        synthesize_rating_if_missing(there, q)
        return float(resolve_outflow_wse(there, q))

    try:
        shift = level_at(discharge, "section") - level_at(at_case, "section")
    except ValueError as exc:                           # a terrain or a friction law from which no section can be computed
        log.warning("the level at %g m3/s follows from a trapezoid as wide as the outflow line, because the section of the terrain cannot be used: %s", discharge, exc)
        shift = level_at(discharge, "trapezoid") - level_at(at_case, "trapezoid")
    return float(own) + shift, f"The outflow level of the case ({own:.2f} m) belongs to {at_case:g} m3/s. It was shifted by {shift:+.2f} m along the rating curve that aXqua derives from the outflow section. A measured level is better: enter it as outflow_levels."


def _patch_start(text: str, name: str) -> str:
    """*text* of a continuation steering file with another result to start from."""
    new, count = re.subn(r"^(PREVIOUS COMPUTATION FILE\s*[:=]\s*).*$", rf"\g<1>{name}", text, flags=re.M)
    if count != 1:
        raise ConfigError("the steering file of the series names no result to continue from", subject="ecohydraulics.discharges")
    return new


def _start_file(cfg, source: Path, out: Path) -> None:
    """Write the result *source* as the file *out* that a run continues from. With sediment transport, TELEMAC takes over the bed of this file, which the run before has moved: then *out* has the water surface of *source* on the bed as it was built."""
    if not cfg.morphodynamics.enabled:
        shutil.copyfile(source, out)
        return
    import numpy as np

    from axqua.core.selafin import read_slf, write_initial_state

    state, built = read_slf(source)["values"], read_slf(cfg.model_path(cfg.geometry_slf), frame=0)
    bed, depth = np.asarray(built["values"]["BOTTOM"], dtype=float), np.asarray(state["WATER DEPTH"], dtype=float)
    depth = np.where(depth > 0.0, np.maximum(np.asarray(state["BOTTOM"], dtype=float) + depth - bed, 0.0), 0.0)
    write_initial_state(out, built["x"], built["y"], built["ikle"] + 1, built["ipobo"], depth, velocity_u=state["VELOCITY U"], velocity_v=state["VELOCITY V"], bottom=bed, title="axqua series of discharges")


def _balance(cfg, cas: str) -> float | None:
    from axqua.solvers.telemac import sortie
    from axqua.solvers.telemac.flux_convergence import net_imbalance

    listing = sortie.latest_sortie(cfg.model_dir, cas)
    if listing is None:
        return None
    history = sortie.read_sortie(listing)
    for part in sortie.processor_sorties(cfg.model_dir, cas):           # they repeat what the main listing says
        part.unlink()
    measured = net_imbalance(history.time, history.gross_in, history.gross_out)
    return None if measured is None else float(measured[0])


def run_series(cfg, launch: Callable[[str, float | None], Any], *, discharges=None, progress: Callable[..., None] | None = None, tolerance: float | None = None) -> list[FlowRun]:
    """Simulate the *discharges* (default: those of the case) that have no valid result yet.

    *launch(steering file, simulated time)* runs TELEMAC-2D in the model folder and raises where it fails. A discharge that TELEMAC cannot compute ends the series with the runs before it kept.
    """
    from axqua import bayescal, validation
    from axqua.config import ValidationSituation
    from axqua.core.boundaries import outlet_level
    from axqua.ecohydraulics import checked
    from axqua.solvers.telemac import outflow_offset

    checked(cfg)
    wanted = [float(q) for q in (discharges or cfg.ecohydraulics.discharges)]
    if not wanted:
        raise ConfigError("the case names no discharges for the series", subject="ecohydraulics.discharges", remedy="Enter the discharges in the case settings, page Ecohydraulics.")
    given, fixed = given_levels(cfg), outlet_level(cfg.outflow_condition) == "fixed"
    if getattr(cfg, "hydrology_mode", False):
        raise ConfigError("a catchment has no series of steady discharges", subject="ecohydraulics.discharges", remedy="Use the model of a river, without the hydrology mode.")
    bayescal.restore_as_built(cfg)
    there = copy.deepcopy(cfg)
    # every run continues from a result, whatever the calibration does
    there.calibration.hotstart, there.calibration.control_file = True, None
    bayescal._steady_result(there)
    if not bayescal.case_discharge(cfg):
        raise ConfigError("the case names no steady discharge", subject="boundaries.prescribed_flowrate", remedy="Enter the discharge of the steady run in the case settings, page Liquid boundaries.")
    parameters = _parameters(cfg)
    known = {run.discharge: run for run in finished(cfg)}
    tolerance = float(cfg.hydrodynamics.flux_tolerance if tolerance is None else tolerance)
    at_case = float(bayescal.case_discharge(cfg))
    if not parameters:                                  # the steady run of the case is its own discharge already
        for q in wanted:
            if q not in known and abs(q - at_case) <= 0.001 * at_case:
                balance = _balance(cfg, cfg.cas_file)
                own = FlowRun(q, cfg.results_slf, float(cfg.boundaries.prescribed_elevation) if fixed else None, balance=balance, steady=True, given=q in given, notes=["The steady run of the case."])
                if balance is not None and abs(balance) <= tolerance and level_fits(asdict(own), given):
                    known[q] = own
    todo = sorted((q for q in dict.fromkeys(wanted) if q not in known or not known[q].steady), key=lambda q: abs(math.log(q / at_case)))
    record = {"signature": signature(cfg, parameters), "parameters": parameters, "case_discharge": at_case}
    total, model = len(todo), Path(cfg.model_dir)

    def write() -> None:
        path = record_path(cfg)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record | {"runs": [asdict(known[d]) for d in sorted(known)]}, indent=2) + "\n", encoding="utf-8")

    write()
    for number, q in enumerate(todo, start=1):
        tag = tag_of(q)
        notes: list[str] = []
        level = given.get(q)
        if level is None and fixed:
            level, note = outflow_level(cfg, q)
            notes.append(note)
        situation = ValidationSituation(name=tag, prescribed_flowrate=q, prescribed_elevation=level if fixed else None)
        setup = validation.build(there, situation, parameters, stem=STEM)
        start = min((at_case, *known), key=lambda d: abs(math.log(d / q)))
        run = FlowRun(q, setup.results.name, level, given=q in given, started_from=start, notes=notes + list(setup.notes))
        source = known[start].result if start in known else cfg.results_slf
        # every run of the series has the calibrated outflow level, the steady run of the case has that of the rating
        raised = start in known and outflow_offset.calibrated(parameters)
        duration = validation.run_duration(setup)
        begin = f"{STEM}-{tag}-start.slf"
        most = MAX_PASSES_WITH_SEDIMENT if cfg.morphodynamics.enabled else MAX_PASSES
        try:
            for passes in range(1, most + 1):
                run.passes = passes
                if progress is not None:
                    progress(levels_done=number - 1, levels_total=total, current_label=f"{q:g} m3/s" + (f", continued ({passes})" if passes > 1 else ""))
                _start_file(cfg, model / source, model / begin)
                if known.pop(q, None) is not None:      # its result goes now, and the new one counts when it is finished
                    write()
                setup.cas.write_text(_patch_start(setup.cas.read_text(encoding="utf-8"), begin), encoding="utf-8")
                if raised or (passes > 1 and outflow_offset.calibrated(parameters)):
                    outflow_offset.at_once(model / str(validation._keyword(setup.cas.read_text(encoding="utf-8"), "FORTRAN FILE")))
                log.info("series of discharges: %g m3/s (%d of %d), run %d of at most %d, from the result of %g m3/s", q, number, total, passes, most, start if passes == 1 else q)
                # TELEMAC keeps a result that is in its way as <name>_old1.slf; the start file has all that is needed of it
                for done in (setup.results, model / f"{cfg.morphodynamics.gaia_results_base}-{STEM}-{tag}.slf"):
                    done.unlink(missing_ok=True)
                launch(setup.cas.name, duration)
                if not setup.results.is_file():
                    raise SolverError(f"TELEMAC-2D left no result at {q:g} m3/s", subject=str(setup.cas))
                run.balance = _balance(cfg, setup.cas.name)
                run.steady = run.balance is not None and abs(run.balance) <= tolerance
                source = run.result
                if run.steady:
                    break
        except BaseException:
            setup.results.unlink(missing_ok=True)       # TELEMAC writes a result even where a value has left its limits
            raise
        finally:
            (model / begin).unlink(missing_ok=True)
        if not run.steady:
            text = "the listing was too short to judge it" if run.balance is None else f"the reach still {'filled' if run.balance > 0 else 'drained'} at a rate of {100 * abs(run.balance):.2f} % of the inflow"
            run.notes.append(f"Not steady after {run.passes} runs: {text}." + (" With sediment transport the bed keeps moving, so the balance does not close entirely." if cfg.morphodynamics.enabled else ""))
            log.warning("%g m3/s: %s", q, run.notes[-1])
        known[q] = run
        write()
    if progress is not None:
        progress(levels_done=total, levels_total=total, converged=all(known[q].steady for q in wanted))
    return [known[q] for q in sorted(set(wanted))]


__all__ = ["FlowRun", "finished", "given_levels", "level_fits", "out_of_date", "outflow_level", "read_record", "record_path", "run_series", "signature", "tag_of"]
