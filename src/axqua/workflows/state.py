"""How far a case has come in its workflow.

What can be read from the case and its files is read (:data:`TESTS`), so that it is never out of date. Only the choices of the user are stored, in ``workflow-<case>.json`` beside the folders of the results: the workflow, the goals, whether measurements are at hand, the steps the user marked as done, and the steps the user skips.

Standard library only. A test never fails: what cannot be read counts as not done.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from axqua.workflows import catalog
from axqua.workflows.model import Step, Workflow, WorkflowError

#: The states of a step. ``waiting``: a step it builds on is open. ``unneeded``: it prepares a survey and measurements are at hand, or it needs measurements and nothing can be measured.
STATES = ("done", "open", "waiting", "skipped", "unneeded")


# --------------------------------------------------------------------------- #
# what the case and its files say
# --------------------------------------------------------------------------- #


def _is_file(path) -> bool:
    return bool(path) and Path(path).is_file()


def _all_files(*paths) -> bool:
    return all(_is_file(path) for path in paths)


def _result(cfg, name: str) -> Path:
    return Path(cfg.model_dir) / name


def _measurement_files(cfg) -> list[Path]:
    truth = cfg.ground_truth
    files = [source.values for source in truth.sources] + [source.positions for source in truth.sources]
    files.append(truth.targets.file if truth.targets is not None else None)
    if not truth.sources and truth.targets is None:
        files.append(truth.measurements)
    return [Path(path) for path in files if path]


def _runoff_files(cfg) -> list[Path]:
    """The tables of the runoff and the sediment measured at the outflow lines of a catchment."""
    return [Path(path) for record in cfg.hydrology.runoff_records for path in (record.values, record.concentrations) if path]


def _names_measurements(cfg) -> bool:
    try:
        return bool(_measurement_files(cfg)) or bool(cfg.hydrology_mode and cfg.hydrology.runoff_records)
    except (AttributeError, TypeError):
        return False


def _newer(result: Path, files: list[Path]) -> bool:
    return _all_files(result, *files) and all(result.stat().st_mtime >= path.stat().st_mtime for path in files)


def _after_data(cfg, name: str) -> bool:
    """The file *name* of the model is from after the survey: the rough model that prepared it does not count."""
    files = _measurement_files(cfg)
    return bool(files) and _newer(_result(cfg, name), files)


def _geodata(cfg) -> bool:
    produced = cfg.surfaces_produce()
    layers = {"dem_initial": cfg.geodata.dem_initial, "boundary": cfg.geodata.boundary, "liquid_boundaries": cfg.boundaries.liquid_boundaries}
    return all(name in produced or _is_file(path) for name, path in layers.items())


def _sediment_run(cfg) -> bool:
    """A result written after GAIA was set up."""
    steering = _result(cfg, cfg.gaia_cas)
    return cfg.morphodynamics.enabled and any(_newer(_result(cfg, name), [steering]) for name in (cfg.results_slf, cfg.results_unsteady_slf))


def _storm_after_data(cfg, name: str) -> bool:
    """The file *name* of the model of a catchment is from after its data: the measured runoff, the rain, the soil and the roughness."""
    h = cfg.hydrology
    files = [*_runoff_files(cfg), *(Path(path) for path in (h.rainfall, h.soil_table, cfg.geodata.roughness_table) if path)]
    return bool(h.runoff_records) and _newer(_result(cfg, name), files)


#: What a run of a catchment beside its measured runoff leaves (:data:`axqua.hydrology.comparison.STEM`, a copy because this module does without numpy).
COMPARISON = Path("hydrology") / "runoff-comparison.json"


def _entry(text: str, key: str) -> str:
    found = re.search(rf"^\s*{key}:\s*(\S.*?)\s*$", text, re.MULTILINE)
    return found[1].strip("'\"") if found else ""


def _storm_validation(cfg) -> bool:
    """A case of another storm with the calibrated values of this one has been compared with its measured runoff (:mod:`axqua.hydrology.storms`); in the case of such a storm, its own run."""
    if cfg.hydrology.calibrated_with:
        return _is_file(Path(cfg.postprocessing_dir) / COMPARISON)
    folder, mine = Path(cfg.config_dir), Path(cfg.model_dir).parent.resolve()
    for path in folder.glob("*.axq-case"):
        text = path.read_text(encoding="utf-8", errors="replace")
        source = _entry(text, "calibrated_with")
        if not source or not _is_file(folder / source):
            continue
        original = _entry((folder / source).read_text(encoding="utf-8", errors="replace"), "sim_dir") or "axqua-case"
        if (folder / original).resolve() == mine and _is_file(folder / _entry(text, "sim_dir") / "postprocessing" / COMPARISON):
            return True
    return False


def _has_inflow(cfg) -> bool:
    """Whether the built model has an inflow line: the build names its liquid lines."""
    lines = _result(cfg, cfg.liquid_boundaries_json)
    return _is_file(lines) and any(line.get("kind") == "inflow" for line in json.loads(lines.read_text(encoding="utf-8")))


def _river_run(cfg) -> bool:
    """A hydrology result of a model with an inflow line."""
    return _has_inflow(cfg) and _newer(_result(cfg, cfg.results_hydrology_slf), [_result(cfg, cfg.liquid_boundaries_json)])


def _any(folder, pattern: str) -> bool:
    return any(Path(folder).glob(pattern))


#: What the report of a mesh study says when its runs ended before the flow was steady (:data:`axqua.convergence.TOO_SHORT`, a copy because this module does without numpy).
TOO_SHORT = "the runs were too short"


def _study(cfg, name: str) -> bool:
    """A finished mesh study that says something about the mesh. Where its runs were too short, it has to be repeated."""
    folder = Path(cfg.postprocessing_dir) / name
    summary = folder / f"{name}.txt"
    return _any(folder, f"{name}.*") and not (_is_file(summary) and TOO_SHORT in summary.read_text(encoding="utf-8", errors="replace"))


# -- the ecohydraulics: the files of axqua.ecohydraulics.evaluation and of the series of discharges


def _eco(folder, name: str) -> Path:
    return Path(folder) / "ecohydraulics" / name


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if _is_file(path) else {}


def _series_in(postprocessing, model, discharges) -> bool:
    """Every one of the *discharges* has a result that is newer than the mesh."""
    runs = {float(run["discharge"]): Path(model) / run["result"] for run in _json(_eco(postprocessing, "discharge-series.json")).get("runs", [])}
    wanted = [float(q) for q in discharges]
    return bool(wanted) and all(q in runs and _newer(runs[q], [Path(model) / "geometry.slf"]) for q in wanted)


def _series(cfg) -> bool:
    """The discharges of the case were simulated with its mesh, its outflow levels and its calibrated values, as :func:`axqua.solvers.telemac.discharge_series.finished` tells it from the files themselves."""
    eco, record = cfg.ecohydraulics, _eco(cfg.postprocessing_dir, "discharge-series.json")
    levels = dict(zip(eco.discharges, eco.outflow_levels)) if cfg.outflow_condition == "elevation" else {}
    for run in _json(record).get("runs", []):
        wanted = levels.get(float(run["discharge"]))
        if bool(run.get("given")) if wanted is None else abs(float(run.get("level") or 0.0) - wanted) >= 5e-4:
            return False
    calibrated = [path for folder in ("", "multiflow/") for path in Path(cfg.calibration_dir).glob(f"{folder}auto-saved-results*/calibration-data/*/BAL_dictionary.pkl")]
    return _series_in(cfg.postprocessing_dir, cfg.model_dir, eco.discharges) and _newer(record, calibrated)


def _evaluated(cfg, name: str, key: str = "") -> bool:
    """An evaluation that is newer than the series of discharges, with something under *key*."""
    path = _eco(cfg.postprocessing_dir, name)
    series = _eco(cfg.postprocessing_dir, "discharge-series.json")
    return _newer(path, [series] if _is_file(series) else []) and (not key or bool(_json(path).get(key)))


def _variants(cfg) -> list[Path]:
    """The folders of the results of the variants of the case; its own where it is one."""
    if cfg.ecohydraulics.variant_of:
        return [Path(cfg.model_dir).parent]
    folder, mine = Path(cfg.config_dir), Path(cfg.model_dir).parent.resolve()
    out = []
    for path in folder.glob("*.axq-case"):
        text = path.read_text(encoding="utf-8", errors="replace")
        source = _entry(text, "variant_of")
        if source and _is_file(folder / source):
            original = _entry((folder / source).read_text(encoding="utf-8", errors="replace"), "sim_dir") or "axqua-case"
            if (folder / original).resolve() == mine:
                out.append(folder / _entry(text, "sim_dir"))
    return out


#: Test name (``Step.done``) -> whether the files of the case show the finished step.
TESTS: dict[str, Callable] = {
    "geodata": _geodata,
    "roughness": lambda cfg: "friction" in cfg.declared_blocks or _is_file(cfg.geodata.roughness_table),
    "discharge": lambda cfg: cfg.boundaries.prescribed_flowrate is not None or _is_file(cfg.boundaries.inflow),
    "built": lambda cfg: _all_files(_result(cfg, cfg.geometry_slf), _result(cfg, cfg.cas_file)),
    "steady": lambda cfg: _is_file(_result(cfg, cfg.results_slf)),
    "survey-plan": lambda cfg: _is_file(Path(cfg.calibration_dir) / "survey-plan" / "survey-plan.json"),
    "measurements": lambda cfg: bool(_measurement_files(cfg)) and _all_files(*_measurement_files(cfg)),
    "built-after-data": lambda cfg: _after_data(cfg, cfg.cas_file),
    "steady-after-data": lambda cfg: _after_data(cfg, cfg.results_slf),
    "steady-3d": lambda cfg: _is_file(_result(cfg, cfg.results3d_slf)) or _is_file(_result(cfg, "r3d-hydrostatic.slf")),
    "mesh-study": lambda cfg: _study(cfg, "mesh-convergence"),
    "calibration": lambda cfg: _any(cfg.calibration_dir, "auto-saved-results*/restart_data") or _any(cfg.calibration_dir, "multiflow/**/restart_data"),
    "validation": lambda cfg: _any(Path(cfg.calibration_dir) / "validation", "validation-*.json"),
    "hydrograph": lambda cfg: _is_file(cfg.boundaries.inflow),
    "unsteady": lambda cfg: _is_file(_result(cfg, cfg.results_unsteady_slf)),
    "unsteady-3d": lambda cfg: _is_file(_result(cfg, cfg.results3d_unsteady_slf)),
    "temperature-data": lambda cfg: cfg.heat.enabled and _is_file(cfg.heat.weather),
    "temperature-run": lambda cfg: cfg.heat.enabled and _newer(_result(cfg, cfg.results_unsteady_slf), [_result(cfg, cfg.waqtel_cas)]),
    "temperature-calibration": lambda cfg: _any(Path(cfg.calibration_dir) / "heat", "**/restart_data"),
    "sediment-data": lambda cfg: bool(cfg.morphodynamics.enabled),
    "sediment-run": _sediment_run,
    # the OpenFOAM model: the rules of solvers/openfoam/spec.py
    "structures": lambda cfg: _is_file(cfg.geodata.structures) or bool(cfg.surfaces.parts),
    "openfoam-settings": lambda cfg: "openfoam" in cfg.declared_blocks,
    "openfoam-run": lambda cfg: _is_file(Path(cfg.openfoam_case_dir) / "depth-averaged.slf"),
    "openfoam-mesh-study": lambda cfg: _study(cfg, "openfoam-mesh-convergence"),
    "openfoam-calibration": lambda cfg: _any(Path(cfg.calibration_dir) / "openfoam", "**/restart_data"),
    "openfoam-validation": lambda cfg: _any(Path(cfg.calibration_dir) / "openfoam" / "validation", "validation-*.json"),
    "openfoam-hydrograph": lambda cfg: cfg.openfoam.hydrograph and _is_file(Path(cfg.openfoam_unsteady_case_dir) / "unsteady-discharge.csv"),
    "openfoam-temperature-data": lambda cfg: cfg.openfoam.temperature and _is_file(cfg.heat.weather),
    "openfoam-temperature": lambda cfg: cfg.openfoam.temperature and _is_file(Path(cfg.openfoam_temperature_case_dir) / "water-temperature.slf"),
    "water-level": lambda cfg: cfg.initialization.water_level is not None,
    "layers-data": lambda cfg: cfg.stratification.enabled and _is_file(cfg.heat.weather),
    "layers-run": lambda cfg: cfg.stratification.enabled and _is_file(Path(cfg.postprocessing_dir) / "temperature-layers" / "layers.csv"),
    "turbid-data": lambda cfg: any(name.startswith("COH ") for name in cfg.morphodynamics.tracer_names),
    "turbid-run": lambda cfg: cfg.stratification.enabled and _is_file(Path(cfg.postprocessing_dir) / "turbid-water" / "turbid-water.csv"),
    # a catchment in the hydrology mode
    "soil": lambda cfg: bool(cfg.hydrology.soil_texture) or _is_file(cfg.hydrology.soil_table),
    "rain": lambda cfg: _is_file(cfg.hydrology.rainfall),
    "weather": lambda cfg: _is_file(cfg.hydrology.weather) and bool(cfg.hydrology.wind or cfg.hydrology.evaporation != "none"),
    "hydrology-built": lambda cfg: _all_files(_result(cfg, cfg.geometry_slf), _result(cfg, cfg.hydrology_cas_file)),
    "hydrology-run": lambda cfg: _is_file(_result(cfg, cfg.results_hydrology_slf)),
    "runoff-records": lambda cfg: bool(cfg.hydrology.runoff_records) and all(_is_file(path) for path in _runoff_files(cfg)),
    "sediment-decided": lambda cfg: "morphodynamics" in cfg.declared_blocks,
    "storm-built-after-data": lambda cfg: _storm_after_data(cfg, cfg.hydrology_cas_file),
    "storm-run-after-data": lambda cfg: _storm_after_data(cfg, cfg.results_hydrology_slf),
    "runoff-calibration": lambda cfg: _any(cfg.calibration_dir, "auto-saved-results*/restart_data"),
    "sediment-calibration": lambda cfg: _any(Path(cfg.calibration_dir) / "sediment", "auto-saved-results*/restart_data"),
    "storm-validation": _storm_validation,
    "river-lines": lambda cfg: cfg.boundaries.prescribed_flowrate is not None or _is_file(cfg.boundaries.inflow) or _has_inflow(cfg),
    "river-run": _river_run,
    # fish
    "eco-model": lambda cfg: _is_file(_result(cfg, cfg.results_slf)) or _is_file(Path(cfg.openfoam_case_dir) / "depth-averaged.slf"),
    "eco-discharges": lambda cfg: len(cfg.ecohydraulics.discharges) >= 2,
    "eco-series": _series,
    "eco-fish": lambda cfg: bool(cfg.ecohydraulics.species),
    "eco-grain": lambda cfg: _is_file(cfg.ecohydraulics.grain_zones),
    "eco-habitat": lambda cfg: _evaluated(cfg, "habitat.json", "stages"),
    "eco-regimes": lambda cfg: _evaluated(cfg, "habitat.json", "regimes"),
    "eco-pools": lambda cfg: _evaluated(cfg, "stranding.json", "pools"),
    "eco-event-run": lambda cfg: _newer(_result(cfg, cfg.results_unsteady_slf), [Path(cfg.boundaries.inflow)]),
    "eco-fall": lambda cfg: _evaluated(cfg, "stranding.json", "fall") and _newer(_eco(cfg.postprocessing_dir, "stranding.json"), [_result(cfg, cfg.results_unsteady_slf)]),
    "eco-passage": lambda cfg: _any(_eco(cfg.postprocessing_dir, "."), "passage*.json"),
    "eco-variant": lambda cfg: bool(_variants(cfg)),
    "eco-variant-run": lambda cfg: any(_series_in(folder / "postprocessing", folder / "simulation", cfg.ecohydraulics.discharges) for folder in _variants(cfg)),
    "eco-restoration": lambda cfg: any(_is_file(_eco(folder / "postprocessing", "restoration.json")) for folder in _variants(cfg)),
    "fine-sediment-data": lambda cfg: bool(cfg.fine_sediment.enabled),
    "fine-sediment-run": lambda cfg: cfg.fine_sediment.enabled and _is_file(Path(cfg.fine_sediment_case_dir) / "fine-sediment-bed.gpkg"),
}


#: Where nothing can be measured, there is no rough model that prepares a survey, so the files of the model count whatever their age.
WITHOUT_DATA = {"built-after-data": "built", "steady-after-data": "steady", "storm-built-after-data": "hydrology-built", "storm-run-after-data": "hydrology-run"}


def finished(cfg, step: Step, *, no_data: bool = False) -> bool:
    """Whether the files of the case show that *step* is done."""
    if not step.done:
        return False
    name = WITHOUT_DATA.get(step.done, step.done) if no_data else step.done
    try:
        return bool(TESTS[name](cfg))
    except (OSError, AttributeError, TypeError, ValueError):
        return False


# --------------------------------------------------------------------------- #
# what the user chose
# --------------------------------------------------------------------------- #


@dataclass
class Choices:
    """What the user decided, as stored beside the results of the case."""

    workflow: str = ""
    data_at_hand: bool = False
    no_data: bool = False
    goals: list[str] = field(default_factory=list)
    confirmed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict) -> "Choices":
        def words(key: str) -> list[str]:
            value = data.get(key)
            return [str(word) for word in value] if isinstance(value, list) else []

        return cls(str(data.get("workflow") or ""), data.get("data_at_hand") is True, data.get("no_data") is True, words("goals"), words("confirmed"), words("skipped"))

    def as_dict(self) -> dict:
        return {"workflow": self.workflow, "data_at_hand": self.data_at_hand, "no_data": self.no_data, "goals": self.goals, "confirmed": self.confirmed, "skipped": self.skipped}


def choices_path(cfg, case: str | Path) -> Path:
    """Where the choices for the case file *case* are kept. Several case files can share one folder of results, so the file has the name of the case file."""
    return Path(cfg.model_dir).parent / f"workflow-{Path(case).stem}.json"


def read_choices(cfg, case: str | Path) -> Choices:
    """The stored choices; those of a fresh case where there are none, or none that can be read."""
    try:
        data = json.loads(choices_path(cfg, case).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Choices()
    return Choices.from_dict(data) if isinstance(data, dict) else Choices()


def write_choices(cfg, case: str | Path, choices: Choices) -> Path:
    path = choices_path(cfg, case)
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(choices.as_dict(), indent=2) + "\n", encoding="utf-8")
    part.replace(path)
    return path


def change(choices: Choices, *, workflow: str | None = None, data_at_hand: bool | None = None, no_data: bool | None = None, goals: list[str] | None = None,
           done=(), undone=(), skip=(), unskip=()) -> Choices:
    """*choices* with the named changes. Another workflow starts with its own steps, so what was confirmed or skipped in the one before is dropped. Measurements at hand and nothing to measure exclude each other: the choice made last counts."""
    new = Choices.from_dict(choices.as_dict())
    if workflow is not None:
        chosen = catalog.get(workflow)
        if not chosen.available:
            raise WorkflowError(f"the workflow {chosen.title!r} is not yet available", subject="workflow")
        if chosen.key != new.workflow:
            new = Choices(workflow=chosen.key, data_at_hand=new.data_at_hand, no_data=new.no_data and chosen.plannable)
    if not new.workflow:
        raise WorkflowError("no workflow is chosen for this case", subject="workflow", remedy="Choose one first: " + ", ".join(w.key for w in catalog.WORKFLOWS if w.available))
    current = catalog.get(new.workflow)
    if data_at_hand and no_data:
        raise WorkflowError("a case cannot have measurements at hand and nothing to measure at the same time", subject="no_data")
    if no_data and not current.plannable:
        raise WorkflowError(f"the workflow {current.title!r} ends with a calibration, so it needs measurements", subject="no_data")
    if data_at_hand is not None:
        new.data_at_hand = bool(data_at_hand)
        new.no_data = new.no_data and not data_at_hand
    if no_data is not None:
        new.no_data = bool(no_data)
        new.data_at_hand = new.data_at_hand and not no_data
    if goals is not None:
        known = [phase.key for phase in current.goals]
        unknown = [goal for goal in goals if goal not in known]
        if unknown:
            raise WorkflowError(f"the workflow {current.title!r} has no goal {unknown[0]!r}", subject="goals", remedy="Its goals: " + ", ".join(known))
        new.goals = [goal for goal in known if goal in goals]
    for key in done:
        if current.step(key).done:
            raise WorkflowError(f"the step {current.step(key).title!r} is recognized by its files and cannot be marked as done", subject=key, remedy="Skip it, if your case does not need it.")
    for names, add, remove in ((new.confirmed, done, undone), (new.skipped, skip, unskip)):
        for key in (*add, *remove):
            current.step(key)
        names[:] = [step.key for step in current.steps if (step.key in names or step.key in add) and step.key not in remove]
    return new


# --------------------------------------------------------------------------- #
# both together
# --------------------------------------------------------------------------- #


def nothing_to_measure(cfg, choices: Choices) -> bool:
    """Whether the case does without measurements. A case that names measurement files has some, whatever was ticked before."""
    return choices.no_data and not _names_measurements(cfg)


def evaluate(cfg, choices: Choices) -> dict[str, str]:
    """``step key -> state`` for every step of the chosen workflow.

    A step without a test counts as done, besides by the word of the user, when a step that builds on it is done: whoever has simulated the surveyed flow has set its discharge. A case that names measurement files has measurements at hand, whether the user ticked it or not; where one of the files is missing, the next step is to enter it and not to plan a survey. Where nothing can be measured, the survey, the calibration and the validation are not needed.
    """
    workflow = catalog.get(choices.workflow)
    no_data = nothing_to_measure(cfg, choices)
    done = {step.key for step in workflow.steps if step.key in choices.confirmed or finished(cfg, step, no_data=no_data)}
    done |= {step.key for step in workflow.steps if not step.done and any(step.key in later.needs and later.key in done for later in workflow.steps)}
    data_at_hand = choices.data_at_hand or _names_measurements(cfg)
    states: dict[str, str] = {}
    for step in workflow.steps:
        if step.key in done:
            states[step.key] = "done"
        elif step.key in choices.skipped:
            states[step.key] = "skipped"
        elif (data_at_hand and step.before_data) or (no_data and step.needs_data):
            states[step.key] = "unneeded"
        else:
            states[step.key] = "waiting" if any(states.get(key) in ("open", "waiting") for key in step.needs) else "open"
    return states


def status(cfg, case: str | Path, choices: Choices | None = None) -> dict:
    """Everything the plugin shows: the workflow, its phases and steps with their states, and the step to do next."""
    choices = choices if choices is not None else read_choices(cfg, case)
    if not choices.workflow:
        return {"workflow": None, "choices": choices.as_dict(), "phases": [], "next": "", "done": 0, "total": 0}
    workflow: Workflow = catalog.get(choices.workflow)
    states = evaluate(cfg, choices)
    phases, following, count, total = [], "", 0, 0
    for phase in workflow.phases:
        active = not phase.goal or phase.key in choices.goals
        rows = []
        for step in phase.steps:
            state = states[step.key]
            if active and not step.optional and state not in ("skipped", "unneeded"):
                total += 1
                count += state == "done"
                if not following and state == "open":
                    following = step.key
            rows.append({"key": step.key, "title": step.title, "text": step.text, "state": state, "optional": step.optional, "confirmable": not step.done, "action": step.action.as_dict(), "jobs": list(step.jobs),
                         "waits_for": [workflow.step(key).title for key in step.needs if states.get(key) in ("open", "waiting")] if state == "waiting" else [], "label": workflow.label(step)})
        phases.append({"key": phase.key, "title": phase.title, "text": phase.text, "goal": phase.goal, "active": active, "steps": rows})
    return {"workflow": workflow.as_dict(), "choices": choices.as_dict() | {"no_data": nothing_to_measure(cfg, choices)}, "phases": phases, "next": following, "done": count, "total": total}
