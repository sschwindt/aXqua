"""The guided workflows: their definition, the state of a case, and ``axqua workflow``.

No simulation program and no geodata: the tests of the steps look at which files exist and which is newer, so empty files stand in for results.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from axqua.config import load_config
from axqua.jobs.model import JobKind
from axqua.workflows import WORKFLOWS, WorkflowError, get, state
from axqua.workflows.model import ACTION_KINDS

REPO = Path(__file__).resolve().parents[1]
AVAILABLE = [workflow for workflow in WORKFLOWS if workflow.available]
CASE = """
project: {name: reach, crs_epsg: 25832, sim_dir: axqua-case}
telemac: {solver: telemac2d}
"""


@pytest.fixture
def case(tmp_path):
    path = tmp_path / "reach.axq-case"
    path.write_text(CASE)
    return path


def touch(path: Path, when: float = 1000.0) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    os.utime(path, (when, when))
    return path


def states(case, **changes) -> dict[str, str]:
    cfg = load_config(case)
    return state.evaluate(cfg, state.change(state.Choices(), workflow="river", **changes))


# -- the definition ---------------------------------------------------------------


def test_the_five_workflows_are_in_the_order_of_the_menu():
    assert [(w.numeral, w.key) for w in WORKFLOWS] == [("I", "river"), ("II", "structures"), ("III", "reservoir"), ("IV", "catchment"), ("V", "ecohydraulics")]
    assert get("i") is get("river")
    with pytest.raises(WorkflowError):
        get("glacier")


@pytest.mark.parametrize("workflow", AVAILABLE, ids=lambda w: w.key)
def test_every_step_can_be_followed(workflow):
    keys = [step.key for step in workflow.steps]
    assert len(set(keys)) == len(keys)
    for index, step in enumerate(workflow.steps):
        assert step.action.kind in ACTION_KINDS and step.title and step.text
        assert (step.action.kind == "none") == (not step.action.target)
        assert not step.done or step.done in state.TESTS, step.done
        assert all(key in keys[:index] for key in step.needs), f"{step.key} builds on a later step"
        # what is done on a tab of the simulations is a job, and the plugin shows the step as running by its kind; the window Ecohydraulics starts three of them itself
        assert bool(step.jobs) == (step.action.kind == "tab" or step.action.target.startswith("ecohydraulics:") and step.key in ("series", "event-run", "variant-run")), step.key
        assert set(step.jobs) <= {kind.value for kind in JobKind}


@pytest.mark.parametrize("workflow", AVAILABLE, ids=lambda w: w.key)
def test_a_step_opens_what_the_plugin_and_the_case_settings_have(workflow):
    from axqua.core import schema_meta

    source = (REPO / "qgis_plugin/axqua/gui/sections.py").read_text(encoding="utf-8")
    namespace: dict = {"__name__": "sections"}
    sys.modules.setdefault("sections", type(sys)("sections"))
    exec(compile(source, "sections.py", "exec"), namespace)  # noqa: S102 - pure data, no Qt
    tabs = {item.key for item in namespace["SECTIONS"]} | {f"{item.key}-{sub.key}" for item in namespace["SECTIONS"] for sub in item.subsections}
    blocks = {block for block, _title, _label in schema_meta.BLOCKS}
    for step in workflow.steps:
        if step.action.kind == "tab":
            assert step.action.target in tabs
        if step.action.kind == "settings":
            assert step.action.target in blocks


def test_the_package_imports_nothing_heavy():
    code = "import sys, axqua.workflows.state; print([m for m in ('numpy', 'pandas', 'gmsh', 'rasterio', 'geopandas') if m in sys.modules])"
    answer = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert answer.stdout.strip() == "[]"


# -- the state of a case ------------------------------------------------------------


def test_a_fresh_case_starts_with_the_geodata(case):
    cfg = load_config(case)
    answer = state.status(cfg, case, state.change(state.Choices(), workflow="river"))
    assert answer["next"] == "geodata" and answer["done"] == 0
    found = {step["key"]: step for phase in answer["phases"] for step in phase["steps"]}
    assert found["build"]["state"] == "waiting"
    assert found["build"]["waits_for"] == ["Draw the geodata layers", "Set the baseflow discharge"]
    assert [phase["key"] for phase in answer["phases"] if not phase["active"]] == ["unsteady", "temperature", "morphodynamics"]


def test_measurements_at_hand_make_the_preparation_of_the_survey_unneeded(case):
    found = states(case, data_at_hand=True)
    assert [key for key, value in found.items() if value == "unneeded"] == ["roughness", "baseflow", "build", "basic-run", "survey-plan", "survey"]
    assert found["geodata"] == "open" and found["measurements"] == "open"


def test_the_rough_run_before_the_survey_is_not_the_run_of_the_surveyed_flow(case):
    """The steady result of the rough model is there when the survey data arrive. It must not count as the simulation of the surveyed flow, or nobody would set the discharge of the survey day."""
    folder = case.parent
    data = yaml_of(case)
    data["boundaries"] = {"prescribed_flowrate": 12.0}
    write(case, data)
    model = folder / "axqua-case/simulation"
    for name in ("geometry.slf", "steady2d.cas", "r2d.slf"):
        touch(model / name, 1000)
    found = states(case)
    assert found["basic-run"] == "done" and found["survey-plan"] == "open" and found["survey"] == "waiting"
    data["ground_truth"] = {"sources": [{"category": "hydraulics", "values": "points.xlsx", "positions": "points.gpkg"}]}
    write(case, data)
    touch(folder / "points.xlsx", 2000)
    found = states(case)                                    # the positions are missing: enter them, no new survey
    assert found["survey-plan"] == "unneeded" and found["measurements"] == "open" and found["steady"] != "done"
    touch(folder / "points.gpkg", 2000)
    found = states(case)
    assert found["measurements"] == "done" and found["survey"] == "done"
    assert found["survey-discharge"] == "open" and found["model"] == "waiting" and found["steady"] == "waiting"
    touch(model / "steady2d.cas", 3000)
    touch(model / "r2d.slf", 3500)
    found = states(case)
    assert found["survey-discharge"] == found["model"] == found["steady"] == "done"


@pytest.mark.parametrize(("test", "name"), [("mesh-study", "mesh-convergence"), ("openfoam-mesh-study", "openfoam-mesh-convergence")])
def test_a_mesh_study_with_too_short_runs_has_to_be_repeated(tmp_path, test, name):
    """Its report exists, but says nothing about the mesh, so the step stays open (2026-12-20)."""
    from types import SimpleNamespace

    from axqua import convergence

    assert state.TOO_SHORT == convergence.TOO_SHORT
    cfg, folder = SimpleNamespace(postprocessing_dir=tmp_path), tmp_path / name
    assert not state.TESTS[test](cfg)
    folder.mkdir()
    (folder / f"{name}.xlsx").write_bytes(b"")
    (folder / f"{name}.txt").write_text(f"Verdict: NOT converged\n     {convergence.TOO_SHORT}: at the end of 'baseline', ...", encoding="utf-8")
    assert not state.TESTS[test](cfg)
    (folder / f"{name}.txt").write_text("Verdict: converged", encoding="utf-8")
    assert state.TESTS[test](cfg)


def test_an_unreadable_case_entry_counts_as_not_done():
    assert state.finished(object(), get("river").step("geodata")) is False


def test_a_goal_counts_only_when_it_is_chosen(case):
    cfg = load_config(case)
    base = state.status(cfg, case, state.change(state.Choices(), workflow="river"))
    flood = state.status(cfg, case, state.change(state.Choices(), workflow="river", goals=["unsteady"]))
    assert flood["total"] == base["total"] + 2             # the 3D flood is optional


# -- a structure that is only planned ---------------------------------------------------


def structure_states(case, **changes) -> dict[str, str]:
    return state.evaluate(load_config(case), state.change(state.Choices(), workflow="structures", **changes))


def test_the_steps_of_the_ecohydraulics_are_read_from_their_files(case):
    """The series counts when every discharge has a result of this mesh, an evaluation when it is newer than the series, and the changed river is a case beside this one."""
    def found():
        return state.evaluate(load_config(case), state.change(state.Choices(), workflow="ecohydraulics"))

    def runs(folder, discharges, when):
        for q in discharges:
            touch(folder / "simulation" / f"r2d-flow-{q}.slf", when)
        record = folder / "postprocessing/ecohydraulics/discharge-series.json"
        touch(record)
        record.write_text(json.dumps({"runs": [{"discharge": q, "result": f"r2d-flow-{q}.slf"} for q in discharges]}))
        os.utime(record, (when, when))

    case.write_text(CASE + "ecohydraulics:\n  discharges: [2, 5]\n  species: [grayling]\n")
    mine, other = case.parent / "axqua-case", case.parent / "axqua-case-bank"
    assert found()["discharges"] == found()["fish"] == "done" and found()["river-model"] == "open" and found()["series"] == "waiting"
    touch(mine / "simulation/geometry.slf", 1000.0)
    touch(mine / "simulation/r2d.slf", 1100.0)
    runs(mine, [2], 1200.0)
    assert found()["river-model"] == "done" and found()["series"] == "open"
    runs(mine, [2, 5], 1200.0)
    habitat = touch(mine / "postprocessing/ecohydraulics/habitat.json", 1100.0)
    habitat.write_text('{"stages": [1], "regimes": []}')
    os.utime(habitat, (1100.0, 1100.0))
    assert found()["series"] == "done" and found()["habitat-area"] == "open"          # evaluated before the last discharges
    os.utime(habitat, (1300.0, 1300.0))
    assert found()["habitat-area"] == "done" and found()["regimes"] == "open"
    calibrated = touch(mine / "calibration-validation/auto-saved-results-HydroBayesCal/calibration-data/a/BAL_dictionary.pkl", 1250.0)
    assert found()["series"] == "open"                                              # simulated with the roughness from before the calibration
    os.utime(calibrated, (1150.0, 1150.0))
    case.write_text(CASE + "ecohydraulics:\n  discharges: [2, 5]\n  outflow_levels: [100.0, 100.5]\n  species: [grayling]\n")
    assert found()["series"] == "open"                                              # simulated with other outflow levels
    case.write_text(CASE + "ecohydraulics:\n  discharges: [2, 5]\n  species: [grayling]\n")
    assert found()["series"] == "done" and found()["variant"] == "waiting"
    (case.parent / "reach-bank.axq-case").write_text(f"project:\n  name: reach, bank\n  sim_dir: axqua-case-bank\necohydraulics:\n  variant_of: {case.name}\n")
    touch(other / "simulation/geometry.slf", 1000.0)
    runs(other, [2], 1200.0)
    assert found()["variant"] == "done" and found()["variant-run"] == "open"
    runs(other, [2, 5], 1200.0)
    touch(other / "postprocessing/ecohydraulics/restoration.json")
    assert found()["variant-run"] == found()["effect"] == "done"


def test_without_anything_to_measure_the_survey_and_the_calibration_are_not_needed(case):
    """The estimated roughness stays a step: without measurements it is the roughness of the model."""
    found = structure_states(case, no_data=True)
    assert [key for key, value in found.items() if value == "unneeded"] == ["baseflow", "build", "basic-run", "survey-plan", "survey", "measurements", "openfoam-calibration", "openfoam-validation"]
    assert found["roughness"] == "open" and found["survey-discharge"] == "open"
    found = structure_states(case, data_at_hand=True)
    assert found["roughness"] == found["survey-plan"] == "unneeded" and found["measurements"] == "open" and found["openfoam-calibration"] == "waiting"


def test_the_model_of_a_planned_structure_needs_no_measurement_files(case):
    """"After the survey" has no meaning there: the built model and its result count as they are."""
    model = case.parent / "axqua-case/simulation"
    for name in ("geometry.slf", "steady2d.cas", "r2d.slf"):
        touch(model / name)
    assert structure_states(case)["steady"] != "done"
    assert structure_states(case, no_data=True)["steady"] == "done"
    touch(case.parent / "axqua-case/openfoam/depth-averaged.slf")
    assert structure_states(case, no_data=True)["openfoam-run"] == "done"


def test_measurements_and_nothing_to_measure_exclude_each_other(case):
    planned = state.change(state.Choices(), workflow="structures", no_data=True)
    assert state.change(planned, data_at_hand=True).no_data is False
    assert state.change(state.change(planned, data_at_hand=True), no_data=True).data_at_hand is False
    with pytest.raises(WorkflowError, match="at the same time"):
        state.change(planned, no_data=True, data_at_hand=True)
    with pytest.raises(WorkflowError, match="needs measurements"):
        state.change(state.Choices(), workflow="river", no_data=True)
    assert state.change(planned, workflow="river").no_data is False
    data = yaml_of(case)                                    # a case that names measurement files has some
    data["ground_truth"] = {"sources": [{"category": "hydraulics", "values": "points.xlsx", "positions": "points.gpkg"}]}
    write(case, data)
    answer = state.status(load_config(case), case, planned)
    assert answer["choices"]["no_data"] is False
    assert next(s for p in answer["phases"] for s in p["steps"] if s["key"] == "measurements")["state"] == "open"


def test_the_command_says_why_a_case_with_measurements_is_not_a_planned_one(case, capsys):
    """The box in the window went back without a word (trial of 2026-12-20)."""
    from axqua.cli import main

    assert main(["workflow", "start", str(case), "--workflow", "structures"]) == 0
    data = yaml_of(case)
    data["ground_truth"] = {"sources": [{"category": "hydraulics", "values": "points.xlsx", "positions": "points.gpkg"}]}
    write(case, data)
    capsys.readouterr()
    assert main(["workflow", "set", str(case), "--no-data", "yes", "--json"]) != 0
    assert "name measurement files" in capsys.readouterr().out
    assert state.read_choices(load_config(case), case).no_data is False


# -- advice from the size of the model -------------------------------------------------


def test_length_and_width_follow_from_the_outline():
    from axqua.workflows.advice import length_and_width

    assert length_and_width(80.0 * 10.0, 180.0) == pytest.approx((80.0, 10.0))
    assert length_and_width(100.0, 35.4) == (10.0, 10.0)        # rounder than any ribbon


def test_a_long_reach_is_pointed_to_telemac_and_a_short_one_with_a_structure_to_openfoam(case, capsys):
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import LineString, box

    from axqua.cli import main

    def outline(shape):
        gpd.GeoDataFrame(geometry=[shape], crs="EPSG:25832").to_file(case.parent / "outline.gpkg")

    def advice(key):
        assert main(["workflow", "start", str(case), "--workflow", key, "--json"]) == 0
        return json.loads(capsys.readouterr().out)["data"]["advice"]

    data = yaml_of(case)
    data["geodata"] = {"boundary": "outline.gpkg"}
    write(case, data)
    assert advice("structures") == ""                           # no outline yet
    winding = LineString([(690000 + 100 * i, 5340000 + (60 if i % 2 else 0)) for i in range(12)]).buffer(15, cap_style="flat")
    outline(winding)
    assert "workflow I is usually the better choice" in advice("structures") and "1.3 km long" in advice("structures")
    outline(box(690000, 5340000, 690300, 5340060))              # five times as long as wide
    assert advice("structures") == "" and advice("river") == ""
    data["geodata"]["structures"] = "structure.gpkg"
    write(case, data)
    outline_file = case.parent / "structure.gpkg"
    outline_file.write_bytes((case.parent / "outline.gpkg").read_bytes())
    assert "workflow II" in advice("river")


# -- the choices --------------------------------------------------------------------


def test_choices_survive_and_belong_to_one_case_file(case):
    cfg = load_config(case)
    chosen = state.change(state.Choices(), workflow="I", goals=["temperature", "unsteady"], done=["survey"], skip=["survey-plan"])
    path = state.write_choices(cfg, case, chosen)
    assert path == case.parent / "axqua-case/workflow-reach.json"
    again = state.read_choices(cfg, case)
    assert again == chosen and again.goals == ["unsteady", "temperature"]      # in the order of the workflow
    assert state.read_choices(cfg, case.with_name("other.axq-case")) == state.Choices()
    path.write_text("not json")
    assert state.read_choices(cfg, case) == state.Choices()


def test_only_steps_without_a_test_can_be_marked_as_done():
    chosen = state.change(state.Choices(), workflow="river")
    with pytest.raises(WorkflowError, match="recognized by its files"):
        state.change(chosen, done=["steady"])
    with pytest.raises(WorkflowError, match="no step"):
        state.change(chosen, skip=["nothing"])
    with pytest.raises(WorkflowError, match="no goal"):
        state.change(chosen, goals=["fame"])
    assert state.change(state.change(chosen, done=["survey"]), undone=["survey"]).confirmed == []


def test_a_workflow_that_is_not_yet_available_cannot_be_started():
    for workflow in WORKFLOWS:
        if not workflow.available:
            with pytest.raises(WorkflowError, match="not yet available"):
                state.change(state.Choices(), workflow=workflow.key)


# -- the command --------------------------------------------------------------------


def test_the_command_starts_a_workflow_and_names_the_next_step(case, capsys):
    from axqua.cli import main

    assert main(["workflow", "start", str(case), "--workflow", "river", "--goals", "unsteady", "--json"]) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer["ok"] and answer["data"]["next"] == "geodata"
    assert main(["workflow", "set", str(case), "--skip", "geodata", "--data-at-hand", "yes"]) == 0
    out = capsys.readouterr().out
    assert "[-] Draw the geodata layers [geodata] (skipped)" in out and "[measurements] <- next" in out
    assert main(["workflow", "start", str(case), "--workflow", "II", "--no-data", "yes"]) == 0
    assert "not needed, nothing can be measured" in capsys.readouterr().out
    assert main(["workflow", "list"]) == 0
    out = capsys.readouterr().out
    assert all(w.title in out for w in WORKFLOWS) and ("not yet available" in out) == (len(AVAILABLE) < len(WORKFLOWS))
    assert main(["workflow", "status", "--json"]) != 0
    assert json.loads(capsys.readouterr().out)["error"]["subject"] == "case"


def test_a_case_without_a_workflow_says_how_to_choose_one(case, capsys):
    from axqua.cli import main

    assert main(["workflow", "status", str(case), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"]["workflow"] is None
    assert main(["workflow", "set", str(case), "--goals", "unsteady", "--json"]) != 0
    assert "no workflow is chosen" in json.loads(capsys.readouterr().out)["error"]["message"]


def yaml_of(path: Path) -> dict:
    import yaml
    return yaml.safe_load(path.read_text())


def write(path: Path, data: dict) -> None:
    import yaml
    path.write_text(yaml.safe_dump(data))


# -- the documentation ----------------------------------------------------------------


@pytest.mark.parametrize("workflow", AVAILABLE, ids=lambda w: w.key)
def test_the_page_of_a_workflow_has_its_phases_and_steps(workflow):
    """The page, the window of the plugin and the definition say the same, in the same order. Steps are ``~`` headings with the label the window opens."""
    lines = (REPO / "docs" / f"{workflow.page}.rst").read_text(encoding="utf-8").splitlines()
    headings = [(line.strip(), rule[0]) for line, rule in zip(lines, lines[1:]) if line.strip() and rule and set(rule) <= {"-"} | {"~"} and len(set(rule)) == 1 and len(rule) >= len(line)]
    expected = [(title, mark) for phase in workflow.phases for title, mark in [(phase.title, "-"), *((step.title, "~") for step in phase.steps)]]
    assert [h for h in headings if h in expected] == expected
    labels = re.findall(r"^\.\. _([a-z0-9-]+):$", "\n".join(lines), re.M)
    assert workflow.label() in labels
    for step in workflow.steps:
        assert workflow.label(step) in labels, step.key


def test_the_menu_of_the_plugin_has_the_same_workflows():
    """The menu exists before the plugin has asked axqua anything, so it keeps its own list (read as text: the plugin needs QGIS)."""
    import ast

    tree = ast.parse((REPO / "qgis_plugin/axqua/gui/workflow_window.py").read_text(encoding="utf-8"))
    entries = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign) and node.targets[0].id == "MENU_ENTRIES")
    assert list(entries) == [(w.key, f"{w.numeral}. {w.title}", w.available) for w in WORKFLOWS]


def test_the_copy_the_plugin_tests_use_is_what_the_library_answers():
    """After a change of the workflow, run this test with ``AXQUA_UPDATE_COPIES=1``: it writes the copy."""
    from types import SimpleNamespace

    copy = REPO / "qgis_plugin/tests/workflow_status.json"
    cfg = SimpleNamespace(sim_dir=Path("/nowhere"))
    answer = json.loads(json.dumps(state.status(cfg, Path("/nowhere/reach.axq-case"), state.change(state.Choices(), workflow="river", goals=["unsteady"]))))
    if os.environ.get("AXQUA_UPDATE_COPIES"):
        copy.write_text(json.dumps(answer, indent=1) + "\n", encoding="utf-8")
    assert json.loads(copy.read_text(encoding="utf-8")) == answer


def test_a_lake_is_followed_from_its_level_to_its_layers_and_its_turbid_water(case):
    data = yaml_of(case)
    data["initialization"] = {"water_level": 175.0}
    data["stratification"] = {"enabled": True}
    data["heat"] = {"weather": "weather.csv"}
    data["morphodynamics"] = {"enabled": True, "sediment_classes": [{"diameter": 1e-5, "density": 2650, "type": "CO", "settling_velocity": 1e-4, "deposition_shear": 0.1}]}
    write(case, data)
    cfg = load_config(case)
    chosen = state.change(state.Choices(), workflow="III", goals=["temperature", "morphodynamics"])
    found = state.evaluate(cfg, chosen)
    assert found["water-level"] == "done" and found["turbid-data"] == "done"
    assert found["layers-data"] == "open"                                   # the weather table is named but missing
    touch(case.parent / "weather.csv")
    for folder, name in (("temperature-layers", "layers.csv"), ("turbid-water", "turbid-water.csv")):
        touch(Path(cfg.postprocessing_dir) / folder / name)
    found = state.evaluate(cfg, chosen)
    assert [found[key] for key in ("layers-data", "layers-run", "turbid-run")] == ["done"] * 3
    # a reservoir that is only planned: no survey, no calibration, no validation
    planned = state.evaluate(cfg, state.change(chosen, no_data=True))
    assert {key for key, value in planned.items() if value == "unneeded"} == {"baseflow", "build", "basic-run", "survey-plan", "survey", "measurements", "calibration", "validation"}


def test_a_river_that_starts_level_is_pointed_to_the_lakes(case):
    from axqua.workflows.advice import advise

    data = yaml_of(case)
    data["initialization"] = {"water_level": 175.0}
    write(case, data)
    assert "workflow III" in advise(load_config(case), "river")
    assert advise(load_config(case), "reservoir") == ""                     # no outline to measure


def test_a_large_lake_is_pointed_to_telemac_3d(case, monkeypatch):
    from axqua.workflows import advice

    monkeypatch.setattr(advice, "model_size", lambda cfg: (4000.0, 1000.0))
    text = advice.advise(load_config(case), "reservoir")
    assert "4.0 km2, 13 times" in text and "TELEMAC-3D" in text
    monkeypatch.setattr(advice, "model_size", lambda cfg: (800.0, 500.0))      # 40 ha, near the lake that was computed
    assert advice.advise(load_config(case), "reservoir") == ""


# -- IV. catchments -----------------------------------------------------------------


def storm_case(path: Path, **hydrology) -> Path:
    write(path, {"project": {"name": path.stem, "crs_epsg": 25832, "sim_dir": f"results-{path.stem}"}, "telemac": {"solver": "telemac2d"},
                 "hydrology": {"enabled": True, "rainfall": "rain.csv", "soil_texture": "loam", **hydrology}})
    return path


def test_a_catchment_is_followed_from_the_first_storm_to_another_one(case):
    folder = case.parent
    touch(folder / "rain.csv", 1000)
    first = storm_case(folder / "field.axq-case")
    model = folder / "results-field" / "simulation"

    def found(path=first, **changes):
        cfg = load_config(path)
        return state.evaluate(cfg, state.change(state.Choices(), workflow="catchment", **changes))

    states = found()
    assert states["soil"] == states["rain"] == "done" and states["build"] == "waiting" and states["sediment"] == "open"
    for name in ("geometry.slf", "hydrology2d.cas", "r2d-hydrology.slf"):
        touch(model / name, 2000)
    states = found()
    assert states["build"] == states["basic-run"] == "done"
    assert states["model"] != "done" and states["storm-run"] != "done"            # the rough run is not that of the measured storm
    # the runoff arrives: the preparation of the survey is not needed any more, and the model has to be built again
    touch(folder / "runoff.csv", 3000)
    storm_case(first, runoff_records=[{"line": "outflow line 1", "values": "runoff.csv"}])
    states = found()
    assert states["measurements"] == "done" and states["survey-plan"] == "unneeded" and states["storm-run"] != "done"
    for name in ("hydrology2d.cas", "r2d-hydrology.slf"):
        touch(model / name, 4000)
    assert found()["storm-run"] == "done"
    # the calibration of the runoff and of the sediment are two steps
    calibration = folder / "results-field" / "calibration-validation"
    touch(calibration / "auto-saved-results-HydroBayesCal" / "restart_data" / "x.json")
    states = found()
    assert states["calibration"] == "done" and states["sediment-calibration"] != "done" and states["validation"] != "done"
    touch(calibration / "sediment" / "auto-saved-results-HydroBayesCal" / "restart_data" / "x.json")
    assert found()["sediment-calibration"] == "done"
    # another storm is a case of its own beside this one
    second = storm_case(folder / "field-june.axq-case", calibrated_with="field.axq-case")
    assert found()["validation"] != "done"
    touch(folder / "results-field-june" / "postprocessing" / "hydrology" / "runoff-comparison.json")
    assert found()["validation"] == "done" and found(second)["validation"] == "done"
    storm_case(second, calibrated_with="other.axq-case")
    storm_case(folder / "other.axq-case")
    assert found()["validation"] != "done"                                         # calibrated with another field


def test_a_catchment_without_any_measured_runoff_needs_no_calibration(case):
    touch(case.parent / "rain.csv", 1000)
    path = storm_case(case.parent / "field.axq-case")
    for name in ("geometry.slf", "hydrology2d.cas", "r2d-hydrology.slf"):
        touch(case.parent / "results-field" / "simulation" / name, 2000)
    found = state.evaluate(load_config(path), state.change(state.Choices(), workflow="catchment", no_data=True))
    assert {key for key, value in found.items() if value == "unneeded"} == {"survey-plan", "survey", "measurements", "calibration", "sediment-calibration", "validation"}
    assert found["model"] == found["storm-run"] == "done"


def test_a_river_through_the_catchment_is_recognized_by_its_inflow_line(case):
    touch(case.parent / "rain.csv", 1000)
    path = storm_case(case.parent / "field.axq-case")
    model = case.parent / "results-field" / "simulation"
    touch(model / "r2d-hydrology.slf", 2000)

    def found():
        return state.evaluate(load_config(path), state.change(state.Choices(), workflow="catchment", goals=["river"]))

    lines = touch(model / "liquid-boundaries.json", 1500)
    lines.write_text(json.dumps([{"index": 1, "kind": "outflow"}]))
    os.utime(lines, (1500, 1500))
    assert found()["river-run"] != "done"
    lines.write_text(json.dumps([{"index": 1, "kind": "outflow"}, {"index": 2, "kind": "inflow"}]))
    os.utime(lines, (1500, 1500))
    assert found()["river-lines"] == found()["river-run"] == "done"


def test_a_window_of_a_step_has_its_page_in_the_wizard():
    """The part behind the colon names a tab of the Data wizard."""
    source = (REPO / "qgis_plugin/axqua/gui/hydrology_wizard.py").read_text(encoding="utf-8")
    tabs = re.search(r"^TABS = \((.*?)\)$", source, re.MULTILINE | re.DOTALL)[1]
    named = [step.action.target for step in get("catchment").steps if step.action.target.startswith("hydrology-wizard")]
    assert len(named) == 6 and all(f'"{target.partition(":")[2]}"' in tabs for target in named)
